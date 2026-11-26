import pytest

import config
from config import ConfigError, load_settings

GOOD = ("APPKEY_FUTURE_FAKE=paperkey\nAPPSECRET_FUTURE_FAKE=papersecret\n"
        "TELEGRAM_BOT_TOKEN=123:abc\nTELEGRAM_CHAT_ID=555\n")


@pytest.fixture(autouse=True)
def clean_env(monkeypatch):
    for k in ("APPKEY_FUTURE_FAKE", "APPSECRET_FUTURE_FAKE", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID",
              "TELEGRAM_BOT_USERNAME", "DRY_RUN", *config.LIVE_KEY_VARS):
        monkeypatch.delenv(k, raising=False)


def write(tmp_path, text, name=".env"):
    p = tmp_path / name
    p.write_text(text, encoding="utf-8")
    return p


def test_good_settings_default_dry_run(tmp_path):
    s = load_settings(write(tmp_path, GOOD), live_env_files=())
    assert s.appkey == "paperkey" and s.tg_chat_id == 555
    assert s.dry_run is True and s.max_qty == 1 and s.ticks == 2
    assert s.tg_username == "Ehrhart_bot"


@pytest.mark.parametrize("value,want", [("false", False), ("FALSE", False), ("true", True), ("no", True)])
def test_dry_run_only_false_turns_off(tmp_path, value, want):
    s = load_settings(write(tmp_path, GOOD + f"DRY_RUN={value}\n"), live_env_files=())
    assert s.dry_run is want


def test_missing_everything_lists_both_problems(tmp_path):
    with pytest.raises(ConfigError) as e:
        load_settings(tmp_path / "none.env", live_env_files=())
    assert len(e.value.problems) == 2
    assert "APPKEY_FUTURE_FAKE" in e.value.problems[0] and "TELEGRAM" in e.value.problems[1]


def test_placeholder_key_rejected(tmp_path):
    text = GOOD.replace("paperkey", "발급받은해외선물모의투자앱키")
    with pytest.raises(ConfigError):
        load_settings(write(tmp_path, text), live_env_files=())


def test_chat_id_must_be_number(tmp_path):
    with pytest.raises(ConfigError, match="숫자"):
        load_settings(write(tmp_path, GOOD.replace("555", "@me")), live_env_files=())


def test_negative_group_chat_id_ok(tmp_path):
    assert load_settings(write(tmp_path, GOOD.replace("555", "-100123")), live_env_files=()).tg_chat_id == -100123


def test_same_as_live_key_in_other_env_file_refused(tmp_path):
    other = tmp_path / "other"
    other.mkdir()
    live = write(other, "APPKEY=paperkey\n")
    with pytest.raises(ConfigError, match="실거래 키"):
        load_settings(write(tmp_path, GOOD), live_env_files=(live,))


def test_same_as_live_key_in_environment_refused(tmp_path, monkeypatch):
    monkeypatch.setenv("LS_APPKEY", "paperkey")
    with pytest.raises(ConfigError, match="LS_APPKEY"):
        load_settings(write(tmp_path, GOOD), live_env_files=())


def test_secrets_listed_for_masking(tmp_path):
    s = load_settings(write(tmp_path, GOOD), live_env_files=())
    assert set(s.secrets()) == {"paperkey", "papersecret", "123:abc", "555"}


def test_bom_file_still_loads(tmp_path):
    p = tmp_path / ".env"
    p.write_bytes(b"\xef\xbb\xbf" + GOOD.encode("utf-8"))
    assert load_settings(p, live_env_files=()).appkey == "paperkey"


def test_diagnose_reports_shape_but_never_values(tmp_path):
    from config import diagnose_env
    p = write(tmp_path, "# 주석\nAPPKEY_FUTURE_FAKE = 'ZQVALUE1\nZQWRAPPED\n"
                        "TELEGRAM_BOT_TOKEN=ZQ TOKEN\nTELEGRAM_CHAT_ID=@me\nZQNAME=x\n")
    lines = diagnose_env(p)
    text = "\n".join(lines)
    assert "ZQ" not in text
    assert any(l.startswith("2행: APPKEY_FUTURE_FAKE") and "따옴표" in l for l in lines)
    assert any(l.startswith("3행:") and "'=' 가 없습니다" in l for l in lines)
    assert any("4행: TELEGRAM_BOT_TOKEN" in l and "띄어쓰기" in l for l in lines)
    assert any("5행: TELEGRAM_CHAT_ID" in l and "숫자만" in l for l in lines)
    assert any(l.startswith("6행: 알 수 없는 이름") for l in lines)
    assert "APPSECRET_FUTURE_FAKE 줄이 없습니다." in lines


def test_diagnose_good_file_all_ok(tmp_path):
    from config import diagnose_env
    lines = diagnose_env(write(tmp_path, GOOD))
    assert len(lines) == 4 and all(l.endswith("✓") for l in lines)


def test_diagnose_ansi_file(tmp_path):
    from config import diagnose_env
    p = tmp_path / ".env"
    p.write_bytes("# 한글 주석\nAPPKEY_FUTURE_FAKE=a\n".encode("cp949"))
    assert "UTF-8" in diagnose_env(p)[0]


def test_diagnose_bullets_and_colons(tmp_path):
    from config import diagnose_env
    lines = diagnose_env(write(tmp_path, "- APPKEY_FUTURE_FAKE=ZQ1\n- TELEGRAM_BOT_TOKEN: 1:ZQ\n"))
    text = "\n".join(lines)
    assert "ZQ" not in text
    assert "1행: 줄 맨 앞의 '- ' 를 지우세요" in lines
    assert any(l.startswith("1행: APPKEY_FUTURE_FAKE") and l.endswith("✓") for l in lines)
    assert any("2행: TELEGRAM_BOT_TOKEN ✗ '=' 대신 ':'" in l and "'- '" in l for l in lines)
