#!/usr/bin/env bash
# Installs and starts the Google Home bridge as a systemd service for the current user.
# Run setup_bridge.py first. Run this WITHOUT sudo (it calls sudo itself):  ./install_bridge_service.sh
set -e
DIR="$(cd "$(dirname "$0")" && pwd)"
RUN_USER="${SUDO_USER:-$(whoami)}"

if [ ! -f "$DIR/bridge_config.json" ]; then
  echo "bridge_config.json not found. Run first: python3 setup_bridge.py"
  exit 1
fi

sudo tee /etc/systemd/system/treelights-bridge.service >/dev/null <<EOF
[Unit]
Description=Tree lights Google Home bridge
After=network-online.target treelights.service
Wants=network-online.target

[Service]
User=$RUN_USER
WorkingDirectory=$DIR
ExecStart=/usr/bin/python3 $DIR/google_bridge.py
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
EOF

sudo systemctl daemon-reload
sudo systemctl enable --now treelights-bridge
sleep 2
systemctl --no-pager status treelights-bridge || true
echo
echo "Check it locally with: curl -s http://127.0.0.1:8001/healthz"
echo "Logs: journalctl -u treelights-bridge -f"
