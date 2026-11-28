"""Чистая логика: отвечать на сообщение или нет."""

from __future__ import annotations

from dataclasses import dataclass

MODE_ALL = "all"
MODE_ONLY = "only"
MODE_EXCEPT = "except"

MODES = {
    MODE_ALL: "отвечать всем",
    MODE_ONLY: "отвечать только тем, кто в списке",
    MODE_EXCEPT: "отвечать всем, кроме тех, кто в списке",
}


@dataclass(frozen=True)
class Decision:
    reply: bool
    reason: str


def decide(
    *,
    enabled: bool,
    mode: str,
    in_list: bool,
    now: float,
    last_reply_ts: float | None,
    cooldown_sec: int,
    owner_last_ts: float | None,
    quiet_sec: int,
) -> Decision:
    if not enabled:
        return Decision(False, "автоответчик выключен")
    if mode == MODE_ONLY and not in_list:
        return Decision(False, "собеседника нет в списке")
    if mode == MODE_EXCEPT and in_list:
        return Decision(False, "собеседник в списке исключений")
    if quiet_sec > 0 and owner_last_ts is not None and now - owner_last_ts < quiet_sec:
        return Decision(False, "владелец недавно писал в этот чат сам")
    if cooldown_sec > 0 and last_reply_ts is not None and now - last_reply_ts < cooldown_sec:
        return Decision(False, "автоответ уже отправлен недавно")
    return Decision(True, "ок")
