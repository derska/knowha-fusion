"""LLM-Client ohne Netz: urlopen wird ersetzt. Kein Aufruf von strata."""

import io
import json
import urllib.error
import urllib.request

import pytest

from app.llm import client as client_module
from app.llm.client import LLMClient, LLMError

GEHEIM = "sk-geheim-123"


class FakeResponse(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def answer(content: str, reasoning: str | None = None, finish: str = "stop") -> FakeResponse:
    message = {"role": "assistant", "content": content}
    if reasoning is not None:
        message["reasoning_content"] = reasoning
    body = {"model": "testmodell", "choices": [{"message": message, "finish_reason": finish}],
            "usage": {"prompt_tokens": 10, "completion_tokens": 5}}
    return FakeResponse(json.dumps(body).encode("utf-8"))


def http_error(code: int, body: dict | None = None, headers: dict | None = None) -> urllib.error.HTTPError:
    data = io.BytesIO(json.dumps(body or {}).encode("utf-8"))
    return urllib.error.HTTPError("http://x", code, "err", headers or {}, data)


class Calls(list):
    """Gesendete Requests; vorgegebene Antworten (oder Ausnahmen) stehen in responses."""

    def __init__(self):
        super().__init__()
        self.responses: list = []

    def urlopen(self, request: urllib.request.Request, timeout=None):
        self.append(request)
        item = self.responses.pop(0)
        if isinstance(item, Exception):
            raise item
        return item


@pytest.fixture
def calls(monkeypatch) -> Calls:
    c = Calls()
    monkeypatch.setattr(client_module.urllib.request, "urlopen", c.urlopen)
    return c


def make(**kw) -> LLMClient:
    return LLMClient(base_url="http://strata:8080/v1/", model="testmodell", sleep=lambda s: None, **kw)


def test_answer_and_reasoning_are_separated(calls):
    calls.responses.append(answer('{"name": "Ilka"}', reasoning="Ich denke nach"))
    result = make().chat("system", "frage")
    assert result.text == '{"name": "Ilka"}'
    assert result.reasoning == "Ich denke nach"
    assert result.tokens_in == 10 and result.tokens_out == 5 and result.finish_reason == "stop"
    assert calls[0].full_url == "http://strata:8080/v1/chat/completions"


def test_request_body_contains_schema_and_limits(calls):
    calls.responses.append(answer("{}"))
    schema = {"type": "object", "properties": {"name": {"type": "string"}}, "required": ["name"]}
    make().chat("sys", "usr", max_tokens=2000, temperature=0.7, json_schema=schema, schema_name="figur")
    body = json.loads(calls[0].data)
    assert body["max_tokens"] == 2000 and body["temperature"] == 0.7
    assert body["response_format"]["json_schema"] == {"name": "figur", "strict": True, "schema": schema}
    assert [m["role"] for m in body["messages"]] == ["system", "user"]


def test_without_key_no_authorization_header(calls):
    calls.responses.append(answer("ok"))
    make().chat("s", "u")
    assert calls[0].get_header("Authorization") is None


def test_with_key_bearer_header(calls):
    calls.responses.append(answer("ok"))
    make(api_key=GEHEIM).chat("s", "u")
    assert calls[0].get_header("Authorization") == f"Bearer {GEHEIM}"


def test_429_is_retried_then_succeeds(calls):
    calls.responses.extend([http_error(429, headers={"Retry-After": "1"}), answer("ok")])
    result = make(max_attempts=3).chat("s", "u")
    assert result.text == "ok" and result.attempts == 2


def test_429_gives_up_after_max_attempts(calls):
    calls.responses.extend([http_error(429), http_error(429)])
    with pytest.raises(LLMError, match="HTTP 429"):
        make(max_attempts=2).chat("s", "u")


def test_error_names_strata_code_but_not_the_key(calls):
    calls.responses.append(http_error(502, {"error": {"code": "structured_output_failed", "message": GEHEIM}}))
    with pytest.raises(LLMError) as info:
        make(api_key=GEHEIM).chat("s", "u")
    assert "structured_output_failed" in str(info.value)
    assert GEHEIM not in str(info.value)


def test_unreachable_endpoint(calls):
    calls.responses.append(urllib.error.URLError(ConnectionRefusedError()))
    with pytest.raises(LLMError, match="nicht erreichbar"):
        make().chat("s", "u")


def test_missing_model_is_refused():
    with pytest.raises(LLMError, match="LLM_MODEL"):
        LLMClient(base_url="http://x/v1", model="")


def test_server_health_strips_v1(calls):
    calls.responses.append(FakeResponse(b'{"status": "ok", "model": "m", "max_context": 131072}'))
    assert client_module.server_health("http://strata:8080/v1")["max_context"] == 131072
    assert calls[0] == "http://strata:8080/health"  # server_health übergibt die URL als Text


def test_server_health_unreachable_gives_none(calls):
    calls.responses.append(urllib.error.URLError(ConnectionRefusedError()))
    assert client_module.server_health("http://strata:8080/v1") is None
