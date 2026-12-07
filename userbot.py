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
from datetime import datetime
from pathlib import Path
from typing import Awaitable, Callable

from telethon import TelegramClient, events
from telethon.errors import FloodWaitError

from commands import UNKNOWN, run_command
from config import UserbotConfig, load_userbot_config
from logic import MODE_ALL, decide
from storage import SavedMessage, Store

log = logging.getLogger("busyuserbot")

TELEGRAM_SERVICE_ID = 777000

KEEP_MESSAGES_SEC = 7 * 24 * 3600
MEDIA_MAX_BYTES = 20 * 1024 * 1024
DELETED_REPORT_MAX = 20
CAPTION_MAX = 1000
BUSY_CHECK_SEC = 30
PRUNE_EVERY_SEC = 3600

SPAM_DEFAULT = 10
SPAM_MAX = 50
SPAM_DELAY_SEC = 0.5
SPAM_MAX_FLOOD_WAIT_SEC = 30

Sender = Callable[[int, str], Awaitable[int | None]]


def parse_spam(text: str) -> tuple[int, str] | None:
    """«/spam», «/spam 10», «/spam 10 текст» → (сколько раз, текст). None — не команда спама."""
    head, _, rest = (text or "").strip().partition(" ")
    if head.lower() != "/spam":
        return None
    first, _, tail = rest.strip().partition(" ")
    if first.isdigit():
        count, phrase = int(first), tail.strip()
    else:
        count, phrase = SPAM_DEFAULT, rest.strip()
    return max(1, min(count, SPAM_MAX)), phrase


async def burst(
    send_one: Callable[[], Awaitable[object]],
    count: int,
    delay: float = SPAM_DELAY_SEC,
    sleep: Callable[[float], Awaitable[object]] = asyncio.sleep,
) -> int:
    """Отправляет count раз с паузой. Возвращает, сколько реально ушло."""
    sent = 0
    while sent < count:
        try:
            await send_one()
        except FloodWaitError as error:
            if error.seconds > SPAM_MAX_FLOOD_WAIT_SEC:
                log.warning("Telegram просит подождать %s с, спам остановлен", error.seconds)
                break
            await sleep(error.seconds)
            continue
        sent += 1
        if sent < count:
            await sleep(delay)
    return sent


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
            enabled=self.store.is_on(now),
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


def media_label(message) -> str | None:
    if message.media is None:
        return None
    if getattr(message.media, "ttl_seconds", None):
        return "исчезающее медиа"
    for attr, label in (
        ("photo", "фото"),
        ("sticker", "стикер"),
        ("gif", "гифка"),
        ("voice", "голосовое"),
        ("video_note", "кружок"),
        ("video", "видео"),
        ("audio", "аудио"),
        ("document", "файл"),
    ):
        if getattr(message, attr, None):
            return label
    return "вложение"


def should_download(message, label: str | None) -> bool:
    if label not in ("фото", "голосовое", "кружок", "видео", "аудио", "файл"):
        return False
    size = getattr(message.file, "size", None) if message.file else None
    return size is not None and size <= MEDIA_MAX_BYTES


def person_name(user) -> str | None:
    if user is None:
        return None
    name = " ".join(p for p in (user.first_name, user.last_name) if p)
    if user.username:
        name = f"{name} (@{user.username})" if name else f"@{user.username}"
    return name or None


def format_deleted(saved: SavedMessage) -> str:
    sent_at = datetime.fromtimestamp(saved.ts).strftime("%d.%m %H:%M")
    lines = [f"{saved.sender or saved.chat_id} удалил(а) сообщение от {sent_at}:"]
    if saved.media:
        lines.append(f"[{saved.media}]")
    if saved.text:
        lines.append(saved.text)
    return "\n".join(lines)


def _sender(client: TelegramClient) -> Sender:
    async def send(chat_id: int, text: str) -> int | None:
        message = await client.send_message(chat_id, text)
        return getattr(message, "id", None)

    return send


def register_handlers(
    client: TelegramClient,
    store: Store,
    responder: AutoResponder,
    me_id: int,
    media_dir: Path | None = None,
) -> None:
    media_dir = media_dir or store.path.parent / "deleted_media"

    @client.on(events.NewMessage(incoming=True))
    async def on_incoming(event: events.NewMessage.Event) -> None:
        if not event.is_private or event.sender_id == me_id:
            return
        sender = await event.get_sender()
        is_bot = bool(getattr(sender, "bot", False))
        if store.antidelete and not is_bot and event.sender_id != TELEGRAM_SERVICE_ID:
            await remember(event, sender)
        await responder.handle_incoming(
            chat_id=event.chat_id,
            sender_id=event.sender_id,
            username=getattr(sender, "username", None),
            is_bot=is_bot,
        )

    async def remember(event: events.NewMessage.Event, sender) -> None:
        message = event.message
        label = media_label(message)
        file_path = None
        if should_download(message, label):
            media_dir.mkdir(parents=True, exist_ok=True)
            try:
                file_path = await message.download_media(
                    file=str(media_dir / f"{event.chat_id}_{message.id}")
                )
            except Exception as error:
                log.warning("Не удалось сохранить вложение %s: %s", message.id, error)
        store.save_message(
            msg_id=message.id,
            chat_id=event.chat_id,
            ts=message.date.timestamp() if message.date else time.time(),
            sender=person_name(sender),
            text=message.raw_text or None,
            media=label,
            file_path=file_path,
        )

    @client.on(events.MessageDeleted())
    async def on_deleted(event: events.MessageDeleted.Event) -> None:
        # В личках Telegram не сообщает чат удалённого сообщения, только его id.
        if event.chat_id is not None or not store.antidelete:
            return
        saved = store.pop_messages(list(event.deleted_ids))
        for item in saved[:DELETED_REPORT_MAX]:
            text = format_deleted(item)
            try:
                if item.file_path and Path(item.file_path).exists():
                    await client.send_file("me", item.file_path, caption=text[:CAPTION_MAX])
                else:
                    await client.send_message("me", text)
            except Exception as error:
                log.warning("Не удалось переслать удалённое сообщение: %s", error)
            if item.file_path:
                Path(item.file_path).unlink(missing_ok=True)
        if len(saved) > DELETED_REPORT_MAX:
            await client.send_message(
                "me", f"…и ещё {len(saved) - DELETED_REPORT_MAX} удалённых сообщений."
            )
        if saved:
            log.info("Удалено сообщений, которые я сохранил: %s", len(saved))

    @client.on(events.NewMessage(outgoing=True))
    async def on_outgoing(event: events.NewMessage.Event) -> None:
        spam = parse_spam(event.raw_text or "")
        if spam is not None:
            await spam_message(event, *spam)
            return
        if event.chat_id == me_id:
            await handle_control(event)
            return
        if event.is_private:
            responder.handle_own_message(chat_id=event.chat_id, message_id=event.id)

    async def spam_message(event: events.NewMessage.Event, count: int, phrase: str) -> None:
        reply = await event.get_reply_message()
        await event.delete()
        content = reply if reply is not None else phrase
        copy_text = reply.raw_text if reply is not None else phrase
        if not content or (copy_text or "").lstrip().startswith("/"):
            # Копии, начинающиеся с «/», снова сработали бы как команда.
            await client.send_message(
                "me",
                "Как спамить: ответь на любое сообщение (голосовое, стикер, текст, фото) "
                f"командой /spam 10 — или напиши /spam 10 текст. Не больше {SPAM_MAX} раз.",
            )
            return
        try:
            sent = await burst(lambda: client.send_message(event.chat_id, content), count)
        except Exception as error:
            log.warning("Спам в чат %s не удался: %s", event.chat_id, error)
            await client.send_message("me", f"Не получилось отправить копию: {error}")
            return
        log.info("Сообщение отправлено %s раз в чат %s", sent, event.chat_id)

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


async def housekeeping(client: TelegramClient, store: Store) -> None:
    """Выключает /busy по времени и стирает старые копии сообщений."""
    last_prune = 0.0
    while True:
        now = time.time()
        try:
            if store.expire_busy(now):
                log.info("Время /busy вышло, автоответы выключены")
                await client.send_message(
                    "me",
                    "Время «занят» вышло, автоответы выключены. Снова включить: /on или /busy 1h",
                )
            if now - last_prune >= PRUNE_EVERY_SEC:
                for path in store.prune_messages(now - KEEP_MESSAGES_SEC):
                    Path(path).unlink(missing_ok=True)
                last_prune = now
        except Exception:
            log.exception("Ошибка в фоновой проверке")
        await asyncio.sleep(BUSY_CHECK_SEC)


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
    chores = asyncio.create_task(housekeeping(client, store))
    try:
        await client.run_until_disconnected()
    finally:
        chores.cancel()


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
