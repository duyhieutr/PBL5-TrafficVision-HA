"""Render example addresses in a fresh checkout, before starting any services."""
from ipaddress import IPv4Address
from pathlib import Path
import argparse, re
root=Path(__file__).resolve().parents[1]
def configure():
    parser=argparse.ArgumentParser()
    for key in ('main','backup','edge','vip'):
        parser.add_argument('--'+key, required=True, type=IPv4Address)
    parser.add_argument('--interfaces', nargs=2, required=True)
    parser.add_argument('--apply', action='store_true')
    args=parser.parse_args()
    addresses=[args.main,args.backup,args.edge,args.vip]
    if len(set(addresses))!=4 or not all(re.fullmatch('[A-Za-z0-9_.-]{1,15}',s) for s in args.interfaces):
        parser.error('Use four distinct addresses and two Linux interface names')
    changes=dict(zip(['192.0.2.'+str(n) for n in (11,12,13,100)]+['nic_main','nic_backup'],list(map(str,addresses))+args.interfaces))
    pattern=re.compile('|'.join(map(re.escape,changes)))
    for name in ['.env.example','backend/tools/ha_probe.py','backend/api/v1/ha.py','backend/tests/test_ai5.py','jetson-edge/edge.py','jetson-edge/events.py','frontend/src/components/HaIndicator.tsx','frontend/src/pages/LiveMonitor.tsx','infrastructure/keepalived.conf.example','backend/core/streaming/local_demo.py','backend/core/streaming/mjpeg.py']:
        path=root/name
        new,n=pattern.subn(lambda m:changes[m.group()],path.read_text())
        if n:
            print(name,n)
            if args.apply:
                path.write_text(new)
if __name__=='__main__':
    configure()
