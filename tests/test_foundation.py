"""Foundation tests: no system changes, external network or installation."""
import os
from pathlib import Path
import subprocess
import tempfile
import unittest

SCRIPT = Path(__file__).resolve().parents[1] / 'xray-latest.sh'
SHA = 'a' * 40


class Foundation(unittest.TestCase):
    def shell(self, command, *args, ref='main', input=None):
        return subprocess.run(
            ['bash', '-c', 'source "$1"; shift; ' + command, 'bash', str(SCRIPT), *args],
            env={**os.environ, 'XRAY_AUTO_REF': ref, 'NO_COLOR': '1'},
            input=input, text=True, capture_output=True, timeout=10,
        )

    def twpm_files(self, folder, os_id='ubuntu'):
        root = Path(folder)
        os_release = root / 'os-release'
        state = root / 'xray-auto-lite/state.json'
        launcher = root / 'telegram-web-proxy-manager'
        os_release.write_text(f'ID={os_id}\nVERSION_ID="26.04"\n')
        state.parent.mkdir(parents=True, exist_ok=True)
        state.write_text('{}\n')
        launcher.write_text('#!/bin/sh\n')
        launcher.chmod(0o755)
        return os_release, state, launcher

    def test_import_has_no_side_effects_and_uses_own_paths(self):
        result = self.shell('printf "%s|%s|%s|%s" "$PROJECT_REF" "$LITE_STATE_DIR" "$LITE_RUN_DIR" "$GITHUB_RAW"')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, 'main|/etc/xray-auto-lite|/run/xray-auto-lite|')
        self.assertFalse(result.stderr)

    def test_exact_ref_needs_no_network(self):
        result = self.shell('curl() { exit 99; }; pin_project_source && printf "%s|%s" "$PROJECT_REF" "$GITHUB_RAW"', ref=SHA.upper())
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stdout, f'{SHA}|https://raw.githubusercontent.com/xPROMSx/Xray-Auto-Lite/{SHA}')

    def test_main_and_tag_resolve_to_one_lite_commit(self):
        for ref in ('main', 'v1.0.0'):
            with self.subTest(ref=ref):
                result = self.shell(
                    'curl() { [[ "${*: -1}" == "https://api.github.com/repos/xPROMSx/Xray-Auto-Lite/commits/$PROJECT_REF" ]] || return 99; '
                    'printf \'{"sha":"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"}\'; }; '
                    'pin_project_source && printf "%s|%s" "$PROJECT_REF" "$GITHUB_RAW"',
                    ref=ref)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, f'{SHA}|https://raw.githubusercontent.com/xPROMSx/Xray-Auto-Lite/{SHA}')

    def test_invalid_ref_and_unavailable_source_have_no_fallback(self):
        for ref in ('../main', 'v01.0.0', 'v1.0.0-rc1', 'HEAD', 'b' * 39):
            with self.subTest(ref=ref):
                result = self.shell('curl() { exit 99; }; pin_project_source', ref=ref)
                self.assertEqual(result.returncode, 1)
                self.assertIn('Invalid XRAY_AUTO_REF', result.stdout)
        for response in ('return 22', 'printf not-json', 'printf \'{"sha":"main"}\''):
            result = self.shell(f'curl() {{ {response}; }}; pin_project_source; status=$?; [[ -z "$GITHUB_RAW" ]] || exit 98; exit "$status"')
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)

    def test_latest_resolves_stable_release_before_commit(self):
        result = self.shell(
            "curl() { case \"${*: -1}\" in */releases/latest) printf '%s' '{\"tag_name\":\"v1.2.3\"}';; */commits/v1.2.3) printf '%s' '{\"sha\":\"aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa\"}';; *) return 99;; esac; }; "
            'pin_project_source && printf "%s|%s" "$PROJECT_REF" "$PROJECT_VERSION"', ref='latest')
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertEqual(result.stdout, f'{SHA}|v1.2.3')

    def test_latest_rejects_missing_or_invalid_release(self):
        for response in ('return 22', 'printf not-json', "printf '%s' '{\"tag_name\":\"v1.0.0-rc1\"}'"):
            with self.subTest(response=response):
                result = self.shell(f'curl() {{ {response}; }}; pin_project_source', ref='latest')
                self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
                self.assertNotIn('commits/main', result.stdout)

    def test_supported_platforms(self):
        with tempfile.TemporaryDirectory() as folder:
            release = Path(folder) / 'os-release'
            for os_id, version, arch, supported in (
                ('ubuntu', '24.04', 'x86_64', True),
                ('ubuntu', '26.04', 'x86_64', True),
                ('debian', '13', 'x86_64', True),
                ('debian', '12', 'x86_64', False),
                ('ubuntu', '22.04', 'x86_64', False),
                ('ubuntu', '26.04', 'aarch64', False),
            ):
                release.write_text(f'ID="{os_id}"\nVERSION_ID="{version}"\n')
                result = self.shell(f'uname() {{ printf %s {arch}; }}; check_platform "$1"', str(release))
                self.assertEqual(result.returncode == 0, supported, result.stdout + result.stderr)

    def test_lock_blocks_peer_and_releases_on_exit(self):
        with tempfile.TemporaryDirectory() as folder:
            directory = str(Path(folder) / 'lock')
            result = self.shell(
                'acquire_stack_lock "$1" || exit $?; '
                'bash -c \'source "$1"; acquire_stack_lock "$2"\' bash "$2" "$1" 9>&-',
                directory, str(SCRIPT))
            self.assertEqual(result.returncode, 75, result.stdout + result.stderr)
            self.assertEqual((Path(directory) / 'operation.lock').stat().st_mode & 0o777, 0o600)
            self.assertEqual(Path(directory).stat().st_mode & 0o777, 0o700)
            result = self.shell('acquire_stack_lock "$1"', directory)
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    def test_bilingual_menu_and_interactive_entrypoint(self):
        for choice, label, update in (('1', 'MAIN MENU', '4. Update'),
                                      ('2', 'ГЛАВНОЕ МЕНЮ', '4. Обновление')):
            result = self.shell('select_language && manager_menu', input=choice + '\n0\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('XRAY AUTO LITE (dev)', result.stdout)
            self.assertIn('github.com/xPROMSx/Xray-Auto-Lite', result.stdout)
            self.assertNotIn('\x1b', result.stdout)
            self.assertIn(label, result.stdout)
            self.assertIn('3. Telegram Web Proxy Manager', result.stdout)
            self.assertIn(update, result.stdout)
            self.assertIn('5. Backup and Restore' if choice == '1' else '5. Резервное копирование и восстановление', result.stdout)
        result = self.shell(
            'telegram_manager_action() { printf "TWPM selected\\n"; }; '
            'select_language && manager_menu', input='1\n3\n0\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('TWPM selected', result.stdout)
        result = subprocess.run(['bash', str(SCRIPT), '-install', 'y'], capture_output=True, text=True, timeout=5)
        self.assertEqual(result.returncode, 2)
        self.assertIn('Run the manager interactively', result.stderr)

    def test_backup_restore_submenu_is_bilingual_and_honors_no_color(self):
        for language, header, backup, restore in (
                ('1', 'BACKUP AND RESTORE', 'Create backup', 'Restore from backup'),
                ('2', 'РЕЗЕРВНОЕ КОПИРОВАНИЕ И ВОССТАНОВЛЕНИЕ', 'Создать резервную копию',
                 'Восстановить из резервной копии')):
            result = self.shell('select_language && backup_restore_menu', input=language + '\n0\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn(header, result.stdout)
            self.assertIn(backup, result.stdout)
            self.assertIn(restore, result.stdout)
            self.assertIn('3. List backups' if language == '1' else '3. Список резервных копий', result.stdout)
            self.assertIn('0. Back' if language == '1' else '0. Назад', result.stdout)
            self.assertNotIn('\x1b', result.stdout)

    def test_backup_list_sorts_metadata_and_selects_number_filename_or_path(self):
        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            old = root / 'xray-auto-lite-old.tar.gz'
            new = root / 'xray-auto-lite-new.tar.gz'
            old.write_bytes(b'old')
            new.write_bytes(b'newer')
            os.utime(old, (1600000000, 1600000000))
            os.utime(new, (1700000000, 1700000000))

            for choice, selected in (('1', new), (old.name, old), (str(new), new)):
                result = self.shell(
                    'LITE_BACKUP_DIR="$1"; UI_INTERACTIVE=1; '
                    'python3() { printf "archive contents must not be read\\n"; return 91; }; '
                    'select_backup_archive && printf "SELECTED=%s\\n" "$BACKUP_ARCHIVE"',
                    folder, input=choice + '\n')
                self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
                self.assertIn(f'SELECTED={selected}', result.stdout)
                self.assertLess(result.stdout.index('xray-auto-lite-new.tar.gz'),
                                result.stdout.index('xray-auto-lite-old.tar.gz'))
                self.assertIn('2023-11-14 22:13 UTC', result.stdout)
                self.assertIn('Size: 5 bytes', result.stdout)
                self.assertNotIn('archive contents must not be read', result.stdout)
                self.assertNotIn('\x1b', result.stdout)

            russian = self.shell('LITE_BACKUP_DIR="$1"; UI_LANG=ru; UI_INTERACTIVE=1; backup_list', folder)
            self.assertEqual(russian.returncode, 0, russian.stderr)
            self.assertIn('СПИСОК РЕЗЕРВНЫХ КОПИЙ', russian.stdout)
            self.assertIn('Размер: 5 байт', russian.stdout)
            self.assertNotIn('\x1b', russian.stdout)

    def test_update_uses_shared_lock_and_selected_sha_without_menu_input(self):
        with tempfile.TemporaryDirectory() as folder:
            state = Path(folder) / 'state.json'
            state.write_text('{}')
            result = self.shell('LITE_STATE_DIR="$1"; check_platform() { :; }; '
                'acquire_stack_lock() { printf "lock\\n"; }; '
                'download_project_source() { mkdir -p "$1/assets/lite"; '
                'printf "import sys; print(sys.argv[1]); print(repr(sys.stdin.read()))\\n" > "$1/assets/lite/update.py"; }; '
                'update_stack', folder, ref=SHA, input='next-menu-choice\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertEqual(result.stdout.splitlines(), ['lock', SHA, "''"])

    def test_twpm_first_install_requires_healthy_lite_stack(self):
        with tempfile.TemporaryDirectory() as folder:
            os_release, state, launcher = self.twpm_files(folder)
            state.unlink()
            launcher.unlink()
            result = self.shell(
                'curl() { printf called; return 99; }; '
                'systemctl() { return 0; }; nginx() { return 0; }; '
                'telegram_manager_action "$1" "$2" "$3"',
                str(os_release), str(state), str(launcher))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('First run option 1', result.stdout)
            self.assertNotIn('called', result.stdout)

    def test_twpm_first_install_checks_both_services_and_nginx_config(self):
        for failed_check in ('xray', 'nginx-service', 'nginx-test'):
            with self.subTest(failed_check=failed_check), tempfile.TemporaryDirectory() as folder:
                os_release, state, launcher = self.twpm_files(folder)
                launcher.unlink()
                calls = Path(folder) / 'calls'
                result = self.shell(r'''
                    call_log=$4
                    failed_check=$5
                    systemctl() {
                        printf '%s\n' "$*" >> "$call_log"
                        [[ "$*" != *xray-auto-lite.service* || "$failed_check" != xray ]] || return 1
                        [[ "$*" != *nginx.service* || "$failed_check" != nginx-service ]] || return 1
                        return 0
                    }
                    nginx() {
                        printf 'nginx %s\n' "$*" >> "$call_log"
                        [[ "$failed_check" != nginx-test ]]
                    }
                    curl() { printf called; return 99; }
                    telegram_manager_action "$1" "$2" "$3"
                ''', str(os_release), str(state), str(launcher), str(calls), failed_check)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('First run option 1', result.stdout)
                self.assertNotIn('called', result.stdout)
                logged = calls.read_text()
                self.assertIn('is-active --quiet xray-auto-lite.service', logged)
                if failed_check != 'xray':
                    self.assertIn('is-active --quiet nginx.service', logged)
                if failed_check == 'nginx-test':
                    self.assertIn('nginx -t -q', logged)

    def test_twpm_refuses_debian_before_bootstrap_download(self):
        with tempfile.TemporaryDirectory() as folder:
            os_release, state, launcher = self.twpm_files(folder, 'debian')
            launcher.unlink()
            result = self.shell(
                'curl() { printf called; return 99; }; '
                'telegram_manager_action "$1" "$2" "$3"',
                str(os_release), str(state), str(launcher))
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('Debian 13 is not supported', result.stdout)
            self.assertNotIn('called', result.stdout)

    def test_twpm_cancel_does_not_download_bootstrap(self):
        with tempfile.TemporaryDirectory() as folder:
            os_release, state, launcher = self.twpm_files(folder)
            launcher.unlink()
            result = self.shell(
                'systemctl() { return 0; }; nginx() { return 0; }; '
                'curl() { printf called; return 99; }; '
                'telegram_manager_action "$1" "$2" "$3"',
                str(os_release), str(state), str(launcher), input='n\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('[Y/n]', result.stdout)
            self.assertNotIn('called', result.stdout)

    def test_twpm_uses_official_bootstrap_and_releases_lite_lock_fd(self):
        with tempfile.TemporaryDirectory() as folder:
            os_release, state, launcher = self.twpm_files(folder)
            launcher.write_text('#!/bin/sh\nprintf "launcher ran\\n"\n')
            result = self.shell(r'''
                systemctl() { return 0; }
                nginx() { [[ "$*" == '-t -q' ]]; }
                expected_launcher=$3
                stat() {
                    [[ $# == 4 && $1 == -c && $2 == '%u:%g:%a' &&
                       $3 == -- && $4 == "$expected_launcher" ]] || return 90
                    printf '0:0:'
                    command stat -c '%a' -- "$4"
                }
                curl() {
                    [[ $# == 11 && $1 == --proto && $2 == '=https' &&
                       $3 == --tlsv1.2 && $4 == -fsS && $5 == --connect-timeout &&
                       $6 == 10 && $7 == --max-time && $8 == 60 &&
                       $9 == https://raw.githubusercontent.com/xPROMSx/telegram-web-proxy-manager/852786ebb93c2e6ca0702f34e9da424a512beb3c/install.sh &&
                       ${10} == -o ]] || return 91
                    printf 'pinned bootstrap downloaded\n'
                    printf '%s\n' \
                        '[[ $# == 2 && $1 == --version && $2 == v1.3.6 && ! -e /proc/$BASHPID/fd/9 ]] || exit 93' \
                        'printf "bootstrap received %s %s\n" "$1" "$2"' > "${11}"
                }
                exec 9> "$4/lite-lock"
                telegram_manager_action "$1" "$2" "$3.missing" &&
                    telegram_manager_action "$1" "$2" "$3" &&
                    telegram_manager_action "$1" "$2" "$3"
            ''', str(os_release), str(state), str(launcher), folder, input='\n')
            self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
            self.assertEqual(result.stdout.count('[Y/n]'), 1)
            self.assertEqual(result.stdout.count('pinned bootstrap downloaded'), 3)
            self.assertEqual(result.stdout.count('bootstrap received --version v1.3.6'), 3)
            self.assertEqual(result.stdout.count('bootstrap completed'), 3)
            self.assertNotIn('launcher ran', result.stdout)

    def test_twpm_download_and_bootstrap_failures_keep_status(self):
        with tempfile.TemporaryDirectory() as folder:
            os_release, state, launcher = self.twpm_files(folder)
            failed_download = self.shell(
                'stat() { printf 0:0:755; }; curl() { printf partial > "${@: -1}"; return 22; }; '
                'bash() { printf "bootstrap ran\\n"; }; '
                'telegram_manager_action "$1" "$2" "$3"',
                str(os_release), str(state), str(launcher), input='\n')
            self.assertEqual(failed_download.returncode, 22)
            self.assertIn('Cannot download Telegram Web Proxy Manager bootstrap', failed_download.stderr)
            self.assertNotIn('bootstrap ran', failed_download.stdout)
            failed_bootstrap = self.shell(
                'systemctl() { return 0; }; nginx() { return 0; }; '
                'stat() { printf 0:0:755; }; '
                'curl() { while (($#)); do if [[ $1 == -o ]]; then printf fixture > "$2"; return 0; fi; shift; done; }; '
                'bash() { return 37; }; '
                'telegram_manager_action "$1" "$2" "$3"',
                str(os_release), str(state), str(launcher), input='\n')
            self.assertEqual(failed_bootstrap.returncode, 37)
            self.assertIn('bootstrap failed (exit 37)', failed_bootstrap.stderr)
            empty_download = self.shell(
                'stat() { printf 0:0:755; }; curl() { : > "${@: -1}"; }; '
                'bash() { printf "bootstrap ran\\n"; }; '
                'telegram_manager_action "$1" "$2" "$3"',
                str(os_release), str(state), str(launcher), input='\n')
            self.assertEqual(empty_download.returncode, 1)
            self.assertIn('bootstrap download is empty', empty_download.stderr)
            self.assertNotIn('bootstrap ran', empty_download.stdout)

    def test_twpm_existing_launcher_must_be_owned_regular_file(self):
        with tempfile.TemporaryDirectory() as folder:
            os_release, state, launcher = self.twpm_files(folder)
            target = Path(folder) / 'launcher-target'
            target.write_text('must not run\n')
            launcher.unlink()
            launcher.symlink_to(target)
            result = self.shell(
                'curl() { printf called; return 99; }; '
                'telegram_manager_action "$1" "$2" "$3"',
                str(os_release), str(state), str(launcher))
            self.assertEqual(result.returncode, 1, result.stdout + result.stderr)
            self.assertIn('Unsafe Telegram Manager launcher', result.stdout)
            self.assertNotIn('called', result.stdout)

    def test_install_children_cannot_consume_next_menu_choice(self):
        result = self.shell(r"""
            check_platform() { :; }
            acquire_stack_lock() { :; }
            pin_project_source() { :; }
            curl() { bash -c 'IFS= read -r answer && printf "Child consumed menu input\n"; exit 0'; }
            tar() { :; }
            python3() { :; }
            client_management() { printf 'Saved connections selected\n'; }
            select_language && manager_menu
        """, ref=SHA, input='1\n1\n2\nxhttp.example.test\nY\nY\n2\n0\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertNotIn('Child consumed menu input', result.stdout)
        self.assertIn('Saved connections selected', result.stdout)

    def test_security_prompt_defaults_to_yes_and_accepts_no(self):
        for answer, expected in (('', 'yes'), ('Y', 'yes'), ('y', 'yes'), ('N', 'no'), ('n', 'no')):
            with self.subTest(answer=answer):
                result = self.shell(r'''
                    check_platform() { :; }
                    acquire_stack_lock() { :; }
                    pin_project_source() { :; }
                    curl() { :; }
                    tar() { :; }
                    python3() { printf 'args: %s\n' "$*"; }
                    install_stack
                ''', ref=SHA, input='2\nxhttp.example.test\nY\n' + answer + '\n')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn('--security=' + expected, result.stdout)

    def test_ru_block_prompt_is_bilingual_defaults_and_passes_choice(self):
        for language, answer, expected, prompt in (
            ('en', '', 'yes', 'Block Russian IP addresses, domains and selected IP check services?'),
            ('en', 'Y', 'yes', 'Block Russian IP addresses, domains and selected IP check services?'),
            ('ru', 'y', 'yes', 'Блокировать российские IP-адреса, домены и отдельные сервисы проверки IP?'),
            ('ru', 'N', 'no', 'Блокировать российские IP-адреса, домены и отдельные сервисы проверки IP?'),
            ('ru', 'n', 'no', 'Блокировать российские IP-адреса, домены и отдельные сервисы проверки IP?'),
        ):
            with self.subTest(language=language, answer=answer):
                result = self.shell(r'''
                    UI_LANG=$1
                    check_platform() { :; }
                    acquire_stack_lock() { :; }
                    pin_project_source() { :; }
                    curl() { :; }
                    tar() { :; }
                    python3() { printf 'args: %s\n' "$*"; }
                    install_stack
                ''', language, ref=SHA, input='2\nxhttp.example.test\n' + answer + '\nY\n')
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn(prompt + ' [Y/n]: ', result.stdout)
                self.assertIn('--block-ru=' + expected, result.stdout)
                self.assertIn('--security=yes', result.stdout)

    def test_ru_block_prompt_retries_invalid_input_and_eof_stops_before_changes(self):
        result = self.shell(r'''
            check_platform() { :; }
            acquire_stack_lock() { printf 'LOCK\n'; }
            pin_project_source() { printf 'PIN\n'; }
            curl() { printf 'DOWNLOAD\n'; }
            tar() { :; }
            python3() { printf 'INSTALL %s\n' "$*"; }
            install_stack
        ''', ref=SHA, input='2\nxhttp.example.test\ninvalid\nn\nY\n')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Enter Y or N.', result.stdout)
        self.assertIn('LOCK', result.stdout)
        result = self.shell(r'''
            check_platform() { :; }
            acquire_stack_lock() { printf 'LOCK\n'; }
            pin_project_source() { printf 'PIN\n'; }
            install_stack
        ''', ref=SHA, input='2\nxhttp.example.test\n')
        self.assertNotEqual(result.returncode, 0)
        self.assertNotIn('LOCK', result.stdout)
        self.assertNotIn('PIN', result.stdout)

    def test_ru_block_prompt_and_security_are_independent(self):
        for ru, security in (('n', 'Y'), ('y', 'n')):
            result = self.shell(r'''
                check_platform() { :; }
                acquire_stack_lock() { :; }
                pin_project_source() { :; }
                curl() { :; }
                tar() { :; }
                python3() { printf 'args: %s\n' "$*"; }
                install_stack
            ''', ref=SHA, input=f'2\nxhttp.example.test\n{ru}\n{security}\n')
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertIn('--block-ru=' + ('no' if ru == 'n' else 'yes'), result.stdout)
            self.assertIn('--security=' + ('no' if security == 'n' else 'yes'), result.stdout)
