"""Команды настройки. Один движок для обоих вариантов запуска."""

from __future__ import annotations

import re
import time
from datetime import datetime
from pathlib import Path

from logic import MODE_ALL, MODE_EXCEPT, MODE_ONLY, MODES
from storage import Store, normalize_username

BUSY_MAX_SEC = 7 * 24 * 3600

_UNITS = {
    "": 60,
    "m": 60, "min": 60, "м": 60, "мин": 60, "минут": 60, "минуты": 60,
    "h": 3600, "ч": 3600, "час": 3600, "часа": 3600, "часов": 3600,
    "d": 86400, "д": 86400, "день": 86400, "дня": 86400, "дней": 86400,
}
_DURATION_PART = re.compile(r"(\d+)([a-zа-яё]*)")

HELP = """Я автоответчик для твоих личных чатов.

Когда тебе пишут в личку, я отвечаю от твоего имени заготовленным текстом — например
«Пользователь занят, прошу оставьте сообщение».

Команды:
/status — текущие настройки
/on, /off — включить или выключить автоответы
/mode all — отвечать всем
/mode only — отвечать только тем, кто в списке
/mode except — отвечать всем, кроме тех, кто в списке
/list — показать список людей
/add @ник или /add 123456789 — добавить человека в список
   (проще всего: перешли мне любое сообщение от него)
/del @ник или /del 123456789 — убрать человека из списка
/text Новый текст автоответа — поменять текст
/cooldown 60 — не чаще одного автоответа в 60 минут одному человеку (0 — всегда)
/quiet 30 — молчать 30 минут в чате, где ты ответил сам
/preview — показать текст автоответа
/reset — сбросить паузы и отвечать снова сразу
/busy 2h — включить автоответ на 2 часа, потом он выключится сам
   (можно 30m, 1h30m, 2ч, 1д; /busy — сколько осталось; /busy off — снять)

Только для варианта без Premium:
/spam 10 — ответь этим на любое сообщение (голосовое, стикер, текст, фото) в любом чате,
   и его копия уйдёт туда 10 раз (не больше 50); /spam 10 текст — повторить текст
/antidelete on|off — присылать сюда сообщения, которые собеседник удалил в личке"""

UNKNOWN = "Не понял команду. Что я умею — /help"


def describe_mode(store: Store) -> str:
    return MODES.get(store.mode, store.mode)


def parse_duration(raw: str) -> int | None:
    """«2h», «30m», «1h30m», «2ч», «90» (минуты) → секунды. None — не понял."""
    text = raw.lower().replace(" ", "")
    total = 0
    pos = 0
    for match in _DURATION_PART.finditer(text):
        unit = _UNITS.get(match.group(2))
        if match.start() != pos or unit is None:
            return None
        total += int(match.group(1)) * unit
        pos = match.end()
    if pos != len(text) or total <= 0:
        return None
    return total


def format_duration(seconds: float) -> str:
    minutes = max(1, round(seconds / 60))
    days, rest = divmod(minutes, 1440)
    hours, minutes = divmod(rest, 60)
    parts = []
    if days:
        parts.append(f"{days} д")
    if hours:
        parts.append(f"{hours} ч")
    if minutes:
        parts.append(f"{minutes} мин")
    return " ".join(parts)


def clock(ts: float, now: float) -> str:
    moment = datetime.fromtimestamp(ts)
    if moment.date() == datetime.fromtimestamp(now).date():
        return moment.strftime("%H:%M")
    return moment.strftime("%d.%m %H:%M")


def parse_targets(raw: str) -> tuple[list[int], list[str], list[str]]:
    """Разбирает «@ник 123456 кто-то» на id, ники и непонятное."""
    ids: list[int] = []
    usernames: list[str] = []
    bad: list[str] = []
    for token in raw.replace(",", " ").split():
        cleaned = token.strip()
        if cleaned.lstrip("@").isdigit():
            ids.append(int(cleaned.lstrip("@")))
        elif cleaned.startswith("@") and len(cleaned) > 1:
            usernames.append(normalize_username(cleaned))
        elif cleaned.replace("_", "").isalnum():
            usernames.append(normalize_username(cleaned))
        else:
            bad.append(cleaned)
    return ids, usernames, bad


def add_people(store: Store, raw: str) -> str:
    if not raw:
        return (
            "Напиши, кого добавить: /add @ник или /add 123456789.\n"
            "Ещё проще — перешли мне любое сообщение от этого человека."
        )
    ids, usernames, bad = parse_targets(raw)
    added = sum(store.add_target(user_id=user_id) for user_id in ids)
    added += sum(store.add_target(username=username) for username in usernames)
    lines = [f"Добавлено: {added}" if added else "Эти люди уже были в списке."]
    if bad:
        lines.append("Не понял: " + ", ".join(bad))
    if store.mode == MODE_ALL:
        lines.append(
            "Напоминаю: сейчас режим «отвечать всем». Чтобы отвечать только списку — /mode only"
        )
    return "\n".join(lines)


def remove_people(store: Store, raw: str) -> str:
    if not raw:
        return "Напиши, кого убрать: /del @ник или /del 123456789"
    ids, usernames, bad = parse_targets(raw)
    removed = sum(store.remove_target(user_id=user_id) for user_id in ids)
    removed += sum(store.remove_target(username=username) for username in usernames)
    lines = [f"Убрано: {removed}" if removed else "В списке таких не нашёл."]
    if bad:
        lines.append("Не понял: " + ", ".join(bad))
    return "\n".join(lines)


def status(store: Store, now: float) -> str:
    targets = store.list_targets()
    on = store.is_on(now)
    state = f"Автоответы: {'включены' if on else 'выключены'}"
    until = store.busy_until
    if on and until is not None:
        state += f" до {clock(until, now)} (ещё {format_duration(until - now)})"
    lines = [
        state,
        f"Режим: {describe_mode(store)}",
        f"Людей в списке: {len(targets)}",
        f"Пауза между автоответами одному человеку: {store.cooldown_min} мин",
        f"Пауза после твоего ответа вручную: {store.quiet_min} мин",
        f"Сохранение удалённых сообщений: {'включено' if store.antidelete else 'выключено'}",
        "",
        f"Текст: {store.text}",
    ]
    if store.mode == MODE_ONLY and not targets:
        lines += ["", "Список пуст, поэтому сейчас я никому не отвечаю. Добавь человека: /add @ник"]
    return "\n".join(lines)


def show_list(store: Store) -> str:
    targets = store.list_targets()
    if not targets:
        return "Список пуст. Добавь человека: /add @ник или перешли мне его сообщение."
    lines = [f"Список ({describe_mode(store)}):"]
    lines += [f"{i}. {t.label()}" for i, t in enumerate(targets, start=1)]
    return "\n".join(lines)


def set_mode(store: Store, raw: str) -> str:
    value = raw.lower()
    if value not in MODES:
        return (
            "Выбери режим:\n"
            "/mode all — отвечать всем\n"
            "/mode only — отвечать только тем, кто в списке\n"
            "/mode except — отвечать всем, кроме тех, кто в списке\n\n"
            f"Сейчас: {describe_mode(store)}"
        )
    store.mode = value
    answer = f"Готово. Теперь я буду {describe_mode(store)}."
    if value in (MODE_ONLY, MODE_EXCEPT) and not store.list_targets():
        answer += (
            "\nСписок пока пуст — добавь людей командой /add @ник или перешли мне их сообщение."
        )
    return answer


def set_text(store: Store, raw: str) -> str:
    if not raw:
        return f"Сейчас текст такой:\n\n{store.text}\n\nПоменять: /text Новый текст"
    store.text = raw
    return f"Новый текст автоответа:\n\n{raw}"


def set_cooldown(store: Store, raw: str) -> str:
    if not raw.isdigit():
        return (
            f"Сейчас пауза {store.cooldown_min} мин. "
            "Поменять: /cooldown 60 (0 — отвечать на каждое сообщение)"
        )
    store.cooldown_min = int(raw)
    if store.cooldown_min == 0:
        return "Буду отвечать на каждое сообщение."
    return f"Не чаще одного автоответа в {store.cooldown_min} мин одному человеку."


def set_quiet(store: Store, raw: str) -> str:
    if not raw.isdigit():
        return f"Сейчас пауза {store.quiet_min} мин после твоего ответа вручную. Поменять: /quiet 30"
    store.quiet_min = int(raw)
    return f"После твоего сообщения буду молчать в этом чате {store.quiet_min} мин."


def turn_on(store: Store) -> str:
    store.enabled = True
    store.busy_until = None
    return f"Автоответы включены. Режим: {describe_mode(store)}"


def turn_off(store: Store) -> str:
    store.enabled = False
    store.busy_until = None
    return "Автоответы выключены."


def set_busy(store: Store, raw: str, now: float) -> str:
    value = raw.lower()
    if value in ("off", "stop", "выкл", "0"):
        return turn_off(store)
    if not value:
        until = store.busy_until
        if until is not None and store.is_on(now):
            return (
                f"Занят до {clock(until, now)}, осталось {format_duration(until - now)}.\n"
                "Снять раньше: /busy off"
            )
        return (
            "Включить автоответ на время: /busy 2h, /busy 30m, /busy 1h30m (или 2ч, 30мин).\n"
            "Когда время выйдет, автоответы выключатся сами."
        )
    seconds = parse_duration(value)
    if seconds is None:
        return "Не понял время. Примеры: /busy 2h, /busy 30m, /busy 1h30m, /busy 2ч"
    seconds = min(seconds, BUSY_MAX_SEC)
    store.enabled = True
    store.busy_until = now + seconds
    return (
        f"Занят до {clock(now + seconds, now)} ({format_duration(seconds)}). "
        f"Пока что буду {describe_mode(store)}, потом автоответы выключатся сами.\n"
        "Снять раньше: /busy off"
    )


def set_antidelete(store: Store, raw: str) -> str:
    value = raw.lower()
    if value in ("on", "вкл"):
        store.antidelete = True
        return (
            "Сохраняю удалённые: если собеседник удалит сообщение в личке у всех, "
            "пришлю его в «Избранное»."
        )
    if value in ("off", "выкл"):
        store.antidelete = False
        for path in store.prune_messages(float("inf")):
            Path(path).unlink(missing_ok=True)
        return "Больше не сохраняю удалённые сообщения, сохранённые копии стёр."
    return (
        f"Сохранение удалённых сообщений: {'включено' if store.antidelete else 'выключено'}.\n"
        "/antidelete on или /antidelete off"
    )


def reset(store: Store) -> str:
    store.reset_cooldowns()
    return "Паузы сброшены, следующему сообщению отвечу сразу."


def run_command(store: Store, text: str, now: float | None = None) -> str | None:
    """Выполняет команду и возвращает ответ. None — это не команда или команда незнакомая."""
    text = (text or "").strip()
    if not text.startswith("/"):
        return None
    now = time.time() if now is None else now
    store.expire_busy(now)
    head, _, raw = text.partition(" ")
    name = head[1:].split("@", 1)[0].lower()
    raw = raw.strip()

    if name in ("start", "help"):
        return HELP
    if name == "status":
        return status(store, now)
    if name == "busy":
        return set_busy(store, raw, now)
    if name == "antidelete":
        return set_antidelete(store, raw)
    if name == "on":
        return turn_on(store)
    if name == "off":
        return turn_off(store)
    if name == "mode":
        return set_mode(store, raw)
    if name == "add":
        return add_people(store, raw)
    if name in ("del", "delete", "remove"):
        return remove_people(store, raw)
    if name == "list":
        return show_list(store)
    if name == "text":
        return set_text(store, raw)
    if name == "cooldown":
        return set_cooldown(store, raw)
    if name == "quiet":
        return set_quiet(store, raw)
    if name == "preview":
        return f"Вот что получат собеседники:\n\n{store.text}"
    if name == "reset":
        return reset(store)
    return None
