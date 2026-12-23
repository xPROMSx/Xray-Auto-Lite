"""Client links derived from the private installation state."""
import importlib.util
from pathlib import Path
import subprocess
import tempfile
import sys
import unittest
from urllib.parse import parse_qs, urlsplit

MODULE = Path(__file__).resolve().parents[1] / 'assets/lite/connections.py'
spec = importlib.util.spec_from_file_location('connections', MODULE)
connections = importlib.util.module_from_spec(spec)
spec.loader.exec_module(connections)


def fixture(module):
    path = MODULE.parents[2] / 'tests' / 'fresh' / f'{module}.py'
    spec = importlib.util.spec_from_file_location(module, path)
    result = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(result)
    return result


class Connections(unittest.TestCase):
    def test_links_match_selected_transports_and_saved_identity(self):
        client = 'a7d00195-6f9d-4c62-9a7d-f26a50620d47'
        reality = {'domain': 'r.example.org', 'public_key': 'public-key', 'short_id': 'a1b2'}
        xhttp = {'domain': 'x.example.org', 'path': '/hello world/'}
        for selected in ({'reality': reality}, {'xhttp': xhttp},
                         {'reality': reality, 'xhttp': xhttp}):
            entry = {'name': 'Тест & one', 'uuid': client, 'enabled': True, 'subscription_token': 'a' * 48}
            state = {'clients': [entry], **selected}
            urls = connections.links(state, entry)
            self.assertEqual(len(urls), len(selected))
            for url in urls:
                parsed = urlsplit(url)
                self.assertEqual((parsed.scheme, parsed.username, parsed.port), ('vless', client, 443))
                params = parse_qs(parsed.query)
                self.assertEqual(params['encryption'], ['none'])
                self.assertEqual(params['fp'], ['firefox'])
                self.assertEqual(params['sni'], [parsed.hostname])
                if parsed.hostname == reality['domain']:
                    self.assertEqual(params['type'], ['tcp'])
                    self.assertEqual(params['security'], ['reality'])
                    self.assertEqual(params['flow'], ['xtls-rprx-vision'])
                    self.assertEqual(params['pbk'], [reality['public_key']])
                    self.assertEqual(params['sid'], [reality['short_id']])
                else:
                    self.assertEqual(parsed.hostname, xhttp['domain'])
                    self.assertEqual(params['security'], ['tls'])
                    self.assertEqual(params['type'], ['xhttp'])
                    self.assertEqual(params['mode'], ['stream-one'])
                    self.assertEqual(params['alpn'], ['h2'])
                    self.assertEqual(params['path'], [xhttp['path']])
                    self.assertIn('%2Fhello+world%2F', parsed.query)
            self.assertEqual(urls, connections.links(state, entry))


    def test_fresh_client_uses_the_export_and_changes_only_uuid_for_negative_probe(self):
        client = 'a7d00195-6f9d-4c62-9a7d-f26a50620d47'
        entry = {'name': 'Default', 'uuid': client, 'enabled': True, 'subscription_token': 'a' * 48}
        state = {'clients': [entry],
                 'xhttp': {'domain': 'xhttp.lite.example', 'path': '/endpoint+literal/'}}
        uri, = connections.links(state, entry)
        probe = fixture('probe')
        exported = probe.outbound(uri, 'xhttp')
        changed = probe.outbound(uri, 'xhttp', wrong_uuid=True)
        self.assertEqual(exported['streamSettings']['xhttpSettings']['path'], state['xhttp']['path'])
        self.assertEqual(exported['streamSettings']['xhttpSettings']['mode'], 'stream-one')
        self.assertEqual(exported['streamSettings']['tlsSettings']['certificates'],
                         [{'certificateFile': probe.ISSUER, 'usage': 'verify'}])
        identity = changed['settings']
        self.assertNotIn('vnext', identity)
        self.assertNotEqual(identity['id'], client)
        identity['id'] = client
        self.assertEqual(exported, changed)

    def test_fresh_both_boots_disable_resume_device_wait(self):
        from unittest.mock import patch
        fresh = fixture('acceptance')
        with tempfile.TemporaryDirectory() as folder, \
             patch.object(fresh, 'WORK', Path(folder)), \
             patch.object(fresh, 'require_kvm_access'), \
             patch.object(fresh.subprocess, 'Popen') as launch:
            for phase in ('initial boot', 'cold boot'):
                fresh.boot(phase)
                args = launch.call_args.args[0]
                self.assertIn('noresume', args[args.index('-append') + 1].split())
                self.assertIn('-no-reboot', args)

    def test_fresh_failure_output_keeps_only_safe_component_and_exit(self):
        failure = fixture('acceptance').installer_failure
        payload = (b'vless://test-uuid@example.test/?path=%2Fsecret\n'
                   b'LITE phase: ACME webroot\n'
                   b'LITE failure: {"type":"FileNotFoundError","file":"install.py","line":478,"errno":2,"exit":null}\n'
                   b'XRAY AUTO LITE: secret content\n')
        self.assertEqual(failure(payload), 'ACME webroot: FileNotFoundError at install.py:478, errno=2')

    def test_fresh_client_exit_reports_only_the_known_error_category(self):
        probe = fixture('probe')
        child = ('import sys; print(\'VLESS outbound "settings.vnext" was removed; private fixture data\'); '
                 'sys.exit(23)')
        with self.assertRaises(probe.ProbeFailure) as failure:
            with probe.socks_client([sys.executable, '-c', child], 0, 'REALITY Xray URI client'):
                self.fail('The client should have exited before listening')
        self.assertEqual(failure.exception.scenario, 'REALITY Xray URI client: removed VLESS settings.vnext')
        self.assertEqual(failure.exception.code, 23)

    def test_fresh_failure_output_reports_safe_download_diagnostics(self):
        failure = fixture('acceptance').installer_failure
        payload = (b'LITE phase: Xray archive\n'
                   b'LITE failure: {"type":"DownloadError","file":"install.py","line":49,'
                   b'"errno":null,"exit":22,"download":{"component":"Xray archive",'
                   b'"curl_exit":22,"http_status":503,"category":"http_transient",'
                   b'"url":"https://invalid/?token=secret","body":"private"}}\n')
        summary = failure(payload)
        self.assertIn('Xray archive', summary)
        self.assertIn('curl_exit=22', summary)
        self.assertIn('http_status=503', summary)
        self.assertIn('category=http_transient', summary)
        self.assertNotIn('secret', summary)
        self.assertNotIn('private', summary)

    def test_fresh_failure_output_marks_missing_http_response(self):
        failure = fixture('acceptance').installer_failure
        payload = (b'LITE phase: APT install\n'
                   b'LITE failure: {"type":"DownloadError","file":"install.py","line":49,'
                   b'"errno":null,"exit":7,"download":{"component":"Geodata",'
                   b'"curl_exit":7,"http_status":null,"category":"network"}}\n')
        summary = failure(payload)
        self.assertIn('http_status=none (no HTTP response)', summary)
        self.assertIn('category=network', summary)


    def test_fresh_manager_waits_for_menu_before_sending_next_action(self):
        session = fixture('acceptance')
        child = r"""
import select
import sys
print('  MAIN MENU\nSelect an option: ', flush=True)
assert sys.stdin.readline() == 'install\n'
assert not select.select([sys.stdin], [], [], 0.1)[0], 'followup arrived during installation'
print('  MAIN MENU\nSelect an option: ', flush=True)
assert sys.stdin.readline() == '2\n'
print('CLIENT MANAGEMENT\nSelect an option: ', flush=True)
assert sys.stdin.readline() == '3\n'
print('Client number (0: back):', flush=True)
assert sys.stdin.readline() == '1\n'
print('QR number (0: back):', flush=True)
assert sys.stdin.readline() == '0\n'
print('CLIENT MANAGEMENT\nSelect an option: ', flush=True)
assert sys.stdin.readline() == '0\n'
print('  MAIN MENU\nSelect an option: ', flush=True)
assert sys.stdin.readline() == '0\n'
print('followup received')
"""
        result = session.manager_session([sys.executable, '-c', child], b'install\n', timeout=5)
        self.assertEqual(result.returncode, 0)
        self.assertIn(b'followup received', result.stdout)

    def test_fresh_manager_stops_when_installation_fails(self):
        session = fixture('acceptance')
        child = ("import sys, time; sys.stdin.readline(); "
                 "print('LITE phase: project source\\nInstallation failed.', flush=True); time.sleep(10)")
        result = session.manager_session([sys.executable, '-c', child], b'install\n', timeout=1)
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(session.installer_failure(result.stdout),
                         'project source: manager did not emit matching installed links')

    def test_fresh_timeout_keeps_partial_output_and_reports_only_last_safe_stage(self):
        session = fixture('acceptance')
        child = ("import sys, time; sys.stdin.readline(); "
                 "print('LITE phase: APT install\\nvless://fixture-secret@localhost', flush=True); time.sleep(10)")
        with self.assertRaises(subprocess.TimeoutExpired) as failure:
            session.manager_session([sys.executable, '-c', child], b'install\n', timeout=0.8)
        self.assertIn(b'fixture-secret', failure.exception.stdout)
        self.assertEqual(session.timeout_stage(failure.exception.stdout), 'APT install')

    def test_qemu_failure_categorizes_stderr_without_printing_private_data(self):
        diagnose = fixture('acceptance').qemu_failure
        self.assertEqual(diagnose(b'Could not set up host forwarding rule: private details'),
                         'host forwarding setup failed')
        self.assertEqual(diagnose(b'Failed to get "write" lock: /tmp/private'),
                         'disk is still locked for writing')
        self.assertEqual(diagnose(b'qemu: failed to initialize kvm: Device or resource busy\nprivate'),
                         'KVM initialization failed (device or resource busy)')
        self.assertEqual(diagnose(b'unrecognized private message'), 'unclassified QEMU error')

    def test_cold_boot_restores_lost_kvm_access_before_launch(self):
        from unittest.mock import patch

        fresh = fixture('acceptance')
        with patch.object(fresh.os, 'access', side_effect=[True, False, True]), \
             patch.object(fresh.subprocess, 'run') as command:
            fresh.require_kvm_access()
            command.assert_not_called()
            fresh.require_kvm_access()
            command.assert_called_once_with(
                ['sudo', '-n', 'setfacl', '-m', f'u:{fresh.os.getuid()}:rw', '/dev/kvm'],
                capture_output=True, check=True)

    def test_subscription_exports_match_independent_uri_fields(self):
        import base64
        import json
        entry = {'name': 'Клиент / #', 'uuid': 'a7d00195-6f9d-4c62-9a7d-f26a50620d47',
                 'enabled': True, 'subscription_token': 'a' * 48}
        reality = {'domain': 'r.example.org', 'public_key': 'public-key', 'private_key': 'private-secret', 'short_id': 'a1b2'}
        xhttp = {'domain': 'x.example.org', 'path': '/endpoint/'}
        for roles in ({'reality': reality}, {'xhttp': xhttp}, {'reality': reality, 'xhttp': xhttp}):
            with self.subTest(roles=list(roles)):
                state = {'clients': [entry], **roles}
                payloads = connections.subscription_payloads(state, entry)
                uris = base64.b64decode(payloads['raw.txt']).decode().splitlines()
                profiles = json.loads(payloads['xray.json'])
                self.assertEqual(isinstance(profiles, list), len(roles) == 2)
                if isinstance(profiles, dict):
                    profiles = [profiles]
                nodes = json.loads(payloads['clash.yaml'])['proxies']
                self.assertEqual(len(uris), len(roles))
                self.assertEqual(len(profiles), len(uris))
                self.assertEqual(len(nodes), len(uris))
                self.assertNotIn('private-secret', str(payloads))
                for uri, profile, node in zip(uris, profiles, nodes, strict=True):
                    parsed = urlsplit(uri)
                    q = parse_qs(parsed.query)
                    outbound = profile['outbounds'][0]
                    peer = outbound['settings']
                    self.assertNotIn('vnext', peer)
                    self.assertEqual((peer['address'], peer['port'], peer['id']),
                                     (parsed.hostname, parsed.port, parsed.username))
                    self.assertEqual(peer['encryption'], q['encryption'][0])
                    self.assertEqual((node['server'], node['port'], node['uuid']),
                                     (parsed.hostname, parsed.port, parsed.username))
                    self.assertEqual(node['servername'], q['sni'][0])
                    self.assertEqual(node['client-fingerprint'], q['fp'][0])
                    if q['security'] == ['reality']:
                        self.assertEqual(node['reality-opts']['public-key'], q['pbk'][0])
                        self.assertEqual(node['reality-opts']['short-id'], q['sid'][0])
                        self.assertTrue(node['reality-opts']['support-x25519mlkem768'])
                        self.assertEqual(peer['flow'], q['flow'][0])
                    else:
                        self.assertEqual(node['xhttp-opts'], {'path': q['path'][0], 'mode': q['mode'][0]})
                        self.assertEqual(outbound['streamSettings']['xhttpSettings'], node['xhttp-opts'])
                self.assertTrue(all('x.example.org' in url for url in connections.subscription_urls(state, entry).values()) if 'xhttp' in roles else all('r.example.org' in url for url in connections.subscription_urls(state, entry).values()))
                entry['enabled'] = False
                self.assertEqual(connections.subscription_payloads(state, entry), {})
                self.assertEqual(connections.subscription_urls(state, entry), {})
                entry['enabled'] = True

    def test_client_names_are_unique_and_qr_uses_stdin(self):
        import builtins
        from contextlib import redirect_stdout
        from io import StringIO
        import json
        import tempfile
        from unittest.mock import patch
        sys.path.insert(0, str(MODULE.parent))
        import clients
        first = clients.new_client('  Имя #  ', [])
        second = clients.new_client('Second', [first])
        self.assertEqual(first['name'], 'Имя #')
        self.assertNotEqual(first['uuid'], second['uuid'])
        self.assertNotEqual(first['subscription_token'], second['subscription_token'])
        for name in ('   ', 'x\ny', first['name']):
            with self.assertRaises(ValueError):
                clients.new_client(name, [first])
        state = {'clients': [first], 'xhttp': {'domain': 'x.example.org', 'path': '/endpoint/'}}
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'state.json').write_text(json.dumps(state))
            with patch.object(clients, 'STATE', path), patch.object(builtins, 'input', side_effect=['3', '1', '1', '0', '0']), \
                 patch.object(clients.subprocess, 'run') as command, redirect_stdout(StringIO()):
                clients.menu('en')
        args, kwargs = command.call_args
        self.assertEqual(args[0], ['qrencode', '-t', 'ANSIUTF8', '-o', '-'])
        self.assertTrue(kwargs['input'].startswith(b'vless://'))
        self.assertTrue(kwargs['check'])

    def test_client_ui_separates_transports_subscriptions_and_exact_qr_links(self):
        import builtins
        from contextlib import redirect_stdout
        from io import StringIO
        import json
        import tempfile
        from unittest.mock import patch
        sys.path.insert(0, str(MODULE.parent))
        import clients
        client = {'name': 'Fixture', 'uuid': 'a' * 36, 'enabled': True, 'subscription_token': 'b' * 48}
        state = {'clients': [client],
                 'reality': {'domain': 'r.example.test', 'public_key': 'public', 'short_id': 'abcd'},
                 'xhttp': {'domain': 'x.example.test', 'path': '/endpoint/'}}
        expected = connections.links(state, client)
        urls = list(connections.subscription_urls(state, client).values())
        output = StringIO()
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            (path / 'state.json').write_text(json.dumps(state))
            with patch.object(clients, 'STATE', path), patch.object(builtins, 'input', side_effect=['3', '1', '1', '5', '0', '0']), \
                 patch.object(clients.subprocess, 'run') as qr, redirect_stdout(output):
                clients.menu('en')
        rendered = output.getvalue()
        self.assertIn('VLESS REALITY Vision', rendered)
        self.assertIn('VLESS XHTTP + TLS', rendered)
        self.assertIn('SUBSCRIPTIONS', rendered)
        for uri in expected + urls:
            self.assertIn(uri, rendered)
            self.assertNotIn('\x1b', uri)
        self.assertEqual([call.kwargs['input'].decode() for call in qr.call_args_list], [expected[0], urls[-1]])

    def test_ui_color_requires_tty_and_respects_no_color(self):
        import os
        import sys
        from io import StringIO
        from unittest.mock import patch
        sys.path.insert(0, str(MODULE.parent))
        import ui
        class Terminal:
            def isatty(self):
                return True
        with patch.dict(os.environ, {'TERM': 'xterm-256color'}, clear=False):
            os.environ.pop('NO_COLOR', None)
            self.assertEqual(ui.paint('title', '38;5;166', Terminal()), '\033[38;5;166mtitle\033[0m')
            self.assertEqual(ui.paint('uri', '38;5;166', StringIO()), 'uri')
            os.environ['NO_COLOR'] = ''
            self.assertEqual(ui.paint('title', '38;5;166', Terminal()), 'title')

    def test_subscription_files_revoke_and_restore_without_touching_other_client(self):
        import tempfile
        from unittest.mock import patch
        sys.path.insert(0, str(MODULE.parent))
        import clients
        first = clients.new_client('First', [])
        second = clients.new_client('Second', [first])
        state = {'clients': [first, second], 'xhttp': {'domain': 'x.example.org', 'path': '/endpoint/'}}
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp) / 'subscriptions'
            with patch.object(clients, 'SUBSCRIPTION_ROOT', root), patch.object(clients.os, 'chown') as chown:
                clients.initialize_subscriptions(state, 123)
                folder1 = root / first['subscription_token']
                folder2 = root / second['subscription_token']
                self.assertEqual(root.stat().st_mode & 0o777, 0o750)
                self.assertEqual(folder1.stat().st_mode & 0o777, 0o750)
                self.assertEqual({p.name for p in folder1.iterdir()}, set(connections.SUBSCRIPTION_FILES))
                self.assertTrue(all(p.stat().st_mode & 0o777 == 0o640 for p in folder1.iterdir()))
                original = {p.name: (p.read_bytes(), p.stat().st_ino) for p in folder2.iterdir()}
                first['enabled'] = False
                clients.write_subscriptions(state, first, 123)
                self.assertFalse(folder1.exists())
                first['enabled'] = True
                clients.write_subscriptions(state, first, 123)
                self.assertTrue(folder1.exists())
                self.assertEqual(original, {p.name: (p.read_bytes(), p.stat().st_ino) for p in folder2.iterdir()})
                self.assertTrue(all(call.args[1:] == (0, 123) for call in chown.call_args_list))

    def test_imported_xhttp_uses_system_ca_only_in_test_copy(self):
        import copy
        probe = fixture('probe')
        xhttp = {'outbounds': [{'streamSettings': {'network': 'xhttp', 'security': 'tls',
                  'tlsSettings': {'serverName': 'x.example.test', 'fingerprint': 'firefox'}}}]}
        reality = {'outbounds': [{'streamSettings': {'network': 'tcp', 'security': 'reality',
                    'realitySettings': {'serverName': 'r.example.test'}}}]}
        original = copy.deepcopy(xhttp)
        result = probe.imported_xray_profile(xhttp)
        self.assertEqual(xhttp, original)
        self.assertTrue(result['outbounds'][0]['streamSettings']['tlsSettings']['useSystemCA'])
        self.assertNotIn('allowInsecure', result['outbounds'][0]['streamSettings']['tlsSettings'])
        self.assertEqual(probe.imported_xray_profile(reality), reality)

    def test_probe_failure_reports_safe_scenario_callsite_and_exit(self):
        from unittest.mock import patch
        probe = fixture('probe')
        with patch.object(probe.subprocess, 'run', return_value=subprocess.CompletedProcess([], 56)):
            with self.assertRaises(probe.ProbeFailure) as failure:
                probe.run('secret-token', scenario='imported Xray JSON XHTTP traffic')
        error = failure.exception
        self.assertEqual(error.scenario, 'imported Xray JSON XHTTP traffic')
        self.assertEqual(error.code, 56)
        self.assertGreater(error.line, 0)
        self.assertNotIn('secret-token', str(error))
        self.assertIn(f'probe.py:{error.line}', str(error))
        session = fixture('acceptance')
        private = b'secret-token\nLITE probe failure: scenario=imported Xray JSON XHTTP traffic line=321 exit=56\n'
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(session, 'WORK', Path(tmp)), \
                 patch.object(session, 'ssh', return_value=subprocess.CompletedProcess([], 1, b'', private)):
                with self.assertRaisesRegex(RuntimeError, r'imported Xray JSON XHTTP traffic at probe.py:321 \(exit 56\)') as reported:
                    session.require('private', 'transport')
                self.assertNotIn('secret-token', str(reported.exception))

    def test_security_apt_metadata_and_safe_failure_diagnostics(self):
        from unittest.mock import patch
        probe = fixture('probe')
        acceptance = fixture('acceptance')
        apt = (b'APT::Periodic::Enable "1" APT::Periodic::Update-Package-Lists "1" '
               b'APT::Periodic::Unattended-Upgrade "1" Automatic-Reboot "true" '
               b'Automatic-Reboot-WithUsers "true" Automatic-Reboot-Time "03:30" '
               b'origin=nginx,label=nginx,archive=stable')
        global_policy = (b' 500 https://nginx.org/packages/ubuntu resolute/nginx amd64 Packages\n'
                         b'     release o=nginx,a=stable,n=resolute,l=nginx,c=nginx,b=amd64\n')
        package_policy = b'nginx:\n Candidate: 1.30.8\n 500 https://nginx.org/packages/ubuntu resolute/nginx amd64 Packages\n'
        def verify(policy, package=package_policy):
            def command(*args, **kwargs):
                if args[:3] == ('fail2ban-client', 'get', 'sshd'):
                    result = {'maxretry': b'5', 'findtime': b'1800', 'bantime': b'604800'}[args[3]]
                elif args[:2] == ('systemctl', 'is-enabled'):
                    result = b'enabled'
                elif args[:2] == ('systemctl', 'show'):
                    result = b'loaded'
                elif args == ('fail2ban-client', '-d'):
                    result = b'nftables-multiport 2222'
                elif args == ('apt-config', 'dump'):
                    result = apt
                elif args[:2] == ('apt-config', 'shell'):
                    result = b"ENABLE='1'\nUPDATE='1'\nUPGRADE='1'\nREBOOT='true'\nUSERS='true'\nTIME='03:30'\n"
                elif args == ('apt-cache', 'policy'):
                    result = policy
                elif args == ('apt-cache', 'policy', 'nginx'):
                    result = package
                else:
                    result = b''
                return subprocess.CompletedProcess(args, 0, result)
            with patch.object(probe, 'run', side_effect=command), \
                 patch.object(probe.Path, 'read_text', side_effect=RuntimeError('past metadata')):
                probe.verify_security(True)
        with self.assertRaisesRegex(RuntimeError, 'past metadata'):
            verify(global_policy)
        with self.assertRaises(probe.ProbeFailure) as failure:
            verify(global_policy.replace(b'o=nginx', b'o=other'))
        self.assertIn('o=nginx', failure.exception.scenario)
        with self.assertRaises(probe.ProbeFailure) as failure:
            verify(global_policy.replace(b'n=resolute', b'n=other'))
        self.assertIn('codename', failure.exception.scenario)
        with self.assertRaises(probe.ProbeFailure) as failure:
            verify(global_policy, b'nginx: no nginx.org source')
        self.assertIn('package source', failure.exception.scenario)
        private = b'secret-token\nLITE probe failure: scenario=APT missing o=nginx line=549 exit=1\n'
        install_output = b'Security APT: FAILED: secret-token\n'
        summary = acceptance.installer_failure(install_output)
        self.assertIn('APT=FAILED', summary)
        self.assertNotIn('secret-token', summary)
        with tempfile.TemporaryDirectory() as tmp:
            with patch.object(acceptance, 'WORK', Path(tmp)), \
                 patch.object(acceptance, 'ssh', return_value=subprocess.CompletedProcess([], 1, b'', private)):
                with self.assertRaises(RuntimeError) as reported:
                    acceptance.require('private', 'security', security_output=install_output)
                self.assertIn('o=nginx', str(reported.exception))
                self.assertIn('APT=FAILED', str(reported.exception))
                self.assertNotIn('secret-token', str(reported.exception))

    def test_security_apt_values_use_effective_case_insensitive_keys(self):
        import os
        from unittest.mock import patch
        probe = fixture('probe')
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parts = root / 'parts'
            parts.mkdir()
            (parts / '10-earlier').write_text('APT::Periodic::enable "0";\n')
            (parts / '99-lite').write_text('''APT::Periodic::Enable "1";
APT::Periodic::Update-Package-Lists "1";
APT::Periodic::Unattended-Upgrade "1";
Unattended-Upgrade::Automatic-Reboot "true";
Unattended-Upgrade::Automatic-Reboot-WithUsers "true";
Unattended-Upgrade::Automatic-Reboot-Time "03:30";
Unattended-Upgrade::Origins-Pattern { "origin=nginx,label=nginx,archive=stable"; };
''')
            master = root / 'apt.conf'
            master.write_text(f'Dir::Etc::main "/dev/null";\nDir::Etc::parts "{parts}";\n')
            env = {**os.environ, 'APT_CONFIG': str(master)}
            def command(*args, **kwargs):
                if args[:1] == ('apt-config',):
                    return subprocess.run(args, env=env, capture_output=True, check=True)
                if args == ('apt-cache', 'policy'):
                    raise RuntimeError('past effective settings')
                if args[:3] == ('fail2ban-client', 'get', 'sshd'):
                    data = {'maxretry': b'5', 'findtime': b'1800', 'bantime': b'604800'}[args[3]]
                elif args[:2] == ('systemctl', 'is-enabled'):
                    data = b'enabled'
                elif args[:2] == ('systemctl', 'show'):
                    data = b'loaded'
                elif args == ('fail2ban-client', '-d'):
                    data = b'nftables-multiport 2222'
                else:
                    data = b''
                return subprocess.CompletedProcess(args, 0, data)
            with patch.object(probe, 'run', side_effect=command):
                with self.assertRaisesRegex(RuntimeError, 'past effective settings'):
                    probe.verify_security(True)
                settings = parts / '99-lite'
                settings.write_text(settings.read_text().replace('APT::Periodic::Enable "1";', 'APT::Periodic::Enable "0";'))
                with self.assertRaisesRegex(probe.ProbeFailure, 'APT::Periodic::Enable 1'):
                    probe.verify_security(True)

    def test_dot_fixture_order_has_no_sysinit_cycle(self):
        import os
        script = (Path(__file__).parent / 'fresh/run.sh').read_text()
        unit = script.split('cat > "$root/etc/systemd/system/lite-dot-fixture.service" <<\'UNIT\'\n', 1)[1].split('\nUNIT\n', 1)[0]
        with tempfile.TemporaryDirectory() as tmp:
            (Path(tmp) / 'lite-dot-fixture.service').write_text(unit + '\n')
            env = {**os.environ, 'SYSTEMD_UNIT_PATH': tmp + ':/usr/lib/systemd/system'}
            result = subprocess.run(['systemd-analyze', 'verify', 'lite-dot-fixture.service',
                                     'systemd-resolved.service', 'sysinit.target'],
                                    capture_output=True, text=True, env=env)
            self.assertEqual(result.returncode, 0, result.stderr)

    def test_fresh_guest_removes_docker_periodic_override(self):
        import os
        script = (Path(__file__).parent / 'fresh/run.sh').read_text()
        self.assertIn('etc/apt/apt.conf.d/docker-disable-periodic-update', script)
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            parts = root / 'parts'
            parts.mkdir()
            (parts / '99zz-xray-auto-lite').write_text('APT::Periodic::Enable "1";\n')
            docker_override = parts / 'docker-disable-periodic-update'
            docker_override.write_text('APT::Periodic::Enable "0";\n')
            master = root / 'apt.conf'
            master.write_text(f'Dir::Etc::main "/dev/null";\nDir::Etc::parts "{parts}";\n')
            env = {**os.environ, 'APT_CONFIG': str(master)}
            def value():
                return subprocess.check_output(['apt-config', 'shell', 'ENABLE', 'APT::Periodic::Enable'], env=env)
            self.assertEqual(value().strip(), b"ENABLE='0'")
            docker_override.unlink()
            self.assertEqual(value().strip(), b"ENABLE='1'")

    def test_boot_timeout_reports_only_safe_ordering_cycle_evidence(self):
        from unittest.mock import patch
        acceptance = fixture('acceptance')
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / 'initial boot.serial.private.log'
            path.write_bytes(b'secret-token\nFound ordering cycle lite-dot-fixture.service systemd-resolved.service\n')
            with patch.object(acceptance, 'WORK', Path(tmp)), \
                 patch.object(acceptance.time, 'monotonic', side_effect=[0, 181]):
                with self.assertRaises(RuntimeError) as failure:
                    acceptance.wait_ssh(None, 'initial boot')
            self.assertIn('ordering cycle', str(failure.exception))
            self.assertNotIn('secret-token', str(failure.exception))

    def test_reboot_rechecks_saved_subscription_bytes(self):
        import base64
        import json
        import tempfile
        from unittest.mock import patch
        probe = fixture('probe')
        state = {'clients': [{'name': 'Default'}]}
        payloads = [b'raw', b'json', b'clash']
        saved = {'state': state, 'uris': ['uri'], 'urls': ['url'],
                 'payloads': [base64.b64encode(item).decode() for item in payloads]}
        with tempfile.TemporaryDirectory() as tmp:
            snapshot = Path(tmp) / 'snapshot'
            snapshot.write_text(json.dumps(saved))
            with patch.object(probe, 'subscriptions', return_value=([], {}, payloads)) as retrieve:
                probe.verify_saved_subscriptions(snapshot, state, ('xhttp',))
                retrieve.assert_called_once_with(['uri'], ['url'], state, ('xhttp',))
            with patch.object(probe, 'subscriptions', return_value=([], {}, [b'changed', *payloads[1:]])):
                with self.assertRaises(AssertionError):
                    probe.verify_saved_subscriptions(snapshot, state, ('xhttp',))

    def test_guest_mihomo_dns_uses_fixture_and_restores_resolver(self):
        import socket
        import struct
        import tempfile
        from unittest.mock import patch
        probe = fixture('probe')
        dns = fixture('fixtures')
        question = (b'\x12\x34\x01\x00\x00\x01\x00\x00\x00\x00\x00\x00'
                    b'\x07reality\x04lite\x07example\x00\x00\x01\x00\x01')
        with tempfile.TemporaryDirectory() as tmp:
            resolver = Path(tmp) / 'resolv.conf'
            resolver.write_text('nameserver 192.0.2.1\n')
            with patch.dict(sys.modules, {'fixtures': dns}):
                with self.assertRaisesRegex(RuntimeError, 'fixture failure'):
                    with probe.mihomo_dns(resolver, ('127.0.0.1', 0)) as address:
                        self.assertEqual(resolver.read_text(), 'nameserver 127.0.0.1\n')
                        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                            sock.settimeout(2)
                            sock.sendto(question, address)
                            response = sock.recv(512)
                        self.assertEqual(struct.unpack_from('!H', response, 6)[0], 1)
                        self.assertEqual(response[-4:], socket.inet_aton('127.0.0.1'))
                        raise RuntimeError('fixture failure')
            self.assertEqual(resolver.read_text(), 'nameserver 192.0.2.1\n')
            target = Path(tmp) / 'stub'
            target.write_text('nameserver 127.0.0.53\n')
            resolver.unlink()
            resolver.symlink_to(target)
            with patch.dict(sys.modules, {'fixtures': dns}):
                with probe.mihomo_dns(resolver, ('127.0.0.1', 0)):
                    self.assertFalse(resolver.is_symlink())
                    self.assertEqual(target.read_text(), 'nameserver 127.0.0.53\n')
            self.assertTrue(resolver.is_symlink())
            self.assertEqual(resolver.readlink(), target)
            self.assertEqual(target.read_text(), 'nameserver 127.0.0.53\n')
