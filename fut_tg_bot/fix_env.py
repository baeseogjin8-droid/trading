""".env 형식 자동 수정 (사용자가 직접 실행). 값은 화면에 보여주지 않는다.

고치는 것: 줄 앞 '- ' 제거, 'NAME: 값' → 'NAME=값', 값 앞뒤 공백·따옴표 제거, 필요 없는 줄 삭제,
          TELEGRAM_BOT_USERNAME / DRY_RUN 이 없으면 기본값(Ehrhart_bot / true) 추가.
원본은 .env.bak 으로 남긴다 (git 제외).

사용: .venv\\Scripts\\python fix_env.py [.env 경로]
"""
from __future__ import annotations

import sys
from pathlib import Path

from config import HERE, KNOWN, REQUIRED

DEFAULTS = {"TELEGRAM_BOT_USERNAME": "Ehrhart_bot", "DRY_RUN": "true"}


def fix_text(text: str) -> tuple[str, list[str]]:
    vals: dict[str, str] = {}
    report = []
    for n, line in enumerate(text.lstrip("﻿").splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        if s[:2] in ("- ", "* ", "• "):
            s = s[2:].strip()
        name = value = None
        if "=" in s:
            name, _, value = s.partition("=")
        if name is None or name.strip() not in KNOWN:
            head, sep, rest = s.partition(":")
            if sep and head.strip() in KNOWN:
                name, value = head, rest
        if name is None or name.strip() not in KNOWN:
            report.append(f"{n}행: 설정 줄이 아니라서 지움 (길이 {len(s)}자)")
            continue
        name = name.strip()
        value = value.strip().strip("\"'").strip()
        vals[name] = value
        report.append(f"{n}행: {name} (값 {len(value)}자)")
    for k, v in DEFAULTS.items():
        if k not in vals:
            vals[k] = v
            report.append(f"추가: {k}={v}")
    for k in REQUIRED:
        if not vals.get(k):
            report.append(f"⚠ {k} 값이 없습니다 — 직접 입력하세요")
    order = list(REQUIRED) + [k for k in KNOWN if k not in REQUIRED]
    return "".join(f"{k}={vals.get(k, '')}\n" for k in order), report


def main(argv=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    path = Path(argv[0]) if argv else HERE / ".env"
    if not path.exists():
        print(f"{path} 파일이 없습니다.")
        return 1
    raw = path.read_bytes()
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = raw.decode("cp949")
    fixed, report = fix_text(text)
    path.with_name(path.name + ".bak").write_bytes(raw)
    path.write_text(fixed, encoding="utf-8")
    print("\n".join(report))
    print(f"수정 완료: {path.name} (원본은 {path.name}.bak)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
