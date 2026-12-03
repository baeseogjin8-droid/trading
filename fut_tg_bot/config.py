"""설정 읽기 (.env) + 모의투자 안전장치.

- 해외선물 '모의투자' 키 변수(APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE)만 읽는다.
- 같은 PC의 다른 .env에 있는 실거래 키와 값이 같으면 중단한다 (값은 출력하지 않음).
- DRY_RUN은 기본 true. 정확히 'false'라고 써야만 주문을 보낸다.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values

HERE = Path(__file__).resolve().parent
LIVE_KEY_VARS = ("APPKEY", "LS_APPKEY", "APPKEY_FUTURE", "APPKEY_REAL", "APPKEY_FUTURE_REAL")
LIVE_ENV_FILES = (HERE.parent / ".env", HERE.parent / "ma_cross_bot" / ".env",
                  HERE.parent / "hk_futures_paper" / ".env", HERE.parent / "fut_real_view" / ".env")
PLACEHOLDER_HINTS = ("발급", "your", "xxx")


class ConfigError(Exception):
    """설정 문제 목록. 화면에 한 줄씩 보여준다."""

    def __init__(self, problems: list[str]):
        super().__init__("\n".join(problems))
        self.problems = problems


@dataclass(frozen=True)
class Settings:
    appkey: str
    appsecret: str
    tg_token: str
    tg_chat_id: int
    tg_username: str = "Ehrhart_bot"
    dry_run: bool = True
    max_qty: int = 1            # 사용자 확정: 최대 1계약 (주문 1건, 보유 합계 모두)
    ticks: int = 2              # 지정가 = 현재가 ± 2틱
    confirm_seconds: int = 60   # /yes 확인 대기 시간
    report_minutes: int = 60    # 정기 보고 주기
    fill_check_seconds: int = 15
    exit_check_seconds: int = 15    # 손절·익절 현재가 확인 주기
    exit_retry_seconds: int = 60    # 자동 청산 주문이 거부되면 다시 시도할 간격
    log_dir: Path = HERE / "logs"
    data_dir: Path = HERE / "data"

    def secrets(self) -> list[str]:
        """로그에서 가릴 값."""
        return [s for s in (self.appkey, self.appsecret, self.tg_token, str(self.tg_chat_id)) if s]


def _blank(v: str) -> bool:
    return not v or any(h in v.lower() for h in PLACEHOLDER_HINTS)


REQUIRED = ("APPKEY_FUTURE_FAKE", "APPSECRET_FUTURE_FAKE", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID")
KNOWN = REQUIRED + ("TELEGRAM_BOT_USERNAME", "DRY_RUN")


def diagnose_env(env_path: Path) -> list[str]:
    """.env 형식 점검. 값은 절대 보여주지 않고 줄 번호·변수 이름·값 길이·문제만 돌려준다."""
    env_path = Path(env_path)
    if not env_path.exists():
        return [f"{env_path} 파일이 없습니다. .env.example 을 복사해 .env 로 만드세요."]
    raw = env_path.read_bytes()
    out = []
    if raw.startswith(b"\xef\xbb\xbf"):
        out.append("파일 맨 앞에 BOM 표시가 있습니다 (자동 처리됨, 문제 아님).")
        raw = raw[3:]
    try:
        text = raw.decode("utf-8")
    except UnicodeDecodeError:
        return out + ["파일이 UTF-8이 아닌 형식(ANSI)으로 저장됐습니다. 메모장 '다른 이름으로 저장' → 인코딩 'UTF-8'로 다시 저장하세요."]
    seen = set()
    for n, line in enumerate(text.splitlines(), 1):
        s = line.strip()
        if not s or s.startswith("#"):
            continue
        bullet = s[:2] in ("- ", "* ", "• ")
        if bullet:
            s = s[2:].strip()
        if "=" not in s:
            head = s.split(":", 1)[0].strip() if ":" in s else ""
            if head in KNOWN:
                out.append(f"{n}행: {head} ✗ '=' 대신 ':' 를 썼습니다 → '{head}=값' 으로 바꾸세요"
                           + (" (줄 맨 앞의 '- ' 도 지우세요)" if bullet else ""))
            else:
                out.append(f"{n}행: '=' 가 없습니다 (길이 {len(s)}자). 값이 줄바꿈돼 다음 줄로 넘어갔거나 '이름=값' 형식이 아닙니다.")
            continue
        name, _, value = s.partition("=")
        name, value = name.strip(), value.strip()
        if bullet:
            out.append(f"{n}행: 줄 맨 앞의 '- ' 를 지우세요")
        if name.startswith("export "):
            name = name[7:].strip()
        label = name if name in KNOWN else f"알 수 없는 이름(길이 {len(name)}자)"
        problems = []
        if name not in KNOWN:
            import difflib
            close = difflib.get_close_matches(name.strip("\"' ").upper(), KNOWN, n=1, cutoff=0.6)
            hints = []
            if name[:1] in "\"'" or name[-1:] in "\"'":
                hints.append("이름에 따옴표가 있음")
            if " " in name:
                hints.append("이름에 띄어쓰기가 있음")
            if any(ord(c) > 127 for c in name):
                hints.append("이름에 한글/특수문자/보이지 않는 문자가 섞임")
            if name != name.upper():
                hints.append("소문자가 섞임")
            msg = f"이름이 틀렸습니다 — 가장 비슷한 이름: {close[0]}" if close else \
                f"이름은 {', '.join(REQUIRED)} 중 하나여야 합니다"
            problems.append(msg + (f" ({', '.join(hints)})" if hints else ""))
        if not value:
            problems.append("값이 비어 있습니다")
        if value[:1] in "\"'" and (len(value) < 2 or value[-1] != value[0]):
            problems.append("따옴표가 닫히지 않았습니다 (따옴표 없이 쓰는 것을 권장)")
        elif value[:1] not in "\"'" and " " in value:
            problems.append("값 중간에 띄어쓰기가 있습니다")
        if value and _blank(value):
            problems.append("안내 문구(예시 값)가 그대로 남아 있습니다")
        if name == "TELEGRAM_CHAT_ID" and value and not value.lstrip("-").isdigit():
            problems.append("숫자만 넣어야 합니다")
        if name == "TELEGRAM_BOT_TOKEN" and value and ":" not in value:
            problems.append("봇 토큰은 '숫자:영문' 모양이어야 합니다")
        seen.add(name)
        out.append(f"{n}행: {label} (값 {len(value)}자) " + ("✗ " + " / ".join(problems) if problems else "✓"))
    for name in REQUIRED:
        if name not in seen:
            out.append(f"{name} 줄이 없습니다.")
    return out


def load_settings(env_path: Path | None = None, live_env_files=LIVE_ENV_FILES) -> Settings:
    env_path = Path(env_path) if env_path else HERE / ".env"
    vals = ({k: (v or "") for k, v in dotenv_values(env_path, encoding="utf-8-sig").items()}  # 메모장 BOM 허용
            if env_path.exists() else {})

    def get(name: str, default: str = "") -> str:
        return (vals.get(name) or os.getenv(name) or default).strip()

    problems = []
    key, secret = get("APPKEY_FUTURE_FAKE"), get("APPSECRET_FUTURE_FAKE")
    if _blank(key) or _blank(secret):
        problems.append(".env에 해외선물 모의투자 키(APPKEY_FUTURE_FAKE / APPSECRET_FUTURE_FAKE)를 입력하세요.")
    token, chat = get("TELEGRAM_BOT_TOKEN"), get("TELEGRAM_CHAT_ID")
    if _blank(token) or not chat:
        problems.append(".env에 TELEGRAM_BOT_TOKEN / TELEGRAM_CHAT_ID를 입력하세요.")
    elif not chat.lstrip("-").isdigit():
        problems.append("TELEGRAM_CHAT_ID는 숫자여야 합니다 (예: 123456789).")
    if problems:
        raise ConfigError(problems)

    # 실거래 키와 같은지 확인 (환경변수 + 다른 프로젝트 .env)
    live = {v: os.getenv(v, "").strip() for v in LIVE_KEY_VARS}
    live.update({v: vals.get(v, "").strip() for v in LIVE_KEY_VARS if vals.get(v)})
    for f in live_env_files:
        f = Path(f)
        if f.exists():
            for k, v in dotenv_values(f).items():
                if k in LIVE_KEY_VARS and v:
                    live[f"{f.parent.name}/.env:{k}"] = v.strip()
    for where, v in live.items():
        if v and v == key:
            raise ConfigError([f"모의투자 키가 실거래 키({where})와 같습니다. 모의투자 전용 키인지 확인하세요."])

    return Settings(
        appkey=key, appsecret=secret, tg_token=token, tg_chat_id=int(chat),
        tg_username=get("TELEGRAM_BOT_USERNAME", "Ehrhart_bot").lstrip("@"),
        dry_run=get("DRY_RUN", "true").lower() != "false",
    )
