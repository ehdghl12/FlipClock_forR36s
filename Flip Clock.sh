#!/bin/bash

port_dir="$(cd -- "$(dirname -- "$0")" && pwd)" || exit 1
app_dir="$port_dir/flipclock"
log="$app_dir/log.txt"
service=emulationstation.service

if [[ "${1:-}" == "--display-handoff" ]]; then
    # This retry runs outside the menu's service so it can return the display.
    exec >> "$log" 2>&1
    trap 'sudo -n systemctl start "$service"' EXIT
    trap 'exit 130' INT
    trap 'exit 143' TERM
    sudo -n systemctl stop "$service" || exit 20
    export SDL_VIDEODRIVER=kmsdrm
    python3 -B -u "$app_dir/clock.py"
    exit $?
fi

if { : > "$log"; } 2>/dev/null; then
    exec >> "$log" 2>&1
fi

if ! command -v python3 >/dev/null 2>&1; then
    printf '%s\n' 'Flip Clock requires the system Python 3.7 or later.'
    exit 1
fi

direct_display=0
if [[ -d /dev/dri && -z "${DISPLAY:-}" && -z "${WAYLAND_DISPLAY:-}" ]]; then
    export SDL_VIDEODRIVER="${SDL_VIDEODRIVER:-kmsdrm}"
    if [[ "$SDL_VIDEODRIVER" == "kmsdrm" ]]; then
        direct_display=1
    fi
fi

python3 -B -u "$app_dir/clock.py" "$@"
status=$?

# Some ArkOS builds continue to hold DRM while a port starts.
# Keep the normal menu launch as the first attempt.
if [[ $status == 20 && $direct_display == 1 && $# == 0 ]] &&
    [[ -w "$log" ]] &&
    command -v systemd-run >/dev/null 2>&1 &&
    systemctl is-active --quiet "$service"; then
    printf '%s\n' 'Retrying with the display released by EmulationStation.'
    sudo -n systemd-run --quiet --collect --uid="$(id -u)" --gid="$(id -g)" \
        /bin/bash "$port_dir/Flip Clock.sh" --display-handoff && exit 0
fi
exit "$status"
