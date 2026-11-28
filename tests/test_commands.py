import pytest

from commands import run_command
from logic import MODE_EXCEPT, MODE_ONLY
from storage import Store


@pytest.fixture()
def store(tmp_path):
    s = Store(tmp_path / "db.sqlite3", default_text="Занят")
    yield s
    s.close()


def test_not_a_command(store):
    assert run_command(store, "привет") is None
    assert run_command(store, "") is None


def test_unknown_command(store):
    assert run_command(store, "/танцуй") is None


def test_command_with_bot_username_suffix(store):
    assert run_command(store, "/off@my_busy_bot") == "Автоответы выключены."
    assert store.enabled is False


def test_on_off(store):
    run_command(store, "/off")
    assert store.enabled is False
    run_command(store, "/on")
    assert store.enabled is True


def test_mode_switching_and_bad_value(store):
    run_command(store, "/mode only")
    assert store.mode == MODE_ONLY
    run_command(store, "/mode except")
    assert store.mode == MODE_EXCEPT

    answer = run_command(store, "/mode что-нибудь")
    assert store.mode == MODE_EXCEPT
    assert "Выбери режим" in answer


def test_empty_only_list_is_called_out(store):
    answer = run_command(store, "/mode only")
    assert "пуст" in answer
    assert "Список пуст" in run_command(store, "/status")


def test_add_and_remove_people(store):
    run_command(store, "/add @Podruga 123456")
    assert store.matches(None, "podruga") is True
    assert store.matches(123456, None) is True
    assert "1." in run_command(store, "/list")

    run_command(store, "/del @podruga")
    assert store.matches(None, "podruga") is False
    assert "В списке таких не нашёл" in run_command(store, "/del @podruga")


def test_text_change_and_preview(store):
    run_command(store, "/text Я на паре, напишу позже")
    assert store.text == "Я на паре, напишу позже"
    assert "Я на паре, напишу позже" in run_command(store, "/preview")
    assert "Поменять" in run_command(store, "/text")


def test_cooldown_and_quiet(store):
    run_command(store, "/cooldown 0")
    assert store.cooldown_min == 0
    run_command(store, "/quiet 45")
    assert store.quiet_min == 45
    assert "Сейчас пауза 45 мин" in run_command(store, "/quiet")


def test_reset_clears_cooldown(store):
    store.mark_reply(7, 1000.0)
    run_command(store, "/reset")
    assert store.chat_state(7)[0] is None


def test_help_lists_main_commands(store):
    help_text = run_command(store, "/help")
    for command in ("/mode only", "/add", "/text", "/cooldown"):
        assert command in help_text
