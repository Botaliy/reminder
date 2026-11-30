from app.times import after_quiet_hours, in_quiet_hours, quick_picks, same_time_tomorrow, show
from tests.conftest import TZ, ts

NOW = ts("2026-11-30 14:00")  # a Monday


def test_show():
    assert show(ts("2026-11-30 18:30"), TZ, NOW) == "сегодня в 18:30"
    assert show(ts("2026-12-01 09:00"), TZ, NOW) == "завтра в 09:00"
    assert show(ts("2026-12-04 10:00"), TZ, NOW) == "пт, 4 дек в 10:00"
    assert show(ts("2026-12-20 10:00"), TZ, NOW) == "20 дек в 10:00"
    assert show(ts("2027-01-04 10:00"), TZ, NOW) == "4 янв 2027 в 10:00"


def test_quiet_hours_across_midnight():
    assert in_quiet_hours(23, 23, 8) and in_quiet_hours(3, 23, 8)
    assert not in_quiet_hours(8, 23, 8) and not in_quiet_hours(22, 23, 8)
    assert in_quiet_hours(13, 13, 15) and not in_quiet_hours(15, 13, 15)
    assert not in_quiet_hours(5, 0, 0)


def test_after_quiet_hours():
    assert after_quiet_hours(ts("2026-11-30 14:00"), TZ, 23, 8) == ts("2026-11-30 14:00")
    assert after_quiet_hours(ts("2026-11-30 23:30"), TZ, 23, 8) == ts("2026-12-01 08:00")
    assert after_quiet_hours(ts("2026-12-01 03:00"), TZ, 23, 8) == ts("2026-12-01 08:00")


def test_quick_picks_skip_a_passed_evening():
    labels = [label for label, _ in quick_picks(NOW, TZ)]
    assert labels == ["Через час", "Вечером, 19:00", "Завтра в 9:00"]
    late = dict(quick_picks(ts("2026-11-30 20:00"), TZ))
    assert list(late) == ["Через час", "Завтра в 9:00"]
    assert late["Завтра в 9:00"] == ts("2026-12-01 09:00")


def test_same_time_tomorrow_across_dst():
    # The night clocks go back: still 10:00 the next day, 25 hours later.
    assert same_time_tomorrow(ts("2026-10-24 10:00"), TZ) == ts("2026-10-25 10:00")
