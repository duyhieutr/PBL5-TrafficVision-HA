#!/bin/bash
# Keep the complete check below the existing Keepalived three-second timeout.
exec /usr/bin/timeout --kill-after=0.2s 2s /usr/bin/python3 - <<'PY'
import concurrent.futures
import json
import sys
import urllib.request

def check(item):
    port, path = item
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    with opener.open('http://127.0.0.1:{}{}'.format(port, path), timeout=0.8) as response:
        if response.status != 200:
            return False
        if port == 3000:
            return b'<html' in response.read(65536).lower()
        result = json.load(response)
    if result.get('status') != 'ok':
        return False
    if port == 8002:
        return result.get('mongodb') == 'connected'
    return result.get('service') == 'Traffic Violation Detection Backend'

try:
    with concurrent.futures.ThreadPoolExecutor(max_workers=3) as executor:
        healthy = all(executor.map(check, ((3000, '/'), (8000, '/health'), (8002, '/health'))))
    sys.exit(0 if healthy else 1)
except Exception:
    sys.exit(1)
PY
