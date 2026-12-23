"""Private acceptance probes, executed only inside the guest."""
from contextlib import contextmanager
from copy import deepcopy
import inspect
import hashlib
import base64
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import os
import pwd
import pty
import queue
import re
import select
from pathlib import Path
import socket
import ssl
import subprocess
import sys
import tempfile
import threading
import time
import uuid
import zipfile
from urllib.parse import parse_qs, urlsplit, urlunsplit
from urllib.request import build_opener, ProxyHandler
from urllib.error import HTTPError

STATE = Path('/etc/xray-auto-lite/state.json')
XRAY = '/usr/local/lib/xray-auto-lite/xray'
UNIT = 'xray-auto-lite.service'
ISSUER = '/root/lite/issuer.crt'
FIXTURE_IP = '93.184.216.34'
FOREIGN = {
    '/etc/nginx/stream-sni.d/telemt-web-manager.conf': 'foreign.lite.example twm_frontend;\n',
    '/etc/nginx/stream-upstreams.d/telemt-web-manager.conf':
        'upstream twm_frontend { server 127.0.0.1:7444; }\n',
}
FOREIGN_CERT = Path('/etc/letsencrypt/live/foreign-fixture/cert.pem')


class ProbeFailure(RuntimeError):
    def __init__(self, scenario, line, code):
        self.scenario, self.line, self.code = scenario, line, code
        super().__init__(f'{scenario} at probe.py:{line} (exit {code})')


def run(*args, data=None, check=True, env=None, scenario=None, timeout=100):
    result = subprocess.run(args, input=data, capture_output=True, timeout=timeout, check=False, env=env)
    if check and result.returncode:
        caller = inspect.currentframe().f_back
        raise ProbeFailure(scenario or caller.f_code.co_name, caller.f_lineno, result.returncode)
    return result


def seed():
    for name, value in FOREIGN.items():
        path = Path(name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(value)
    FOREIGN_CERT.parent.mkdir(parents=True)
    run('openssl', 'req', '-x509', '-newkey', 'rsa:2048', '-nodes', '-days', '2',
        '-keyout', str(FOREIGN_CERT.parent / 'privkey.pem'), '-out', str(FOREIGN_CERT),
        '-subj', '/CN=foreign.lite.example',
        '-addext', 'subjectAltName=DNS:foreign.lite.example')
    FOREIGN_CERT.with_suffix('.sha256').write_text(hashlib.sha256(FOREIGN_CERT.read_bytes()).hexdigest())
    nginx = Path('/etc/nginx')
    for name in ('sites-available', 'sites-enabled', 'stream-enabled', 'snippets'):
        (nginx / name).mkdir(exist_ok=True)
    (nginx / 'admin-http.inc').write_text('server { listen 127.0.0.1:18088; return 200 "foreign active"; }\n')
    (nginx / 'nginx.conf').write_text(
        'user nginx;\nworker_processes 2;\npid /run/nginx.pid;\nevents {}\n'
        'http {\n include /etc/nginx/mime.types;\n include admin-http.inc;\n include sites-enabled/*;\n}\n'
        'stream { include /etc/nginx/stream-enabled/*.conf; }\n')
    managed = nginx / 'sites-available/old.lite.example'
    managed.write_text('server { listen 127.0.0.1:18089; include /etc/nginx/snippets/includes.conf; }\n')
    (nginx / 'sites-enabled' / managed.name).symlink_to(managed)
    (nginx / 'snippets/includes.conf').write_text('return 200 "old managed";\n')
    (nginx / 'stream-enabled/stream.conf').write_text('upstream xray {\n server 127.0.0.1:8443;\n}\n')


def tls(domain, *, h2=False):
    context = ssl.create_default_context(cafile=ISSUER)
    if h2:
        context.set_alpn_protocols(['h2'])
    try:
        with socket.create_connection(('127.0.0.1', 443), timeout=10) as conn:
            with context.wrap_socket(conn, server_hostname=domain) as conn:
                if h2:
                    assert conn.selected_alpn_protocol() == 'h2'
                return conn.getpeercert()['serialNumber']
    except ssl.SSLError as error:
        reason = error.reason if error.reason and re.fullmatch(r'[A-Z0-9_]+', error.reason) else 'unknown'
        code = getattr(error, 'verify_code', 1)
        raise ProbeFailure(f'TLS handshake {reason}', inspect.currentframe().f_back.f_lineno, code) from None
    except OSError as error:
        raise ProbeFailure('TLS connection failure', inspect.currentframe().f_back.f_lineno,
                           error.errno or 1) from None


def verify_twpm_sni_route():
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    context.load_cert_chain(FOREIGN_CERT, FOREIGN_CERT.parent / 'privkey.pem')
    server_names = []
    context.set_servername_callback(lambda _socket, name, _context: server_names.append(name))
    listener = socket.socket()
    listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    listener.bind(('127.0.0.1', 7444))
    listener.listen(1)
    listener.settimeout(10)
    result = queue.Queue()

    def serve():
        try:
            connection, _ = listener.accept()
            with connection:
                connection.settimeout(10)
                proxy = bytearray()
                while not proxy.endswith(b'\r\n'):
                    byte = connection.recv(1)
                    assert byte
                    proxy.extend(byte)
                    assert len(proxy) <= 108
                assert proxy.startswith((b'PROXY TCP4 ', b'PROXY TCP6 '))
                with context.wrap_socket(connection, server_side=True) as tls_connection:
                    request = bytearray()
                    while b'\r\n\r\n' not in request:
                        request.extend(tls_connection.recv(4096))
                        assert len(request) <= 16384
                    assert request.startswith(b'GET / HTTP/')
                    assert b'Host: foreign.lite.example\r\n' in request
                    assert server_names == ['foreign.lite.example']
                    body = b'fixture backend'
                    tls_connection.sendall(
                        b'HTTP/1.1 200 OK\r\nContent-Length: ' + str(len(body)).encode()
                        + b'\r\nConnection: close\r\n\r\n' + body)
            result.put(None)
        except BaseException as error:
            result.put(error)
        finally:
            listener.close()

    backend = threading.Thread(target=serve, daemon=True)
    backend.start()
    try:
        response = run('curl', '--noproxy', '*', '--connect-timeout', '5', '--max-time', '12',
                       '--resolve', 'foreign.lite.example:443:127.0.0.1',
                       '--cacert', str(FOREIGN_CERT), '-fsS',
                       'https://foreign.lite.example/', scenario='foreign SNI HTTPS route')
        backend.join(timeout=13)
        assert not backend.is_alive(), 'PROXY-aware HTTPS backend did not finish'
        backend_result = result.get_nowait()
        if backend_result is not None:
            raise RuntimeError('PROXY-aware HTTPS backend failed')
        assert response.stdout == b'fixture backend'
    finally:
        listener.close()


def cover(domain, role):
    curl = ('curl', '--noproxy', '*', '--silent', '--show-error', '--max-time', '10',
            '--resolve', f'{domain}:443:127.0.0.1', '--cacert', ISSUER)
    for path in ('/', '/static/site.css'):
        assert run(*curl, '-f', f'https://{domain}{path}').stdout
    missing = run(*curl, '-w', '\n%{http_code}', f'https://{domain}/missing-ci-page').stdout
    custom = run(*curl, '-f', f'https://{domain}/404.html').stdout
    assert missing == custom + b'\n404'
    headers = run('curl', '--noproxy', '*', '-fsSI', '--resolve', f'{domain}:80:127.0.0.1',
                  f'http://{domain}/').stdout.lower()
    assert f'location: https://{domain}/'.encode() in headers
    public = Path('/var/www/xray-auto-lite') / role
    section = next(entry.name for entry in sorted(public.iterdir())
                   if entry.is_dir() and (entry / 'index.html').is_file())
    headers = run(*curl, '-I', f'https://{domain}/{section}').stdout.lower()
    assert f'location: /{section}/'.encode() in headers


def outbound(uri, role, wrong_uuid=False):
    parsed = urlsplit(uri)
    query = parse_qs(parsed.query, strict_parsing=True)
    def param(key):
        value, = query[key]
        return value

    assert parsed.scheme == 'vless' and parsed.port == 443
    assert parsed.hostname == f'{role}.lite.example' and param('sni') == parsed.hostname
    settings = {'address': parsed.hostname, 'port': parsed.port,
                'id': str(uuid.uuid4() if wrong_uuid else uuid.UUID(parsed.username)),
                'encryption': param('encryption')}
    assert settings['encryption'] == 'none' and param('fp') == 'firefox'
    stream = {'network': param('type'), 'security': param('security')}
    if role == 'reality':
        assert (stream['network'], stream['security']) == ('tcp', 'reality')
        settings['flow'] = param('flow')
        assert settings['flow'] == 'xtls-rprx-vision'
        stream['realitySettings'] = {'serverName': param('sni'), 'fingerprint': param('fp'),
                                     'password': param('pbk'), 'shortId': param('sid')}
    else:
        assert (stream['network'], stream['security']) == ('xhttp', 'tls')
        assert (param('alpn'), param('mode')) == ('h2', 'stream-one')
        stream['tlsSettings'] = {'serverName': param('sni'), 'fingerprint': param('fp'),
                                 'alpn': param('alpn').split(','),
                                 'certificates': [{'certificateFile': ISSUER, 'usage': 'verify'}]}
        stream['xhttpSettings'] = {'path': param('path'), 'mode': param('mode')}
    return {'protocol': parsed.scheme, 'streamSettings': stream, 'settings': settings}


def client_error(output):
    if b'VLESS outbound "settings.vnext"' in output:
        return 'removed VLESS settings.vnext'
    if b'address already in use' in output:
        return 'listener address already in use'
    if b'failed to load config' in output:
        return 'configuration rejected'
    return 'process exited before SOCKS listener'


@contextmanager
def socks_client(command, port, scenario):
    with tempfile.TemporaryFile() as log:
        process = subprocess.Popen(command, stdout=log, stderr=subprocess.STDOUT)
        try:
            for _ in range(50):
                code = process.poll()
                if code is not None:
                    log.seek(0)
                    raise ProbeFailure(f'{scenario}: {client_error(log.read())}',
                                       inspect.currentframe().f_lineno, abs(code) or 1)
                try:
                    with socket.create_connection(('127.0.0.1', port), timeout=1):
                        break
                except ConnectionRefusedError:
                    time.sleep(.1)
            else:
                raise ProbeFailure(f'{scenario}: SOCKS listener timeout', inspect.currentframe().f_lineno, 1)
            yield ('curl', '-fsS', '--max-time', '12', '--noproxy', '',
                   '--proxy', f'socks5h://127.0.0.1:{port}', f'http://{FIXTURE_IP}:18081/')
        finally:
            process.terminate()
            process.wait(timeout=10)


@contextmanager
def client(uri, role, wrong_uuid=False):
    with socket.socket() as reserve:
        reserve.bind(('127.0.0.1', 0))
        port = reserve.getsockname()[1]
    config = {'log': {'loglevel': 'none'}, 'inbounds': [{
        'listen': '127.0.0.1', 'port': port, 'protocol': 'socks'}],
        'outbounds': [outbound(uri, role, wrong_uuid)]}
    with tempfile.NamedTemporaryFile(mode='w', suffix='.json') as out:
        json.dump(config, out)
        out.flush()
        with socks_client([XRAY, 'run', '-config', out.name], port, f'{role.upper()} Xray URI client') as curl:
            yield curl


def subscriptions(uris, urls, state, roles):
    opener = build_opener(ProxyHandler({}))
    selected = state['xhttp']['domain'] if 'xhttp' in state else state['reality']['domain']
    expected_types = ('text/plain', 'application/json', 'application/yaml')
    data = []
    for url, expected_type in zip(urls, expected_types, strict=True):
        parsed = urlsplit(url)
        assert parsed.scheme == 'https' and parsed.hostname == selected
        with opener.open(url, timeout=10) as response:
            assert response.status == 200
            assert response.headers.get_content_type() == expected_type
            assert response.headers['Cache-Control'] == 'no-store'
            data.append(response.read())
        http_url = urlunsplit(('http', parsed.netloc, parsed.path, '', ''))
        try:
            opener.open(http_url, timeout=10)
        except HTTPError as error:
            assert error.code == 404
        else:
            raise AssertionError('HTTP subscription was accessible')
        if len(roles) == 2:
            other = state['reality']['domain']
            other_url = urlunsplit(('https', other, parsed.path, '', ''))
            try:
                opener.open(other_url, timeout=10)
            except HTTPError as error:
                assert error.code == 404
            else:
                raise AssertionError('Subscription accessible on other hostname')
    assert base64.b64decode(data[0]).decode().splitlines() == uris
    profiles = json.loads(data[1])
    assert isinstance(profiles, list) == (len(roles) == 2)
    if isinstance(profiles, dict):
        profiles = [profiles]
    clash = json.loads(data[2])
    assert len(profiles) == len(clash['proxies']) == len(roles)
    return profiles, clash, data


def imported_xray_profile(profile):
    profile = deepcopy(profile)
    stream = profile['outbounds'][0]['streamSettings']
    if stream['network'] == 'xhttp':
        stream['tlsSettings']['useSystemCA'] = True
    return profile


@contextmanager
def imported_client(binary, config, port):
    with tempfile.TemporaryDirectory(prefix='lite-import-') as directory:
        path = Path(directory) / 'config.json'
        path.write_text(json.dumps(config))
        path.chmod(0o600)
        if binary == XRAY:
            role = 'XHTTP' if config['outbounds'][0]['streamSettings']['network'] == 'xhttp' else 'REALITY'
            scenario = f'{role} Xray JSON client'
            validation = run(binary, 'run', '-test', '-config', str(path), check=False)
            if validation.returncode:
                reason = client_error(validation.stdout + validation.stderr)
                raise ProbeFailure(f'{scenario} validation: {reason}', inspect.currentframe().f_lineno,
                                   abs(validation.returncode))
            command = [binary, 'run', '-config', str(path)]
        else:
            scenario = 'imported Mihomo client'
            run(binary, '-t', '-d', directory, '-f', str(path), scenario='imported Mihomo validation')
            command = [binary, '-d', directory, '-f', str(path)]
        with socks_client(command, port, scenario) as curl:
            yield curl


def lifecycle(default_uris, default_urls, before, roles):
    master, slave = pty.openpty()
    process = subprocess.Popen(['/usr/local/sbin/xray-auto-lite'], stdin=slave, stdout=slave, stderr=slave,
                               env={**os.environ, 'NO_COLOR': '1'})
    os.close(slave)
    def until(marker):
        data = bytearray()
        deadline = time.monotonic() + 40
        while marker not in data and time.monotonic() < deadline:
            if select.select([master], [], [], 1)[0]:
                try:
                    data.extend(os.read(master, 65536))
                except OSError:
                    break
        if marker not in data:
            raise RuntimeError('Client manager did not reach expected prompt')
        return bytes(data)
    def send(value):
        os.write(master, value.encode() + b'\n')
    def menu():
        return until(b'Select an option: ')
    def choose(action, number):
        send(action)
        until(b'Client number (0: back): ')
        send(str(number))
    def status(url, wanted):
        opener = build_opener(ProxyHandler({}))
        try:
            with opener.open(url, timeout=10) as response:
                code = response.status
        except HTTPError as error:
            code = error.code
        assert code == wanted
    def traffic(values, allowed):
        for role, uri in zip(roles, values, strict=True):
            with client(uri, role) as curl:
                result = run(*curl[:-1], f'http://{FIXTURE_IP}:18081/short', check=False)
                assert (result.returncode == 0 and result.stdout == b'ok') == allowed
    try:
        until(b'Select / ')
        send('1')
        menu()
        send('2')
        menu()
        send('2')
        until(b'Client name: ')
        send('Additional')
        output = until(b'QR number (0: back): ')
        uris = [item.decode() for item in re.findall(rb'vless://[^\s]+', output)]
        urls = [item.decode() for item in re.findall(rb'https://[^\s]+/sub/[0-9a-f]{48}/(?:raw\.txt|xray\.json|clash\.yaml)', output)]
        assert len(uris) == 2 and len(urls) == 3
        send('0')
        menu()
        traffic(uris, True)
        traffic(default_uris, True)
        for url in urls: status(url, 200)
        choose('5', 2)
        menu()
        traffic(uris, False)
        for url in urls: status(url, 404)
        choose('4', 2)
        menu()
        traffic(uris, True)
        for url in urls: status(url, 200)
        choose('6', 2)
        until(b'[y/N]: ')
        send('y')
        menu()
        traffic(uris, False)
        for url in urls: status(url, 404)
        choose('5', 1)
        menu()
        traffic(default_uris, False)
        for url in default_urls: status(url, 404)
        choose('4', 1)
        menu()
        traffic(default_uris, True)
        for url in default_urls: status(url, 200)
        after = json.loads(STATE.read_text())
        assert after == before
        send('0')
        menu()
        send('0')
        process.wait(timeout=10)
        assert process.returncode == 0
    finally:
        if process.poll() is None:
            process.terminate()
            process.wait(timeout=10)
        os.close(master)


@contextmanager
def mihomo_dns(resolver=Path('/etc/resolv.conf'), endpoint=('127.0.0.1', 53)):
    # Mihomo queries DNS directly; the guest's /etc/hosts entries are not used.
    from socketserver import UDPServer
    from fixtures import DNS, TCPDNS, TCPServer

    link = os.readlink(resolver) if resolver.is_symlink() else None
    previous = None if link is not None else resolver.read_bytes()
    with UDPServer(endpoint, DNS) as udp, TCPServer(endpoint, TCPDNS) as tcp:
        workers = [threading.Thread(target=server.serve_forever, daemon=True) for server in (udp, tcp)]
        for worker in workers:
            worker.start()
        try:
            if link is not None:
                resolver.unlink()
            resolver.write_text('nameserver 127.0.0.1\n')
            yield udp.server_address
        finally:
            if link is not None:
                resolver.unlink()
                resolver.symlink_to(link)
            else:
                resolver.write_bytes(previous)
            udp.shutdown()
            tcp.shutdown()
            for worker in workers:
                worker.join()


def bittorrent_probe(proxy):
    import socketserver
    import struct

    class Echo(socketserver.BaseRequestHandler):
        def handle(self):
            data = self.request.recv(128)
            self.request.sendall(data)

    handshake = b'\x13BitTorrent protocol' + b'\x00' * 48
    with socketserver.TCPServer((FIXTURE_IP, 0), Echo) as server:
        worker = threading.Thread(target=server.serve_forever, daemon=True)
        worker.start()
        try:
            with socket.create_connection(server.server_address, timeout=3) as direct:
                direct.sendall(handshake)
                assert direct.recv(128) == handshake
            port = urlsplit(proxy[-2]).port
            with socket.create_connection(('127.0.0.1', port), timeout=3) as tunnel:
                tunnel.settimeout(5)
                tunnel.sendall(b'\x05\x01\x00')
                assert tunnel.recv(2) == b'\x05\x00'
                tunnel.sendall(b'\x05\x01\x00\x01' + socket.inet_aton(FIXTURE_IP)
                               + struct.pack('!H', server.server_address[1]))
                response = tunnel.recv(10)
                assert len(response) == 10 and response[1] == 0
                tunnel.sendall(handshake)
                try:
                    result = tunnel.recv(128)
                except ConnectionResetError:
                    result = b''
                assert result == b'', 'BitTorrent handshake reached the destination'
        finally:
            server.shutdown()
            worker.join()


def transports(uris, roles, profiles, clash, state, urls):
    payload = os.urandom(2 * 1024 * 1024)

    class Origin(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def respond(self, content):
            self.send_response(200)
            self.send_header('Content-Length', str(len(content)))
            self.end_headers()
            self.wfile.write(content)

        def do_GET(self):
            self.respond(b'ok' if self.path == '/short' else payload)

        def do_POST(self):
            uploaded = self.rfile.read(int(self.headers['Content-Length']))
            self.respond(hashlib.sha256(uploaded).hexdigest().encode())

    # A local test destination using a non-private address exercises freedom
    # without weakening or bypassing the installer's private-address rules.
    run('ip', 'addr', 'add', FIXTURE_IP + '/32', 'dev', 'lo')
    run('ip', 'addr', 'add', '77.88.55.88/32', 'dev', 'lo')
    hosts = Path('/etc/hosts')
    original_hosts = hosts.read_text()
    blocked_domains = ('yandex.ru', 'ipify.org', 'ifconfig.me', 'checkip.amazonaws.com',
                       'ipapi.is', 'iplocate.io', 'ip.sb', '2gis.com')
    hosts.write_text(original_hosts + '\n' + FIXTURE_IP + ' allowed-route.lite.example '
                     + ' '.join(blocked_domains) + ' sub.checkip.amazonaws.com\n'
                     + '77.88.55.88 unknown-route.lite.example\n'
                     + '127.0.0.1 private-route.lite.example\n')
    with ThreadingHTTPServer(('0.0.0.0', 18081), Origin) as server:
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            for role, uri in zip(roles, uris, strict=True):
                with client(uri, role) as curl:
                    assert hashlib.sha256(run(*curl, scenario=f'{role.upper()} URI download').stdout).digest() == hashlib.sha256(payload).digest()
                    assert run(*curl, '--data-binary', '@-', data=payload, scenario=f'{role.upper()} URI upload').stdout == hashlib.sha256(payload).hexdigest().encode()
                    for target in ('allowed-route.lite.example', 'sub.checkip.amazonaws.com'):
                        assert run(*curl[:-1], f'http://{target}:18081/short').stdout == b'ok'
                    for target in (*blocked_domains, '77.88.55.88', 'unknown-route.lite.example',
                                   '127.0.0.1', 'private-route.lite.example'):
                        direct = run('curl', '--noproxy', '*', '-fsS', '--max-time', '3',
                                     f'http://{target}:18081/short', check=False)
                        assert direct.returncode == 0 and direct.stdout == b'ok', f'{target}: control unavailable'
                        started = time.monotonic()
                        host_override = ('-H', 'Host: allowed-route.lite.example') if target == '77.88.55.88' else ()
                        blocked = run(*curl[:-1], '--max-time', '5', *host_override,
                                      f'http://{target}:18081/short', check=False)
                        should_block = target in ('127.0.0.1', 'private-route.lite.example') or state.get('block_ru', True)
                        assert (blocked.returncode != 0) if should_block else (blocked.returncode == 0), \
                            f'{target}: proxy result did not match RU blocking mode'
                        assert time.monotonic() - started < 5, f'{target}: unexpected blocking delay'
                    bittorrent_probe(curl)
                with client(uri, role, wrong_uuid=True) as curl:
                    assert run(*curl, check=False).returncode != 0
            for profile in profiles:
                with imported_client(XRAY, imported_xray_profile(profile), 10808) as curl:
                    role = 'XHTTP' if profile['outbounds'][0]['streamSettings']['network'] == 'xhttp' else 'REALITY'
                    assert hashlib.sha256(run(*curl, scenario=f'imported Xray JSON {role} traffic').stdout).digest() == hashlib.sha256(payload).digest()
            if len(roles) == 2:
                lifecycle(uris, urls, state, roles)
                with client(uris[0], roles[0]) as curl:
                    assert run(*curl[:-1], 'http://allowed-route.lite.example:18081/short').stdout == b'ok'
                    russian = run(*curl[:-1], 'http://yandex.ru:18081/short', check=False)
                    assert (russian.returncode != 0) if state.get('block_ru', True) else (russian.returncode == 0)
                    assert run(*curl[:-1], 'http://127.0.0.1:18081/short', check=False).returncode != 0
                    bittorrent_probe(curl)
                client_state = json.loads(STATE.read_text())
                assert client_state.get('block_ru', True) is state.get('block_ru', True)
                client_config = json.loads(Path('/etc/xray-auto-lite-runtime/config.json').read_text())
                assert client_config['routing']['rules'][0]['ip'] == ['geoip:private'] + (
                    ['geoip:ru'] if state.get('block_ru', True) else [])
                mihomo = '/root/lite/mihomo'
                with mihomo_dns():
                    for node in clash['proxies']:
                        selection = dict(clash)
                        selection['proxy-groups'] = [dict(clash['proxy-groups'][0], proxies=[node['name']] +
                            [name for name in clash['proxy-groups'][0]['proxies'] if name != node['name']])]
                        with imported_client(mihomo, selection, 7890) as curl:
                            role = 'XHTTP' if node['network'] == 'xhttp' else 'REALITY'
                            assert hashlib.sha256(run(*curl, scenario=f'imported Mihomo {role} traffic').stdout).digest() == hashlib.sha256(payload).digest()
        finally:
            server.shutdown()
            thread.join()
            hosts.write_text(original_hosts)
            run('ip', 'addr', 'del', FIXTURE_IP + '/32', 'dev', 'lo')
            run('ip', 'addr', 'del', '77.88.55.88/32', 'dev', 'lo')


def verify_saved_subscriptions(snapshot, state, roles):
    saved = json.loads(snapshot.read_text())
    assert saved['state'] == state
    profiles, _, data = subscriptions(saved['uris'], saved['urls'], state, roles)
    assert [base64.b64encode(payload).decode() for payload in data] == saved['payloads']
    return profiles


def expected_xray_version():
    return json.loads(Path('/root/lite/expected-xray.json').read_text())['version']


def verify_xray_version(expected):
    # Read the running unit's executable, including if its path was replaced on disk.
    pid = int(run('systemctl', 'show', '-p', 'MainPID', '--value', UNIT).stdout)
    assert pid > 0
    actual = run(f'/proc/{pid}/exe', 'version', scenario='running Xray version').stdout.split()[1].decode()
    assert actual == expected.removeprefix('v')


def seed_previous_xray(snapshot, roles):
    previous_file = Path('/root/lite/previous-xray.json')
    if not previous_file.is_file():
        return None
    previous = json.loads(previous_file.read_text())
    version = previous['version']
    with tempfile.TemporaryDirectory() as stage:
        archive = Path(stage) / 'Xray-linux-64.zip'
        run('curl', '-q', '-fsSL', '--retry', '2', '--retry-max-time', '60',
            '--connect-timeout', '15', '--max-time', '180',
            f'https://github.com/XTLS/Xray-core/releases/download/{version}/{archive.name}',
            '-o', str(archive), timeout=250, scenario='download previous Xray')
        with archive.open('rb') as stream:
            assert hashlib.file_digest(stream, 'sha256').hexdigest() == previous['sha256']
        with zipfile.ZipFile(archive) as package:
            binary = Path(stage) / 'xray'
            binary.write_bytes(package.read('xray'))
        run('systemctl', 'stop', UNIT)
        run('install', '-m', '0755', str(binary), XRAY)
        run('systemctl', 'start', UNIT)
    verify_xray_version(version)
    profiles = verify_saved_subscriptions(snapshot, json.loads(STATE.read_text()), roles)
    verify_reboot_routing(snapshot, roles, profiles=profiles)
    print(f'Previous Xray {version} SHA256 and saved connections: PASS', flush=True)
    return version


def verify_update(profile, sha, mode):
    roles = tuple(['reality', 'xhttp'] if profile == 'both' else [profile])
    expected_block_ru = profile != 'both'
    snapshot = Path('/root/lite/state-after-check.json')
    saved = json.loads(snapshot.read_text())
    sys.path.insert(0, '/usr/local/lib/xray-auto-lite')
    expected = expected_xray_version()
    verify_xray_version(expected)
    previous = seed_previous_xray(snapshot, roles)
    before = json.loads(STATE.read_text())
    assert before.get('block_ru', True) is expected_block_ru
    if profile == 'both':
        import clients
        extra = clients.new_client('Update disabled', before['clients'])
        extra['enabled'] = False
        before['clients'].append(extra)
        clients.apply_client(before, extra)
    before['source_sha'] = '0' * 40
    STATE.write_text(json.dumps(before))
    # A disposable stale own file proves that both databases are published again.
    geoip = Path('/usr/local/lib/xray-auto-lite/geoip.dat')
    geosite = Path('/usr/local/lib/xray-auto-lite/geosite.dat')
    old_geoip, old_geosite = geoip.read_bytes(), geosite.read_bytes()
    geoip.write_bytes(b'stale fixture')
    geosite.write_bytes(b'stale fixture')

    def manager_update(fail_start=False):
        env = {**os.environ, 'NO_COLOR': '1', 'XRAY_AUTO_REF': sha}
        if fail_start:
            wrapper = Path('/root/lite/update-fixture')
            wrapper.mkdir(exist_ok=True)
            marker = wrapper / 'fail-once'
            marker.touch()
            systemctl = wrapper / 'systemctl'
            systemctl.write_text('#!/bin/sh\n'
                                 'if [ "$1" = start ] && [ "$2" = xray-auto-lite.service ] '
                                 '&& [ -f /root/lite/update-fixture/fail-once ]; then\n'
                                 '  rm -f /root/lite/update-fixture/fail-once\n  exit 1\nfi\n'
                                 'exec /usr/bin/systemctl "$@"\n')
            systemctl.chmod(0o755)
            env['PATH'] = str(wrapper) + ':' + env['PATH']
        master, slave = pty.openpty()
        process = subprocess.Popen(['/usr/local/sbin/xray-auto-lite'], stdin=slave, stdout=slave, stderr=slave,
                                   env=env)
        os.close(slave)
        def until(marker, timeout=360):
            data = bytearray()
            deadline = time.monotonic() + timeout
            while marker not in data and time.monotonic() < deadline:
                if select.select([master], [], [], 1)[0]:
                    try:
                        data.extend(os.read(master, 65536))
                    except OSError:
                        break
            if marker not in data:
                raise RuntimeError('Update manager did not reach expected stage')
            return bytes(data)
        try:
            until(b'Select / ')
            os.write(master, b'1\n')
            until(b'Select an option: ')
            os.write(master, b'4\n')
            output = until(b'Select an option: ')
            if fail_start:
                if b'FAILED, ROLLBACK SUCCESS' not in output or marker.exists():
                    reported_unverified = b'FAILED, ROLLBACK UNVERIFIED' in output
                    injection_consumed = not marker.exists()
                    rollback = re.findall(rb'XRAY AUTO LITE rollback: ([A-Za-z0-9 /._-]+): ([^\r\n]+)', output)
                    rollback_step, rollback_error = (rollback[-1] if rollback else (b'unknown', b'unknown'))
                    rollback_step = rollback_step.decode('ascii').replace(' ', '_')
                    rollback_error = re.sub(rb'[^A-Za-z0-9._:/-]+', b'_', rollback_error).decode('ascii')[:32]
                    print('LITE probe failure: scenario=Update rollback '
                        f'reported_unverified={reported_unverified} '
                        f'injection_consumed={injection_consumed} '
                        f'rollback_step={rollback_step} rollback_error={rollback_error} line=623 exit=1',
                        file=sys.stderr)
                    raise AssertionError('Update rollback check failed')
            else:
                assert (b'Update completed successfully.' in output or
                        'Обновление завершено успешно.'.encode() in output)
                assert b'FAILED' not in output
            os.write(master, b'0\n')
            process.wait(timeout=10)
            assert process.returncode == 0
        finally:
            if process.poll() is None:
                process.terminate()
                process.wait(timeout=10)
            os.close(master)

    manager_update()
    verify_xray_version(expected)
    state = json.loads(STATE.read_text())
    assert state['source_sha'] == sha and state['geodata_release']
    assert {k: v for k, v in state.items() if k not in ('source_sha', 'geodata_release')} == {
        k: v for k, v in before.items() if k not in ('source_sha', 'geodata_release')}
    runtime_config = json.loads(Path('/etc/xray-auto-lite-runtime/config.json').read_text())
    expected_ips = ['geoip:private'] + (['geoip:ru'] if expected_block_ru else [])
    assert runtime_config['routing']['rules'][0]['ip'] == expected_ips
    assert runtime_config['outbounds'][0]['settings']['finalRules'][0]['ip'] == expected_ips
    assert geoip.read_bytes() != b'stale fixture' and geosite.read_bytes() != b'stale fixture'
    # If the release did not change, the original checked databases return exactly.
    if state['geodata_release'] == before['geodata_release']:
        assert geoip.read_bytes() == old_geoip and geosite.read_bytes() == old_geosite
    saved['state'] = state
    snapshot.write_text(json.dumps(saved))
    snapshot.chmod(0o600)
    profiles = verify_saved_subscriptions(snapshot, state, roles)
    verify_reboot_routing(snapshot, roles, profiles=profiles)
    if previous:
        print(f'Xray Update {previous} -> {expected} and saved connections: PASS', flush=True)
    if profile == 'both':
        assert not (Path('/var/www/xray-auto-lite-subscriptions') / extra['subscription_token']).exists()
        from connections import links, subscription_urls
        enabled_copy = dict(extra, enabled=True)
        denied_uris = links(state, enabled_copy)
        for url in subscription_urls(state, enabled_copy).values():
            try:
                build_opener(ProxyHandler({})).open(url, timeout=10)
            except HTTPError as error:
                assert error.code == 404
            else:
                raise AssertionError('disabled subscription was accessible')
        verify_reboot_routing(snapshot, roles, denied_uris)
        xray_invocation = run('systemctl', 'show', '-p', 'InvocationID', '--value', UNIT).stdout
        nginx_invocation = run('systemctl', 'show', '-p', 'InvocationID', '--value', 'nginx.service').stdout
        manager_update()
        assert json.loads(STATE.read_text()) == state
        assert run('systemctl', 'show', '-p', 'InvocationID', '--value', UNIT).stdout == xray_invocation
        assert run('systemctl', 'show', '-p', 'InvocationID', '--value', 'nginx.service').stdout == nginx_invocation
        runtime = Path('/etc/xray-auto-lite-runtime/config.json')
        runtime.write_text(runtime.read_text() + '\n')
        old_runtime = runtime.read_bytes()
        before_geoip, before_geosite = geoip.read_bytes(), geosite.read_bytes()
        manager_update(fail_start=True)
        assert runtime.read_bytes() == old_runtime
        assert geoip.read_bytes() == before_geoip and geosite.read_bytes() == before_geosite
        assert json.loads(STATE.read_text()) == state
        verify_saved_subscriptions(snapshot, state, roles)
        verify_reboot_routing(snapshot, roles)
    if mode == 'compatibility':
        for name, value in FOREIGN.items():
            assert Path(name).read_text() == value
        verify_twpm_sni_route()


def backup_add_temporary_client():
    sys.path.insert(0, '/usr/local/lib/xray-auto-lite')
    import clients
    state = json.loads(STATE.read_text())
    expected = json.loads(Path('/root/lite/state-after-check.json').read_text())['state']
    assert state == expected
    client = clients.new_client('After backup', state['clients'])
    state['clients'].append(client)
    clients.apply_client(state, client)
    before = Path('/root/lite/state-before-restore.json')
    before.write_text(json.dumps(state))
    before.chmod(0o600)
    services = {unit: run('systemctl', 'show', '-p', 'InvocationID', '--value', unit).stdout.decode().strip()
                for unit in ('xray-auto-lite.service', 'nginx.service')}
    Path('/root/lite/services-before-bad-restore.json').write_text(json.dumps(services))


def verify_backup_restored():
    sys.path.insert(0, '/usr/local/lib/xray-auto-lite')
    expected = json.loads(Path('/root/lite/state-after-check.json').read_text())['state']
    state = json.loads(STATE.read_text())
    state['geodata_release'] = expected['geodata_release']
    assert state == expected
    assert not any(client['name'] == 'After backup' for client in state['clients'])
    root = Path('/var/www/xray-auto-lite-subscriptions')
    for client in state['clients']:
        directory = root / client['subscription_token']
        assert directory.is_dir() == client['enabled']
        if client['enabled']:
            assert {item.name for item in directory.iterdir()} == {'raw.txt', 'xray.json', 'clash.yaml'}
        else:
            from urllib.error import HTTPError
            from urllib.request import build_opener, ProxyHandler
            from connections import subscription_urls
            enabled_copy = dict(client, enabled=True)
            for url in subscription_urls(state, enabled_copy).values():
                try:
                    build_opener(ProxyHandler({})).open(url, timeout=10)
                except HTTPError as error:
                    assert error.code == 404
                else:
                    raise AssertionError('disabled subscription was accessible after Restore')
    roles = tuple(role for role in ('reality', 'xhttp') if role in state)
    verify_saved_subscriptions(Path('/root/lite/state-after-check.json'), state, roles)


def verify_backup_unchanged():
    sys.path.insert(0, '/usr/local/lib/xray-auto-lite')
    expected = json.loads(Path('/root/lite/state-before-restore.json').read_text())
    assert json.loads(STATE.read_text()) == expected
    assert run('systemctl', 'is-active', '--quiet', UNIT).returncode == 0
    assert run('systemctl', 'is-active', '--quiet', 'nginx.service').returncode == 0
    previous = json.loads(Path('/root/lite/services-before-bad-restore.json').read_text())
    assert previous == {unit: run('systemctl', 'show', '-p', 'InvocationID', '--value', unit).stdout.decode().strip()
                        for unit in previous}


def damage_backup(path):
    source = Path(path)
    source.with_suffix(source.suffix + '.damaged').write_bytes(source.read_bytes()[:-24])


def verify_reboot_routing(snapshot, roles, denied_uris=(), *, profiles=()):
    class Origin(BaseHTTPRequestHandler):
        def log_message(self, fmt, *args):
            pass

        def do_GET(self):
            self.send_response(200)
            self.end_headers()
            self.wfile.write(b'ok')

    uris = json.loads(snapshot.read_text())['uris']
    state = json.loads(STATE.read_text())
    block_ru = state.get('block_ru', True)
    hosts = Path('/etc/hosts')
    previous = hosts.read_text()
    run('ip', 'addr', 'add', FIXTURE_IP + '/32', 'dev', 'lo')
    run('ip', 'addr', 'add', '77.88.55.88/32', 'dev', 'lo')
    hosts.write_text(previous + '\n' + FIXTURE_IP + ' allowed-route.lite.example yandex.ru\n'
                     + '77.88.55.88 ru-ip-route.lite.example\n')
    try:
        with ThreadingHTTPServer(('0.0.0.0', 18081), Origin) as server:
            worker = threading.Thread(target=server.serve_forever, daemon=True)
            worker.start()
            try:
                assert run('curl', '--noproxy', '*', '-fsS', 'http://yandex.ru:18081/').stdout == b'ok'
                for uri, role in zip(uris, roles, strict=True):
                    with client(uri, role) as curl:
                        assert run(*curl[:-1], 'http://allowed-route.lite.example:18081/').stdout == b'ok'
                        russian = run(*curl[:-1], 'http://yandex.ru:18081/', check=False)
                        assert (russian.returncode != 0) if block_ru else (russian.returncode == 0)
                        russian_ip = run(*curl[:-1], '-H', 'Host: allowed-route.lite.example',
                                         'http://77.88.55.88:18081/', check=False)
                        assert (russian_ip.returncode != 0) if block_ru else (russian_ip.returncode == 0)
                        assert run(*curl[:-1], 'http://127.0.0.1:18081/', check=False).returncode != 0
                for uri, role in zip(denied_uris, roles):
                    with client(uri, role) as curl:
                        assert run(*curl[:-1], 'http://allowed-route.lite.example:18081/', check=False).returncode != 0
                for profile in profiles:
                    role = 'XHTTP' if profile['outbounds'][0]['streamSettings']['network'] == 'xhttp' else 'REALITY'
                    with imported_client(XRAY, imported_xray_profile(profile), 10808) as curl:
                        assert run(*curl, scenario=f'{role} saved Xray JSON traffic').stdout == b'ok'
            finally:
                server.shutdown()
                worker.join()
    finally:
        hosts.write_text(previous)
        run('ip', 'addr', 'del', '77.88.55.88/32', 'dev', 'lo')
        run('ip', 'addr', 'del', FIXTURE_IP + '/32', 'dev', 'lo')


def verify_security(reboot):
    units = (('Fail2ban', 'fail2ban.service'), ('APT', 'apt-daily.timer'),
             ('APT', 'apt-daily-upgrade.timer'), ('DNS-over-TLS', 'systemd-resolved.service'))
    for component, unit in units:
        run('systemctl', 'is-enabled', unit, scenario=f'{component} {unit} is-enabled')
        run('systemctl', 'is-active', unit, scenario=f'{component} {unit} is-active')
    for timer in ('apt-daily.timer', 'apt-daily-upgrade.timer'):
        if run('systemctl', 'is-enabled', timer, scenario=f'APT {timer} enabled').stdout.strip() != b'enabled':
            raise ProbeFailure(f'APT {timer} expected enabled', inspect.currentframe().f_lineno, 1)
    for service in ('apt-daily.service', 'apt-daily-upgrade.service', 'unattended-upgrades.service'):
        if run('systemctl', 'show', service, '-p', 'LoadState', '--value', scenario=f'APT {service} LoadState').stdout.strip() != b'loaded':
            raise ProbeFailure(f'APT {service} expected loaded', inspect.currentframe().f_lineno, 1)
    run('fail2ban-client', '-t', scenario='Fail2ban configuration')
    for key, expected in (('maxretry', b'5'), ('findtime', b'1800'), ('bantime', b'604800')):
        if run('fail2ban-client', 'get', 'sshd', key, scenario=f'Fail2ban sshd {key}').stdout.strip() != expected:
            raise ProbeFailure(f'Fail2ban sshd {key} expected {expected.decode()}', inspect.currentframe().f_lineno, 1)
    dump = run('fail2ban-client', '-d', scenario='Fail2ban effective configuration').stdout
    for value in (b'nftables-multiport', b'2222'):
        if value not in dump:
            raise ProbeFailure(f'Fail2ban missing {value.decode()}', inspect.currentframe().f_lineno, 1)
    if not reboot:
        test_ip = '192.0.2.231'
        run('fail2ban-client', 'set', 'sshd', 'banip', test_ip, scenario='Fail2ban test ban')
        try:
            nft = run('nft', 'list', 'ruleset', scenario='Fail2ban nft test ban').stdout
            for value in (test_ip.encode(), b'2222'):
                if value not in nft:
                    raise ProbeFailure(f'Fail2ban nft missing {value.decode()}', inspect.currentframe().f_lineno, 1)
        finally:
            run('fail2ban-client', 'set', 'sshd', 'unbanip', test_ip, scenario='Fail2ban test unban')
        if test_ip.encode() in run('nft', 'list', 'ruleset', scenario='Fail2ban nft after unban').stdout:
            raise ProbeFailure('Fail2ban nft test IP remains banned', inspect.currentframe().f_lineno, 1)
    settings = (('ENABLE', 'APT::Periodic::Enable', '1'),
                ('UPDATE', 'APT::Periodic::Update-Package-Lists', '1'),
                ('UPGRADE', 'APT::Periodic::Unattended-Upgrade', '1'),
                ('REBOOT', 'Unattended-Upgrade::Automatic-Reboot', 'true'),
                ('USERS', 'Unattended-Upgrade::Automatic-Reboot-WithUsers', 'true'),
                ('TIME', 'Unattended-Upgrade::Automatic-Reboot-Time', '03:30'))
    effective = run('apt-config', 'shell', *(item for name, key, _ in settings for item in (name, key)),
                    scenario='APT effective settings').stdout.splitlines()
    for name, key, value in settings:
        if f"{name}='{value}'".encode() not in effective:
            raise ProbeFailure(f'APT missing {key} {value}', inspect.currentframe().f_lineno, 1)
    apt = run('apt-config', 'dump', scenario='APT effective configuration').stdout
    if b'origin=nginx,label=nginx,archive=stable' not in apt:
        raise ProbeFailure('APT missing origin=nginx,label=nginx,archive=stable', inspect.currentframe().f_lineno, 1)
    apt_policy = run('apt-cache', 'policy', scenario='APT global policy').stdout
    source = re.search(rb'(?m)^\s*\d+ https://nginx\.org/packages/(?:ubuntu|debian) ([^/\s]+)/nginx [^\n]+\n\s*release ([^\r\n]+)', apt_policy)
    if not source:
        raise ProbeFailure('APT missing nginx.org/packages/ Stable release', inspect.currentframe().f_lineno, 1)
    fields = source.group(2).split(b',')
    for item in (b'o=nginx', b'a=stable', b'l=nginx', b'c=nginx'):
        if item not in fields:
            raise ProbeFailure('APT missing ' + item.decode(), inspect.currentframe().f_lineno, 1)
    if b'n=' + source.group(1) not in fields:
        raise ProbeFailure('APT missing matching codename', inspect.currentframe().f_lineno, 1)
    package_policy = run('apt-cache', 'policy', 'nginx', scenario='APT nginx package policy').stdout
    if b'https://nginx.org/packages/' not in package_policy:
        raise ProbeFailure('APT nginx package source nginx.org/packages/', inspect.currentframe().f_lineno, 1)
    try:
        preferences = Path('/etc/apt/preferences.d/xray-auto-lite-nginx').read_text()
    except FileNotFoundError:
        raise ProbeFailure('APT nginx preferences missing', inspect.currentframe().f_lineno, 1) from None
    if preferences != (
            'Package: nginx\nPin: origin nginx.org\nPin-Priority: 900\n'):
        raise ProbeFailure('APT nginx Pin-Priority 900', inspect.currentframe().f_lineno, 1)
    if run('busctl', 'get-property', 'org.freedesktop.resolve1', '/org/freedesktop/resolve1',
           'org.freedesktop.resolve1.Manager', 'DNSOverTLS', scenario='DNS-over-TLS mode').stdout.strip() != b's "yes"':
        raise ProbeFailure('DNS-over-TLS expected yes', inspect.currentframe().f_lineno, 1)
    run('resolvectl', 'query', '--cache=no', 'debian.org', scenario='DNS-over-TLS uncached query')
    run('getent', 'ahosts', 'debian.org', scenario='DNS-over-TLS system query')
    swap = Path('/swapfile')
    if not swap.is_file() or swap.stat().st_uid != 0 or swap.stat().st_mode & 0o777 != 0o600:
        raise ProbeFailure('swap /swapfile owner root mode 0600', inspect.currentframe().f_lineno, 1)
    if swap.stat().st_size != 1024**3:
        raise ProbeFailure('swap /swapfile expected 1 GiB', inspect.currentframe().f_lineno, 1)
    if not any(line.split()[0] == '/swapfile' for line in Path('/proc/swaps').read_text().splitlines()[1:]):
        raise ProbeFailure('swap /swapfile not active', inspect.currentframe().f_lineno, 1)
    if Path('/etc/fstab').read_text().splitlines().count('/swapfile none swap sw 0 0') != 1:
        raise ProbeFailure('swap fstab expected one entry', inspect.currentframe().f_lineno, 1)


def verify_nginx_unattended_upgrade():
    started = time.monotonic()
    current = run('dpkg-query', '-W', '-f=${Version}', 'nginx').stdout.decode()
    entries = run('apt-cache', 'madison', 'nginx').stdout.decode().splitlines()
    versions = []
    for line in entries:
        parts = [part.strip() for part in line.split('|')]
        if len(parts) != 3 or 'https://nginx.org/packages/ubuntu ' not in parts[2]:
            continue
        version = parts[1]
        if (run('dpkg', '--compare-versions', version, 'lt', current, check=False).returncode == 0 and
                run('dpkg', '--compare-versions', version, 'ge', '1.29.4', check=False).returncode == 0):
            versions.append(version)
    if not versions:
        print('Nginx unattended upgrade: BLOCKED (no previous compatible Stable package)', flush=True)
        return
    previous = versions[0]
    for version in versions[1:]:
        if run('dpkg', '--compare-versions', version, 'gt', previous, check=False).returncode == 0:
            previous = version
    run('apt-get', '-o', 'DPkg::Lock::Timeout=300', '-y', '--allow-downgrades',
        '--no-install-recommends', 'install', 'nginx=' + previous,
        env={**os.environ, 'DEBIAN_FRONTEND': 'noninteractive'}, timeout=600)
    assert run('dpkg-query', '-W', '-f=${Version}', 'nginx').stdout.decode() == previous
    candidate = run('apt-cache', 'policy', 'nginx').stdout.decode()
    assert f'Candidate: {current}' in candidate
    run('unattended-upgrade', '--dry-run', '--debug', scenario='Nginx unattended upgrade dry run', timeout=600)
    run('unattended-upgrade', '--debug', scenario='Nginx unattended upgrade', timeout=600)
    assert run('dpkg-query', '-W', '-f=${Version}', 'nginx').stdout.decode() == current
    run('nginx', '-t')
    run('systemctl', 'is-active', 'nginx.service')
    print('Nginx unattended upgrade: PASS', flush=True)
    print(f'APT unattended-upgrade duration: {time.monotonic() - started:.1f}s', flush=True)


def verify_apt_mask_rollback():
    sys.path.insert(0, '/usr/local/lib/xray-auto-lite')
    import security
    timers = security.APT_TIMERS
    workers = security.APT_SERVICES
    original_run = security.run
    original = {path: path.read_bytes() for path in (security.APT_POLICY, security.APT_PIN)}
    try:
        run('systemctl', 'mask', workers[0])
        run('systemctl', 'mask', '--runtime', workers[1])
        for timer in timers:
            run('systemctl', 'is-active', '--quiet', timer)
        security.configure_apt(lambda *args: None)
        for worker in workers:
            assert run('systemctl', 'show', worker, '-p', 'LoadState', '--value').stdout.strip() == b'loaded'
        run('systemctl', 'stop', *timers)
        run('systemctl', 'disable', timers[1])
        run('systemctl', 'enable', '--runtime', timers[1])
        run('systemctl', 'mask', timers[0], workers[0])
        run('systemctl', 'mask', '--runtime', *timers, workers[1])
        def fail(*args, **kwargs):
            if args[:2] == ('apt-config', 'shell'):
                raise RuntimeError('controlled APT verification failure')
            return original_run(*args, **kwargs)
        security.run = fail
        try:
            security.configure_apt(lambda *args: None)
        except RuntimeError as error:
            assert 'controlled APT verification failure' in str(error) and 'rollback failed' not in str(error), str(error)
        else:
            raise AssertionError('controlled APT failure was not raised')
        finally:
            security.run = original_run
        assert {path: path.read_bytes() for path in original} == original
        for directory, masked in (('/etc', (timers[0], workers[0])), ('/run', (*timers, workers[1]))):
            for unit in masked:
                assert os.readlink(Path(directory, 'systemd/system', unit)) == '/dev/null'
        assert Path('/run/systemd/system/timers.target.wants', timers[1]).is_symlink()
        assert not Path('/etc/systemd/system/timers.target.wants', timers[1]).is_symlink()
        for timer in timers:
            assert run('systemctl', 'is-active', '--quiet', timer, check=False).returncode != 0
    finally:
        security.run = original_run
        run('systemctl', 'unmask', *timers, *workers)
        run('systemctl', 'unmask', '--runtime', *timers, *workers)
        security.configure_apt(lambda *args: None)
    print('APT mixed masks and rollback: PASS', flush=True)


def verify_dns_tls_failure_rollback():
    sys.path.insert(0, '/usr/local/lib/xray-auto-lite')
    import security
    previous = security.DNS_POLICY.read_bytes()
    resolver = os.readlink(security.RESOLV)
    security.DOT_SERVERS = tuple(server.split('#')[0] + '#invalid.lite.example'
                                 for server in security.DOT_SERVERS)
    security.DOT = security.DOT.replace('one.one.one.one', 'invalid.lite.example').replace(
        'dns.google', 'invalid.lite.example')
    try:
        security.configure_dns(lambda *args: None)
    except RuntimeError as error:
        assert 'restored system DNS verified' in str(error), str(error)
    else:
        raise AssertionError('DoT accepted a server with the wrong TLS name')
    assert security.DNS_POLICY.read_bytes() == previous
    assert security.RESOLV.is_symlink() and os.readlink(security.RESOLV) == resolver
    run('resolvectl', 'query', '--cache=no', 'debian.org')
    run('getent', 'ahosts', 'debian.org')


def verify(profile, sha, mode, reboot):
    roles = tuple(['reality', 'xhttp'] if profile == 'both' else [profile])
    expected_block_ru = profile != 'both'
    state = json.loads(STATE.read_text())
    assert state['identity'] == 'xray-auto-lite' and state['source_sha'] == sha
    assert set(state).intersection(('reality', 'xhttp')) == set(roles)
    assert state.get('block_ru', True) is expected_block_ru
    assert STATE.stat().st_mode & 0o777 == 0o600 and STATE.stat().st_uid == 0
    runtime_config = json.loads(Path('/etc/xray-auto-lite-runtime/config.json').read_text())
    expected_ips = ['geoip:private'] + (['geoip:ru'] if expected_block_ru else [])
    assert runtime_config['routing']['rules'][0]['ip'] == expected_ips
    assert runtime_config['outbounds'][0]['settings']['finalRules'][0]['ip'] == expected_ips
    if expected_block_ru:
        assert runtime_config['routing']['rules'][2]['domain'] == [
            'geosite:category-ru', 'domain:ipify.org', 'domain:ifconfig.me',
            'full:checkip.amazonaws.com', 'domain:ipapi.is', 'domain:iplocate.io',
            'domain:ip.sb', 'domain:2gis.com']
    else:
        assert len(runtime_config['routing']['rules']) == 2
    run('systemctl', 'is-enabled', UNIT, 'nginx.service', 'certbot.timer')
    run('systemctl', 'is-active', UNIT, 'nginx.service', 'certbot.timer')
    verify_security(reboot)
    status = run('ufw', 'status', env={**os.environ, 'LC_ALL': 'C'}).stdout
    assert b'Status: active' in status and b'2222/tcp' in status
    if mode == 'compatibility':
        assert run('curl', '--noproxy', '*', '-fsS', 'http://127.0.0.1:18088/').stdout == b'foreign active'
        assert run('curl', '--noproxy', '*', '-fsS', 'http://127.0.0.1:18089/', check=False).returncode == 7
        verify_twpm_sni_route()
        for name, value in FOREIGN.items():
            assert Path(name).read_text() == value
        assert hashlib.sha256(FOREIGN_CERT.read_bytes()).hexdigest() == FOREIGN_CERT.with_suffix('.sha256').read_text()
    assert run('runuser', '-u', 'nginx', '--', 'test', '!', '-r', '/etc/xray-auto-lite-runtime/config.json').returncode == 0
    assert run('runuser', '-u', 'nginx', '--', 'test', '!', '-r', str(STATE)).returncode == 0
    subroot = Path('/var/www/xray-auto-lite-subscriptions')
    nginx_gid = pwd.getpwnam('nginx').pw_gid
    assert subroot.stat().st_uid == 0 and subroot.stat().st_gid == nginx_gid
    assert subroot.stat().st_mode & 0o777 == 0o750
    for client_entry in state['clients']:
        folder = subroot / client_entry['subscription_token']
        if not client_entry['enabled']:
            assert not folder.exists()
            continue
        assert folder.stat().st_uid == 0 and folder.stat().st_gid == nginx_gid
        assert folder.stat().st_mode & 0o777 == 0o750
        assert all(item.stat().st_uid == 0 and item.stat().st_gid == nginx_gid and
                   item.stat().st_mode & 0o777 == 0o640 for item in folder.iterdir())
    pid = run('systemctl', 'show', '-p', 'MainPID', '--value', UNIT).stdout.strip().decode()
    assert Path('/proc', pid).stat().st_uid != 0
    if 'xhttp' in roles:
        uds = Path('/run/xray-auto-lite-socket/xhttp.sock')
        assert uds.is_socket() and uds.stat().st_mode & 0o777 == 0o660
        run('runuser', '-u', 'nginx', '--', 'test', '-w', str(uds))
        run('runuser', '-u', 'nobody', '--', 'test', '!', '-w', str(uds))
    listeners = run('ss', '-Hlnpt').stdout.decode()
    for port in (7443, 8443, 9443):
        assert all(line.split()[3] == f'127.0.0.1:{port}' for line in listeners.splitlines()
                   if line.split()[3].endswith(f':{port}'))
    for role in roles:
        cover(state[role]['domain'], role)
        tls(state[role]['domain'], h2=role == 'xhttp')
    snapshot = Path('/root/lite/state-after-check.json')
    if reboot:
        expected = expected_xray_version()
        verify_xray_version(expected)
        profiles = verify_saved_subscriptions(snapshot, state, roles)
        verify_reboot_routing(snapshot, roles, profiles=profiles)
        print(f'Reboot Xray {expected} and saved connections: PASS', flush=True)
        return
    if profile == 'both':
        verify_apt_mask_rollback()
        verify_dns_tls_failure_rollback()
        verify_nginx_unattended_upgrade()
        for role in roles:
            cover(state[role]['domain'], role)
            tls(state[role]['domain'], h2=role == 'xhttp')
    # The client input comes exclusively from the manager output over SSH stdin.
    supplied = sys.stdin.read().splitlines()
    uris, urls = supplied[:len(roles)], supplied[len(roles):]
    profiles, clash, data = subscriptions(uris, urls, state, roles)
    fd = os.open(snapshot, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, 'w') as output:
        os.fchmod(output.fileno(), 0o600)
        json.dump({'state': state, 'uris': uris, 'urls': urls,
                   'payloads': [base64.b64encode(payload).decode() for payload in data]}, output)
    transports(uris, roles, profiles, clash, state, urls)
    expected = expected_xray_version()
    verify_xray_version(expected)
    print(f'Installed Xray {expected} and transports: PASS', flush=True)
    pid = run('systemctl', 'show', '-p', 'MainPID', '--value', UNIT).stdout.strip().decode()
    run('systemctl', 'kill', '--kill-who=main', '--signal=SIGKILL', UNIT)
    for _ in range(60):
        replacement = run('systemctl', 'show', '-p', 'MainPID', '--value', UNIT).stdout.strip().decode()
        if replacement not in ('0', pid) and run('systemctl', 'is-active', '--quiet', UNIT, check=False).returncode == 0:
            if 'xhttp' not in roles:
                break
            with socket.socket(socket.AF_UNIX) as recovered:
                recovered.settimeout(1)
                if recovered.connect_ex(str(uds)) == 0:
                    break
        time.sleep(.2)
    else:
        raise RuntimeError('systemd did not restore Xray and its configured XHTTP listener')
    invocation = run('systemctl', 'show', '-p', 'NRestarts', '--value', UNIT).stdout
    assert int(invocation) > 0
    run('systemctl', 'stop', UNIT)
    try:
        for role in roles:
            cover(state[role]['domain'], role)
    finally:
        run('systemctl', 'start', UNIT)
    details = state[roles[0]]
    domain = details['domain']
    serial = tls(domain)
    invocation = run('systemctl', 'show', '-p', 'InvocationID', '--value', UNIT).stdout
    # A scheduled renewal may sleep up to eight minutes before contacting ACME.
    run('certbot', 'renew', '--cert-name', details['certificate'], '--force-renewal',
        '--non-interactive', '--no-random-sleep-on-renew')
    for _ in range(30):
        if tls(domain) != serial:
            break
        time.sleep(.2)
    else:
        raise RuntimeError('Nginx did not load the renewed certificate')
    assert run('systemctl', 'show', '-p', 'InvocationID', '--value', UNIT).stdout == invocation


def main():
    if sys.argv[1] == 'seed':
        seed()
    elif sys.argv[1] == 'update':
        verify_update(sys.argv[2], sys.argv[3], sys.argv[4])
    elif sys.argv[1] == 'backup-add-temporary-client':
        backup_add_temporary_client()
    elif sys.argv[1] == 'backup-restored':
        verify_backup_restored()
    elif sys.argv[1] == 'backup-unchanged':
        verify_backup_unchanged()
    elif sys.argv[1] == 'damage-backup':
        damage_backup(sys.argv[2])
    else:
        verify(sys.argv[2], sys.argv[3], sys.argv[4], reboot=sys.argv[1] == 'reboot')


if __name__ == '__main__':
    try:
        main()
    except ProbeFailure as error:
        print(f'LITE probe failure: scenario={error.scenario} line={error.line} exit={error.code}', file=sys.stderr)
        sys.exit(1)
