#!/bin/bash
# XRAY AUTO LITE - https://github.com/xPROMSx/Xray-Auto-Lite
# UI adapted from 3X-UI AUTO NGINX.
# Copyright (C) 2026 xPROMSx contributors
# Material added by xPROMSx contributors is licensed GPL-3.0-only.
# Inherited material keeps its authors' rights; see THIRD_PARTY_NOTICES.md.
# Additional attribution terms: see docs/NOTICE.md.

MANAGER_VERSION='(dev)'
UI_LANG=en
UI_INTERACTIVE=0

ui_text() {
    local format=$1
    [[ ${UI_LANG:-en} != ru ]] || format=$2
    shift 2
    # Formats are literal UI text; domains, URLs and credentials are arguments.
    # shellcheck disable=SC2059
    printf "$format" "$@"
}

msg_color_enabled() { [[ -t 1 && ${TERM:-dumb} != dumb && ! ${NO_COLOR+x} ]]; }

msg_inf() { if msg_color_enabled; then printf '\e[1;38;5;166m%s\e[0m\n' "$1"; else printf '%s\n' "$1"; fi; }

msg_err() { if msg_color_enabled; then printf '\e[1;31m%s\e[0m\n' "$1"; else printf '%s\n' "$1"; fi; }

ui_rule() {
    if msg_color_enabled; then printf '\e[38;5;166m%s\e[0m\n' '------------------------------------------------------------'
    else printf '%s\n' '------------------------------------------------------------'; fi
}

ui_frame() {
    if msg_color_enabled; then printf '\e[38;5;166m%s\e[0m\n' '============================================================'
    else printf '%s\n' '============================================================'; fi
}

ui_title() {
    printf '\n'; ui_frame
    if [[ ${3:-} == centered ]]; then
        local title=$1 line centered
        while [[ -n $title ]]; do
            line=${title:0:60}
            printf -v centered '%*s%s' "$(((60 - ${#line}) / 2))" '' "$line"
            msg_inf "$centered"
            title=${title:60}
        done
    else
        msg_inf "  $1"
    fi
    if [[ ${2:-0} == 1 ]]; then ui_back '      © xPROMSx · github.com/xPROMSx/Xray-Auto-Lite'; fi
    ui_frame; printf '\n'
}

ui_header() {
    ui_title "XRAY AUTO LITE $MANAGER_VERSION" "${2:-0}" centered
    msg_inf "  $1"; ui_rule
}

ui_prompt() {
    ui_rule; ui_text '  Select an option: ' '  Выберите пункт: '
}

ui_back() {
    if [[ -t 1 && ${TERM:-dumb} != dumb && ! ${NO_COLOR+x} ]]; then
        printf '\e[2m%s\e[0m\n' "$1"
    else printf '%s\n' "$1"; fi
}

select_language() {
    local answer
    while true; do
        ui_header 'SELECT LANGUAGE / ВЫБЕРИТЕ ЯЗЫК' 1
        printf '\n  1. English\n  2. Русский\n'
        ui_back '  3. Exit / Выход'
        printf '\n'; ui_rule; printf '  Select / Выбор: '
        IFS= read -r answer || return 1
        case "$answer" in
            1) UI_LANG=en; UI_INTERACTIVE=1; return 0 ;;
            2) UI_LANG=ru; UI_INTERACTIVE=1; return 0 ;;
            3) return 1 ;;
            *) printf 'Invalid selection / Неверный выбор.\n' ;;
        esac
    done
}

# Sourcing this file never installs packages, changes services or accesses the network.
PROJECT_REF="${XRAY_AUTO_REF:-latest}"
PROJECT_VERSION='(dev)'
PROJECT_STABLE_TAG_PATTERN='v(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)\.(0|[1-9][0-9]*)'
LITE_STATE_DIR=/etc/xray-auto-lite
LITE_RUN_DIR=/run/xray-auto-lite
LITE_BACKUP_DIR=/var/backups/xray-auto-lite
GITHUB_RAW=

pin_project_source() {
    local revision=$PROJECT_REF response
    PROJECT_VERSION='(dev)'
    if [[ $revision == latest ]]; then
        response=$(curl -q -fsSL --connect-timeout 10 --max-time 30 \
            "https://api.github.com/repos/xPROMSx/Xray-Auto-Lite/releases/latest") || {
            msg_err 'Cannot obtain the latest stable LITE release.'; return 1;
        }
        revision=$(printf '%s' "$response" | python3 -c 'import json,sys; print(json.load(sys.stdin)["tag_name"])' 2>/dev/null) || {
            msg_err 'Invalid latest LITE release response.'; return 1;
        }
        if [[ ! $revision =~ ^$PROJECT_STABLE_TAG_PATTERN$ ]]; then
            msg_err 'Invalid latest LITE release tag.'; return 1
        fi
    elif [[ $revision =~ ^[a-fA-F0-9]{40}$ && ! ${XRAY_AUTO_REF+x} && $MANAGER_VERSION != '(dev)' ]]; then
        PROJECT_VERSION=$MANAGER_VERSION
    fi
    if [[ $revision =~ ^$PROJECT_STABLE_TAG_PATTERN$ ]]; then PROJECT_VERSION=$revision; fi
    if [[ "$revision" != main && ! "$revision" =~ ^[a-fA-F0-9]{40}$ &&
          ! "$revision" =~ ^$PROJECT_STABLE_TAG_PATTERN$ ]]; then
        msg_err 'Invalid XRAY_AUTO_REF: use latest, main, an exact 40-hex commit SHA, or a stable vMAJOR.MINOR.PATCH tag.'
        return 1
    fi
    if [[ ! "$revision" =~ ^[a-fA-F0-9]{40}$ ]]; then
        response=$(curl -q -fsSL --connect-timeout 10 --max-time 30 \
            "https://api.github.com/repos/xPROMSx/Xray-Auto-Lite/commits/$revision") || {
            msg_err 'Cannot resolve the selected LITE revision.'
            return 1
        }
        revision=$(printf '%s' "$response" | python3 -c 'import json,re,sys; value=json.load(sys.stdin)["sha"]; sys.exit(1) if not isinstance(value,str) or not re.fullmatch("[0-9a-f]{40}",value) else print(value)' 2>/dev/null) || {
            msg_err 'Invalid LITE source revision returned by GitHub.'
            return 1
        }
    fi
    PROJECT_REF=${revision,,}
    GITHUB_RAW="https://raw.githubusercontent.com/xPROMSx/Xray-Auto-Lite/$PROJECT_REF"
}

download_project_source() {
    local stage=$1
    curl -q -fsSL --connect-timeout 15 --max-time 180 \
        "https://codeload.github.com/xPROMSx/Xray-Auto-Lite/tar.gz/$PROJECT_REF" \
        -o "$stage/source.tar.gz" || { msg_err "Cannot download LITE source $PROJECT_REF."; return 1; }
    tar -xzf "$stage/source.tar.gz" -C "$stage" --strip-components=1
}

check_os() {
    local os_id='' os_version='' key value
    while IFS='=' read -r key value || [[ -n "$key" ]]; do
        case "$value" in \"*\"|\'*\') value=${value:1:-1} ;; esac
        case "$key" in ID) os_id=$value ;; VERSION_ID) os_version=$value ;; esac
    done < "${1:-/etc/os-release}"

    case "${os_id}" in
        ubuntu)
            [[ "$os_version" == "24.04" || "$os_version" == "26.04" ]] && return 0
            ;;
        debian)
            [[ "$os_version" == "13" ]] && return 0
            ;;
    esac

    msg_err "$(ui_text 'Unsupported OS: %s %s' 'Неподдерживаемая ОС: %s %s' "$os_id" "$os_version")"
    ui_text '\nThis script supports:\n  Ubuntu 24.04 / 26.04\n  Debian 13\n' '\nПоддерживаемые ОС:\n  Ubuntu 24.04 / 26.04\n  Debian 13\n'
    ui_text '\nPlease reinstall your server with one of the supported OS versions and try again.\n' '\nУстановите на сервер одну из поддерживаемых версий ОС и повторите запуск.\n'
    return 1
}

check_platform() {
    check_os "$@" || return 1
    if [[ $(uname -m) != x86_64 ]]; then
        msg_err "$(ui_text 'Unsupported architecture: amd64 required.' 'Неподдерживаемая архитектура: требуется amd64.')"
        return 1
    fi
}

# One lock for future modifying operations; no historical peers or lock formats.
acquire_stack_lock() {
    local directory=${1:-$LITE_RUN_DIR} path
    path=$directory/operation.lock
    mkdir -p -m 0700 -- "$directory" || return 1
    (umask 077; : >> "$path") || return 1
    exec 9<> "$path" || return 1
    if ! flock -n 9; then
        exec 9>&-
        msg_err "$(ui_text 'Another LITE operation is running.' 'Выполняется другая операция LITE.')"
        return 75
    fi
}

client_management() (
    if [[ ! -r $LITE_STATE_DIR/state.json ]]; then
        ui_text 'No saved connections. Run installation first.\n' 'Нет сохранённых подключений. Сначала выполните установку.\n'
        return 1
    fi
    acquire_stack_lock || return
    python3 /usr/local/lib/xray-auto-lite/clients.py "$UI_LANG"
)

telegram_manager_action() (
    # TWPM owns its lifecycle; do not inherit LITE's operation lock.
    exec 9>&-
    local status stage='' launcher=${3:-/usr/local/bin/telegram-web-proxy-manager}
    if [[ -e $launcher || -L $launcher ]]; then
        [[ -f $launcher && ! -L $launcher && $(stat -c '%u:%g:%a' -- "$launcher") == 0:0:755 ]] || {
            msg_err "$(ui_text 'Unsafe Telegram Manager launcher; refusing to continue.' 'Небезопасный launcher Telegram Manager; дальнейшая работа отменена.')"; exit 1;
        }
    else
        local os_release=${1:-/etc/os-release} state_file=${2:-$LITE_STATE_DIR/state.json}
        local ID='' VERSION_ID='' answer
        . "$os_release"
        if [[ $ID != ubuntu || ( $VERSION_ID != 24.04 && $VERSION_ID != 26.04 ) ]]; then
            msg_err "$(ui_text 'Telegram Web Proxy Manager supports Ubuntu 24.04 and 26.04; Debian 13 is not supported.' 'Telegram Web Proxy Manager поддерживает Ubuntu 24.04 и 26.04; Debian 13 не поддерживается.')"
            exit 0
        fi
        if [[ ! -f $state_file ]] || ! systemctl is-active --quiet xray-auto-lite.service ||
           ! systemctl is-active --quiet nginx.service || ! nginx -t -q; then
            msg_err "$(ui_text 'First run option 1 - Install XRAY AUTO LITE and verify its running Nginx stack before installing Telegram Web Proxy Manager.' 'Сначала выполните пункт 1 — Установить XRAY AUTO LITE и проверьте работу его стека Nginx перед установкой Telegram Web Proxy Manager.')"
            exit 0
        fi
        ui_text 'Install Telegram Web Proxy Manager now? [Y/n]: ' 'Установить Telegram Web Proxy Manager сейчас? [Y/n]: '
        IFS= read -r answer || exit 0
        [[ -z $answer || $answer == y || $answer == Y ]] || exit 0
    fi
    umask 077
    stage=$(mktemp -d) || exit $?
    trap 'rm -rf -- "$stage"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    trap 'exit 129' HUP
    status=0
    curl --proto '=https' --tlsv1.2 -fsS --connect-timeout 10 --max-time 60 \
        https://raw.githubusercontent.com/xPROMSx/telegram-web-proxy-manager/852786ebb93c2e6ca0702f34e9da424a512beb3c/install.sh \
        -o "$stage/install.sh" || status=$?
    if (( status )); then
        msg_err "$(ui_text 'Cannot download Telegram Web Proxy Manager bootstrap from GitHub.' 'Не удалось загрузить bootstrap Telegram Web Proxy Manager с GitHub.')" >&2
        exit "$status"
    fi
    [[ -s $stage/install.sh ]] || {
        msg_err "$(ui_text 'Telegram Web Proxy Manager bootstrap download is empty.' 'Загружен пустой bootstrap Telegram Web Proxy Manager.')" >&2; exit 1;
    }
    if bash "$stage/install.sh" --version v1.3.6; then status=0; else status=$?; fi
    if (( status == 0 )); then
        msg_inf "$(ui_text 'Telegram Web Proxy Manager bootstrap completed.' 'Bootstrap Telegram Web Proxy Manager завершён.')"
    else
        msg_err "$(ui_text 'Telegram Web Proxy Manager bootstrap failed (exit %d).' 'Bootstrap Telegram Web Proxy Manager завершился с ошибкой (код %d).' "$status")" >&2
    fi
    exit "$status"
)

install_stack() (
    local choice role name stage security block_ru
    local -a roles=() domains=()
    check_platform || return
    ui_text '\nInstallation fully replaces the existing proxy stack.\n' '\nУстановка полностью заменяет существующий прокси-стек.\n'
    printf '  1. VLESS RAW REALITY Vision\n  2. VLESS XHTTP TLS\n'
    ui_text '  3. Both connections\n  0. Back\n' '  3. Оба подключения\n  0. Назад\n'
    ui_prompt
    IFS= read -r choice || return 1
    case "$choice" in
        0) return 0 ;;
        1) roles=(reality) ;;
        2) roles=(xhttp) ;;
        3) roles=(reality xhttp) ;;
        *) ui_text 'Invalid profile.\n' 'Неверный профиль.\n'; return 1 ;;
    esac
    for role in "${roles[@]}"; do
        ui_text '  %s hostname: ' '  Домен %s: ' "${role^^}"
        IFS= read -r name || return 1
        domains+=("--$role=$name")
    done
    while :; do
        ui_text 'Block Russian IP addresses, domains and selected IP check services? [Y/n]: ' \
                'Блокировать российские IP-адреса, домены и отдельные сервисы проверки IP? [Y/n]: '
        IFS= read -r block_ru || return 1
        case "$block_ru" in
            ''|[Yy]) block_ru=yes; break ;;
            [Nn]) block_ru=no; break ;;
            *) ui_text 'Enter Y or N.\n' 'Введите Y или N.\n' ;;
        esac
    done
    while :; do
        ui_text 'Enhance VPS security? [Y/n]: ' 'Усилить безопасность VPS? [Y/n]: '
        IFS= read -r security || return 1
        case "$security" in
            ''|[Yy]) security=yes; break ;;
            [Nn]) security=no; break ;;
            *) ui_text 'Enter Y or N.\n' 'Введите Y или N.\n' ;;
        esac
    done
    # The manager keeps its terminal input. The install subshell has no more prompts.
    exec </dev/null
    umask 022
    printf '\nLITE phase: operation lock\n'
    acquire_stack_lock || return
    if ! command -v curl >/dev/null || ! command -v python3 >/dev/null ||
        [[ ! -s /etc/ssl/certs/ca-certificates.crt ]]; then
        printf 'LITE phase: bootstrap APT\n'
        apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update &&
            DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y --no-install-recommends \
                ca-certificates curl python3 || return 1
    fi
    printf 'LITE phase: project source\n'
    pin_project_source || return
    stage=$(mktemp -d) || return
    trap 'rm -rf -- "$stage"' EXIT
    download_project_source "$stage" || return
    python3 "$stage/assets/lite/install.py" "$PROJECT_REF" "$UI_LANG" "--manager-version=$PROJECT_VERSION" \
        "--block-ru=$block_ru" "--security=$security" "${domains[@]}"
)

update_stack() (
    local stage
    check_platform || { ui_text 'FAILED before application.\n' 'ОШИБКА до применения.\n'; return 1; }
    if [[ ! -r $LITE_STATE_DIR/state.json ]]; then
        ui_text 'Run Installation first.\n' 'Сначала выполните установку.\n'
        ui_text 'FAILED before application.\n' 'ОШИБКА до применения.\n'
        return 1
    fi
    exec </dev/null
    acquire_stack_lock || { ui_text 'FAILED before application.\n' 'ОШИБКА до применения.\n'; return 1; }
    pin_project_source || { ui_text 'FAILED before application.\n' 'ОШИБКА до применения.\n'; return 1; }
    stage=$(mktemp -d) || { ui_text 'FAILED before application.\n' 'ОШИБКА до применения.\n'; return 1; }
    trap 'rm -rf -- "$stage"' EXIT
    download_project_source "$stage" || { ui_text 'FAILED before application.\n' 'ОШИБКА до применения.\n'; return 1; }
    python3 "$stage/assets/lite/update.py" "$PROJECT_REF" "$UI_LANG" "$PROJECT_VERSION"
)

backup_list() {
    local archive timestamp size entry number=0
    local -a found=()
    BACKUP_CHOICES=()
    for archive in "$LITE_BACKUP_DIR"/*.tar.gz; do
        [[ -f $archive && ! -L $archive ]] || continue
        timestamp=$(stat -c %Y -- "$archive") || return 1
        found+=("$timestamp"$'\t'"$archive")
    done
    if (( ${#found[@]} )); then
        while IFS= read -r -d '' entry; do BACKUP_CHOICES+=("${entry#*$'\t'}"); done \
            < <(printf '%s\0' "${found[@]}" | LC_ALL=C sort -z -t $'\t' -k1,1nr -k2r)
    fi
    ui_title "$(ui_text 'BACKUP LIST' 'СПИСОК РЕЗЕРВНЫХ КОПИЙ')"
    ui_text '  Archives found: %d\n' '  Найдено архивов: %d\n' "${#BACKUP_CHOICES[@]}"
    for archive in "${BACKUP_CHOICES[@]}"; do
        number=$((number+1))
        timestamp=$(stat -c %Y -- "$archive") || return 1
        size=$(stat -c %s -- "$archive") || return 1
        timestamp=$(date -u -d "@$timestamp" '+%Y-%m-%d %H:%M UTC') || return 1
        printf '\n  [%d] %s\n' "$number" "$timestamp"
        ui_text '      Size: %s bytes\n      Archive: %s\n' '      Размер: %s байт\n      Архив: %s\n' \
            "$size" "${archive##*/}"
    done
    (( number )) || ui_text '  No backups found.\n' '  Резервные копии не найдены.\n'
    ui_rule
}

select_backup_archive() {
    local choice number
    backup_list || return 1
    ui_text '  Select an archive number, filename or absolute path (empty to cancel): ' \
        '  Выберите номер, имя файла или абсолютный путь (пустой ввод — отмена): '
    IFS= read -r choice || return 2
    [[ -n $choice ]] || return 2
    if [[ $choice =~ ^[0-9]+$ && ${#choice} -lt 8 ]]; then
        number=$((10#$choice))
        (( number > 0 && number <= ${#BACKUP_CHOICES[@]} )) || {
            ui_text 'Invalid archive number.\n' 'Некорректный номер архива.\n'; return 1;
        }
        BACKUP_ARCHIVE=${BACKUP_CHOICES[number-1]}
    elif [[ $choice == /* ]]; then
        BACKUP_ARCHIVE=$choice
    elif [[ $choice != */* && $choice != *'..'* ]]; then
        BACKUP_ARCHIVE=$LITE_BACKUP_DIR/$choice
    else
        ui_text 'Enter an archive number, filename or absolute path.\n' \
            'Укажите номер, имя файла или абсолютный путь.\n'
        return 1
    fi
}

backup_stack() (
    acquire_stack_lock || return
    if [[ ! -r $LITE_STATE_DIR/state.json ]]; then
        ui_text 'XRAY AUTO LITE is not installed or state.json is missing.\n' 'XRAY AUTO LITE не установлен или отсутствует state.json.\n'
        return 1
    fi
    python3 /usr/local/lib/xray-auto-lite/backup.py backup "$LITE_STATE_DIR/state.json" "$UI_LANG"
)

restore_stack() (
    local archive stage selection=0
    check_platform || return
    select_backup_archive || selection=$?
    case $selection in 2) return 0 ;; 1) return 1 ;; esac
    archive=$BACKUP_ARCHIVE
    acquire_stack_lock || return
    umask 022
    if ! command -v curl >/dev/null || ! command -v python3 >/dev/null ||
        [[ ! -s /etc/ssl/certs/ca-certificates.crt ]]; then
        printf 'LITE phase: bootstrap APT\n'
        apt-get -o Acquire::Retries=3 -o APT::Update::Error-Mode=any update &&
            DEBIAN_FRONTEND=noninteractive apt-get -o DPkg::Lock::Timeout=300 install -y --no-install-recommends \
                ca-certificates curl python3 || return 1
    fi
    pin_project_source || return
    stage=$(mktemp -d) || return
    trap 'rm -rf -- "$stage"' EXIT
    download_project_source "$stage" || return
    python3 "$stage/assets/lite/backup.py" restore "$archive" "$UI_LANG" \
        "--source-sha=$PROJECT_REF" "--manager-version=$PROJECT_VERSION"
)

backup_restore_menu() {
    local choice
    while true; do
        ui_header "$(ui_text 'BACKUP AND RESTORE' 'РЕЗЕРВНОЕ КОПИРОВАНИЕ И ВОССТАНОВЛЕНИЕ')"
        ui_text '\n  1. Create backup\n  2. Restore from backup\n  3. List backups\n' \
            '\n  1. Создать резервную копию\n  2. Восстановить из резервной копии\n  3. Список резервных копий\n'
        ui_back "$(ui_text '  0. Back' '  0. Назад')"
        printf '\n'; ui_prompt
        IFS= read -r choice || return 0
        case "$choice" in
            0) return 0 ;;
            1) backup_stack || : ;;
            2) restore_stack || : ;;
            3) backup_list || : ;;
            *) ui_text 'Invalid selection.\n' 'Неверный выбор.\n' ;;
        esac
    done
}

manager_menu() {
    local choice
    while true; do
        ui_header "$(ui_text 'MAIN MENU' 'ГЛАВНОЕ МЕНЮ')" 1
        ui_text '\n  1. Install\n  2. Client management\n  3. Telegram Web Proxy Manager\n  4. Update\n  5. Backup and Restore\n' '\n  1. Установить\n  2. Управление клиентами\n  3. Telegram Web Proxy Manager\n  4. Обновление\n  5. Резервное копирование и восстановление\n'
        ui_back "$(ui_text '  0. Exit' '  0. Выход')"
        printf '\n'; ui_prompt
        IFS= read -r choice || return 0
        case "$choice" in
            0) return 0 ;;
            1) install_stack || ui_text 'Installation failed.\n' 'Установка завершилась ошибкой.\n' ;;
            2) client_management || : ;;
            3) telegram_manager_action || : ;;
            4) update_stack || : ;;
            5) backup_restore_menu ;;
            *) ui_text 'Invalid selection.\n' 'Неверный выбор.\n' ;;
        esac
    done
}

entrypoint() {
    if (( $# )) || [[ ! -t 0 || ! -t 1 ]]; then
        printf '%s\n' 'Run the manager interactively without arguments.' >&2
        return 2
    fi
    select_language || return 0
    if (( EUID != 0 )); then
        ui_text 'Run as root.\n' 'Запустите от root.\n' >&2
        return 1
    fi
    manager_menu
}

if [[ ${BASH_SOURCE[0]} == "$0" ]]; then entrypoint "$@"; fi
