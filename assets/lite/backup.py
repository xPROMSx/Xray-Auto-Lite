"""Create and restore XRAY AUTO LITE state backups."""
import argparse
from datetime import datetime, timezone
import gzip
import hashlib
import io
import json
import os
from pathlib import Path
import platform
import re
import subprocess
import sys
import tarfile
import tempfile

from config import valid_hostname
from ui import error, ok, title, warn

BACKUPS = Path('/var/backups/xray-auto-lite')
IDENTITY = 'xray-auto-lite'


def os_info(path=Path('/etc/os-release')):
    values = {}
    for line in path.read_text().splitlines():
        if '=' in line:
            key, value = line.split('=', 1)
            values[key] = value.strip().strip('"').strip("'")
    return values.get('ID'), values.get('VERSION_ID')


def architecture():
    return {'x86_64': 'amd64'}.get(platform.machine(), platform.machine())


def validate_state(state):
    if not isinstance(state, dict) or state.get('identity') != IDENTITY:
        raise ValueError('state.json identity is not xray-auto-lite')
    roles = [role for role in ('reality', 'xhttp') if role in state]
    if state.get('profile') != '+'.join(roles) or not roles:
        raise ValueError('state.json profile does not match its transports')
    domains = []
    for role in roles:
        data = state[role]
        required = ('domain', 'private_key', 'public_key', 'short_id') if role == 'reality' else ('domain', 'path')
        if not isinstance(data, dict) or any(not isinstance(data.get(key), str) or not data[key] for key in required):
            raise ValueError(f'state.json {role} transport fields are incomplete')
        if not valid_hostname(data['domain']):
            raise ValueError(f'state.json {role} domain is invalid')
        domains.append(data['domain'].lower())
        if role == 'xhttp' and not re.fullmatch(r'/[A-Za-z0-9_-]+/', data['path']):
            raise ValueError('state.json XHTTP path is invalid')
        if not isinstance(data.get('cover'), dict) or not isinstance(data['cover'].get('template'), str) or not isinstance(data['cover'].get('indices'), list):
            raise ValueError(f'state.json {role} cover selection is incomplete')
    if len(set(domains)) != len(domains):
        raise ValueError('state.json transport domains must be unique')
    if 'block_ru' in state and not isinstance(state['block_ru'], bool):
        raise ValueError('state.json block_ru must be boolean')
    if 'enhanced_security' in state and not isinstance(state['enhanced_security'], bool):
        raise ValueError('state.json enhanced_security must be boolean')
    clients = state.get('clients')
    if not isinstance(clients, list):
        raise ValueError('state.json clients must be a list')
    uuids, tokens = set(), set()
    import uuid
    for client in clients:
        if (not isinstance(client, dict) or not isinstance(client.get('name'), str) or not client['name']
                or not client['name'].isprintable() or not isinstance(client.get('enabled'), bool)
                or not isinstance(client.get('subscription_token'), str)
                or not re.fullmatch(r'[0-9a-f]{48}', client['subscription_token'])):
            raise ValueError('state.json client fields are invalid')
        try:
            client_id = str(uuid.UUID(client['uuid']))
        except (ValueError, AttributeError, TypeError):
            raise ValueError('state.json client UUID is invalid') from None
        if client_id != client['uuid'] or client_id in uuids or client['subscription_token'] in tokens:
            raise ValueError('state.json client UUIDs and subscription tokens must be unique')
        uuids.add(client_id)
        tokens.add(client['subscription_token'])
    return roles


def read_backup(path, target_os=None, target_version=None, target_arch=None):
    try:
        with gzip.open(path, 'rb') as stream:
            compressed = stream.read()
        with tarfile.open(fileobj=io.BytesIO(compressed), mode='r:') as archive:
            members = archive.getmembers()
            names = [member.name for member in members]
            if sorted(names) != ['meta.json', 'state.json'] or len(set(names)) != 2:
                raise ValueError('archive must contain exactly meta.json and state.json')
            if any(not member.isfile() or member.name.startswith('/') or '..' in Path(member.name).parts for member in members):
                raise ValueError('archive contains an unsupported member')
            payloads = {member.name: archive.extractfile(member).read() for member in members}
    except (OSError, EOFError, tarfile.TarError) as error:
        raise ValueError(f'backup archive is unreadable: {error}') from None
    try:
        metadata = json.loads(payloads['meta.json'])
        state = json.loads(payloads['state.json'])
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise ValueError('archive metadata or state is not valid JSON') from None
    if (not isinstance(metadata, dict) or metadata.get('identity') != IDENTITY
            or type(metadata.get('format_version')) is not int or metadata['format_version'] != 1
            or any(not isinstance(metadata.get(key), str) or not metadata[key]
                   for key in ('created', 'os_id', 'os_version', 'arch', 'state_sha256'))):
        raise ValueError('backup identity or format_version is unsupported')
    try:
        if datetime.fromisoformat(metadata['created']).utcoffset() != timezone.utc.utcoffset(None):
            raise ValueError
    except ValueError:
        raise ValueError('backup creation time must be UTC') from None
    if hashlib.sha256(payloads['state.json']).hexdigest() != metadata.get('state_sha256'):
        raise ValueError('state.json SHA256 does not match meta.json')
    roles = validate_state(state)
    if target_os is not None:
        if (metadata.get('os_id'), metadata.get('os_version'), metadata.get('arch')) != (target_os, target_version, target_arch):
            raise ValueError('backup OS, VERSION_ID or architecture does not match this host')
        if target_os not in ('ubuntu', 'debian') or (target_os == 'ubuntu' and target_version not in ('24.04', '26.04')) or (target_os == 'debian' and target_version != '13') or target_arch != 'amd64':
            raise ValueError('Restore supports Ubuntu 24.04/26.04 and Debian 13 amd64')
    return state, roles, metadata


def create_backup(state_file, directory=BACKUPS):
    raw = Path(state_file).read_bytes()
    try:
        state = json.loads(raw)
    except json.JSONDecodeError:
        raise ValueError(f'{state_file}: invalid JSON') from None
    validate_state(state)
    directory.mkdir(mode=0o700, parents=True, exist_ok=True)
    if os.geteuid() == 0:
        os.chown(directory, 0, 0)
    directory.chmod(0o700)
    os_id, version = os_info()
    metadata = {'identity': IDENTITY, 'format_version': 1,
                'created': datetime.now(timezone.utc).isoformat(timespec='seconds'),
                'os_id': os_id, 'os_version': version, 'arch': architecture(),
                'state_sha256': hashlib.sha256(raw).hexdigest()}
    stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
    destination = directory / f'xray-auto-lite-{stamp}.tar.gz'
    fd, temporary = tempfile.mkstemp(prefix='.backup-', suffix='.tmp', dir=directory)
    os.fchmod(fd, 0o600)
    try:
        with os.fdopen(fd, 'wb') as stream, tarfile.open(fileobj=stream, mode='w:gz') as archive:
            for name, content in (('meta.json', json.dumps(metadata, sort_keys=True).encode() + b'\n'),
                                  ('state.json', raw)):
                info = tarfile.TarInfo(name)
                info.size, info.mode, info.uid, info.gid = len(content), 0o600, 0, 0
                archive.addfile(info, io.BytesIO(content))
        read_backup(temporary)
        os.chmod(temporary, 0o600)
        if os.geteuid() == 0:
            os.chown(temporary, 0, 0)
        os.link(temporary, destination)
    finally:
        Path(temporary).unlink(missing_ok=True)
    return destination


def restore(path, language, source_sha, manager_version='(dev)'):
    ru = language == 'ru'
    os_id, version = os_info()
    state, roles, _ = read_backup(path, os_id, version, architecture())
    warn('Восстановление заменит существующие данные XRAY AUTO LITE данными из резервной копии. Требуются корректный DNS и доступность HTTP-01.' if ru else
         'Restore will replace existing XRAY AUTO LITE data with the backup. Correct DNS and HTTP-01 reachability are required.')
    answer = input('Продолжить восстановление? [y/N]: ' if ru else 'Continue restore? [y/N]: ')
    if answer.strip().lower() not in ('y', 'yes'):
        return
    security = state.get('enhanced_security')
    if security is None:
        while True:
            answer = input('Enhance VPS security? [Y/n]: ' if not ru else 'Усилить безопасность VPS? [Y/n]: ')
            if answer.strip().lower() in ('', 'y', 'yes'):
                security = True
                break
            if answer.strip().lower() in ('n', 'no'):
                security = False
                break
            print('Enter Y or N.' if not ru else 'Введите Y или N.')
    import install
    domains = {role: state[role]['domain'] for role in roles}
    with tempfile.TemporaryDirectory(prefix='xray-lite-restore-') as directory:
        install.install(Path(__file__).resolve().parents[2], source_sha,
                        domains, language, Path(directory), security=security,
                        block_ru=state.get('block_ru', True), manager_version=manager_version, state=state)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('action', choices=('backup', 'restore'))
    parser.add_argument('path')
    parser.add_argument('language', choices=('en', 'ru'))
    parser.add_argument('--source-sha', default='')
    parser.add_argument('--manager-version', default='(dev)')
    args = parser.parse_args()
    try:
        if args.action == 'backup':
            path = create_backup(args.path)
            title('РЕЗЕРВНОЕ КОПИРОВАНИЕ' if args.language == 'ru' else 'BACKUP')
            ok(f'Архив создан: {path}' if args.language == 'ru' else f'Backup created: {path}')
            warn('Архив содержит приватные ключи и другие конфиденциальные данные. Храните его отдельно от VPS.' if args.language == 'ru' else
                 'The archive contains private keys and other confidential data. Store it separately from the VPS.')
        else:
            if not args.source_sha:
                parser.error('--source-sha is required for restore')
            restore(args.path, args.language, args.source_sha, args.manager_version)
    except (RuntimeError, ValueError, OSError, subprocess.SubprocessError) as failure:
        error(f'Ошибка резервной копии: {failure}' if args.language == 'ru' else f'Backup/Restore failed: {failure}', sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
