"""Run as the desktop user on each laptop. Observe only, never change the VIP."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import time

NODES = {
    os.getenv("PBL5_HOST1","laptop1"): ("192.0.2.11", "nic_main"),
    os.getenv("PBL5_HOST2","laptop2"): ("192.0.2.12", "nic_backup"),
}
VIP = "192.0.2.100"
OUT = Path(__file__).resolve().parents[1]/".ha-state"/"status.json"


def read(*args):
    return subprocess.run(args, capture_output=True, text=True, timeout=2).stdout.strip()


def snapshot():
    expected, iface = NODES[socket.gethostname().lower().split('.')[0]]
    info = json.loads(read("ip","-j","-4","addr","show","dev",iface) or "[]")
    ips = [ip["local"] for nic in info for ip in nic.get("addr_info",[])]
    alive = read("systemctl","is-active","keepalived")=="active"
    # Only report a BACKUP if Keepalived actually announced it this boot.
    log = read("journalctl","-b","-u","keepalived","--no-pager","-o","cat","-n","180")
    changes = re.findall(r"\(VI_TRAFFIC\) Entering (BACKUP|MASTER|FAULT) STATE",log,re.I)
    role = "UNKNOWN"
    if not alive:
        role = "STOPPED"
    elif expected not in ips:
        role = "IP_MISMATCH"
    elif VIP in ips:
        role = "MASTER"
    elif changes and changes[-1].upper() in ("BACKUP","FAULT"):
        role = changes[-1].upper()
    return dict(expected=expected, actual=expected if expected in ips else next((ip for ip in ips if ip!=VIP),None),
                vip=VIP in ips, role=role, timestamp=time.time())


if __name__=="__main__":
    OUT.parent.mkdir(exist_ok=True)
    while True:
        try:
            state = snapshot()
            temp = OUT.with_suffix(".tmp")
            temp.write_text(json.dumps(state))
            os.replace(temp, OUT)
        except (OSError, ValueError, KeyError, subprocess.TimeoutExpired):
            pass  # Consumers reject expired data.
        time.sleep(2)
