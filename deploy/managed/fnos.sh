#!/bin/bash
# Installed by build_fnos.py. The app center owns the Docker project.
# Never start/stop a container here, and never create a missing user folder.
set -eu
umask 077
seed=@SEED@
image=@IMAGE@

fail() {
    if [[ -n "${TRIM_TEMP_LOGFILE:-}" && -f "$TRIM_TEMP_LOGFILE" && ! -L "$TRIM_TEMP_LOGFILE" ]]; then
        printf '%s\n' "$1" > "$TRIM_TEMP_LOGFILE"
    else
        printf '%s\n' "$1" >&2
    fi
    exit 1
}

account() {
    [[ "${TRIM_APPNAME:-}" == avera && "${TRIM_PKGVAR:-}" == /* && "$TRIM_PKGVAR" != / &&
       -d "$TRIM_PKGVAR" && "${TRIM_UID:-}" =~ ^[1-9][0-9]*$ && "${TRIM_GID:-}" =~ ^[1-9][0-9]*$ &&
       "$TRIM_UID" != 65534 && "$TRIM_GID" != 65534 &&
       "$(id -u)" == "$TRIM_UID" && "$(id -g)" == "$TRIM_GID" ]] ||
        fail '无法确认应用专用用户或资料目录，请检查安装位置与应用权限。'
    home="$TRIM_PKGVAR/avera"
    data="$home/state"
    binding="$image:$seed:$TRIM_UID:$TRIM_GID"
}

paired() {
    [[ -d "$home" && ! -L "$home" && -d "$data" && ! -L "$data" &&
       -f "$home/manager" && ! -L "$home/manager" &&
       "$(<"$home/manager")" == "$binding" ]] ||
        fail '原安装与当前镜像、应用用户或资料目录不匹配。请恢复原安装，不要重建资料。'
    [[ ( -f "$data/paired.json" && ! -L "$data/paired.json" ) ||
       ( -f "$data/fresh.json" && ! -L "$data/fresh.json" ) ]] ||
        fail '找不到原配对记录。请保留资料，检查存储和备份。'
}

media() {
    local folder="${TRIM_DATA_ACCESSIBLE_PATHS:-}" source system
    [[ "$folder" == /* && "$folder" != *:* && "$folder" != *[[:cntrl:]]* &&
       "$folder" != / && -d "$folder" && ! -L "$folder" && -r "$folder" && -x "$folder" ]] ||
        fail '请在应用设置中授权一个可读取的片库根目录，再启动 AVera。'
    source=$(cd -P -- "$folder" && pwd -P) || fail '无法读取授权目录，请检查挂载。'
    [[ "$source" == "$folder" ]] || fail '请直接授权实际片库目录，避免使用链接或上级路径。'
    case "$source/" in
        /etc/*|/proc/*|/sys/*|/dev/*|/boot/*|/run/*|/root/*|/usr/*|/var/run/*)
            fail '不能使用系统目录，请单独授权片库目录。' ;;
    esac
    for system in "$TRIM_PKGVAR" "${TRIM_APPDEST:-}"; do
        [[ "$system" == /* ]] || fail '无法确认安装目录，请检查应用配置。'
        system=$(cd -P -- "$system" && pwd -P) || fail '无法读取应用目录，请检查存储。'
        [[ "$source/" != "$system/"* && "$system/" != "$source/"* ]] ||
            fail '片库目录与应用或资料目录重叠，请重新授权。'
    done
}

case "${1:-}" in
    install_callback)
        account
        if [[ ! -e "$home" && ! -L "$home" ]]; then
            [[ "${TRIM_APP_STATUS:-}" == INSTALL ]] || fail '请从应用中心完成首次安装。'
            mkdir -- "$home" && mkdir -- "$data" || fail '无法准备资料目录，请检查存储空间与权限。'
            # Never repopulate an existing volume even after a partial install.
            set -C
            printf '{"initial":"%s"}\n' "$seed" > "$data/fresh.json"
            printf '%s\n' "$binding" > "$home/manager"
        fi
        paired
        ;;
    start)
        account
        paired
        media
        ;;
    status)
        # A different service on the same port is not this instance.
        [[ "${TRIM_SERVICE_PORT:-}" == 8780 && -n "${TRIM_PKGVAR:-}" ]] || exit 3
        lock="$TRIM_PKGVAR/avera/state/service.lock"
        [[ -f "$lock" && ! -L "$lock" ]] || exit 3
        result=0
        flock -s -n -E 75 9 9<"$lock" || result=$?
        [[ "$result" == 75 ]] || exit 3
        response=$(curl -q --noproxy '*' --fail --silent --max-time 3 \
            'http://127.0.0.1:8780/api/v1/health') || exit 3
        [[ "$response" == *'"service":"AVera"'* && "$response" == *'"ok":true'* ]] || exit 3
        ;;
    upgrade_init|upgrade_callback|config_init|config_callback)
        account
        paired
        ;;
    stop|install_init|uninstall_init|uninstall_callback)
        # No direct engine access, no custom shutdown and no data cleanup.
        ;;
    *) fail '无法识别这项操作，请从应用中心重新打开。' ;;
esac
