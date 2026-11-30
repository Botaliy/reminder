import asyncio

from app.db import DONE
from app.scheduler import RETRY_SECONDS, Scheduler
from tests.conftest import ME, Clock, FakeTelegram, ts


def make(store, settings, now):
    clock, tg = Clock(now), FakeTelegram()
    return Scheduler(store, tg, settings, clock=clock), tg, clock


def test_reminds_and_nags_until_done(store, settings):
    task = store.add(ME, ME, "позвонить в банк", ts("2026-11-30 10:00"), ts("2026-11-29 20:00"))
    scheduler, tg, clock = make(store, settings, ts("2026-11-30 09:59"))

    asyncio.run(scheduler.tick())
    assert tg.sent == []

    clock.now = ts("2026-11-30 10:00")
    asyncio.run(scheduler.tick())
    assert tg.sent[0]["text"] == "⏰ позвонить в банк"
    assert store.get(task.id).next_at == ts("2026-11-30 10:30")

    clock.now = ts("2026-11-30 10:30")
    asyncio.run(scheduler.tick())
    assert "ещё раз" in tg.sent[1]["text"]
    assert tg.deleted == [tg.sent[0]["id"]]  # one live reminder in the chat
    assert store.get(task.id).next_at == ts("2026-11-30 12:30")

    clock.now = ts("2026-11-30 12:30")
    asyncio.run(scheduler.tick())
    assert store.get(task.id).next_at == ts("2026-11-30 16:30")  # every 4 hours from now on

    store.finish(task.id, DONE, clock.now)
    clock.now = ts("2026-11-30 17:00")
    asyncio.run(scheduler.tick())
    assert len(tg.sent) == 3


def test_nags_wait_out_the_night(store, settings):
    task = store.add(ME, ME, "выключить утюг", ts("2026-11-30 22:45"), ts("2026-11-30 20:00"))
    scheduler, _tg, _clock = make(store, settings, ts("2026-11-30 22:45"))
    asyncio.run(scheduler.tick())
    assert store.get(task.id).next_at == ts("2026-12-01 08:00")


def test_late_reminder_still_comes(store, settings):
    # Set for 23:30 by hand: the quiet hours are for repeats only.
    store.add(ME, ME, "принять таблетку", ts("2026-11-30 23:30"), ts("2026-11-30 20:00"))
    scheduler, tg, _ = make(store, settings, ts("2026-11-30 23:30"))
    asyncio.run(scheduler.tick())
    assert len(tg.sent) == 1


def test_done_while_sending_wins(store, settings):
    task = store.add(ME, ME, "оплатить интернет", ts("2026-11-30 10:00"), ts("2026-11-29 20:00"))
    scheduler, tg, _ = make(store, settings, ts("2026-11-30 10:00"))
    send = tg.send

    async def send_and_press_done(chat_id, text, buttons=None):
        msg_id = await send(chat_id, text, buttons)
        store.finish(task.id, DONE, ts("2026-11-30 10:00"))  # pressed on an older message meanwhile
        return msg_id

    tg.send = send_and_press_done
    asyncio.run(scheduler.tick())
    fresh = store.get(task.id)
    assert fresh.status == DONE and fresh.next_at is None
    assert tg.edited[0]["buttons"] == []  # the stale reminder lost its buttons


def test_snooze_while_sending_wins(store, settings):
    task = store.add(ME, ME, "полить цветы", ts("2026-11-30 10:00"), ts("2026-11-29 20:00"))
    scheduler, tg, _ = make(store, settings, ts("2026-11-30 10:00"))
    send = tg.send

    async def send_and_snooze(chat_id, text, buttons=None):
        msg_id = await send(chat_id, text, buttons)
        store.snooze(task.id, ts("2026-11-30 15:00"))
        return msg_id

    tg.send = send_and_snooze
    asyncio.run(scheduler.tick())
    assert store.get(task.id).next_at == ts("2026-11-30 15:00")


def test_failed_send_retries_later(store, settings):
    task = store.add(ME, ME, "купить хлеб", ts("2026-11-30 10:00"), ts("2026-11-29 20:00"))
    scheduler, tg, clock = make(store, settings, ts("2026-11-30 10:05"))
    tg.fail = True
    asyncio.run(scheduler.tick())
    fresh = store.get(task.id)
    assert fresh.next_at == clock.now + RETRY_SECONDS and fresh.nags == 0
