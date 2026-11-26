"""해외선물 모의투자 텔레그램 봇 (NSNDbot / @Ehrhart_bot)

사용:
  .venv\\Scripts\\python main.py          # 봇 실행 (끄려면 Ctrl+C)
  .venv\\Scripts\\python main.py check    # 연결 확인만: 로그인 + 잔고 조회 + 텔레그램 테스트 메시지 (주문 없음)
"""
from __future__ import annotations

import argparse
import dataclasses
import sys
from datetime import datetime
from pathlib import Path

import config
from bot import Bot
from botlog import event, setup_logging
from config import ConfigError, load_settings
from ls_api import ApiError, LsApi
from status import money, smoney
from telegram_api import TelegramApi


def main(argv=None, make_api=LsApi, make_tg=TelegramApi, clock=datetime.now,
         log_dir: Path | None = None, data_dir: Path | None = None, max_ticks: int | None = None) -> int:
    p = argparse.ArgumentParser(description="해외선물 모의투자 텔레그램 봇")
    p.add_argument("command", nargs="?", default="run", choices=["run", "check"])
    p.add_argument("--env", help=".env 경로 (기본: fut_tg_bot/.env)")
    a = p.parse_args(argv)
    log_dir = Path(log_dir or config.HERE / "logs")

    try:
        s = load_settings(a.env)
    except ConfigError as e:
        setup_logging(log_dir, clock=clock)
        for line in e.problems:
            event("ERROR", line)
        for line in config.diagnose_env(Path(a.env) if a.env else config.HERE / ".env"):
            event("ENVCHECK", line)      # 값은 보여주지 않음: 줄 번호·이름·길이·문제만
        event("STOP", "설정 오류 → 프로그램 종료 (주문 없음)")
        return 2
    s = dataclasses.replace(s, log_dir=log_dir, data_dir=Path(data_dir or s.data_dir))
    setup_logging(s.log_dir, s.secrets(), clock=clock)

    api = make_api()
    try:
        api.login(s.appkey, s.appsecret)
    except ApiError as e:
        event("ERROR", f"{e} → 프로그램 종료")
        return 1
    event("LOGIN", "모의투자 로그인 성공")

    tg = make_tg(s.tg_token)
    name = tg.get_me()
    if name is None:
        event("ERROR", "텔레그램 연결 실패 (TELEGRAM_BOT_TOKEN 확인) → 프로그램 종료")
        return 1
    if name.lower() != s.tg_username.lower():
        event("ERROR", f"토큰이 @{s.tg_username} 가 아니라 @{name} 봇의 것입니다 → 프로그램 종료")
        return 1
    event("TELEGRAM", f"@{name} 연결 확인")

    if a.command == "check":
        try:
            bal, pos = api.balance(), api.positions()
        except ApiError as e:
            event("ERROR", str(e))
            return 1
        event("BAL", f"asset={bal.asset:.2f} dps={bal.deposit:.2f} pnl={bal.eval_pnl:.2f} pos={len(pos)}")
        ok = tg.send(s.tg_chat_id, f"✅ 연결 확인 [모의]\n평가자산 {money(bal.asset)} · 평가손익 "
                                   f"{smoney(bal.eval_pnl)} · 포지션 {len(pos)}개\n(check 모드: 주문 없음)")
        event("TELEGRAM", "테스트 메시지 전송 " + ("성공" if ok else "실패 (TELEGRAM_CHAT_ID 확인, 봇에게 먼저 /start 를 보냈는지 확인)"))
        return 0 if ok else 1

    print(f"{clock():%Y-%m-%d %H:%M:%S} 명령 대기 중 (끄려면 Ctrl+C)")
    Bot(s, api, tg, clock=clock).run(max_ticks)
    return 0


if __name__ == "__main__":
    sys.exit(main())
