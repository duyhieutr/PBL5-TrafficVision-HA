"""Read-only observations. VRRP and database elections are independent."""
import json
from pathlib import Path
import time
import httpx
import asyncio
from fastapi import APIRouter
from ..clients.mongodb_service import get_mongodb_service

router = APIRouter()
NODES = ("192.0.2.11","192.0.2.12")
STATUS = Path(__file__).resolve().parents[2]/".ha-state"/"status.json"


@router.get("/ha/local")
def local():
    try:
        state = json.loads(STATUS.read_text())
        if state["expected"] in NODES and 0 <= time.time()-state["timestamp"] < 10:
            return state
    except (OSError,KeyError,TypeError,ValueError):
        pass
    return {}


async def _read(client, url, timeout):
    try:
        res = await client.get(url,timeout=timeout)
        res.raise_for_status()
        value = res.json()
        if isinstance(value,dict):
            return value
    except (httpx.HTTPError, ValueError):
        pass
    return {}


@router.get("/ha")
async def ha():
    here = local()
    hosts = [here] if here else []
    expected = here.get("expected")
    async with httpx.AsyncClient(trust_env=False) as client:
        calls = [_read(client, get_mongodb_service().base_url+"/v1/ha/members", 3)]
        if expected in NODES and here.get('actual')==expected:
            peer = next(ip for ip in NODES if ip!=expected)
            calls.append(_read(client, f"http://{peer}:8000/v1/ha/local", .8))
        db, *other = await asyncio.gather(*calls)
        if other and other[0].get("expected")==peer:
            hosts.append(other[0])
    return {"hosts":hosts, "local":expected, "vip":"192.0.2.100",
            "database":db.get("state","unavailable"), "members":db.get("members",[])}
