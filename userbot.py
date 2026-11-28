"""Вариант без Telegram Premium: автоответчик работает от твоего собственного аккаунта.

Скрипт входит в Telegram как ты (библиотека Telethon), видит входящие личные сообщения
и отвечает заготовленным текстом. Управление — командами в «Избранном» (Saved Messages).

Важно: автоматизация обычного аккаунта не предусмотрена правилами Telegram, за частые
массовые рассылки аккаунт могут ограничить. Паузы между автоответами и список людей
сделаны в том числе для того, чтобы бот выглядел как живой человек, а не как рассылка.
"""

from __future__ import annotations

import asyncio
import logging
import time
from collections import deque
from typing import Awaitable, Callable

from telethon import TelegramClient, events

from commands import UNKNOWN, run_command
from config import UserbotConfig, load_userbot_config
from logic import MODE_ALL, decide
from storage import Store

log = logging.getLogger("busyuserbot")

TELEGRAM_SERVICE_ID = 777000

Sender = Callable[[int, str], Awaitable[int | None]]


class AutoResponder:
    """Решает, отвечать ли на входящее сообщение, и помнит собственные ответы."""

    def __init__(self, store: Store, send: Sender, remember: int = 500) -> None:
        self.store = store
        self.send = send
        self._own_replies: deque[tuple[int, int]] = deque(maxlen=remember)

    async def handle_incoming(
        self,
        *,
        chat_id: int,
        sender_id: int,
        username: str | None = None,
        is_bot: bool = False,
        now: float | None = None,
    ) -> bool:
        if is_bot or sender_id == TELEGRAM_SERVICE_ID:
            return False
        now = time.time() if now is None else now
        last_reply_ts, owner_last_ts = self.store.chat_state(chat_id)
        decision = decide(
            enabled=self.store.enabled,
            mode=self.store.mode,
            in_list=self.store.matches(sender_id, username),
            now=now,
            last_reply_ts=last_reply_ts,
            cooldown_sec=self.store.cooldown_min * 60,
            owner_last_ts=owner_last_ts,
            quiet_sec=self.store.quiet_min * 60,
        )
        if not decision.reply:
            log.info("Без ответа %s: %s", sender_id, decision.reason)
            return False

        message_id = await self.send(chat_id, self.store.text)
        if message_id is not None:
            self._own_replies.append((chat_id, message_id))
        self.store.mark_reply(chat_id, now)
        log.info("Автоответ отправлен в чат %s", chat_id)
        return True

    def handle_own_message(
        self, *, chat_id: int, message_id: int, now: float | None = None
    ) -> None:
        """Ты написал в чат сам — значит ты на связи, и там стоит помолчать."""
        if (chat_id, message_id) in self._own_replies:
            return
        self.store.mark_owner_activity(chat_id, time.time() if now is None else now)


def control_answer(store: Store, text: str) -> str | None:
    """Ответ на команду, отправленную в «Избранное». None — это не команда, молчим."""
    if not (text or "").strip().startswith("/"):
        return None
    return run_command(store, text) or UNKNOWN


def _sender(client: TelegramClient) -> Sender:
    async def send(chat_id: int, text: str) -> int | None:
        message = await client.send_message(chat_id, text)
        return getattr(message, "id", None)

    return send


def register_handlers(
    client: TelegramClient, store: Store, responder: AutoResponder, me_id: int
) -> None:
    @client.on(events.NewMessage(incoming=True))
    async def on_incoming(event: events.NewMessage.Event) -> None:
        if not event.is_private or event.sender_id == me_id:
            return
        sender = await event.get_sender()
        await responder.handle_incoming(
            chat_id=event.chat_id,
            sender_id=event.sender_id,
            username=getattr(sender, "username", None),
            is_bot=bool(getattr(sender, "bot", False)),
        )

    @client.on(events.NewMessage(outgoing=True))
    async def on_outgoing(event: events.NewMessage.Event) -> None:
        if event.chat_id == me_id:
            await handle_control(event)
            return
        if event.is_private:
            responder.handle_own_message(chat_id=event.chat_id, message_id=event.id)

    async def handle_control(event: events.NewMessage.Event) -> None:
        forward = event.message.forward
        if forward is not None:
            await add_from_forward(event, forward)
            return
        answer = control_answer(store, event.raw_text or "")
        if answer:
            await event.respond(answer)

    async def add_from_forward(event: events.NewMessage.Event, forward) -> None:
        user_id = getattr(forward, "sender_id", None)
        if not user_id:
            await event.respond(
                "В этом сообщении Telegram скрыл автора. Добавь человека вручную: /add @ник"
            )
            return
        sender = await forward.get_sender()
        title = getattr(sender, "first_name", None)
        created = store.add_target(
            user_id=user_id, username=getattr(sender, "username", None), title=title
        )
        lines = [f"{'Добавил в список' if created else 'Уже в списке'}: {title or user_id}"]
        if store.mode == MODE_ALL:
            lines.append("Сейчас режим «отвечать всем». Чтобы отвечать только списку — /mode only")
        await event.respond("\n".join(lines))


async def run(config: UserbotConfig, store: Store) -> None:
    config.session.parent.mkdir(parents=True, exist_ok=True)
    client = TelegramClient(str(config.session), config.api_id, config.api_hash)
    await client.start()
    me = await client.get_me()
    log.info("Вошёл как %s (id %s)", me.first_name, me.id)

    responder = AutoResponder(store, _sender(client))
    register_handlers(client, store, responder, me.id)

    await client.send_message(
        "me",
        "Автоответчик запущен. Управление — командами здесь, в «Избранном». Список команд: /help",
    )
    await client.run_until_disconnected()


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    config = load_userbot_config()
    store = Store(config.db_path, default_text=config.default_text)
    try:
        await run(config, store)
    finally:
        store.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
