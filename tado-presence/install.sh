#!/bin/bash
# Installeert de Tado-dienst voor deze gebruiker en een menu-item met de logs.
set -euo pipefail
here="$(cd "$(dirname "$0")" && pwd)"
bin="${HOME}/.local/bin"
apps="${HOME}/.local/share/applications"
unit_dir="${HOME}/.config/systemd/user"
mkdir -p "$bin" "$apps" "$unit_dir"
install -m 755 "$here/tado_away.py" "$bin/tado-away"
install -m 755 "$here/tado-away-status" "$bin/tado-away-status"
sed "s|%h|${HOME}|g" "$here/tado-away.desktop" > "$apps/tado-away.desktop"
install -m 644 "$here/tado-away.service" "$unit_dir/tado-away.service"
systemctl --user daemon-reload
systemctl --user enable tado-away.service
if command -v update-desktop-database >/dev/null 2>&1; then
  update-desktop-database "$apps" >/dev/null 2>&1 || true
fi
if [[ ! -f "${HOME}/.tado-shelly-state.json" ]]; then
  echo "Nog geen Tado-login op deze computer. Daarna start de dienst:"
  echo "  ${bin}/tado-away --login"
  echo "  systemctl --user start tado-away.service"
else
  systemctl --user restart tado-away.service
  echo "Dienst gestart."
fi
if command -v loginctl >/dev/null 2>&1; then
  if sudo -n loginctl enable-linger "$USER" 2>/dev/null; then
    echo "Blijft ook draaien na een herstart, zonder dat je bent ingelogd."
  else
    echo "Voor draaien na een herstart zonder ingelogde sessie, eenmalig:"
    echo "  sudo loginctl enable-linger $USER"
  fi
fi
echo "In het menu: Tado verwarming. Dat opent de status en de logs."
