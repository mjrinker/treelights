#!/usr/bin/env bash
# Installs and starts the treelights systemd service for the current user.
# Run it WITHOUT sudo (it calls sudo itself):  ./install_service.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
RUN_USER="${SUDO_USER:-$(whoami)}"

sudo tee /etc/systemd/system/treelights.service >/dev/null <<EOF
[Unit]
Description=Tree lights controller
After=network-online.target
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$DIR
# Auto-detects the IR transmit device. Uncomment to force one:
#Environment=IR_TX_DEVICE=/dev/lirc0
ExecStart=/usr/bin/python3 $DIR/app.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now treelights
sleep 2
systemctl --no-pager status treelights || true
echo
echo "Open http://$(hostname).local:8000 on your phone."
echo "Logs: journalctl -u treelights -f"
