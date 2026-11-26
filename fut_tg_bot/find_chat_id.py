"""내 텔레그램 채팅 ID 찾기 → .env 의 TELEGRAM_CHAT_ID 자동 입력 (사용자가 직접 실행).

먼저 텔레그램에서 @Ehrhart_bot 에게 아무 메시지(/start)를 보낸다. (텔레그램은 최근 24시간 메시지만 보관)
화면에는 이름과 번호 끝 3자리만 보여준다.

사용: .venv\\Scripts\\python find_chat_id.py          # 찾기만
      .venv\\Scripts\\python find_chat_id.py --write  # 찾은 번호가 1개면 .env 에 저장
"""
from __future__ import annotations

import sys
from pathlib import Path

import requests
from dotenv import dotenv_values

from config import HERE


def human_chats(updates: list[dict]) -> dict[int, str]:
    """봇이 아닌 사람과의 1:1 채팅만 {chat_id: 이름}."""
    out = {}
    for u in updates:
        m = u.get("message") or u.get("edited_message") or {}
        chat, sender = m.get("chat") or {}, m.get("from") or {}
        if chat.get("type") == "private" and not sender.get("is_bot") and "id" in chat:
            out[int(chat["id"])] = chat.get("first_name") or chat.get("username") or "?"
    return out


def set_chat_id(env_text: str, chat_id: int) -> str:
    lines, done = [], False
    for line in env_text.splitlines():
        if line.strip().startswith("TELEGRAM_CHAT_ID"):
            lines.append(f"TELEGRAM_CHAT_ID={chat_id}")
            done = True
        else:
            lines.append(line)
    if not done:
        lines.append(f"TELEGRAM_CHAT_ID={chat_id}")
    return "\n".join(lines) + "\n"


def main(argv=None, session=None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    env = HERE / ".env"
    token = (dotenv_values(env, encoding="utf-8-sig").get("TELEGRAM_BOT_TOKEN") or "").strip()
    if not token:
        print(".env 에 TELEGRAM_BOT_TOKEN 이 없습니다.")
        return 1
    s = session or requests.Session()
    try:
        data = s.post(f"https://api.telegram.org/bot{token}/getUpdates", json={"timeout": 0}, timeout=15).json()
    except Exception as e:
        print(f"텔레그램 연결 실패 ({type(e).__name__})")
        return 1
    if not data.get("ok"):
        print(f"텔레그램 오류 ({data.get('error_code')}) — 토큰을 확인하세요.")
        return 1
    chats = human_chats(data.get("result") or [])
    bot_id = token.split(":", 1)[0]
    if not chats:
        print("받은 메시지가 없습니다. 텔레그램에서 @Ehrhart_bot 에게 /start 를 보낸 뒤 다시 실행하세요.")
        return 1
    for cid, name in chats.items():
        print(f"찾음: {name} (번호 끝 ...{str(cid)[-3:]})")
    cur = (dotenv_values(env, encoding="utf-8-sig").get("TELEGRAM_CHAT_ID") or "").strip()
    if cur == bot_id:
        print("※ 지금 .env 의 TELEGRAM_CHAT_ID 는 봇 자신의 번호입니다.")
    if "--write" not in argv:
        print("저장하려면 --write 를 붙여 다시 실행하세요.")
        return 0
    if len(chats) != 1:
        print("사람이 여러 명이라 자동 저장하지 않습니다. 나만 봇에게 메시지를 보낸 상태에서 다시 실행하세요.")
        return 1
    cid = next(iter(chats))
    env.write_text(set_chat_id(env.read_text(encoding="utf-8-sig"), cid), encoding="utf-8")
    print("저장 완료: .env 의 TELEGRAM_CHAT_ID")
    return 0


if __name__ == "__main__":
    sys.exit(main())
