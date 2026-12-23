#!/bin/sh
# Klipper AutoBeanZ ([beanz]) installer
# Supports standard SBC Klipper (~/klipper) and Nebula Pad / SimpleAF (/usr/data/klipper).

set -eu

REPO_DIR="$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)"
PLUGIN_SRC="${REPO_DIR}/klippy/extras/beanz.py"
CFG_SRC="${REPO_DIR}/config/beanz/beanz.cfg"
PROMPTS_SRC="${REPO_DIR}/config/beanz/beanz_prompts.cfg"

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
  -u          Uninstall Beanz symlink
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
    target="${KLIPPER_DIR}/klippy/extras/beanz.py"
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

install_config() {
    if [ "$UNINSTALL" -eq 1 ] || [ -z "$CONFIG_DIR" ] || [ ! -d "$CONFIG_DIR" ]; then
        return 0
    fi
    dest_dir="${CONFIG_DIR}/beanz"
    mkdir -p "$dest_dir"

    dest_cfg="${dest_dir}/beanz.cfg"
    if [ ! -f "$dest_cfg" ]; then
        cp "$CFG_SRC" "$dest_cfg"
        echo "Created ${dest_cfg}"
    else
        echo "Existing ${dest_cfg} found; leaving untouched."
    fi

    dest_prompts="${dest_dir}/beanz_prompts.cfg"
    if [ -f "$PROMPTS_SRC" ] && [ ! -f "$dest_prompts" ]; then
        cp "$PROMPTS_SRC" "$dest_prompts"
        echo "Created ${dest_prompts}"
    elif [ -f "$dest_prompts" ]; then
        echo "Existing ${dest_prompts} found; leaving untouched."
    fi
    echo "Include in printer.cfg with: [include beanz/beanz.cfg]"
    echo "Optional Fluidd/Mainsail popup wizard: [include beanz/beanz_prompts.cfg]"
}

add_moonraker_update_manager() {
    if [ "$UNINSTALL" -eq 1 ] || [ -z "$MOONRAKER_CONF" ] || [ ! -f "$MOONRAKER_CONF" ]; then
        return 0
    fi
    if grep -q "\[update_manager beanz\]" "$MOONRAKER_CONF" || grep -q "\[update_manager auto_beanz\]" "$MOONRAKER_CONF"; then
        echo "Moonraker update_manager entry already present in ${MOONRAKER_CONF}"
        return 0
    fi

    origin_url="$(git -C "$REPO_DIR" config --get remote.origin.url 2>/dev/null || true)"
    if [ -z "$origin_url" ]; then
        origin_url="https://github.com/MysteriousRSA/Klipper_AutoBeanZ.git"
    fi

    cat <<EOF >> "$MOONRAKER_CONF"

[update_manager beanz]
type: git_repo
path: ${REPO_DIR}
origin: ${origin_url}
install_script: install.sh
managed_services: klipper
primary_branch: main
EOF
    echo "Added [update_manager beanz] to ${MOONRAKER_CONF}"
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
install_config
add_moonraker_update_manager
restart_klipper
echo "Done."
