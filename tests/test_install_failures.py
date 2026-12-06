"""LITE failure paths adapted from the AUTO NGINX installer test fixtures."""
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from contextlib import redirect_stderr
import io
import json
import sys
import threading
import tempfile
import unittest
from unittest.mock import patch
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'assets/lite'))
import install
import runtime as lite_runtime


class InstallFailures(unittest.TestCase):
    def test_restore_uses_backup_state_when_current_state_is_corrupt(self):
        from contextlib import ExitStack, nullcontext, redirect_stdout
        from io import StringIO
        from types import ModuleType, SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            stage, source = root / 'stage', Path(__file__).resolve().parents[1]
            stage.mkdir()
            nginx = root / 'nginx'
            nginx.mkdir()
            main = nginx / 'nginx.conf'
            main.write_text('user nginx;\n')
            values = {'NGINX': nginx, 'NGINX_MAIN': main, 'NGINX_HTTP': nginx / 'http',
                      'NGINX_STREAM': nginx / 'stream', 'STATE': root / 'state',
                      'RUNTIME': root / 'runtime', 'UNIT': root / 'unit', 'TMPFILES': root / 'tmpfiles',
                      'LIB': root / 'lib', 'WEB': root / 'web', 'ACME': root / 'acme',
                      'HOOK': root / 'hook', 'MANAGER': root / 'manager',
                      'SUBSCRIPTION_ROOT': root / 'subscriptions'}
            values['STATE'].mkdir()
            (values['STATE'] / 'state.json').write_text('{corrupt')
            state = {'identity': 'xray-auto-lite', 'source_sha': '0' * 40, 'profile': 'xhttp',
                     'block_ru': False, 'enhanced_security': False, 'clients': [],
                     'xhttp': {'domain': 'x.example.test', 'path': '/saved-path/',
                               'certificate': 'kept-certificate',
                               'cover': {'template': 'B2', 'indices': [1, 2, 3, 4]}}}
            modules = {'generate': ModuleType('generate'), 'check': ModuleType('check')}
            modules['generate'].CODES = ['A1', 'A2', 'A3', 'B1', 'B2', 'B3']
            selected = []
            modules['generate'].selection = lambda code, indices: selected.append((code, indices)) or indices
            modules['generate'].generate = lambda _code, destination, _indices: destination.mkdir(parents=True)
            modules['check'].check_site = lambda _path: ([], None, None)
            output = StringIO()
            subscriptions = None
            contexts = [patch.multiple(install, **values),
                        patch.object(install, 'new_state', side_effect=AssertionError('Restore generated new state')),
                        patch.object(install, 'download'), patch.object(install, 'extract_xray'),
                        patch.object(install, 'download_geodata', return_value='current-release'),
                        patch.object(install, 'check_xray'), patch.object(install, 'apt'),
                        patch.object(install, 'install_nginx'), patch.object(install, 'firewall', return_value=True),
                        patch.object(install, 'apply_nginx'), patch.object(install, 'certificate'),
                        patch.object(install, 'service_files'), patch.object(install, 'wait_xray'),
                        patch.object(install, 'systemctl'), patch.object(install, 'initialize_subscriptions'),
                        patch.object(install, 'legacy_nginx_paths', side_effect=AssertionError('Restore ran legacy cleanup')),
                        patch.object(install, 'applying', return_value=nullcontext()),
                        patch.object(install, 'active', return_value=False),
                        patch.object(install.pwd, 'getpwnam', return_value=SimpleNamespace(pw_gid=123)),
                        patch.object(install.grp, 'getgrnam', return_value=SimpleNamespace(gr_gid=123)),
                        patch.object(install.os, 'chown'), patch.dict(sys.modules, modules),
                        patch.object(install, 'links', side_effect=AssertionError('Restore printed client links')),
                        patch.object(install, 'subscription_urls', side_effect=AssertionError('Restore printed subscriptions'))]
            with ExitStack() as stack:
                for context in contexts:
                    result = stack.enter_context(context)
                    if context is contexts[14]:
                        subscriptions = result
                stack.enter_context(redirect_stdout(output))
                install.install(source, 'a' * 40, {'xhttp': 'x.example.test'}, 'en', stage,
                                security=False, state=state)

            saved = json.loads((values['STATE'] / 'state.json').read_text())
            self.assertEqual(saved['clients'], [])
            self.assertEqual(saved['source_sha'], 'a' * 40)
            self.assertEqual(saved['geodata_release'], 'current-release')
            self.assertIs(saved['enhanced_security'], False)
            self.assertEqual(saved['xhttp']['cover'], {'template': 'B2', 'indices': [1, 2, 3, 4]})
            self.assertEqual(saved['xhttp']['certificate'], 'kept-certificate')
            self.assertEqual(selected, [('B2', '1:2:3:4')])
            self.assertIn('Restore completed.', output.getvalue())
            subscriptions.assert_called_once()

    def test_apt_stage_is_english_in_default_language(self):
        from contextlib import redirect_stdout
        from io import StringIO
        output = StringIO()
        with patch.object(install, 'run'), redirect_stdout(output):
            install.apt('install')
        self.assertIn('Install packages', output.getvalue())
        self.assertNotIn('Установка пакетов', output.getvalue())

    def test_prepare_nginx_validates_without_publishing(self):
        from types import SimpleNamespace

        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            main = stage / 'nginx.conf'
            main.write_text('events {}\nhttp {}\nstream {}\n')
            http, stream = stage / 'live-http', stage / 'live-stream'
            http.write_text('old http')
            stream.write_text('old stream')
            with patch.object(install, 'NGINX_MAIN', main), \
                 patch.object(install, 'NGINX_HTTP', http), \
                 patch.object(install, 'NGINX_STREAM', stream), \
                 patch.object(install, 'ipv6_available', return_value=False), \
                 patch.object(install.subprocess, 'run', return_value=SimpleNamespace(returncode=0)) as command, \
                 patch.object(install, 'systemctl') as systemctl:
                candidate_http, candidate_stream = install.prepare_nginx(stage, {}, True, set())
            self.assertTrue(candidate_http.is_file() and candidate_stream.is_file())
            self.assertEqual(http.read_text(), 'old http')
            self.assertEqual(stream.read_text(), 'old stream')
            self.assertEqual(main.read_text(), 'events {}\nhttp {}\nstream {}\n')
            self.assertEqual(command.call_args.args[0][:2], ['nginx', '-t'])
            systemctl.assert_not_called()

    def http_fixture(self, statuses):
        attempts = []

        class Handler(BaseHTTPRequestHandler):
            def do_GET(self):
                attempts.append(self.path)
                status = statuses[min(len(attempts) - 1, len(statuses) - 1)]
                body = b'fixture archive' if status == 200 else b'private response body'
                self.send_response(status)
                self.send_header('Content-Length', str(len(body)))
                self.send_header('Connection', 'close')
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, *_args):
                pass

        server = ThreadingHTTPServer(('127.0.0.1', 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(thread.join)
        self.addCleanup(server.shutdown)
        return f'http://127.0.0.1:{server.server_port}/asset', attempts

    def test_download_retries_temporary_http_then_succeeds(self):
        url, attempts = self.http_fixture([503, 200])
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / 'asset'
            install.download(url, target, component='Xray archive')
            self.assertEqual(len(attempts), 2)
            self.assertEqual(target.read_bytes(), b'fixture archive')

    def test_download_uses_two_retries_with_a_bounded_time_budget(self):
        with tempfile.TemporaryDirectory() as tmp, patch.object(install, 'run', return_value='200') as command:
            install.download('https://example.test/asset', Path(tmp) / 'asset', component='Xray archive')
        args, kwargs = command.call_args
        self.assertEqual(args[args.index('--retry') + 1], '2')
        self.assertEqual(args[args.index('--retry-max-time') + 1], '60')
        self.assertEqual(args[args.index('--max-time') + 1], '180')
        self.assertNotIn('--retry-all-errors', args)
        self.assertEqual(kwargs['label'], 'Download Xray archive')
        self.assertTrue(kwargs['capture_error'])

    def test_installer_emits_safe_download_failure_fields(self):
        error = install.DownloadError('Xray archive', 22, 503)
        stderr = io.StringIO()
        argv = ['install.py', 'a' * 40, 'en', '--security', 'no', '--block-ru', 'no', '--xhttp', 'x.example.test']
        with patch.object(sys, 'argv', argv), patch.object(install, 'install', side_effect=error) as call, \
             redirect_stderr(stderr):
            self.assertEqual(install.main(), 1)
        self.assertIs(call.call_args.kwargs['block_ru'], False)
        line = next(line for line in stderr.getvalue().splitlines() if line.startswith('LITE failure: '))
        failure = json.loads(line.removeprefix('LITE failure: '))
        self.assertEqual(failure['download'], {
            'component': 'Xray archive', 'curl_exit': 22, 'http_status': 503,
            'category': 'http_transient'})
        self.assertNotIn('https://', line)

    def test_download_does_not_retry_permanent_http_404(self):
        url, attempts = self.http_fixture([404])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(install.DownloadError) as caught:
                install.download(url, Path(tmp) / 'asset', component='Xray archive')
            self.assertEqual(len(attempts), 1)
            self.assertEqual(caught.exception.curl_exit, 22)
            self.assertEqual(caught.exception.http_status, 404)
            self.assertEqual(caught.exception.category, 'http_error')
            self.assertNotIn('private response body', str(caught.exception))

    def test_download_reports_exhausted_temporary_http_retries(self):
        url, attempts = self.http_fixture([503])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(install.DownloadError) as caught:
                install.download(url, Path(tmp) / 'asset', component='Xray archive')
            self.assertEqual(len(attempts), 3)
            self.assertEqual(caught.exception.http_status, 503)
            self.assertEqual(caught.exception.category, 'http_transient')

    def test_download_reports_network_failure_without_http_response(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), None)
        url = f'http://127.0.0.1:{server.server_port}/asset'
        server.server_close()
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(install.DownloadError) as caught:
                install.download(url, Path(tmp) / 'asset', component='Xray archive')
            self.assertIsNone(caught.exception.http_status)
            self.assertEqual(caught.exception.category, 'network')

    def test_security_choice_keeps_base_firewall_and_only_runs_security_when_selected(self):
        from contextlib import ExitStack, nullcontext, redirect_stdout
        from io import StringIO
        from types import ModuleType, SimpleNamespace
        import security

        source = Path(install.__file__).resolve().parents[2]
        for selected, security_ok, block_ru in ((False, True, True), (True, True, False), (True, False, True)):
            with self.subTest(selected=selected, security_ok=security_ok, block_ru=block_ru), tempfile.TemporaryDirectory() as tmp, ExitStack() as stack:
                root = Path(tmp)
                stage = root / 'stage'
                stage.mkdir()
                nginx = root / 'nginx'
                nginx.mkdir()
                main = nginx / 'nginx.conf'
                main.write_text('user nginx;\n')
                values = {'NGINX': nginx, 'NGINX_MAIN': main, 'NGINX_HTTP': nginx / 'http',
                          'NGINX_STREAM': nginx / 'stream', 'STATE': root / 'state',
                          'RUNTIME': root / 'runtime', 'UNIT': root / 'unit', 'TMPFILES': root / 'tmpfiles',
                          'LIB': root / 'lib', 'WEB': root / 'web', 'ACME': root / 'acme',
                          'HOOK': root / 'hook', 'MANAGER': root / 'manager',
                          'SUBSCRIPTION_ROOT': root / 'subscriptions'}
                for name, value in values.items():
                    stack.enter_context(patch.object(install, name, value))
                for name in ('download', 'extract_xray', 'apt', 'remove_legacy', 'install_nginx', 'check_xray',
                             'apply_nginx', 'certificate', 'service_files', 'wait_xray', 'systemctl',
                             'initialize_subscriptions'):
                    stack.enter_context(patch.object(install, name))
                stack.enter_context(patch.object(install, 'download_geodata', return_value='release'))
                new_state = stack.enter_context(patch.object(install, 'new_state', return_value={
                    'clients': [{'uuid': 'client', 'enabled': True}],
                    'xhttp': {'domain': 'x.example.test', 'path': '/endpoint/'}}))
                stack.enter_context(patch.object(install, 'legacy_nginx_paths', return_value=set()))
                stack.enter_context(patch.object(install, 'applying', return_value=nullcontext()))
                stack.enter_context(patch.object(install, 'active', return_value=False))
                stack.enter_context(patch.object(install.pwd, 'getpwnam', return_value=SimpleNamespace(pw_gid=123)))
                stack.enter_context(patch.object(install.grp, 'getgrnam', return_value=SimpleNamespace(gr_gid=123)))
                stack.enter_context(patch.object(install.os, 'chown'))
                stack.enter_context(patch.object(install, 'links', return_value=[]))
                subscription_url = 'https://x.example.test/sub/' + 'a' * 48 + '/raw.txt'
                stack.enter_context(patch.object(install, 'subscription_urls', return_value={'raw.txt': subscription_url}))
                firewall = stack.enter_context(patch.object(install, 'firewall', return_value=True))
                configure = stack.enter_context(patch.object(security, 'configure', return_value=security_ok))
                generate, check = ModuleType('generate'), ModuleType('check')
                generate.CODES = ['A1']
                generate.selection = lambda *args: []
                generate.generate = lambda code, destination, indices: destination.mkdir(parents=True)
                check.check_site = lambda path: ([], None, None)
                stack.enter_context(patch.dict(sys.modules, {'generate': generate, 'check': check}))
                if security_ok:
                    output = StringIO()
                    with redirect_stdout(output):
                        install.install(source, 'a' * 40, {'xhttp': 'x.example.test'}, 'en', stage,
                                        security=selected, block_ru=block_ru, manager_version='v1.2.3')
                    self.assertIn(subscription_url, output.getvalue())
                    saved_state = json.loads((values['STATE'] / 'state.json').read_text())
                    self.assertIs(saved_state['enhanced_security'], selected)
                    manager = values['MANAGER'].read_text()
                    self.assertIn("MANAGER_VERSION='v1.2.3'", manager)
                    self.assertIn('PROJECT_REF="${XRAY_AUTO_REF:-latest}"', manager)
                else:
                    with self.assertRaisesRegex(RuntimeError, 'proxy remains installed'):
                        install.install(source, 'a' * 40, {'xhttp': 'x.example.test'}, 'en', stage,
                                        security=selected, block_ru=block_ru)
                    self.assertTrue((values['RUNTIME'] / 'config.json').is_file())
                    self.assertTrue((values['STATE'] / 'state.json').is_file())
                firewall.assert_called_once()
                new_state.assert_called_once_with('a' * 40, {'xhttp': 'x.example.test'}, stage / 'xray-payload/xray',
                                                  block_ru=block_ru)
                self.assertEqual(configure.call_count, int(selected))

    def test_bad_geodata_stops_before_removing_previous_stack(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            with patch.object(install, 'download'), patch.object(install, 'extract_xray'), \
                 patch.object(install, 'new_state', return_value={}), \
                 patch.object(install, 'download_geodata', side_effect=RuntimeError('geosite.dat SHA256 mismatch')), \
                 patch.object(install, 'apt') as apt, patch.object(install, 'remove_legacy') as remove:
                with self.assertRaisesRegex(RuntimeError, 'geosite.dat SHA256 mismatch'):
                    install.install(stage, 'a' * 40, {'xhttp': 'x.example.test'}, 'en', stage)
                apt.assert_not_called()
                remove.assert_not_called()

    def test_geodata_uses_one_release_and_rejects_bad_checksum(self):
        import hashlib
        import json
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            urls = []
            def download(url, target, component=None, resolve_redirect=False):
                urls.append(url)
                if resolve_redirect:
                    return 'https://github.com/Loyalsoldier/v2ray-rules-dat/releases/tag/202612032204'
                if url.endswith('.sha256sum'):
                    name = target.name.removesuffix('.sha256sum')
                    digest = hashlib.sha256(name.encode()).hexdigest()
                    target.write_text(f'{digest}  {name}\n')
                else:
                    target.write_bytes(target.name.encode())
            with patch.object(install, 'download', side_effect=download):
                self.assertEqual(install.download_geodata(stage), '202612032204')
            self.assertEqual(len(urls), 5)
            self.assertEqual(urls[0], 'https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest')
            self.assertTrue(all('/202612032204/' in url for url in urls[1:]))
            def corrupt(url, target, component=None, resolve_redirect=False):
                result = download(url, target, component, resolve_redirect)
                if target.name == 'geoip.dat':
                    target.write_bytes(b'corrupt')
                return result
            with patch.object(install, 'download', side_effect=corrupt):
                with self.assertRaisesRegex(RuntimeError, 'geoip.dat.*SHA256'):
                    install.download_geodata(stage)
            def invalid(url, target, component=None, resolve_redirect=False):
                if resolve_redirect:
                    return 'https://github.com/Loyalsoldier/v2ray-rules-dat/releases/tag/not%20a%20tag'
                target.write_text('{}')
            with patch.object(install, 'download', side_effect=invalid):
                with self.assertRaisesRegex(ValueError, 'release.*tag'):
                    install.download_geodata(stage)

    def test_geodata_latest_uses_redirect_tag_without_rest_api(self):
        import hashlib
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            calls = []
            def download(url, target, component=None, resolve_redirect=False):
                calls.append(url)
                if resolve_redirect:
                    return 'https://github.com/Loyalsoldier/v2ray-rules-dat/releases/tag/202612042204'
                if url.endswith('.sha256sum'):
                    name = target.name.removesuffix('.sha256sum')
                    target.write_text(f'{hashlib.sha256(name.encode()).hexdigest()}  {name}\n')
                else:
                    target.write_bytes(target.name.encode())
            with patch.object(install, 'download', side_effect=download):
                self.assertEqual(install.download_geodata(stage), '202612042204')
            self.assertEqual(calls[0], 'https://github.com/Loyalsoldier/v2ray-rules-dat/releases/latest')
            self.assertFalse(any('api.github.com' in url for url in calls))
            self.assertEqual(len(calls), 5)
            self.assertTrue(all('/202612042204/' in url for url in calls[1:]))
            self.assertTrue((stage / 'geoip.dat').is_file() and (stage / 'geosite.dat').is_file())

    def test_geodata_redirect_keeps_retry_and_http_status_diagnostics(self):
        url, attempts = self.http_fixture([503])
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaises(install.DownloadError) as caught:
                install.download(url, Path(tmp) / 'latest', component='geodata release', resolve_redirect=True)
        self.assertEqual(len(attempts), 3)
        self.assertEqual(caught.exception.http_status, 503)
        self.assertEqual(caught.exception.curl_exit, 22)
        self.assertEqual(caught.exception.category, 'http_transient')

    def test_failed_or_corrupt_xray_download_cannot_reach_apt(self):
        for downloaded in (False, True):
            with self.subTest(downloaded=downloaded), tempfile.TemporaryDirectory() as tmp:
                stage = Path(tmp)

                def download(url, target, component=None):
                    if not downloaded:
                        raise RuntimeError('Download failed')
                    target.write_bytes(b'wrong archive')

                with patch.object(install, 'download', side_effect=download) as fetched, \
                     patch.object(install, 'apt') as apt, patch.object(install, 'remove_legacy') as remove:
                    with self.assertRaisesRegex(RuntimeError, 'SHA256 mismatch' if downloaded else 'Download'):
                        install.install(stage, 'a' * 40, {'xhttp': 'x.example.test'}, 'en', stage)
                    apt.assert_not_called()
                    remove.assert_not_called()
                    fetched.assert_called_once()
                    if downloaded:
                        self.assertEqual(list((stage / 'xray-payload').iterdir()), [])

    def test_invalid_staged_nginx_never_changes_active_files(self):
        state = {'xhttp': {'domain': 'x.example.test', 'path': '/endpoint/'}}
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            main = stage / 'live.conf'
            main.write_text('previous')
            with patch.object(install, 'NGINX_MAIN', main), patch.object(install, 'ipv6_available', return_value=False), \
                 patch.object(install.subprocess, 'run', return_value=install.subprocess.CompletedProcess([], 1, '', 'nginx -t rejected include')) as command, \
                 patch.object(install, 'systemctl') as systemctl:
                with self.assertRaisesRegex(RuntimeError, 'nginx -t'):
                    install.apply_nginx(stage, state, True, set())
                self.assertEqual(main.read_text(), 'previous')
                self.assertEqual(tuple(command.call_args.args[0][:3]), ('nginx', '-t', '-c'))
                systemctl.assert_not_called()

    def test_acme_failure_restores_config_and_service(self):
        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            original = stage / 'previous.conf'
            original.write_text('previous')
            new = stage / 'created.conf'
            real_run = install.run
            real_subprocess = install.subprocess.run

            def command(*args, **kwargs):
                if args[0] == 'certbot':
                    raise RuntimeError('ACME HTTP-01 failed')
                return real_run(*args, **kwargs)

            with patch.object(lite_runtime, 'active', return_value=True), patch.object(lite_runtime, 'systemctl') as systemctl, \
                 patch.object(install.subprocess, 'run') as proc, \
                 patch.object(install, 'run', side_effect=command):
                def hostless(*args, **kwargs):
                    if args[0][0] == 'systemctl':
                        return install.subprocess.CompletedProcess(args[0], 0)
                    return real_subprocess(*args, **kwargs)

                proc.side_effect = hostless
                with self.assertRaisesRegex(RuntimeError, 'ACME HTTP-01'):
                    with install.applying(stage, [original, new]):
                        original.write_text('bootstrap')
                        new.write_text('bootstrap')
                        install.certificate('x.example.test')
                self.assertEqual(original.read_text(), 'previous')
                self.assertFalse(new.exists())
                systemctl.assert_any_call('restart', 'nginx.service')

    def test_ufw_keeps_inactive_when_ssh_port_is_unconfirmed(self):
        def command(*args, **kwargs):
            if args[:2] == ('ufw', 'status'):
                return 'Status: inactive'
            if args[:2] == ('systemctl', 'show'):
                return 'unknown endpoint'
            return None

        with patch.object(install, 'run', side_effect=command) as run, patch.object(install, 'active', return_value=True):
            self.assertFalse(install.firewall())
            self.assertNotIn(('ufw', '--force', 'enable'), [c.args for c in run.call_args_list])
        self.assertEqual(install.ssh_ports('192.0.2.1 55555 192.0.2.2 2222', '[::]:22 (Stream)', ''), [22, 2222])
        self.assertEqual(install.ssh_ports('', None, 'port 2222\n'), [2222])

    def test_historical_nginx_vhost_and_router_are_retired(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            for directory in ('sites-available', 'sites-enabled', 'stream-enabled'):
                (root / directory).mkdir()
            (root / 'stream-enabled/stream.conf').write_text('upstream xray {\n server 127.0.0.1:8443;\n}\n')
            managed = root / 'sites-available/old.example.test'
            managed.write_text('server { include /etc/nginx/snippets/includes.conf; }\n')
            enabled = root / 'sites-enabled' / managed.name
            enabled.symlink_to(managed)
            foreign = root / 'sites-enabled/foreign.conf'
            foreign.write_text('server { listen 8080; return 204; }\n')
            with patch.object(install, 'NGINX', root):
                self.assertEqual(install.legacy_nginx_paths(),
                                 {enabled, root / 'stream-enabled/stream.conf'})
            self.assertTrue(foreign.is_file())

    def test_nginx_main_keeps_live_custom_include(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            original = root / 'nginx.conf'
            include = root / 'admin-http.inc'
            include.write_text('server { listen 8080; return 204; }\n')
            original.write_text(f'worker_processes 2;\nevents {{}}\nhttp {{\n include {include};\n}}\n'
                                'stream { include /etc/nginx/stream-enabled/*.conf; }\n')
            with patch.object(install, 'NGINX', root), patch.object(install, 'NGINX_MAIN', original):
                rendered = install.nginx_main(root / 'lite-http.inc', root / 'lite-stream.inc', {root / 'stream-enabled/stream.conf'})
            self.assertIn(f'http {{\n include {root / "lite-http.inc"};\n\n include {include};', rendered)
            self.assertIn('worker_processes 2;', rendered)
            self.assertIn('include /etc/nginx/stream-enabled/*.conf;', rendered)
            self.assertEqual(rendered.count('stream {'), 1)

    def test_rollback_stops_and_disables_new_xray_before_deleting_unit(self):
        for existing in (False, True):
            with self.subTest(existing=existing), tempfile.TemporaryDirectory() as tmp:
                stage = Path(tmp)
                unit, runtime, uds = (stage / name for name in ('unit', 'runtime', 'uds'))
                if existing:
                    unit.write_text('old unit')
                    runtime.write_text('old config')
                    uds.mkdir()
                live = enabled = existing
                real_run = install.subprocess.run

                def command(args, **kwargs):
                    if args[0] != 'systemctl':
                        return real_run(args, **kwargs)
                    status = 1
                    if args[1] == 'is-enabled':
                        status = 0 if args[-1] == install.SERVICE and enabled else 1
                    if args[1] == 'cat':
                        status = 0 if args[-1] == install.SERVICE and unit.exists() else 1
                    return install.subprocess.CompletedProcess(args, status)

                def systemctl(action, *args):
                    nonlocal live, enabled
                    if args != (install.SERVICE,):
                        return
                    if action == 'stop':
                        self.assertTrue(unit.exists() and runtime.exists())
                        live = False
                        (uds / 'live.sock').unlink(missing_ok=True)
                    if action == 'disable':
                        self.assertTrue(unit.exists())
                        enabled = False
                    if action in ('start', 'restart'):
                        self.assertEqual(runtime.read_text(), 'old config')
                        live = True
                    if action == 'enable':
                        enabled = True

                with patch.object(lite_runtime, 'UNIT', unit), patch.object(lite_runtime, 'SOCKET_DIR', uds, create=True), \
                     patch.object(lite_runtime, 'active', side_effect=lambda name: name == install.SERVICE and live), \
                     patch.object(lite_runtime, 'systemctl', side_effect=systemctl), \
                     patch.object(install.subprocess, 'run', side_effect=command):
                    with self.assertRaisesRegex(RuntimeError, 'TLS rejected'):
                        with install.applying(stage, [unit, runtime]):
                            unit.write_text('new unit')
                            runtime.write_text('new config')
                            uds.mkdir(exist_ok=True)
                            (uds / 'live.sock').touch()
                            live = enabled = True
                            raise RuntimeError('TLS rejected')
                self.assertEqual((live, enabled), (existing, existing))
                self.assertFalse((uds / 'live.sock').exists())
                self.assertEqual((unit.exists(), runtime.exists()), (existing, existing))

    def test_xray_unit_restarts_on_failure(self):
        with tempfile.TemporaryDirectory() as tmp:
            unit = Path(tmp) / 'xray.service'
            with patch.object(install, 'UNIT', unit), patch.object(install, 'TMPFILES', Path(tmp) / 'tmpfiles'), \
                 patch.object(install, 'run'), patch.object(install, 'systemctl'):
                install.service_files(True)
            self.assertIn('Restart=on-failure\n', unit.read_text())
            self.assertNotIn('StandardError=null', unit.read_text())
            self.assertIn(f'ExecStartPre=/usr/bin/rm -f -- {install.SOCKET_DIR}/xhttp.sock\n', unit.read_text())

    def test_rollback_error_does_not_replace_install_error(self):
        from contextlib import redirect_stderr
        from io import StringIO

        with tempfile.TemporaryDirectory() as tmp:
            stage = Path(tmp)
            unit = stage / 'xray.service'
            stderr = StringIO()

            def systemctl(action, *args):
                if action == 'disable':
                    raise RuntimeError('cannot remove enablement')

            with patch.object(lite_runtime, 'UNIT', unit), patch.object(lite_runtime, 'SOCKET_DIR', stage / 'uds'), \
                 patch.object(lite_runtime, 'active', return_value=False), \
                 patch.object(lite_runtime, 'systemctl', side_effect=systemctl), \
                 patch.object(install.subprocess, 'run', return_value=install.subprocess.CompletedProcess([], 1)), \
                 redirect_stderr(stderr):
                with self.assertRaisesRegex(RuntimeError, 'TLS original error'):
                    with install.applying(stage, [unit]):
                        unit.touch()
                        raise RuntimeError('TLS original error')
            self.assertFalse(unit.exists())
            self.assertIn('disable xray-auto-lite.service: cannot remove enablement', stderr.getvalue())

    def test_install_runner_gives_child_eof_instead_of_menu_input(self):
        probe = ('import sys; sys.path.insert(0, sys.argv[1]); import install; '
                 'install.run(sys.executable, "-c", "import sys; sys.exit(17 if sys.stdin.read() else 0)")')
        result = install.subprocess.run([sys.executable, '-c', probe, str(Path(install.__file__).parent)],
                                        input='2\n0\n', text=True, capture_output=True, timeout=5)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_acme_webroot_creates_missing_var_www(self):
        from contextlib import ExitStack
        from types import SimpleNamespace

        source = Path(install.__file__).resolve().parents[2]
        with tempfile.TemporaryDirectory() as disk, ExitStack() as cleanup:
            root = Path(disk)
            webroot = root / 'var/www/xray-auto-lite-acme'
            nginx = root / 'nginx'
            nginx.mkdir()
            main = nginx / 'nginx.conf'
            main.write_text('user nginx;\n')
            for name, value in {'ACME': webroot, 'NGINX': nginx, 'NGINX_MAIN': main}.items():
                cleanup.enter_context(patch.object(install, name, value))
            for name in ('download', 'download_geodata', 'extract_xray', 'apt', 'remove_legacy', 'install_nginx', 'save_state'):
                cleanup.enter_context(patch.object(install, name))
            cleanup.enter_context(patch.object(install, 'firewall', return_value=True))
            cleanup.enter_context(patch.object(install.pwd, 'getpwnam', return_value=SimpleNamespace(pw_gid=123)))
            cleanup.enter_context(patch.object(install.os, 'chown'))
            cleanup.enter_context(patch.object(install.subprocess, 'run', return_value=SimpleNamespace(returncode=0)))
            cleanup.enter_context(patch.object(install, 'legacy_nginx_paths', side_effect=RuntimeError('webroot prepared')))
            with self.assertRaisesRegex(RuntimeError, 'webroot prepared'):
                install.install(source, 'a' * 40, {'xhttp': 'x.example.test'}, 'en', root)
            self.assertTrue(webroot.is_dir())

    def test_client_failure_restores_runtime_state_and_subscriptions(self):
        import clients
        from unittest.mock import patch
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            runtime_dir, state_dir, subs = (root / name for name in ('runtime', 'state', 'subscriptions'))
            for path in (runtime_dir, state_dir, subs):
                path.mkdir()
            runtime_file = runtime_dir / 'config.json'
            state_file = state_dir / 'state.json'
            runtime_file.write_text('old runtime')
            state_file.write_text('old state')
            (subs / 'old').write_text('old subscription')
            state = {'clients': [{'name': 'Client', 'uuid': 'a', 'enabled': True,
                                  'subscription_token': 'a' * 48}],
                     'xhttp': {'domain': 'x.example.test', 'path': '/endpoint/'}}
            real_run = lite_runtime.subprocess.run
            def command(args, **kwargs):
                if args[0] == 'systemctl':
                    return lite_runtime.subprocess.CompletedProcess(args, 0)
                return real_run(args, **kwargs)
            with patch.object(clients, 'RUNTIME', runtime_dir), patch.object(clients, 'STATE', state_dir), \
                 patch.object(clients, 'SUBSCRIPTION_ROOT', subs), patch.object(clients, 'check_xray'), \
                 patch.object(clients, 'systemctl') as client_systemctl, \
                 patch.object(clients, 'wait_xray', side_effect=RuntimeError('listener failure')), \
                 patch.object(lite_runtime, 'active', return_value=True), \
                 patch.object(lite_runtime, 'systemctl') as rollback_systemctl, \
                 patch.object(lite_runtime.subprocess, 'run', side_effect=command), \
                 patch.object(clients.os, 'chown'):
                with self.assertRaisesRegex(RuntimeError, 'listener failure'):
                    clients.apply_client(state, state['clients'][0])
            self.assertEqual(runtime_file.read_text(), 'old runtime')
            self.assertEqual(state_file.read_text(), 'old state')
            self.assertEqual((subs / 'old').read_text(), 'old subscription')
            client_systemctl.assert_called_once_with('restart', clients.SERVICE)
            self.assertTrue(all(call.args[-1] == clients.SERVICE for call in rollback_systemctl.call_args_list))
