"""State and Xray configuration for the three installation profiles."""
import importlib.util
import json
from pathlib import Path
import tempfile
import sys
import unittest
from unittest.mock import patch

MODULE = Path(__file__).resolve().parents[1] / 'assets/lite/config.py'
sys.path.insert(0, str(MODULE.parent))
spec = importlib.util.spec_from_file_location('lite_config', MODULE)
config = importlib.util.module_from_spec(spec)
spec.loader.exec_module(config)


class LiteConfig(unittest.TestCase):
    def test_state_contains_only_selected_transports(self):
        key_output = 'PrivateKey: private\nPassword (PublicKey): public\nHash32: ignored\n'
        for roles in ({'reality': 'r.example.org'}, {'xhttp': 'x.example.org'},
                      {'reality': 'r.example.org', 'xhttp': 'x.example.org'}):
            with self.subTest(roles=list(roles)), patch.object(config.subprocess, 'check_output', return_value=key_output) as run:
                state = config.new_state('a' * 40, roles, '/usr/local/bin/xray')
                self.assertEqual(state['source_sha'], 'a' * 40)
                self.assertIs(state['block_ru'], True)
                self.assertEqual(state['clients'][0]['name'], 'Default')
                self.assertTrue(state['clients'][0]['enabled'])
                self.assertRegex(state['clients'][0]['subscription_token'], r'^[0-9a-f]{48}$')
                self.assertEqual(set(roles), set(state) & {'reality', 'xhttp'})
                self.assertEqual(run.call_count, int('reality' in roles))
                if 'reality' in roles:
                    self.assertEqual(state['reality']['public_key'], 'public')
                    self.assertEqual(state['reality']['private_key'], 'private')
                if 'xhttp' in roles:
                    self.assertTrue(state['xhttp']['path'].startswith('/'))
                with tempfile.TemporaryDirectory() as directory:
                    path = Path(directory) / 'state.json'
                    config.save_state(path, state)
                    self.assertEqual(path.stat().st_mode & 0o777, 0o600)
                    self.assertEqual(json.loads(path.read_text()), state)

    def test_invalid_or_duplicate_domains_are_rejected(self):
        for roles in ({'reality': 'bad domain'}, {'reality': 'A.EXAMPLE', 'xhttp': 'a.example'}):
            with self.subTest(roles=roles), self.assertRaises(ValueError):
                config.new_state('a' * 40, roles, 'xray')

    def test_nginx_routes_each_domain_and_uses_shared_includes(self):
        state = {'reality': {'domain': 'r.example.org'},
                 'xhttp': {'domain': 'x.example.org', 'path': '/endpoint/'}}
        stream = config.nginx_stream(state, ipv6=True)
        http = config.nginx_http(state, ipv6=True, tls=True)
        self.assertEqual(stream.count('include /etc/nginx/stream-sni.d/*.conf;'), 1)
        self.assertEqual(stream.count('include /etc/nginx/stream-upstreams.d/*.conf;'), 1)
        self.assertIn('r.example.org lite_reality;', stream)
        self.assertIn('x.example.org lite_xhttp;', stream)
        self.assertIn('server 127.0.0.1:9443 backup;', stream)
        self.assertIn('listen [::]:443;', stream)
        self.assertIn('proxy_http_version 2;', http)
        self.assertIn('proxy_set_header X-Forwarded-For $remote_addr;', http)
        self.assertNotIn('$proxy_add_x_forwarded_for', http)
        self.assertIn('proxy_pass http://lite_xhttp_socket;', http)
        self.assertIn('listen 127.0.0.1:7443 ssl proxy_protocol;', http)
        self.assertIn('listen 127.0.0.1:9443 ssl proxy_protocol;', http)
        xhttp_server = http.split('listen 127.0.0.1:7443 ssl proxy_protocol;', 1)[1].split('\n}', 1)[0]
        reality_server = http.split('listen 127.0.0.1:9443 ssl proxy_protocol;', 1)[1].split('\n}', 1)[0]
        for directive in ('http2_body_preread_size 128k;', 'client_body_buffer_size 2m;'):
            with self.subTest(directive=directive):
                self.assertIn(directive, xhttp_server)
                self.assertNotIn(directive, reality_server)
        self.assertIn('location ^~ /.well-known/acme-challenge/', http)
        self.assertIn('error_page 404 /404.html;', http)
        self.assertEqual(http.count('alias /var/www/xray-auto-lite-subscriptions/;'), 1)
        self.assertEqual(http.count('location ^~ /sub/ {'), 3)
        self.assertEqual(http.count('return 404;'), 2)
        self.assertIn('absolute_redirect off;', http)
        bootstrap = config.nginx_http(state, ipv6=False, tls=False)
        self.assertNotIn('ssl_certificate', bootstrap)
        self.assertNotIn('[::]', bootstrap)
        self.assertNotIn('http2_body_preread_size', bootstrap)
        self.assertNotIn('client_body_buffer_size', bootstrap)
        xhttp_only = config.nginx_http({'xhttp': state['xhttp']}, ipv6=False, tls=True)
        xhttp_only_server = xhttp_only.split('listen 127.0.0.1:7443 ssl proxy_protocol;', 1)[1].split('\n}', 1)[0]
        self.assertIn('http2_body_preread_size 128k;', xhttp_only_server)
        self.assertIn('client_body_buffer_size 2m;', xhttp_only_server)

    def test_domain_validation(self):
        for value in ('example.com', 'xn--d1acufc.xn--p1ai', 'a-b.example'):
            self.assertTrue(config.valid_hostname(value), value)
        for value in ('localhost', '-a.example', 'a-.example', 'a..example',
                      '192.0.2.1', 'https://example.com', 'example.com.', 'x' * 64 + '.com'):
            self.assertFalse(config.valid_hostname(value), value)

    def test_selected_inbounds_use_one_client_and_private_listeners(self):
        client = 'a7d00195-6f9d-4c62-9a7d-f26a50620d47'
        reality = {'domain': 'r.example.org', 'private_key': 'private-key',
                   'public_key': 'public-key', 'short_id': 'a1b2'}
        xhttp = {'domain': 'x.example.org', 'path': '/endpoint/'}
        for roles in ({'reality': reality}, {'xhttp': xhttp},
                      {'reality': reality, 'xhttp': xhttp}):
            with self.subTest(roles=list(roles)):
                result = config.xray_config({'block_ru': True,
                                             'clients': [{'uuid': client, 'enabled': True}], **roles})
                self.assertEqual(len(result['inbounds']), len(roles))
                for inbound in result['inbounds']:
                    self.assertEqual(inbound['settings']['clients'][0]['id'], client)
                    self.assertEqual(inbound['settings']['decryption'], 'none')
                    self.assertTrue(inbound['sniffing']['enabled'])
                    if inbound['tag'] == 'reality':
                        self.assertEqual((inbound['listen'], inbound['port']), ('127.0.0.1', 8443))
                        stream = inbound['streamSettings']
                        self.assertTrue(stream['tcpSettings']['acceptProxyProtocol'])
                        self.assertEqual(stream['realitySettings']['xver'], 1)
                        self.assertEqual(stream['realitySettings']['target'], '127.0.0.1:9443')
                        self.assertEqual(inbound['settings']['clients'][0]['flow'], 'xtls-rprx-vision')
                    else:
                        self.assertEqual(inbound['listen'], '/run/xray-auto-lite-socket/xhttp.sock,0660')
                        self.assertEqual(inbound['streamSettings']['xhttpSettings']['mode'], 'stream-up')
                        self.assertEqual(inbound['streamSettings']['sockopt']['trustedXForwardedFor'], ['X-Forwarded-For'])
                rules = result['routing']['rules']
                self.assertTrue(any('geoip:private' in rule.get('ip', []) for rule in rules))
                self.assertTrue(any('bittorrent' in rule.get('protocol', []) for rule in rules))
                self.assertEqual(result['routing']['domainStrategy'], 'AsIs')
                self.assertEqual(result['outbounds'][0]['settings']['finalRules'], [{
                    'action': 'block', 'ip': ['geoip:private', 'geoip:ru'],
                    'delay': 0, 'logLevel': 'none'}])
                self.assertTrue(any(rule.get('ip') == ['geoip:private', 'geoip:ru'] and
                                    rule['outboundTag'] == 'blocked' for rule in rules))
                self.assertTrue(any(rule.get('domain') == [
                    'geosite:category-ru', 'domain:ipify.org', 'domain:ifconfig.me',
                    'full:checkip.amazonaws.com', 'domain:ipapi.is', 'domain:iplocate.io',
                    'domain:ip.sb', 'domain:2gis.com'] and rule['outboundTag'] == 'blocked'
                                    for rule in rules))
                for inbound in result['inbounds']:
                    self.assertEqual(inbound['sniffing'], {'enabled': True,
                        'destOverride': ['http', 'tls', 'quic'], 'routeOnly': True})

    def test_ru_blocking_can_be_disabled_without_changing_other_blocks(self):
        state = {'block_ru': False, 'clients': [{'uuid': 'client', 'enabled': True}],
                 'reality': {'domain': 'r.example.org', 'private_key': 'private', 'short_id': 'aa'}}
        result = config.xray_config(state)
        rules = result['routing']['rules']
        self.assertEqual(rules, [
            {'type': 'field', 'ip': ['geoip:private'], 'outboundTag': 'blocked'},
            {'type': 'field', 'protocol': ['bittorrent'], 'outboundTag': 'blocked'},
        ])
        self.assertEqual(result['outbounds'][0]['settings']['finalRules'], [{
            'action': 'block', 'ip': ['geoip:private'], 'delay': 0, 'logLevel': 'none'}])
        legacy = config.xray_config({key: value for key, value in state.items() if key != 'block_ru'})
        self.assertEqual(legacy['routing']['rules'], config.xray_config({**state, 'block_ru': True})['routing']['rules'])
        self.assertEqual(legacy['outbounds'][0]['settings']['finalRules'],
                         config.xray_config({**state, 'block_ru': True})['outbounds'][0]['settings']['finalRules'])

    def test_new_state_records_explicit_ru_choice(self):
        state = config.new_state('a' * 40, {'xhttp': 'x.example.org'}, 'xray', block_ru=False)
        self.assertIs(state['block_ru'], False)

    def test_active_clients_and_empty_inbounds(self):
        reality = {'domain': 'r.example.org', 'private_key': 'private', 'short_id': 'aa'}
        xhttp = {'domain': 'x.example.org', 'path': '/x/'}
        state = {'clients': [{'uuid': 'one', 'enabled': True}, {'uuid': 'two', 'enabled': False}],
                 'reality': reality, 'xhttp': xhttp}
        for inbound in config.xray_config(state)['inbounds']:
            self.assertEqual([x['id'] for x in inbound['settings']['clients']], ['one'])
        state['clients'][0]['enabled'] = False
        for inbound in config.xray_config(state)['inbounds']:
            self.assertEqual(inbound['settings']['clients'], [])
