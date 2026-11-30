import asyncio
from types import SimpleNamespace

import pytest

from app.parse import ParseError, Parsed, Parser, due_to_ts
from tests.conftest import TZ, FakeMessages, ts

NOW = ts("2026-11-30 14:00")


def test_due_to_ts():
    assert due_to_ts("2026-12-01T10:00", TZ, NOW) == ts("2026-12-01 10:00")
    assert due_to_ts(None, TZ, NOW) is None
    assert due_to_ts("завтра", TZ, NOW) is None
    assert due_to_ts("2026-11-30T13:00", TZ, NOW) is None  # in the past
    assert due_to_ts("2026-11-30T13:59", TZ, NOW) == NOW  # just now: right away
    assert due_to_ts("2040-01-01T10:00", TZ, NOW) is None  # absurdly far


def parser_with(*replies):
    messages = FakeMessages()
    messages.replies = list(replies)
    return Parser(SimpleNamespace(messages=messages), "claude-haiku-5-5"), messages


def test_parse_wraps_the_message_and_cleans_the_text():
    parser, messages = parser_with(Parsed(is_task=True, text="  позвонить   в банк ", due="2026-12-01T10:00"))
    result = asyncio.run(parser.parse("завтра в 10 позвонить в банк", TZ, NOW))
    assert (result.is_task, result.text, result.due_at) == (True, "позвонить в банк", ts("2026-12-01 10:00"))
    content = messages.calls[0]["messages"][0]["content"]
    assert "Сейчас 2026-11-30 14:00, понедельник." in content
    assert "<message>завтра в 10 позвонить в банк</message>" in content


def test_parse_for_when_names_the_task():
    parser, messages = parser_with(Parsed(is_task=True, text="купить хлеб", due="2026-11-30T19:00"))
    asyncio.run(parser.parse("вечером", TZ, NOW, task_for_when="купить хлеб"))
    assert "когда напомнить о задаче «купить хлеб»" in messages.calls[0]["messages"][0]["content"]


def test_long_input_is_cut():
    parser, messages = parser_with(Parsed(is_task=True, text="x", due=None))
    asyncio.run(parser.parse("а" * 5000, TZ, NOW))
    assert len(messages.calls[0]["messages"][0]["content"]) < 700


def test_no_answer_is_an_error():
    parser, messages = parser_with(Parsed(is_task=True, text="x", due=None))

    async def refused(**kwargs):
        return SimpleNamespace(parsed_output=None, stop_reason="refusal", usage=None)

    messages.parse = refused
    with pytest.raises(ParseError):
        asyncio.run(parser.parse("что-то", TZ, NOW))
