"""Update the installed LITE stack from one pinned source tree."""
# Copyright (C) 2026 xPROMSx contributors
# SPDX-License-Identifier: GPL-3.0-only
import filecmp
import grp
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import tempfile

import clients
from manager_metadata import render
from config import save_state, xray_config
from connections import SUBSCRIPTION_FILES
from install import (ARCHIVE, DEPLOY_HOOK, DownloadError, HOOK, LIB, MANAGER, NGINX_HTTP,
                     NGINX_STREAM, RUNTIME, SERVICE, STATE, TMPFILES, UNIT, VERSION, WEB,
                     download, download_geodata, extract_xray, prepare_nginx, service_unit,
                     tmpfiles_content)
from runtime import CommandError, RollbackUnverified, active, applying, check_xray, remove, run, systemctl, wait_xray
from ui import error as ui_error, muted, ok, step, title


class UpdateError(RuntimeError):
    pass


def same(path, candidate):
    return path.is_file() and filecmp.cmp(path, candidate, shallow=False)


def publish_file(source, destination, mode, gid=None):
    owner = 0 if gid is None else gid
    if (same(destination, source) and destination.stat().st_mode & 0o777 == mode
            and destination.stat().st_uid == 0 and destination.stat().st_gid == owner):
        return False
    destination.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(dir=destination.parent, prefix='.lite-')
    try:
        with os.fdopen(fd, 'wb') as output, source.open('rb') as data:
            shutil.copyfileobj(data, output)
        os.chown(name, 0, owner)
        os.chmod(name, mode)
        os.replace(name, destination)
    finally:
        Path(name).unlink(missing_ok=True)
    return True


def publish_tree(source, destination, mode, gid=None, remove_stale=False, directory_mode=None):
    directory_mode = mode if directory_mode is None else directory_mode
    destination.mkdir(parents=True, exist_ok=True, mode=directory_mode)
    if not destination.is_dir():
        raise UpdateError(f'{destination}: expected directory')
    wanted = set()
    for candidate in source.rglob('*'):
        relative = candidate.relative_to(source)
        target = destination / relative
        if candidate.is_dir():
            target.mkdir(parents=True, exist_ok=True, mode=directory_mode)
            if not target.is_dir():
                raise UpdateError(f'{target}: expected directory')
            continue
        wanted.add(relative)
        publish_file(candidate, target, mode, gid)
    owner = 0 if gid is None else gid
    if destination.stat().st_uid != 0 or destination.stat().st_gid != owner:
        os.chown(destination, 0, owner)
    if destination.stat().st_mode & 0o777 != directory_mode:
        os.chmod(destination, directory_mode)
    for folder in (path for path in destination.rglob('*') if path.is_dir()):
        if folder.stat().st_uid != 0 or folder.stat().st_gid != owner:
            os.chown(folder, 0, owner)
        if folder.stat().st_mode & 0o777 != directory_mode:
            os.chmod(folder, directory_mode)
    if remove_stale:
        for old in sorted(destination.rglob('*'), reverse=True):
            if old.is_file() and old.relative_to(destination) not in wanted:
                remove(old)
            elif old.is_dir() and not any(old.iterdir()):
                remove(old)


def installed_version():
    result = subprocess.run([LIB / 'xray', 'version'], text=True, capture_output=True, check=False)
    match = re.match(r'Xray\s+(\S+)', result.stdout)
    return match.group(1) if result.returncode == 0 and match else None


def installed_manager_version():
    try:
        source = MANAGER.read_text(errors='replace')
    except OSError:
        return '(dev)'
    match = re.search(r"(?m)^MANAGER_VERSION='([^']+)'$", source)
    return match.group(1) if match else '(dev)'


def project_version(source_sha, manager_version):
    short_sha = source_sha[:7] if isinstance(source_sha, str) and source_sha else '(unknown)'
    return short_sha if manager_version == '(dev)' else f'{manager_version} ({short_sha})'


def update_summary(language, before, after):
    ru = language == 'ru'
    title('ИТОГОВАЯ СВОДКА' if ru else 'UPDATE SUMMARY')
    labels = (('Проект' if ru else 'Project', before[0], after[0]),
              ('Xray-core', before[1], after[1]),
              ('Геобазы' if ru else 'Geodata', before[2], after[2]))
    for label, old, new in labels:
        changed = old != new
        status = ('Обновлено' if changed else 'Без изменений') if ru else (
            'Updated' if changed else 'No changes')
        line = f'{label}: {old or "(unknown)"} → {new or "(unknown)"} — {status}'
        if changed:
            ok(line)
        else:
            print(muted(f'  {line}'))
    ok('Обновление завершено успешно.' if ru else 'Update completed successfully.')


def verify_stack(state, before=None):
    services = ('nginx.service', SERVICE)
    for unit in services:
        expected = True if before is None else before[unit][0]
        if active(unit) != expected:
            raise RuntimeError(f'{unit}: unexpected service state')
    run('nginx', '-t', '-q', private=True, label='nginx -t')
    if before is None or before[SERVICE][0]:
        wait_xray(role for role in ('reality', 'xhttp') if role in state)
    if before is None:
        def private(path, mode, gid=0, label=None):
            try:
                info = path.stat()
            except FileNotFoundError:
                raise UpdateError(f'{label or path}: missing') from None
            if (info.st_uid, info.st_gid, info.st_mode & 0o777) != (0, gid, mode):
                raise UpdateError(f'{label or path}: incorrect owner or permissions')
        private(STATE, 0o700)
        private(STATE / 'state.json', 0o600)
        private(RUNTIME, 0o750, RUNTIME.stat().st_gid)
        private(RUNTIME / 'config.json', 0o640, RUNTIME.stat().st_gid)
        for path, mode in ((LIB / 'xray', 0o755), (LIB / 'geoip.dat', 0o644),
                           (LIB / 'geosite.dat', 0o644), (UNIT, 0o644), (HOOK, 0o755),
                           (MANAGER, 0o755), (NGINX_HTTP, 0o600), (NGINX_STREAM, 0o644)):
            private(path, mode)
        gid = clients.SUBSCRIPTION_ROOT.stat().st_gid
        private(clients.SUBSCRIPTION_ROOT, 0o750, gid)
        for client in state['clients']:
            folder = clients.SUBSCRIPTION_ROOT / client['subscription_token']
            if not client['enabled']:
                if folder.exists():
                    raise UpdateError('disabled subscription is present')
                continue
            private(folder, 0o750, gid, 'subscription directory')
            for name in SUBSCRIPTION_FILES:
                private(folder / name, 0o640, gid, 'subscription file')
        for role in ('reality', 'xhttp'):
            if role in state and not (WEB / role / 'index.html').is_file():
                raise UpdateError(f'cover {role}: index.html missing')


def update(source, sha, language, stage, manager_version='(dev)'):
    ru = language == 'ru'
    def phase(en, russian):
        label = russian if ru else en
        title(label.upper())
    phase('Preparation', 'Подготовка')
    state_file = STATE / 'state.json'
    if not state_file.is_file():
        raise UpdateError('Сначала выполните установку.' if ru else 'Run Installation first.')
    state = json.loads(state_file.read_text())
    if state.get('identity') != 'xray-auto-lite':
        raise UpdateError('state.json: identity is not xray-auto-lite')
    previous_source_sha = state.get('source_sha')
    previous_manager_version = installed_manager_version()
    previous_xray_version = installed_version()
    previous_geodata_release = state.get('geodata_release')
    payload = stage / 'payload'
    payload.mkdir()
    binary = LIB / 'xray'
    if previous_xray_version != VERSION.removeprefix('v'):
        archive = stage / ARCHIVE
        download(f'https://github.com/XTLS/Xray-core/releases/download/{VERSION}/{ARCHIVE}', archive,
                 component='Xray archive')
        extract_xray(archive, payload)
        binary = payload / 'xray'
    release = download_geodata(payload)
    runtime = stage / 'config.json'
    save_state(runtime, xray_config(state))
    tools = source / 'assets/cover-sites/tools'
    sys.path.insert(0, str(tools))
    from generate import generate, selection
    from check import check_site
    covers = stage / 'covers'
    for role in ('reality', 'xhttp'):
        if role in state:
            cover = state[role]['cover']
            indices = selection(cover['template'], ':'.join(map(str, cover['indices'])))
            generate(cover['template'], covers / role, indices)
            problems, _, _ = check_site(covers / role)
            if problems:
                raise RuntimeError(f'Cover validation for {role}: {problems[0]}')
    subroot = stage / 'subscriptions'
    gid = clients.SUBSCRIPTION_ROOT.stat().st_gid
    original_subroot = clients.SUBSCRIPTION_ROOT
    try:
        clients.SUBSCRIPTION_ROOT = subroot
        clients.initialize_subscriptions(state, gid)
    finally:
        clients.SUBSCRIPTION_ROOT = original_subroot
    phase('Validation', 'Проверка')
    check_xray(binary, runtime, state, payload)
    http, stream = prepare_nginx(stage, state, True, set())
    nginx_group = grp.getgrgid(gid).gr_name
    unit = stage / 'unit'
    unit.write_text(service_unit('xhttp' in state))
    tmpfiles = stage / 'tmpfiles'
    if 'xhttp' in state:
        tmpfiles.write_text(tmpfiles_content(nginx_group))
    hook = stage / 'hook'
    hook.write_text(DEPLOY_HOOK)
    paths = [LIB, RUNTIME / 'config.json', STATE / 'state.json', NGINX_HTTP, NGINX_STREAM,
             UNIT, TMPFILES, HOOK, MANAGER, WEB, original_subroot]
    phase('Update', 'Обновление')
    unit_changed = not same(UNIT, unit)
    unit_published = False
    changed_services = set()
    with applying(stage, paths, ('nginx.service', SERVICE),
                  verify_rollback=lambda before: verify_stack(state, before),
                  reload_rollback=lambda: unit_published, changed_services=changed_services):
        (stage / 'applying').touch()
        xray_changed = (binary != LIB / 'xray' or not same(LIB / 'geoip.dat', payload / 'geoip.dat')
                        or not same(LIB / 'geosite.dat', payload / 'geosite.dat')
                        or not same(RUNTIME / 'config.json', runtime) or unit_changed)
        nginx_changed = not same(NGINX_HTTP, http) or not same(NGINX_STREAM, stream)
        if xray_changed:
            changed_services.add(SERVICE)
            systemctl('stop', SERVICE)
        if binary != LIB / 'xray':
            publish_file(binary, LIB / 'xray', 0o755)
        for name in ('geoip.dat', 'geosite.dat'):
            publish_file(payload / name, LIB / name, 0o644)
        publish_file(runtime, RUNTIME / 'config.json', 0o640, RUNTIME.stat().st_gid)
        for module in (source / 'assets/lite').glob('*.py'):
            publish_file(module, LIB / module.name, 0o644)
        manager = stage / 'manager.sh'
        manager.write_text(render((source / 'xray-latest.sh').read_text(), manager_version))
        publish_file(manager, MANAGER, 0o755)
        publish_file(hook, HOOK, 0o755)
        publish_file(unit, UNIT, 0o644)
        unit_published = unit_changed
        if 'xhttp' in state:
            publish_file(tmpfiles, TMPFILES, 0o644)
        else:
            TMPFILES.unlink(missing_ok=True)
        if unit_changed:
            systemctl('daemon-reload')
        publish_file(http, NGINX_HTTP, 0o600)
        publish_file(stream, NGINX_STREAM, 0o644)
        publish_tree(covers, WEB, 0o644, remove_stale=True, directory_mode=0o755)
        publish_tree(subroot, original_subroot, 0o640, gid, remove_stale=True, directory_mode=0o750)
        if xray_changed:
            systemctl('start', SERVICE)
        if nginx_changed:
            run('nginx', '-t', '-q', private=True, label='nginx -t')
            changed_services.add('nginx.service')
            systemctl('reload', 'nginx.service')
        phase('Verification', 'Проверка работоспособности')
        verify_stack(state)
        state['source_sha'] = sha
        state['geodata_release'] = release
        save_state(state_file, state)
    update_summary(language,
                   (project_version(previous_source_sha, previous_manager_version), previous_xray_version,
                    previous_geodata_release),
                   (project_version(sha, manager_version), installed_version(), release))


def main():
    source = Path(__file__).resolve().parents[2]
    sha, language, manager_version = sys.argv[1:4]
    stage = Path(tempfile.mkdtemp(prefix='xray-lite-update-'))
    preserve = False
    def interrupted(signum, _frame):
        raise InterruptedError(f'signal {signum}')
    for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
        signal.signal(sig, interrupted)
    try:
        update(source, sha, language, stage, manager_version)
    except RollbackUnverified as error:
        preserve = True
        explanation = 'ОШИБКА, ОТКАТ НЕ ПОДТВЕРЖДЁН' if language == 'ru' else 'FAILED, ROLLBACK UNVERIFIED'
        ui_error(f'{explanation}: {error}')
        return 1
    except Exception as error:
        if (stage / 'applying').exists():
            result = 'ОШИБКА, ОТКАТ УСПЕШЕН' if language == 'ru' else 'FAILED, ROLLBACK SUCCESS'
        else:
            result = 'ОШИБКА до применения' if language == 'ru' else 'FAILED before application'
        detail = f': {error}' if isinstance(error, (CommandError, DownloadError, UpdateError)) else ''
        ui_error(f'{result}: {type(error).__name__}{detail}')
        return 1
    finally:
        if not preserve:
            shutil.rmtree(stage)
    return 0


if __name__ == '__main__':
    sys.exit(main())
