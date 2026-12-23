"""Focused tests for LITE update preparation and recovery."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/lite'))
import runtime
import update


class Update(unittest.TestCase):
    def test_missing_installation_does_not_download(self):
        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        with tempfile.TemporaryDirectory() as tmp, patch.object(update, 'STATE', Path(tmp) / 'missing'), \
             patch.object(update, 'download_geodata') as download, redirect_stdout(output):
            with self.assertRaisesRegex(RuntimeError, 'Installation'):
                update.update(Path(tmp), 'a' * 40, 'en', Path(tmp))
            download.assert_not_called()
        self.assertEqual(output.getvalue().count('PREPARATION'), 1)
        self.assertNotIn('▸ Preparation', output.getvalue())

    def test_wrong_identity_does_not_download(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            (root / 'state.json').write_text(json.dumps({'identity': 'other'}))
            with patch.object(update, 'STATE', root), patch.object(update, 'download_geodata') as download:
                with self.assertRaisesRegex(RuntimeError, 'identity'):
                    update.update(root, 'a' * 40, 'en', root)
                download.assert_not_called()

    def test_xray_version_reads_installed_binary(self):
        result = subprocess.CompletedProcess([], 0, stdout='Xray 26.11.9 (Xray, Penetrates Everything.)\n')
        with patch.object(update.subprocess, 'run', return_value=result):
            self.assertEqual(update.installed_version(), '26.11.9')

    def test_verification_rejects_exposed_state_directory(self):
        with tempfile.TemporaryDirectory() as tmp:
            state_dir = Path(tmp) / 'state'
            state_dir.mkdir(mode=0o755)
            with patch.object(update, 'STATE', state_dir), patch.object(update, 'active', return_value=True), \
                 patch.object(update, 'run'), patch.object(update, 'wait_xray'):
                with self.assertRaisesRegex(update.UpdateError, 'incorrect owner or permissions'):
                    update.verify_stack({'clients': []})

    def test_geodata_failure_never_changes_live_files_for_either_binary_choice(self):
        for current in (update.VERSION.removeprefix('v'), 'old-version'):
            with self.subTest(current=current), tempfile.TemporaryDirectory() as tmp:
                root = Path(tmp)
                state_dir, lib, stage = (root / name for name in ('state', 'lib', 'stage'))
                for directory in (state_dir, lib, stage):
                    directory.mkdir()
                state = {'identity': 'xray-auto-lite', 'clients': []}
                (state_dir / 'state.json').write_text(json.dumps(state))
                for name in ('xray', 'geoip.dat', 'geosite.dat'):
                    (lib / name).write_text('working ' + name)
                def extract(_archive, payload):
                    (payload / 'xray').write_text('candidate')
                def geodata(payload):
                    (payload / 'geoip.dat').write_text('new first database')
                    raise RuntimeError('second database failed')
                with patch.object(update, 'STATE', state_dir), patch.object(update, 'LIB', lib), \
                     patch.object(update, 'installed_version', return_value=current), \
                     patch.object(update, 'download') as download, \
                     patch.object(update, 'extract_xray', side_effect=extract) as checked_archive, \
                     patch.object(update, 'download_geodata', side_effect=geodata):
                    with self.assertRaisesRegex(RuntimeError, 'second database failed'):
                        update.update(root, 'a' * 40, 'en', stage)
                self.assertEqual(download.call_count, int(current == 'old-version'))
                self.assertEqual(checked_archive.call_count, int(current == 'old-version'))
                for name in ('xray', 'geoip.dat', 'geosite.dat'):
                    self.assertEqual((lib / name).read_text(), 'working ' + name)
                self.assertEqual(json.loads((state_dir / 'state.json').read_text()), state)

    def test_strict_rollback_restores_files_and_verifies(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / 'config'
            live.write_text('before')
            real = subprocess.run
            def command(args, **kwargs):
                if args[0] == 'systemctl':
                    return subprocess.CompletedProcess(args, 0)
                return real(args, **kwargs)
            with patch.object(runtime, 'active', return_value=True), \
                 patch.object(runtime, 'systemctl') as systemctl, patch.object(runtime.subprocess, 'run', side_effect=command):
                def verify(before):
                    self.assertEqual(live.read_text(), 'before')
                    self.assertTrue(before[runtime.SERVICE][0])
                with self.assertRaisesRegex(RuntimeError, 'application failed'):
                    with runtime.applying(root, [live], (runtime.SERVICE,), verify_rollback=verify):
                        live.write_text('after')
                        raise RuntimeError('application failed')
                self.assertNotIn(('daemon-reload',), [call.args for call in systemctl.call_args_list])
            self.assertEqual((root / 'previous' / '0').read_text(), 'before')

    def test_strict_rollback_restores_directory_contents_in_place(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / 'subscriptions'
            client = live / ('a' * 48)
            client.mkdir(parents=True)
            client.chmod(0o750)
            subscription = client / 'raw.txt'
            subscription.write_text('before')
            subscription.chmod(0o640)
            real = subprocess.run
            def command(args, **kwargs):
                if args[0] == 'systemctl':
                    return subprocess.CompletedProcess(args, 0)
                return real(args, **kwargs)
            with patch.object(runtime, 'active', return_value=True), \
                 patch.object(runtime, 'systemctl'), patch.object(runtime.subprocess, 'run', side_effect=command):
                def verify(_before):
                    self.assertTrue(client.is_dir())
                    self.assertEqual(client.stat().st_mode & 0o777, 0o750)
                    self.assertEqual(subscription.read_text(), 'before')
                    self.assertEqual(subscription.stat().st_mode & 0o777, 0o640)
                    self.assertFalse((client / 'new.txt').exists())
                with self.assertRaisesRegex(RuntimeError, 'application failed'):
                    with runtime.applying(root, [live], (runtime.SERVICE,), verify_rollback=verify):
                        subscription.write_text('after')
                        subscription.chmod(0o600)
                        client.chmod(0o700)
                        (client / 'new.txt').write_text('candidate')
                        raise RuntimeError('application failed')
            self.assertTrue(client.is_dir())
            self.assertEqual(client.stat().st_mode & 0o777, 0o750)
            self.assertEqual(subscription.read_text(), 'before')
            self.assertEqual(subscription.stat().st_mode & 0o777, 0o640)
            self.assertFalse((client / 'new.txt').exists())

    def test_strict_rollback_failure_retains_recovery_copy(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / 'config'
            live.write_text('before')
            real = subprocess.run
            def command(args, **kwargs):
                if args[0] == 'systemctl':
                    return subprocess.CompletedProcess(args, 0)
                return real(args, **kwargs)
            with patch.object(runtime, 'active', return_value=True), \
                 patch.object(runtime, 'systemctl'), patch.object(runtime.subprocess, 'run', side_effect=command):
                def verify(_before):
                    raise RuntimeError('fixture health failure')
                with self.assertRaises(runtime.RollbackUnverified):
                    with runtime.applying(root, [live], (runtime.SERVICE,), verify_rollback=verify):
                        live.write_text('after')
                        raise RuntimeError('application failed')
            self.assertEqual((root / 'previous' / '0').read_text(), 'before')

    def test_rollback_does_not_restart_untouched_nginx(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / 'config'
            live.write_text('before')
            real = subprocess.run
            def command(args, **kwargs):
                if args[0] == 'systemctl':
                    return subprocess.CompletedProcess(args, 0)
                return real(args, **kwargs)
            with patch.object(runtime, 'active', return_value=True), \
                 patch.object(runtime, 'systemctl') as systemctl, \
                 patch.object(runtime.subprocess, 'run', side_effect=command):
                with self.assertRaises(RuntimeError):
                    with runtime.applying(root, [live], ('nginx.service', runtime.SERVICE),
                                          verify_rollback=lambda _before: None,
                                          changed_services={runtime.SERVICE}):
                        live.write_text('after')
                        raise RuntimeError('failure')
            systemctl.assert_called_once_with('restart', runtime.SERVICE)

    def test_rollback_restores_an_untouched_service_that_stopped(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / 'config'
            live.write_text('before')
            running = {'nginx.service': True, runtime.SERVICE: True}
            real = subprocess.run
            def command(args, **kwargs):
                if args[0] == 'systemctl':
                    return subprocess.CompletedProcess(args, 0)
                return real(args, **kwargs)
            with patch.object(runtime, 'active', side_effect=lambda name: running[name]), \
                 patch.object(runtime, 'systemctl') as systemctl, \
                 patch.object(runtime.subprocess, 'run', side_effect=command):
                with self.assertRaises(RuntimeError):
                    with runtime.applying(root, [live], ('nginx.service', runtime.SERVICE),
                                          verify_rollback=lambda _before: None, changed_services=set()):
                        running['nginx.service'] = False
                        raise RuntimeError('failure')
            systemctl.assert_called_once_with('restart', 'nginx.service')

    def test_unverified_rollback_keeps_private_recovery_directory(self):
        from contextlib import redirect_stderr
        import io
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp) / 'recovery'
            stage.mkdir(mode=0o700)
            (stage / 'previous').mkdir()
            (stage / 'previous' / '0').write_text('previous state')
            handlers = {sig: signal.getsignal(sig) for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP)}
            try:
                with patch.object(update.tempfile, 'mkdtemp', return_value=str(stage)), \
                     patch.object(update, 'update', side_effect=runtime.RollbackUnverified('fixture')), \
                     patch.object(sys, 'argv', ['update.py', 'a' * 40, 'en', '(dev)']), redirect_stderr(io.StringIO()) as output:
                    self.assertEqual(update.main(), 1)
                self.assertIn('ROLLBACK UNVERIFIED', output.getvalue())
                self.assertEqual((stage / 'previous' / '0').read_text(), 'previous state')
                self.assertEqual(stage.stat().st_mode & 0o777, 0o700)
            finally:
                for sig, handler in handlers.items():
                    signal.signal(sig, handler)

    def test_signals_during_application_run_verified_rollback(self):
        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            with self.subTest(signal=sig):
                self.signal_fixture(sig)

    def signal_fixture(self, sig):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            live = root / 'config'
            live.write_text('before')
            real = subprocess.run
            def command(args, **kwargs):
                if args[0] == 'systemctl':
                    return subprocess.CompletedProcess(args, 0)
                return real(args, **kwargs)
            def interrupted(_signal, _frame):
                raise InterruptedError('terminated')
            previous = signal.signal(sig, interrupted)
            try:
                with patch.object(runtime, 'active', return_value=True), \
                     patch.object(runtime, 'systemctl'), patch.object(runtime.subprocess, 'run', side_effect=command):
                    def verify(_before):
                        self.assertEqual(live.read_text(), 'before')
                    with self.assertRaises(InterruptedError):
                        with runtime.applying(root, [live], (runtime.SERVICE,), verify_rollback=verify):
                            live.write_text('after')
                            os.kill(os.getpid(), sig)
            finally:
                signal.signal(sig, previous)
            self.assertEqual(live.read_text(), 'before')

    def test_apply_preserves_client_state_and_disabled_subscription(self):
        version = update.VERSION.removeprefix('v')
        output = self.apply_fixture(replace_binary=False, block_ru=False)
        self.assertIn('Project: v1.2.2 (aaaaaaa) → v1.2.3 (fffffff) — Updated', output)
        self.assertIn(f'Xray-core: {version} → {version} — No changes', output)
        self.assertIn('Geodata: old → new-release — Updated', output)
        self.assertIn('Update completed successfully.', output)

    def test_summary_uses_short_sha_and_neutral_status_for_dev_without_changes(self):
        version = update.VERSION.removeprefix('v')
        output = self.apply_fixture(replace_binary=False, language='ru',
                                    source_sha='c' * 40, target_sha='c' * 40,
                                    old_manager_version='(dev)', manager_version='(dev)',
                                    geodata_release='same-release', target_geodata='same-release')
        self.assertIn('Проект: ccccccc → ccccccc — Без изменений', output)
        self.assertIn(f'Xray-core: {version} → {version} — Без изменений', output)
        self.assertIn('Геобазы: same-release → same-release — Без изменений', output)
        self.assertIn('Обновление завершено успешно.', output)

    def test_apply_preserves_legacy_state_without_adding_a_ru_migration(self):
        self.apply_fixture(replace_binary=False, legacy=True)

    def test_apply_replaces_binary_only_after_archive_checksum_verification(self):
        major, minor, patch_number = update.VERSION.split('.')
        next_version = f'{major}.{minor}.{int(patch_number) + 1}'
        for pin in (update.VERSION, next_version):
            with self.subTest(pin=pin), patch.object(update, 'VERSION', pin):
                output = self.apply_fixture(replace_binary=True)
                self.assertIn(f'Xray-core: old-version → {pin[1:]} — Updated', output)

    def test_invalid_xray_candidate_does_not_mutate_installed_stack(self):
        self.apply_fixture(replace_binary=False, failure='xray')

    def test_invalid_nginx_candidate_does_not_mutate_installed_stack(self):
        self.apply_fixture(replace_binary=False, failure='nginx')

    def test_manager_rollback_restores_previous_version(self):
        self.apply_fixture(replace_binary=False, failure='verify')

    def apply_fixture(self, replace_binary, failure=None, block_ru=True, legacy=False, language='en',
                      source_sha='a' * 40, target_sha='f' * 40,
                      old_manager_version='v1.2.2', manager_version='v1.2.3',
                      geodata_release='old', target_geodata='new-release'):
        from contextlib import ExitStack, redirect_stdout
        from io import StringIO
        import hashlib
        from types import ModuleType, SimpleNamespace
        import zipfile
        import clients
        import install
        from http.server import SimpleHTTPRequestHandler, ThreadingHTTPServer
        from threading import Thread
        from config import xray_config
        from connections import subscription_payloads, subscription_urls
        import urllib.request

        with tempfile.TemporaryDirectory(dir='/tmp') as tmp, ExitStack() as stack:
            root = Path(tmp)
            names = ('STATE', 'LIB', 'RUNTIME', 'WEB', 'NGINX_HTTP', 'NGINX_STREAM',
                     'UNIT', 'TMPFILES', 'HOOK', 'MANAGER')
            locations = {name: root / name.lower() for name in names}
            for name in ('STATE', 'LIB', 'RUNTIME', 'WEB'):
                locations[name].mkdir()
            subroot = root / 'subscriptions'
            original_subroot = subroot
            subroot.mkdir(mode=0o755)
            (subroot / ('a' * 48)).mkdir(mode=0o755)
            (subroot / ('a' * 48) / 'raw.txt').write_text('vless://a@example.test:443\n')
            (subroot / ('a' * 48) / 'raw.txt').chmod(0o644)
            (subroot / ('a' * 48)).chmod(0o755)
            stage = root / 'stage'
            stage.mkdir()
            state = {'identity': 'xray-auto-lite', 'source_sha': source_sha, 'geodata_release': geodata_release,
                     'other': {'preserved': True}, 'profile': 'xhttp',
                     'clients': [{'name': 'on', 'uuid': 'a', 'enabled': True, 'subscription_token': 'a' * 48},
                                 {'name': 'off', 'uuid': 'b', 'enabled': False, 'subscription_token': 'b' * 48}],
                     'xhttp': {'domain': 'x.example.test', 'path': '/secret/',
                               'cover': {'template': 'A1', 'indices': [0, 0, 0, 0]}}}
            if not legacy:
                state['block_ru'] = block_ru
            if replace_binary:
                entry = state['clients'][0]
                urls = subscription_urls(state, entry)
                payloads = subscription_payloads(state, entry)
                active = subroot / entry['subscription_token']
                for name in ('raw.txt', 'clash.yaml'):
                    (active / name).write_text(payloads[name])
                old_profile = json.loads(payloads['xray.json'])
                old_profile['outbounds'][0]['settings'] = {'vnext': [{
                    'address': state['xhttp']['domain'], 'port': 443,
                    'users': [{'id': entry['uuid'], 'encryption': 'none'}],
                }]}
                (active / 'xray.json').write_text(json.dumps(old_profile))
            (locations['MANAGER']).write_text(f"MANAGER_VERSION='{old_manager_version}'\n")
            (locations['STATE'] / 'state.json').write_text(json.dumps(state))
            (locations['RUNTIME'] / 'config.json').write_text(json.dumps(xray_config(state)))
            for name in ('xray', 'geoip.dat', 'geosite.dat'):
                (locations['LIB'] / name).write_text('old')
            source = root / 'source'
            (source / 'assets/lite').mkdir(parents=True)
            (source / 'xray-latest.sh').write_text((Path(__file__).resolve().parents[1] / 'xray-latest.sh').read_text())
            (source / 'assets/lite/config.py').write_text('module')
            generate = ModuleType('generate')
            generate.selection = lambda _code, _indices: [0, 0, 0, 0]
            def cover(_code, target, _indices):
                target.mkdir(parents=True)
                (target / 'index.html').write_text('cover')
            generate.generate = cover
            check = ModuleType('check')
            check.check_site = lambda _path: ([], None, None)
            stack.enter_context(patch.dict(sys.modules, {'generate': generate, 'check': check}))
            for name, path in locations.items():
                stack.enter_context(patch.object(update, name, path))
            stack.enter_context(patch.object(clients, 'SUBSCRIPTION_ROOT', subroot))
            stack.enter_context(patch.object(update.os, 'chown', side_effect=lambda path, uid, gid: None))
            version = update.VERSION.removeprefix('v')
            stack.enter_context(patch.object(update, 'installed_version', side_effect=(
                'old-version' if replace_binary else version, version)))
            archive = root / 'fixture.zip'
            with zipfile.ZipFile(archive, 'w') as package:
                for name in ('xray', 'geoip.dat', 'geosite.dat'):
                    package.writestr(name, 'verified ' + name)
            digest = hashlib.sha256(archive.read_bytes()).hexdigest()
            stack.enter_context(patch.object(install, 'SHA256', digest))
            def download(_url, destination, **_kwargs):
                destination.write_bytes(archive.read_bytes())
            fetched = stack.enter_context(patch.object(update, 'download', side_effect=download))
            def geodata(payload):
                for name in ('geoip.dat', 'geosite.dat'):
                    (payload / name).write_text('new ' + name)
                return target_geodata
            stack.enter_context(patch.object(update, 'download_geodata', side_effect=geodata))
            stack.enter_context(patch.object(update, 'check_xray',
                                side_effect=RuntimeError('invalid Xray candidate') if failure == 'xray' else None))
            def nginx_candidate(folder, *_args):
                if failure == 'nginx':
                    raise RuntimeError('invalid Nginx candidate')
                paths = folder / 'http', folder / 'stream'
                for path in paths:
                    path.write_text('candidate')
                return paths
            stack.enter_context(patch.object(update, 'prepare_nginx', side_effect=nginx_candidate))
            stack.enter_context(patch.object(update.grp, 'getgrgid', return_value=SimpleNamespace(gr_name='nginx')))
            stack.enter_context(patch.object(update, 'systemctl'))
            def verify(_state, before=None):
                if failure == 'verify' and before is None:
                    raise RuntimeError('verification failure')
            stack.enter_context(patch.object(update, 'verify_stack', side_effect=verify))
            real_run = update.run
            def command(*args, **kwargs):
                if args[0] == 'nginx':
                    return None
                return real_run(*args, **kwargs)
            stack.enter_context(patch.object(update, 'run', side_effect=command))
            stack.enter_context(patch.object(runtime, 'active', return_value=True))
            real_subprocess = subprocess.run
            def process(args, **kwargs):
                if args[0] == 'systemctl':
                    return subprocess.CompletedProcess(args, 0)
                return real_subprocess(args, **kwargs)
            stack.enter_context(patch.object(runtime.subprocess, 'run', side_effect=process))
            if failure and failure != 'verify':
                with self.assertRaisesRegex(RuntimeError, 'invalid .* candidate'):
                    update.update(source, target_sha, language, stage)
                self.assertEqual(json.loads((locations['STATE'] / 'state.json').read_text()), state)
                for name in ('xray', 'geoip.dat', 'geosite.dat'):
                    self.assertEqual((locations['LIB'] / name).read_text(), 'old')
                self.assertFalse((stage / 'previous').exists())
                return
            class Quiet(SimpleHTTPRequestHandler):
                def log_message(self, *_args):
                    pass
            server = ThreadingHTTPServer(('127.0.0.1', 0),
                lambda *args, **kwargs: Quiet(*args, directory=str(original_subroot), **kwargs))
            worker = Thread(target=server.serve_forever)
            worker.start()
            address = f'http://127.0.0.1:{server.server_port}/{"a" * 48}/raw.txt'
            probes = []
            def probe():
                with urllib.request.urlopen(address) as response:
                    self.assertEqual(response.status, 200)
                    self.assertTrue(response.read())
                probes.append(True)
            real_publish_file = update.publish_file
            def publish(source_file, destination, *args, **kwargs):
                changed = real_publish_file(source_file, destination, *args, **kwargs)
                if changed and destination.is_relative_to(original_subroot):
                    probe()
                return changed
            real_remove = update.remove
            def remove(path):
                real_remove(path)
                if path == original_subroot:
                    probe()
            stack.enter_context(patch.object(update, 'publish_file', side_effect=publish))
            stack.enter_context(patch.object(update, 'remove', side_effect=remove))
            try:
                if failure == 'verify':
                    with self.assertRaisesRegex(RuntimeError, 'verification failure'):
                        update.update(source, target_sha, language, stage, manager_version)
                    self.assertEqual(locations['MANAGER'].read_text(), f"MANAGER_VERSION='{old_manager_version}'\n")
                    return
                output = StringIO()
                with redirect_stdout(output):
                    update.update(source, target_sha, language, stage, manager_version)
                manager = locations['MANAGER'].read_text()
                self.assertIn(f"MANAGER_VERSION='{manager_version}'", manager)
                self.assertIn('PROJECT_REF="${XRAY_AUTO_REF:-latest}"', manager)
                self.assertTrue(probes, 'subscription must be probed during publication')
            finally:
                server.shutdown()
                worker.join()
                server.server_close()
            new_state = json.loads((locations['STATE'] / 'state.json').read_text())
            expected = dict(state, source_sha=target_sha, geodata_release=target_geodata)
            self.assertEqual(new_state, expected)
            runtime_config = json.loads((locations['RUNTIME'] / 'config.json').read_text())
            self.assertEqual(runtime_config['routing']['rules'][0]['ip'],
                             ['geoip:private', 'geoip:ru'] if legacy or block_ru else ['geoip:private'])
            self.assertTrue((subroot / ('a' * 48) / 'raw.txt').is_file())
            self.assertFalse((subroot / ('b' * 48)).exists())
            if replace_binary:
                self.assertEqual(subscription_urls(new_state, new_state['clients'][0]), urls)
                self.assertEqual(json.loads((active / 'xray.json').read_text())['outbounds'][0]['settings'],
                                 {'address': state['xhttp']['domain'], 'port': 443,
                                  'id': entry['uuid'], 'encryption': 'none'})
                for name in ('raw.txt', 'clash.yaml'):
                    self.assertEqual((active / name).read_text(), payloads[name])
            self.assertEqual((locations['LIB'] / 'geoip.dat').read_text(), 'new geoip.dat')
            self.assertEqual((locations['LIB'] / 'geosite.dat').read_text(), 'new geosite.dat')
            self.assertEqual((locations['LIB'] / 'xray').read_text(), 'verified xray' if replace_binary else 'old')
            self.assertEqual(fetched.call_count, int(replace_binary))
            return output.getvalue()
