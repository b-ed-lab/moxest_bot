"""Вариант для Telegram Premium: бот подключается через «Telegram для бизнеса → Чат-боты».

Бот получает сообщения, которые приходят тебе в личку, и отвечает от твоего имени
заготовленным текстом. Кому именно отвечать — настраивается командами в чате с ботом.
Без Premium этот вариант не подключится, тогда смотри userbot.py.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Awaitable, Callable

from aiogram import Bot, Dispatcher, F, Router
from aiogram.enums import ChatType
from aiogram.exceptions import TelegramAPIError, TelegramUnauthorizedError
from aiogram.types import (
    BotCommand,
    BusinessConnection,
    Message,
    MessageOriginUser,
    TelegramObject,
    User,
)

from commands import UNKNOWN, describe_mode, run_command
from config import Config, load_config
from logic import MODE_ALL, decide
from storage import Store

log = logging.getLogger("busybot")


# --- доступ к боту: только владелец ---


class OwnerGuard:
    """Настраивать бота может только его владелец."""

    def __init__(self, config: Config) -> None:
        self.config = config

    async def __call__(
        self,
        handler: Callable[[TelegramObject, dict[str, Any]], Awaitable[Any]],
        event: Message,
        data: dict[str, Any],
    ) -> Any:
        store: Store = data["store"]
        user = event.from_user
        if user is None or event.chat.type != ChatType.PRIVATE:
            return None
        owner_id = self.config.owner_id or store.owner_id
        if owner_id is None:
            store.owner_id = user.id
            owner_id = user.id
            log.warning(
                "Владельцем бота стал первый написавший: %s (id %s). "
                "Чтобы закрепить это жёстко, укажи OWNER_ID в .env",
                user.full_name,
                user.id,
            )
        if user.id != owner_id:
            await event.answer("Это личный бот-автоответчик, он настраивается только владельцем.")
            return None
        return await handler(event, data)


# --- подключение/отключение бизнес-аккаунта ---


async def on_business_connection(
    event: BusinessConnection, bot: Bot, store: Store, config: Config
) -> None:
    if config.owner_id is None and store.owner_id is None:
        store.owner_id = event.user.id
    store.set("connection_id", event.id)

    rights = event.rights
    can_reply = bool(rights.can_reply) if rights is not None else bool(event.can_reply)

    if event.is_enabled and can_reply:
        text = (
            "Подключение к твоему аккаунту работает.\n\n"
            f"Автоответы: {'включены' if store.enabled else 'выключены'}\n"
            f"Режим: {describe_mode(store)}\n"
            f"Текст: {store.text}\n\n"
            "Команда /help — все настройки."
        )
    elif not event.is_enabled:
        text = "Подключение к аккаунту отключено, автоответы не работают."
    else:
        text = (
            "Я подключён, но мне не разрешили отвечать на сообщения.\n"
            "Открой Настройки → Telegram для бизнеса → Чат-боты и включи боту право "
            "отвечать на сообщения."
        )
    try:
        await bot.send_message(event.user_chat_id, text)
    except TelegramAPIError as error:
        log.warning("Не получилось уведомить владельца: %s", error)


# --- входящие сообщения в личных чатах ---


async def on_business_message(message: Message, bot: Bot, store: Store, config: Config) -> None:
    if message.chat.type != ChatType.PRIVATE:
        return
    sender = message.from_user
    if sender is None or sender.is_bot:
        return

    owner_id = config.owner_id or store.owner_id
    now = time.time()
    if owner_id is not None and sender.id == owner_id:
        # Владелец ответил сам — значит он на связи, делаем паузу в этом чате.
        store.mark_owner_activity(message.chat.id, now)
        return

    last_reply_ts, owner_last_ts = store.chat_state(message.chat.id)
    decision = decide(
        enabled=store.is_on(now),
        mode=store.mode,
        in_list=store.matches(sender.id, sender.username),
        now=now,
        last_reply_ts=last_reply_ts,
        cooldown_sec=store.cooldown_min * 60,
        owner_last_ts=owner_last_ts,
        quiet_sec=store.quiet_min * 60,
    )
    if not decision.reply:
        log.info("Без ответа %s: %s", sender.id, decision.reason)
        return

    try:
        await bot.send_message(
            chat_id=message.chat.id,
            text=store.text,
            business_connection_id=message.business_connection_id,
        )
    except TelegramAPIError as error:
        log.error("Не удалось отправить автоответ в чат %s: %s", message.chat.id, error)
        return

    store.mark_reply(message.chat.id, now)
    log.info("Автоответ отправлен: %s (id %s)", sender.full_name, sender.id)


# --- настройка в чате с ботом ---


async def on_command(message: Message, store: Store) -> None:
    await message.answer(run_command(store, message.text or "") or UNKNOWN)


async def add_by_forward(message: Message, store: Store) -> None:
    origin = message.forward_origin
    if not isinstance(origin, MessageOriginUser):
        await message.answer(
            "В этом сообщении Telegram скрыл автора. Добавь человека вручную: /add @ник"
        )
        return
    user: User = origin.sender_user
    created = store.add_target(user_id=user.id, username=user.username, title=user.full_name)
    verb = "Добавил в список" if created else "Уже в списке"
    lines = [f"{verb}: {user.full_name}" + (f" (@{user.username})" if user.username else "")]
    if store.mode == MODE_ALL:
        lines.append("Сейчас режим «отвечать всем». Чтобы отвечать только списку — /mode only")
    await message.answer("\n".join(lines))


async def fallback(message: Message) -> None:
    await message.answer(UNKNOWN)


async def set_commands(bot: Bot) -> None:
    await bot.set_my_commands(
        [
            BotCommand(command="status", description="Текущие настройки"),
            BotCommand(command="on", description="Включить автоответы"),
            BotCommand(command="off", description="Выключить автоответы"),
            BotCommand(command="busy", description="Автоответ на время, например /busy 2h"),
            BotCommand(command="mode", description="Кому отвечать"),
            BotCommand(command="list", description="Список людей"),
            BotCommand(command="add", description="Добавить человека"),
            BotCommand(command="del", description="Убрать человека"),
            BotCommand(command="text", description="Текст автоответа"),
            BotCommand(command="cooldown", description="Пауза между автоответами"),
            BotCommand(command="quiet", description="Пауза после твоего ответа"),
            BotCommand(command="help", description="Помощь"),
        ]
    )


def build_router() -> Router:
    router = Router(name="busybot")
    router.business_connection.register(on_business_connection)
    router.business_message.register(on_business_message)
    router.message.register(add_by_forward, F.forward_origin)
    router.message.register(on_command, F.text.startswith("/"))
    router.message.register(fallback, F.chat.type == ChatType.PRIVATE)
    return router


def build_dispatcher(config: Config, store: Store) -> Dispatcher:
    dp = Dispatcher(store=store, config=config)
    dp.message.outer_middleware(OwnerGuard(config))
    dp.include_router(build_router())
    return dp


async def main() -> None:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s"
    )
    config = load_config()
    store = Store(config.db_path, default_text=config.default_text)
    bot = Bot(token=config.token)
    dp = build_dispatcher(config, store)

    try:
        try:
            me = await bot.get_me()
        except TelegramUnauthorizedError:
            raise SystemExit(
                "Telegram не принял BOT_TOKEN. Проверь токен в .env — его выдаёт @BotFather."
            ) from None
        log.info("Запускаю @%s", me.username)
        await set_commands(bot)
        await dp.start_polling(
            bot,
            allowed_updates=[
                "message",
                "business_connection",
                "business_message",
                "edited_business_message",
            ],
        )
    finally:
        store.close()
        await bot.session.close()


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        pass
