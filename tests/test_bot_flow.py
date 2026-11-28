"""Прогон настоящих апдейтов Telegram через диспетчер с подменённой сетью."""

from __future__ import annotations

from datetime import datetime, timezone

import pytest
from aiogram import Bot
from aiogram.client.session.base import BaseSession
from aiogram.methods import GetMe, SendMessage, TelegramMethod
from aiogram.types import (
    BusinessBotRights,
    BusinessConnection,
    Chat,
    Message,
    Update,
    User,
)

from bot import build_dispatcher
from config import Config
from logic import MODE_EXCEPT, MODE_ONLY
from storage import Store

OWNER_ID = 1001
FRIEND = User(id=2002, is_bot=False, first_name="Подруга", username="Podruga")
STRANGER = User(id=3003, is_bot=False, first_name="Незнакомец")
CONNECTION_ID = "bc-test"


class RecordingSession(BaseSession):
    """Вместо запросов в Telegram складываем вызовы в список."""

    def __init__(self) -> None:
        super().__init__()
        self.requests: list[TelegramMethod] = []

    async def close(self) -> None:
        return None

    async def stream_content(self, *args, **kwargs):  # pragma: no cover
        yield b""

    async def make_request(self, bot: Bot, method: TelegramMethod, timeout: int | None = None):
        self.requests.append(method)
        if isinstance(method, GetMe):
            return User(id=9, is_bot=True, first_name="BusyBot", username="busybot")
        if isinstance(method, SendMessage):
            return Message(
                message_id=1,
                date=datetime.now(timezone.utc),
                chat=Chat(id=method.chat_id, type="private"),
                text=method.text,
            )
        return True

    def sent(self) -> list[SendMessage]:
        return [r for r in self.requests if isinstance(r, SendMessage)]


@pytest.fixture()
def env(tmp_path):
    config = Config(
        token="123:TEST", owner_id=OWNER_ID, db_path=tmp_path / "db.sqlite3", default_text="Занят"
    )
    store = Store(config.db_path, default_text=config.default_text)
    session = RecordingSession()
    bot = Bot(token=config.token, session=session)
    dp = build_dispatcher(config, store)
    yield dp, bot, store, session
    store.close()


def incoming(sender: User, text: str = "привет") -> Update:
    return Update(
        update_id=1,
        business_message=Message(
            message_id=10,
            date=datetime.now(timezone.utc),
            chat=Chat(id=sender.id, type="private"),
            from_user=sender,
            text=text,
            business_connection_id=CONNECTION_ID,
        ),
    )


def owner_wrote_manually(chat_with: User) -> Update:
    return Update(
        update_id=2,
        business_message=Message(
            message_id=11,
            date=datetime.now(timezone.utc),
            chat=Chat(id=chat_with.id, type="private"),
            from_user=User(id=OWNER_ID, is_bot=False, first_name="Владелец"),
            text="я тут",
            business_connection_id=CONNECTION_ID,
        ),
    )


def command(text: str, from_id: int = OWNER_ID) -> Update:
    return Update(
        update_id=3,
        message=Message(
            message_id=12,
            date=datetime.now(timezone.utc),
            chat=Chat(id=from_id, type="private"),
            from_user=User(id=from_id, is_bot=False, first_name="Кто-то"),
            text=text,
        ),
    )


@pytest.mark.asyncio
async def test_autoreply_is_sent_on_behalf_of_the_owner(env):
    dp, bot, store, session = env
    await dp.feed_update(bot, incoming(STRANGER))

    sent = session.sent()
    assert len(sent) == 1
    assert sent[0].chat_id == STRANGER.id
    assert sent[0].text == store.text
    assert sent[0].business_connection_id == CONNECTION_ID


@pytest.mark.asyncio
async def test_cooldown_prevents_spamming_the_same_person(env):
    dp, bot, store, session = env
    await dp.feed_update(bot, incoming(STRANGER))
    await dp.feed_update(bot, incoming(STRANGER, "ну?"))
    assert len(session.sent()) == 1


@pytest.mark.asyncio
async def test_only_mode_answers_the_friend_and_stays_silent_for_others(env):
    dp, bot, store, session = env
    store.mode = MODE_ONLY
    store.add_target(username="podruga")

    await dp.feed_update(bot, incoming(STRANGER))
    assert session.sent() == []

    await dp.feed_update(bot, incoming(FRIEND))
    assert [m.chat_id for m in session.sent()] == [FRIEND.id]


@pytest.mark.asyncio
async def test_except_mode_skips_listed_person(env):
    dp, bot, store, session = env
    store.mode = MODE_EXCEPT
    store.add_target(user_id=FRIEND.id)

    await dp.feed_update(bot, incoming(FRIEND))
    assert session.sent() == []

    await dp.feed_update(bot, incoming(STRANGER))
    assert [m.chat_id for m in session.sent()] == [STRANGER.id]


@pytest.mark.asyncio
async def test_owner_own_message_is_not_answered_and_pauses_the_chat(env):
    dp, bot, store, session = env
    await dp.feed_update(bot, owner_wrote_manually(FRIEND))
    assert session.sent() == []

    await dp.feed_update(bot, incoming(FRIEND))
    assert session.sent() == []


@pytest.mark.asyncio
async def test_disabled_bot_is_silent(env):
    dp, bot, store, session = env
    store.enabled = False
    await dp.feed_update(bot, incoming(STRANGER))
    assert session.sent() == []


@pytest.mark.asyncio
async def test_owner_can_change_text_and_mode_with_commands(env):
    dp, bot, store, session = env
    await dp.feed_update(bot, command("/text Я на учёбе, оставь сообщение"))
    assert store.text == "Я на учёбе, оставь сообщение"

    await dp.feed_update(bot, command("/mode only"))
    assert store.mode == MODE_ONLY

    await dp.feed_update(bot, command("/add @podruga"))
    assert store.matches(None, "podruga") is True

    await dp.feed_update(bot, command("/off"))
    assert store.enabled is False

    await dp.feed_update(bot, command("/on"))
    assert store.enabled is True

    await dp.feed_update(bot, command("/del @podruga"))
    assert store.matches(None, "podruga") is False

    assert all(m.chat_id == OWNER_ID for m in session.sent())


@pytest.mark.asyncio
async def test_stranger_cannot_configure_the_bot(env):
    dp, bot, store, session = env
    await dp.feed_update(bot, command("/text взлом", from_id=STRANGER.id))
    assert store.text == "Занят"
    assert len(session.sent()) == 1
    assert session.sent()[0].chat_id == STRANGER.id


@pytest.mark.asyncio
async def test_business_connection_is_remembered_and_owner_notified(env):
    dp, bot, store, session = env
    update = Update(
        update_id=4,
        business_connection=BusinessConnection(
            id=CONNECTION_ID,
            user=User(id=OWNER_ID, is_bot=False, first_name="Владелец"),
            user_chat_id=OWNER_ID,
            date=datetime.now(timezone.utc),
            is_enabled=True,
            rights=BusinessBotRights(can_reply=True),
        ),
    )
    await dp.feed_update(bot, update)

    assert store.get("connection_id") == CONNECTION_ID
    assert len(session.sent()) == 1
    assert session.sent()[0].chat_id == OWNER_ID
    assert "работает" in session.sent()[0].text


@pytest.mark.asyncio
async def test_connection_without_reply_right_warns_the_owner(env):
    dp, bot, store, session = env
    update = Update(
        update_id=5,
        business_connection=BusinessConnection(
            id=CONNECTION_ID,
            user=User(id=OWNER_ID, is_bot=False, first_name="Владелец"),
            user_chat_id=OWNER_ID,
            date=datetime.now(timezone.utc),
            is_enabled=True,
            rights=BusinessBotRights(can_reply=False),
        ),
    )
    await dp.feed_update(bot, update)
    assert "не разрешили отвечать" in session.sent()[0].text
