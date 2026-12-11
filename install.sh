#!/bin/sh
# AI Usage installer for Linux and macOS.
#   ./install.sh                 install (or update) and start at login
#   ./install.sh --no-autostart  install without the login item
#   ./install.sh --uninstall     remove the app; your data folder is kept
#   ./install.sh --no-plasma     on KDE Plasma, keep the tray icon instead of the panel widget
#   ./install.sh --update        what the app runs to update itself: keeps the front end it has
#                                (the panel widget if installed, else the tray), leaves the panel alone
set -eu

here=$(CDPATH= cd -- "$(dirname -- "$0")" && pwd)
case "$(uname -s)" in
    Darwin) app_dir="$HOME/Library/Application Support/ai-usage-app" ;;
    *)      app_dir="${XDG_DATA_HOME:-$HOME/.local/share}/ai-usage-app" ;;
esac
bin_dir="$HOME/.local/bin"
venv="$app_dir/venv"
autostart=1
plasma=1
update=0
widget=0
want_widget=0
action=install
plasmoid_id=io.aiusage.plasmoid
for arg in "$@"; do
    case "$arg" in
        --no-autostart) autostart=0 ;;
        --no-plasma) plasma=0 ;;
        --update) update=1 ;;
        --uninstall) action=uninstall ;;
        -h|--help) sed -n '2,8p' "$0"; exit 0 ;;
        *) echo "Bilinmeyen seçenek: $arg" >&2; exit 2 ;;
    esac
done

# KDE Plasma 6 gets a panel widget (like the system's own applets) instead of a tray icon
plasma_ok=0
if [ "$(uname -s)" != Darwin ] && command -v kpackagetool6 >/dev/null 2>&1; then
    for qml in /usr/lib/qt6/qml /usr/lib64/qt6/qml /usr/lib/x86_64-linux-gnu/qt6/qml /usr/lib/aarch64-linux-gnu/qt6/qml; do
        [ -d "$qml/org/kde/plasma/workspace/dbus" ] && plasma_ok=1
    done
fi

# Runs a Plasma script in the running shell (the only safe way to touch panels: the shell
# rewrites its config file on its own schedule). Prints the script's output.
plasma_script() {
    if command -v qdbus6 >/dev/null 2>&1; then
        qdbus6 org.kde.plasmashell /PlasmaShell org.kde.PlasmaShell.evaluateScript "$1" 2>/dev/null
    elif command -v gdbus >/dev/null 2>&1; then
        gdbus call --session --dest org.kde.plasmashell --object-path /PlasmaShell \
            --method org.kde.PlasmaShell.evaluateScript "$1" 2>/dev/null
    fi
}

plasma_session() {
    case ":${XDG_CURRENT_DESKTOP:-}:" in *:KDE:*) return 0 ;; *) return 1 ;; esac
}

start_tray() {
    nohup "$venv/bin/ai-usage" --tray >/dev/null 2>&1 &
}

reload_bus() {   # dbus-broker only notices added or removed service files on a reload
    busctl --user call org.freedesktop.DBus /org/freedesktop/DBus org.freedesktop.DBus ReloadConfig >/dev/null 2>&1 ||
        gdbus call --session --dest org.freedesktop.DBus --object-path /org/freedesktop/DBus \
            --method org.freedesktop.DBus.ReloadConfig >/dev/null 2>&1 || true
}

remove_widget() {
    [ "$plasma_ok" = 1 ] || return 0
    kpackagetool6 -t Plasma/Applet -s "$plasmoid_id" >/dev/null 2>&1 || return 0
    plasma_script "panels().forEach(p => p.widgets().forEach(w => { if (w.type === '$plasmoid_id') w.remove() }))" >/dev/null || true
    kpackagetool6 -t Plasma/Applet -r "$plasmoid_id" >/dev/null 2>&1 || true
    echo "Plasma bileşeni kaldırıldı."
}

if [ "$action" = uninstall ]; then
    remove_widget
    pkill -f -- "$venv/bin/ai-usage" 2>/dev/null || true
    [ -x "$venv/bin/ai-usage-cli" ] && "$venv/bin/ai-usage-cli" uninstall || true
    reload_bus
    rm -f "$bin_dir/ai-usage" "$bin_dir/ai-usage-cli"
    rm -rf "$app_dir"
    echo "AI Usage kaldırıldı. Kayıtlı geçmiş ve ayarlar duruyor (ai-usage veri klasörü)."
    exit 0
fi

python=""
for candidate in python3.14 python3.13 python3.12 python3.11 python3.10 python3; do
    if command -v "$candidate" >/dev/null 2>&1 &&
       "$candidate" -c 'import sys, venv; sys.exit(sys.version_info < (3, 10))' 2>/dev/null; then
        python=$(command -v "$candidate")
        break
    fi
done
if [ -z "$python" ]; then
    echo "Python 3.10 veya yenisi gerekli (python3 ve venv modülü)." >&2
    echo "  Debian/Ubuntu: sudo apt install python3 python3-venv" >&2
    echo "  Fedora: sudo dnf install python3    Arch: sudo pacman -S python    macOS: brew install python" >&2
    exit 1
fi

# A distribution PySide6 with Qt Quick is reused; otherwise pip brings PySide6-Essentials.
# AI_USAGE_PIP_QT=1 forces the pip copy (for a broken or very old system Qt).
if [ "${AI_USAGE_PIP_QT:-0}" != 1 ] && "$python" -c 'import PySide6.QtQuickWidgets, PySide6.QtQuickControls2' 2>/dev/null; then
    system_qt=1
else
    system_qt=0
fi

# an update keeps the front end there is (the bus-started service may not see the desktop's name)
if [ "$update" = 1 ]; then
    want_widget=0
    [ "$plasma_ok" = 1 ] && kpackagetool6 -t Plasma/Applet -s "$plasmoid_id" >/dev/null 2>&1 && want_widget=1
elif [ "$plasma" = 1 ] && [ "$plasma_ok" = 1 ] && plasma_session; then
    want_widget=1
else
    want_widget=0
fi

echo "Python: $python"
# build from a clean copy so stale build/ folders can never leak old files into the install
src=$(mktemp -d)
# The installed venv waits beside the new one (venv.old) until the new one works; if anything
# fails it is put back, so a failed install or update leaves the previous version working.
# (A venv only works at the path it was made at: the old one goes back to the same place.)
installed=0
finish() {
    rc=$?
    rm -rf "$src"
    if [ "$installed" = 0 ] && [ -d "$venv.old" ]; then
        pkill -f -- "$venv/bin/ai-usage" 2>/dev/null || true   # one the bus started from the half-built venv
        rm -rf "$venv"
        mv "$venv.old" "$venv"
        echo "Kurulum yarıda kaldı; önceki sürüm geri kondu." >&2
        [ "$update" = 1 ] && [ "$want_widget" = 0 ] && start_tray
    fi
    exit "$rc"
}
trap finish EXIT
trap 'exit 143' HUP INT TERM
cp -R "$here/ai_usage" "$here/pyproject.toml" "$here/README.md" "$src/"
[ -d "$here/plasmoid" ] && cp -R "$here/plasmoid" "$src/"
find "$src" -name __pycache__ -prune -exec rm -rf {} +
pkill -f -- "$venv/bin/ai-usage" 2>/dev/null || true   # an older copy that is running
pkill -f -- "$venv/bin/python" 2>/dev/null || true
rm -rf "$venv.old"
[ -d "$venv" ] && mv "$venv" "$venv.old"
mkdir -p "$app_dir"
if [ "$system_qt" = 1 ]; then
    echo "Sistemdeki PySide6 kullanılacak."
    "$python" -m venv --system-site-packages "$venv"
    "$venv/bin/python" -m pip install --quiet --disable-pip-version-check --no-deps "$src"
else
    echo "PySide6-Essentials indiriliyor (bir kereye mahsus, ~100 MB)…"
    "$python" -m venv "$venv"
    "$venv/bin/python" -m pip install --quiet --disable-pip-version-check "$src"
fi
"$venv/bin/python" -c 'import ai_usage.gui' >/dev/null
# a copy the session bus started from the old venv while this one was being built
pkill -f -- "$venv/bin/ai-usage" 2>/dev/null || true

mkdir -p "$bin_dir"
ln -sf "$venv/bin/ai-usage" "$bin_dir/ai-usage"
ln -sf "$venv/bin/ai-usage-cli" "$bin_dir/ai-usage-cli"

if [ "$want_widget" = 1 ] && [ -d "$src/plasmoid" ]; then
    # the widget carries its own copy of the shared views
    mkdir -p "$src/plasmoid/contents/ui/app"
    cp "$src/ai_usage/qml/"* "$src/plasmoid/contents/ui/app/"
    if kpackagetool6 -t Plasma/Applet -s "$plasmoid_id" >/dev/null 2>&1; then
        kpackagetool6 -t Plasma/Applet -u "$src/plasmoid" >/dev/null
        upgraded=1
    else
        kpackagetool6 -t Plasma/Applet -i "$src/plasmoid" >/dev/null
        upgraded=0
    fi
    widget=1
    # the bus starts the service on the widget's first call; the login item (if any) is
    # kept for other desktops on this machine and skips Plasma
    if [ "$autostart" = 1 ]; then
        "$venv/bin/ai-usage-cli" install --plasma
    else
        "$venv/bin/ai-usage-cli" install --plasma --no-autostart
    fi
    reload_bus
    echo "Plasma bileşeni kuruldu ($plasmoid_id)."
else
    [ "$plasma" = 0 ] && [ "$update" = 0 ] && remove_widget    # --no-plasma after an earlier widget install
    if [ "$autostart" = 1 ]; then
        "$venv/bin/ai-usage-cli" install
    else
        "$venv/bin/ai-usage-cli" install --no-autostart
    fi
    reload_bus
fi
installed=1
rm -rf "$venv.old"

case ":$PATH:" in
    *":$bin_dir:"*) ;;
    *) echo "Not: $bin_dir PATH içinde değil; komutları tam yoluyla çalıştırın ya da PATH'e ekleyin." ;;
esac
echo "Kuruldu. Başlatmak için: ai-usage   (komut satırı: ai-usage-cli status)"
if [ "$widget" = 1 ] && [ "$update" = 1 ]; then
    echo "Bileşen güncellendi. Yeni görünümü oturumu yeniden açınca gelir."
elif [ "$widget" = 1 ]; then
    # put the widget on the panel that holds the system tray, just before the tray (once)
    added=$(plasma_script "
        const panel = panels().find(p => p.widgets().some(w => w.type === 'org.kde.plasma.systemtray'));
        if (!panel) { print('none'); }
        else if (panel.widgets().some(w => w.type === '$plasmoid_id')) { print('present'); }
        else {
            const tray = panel.widgets().find(w => w.type === 'org.kde.plasma.systemtray');
            const g = tray.geometry;
            panel.addWidget('$plasmoid_id', g.x, g.y, g.width, g.height);
            print('added');
        }" || true)
    case "$added" in
        *added*) echo "Bileşen panele, sistem tepsisinin yanına eklendi." ;;
        *present*)
            if [ "$upgraded" = 1 ]; then
                echo "Bileşen güncellendi. Yeni görünüm Plasma yeniden başlayınca gelir:"
                echo "  systemctl --user restart plasma-plasmashell   (ya da oturumu kapatıp açın)"
            fi ;;
        *) echo "Bileşeni panele eklemek için: panele sağ tık → Bileşen ekle → \"AI Usage\"." ;;
    esac
elif [ "$update" = 1 ] || { [ "$(uname -s)" != Darwin ] && [ -n "${DISPLAY:-}${WAYLAND_DISPLAY:-}" ]; }; then
    start_tray
    echo "Tepside başlatıldı."
fi
