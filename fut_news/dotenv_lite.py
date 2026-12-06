"""아주 작은 .env 읽기 (표준 라이브러리만). 'KEY=값' 줄만, # 주석·따옴표 허용, BOM 허용."""
from __future__ import annotations

from pathlib import Path


def read_env(path: Path) -> dict[str, str]:
    path = Path(path)
    if not path.exists():
        return {}
    out = {}
    for line in path.read_text(encoding="utf-8-sig").splitlines():
        s = line.strip()
        if not s or s.startswith("#") or "=" not in s:
            continue
        k, _, v = s.partition("=")
        k, v = k.strip().removeprefix("export ").strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        out[k] = v
    return out
