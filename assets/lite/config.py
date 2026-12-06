"""Generate Xray's runtime configuration from LITE's private state."""
import hashlib
import json
import re
import secrets
import subprocess
import uuid

from connections import SUBSCRIPTION_PREFIX, SUBSCRIPTION_ROOT, subscription_role
from runtime import write


def valid_hostname(value):
    if len(value) > 253 or not value.isascii():
        return False
    labels = value.split('.')
    return len(labels) >= 2 and not labels[-1].isdigit() and all(
        re.fullmatch(r'[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?', label)
        for label in labels
    )


def new_state(source_sha, domains, xray, block_ru=True):
    normalized = {role: value.lower() for role, value in domains.items()}
    for domain in normalized.values():
        if not valid_hostname(domain):
            raise ValueError(f'Invalid hostname: {domain}')
    if len(set(normalized.values())) != len(normalized):
        raise ValueError('REALITY and XHTTP hostnames must differ')
    state = {'identity': 'xray-auto-lite', 'source_sha': source_sha, 'block_ru': block_ru,
             'profile': '+'.join(normalized), 'clients': [{'name': 'Default',
             'uuid': str(uuid.uuid4()), 'enabled': True, 'subscription_token': secrets.token_hex(24)}]}
    if 'reality' in normalized:
        output = subprocess.check_output([xray, 'x25519'], text=True)
        private = re.search(r'^PrivateKey:\s*(\S+)$', output, re.M)
        public = re.search(r'^Password \(PublicKey\):\s*(\S+)$', output, re.M)
        if not private or not public:
            raise ValueError('Xray x25519 did not return a key pair')
        state['reality'] = {'domain': normalized['reality'], 'private_key': private.group(1),
                            'public_key': public.group(1), 'short_id': secrets.token_hex(8)}
    if 'xhttp' in normalized:
        state['xhttp'] = {'domain': normalized['xhttp'], 'path': '/' + secrets.token_urlsafe(18) + '/'}
    return state


def save_state(path, state):
    write(path, json.dumps(state, indent=2) + '\n', 0o600)


def certificate_name(domain):
    return 'xray-auto-lite-' + hashlib.sha256(domain.encode('ascii')).hexdigest()


def nginx_stream(state, ipv6, tls=True):
    roles = [role for role in ('reality', 'xhttp') if tls and role in state]
    lines = ['map_hash_bucket_size 272;', 'map $ssl_preread_server_name $lite_route {',
             '    hostnames;']
    lines += [f"    {state[role]['domain']} lite_{role};" for role in roles]
    lines += ['    include /etc/nginx/stream-sni.d/*.conf;',
              '    default ' + (f'lite_{roles[0]}' if roles else '127.0.0.1:1') + ';', '}']
    if 'reality' in roles:
        lines += ['upstream lite_reality {', '    server 127.0.0.1:8443 max_fails=0;',
                  '    server 127.0.0.1:9443 backup;', '}']
    if 'xhttp' in roles:
        lines += ['upstream lite_xhttp { server 127.0.0.1:7443; }']
    lines += ['include /etc/nginx/stream-upstreams.d/*.conf;', 'server {',
              '    listen 443;']
    if ipv6:
        lines += ['    listen [::]:443;']
    lines += ['    proxy_protocol on;', '    ssl_preread on;',
              '    proxy_pass $lite_route;', '}']
    return '\n'.join(lines) + '\n'


def nginx_http(state, ipv6, tls):
    lines = []
    if tls and 'xhttp' in state:
        lines.append('upstream lite_xhttp_socket { server unix:/run/xray-auto-lite-socket/xhttp.sock; }')
    for role in ('reality', 'xhttp'):
        if role not in state:
            continue
        data = state[role]
        domain = data['domain']
        lines += ['server {', '    listen 80;']
        if ipv6:
            lines += ['    listen [::]:80;']
        lines += [f'    server_name {domain};', '    location ^~ /.well-known/acme-challenge/ {',
                  '        root /var/www/xray-auto-lite-acme;', '        try_files $uri =404;', '    }',
                  f'    location ^~ {SUBSCRIPTION_PREFIX} {{', '        access_log off;',
                  '        error_log /dev/null;', '        return 404;', '    }',
                  '    location / { return 301 https://$host$request_uri; }', '}']
        if not tls:
            continue
        port = 9443 if role == 'reality' else 7443
        cert = '/etc/letsencrypt/live/' + certificate_name(domain)
        lines += ['server {', f'    listen 127.0.0.1:{port} ssl proxy_protocol;',
                  '    http2 on;', '    set_real_ip_from 127.0.0.1;', '    real_ip_header proxy_protocol;',
                  f'    server_name {domain};', f'    ssl_certificate {cert}/fullchain.pem;',
                  f'    ssl_certificate_key {cert}/privkey.pem;',
                  f'    root /var/www/xray-auto-lite/{role};', '    index index.html;',
                  '    absolute_redirect off;', '    access_log off;', '    error_log /dev/null;',
                  '    error_page 404 /404.html;']
        if role == subscription_role(state):
            lines += [f'    location ^~ {SUBSCRIPTION_PREFIX} {{',
                      f'        alias {SUBSCRIPTION_ROOT}/;', '        autoindex off;',
                      '        access_log off;', '        error_log /dev/null;',
                      '        types {', '            text/plain txt;', '            application/json json;',
                      '            application/yaml yaml;', '        }',
                      '        default_type application/octet-stream;',
                      '        add_header Cache-Control "no-store" always;', '    }']
        if role == 'xhttp':
            lines += ['    http2_body_preread_size 128k;', '    client_body_buffer_size 2m;']
            lines += [f"    location ^~ {data['path']} {{", '        proxy_http_version 2;',
                      '        proxy_set_header Host $host;', '        proxy_set_header X-Real-IP $remote_addr;',
                      '        proxy_set_header X-Forwarded-For $remote_addr;',
                      '        proxy_request_buffering off;', '        proxy_buffering off;',
                      '        proxy_max_temp_file_size 0;', '        client_max_body_size 0;',
                      '        proxy_read_timeout 1h;', '        proxy_send_timeout 1h;',
                      '        proxy_pass http://lite_xhttp_socket;', '    }']
        lines += ['    location / { try_files $uri $uri/ =404; }', '}']
    return '\n'.join(lines) + '\n'


def xray_config(state):
    active_ids = [client['uuid'] for client in state['clients'] if client['enabled']]
    block_ru = state.get('block_ru', True)
    blocked_ips = ['geoip:private'] + (['geoip:ru'] if block_ru else [])
    inbounds = []
    if 'reality' in state:
        reality = state['reality']
        inbounds.append({
            'tag': 'reality', 'listen': '127.0.0.1', 'port': 8443, 'protocol': 'vless',
            'settings': {'decryption': 'none', 'clients': [{'id': uid, 'flow': 'xtls-rprx-vision'} for uid in active_ids]},
            'streamSettings': {
                'network': 'tcp', 'security': 'reality',
                'tcpSettings': {'acceptProxyProtocol': True, 'header': {'type': 'none'}},
                'realitySettings': {'show': False, 'xver': 1, 'target': '127.0.0.1:9443',
                                    'serverNames': [reality['domain']], 'privateKey': reality['private_key'],
                                    'shortIds': [reality['short_id']]},
            },
            'sniffing': {'enabled': True, 'destOverride': ['http', 'tls', 'quic'], 'routeOnly': True},
        })
    if 'xhttp' in state:
        xhttp = state['xhttp']
        inbounds.append({
            'tag': 'xhttp', 'listen': '/run/xray-auto-lite-socket/xhttp.sock,0660', 'port': 0,
            'protocol': 'vless', 'settings': {'decryption': 'none', 'clients': [{'id': uid} for uid in active_ids]},
            'streamSettings': {'network': 'xhttp', 'security': 'none',
                               'xhttpSettings': {'path': xhttp['path'], 'mode': 'stream-up'},
                               'sockopt': {'trustedXForwardedFor': ['X-Forwarded-For']}},
            'sniffing': {'enabled': True, 'destOverride': ['http', 'tls', 'quic'], 'routeOnly': True},
        })
    rules = [
            {'type': 'field', 'ip': blocked_ips, 'outboundTag': 'blocked'},
            {'type': 'field', 'protocol': ['bittorrent'], 'outboundTag': 'blocked'},
        ]
    if block_ru:
        rules.append({'type': 'field', 'domain': ['geosite:category-ru', 'domain:ipify.org',
            'domain:ifconfig.me', 'full:checkip.amazonaws.com', 'domain:ipapi.is',
            'domain:iplocate.io', 'domain:ip.sb', 'domain:2gis.com'], 'outboundTag': 'blocked'})
    return {
        'log': {'access': 'none', 'loglevel': 'error'}, 'inbounds': inbounds,
        'outbounds': [{'tag': 'direct', 'protocol': 'freedom', 'settings': {'finalRules': [
                          {'action': 'block', 'ip': blocked_ips, 'delay': 0, 'logLevel': 'none'}]}},
                      {'tag': 'blocked', 'protocol': 'blackhole'}],
        'routing': {'domainStrategy': 'AsIs', 'rules': rules},
    }
