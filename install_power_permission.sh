#!/usr/bin/env bash
# Lets the app shut down and restart the Pi without a password (those two commands only).
# Run once on the Pi:  bash ~/treelights/install_power_permission.sh
set -e
user="${SUDO_USER:-$USER}"
tmp="$(mktemp)"
trap 'rm -f "$tmp"' EXIT
echo "$user ALL=(root) NOPASSWD: /usr/bin/systemctl poweroff, /usr/bin/systemctl reboot" > "$tmp"
sudo visudo -cf "$tmp"
sudo install -m 440 -o root -g root "$tmp" /etc/sudoers.d/treelights-power
echo "Done. The app can now shut down and restart this Pi."
