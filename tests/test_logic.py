from logic import MODE_ALL, MODE_EXCEPT, MODE_ONLY, decide

BASE = dict(
    enabled=True,
    mode=MODE_ALL,
    in_list=False,
    now=1000.0,
    last_reply_ts=None,
    cooldown_sec=3600,
    owner_last_ts=None,
    quiet_sec=1800,
)


def test_replies_to_anyone_in_mode_all():
    assert decide(**BASE).reply is True


def test_disabled_never_replies():
    assert decide(**{**BASE, "enabled": False}).reply is False


def test_only_mode_requires_list():
    assert decide(**{**BASE, "mode": MODE_ONLY, "in_list": False}).reply is False
    assert decide(**{**BASE, "mode": MODE_ONLY, "in_list": True}).reply is True


def test_except_mode_skips_listed_people():
    assert decide(**{**BASE, "mode": MODE_EXCEPT, "in_list": True}).reply is False
    assert decide(**{**BASE, "mode": MODE_EXCEPT, "in_list": False}).reply is True


def test_cooldown_blocks_second_reply_and_expires():
    fresh = decide(**{**BASE, "last_reply_ts": 1000.0 - 600})
    assert fresh.reply is False
    assert "недавно" in fresh.reason
    assert decide(**{**BASE, "last_reply_ts": 1000.0 - 4000}).reply is True


def test_zero_cooldown_replies_every_time():
    assert decide(**{**BASE, "cooldown_sec": 0, "last_reply_ts": 999.0}).reply is True


def test_owner_activity_pauses_autoreply():
    assert decide(**{**BASE, "owner_last_ts": 1000.0 - 60}).reply is False
    assert decide(**{**BASE, "owner_last_ts": 1000.0 - 3600}).reply is True
