from config import diagnose_env, load_settings
from fix_env import fix_text, main

MESSY = ("- APPKEY_FUTURE_FAKE=ZQKEY\n(설명 줄)\n- APPSECRET_FUTURE_FAKE = 'ZQSEC'\n\n"
         "- TELEGRAM_BOT_TOKEN: 111:ZQTOKEN\n설명\n- TELEGRAM_CHAT_ID: 555\n")


def test_fix_text_normalizes_and_never_reports_values():
    fixed, report = fix_text(MESSY)
    assert fixed.splitlines()[:4] == ["APPKEY_FUTURE_FAKE=ZQKEY", "APPSECRET_FUTURE_FAKE=ZQSEC",
                                      "TELEGRAM_BOT_TOKEN=111:ZQTOKEN", "TELEGRAM_CHAT_ID=555"]
    assert "TELEGRAM_BOT_USERNAME=Ehrhart_bot" in fixed and "DRY_RUN=true" in fixed
    assert "ZQ" not in "\n".join(report)
    assert any("지움" in r for r in report)


def test_missing_value_warned():
    _, report = fix_text("APPKEY_FUTURE_FAKE=a\n")
    assert any("TELEGRAM_CHAT_ID 값이 없습니다" in r for r in report)


def test_main_writes_backup_and_result_loads(tmp_path, monkeypatch, capsys):
    for k in ("APPKEY_FUTURE_FAKE", "APPSECRET_FUTURE_FAKE", "TELEGRAM_BOT_TOKEN", "TELEGRAM_CHAT_ID", "DRY_RUN"):
        monkeypatch.delenv(k, raising=False)
    p = tmp_path / ".env"
    p.write_bytes(b"\xef\xbb\xbf" + MESSY.encode("utf-8"))
    assert main([str(p)]) == 0
    assert (tmp_path / ".env.bak").read_bytes().endswith(MESSY.encode("utf-8"))
    s = load_settings(p, live_env_files=())
    assert (s.appkey, s.tg_token, s.tg_chat_id, s.dry_run) == ("ZQKEY", "111:ZQTOKEN", 555, True)
    assert all(l.endswith("✓") for l in diagnose_env(p))
    assert "ZQ" not in capsys.readouterr().out
