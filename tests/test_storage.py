import pytest

from logic import MODE_ONLY
from storage import Store


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "test.sqlite3")
    yield s
    s.close()


def test_defaults(store):
    assert store.enabled is True
    assert store.mode == "all"
    assert "занят" in store.text
    assert store.cooldown_min > 0


def test_settings_survive_reopen(tmp_path):
    first = Store(tmp_path / "db.sqlite3")
    first.mode = MODE_ONLY
    first.text = "Я на паре, напиши позже"
    first.cooldown_min = 15
    first.add_target(username="@Podruga")
    first.close()

    second = Store(tmp_path / "db.sqlite3")
    assert second.mode == MODE_ONLY
    assert second.text == "Я на паре, напиши позже"
    assert second.cooldown_min == 15
    assert second.matches(None, "podruga") is True
    second.close()


def test_username_matching_is_case_insensitive(store):
    store.add_target(username="Podruga")
    assert store.matches(None, "PODRUGA") is True
    assert store.matches(None, "someone_else") is False


def test_matching_by_id(store):
    store.add_target(user_id=777, title="Подруга")
    assert store.matches(777, None) is True
    assert store.matches(778, None) is False


def test_duplicates_are_merged_and_enriched(store):
    assert store.add_target(username="podruga") is True
    assert store.add_target(user_id=42, username="podruga", title="Подруга") is False
    targets = store.list_targets()
    assert len(targets) == 1
    assert targets[0].user_id == 42
    assert targets[0].title == "Подруга"


def test_remove_target(store):
    store.add_target(user_id=42, username="podruga")
    assert store.remove_target(username="@podruga") is True
    assert store.list_targets() == []
    assert store.remove_target(user_id=42) is False


def test_chat_state_and_reset(store):
    store.mark_reply(5, 100.0)
    store.mark_owner_activity(5, 200.0)
    assert store.chat_state(5) == (100.0, 200.0)
    store.reset_cooldowns()
    assert store.chat_state(5) == (None, 200.0)
    assert store.chat_state(999) == (None, None)


def test_saved_messages_pop_once_and_prune(store):
    store.save_message(msg_id=10, chat_id=5, ts=100.0, sender="Аня", text="привет")
    store.save_message(msg_id=11, chat_id=5, ts=200.0, media="фото", file_path="a.jpg")
    store.save_message(msg_id=12, chat_id=6, ts=300.0, text="старое?")

    popped = store.pop_messages([10, 99])
    assert [(m.msg_id, m.sender, m.text) for m in popped] == [(10, "Аня", "привет")]
    assert store.pop_messages([10]) == []

    assert store.prune_messages(250.0) == ["a.jpg"]
    assert [m.msg_id for m in store.pop_messages([11, 12])] == [12]


def test_busy_until_survives_reopen(tmp_path):
    first = Store(tmp_path / "db.sqlite3")
    first.busy_until = 12345.5
    first.close()
    second = Store(tmp_path / "db.sqlite3")
    assert second.busy_until == 12345.5
    assert second.antidelete is True
    second.close()