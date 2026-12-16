#!/bin/bash
set -eu
cd "$(dirname "$0")"
test "$(findmnt -no FSTYPE -T .)" = tmpfs
echo '90a0c80dd5fca1e3fa1f311e3b44c27ce8fee6a68f616fab059c5541f2c5256a  ocr.onnx' | sha256sum -c -
test -r /mnt/sdcard/pbl5-edge/best1.engine
export PYTHONDONTWRITEBYTECODE=1
python3 -c 'import events, edge'
conf="$XDG_RUNTIME_DIR/systemd/user/pbl5-edge.service.d/zzz-events.conf"
printf '[Service]\nExecStart=\nExecStart=/usr/bin/python3 -u %s/edge.py\n' "$PWD" > "$conf"
systemctl --user daemon-reload
systemctl --user restart pbl5-edge
for i in $(seq 1 35); do
  if python3 -c 'import urllib.request,json;v=json.load(urllib.request.urlopen("http://127.0.0.1:18093/status",timeout=2));print(v["state"],v["sent"],v["pending"])' 2>/dev/null; then exit 0; fi
  sleep 1
done
mv "$conf" "$PWD/failed.conf"
systemctl --user daemon-reload
systemctl --user restart pbl5-edge
exit 1
