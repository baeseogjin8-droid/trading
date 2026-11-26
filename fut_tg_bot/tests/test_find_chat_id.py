from find_chat_id import human_chats, set_chat_id


def test_human_chats_excludes_bots_and_groups():
    ups = [{"message": {"chat": {"id": 987654321, "type": "private", "first_name": "Me"}, "from": {"is_bot": False}}},
           {"message": {"chat": {"id": -100, "type": "group"}, "from": {"is_bot": False}}},
           {"message": {"chat": {"id": 1111, "type": "private"}, "from": {"is_bot": True}}},
           {"my_chat_member": {}}]
    assert human_chats(ups) == {987654321: "Me"}


def test_set_chat_id_replaces_only_that_line():
    text = "APPKEY_FUTURE_FAKE=a\nTELEGRAM_CHAT_ID=1234567890\nDRY_RUN=true\n"
    assert set_chat_id(text, 987654321) == "APPKEY_FUTURE_FAKE=a\nTELEGRAM_CHAT_ID=987654321\nDRY_RUN=true\n"
    assert set_chat_id("A=1\n", 5).endswith("TELEGRAM_CHAT_ID=5\n")
