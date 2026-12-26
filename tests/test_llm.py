"""The Groq client's cache, waiting and daily-limit handling, against a fake HTTP server reply."""
import json
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
groq = pytest.importorskip("groq")
httpx = pytest.importorskip("httpx")
from procrag import llm  # noqa: E402


def reply(content):
    return httpx.Response(200, json={"id": "1", "object": "chat.completion", "created": 1, "model": "m",
                                     "choices": [{"index": 0, "finish_reason": "stop", "message": {"role": "assistant", "content": content}}],
                                     "usage": {"prompt_tokens": 5, "completion_tokens": 5, "total_tokens": 10}})


def limited(text):
    return httpx.Response(429, headers={"retry-after": "3"}, json={"error": {"message": text}})


@pytest.fixture
def client(monkeypatch, tmp_path):
    monkeypatch.setenv("GROQ_API_KEY", "test")
    waits = []
    monkeypatch.setattr(llm.time, "sleep", waits.append)

    def make(*replies):
        queue, seen = list(replies), []

        def handle(request):
            seen.append(json.loads(request.content))
            return queue.pop(0)

        c = llm.Groq(tmp_path)
        c.client = groq.Groq(api_key="test", max_retries=0, http_client=httpx.Client(transport=httpx.MockTransport(handle)))
        return c, seen, waits
    return make


def test_replies_are_cached(client):
    c, seen, _ = client(reply('{"a": 1}'))
    assert c.json("s", "u") == c.json("s", "u") == {"a": 1}
    assert len(seen) == 1 and seen[0]["reasoning_effort"] == "low" and c.tokens == 10


def test_it_waits_as_long_as_groq_asks(client):
    c, _, waits = client(limited("Rate limit reached: tokens per minute"), reply('{"a": 1}'))
    assert c.json("s", "u") == {"a": 1} and waits == [4]


def test_the_daily_limit_stops_the_run(client):
    c, _, _ = client(limited("Rate limit reached for tokens per day (TPD)"))
    with pytest.raises(llm.DailyLimit):
        c.json("s", "u")


def test_bad_json_is_an_error_and_is_not_cached(client):
    c, _, _ = client(reply("sorry"), reply('{"a": 2}'))
    with pytest.raises(ValueError):
        c.json("s", "u")
    assert c.json("s", "u") == {"a": 2}
