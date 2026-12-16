"""Resolve only the two known demo inputs at capture time, preserving camera identity."""
from pathlib import Path

_LOCAL = {
    "http://192.0.2.12:8080/" + name: Path("/pbl5-video") / name
    for name in ("cam4.avi", "demo3.mp4")
}


def video_input(source: str) -> str:
    path = _LOCAL.get(source)
    return str(path) if path and path.is_file() else source
