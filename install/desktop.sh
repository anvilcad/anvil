#!/usr/bin/env bash
# App-menu entry and icon for `anvil desktop`.
#   install/desktop.sh install|remove      (run from the checkout root)
# Exec points into this checkout, which is where ownbox keeps the tool; rerunning
# rewrites it, so it follows a move. The icon goes into the user hicolor theme so
# Icon=anvil resolves. StartupWMClass (X11) and app/package.json desktopName
# (Wayland app_id) tie the running window to this entry, so the dock shows the icon.
set -euo pipefail
share="${XDG_DATA_HOME:-$HOME/.local/share}"
entry="$share/applications/anvil.desktop"
svg="$share/icons/hicolor/scalable/apps/anvil.svg"
png="$share/icons/hicolor/512x512/apps/anvil.png"
case "${1:-}" in
  install)
    mkdir -p "$(dirname "$entry")" "$(dirname "$svg")" "$(dirname "$png")"
    cp app/build/icon.svg "$svg"
    cp app/build/icon.png "$png"
    printf '%s\n' '[Desktop Entry]' 'Type=Application' 'Name=anvil' \
      'Comment=CAD modeller with a general physics engine' \
      "Exec=$PWD/agent/.venv/bin/anvil desktop" 'Icon=anvil' 'StartupWMClass=anvil-app' \
      'Terminal=false' 'Categories=Graphics;Engineering;' > "$entry"
    if command -v gtk-update-icon-cache >/dev/null; then
      gtk-update-icon-cache -q -t "$share/icons/hicolor" 2>/dev/null || true
    fi
    echo "anvil: app-menu entry and icon installed" ;;
  remove)
    rm -f "$entry" "$svg" "$png"
    echo "anvil: app-menu entry and icon removed" ;;
  *) echo "usage: install/desktop.sh install|remove" >&2; exit 2 ;;
esac
