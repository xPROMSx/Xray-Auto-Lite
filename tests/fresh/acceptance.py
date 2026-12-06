"""Run one installation in a disposable KVM guest and reboot its disk."""
# Based on the boot/SSH boundary in 3x-ui Auto Nginx tests/fresh/acceptance.py.
# Copyright (C) 2026 xPROMSx contributors
# SPDX-License-Identifier: GPL-3.0-only
from contextlib import contextmanager
import json
import os
from pathlib import Path
import re
from selectors import DefaultSelector, EVENT_READ
import shlex
import subprocess
import sys
import time

WORK = None
MAIN_MENU = re.compile(rb'(?m)^  MAIN MENU\r?$')


def ssh_args(command, tty=False):
    return ['ssh', *(['-tt'] if tty else []),
            '-i', str(WORK / 'ssh'), '-o', 'BatchMode=yes',
            '-o', 'StrictHostKeyChecking=accept-new',
            '-o', f'UserKnownHostsFile={WORK / "known_hosts"}',
            '-o', 'ConnectTimeout=3', '-p', '22220', 'root@127.0.0.1', command]


def ssh(command, *, timeout=25, input=None):
    return subprocess.run(ssh_args(command), input=input, capture_output=True, timeout=timeout)


@contextmanager
def duration(phase):
    started = time.monotonic()
    try:
        yield
    finally:
        print(f'{phase} duration: {time.monotonic() - started:.1f}s', flush=True)


def manager_session(args, initial, timeout):
    output = bytearray()
    followup = 0
    phase_name = None
    phase_started = time.monotonic()
    phase_offset = 0
    deadline = time.monotonic() + timeout
    with subprocess.Popen(args, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.STDOUT) as proc, DefaultSelector() as reader:
        reader.register(proc.stdout, EVENT_READ)
        try:
            proc.stdin.write(initial)
            proc.stdin.flush()
            while reader.select(max(0, deadline - time.monotonic())):
                if time.monotonic() >= deadline:
                    break
                chunk = os.read(proc.stdout.fileno(), 65536)
                if not chunk:
                    proc.wait(timeout=max(0, deadline - time.monotonic()))
                    return subprocess.CompletedProcess(args, proc.returncode, bytes(output))
                output.extend(chunk)
                phase_base = phase_offset
                for match in re.finditer(rb'(?m)^LITE phase: ([A-Za-z0-9 -]{1,48})\r?$', output[phase_offset:]):
                    now = time.monotonic()
                    if phase_name is not None:
                        print(f'Install {phase_name} duration: {now - phase_started:.1f}s', flush=True)
                    phase_name = match.group(1).decode('ascii')
                    phase_started = now
                    phase_offset = phase_base + match.end()
                if followup == 0 and re.search(rb'(?m)^Installation failed\.\r?$', output):
                    return subprocess.CompletedProcess(args, 1, bytes(output))
                if followup == 0 and len(MAIN_MENU.findall(output)) >= 2:
                    proc.stdin.write(b'2\n')
                    proc.stdin.flush()
                    followup = 1
                elif followup == 1 and b'CLIENT MANAGEMENT' in output and output.count(b'Select an option: ') >= 3:
                    proc.stdin.write(b'3\n')
                    proc.stdin.flush()
                    followup = 2
                elif followup == 2 and b'Client number (0: back):' in output:
                    proc.stdin.write(b'1\n')
                    proc.stdin.flush()
                    followup = 3
                elif followup == 3 and b'QR number (0: back):' in output:
                    proc.stdin.write(b'0\n')
                    proc.stdin.flush()
                    followup = 4
                elif followup == 4 and output.count(b'CLIENT MANAGEMENT') >= 2 and output.count(b'Select an option: ') >= 4:
                    proc.stdin.write(b'0\n')
                    proc.stdin.flush()
                    followup = 5
                elif followup == 5 and len(MAIN_MENU.findall(output)) >= 3:
                    proc.stdin.write(b'0\n')
                    proc.stdin.flush()
                    followup = 6
        except subprocess.TimeoutExpired:
            pass
        except BrokenPipeError:
            proc.wait(timeout=max(0, deadline - time.monotonic()))
            output.extend(proc.stdout.read())
            return subprocess.CompletedProcess(args, proc.returncode, bytes(output))
        finally:
            if proc.poll() is None:
                proc.kill()
                proc.wait()
        raise subprocess.TimeoutExpired(args, timeout, output=bytes(output))


def qemu_failure(stderr):
    # Publish categories from QEMU stderr, never guest serial output or raw paths.
    kvm = re.search(rb'failed to initialize kvm: ([A-Za-z/ ]+)', stderr, re.IGNORECASE)
    if kvm:
        errors = {
            'permission denied', 'operation not permitted', 'device or resource busy',
            'no such file or directory', 'no such device', 'input/output error',
            'invalid argument', 'cannot allocate memory', 'no space left on device',
            'function not implemented', 'operation not supported', 'bad file descriptor',
            'resource temporarily unavailable',
        }
        code = kvm[1].decode('ascii').lower().strip()
        if code in errors:
            return f'KVM initialization failed ({code})'
    reasons = {
        b'Could not set up host forwarding rule': 'host forwarding setup failed',
        b'Failed to get "write" lock': 'disk is still locked for writing',
        b'Failed to get shared "write" lock': 'disk is still locked for writing',
        b'failed to initialize kvm': 'KVM initialization failed',
        b'Permission denied': 'permission denied',
        b'No such file or directory': 'required file or device missing',
        b'Cannot allocate memory': 'memory allocation failed',
    }
    return next((reason for marker, reason in reasons.items() if marker in stderr),
                'unclassified QEMU error' if stderr else 'no QEMU stderr')


def require_kvm_access():
    device = '/dev/kvm'
    mode = os.R_OK | os.W_OK
    if not os.access(device, mode):
        try:
            subprocess.run(['sudo', '-n', 'setfacl', '-m', f'u:{os.getuid()}:rw', device],
                           capture_output=True, check=True)
        except subprocess.CalledProcessError as error:
            raise RuntimeError(f'Cannot restore /dev/kvm ACL (exit {error.returncode})') from None
        if not os.access(device, mode):
            raise RuntimeError('/dev/kvm remains inaccessible after restoring the runner ACL')
        print('Restored runner access to /dev/kvm', flush=True)


def boot(phase):
    require_kvm_access()
    memory = int(os.environ.get('LITE_VM_RAM_MIB', '3072'))
    cpus = int(os.environ.get('LITE_VM_CPUS', '2'))
    with (WORK / f'{phase}.serial.private.log').open('wb') as serial, \
         (WORK / f'{phase}.qemu.private.log').open('wb') as stderr:
        return subprocess.Popen(['qemu-system-x86_64', '-accel', 'kvm', '-cpu', 'host',
                                 '-m', str(memory), '-smp', str(cpus), '-nodefaults', '-no-reboot',
                                 '-display', 'none', '-serial', 'stdio', '-monitor', 'none',
                                 '-drive', f'file={WORK / "disk.raw"},format=raw,if=virtio',
                                 '-netdev', 'user,id=n0,hostfwd=tcp:127.0.0.1:22220-:2222,hostfwd=tcp:127.0.0.1:18080-:80',
                                 '-device', 'virtio-net-pci,netdev=n0',
                                 '-kernel', str(WORK / 'kernel'), '-initrd', str(WORK / 'initrd'),
                                 '-append', 'root=/dev/vda rw rootfstype=ext4 console=ttyS0 net.ifnames=0 noresume'],
                                stdout=serial, stderr=stderr)


def wait_ssh(vm, phase):
    deadline = time.monotonic() + 180
    while time.monotonic() < deadline:
        if vm.poll() is not None:
            reason = qemu_failure((WORK / f'{phase}.qemu.private.log').read_bytes())
            raise RuntimeError(f'QEMU {phase} exited with code {vm.returncode}: {reason}')
        if ssh('test "$(cat /proc/1/comm)" = systemd').returncode == 0:
            return
        time.sleep(1)
    serial = (WORK / f'{phase}.serial.private.log').read_bytes()
    if (b'ordering cycle' in serial.lower() and b'lite-dot-fixture.service' in serial
            and b'systemd-resolved.service' in serial):
        raise RuntimeError('SSH on guest port 2222 did not become ready; systemd logged an ordering cycle '
                           'and both lite-dot-fixture.service and systemd-resolved.service')
    raise RuntimeError('SSH on guest port 2222 did not become ready')


def security_results(output):
    matches = re.findall(rb'(?m)^Security (Fail2ban|APT|DNS-over-TLS|swap): '
                         rb'(configured|FAILED|existing SSH jail preserved|existing swap preserved)(?=[:\r\n]|$)', output)
    return {name.decode(): result.decode() for name, result in matches}


def require(command, phase, *, security_output=b'', **kwargs):
    try:
        result = ssh(command, **kwargs)
    except subprocess.TimeoutExpired as error:
        (WORK / 'probe.private.log').write_bytes((error.stdout or b'') + (error.stderr or b''))
        raise RuntimeError(f'{phase} timed out after {error.timeout}s') from None
    if result.returncode:
        # Keep raw output private. Report only fixed probe names / source lines.
        (WORK / 'probe.private.log').write_bytes(result.stdout + result.stderr)
        details = re.search(rb'(?m)^LITE probe failure: scenario=([A-Za-z0-9 _=.,:/-]{1,160}) line=([0-9]+) exit=([0-9]+)\r?$', result.stderr)
        if details:
            scenario, line, code = (item.decode('ascii') for item in details.groups())
            component = scenario.split(' ', 1)[0]
            results = security_results(security_output)
            suffix = f'; Security {component}={results.get(component, "not reported")}' if component in (
                'Fail2ban', 'APT', 'DNS-over-TLS', 'swap') else ''
            raise RuntimeError(f'{phase}: {scenario} at probe.py:{line} (exit {code}){suffix}')
        frames = re.findall(rb'File "/root/lite/probe.py", line ([0-9]+)', result.stderr)
        where = f' (probe.py:{frames[-1].decode()})' if frames else ''
        raise RuntimeError(f'{phase} failed{where} (exit {result.returncode})')
    print(f'{phase}: PASS', flush=True)
    for marker in (b'APT mixed masks and rollback: PASS', b'Nginx unattended upgrade: PASS',
                   b'Nginx unattended upgrade: BLOCKED (no previous compatible Stable package)'):
        if marker in result.stdout:
            print(marker.decode('ascii'), flush=True)
    for match in re.findall(rb'(?m)^APT unattended-upgrade duration: [0-9]+\.[0-9]s\r?$', result.stdout):
        print(match.decode('ascii').strip(), flush=True)
    return result.stdout


def last_phase(output):
    phases = re.findall(rb'(?m)^LITE phase: ([A-Za-z0-9 -]{1,48})\r?$', output)
    return phases[-1].decode('ascii') if phases else 'manager input'


def installer_failure(output):
    details = []
    for line in reversed(output.splitlines()):
        if not line.startswith(b'LITE failure: '):
            continue
        failure = json.loads(line[len(b'LITE failure: '):])
        kind, file = failure['type'], failure['file']
        if re.fullmatch(r'[A-Za-z_][A-Za-z0-9_]*', kind) and re.fullmatch(r'[a-z_]+\.py', file):
            details.append(f'{kind} at {file}:{int(failure["line"])}')
        download = failure.get('download')
        if isinstance(download, dict):
            component, code, status, category = (download.get('component'), download.get('curl_exit'),
                                                  download.get('http_status'), download.get('category'))
            categories = {'http_transient', 'http_error', 'network', 'tls_error', 'curl_error'}
            if (isinstance(component, str) and re.fullmatch(r'[A-Za-z0-9 _.-]{1,48}', component)
                    and type(code) is int and isinstance(category, str) and category in categories):
                details.append(f'{component} curl_exit={code}')
                details.append(f'http_status={status}' if type(status) is int and 100 <= status <= 599
                               else 'http_status=none (no HTTP response)')
                details.append(f'category={category}')
        for field in ('errno', 'exit'):
            if not (field == 'exit' and isinstance(download, dict)) and type(failure.get(field)) is int:
                details.append(f'{field}={failure[field]}')
        break
    statuses = ', '.join(f'{name}={value}' for name, value in security_results(output).items())
    return ': '.join((last_phase(output), ', '.join(details) or 'manager did not emit matching installed links')) + (
        '; Security ' + statuses if statuses else '')


def timeout_stage(output):
    if len(MAIN_MENU.findall(output)) >= 2:
        return 'manager after installation (waiting for connection display or exit)'
    return last_phase(output)


def main():
    global WORK
    wall_started = time.monotonic()
    WORK, sha, profile = Path(sys.argv[1]), sys.argv[2], sys.argv[3]
    mode = sys.argv[4] if len(sys.argv) > 4 else 'compatibility'
    print(f'VM resources: vCPU={os.environ.get("LITE_VM_CPUS", "2")}, '
          f'RAM={os.environ.get("LITE_VM_RAM_MIB", "3072")} MiB', flush=True)
    vm = boot('initial boot')
    try:
        with duration('VM boot'):
            wait_ssh(vm, 'initial boot')
        require('update-ca-certificates', 'guest ACME trust setup')
        if mode == 'compatibility':
            require('python3 /root/lite/probe.py seed', 'foreign fixtures')
        else:
            require('test ! -e /etc/nginx/nginx.conf', 'clean Nginx precondition')
        if profile == 'both':
            require('systemctl stop apt-daily.timer apt-daily-upgrade.timer && '
                    'systemctl mask apt-daily.timer apt-daily-upgrade.timer && '
                    'test "$(systemctl is-enabled apt-daily.timer)" = masked && '
                    'test "$(systemctl is-enabled apt-daily-upgrade.timer)" = masked',
                    'HostUp APT timer masks')
        choice, names = {
            'reality': ('1', ['reality.lite.example']),
            'both': ('3', ['reality.lite.example', 'xhttp.lite.example']),
            'xhttp': ('2', ['xhttp.lite.example']),
        }[profile]
        block_ru = 'N' if profile == 'both' else 'Y'
        initial = ('\n'.join(['1', '1', choice, *names, block_ru, 'Y']) + '\n').encode()
        command = 'umask 077; NO_COLOR=1 XRAY_AUTO_REF=' + shlex.quote(sha) + ' bash /root/lite/xray-latest.sh'
        with duration('Installation and manager'):
            try:
                result = manager_session(ssh_args(command, tty=True), initial, timeout=720)
            except subprocess.TimeoutExpired as error:
                output = error.stdout or b''
                (WORK / 'installer.private.log').write_bytes(output)
                raise RuntimeError(f'interactive installer timed out after {error.timeout}s; '
                                   f'last stage: {timeout_stage(output)}') from None
        output = result.stdout
        links = re.findall(rb'vless://[^\s]+', output)
        if result.returncode or len(links) != 2 * len(names) or links[:len(names)] != links[len(names):]:
            (WORK / 'installer.private.log').write_bytes(output)
            status = ssh('systemctl show xray-auto-lite.service -p Result -p ExecMainCode -p ExecMainStatus')
            outcome = re.findall(rb'(?m)^(?:Result=[a-z-]+|ExecMain(?:Code|Status)=[0-9]+)$', status.stdout)
            suffix = ', '.join(item.decode() for item in outcome)
            raise RuntimeError(f'interactive installer: {installer_failure(output)} (SSH exit {result.returncode})'
                               + (f'; Xray {suffix}' if suffix else ''))
        urls = re.findall(rb'https://[^\s]+/sub/[0-9a-f]{48}/(?:raw\.txt|xray\.json|clash\.yaml)', output)
        if len(urls) != 6 or urls[:3] != urls[3:]:
            (WORK / 'installer.private.log').write_bytes(output)
            same_sets = len(urls) >= 6 and urls[:3] == urls[3:6]
            prompts = {label: len(re.findall(pattern, output)) for label, pattern in (
                ('main menus', rb'(?m)^  MAIN MENU\r?$'), ('client menus', rb'CLIENT MANAGEMENT'),
                ('menu prompts', rb'Select an option: '), ('client prompts', rb'Client number \(0: back\):'),
                ('QR prompts', rb'QR number \(0: back\):'), ('subscription sections', rb'SUBSCRIPTIONS'),
                ('subscription labels', rb'(?:RAW|Xray JSON|Clash) subscription'))}
            raw_urls = re.findall(rb'https?://[^\s]+', output)
            sub_tokens = [len(match) for match in re.findall(rb'/sub/([^/\s]*)/', output)]
            raise RuntimeError(f'interactive installer: expected two equal groups of three subscription URLs; '
                               f'found {len(urls)}, first groups equal={same_sets}; '
                               f'safe UI counters={prompts}, raw URL count={len(raw_urls)}, '
                               f'subscription path markers={output.count(b"/sub/")}, '
                               f'subscription token lengths={sub_tokens}')
        print('interactive installer: PASS', flush=True)
        print(f'RU blocking choice: {block_ru}', flush=True)
        require("test \"$(stat -c '%a:%U:%G' /var/www)\" = 755:root:root && "
                "test \"$(stat -c '%a:%U:%G' /var/www/xray-auto-lite-acme)\" = 755:root:root",
                'public ACME webroot permissions')
        with duration('Checks (including APT)'):
            require(f'python3 /root/lite/probe.py verify {profile} {sha} {mode}', 'TLS, firewall, transports and renewal',
                    timeout=900, input=b'\n'.join(links[:len(names)] + urls[:3]) + b'\n', security_output=output)
        with duration('Update and saved connections'):
            require(f'python3 /root/lite/probe.py update {profile} {sha} {mode}',
                    'update and saved connections', timeout=900)
        if profile == 'both':
            with duration('Backup and rejected damaged archive'):
                result = require('python3 /usr/local/lib/xray-auto-lite/backup.py backup '
                                 '/etc/xray-auto-lite/state.json en', 'Backup', timeout=60)
                match = re.search(rb'Backup created: (/var/backups/xray-auto-lite/xray-auto-lite-[A-Za-z0-9T]+\.tar\.gz)', result)
                if not match:
                    raise RuntimeError('Backup did not report its archive path')
                archive = match.group(1).decode('ascii')
                require(f'python3 /root/lite/probe.py backup-add-temporary-client',
                        'post-backup client change', timeout=120)
                require('python3 /root/lite/probe.py damage-backup ' + shlex.quote(archive),
                        'prepare damaged Backup', timeout=30)
                damaged = archive + '.damaged'
                damaged_session = b'\n'.join((b'1', b'5', b'2', damaged.encode(), b'y', b'0', b'0')) + b'\n'
                bad = manager_session(ssh_args('umask 077; NO_COLOR=1 XRAY_AUTO_REF=' + shlex.quote(sha) +
                                                ' bash /root/lite/xray-latest.sh', tty=True),
                                      damaged_session, timeout=300)
                if b'Backup/Restore failed' not in bad.stdout:
                    raise RuntimeError('damaged Backup was not rejected by Restore')
                require('python3 /root/lite/probe.py backup-unchanged',
                        'damaged Backup leaves the running stack unchanged', timeout=60)
            with duration('Restore archived connections'):
                restore_session = b'\n'.join((b'1', b'5', b'2', archive.encode(), b'y', b'0', b'0')) + b'\n'
                restored = manager_session(ssh_args('umask 077; NO_COLOR=1 XRAY_AUTO_REF=' + shlex.quote(sha) +
                                                    ' bash /root/lite/xray-latest.sh', tty=True),
                                          restore_session, timeout=1200)
                if restored.returncode or b'Restore completed.' not in restored.stdout:
                    (WORK / 'restore.private.log').write_bytes(restored.stdout)
                    phases = [value.decode('ascii') for value in re.findall(
                        rb'(?m)^LITE phase: ([A-Za-z0-9 -]{1,48})\r?$', restored.stdout)]
                    markers = {'completed': restored.stdout.count(b'Restore completed.'),
                               'handled_errors': restored.stdout.count(b'Backup/Restore failed'),
                               'manager_menus': len(MAIN_MENU.findall(restored.stdout)),
                               'restore_headers': restored.stdout.count(b'RESTORE'),
                               'bytes': len(restored.stdout)}
                    failures = [line[line.find(b'Backup/Restore failed'):].strip()
                                for line in restored.stdout.splitlines() if b'Backup/Restore failed' in line]
                    for index, failure in enumerate(failures):
                        failure = re.sub(rb'\x1b\[[0-9;]*m', b'', failure)
                        failure = re.sub(rb'vless://\S+|https?://\S+', b'<url>', failure)
                        failure = re.sub(rb'(?i)\b[0-9a-f]{48}\b|\b[0-9a-f-]{36}\b', b'<secret>', failure)
                        failure = re.sub(rb'\b(?:[0-9]{1,3}\.){3}[0-9]{1,3}\b', b'<ip>', failure)
                        failure = re.sub(rb'(?<![\w/-])(?:[A-Za-z0-9-]+\.)+[A-Za-z]{2,}(?![\w.-])',
                                         b'<host>', failure)
                        failure = re.sub(rb'(?<!\w)/(?:[A-Za-z0-9._-]+/)*[A-Za-z0-9._-]+', b'<path>', failure)
                        failures[index] = failure[:180]
                    service = ssh('systemctl show xray-auto-lite.service -p ActiveState -p SubState '
                                  '-p Result -p ExecMainCode -p ExecMainStatus').stdout
                    service = re.findall(rb'(?m)^(?:ActiveState|SubState|Result|ExecMainCode|ExecMainStatus)=[A-Za-z0-9_-]+$',
                                         service)
                    journal = ssh('journalctl -u xray-auto-lite.service -n 40 --no-pager -o cat').stdout.lower()
                    causes = {label: term in journal for label, term in (
                        ('config', b'config'), ('listen', b'listen'), ('address-in-use', b'address already in use'),
                        ('permission', b'permission denied'), ('missing-file', b'no such file'),
                        ('asset', b'geoip.dat'), ('tls', b'tls'))}
                    raise RuntimeError(f'Restore failed (SSH exit {restored.returncode}); '
                                       f'safe output markers={markers}, phases={phases}, '
                                       f'redacted errors={[value.decode("ascii", "replace") for value in failures]}, '
                                       f'Xray service={service}, journal cause markers={causes}')
                require('python3 /root/lite/probe.py backup-restored',
                        'archived clients, links and subscriptions', timeout=120)
        with duration('Poweroff SSH'):
            ssh('systemctl poweroff')
        with duration('QEMU shutdown'):
            vm.wait(timeout=45)
        with duration('Cold boot SSH'):
            vm = boot('cold boot')
            wait_ssh(vm, 'cold boot')
        with duration('Post-reboot checks'):
            require(f'python3 /root/lite/probe.py reboot {profile} {sha} {mode}', 'reboot and saved service state',
                    timeout=180, security_output=output)
    finally:
        if vm.poll() is None:
            vm.terminate()
            vm.wait(timeout=15)
    print(f'Acceptance wall duration: {time.monotonic() - wall_started:.1f}s', flush=True)


if __name__ == '__main__':
    main()
