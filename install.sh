#!/bin/sh
# Klipper AutoBeanZ installer
# Supports standard SBC Klipper (~/klipper) and Nebula Pad / SimpleAF (/usr/data/klipper).

set -eu

REPO_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PLUGIN_SRC="${REPO_DIR}/klippy/extras/auto_beanz.py"
CFG_DIR_SRC="${REPO_DIR}/config/auto_beanz"

KLIPPER_DIR=""
CONFIG_DIR=""
MOONRAKER_CONF=""
UNINSTALL=0
NO_RESTART=0

usage() {
    cat <<EOF
Usage: $0 [options]
  -k <path>   Path to Klipper directory (auto-detected if omitted)
  -c <path>   Path to printer_data/config directory (auto-detected if omitted)
  -m <path>   Path to moonraker.conf (auto-detected if omitted)
  -u          Uninstall AutoBeanZ symlink
  -n          Do not restart Klipper after installing
  -h          Show this help message
EOF
}

while getopts "k:c:m:unh" opt; do
    case "$opt" in
        k) KLIPPER_DIR="$OPTARG" ;;
        c) CONFIG_DIR="$OPTARG" ;;
        m) MOONRAKER_CONF="$OPTARG" ;;
        u) UNINSTALL=1 ;;
        n) NO_RESTART=1 ;;
        h) usage; exit 0 ;;
        *) usage; exit 1 ;;
    esac
done

detect_paths() {
    if [ -z "$KLIPPER_DIR" ]; then
        if [ -d "${HOME}/klipper" ]; then
            KLIPPER_DIR="${HOME}/klipper"
        elif [ -d "/usr/data/klipper" ]; then
            KLIPPER_DIR="/usr/data/klipper"
        fi
    fi

    if [ -z "$CONFIG_DIR" ]; then
        if [ -d "${HOME}/printer_data/config" ]; then
            CONFIG_DIR="${HOME}/printer_data/config"
        elif [ -d "/usr/data/printer_data/config" ]; then
            CONFIG_DIR="/usr/data/printer_data/config"
        elif [ -d "${HOME}/klipper_config" ]; then
            CONFIG_DIR="${HOME}/klipper_config"
        fi
    fi

    if [ -z "$MOONRAKER_CONF" ] && [ -n "$CONFIG_DIR" ]; then
        if [ -f "${CONFIG_DIR}/moonraker.conf" ]; then
            MOONRAKER_CONF="${CONFIG_DIR}/moonraker.conf"
        fi
    fi
}

link_plugin() {
    if [ -z "$KLIPPER_DIR" ] || [ ! -d "${KLIPPER_DIR}/klippy/extras" ]; then
        echo "ERROR: Could not find Klipper extras directory. Pass -k <klipper_dir>." >&2
        exit 1
    fi
    target="${KLIPPER_DIR}/klippy/extras/auto_beanz.py"
    if [ "$UNINSTALL" -eq 1 ]; then
        if [ -L "$target" ] || [ -f "$target" ]; then
            rm -f "$target"
            echo "Removed ${target}"
        else
            echo "Nothing to remove at ${target}"
        fi
        return 0
    fi

    ln -sf "$PLUGIN_SRC" "$target"
    echo "Linked ${target} -> ${PLUGIN_SRC}"
}

install_sample_config() {
    if [ "$UNINSTALL" -eq 1 ] || [ -z "$CONFIG_DIR" ] || [ ! -d "$CONFIG_DIR" ]; then
        return 0
    fi
    dest_dir="${CONFIG_DIR}/auto_beanz"
    mkdir -p "$dest_dir"

    for src_file in "${CFG_DIR_SRC}"/*.cfg; do
        [ -f "$src_file" ] || continue
        base_name="$(basename "$src_file")"
        dest_file="${dest_dir}/${base_name}"
        if [ ! -f "$dest_file" ]; then
            cp "$src_file" "$dest_file"
            echo "Copied ${base_name} to ${dest_file}"
        else
            echo "Existing ${dest_file} found; leaving untouched."
        fi
    done
    echo "Config folder ready: ${dest_dir}"
    echo "Add '[include auto_beanz/auto_beanz.cfg]' to your printer.cfg!"
}

add_moonraker_update_manager() {
    if [ "$UNINSTALL" -eq 1 ] || [ -z "$MOONRAKER_CONF" ] || [ ! -f "$MOONRAKER_CONF" ]; then
        return 0
    fi
    if grep -q "\[update_manager auto_beanz\]" "$MOONRAKER_CONF"; then
        echo "Moonraker update_manager entry already present in ${MOONRAKER_CONF}"
        return 0
    fi

    origin_url="$(git -C "$REPO_DIR" config --get remote.origin.url 2>/dev/null || true)"
    if [ -z "$origin_url" ]; then
        origin_url="https://github.com/MysteriousRSA/Klipper_AutoBeanZ.git"
    fi

    cat <<EOF >> "$MOONRAKER_CONF"

[update_manager auto_beanz]
type: git_repo
path: ${REPO_DIR}
origin: ${origin_url}
install_script: install.sh
managed_services: klipper
primary_branch: main
EOF
    echo "Added [update_manager auto_beanz] to ${MOONRAKER_CONF}"
}

restart_klipper() {
    if [ "$NO_RESTART" -eq 1 ]; then
        echo "Skipping Klipper restart (-n)."
        return 0
    fi
    if command -v systemctl >/dev/null 2>&1 && systemctl list-unit-files 2>/dev/null | grep -q "^klipper\.service"; then
        echo "Restarting klipper service via systemctl..."
        sudo systemctl restart klipper
    elif [ -x "/etc/init.d/S55klipper" ]; then
        echo "Restarting klipper via /etc/init.d/S55klipper..."
        /etc/init.d/S55klipper restart
    else
        echo "Please restart Klipper manually from Mainsail/Fluidd."
    fi
}

detect_paths
link_plugin
install_sample_config
add_moonraker_update_manager
restart_klipper
echo "Done."
