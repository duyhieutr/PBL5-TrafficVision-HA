#!/usr/bin/env bash
set -eu
cd "$(dirname "$0")"
mkdir -p ../.ha-state
if [ ! -e ../.ha-state/.gitignore ]; then printf '*\n' > ../.ha-state/.gitignore; fi
mkdir -p "$HOME/.config/systemd/user"
cat > "$HOME/.config/systemd/user/pbl5-ha-observer.service" <<UNIT
[Unit]
Description=PBL5 read-only VIP monitor

[Service]
Environment=PBL5_HOST1=${PBL5_HOST1:-laptop1}
Environment=PBL5_HOST2=${PBL5_HOST2:-laptop2}
ExecStart=/usr/bin/python3 "$PWD/ha_probe.py"
Restart=on-failure
RestartSec=10
NoNewPrivileges=yes

[Install]
WantedBy=default.target
UNIT
systemctl --user daemon-reload
systemctl --user enable pbl5-ha-observer.service
systemctl --user restart pbl5-ha-observer.service
