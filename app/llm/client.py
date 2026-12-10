"""OpenAI-kompatibler Aufruf von strata.

Übernommen aus duke-knowha (backend/app/llm/client.py) und angepasst:
- API-Key optional; ohne Key wird kein Authorization-Header geschickt.
- Denkphase des Modells (reasoning_content) wird getrennt von der Antwort geliefert, nie als Antwort.
- max_tokens, temperature und JSON-Schema (response_format json_schema) je Aufruf.
- Ohne Rückfall für response_format und ohne Abbruchsignal (in knowha-fusion nicht gebraucht).

Bewusst ohne zusätzliche Bibliothek (urllib). Höchstens max_attempts Versuche bei HTTP 429, mit Wartezeit dazwischen.
Der Key steht nur im Authorization-Header und erscheint nie in Fehlermeldungen oder Logs.
"""

from __future__ import annotations

import http.client
import json
import logging
import socket
import time
import urllib.error
import urllib.request
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

logger = logging.getLogger(__name__)


class LLMError(Exception):
    """Anfrage fehlgeschlagen; die Meldung enthält keine Zugangsdaten."""


@dataclass(frozen=True)
class LLMResult:
    text: str
    reasoning: str | None
    model: str
    tokens_in: int | None
    tokens_out: int | None
    duration_ms: int
    attempts: int
    finish_reason: str | None = None  # "length": Antwort an der Längengrenze abgeschnitten


class LLMClient:
    def __init__(
        self, *, base_url: str, model: str, api_key: str = "", timeout_s: float = 300.0, max_attempts: int = 3,
        backoff_s: tuple[float, ...] = (5.0, 15.0, 30.0), sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        if not model:
            raise LLMError("LLM_MODEL fehlt")
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._key = api_key
        self.model = model
        self._timeout = timeout_s
        self._max_attempts = max(1, max_attempts)
        self._backoff = backoff_s
        self._sleep = sleep

    def _headers(self) -> dict[str, str]:
        headers = {"Content-Type": "application/json", "Accept": "application/json"}
        if self._key:
            headers["Authorization"] = f"Bearer {self._key}"
        return headers

    def chat(
        self, system: str, user: str, *, max_tokens: int | None = None, temperature: float = 0.0,
        json_schema: dict[str, Any] | None = None, schema_name: str = "antwort",
    ) -> LLMResult:
        """Eine Anfrage. max_tokens großzügig wählen: Die Denkphase des Modells zählt mit."""
        body: dict[str, Any] = {
            "model": self.model,
            "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}],
            "temperature": temperature,
        }
        if max_tokens is not None:
            body["max_tokens"] = max_tokens
        if json_schema is not None:
            body["response_format"] = {
                "type": "json_schema", "json_schema": {"name": schema_name, "strict": True, "schema": json_schema},
            }
        payload = json.dumps(body).encode("utf-8")

        start = time.monotonic()
        attempt = 0
        while attempt < self._max_attempts:
            attempt += 1
            request = urllib.request.Request(self._url, data=payload, method="POST", headers=self._headers())
            try:
                with urllib.request.urlopen(request, timeout=self._timeout) as response:
                    data = json.loads(response.read().decode("utf-8"))
            except urllib.error.HTTPError as exc:
                if exc.code == 429 and attempt < self._max_attempts:
                    wait = self._wait(exc, attempt)
                    logger.info("HTTP 429 vom LLM-Endpunkt (Versuch %d von %d), warte %.0f s",
                                attempt, self._max_attempts, wait)
                    self._sleep(wait)
                    continue
                raise LLMError(f"HTTP {exc.code} vom LLM-Endpunkt{_detail(exc)} nach {attempt} Versuch(en)") from None
            except (TimeoutError, socket.timeout):
                raise LLMError(f"Zeitüberschreitung nach {self._timeout:g} s") from None
            except urllib.error.URLError as exc:
                if isinstance(exc.reason, (TimeoutError, socket.timeout)):
                    raise LLMError(f"Zeitüberschreitung nach {self._timeout:g} s") from None
                raise LLMError(f"LLM-Endpunkt nicht erreichbar ({exc.reason.__class__.__name__})") from None
            except (ConnectionError, http.client.HTTPException) as exc:
                raise LLMError(f"Verbindung zum LLM-Endpunkt abgebrochen ({exc.__class__.__name__})") from None
            except (ValueError, UnicodeDecodeError):
                raise LLMError("Antwort des LLM-Endpunkts ist kein gültiges JSON") from None
            try:
                choice = data["choices"][0]
                message = choice["message"]
                text = message.get("content") or ""
            except (KeyError, IndexError, TypeError, AttributeError):
                raise LLMError("Antwort des LLM-Endpunkts ohne choices[0].message.content") from None
            usage = data.get("usage") or {}
            finish_reason = choice.get("finish_reason")
            return LLMResult(
                text=text, reasoning=message.get("reasoning_content") or None,
                model=data.get("model") or self.model,
                tokens_in=usage.get("prompt_tokens"), tokens_out=usage.get("completion_tokens"),
                duration_ms=int((time.monotonic() - start) * 1000), attempts=attempt,
                finish_reason=finish_reason if isinstance(finish_reason, str) else None,
            )
        raise LLMError("Keine Antwort")  # nicht erreichbar, der Vollständigkeit halber

    def _wait(self, exc: urllib.error.HTTPError, attempt: int) -> float:
        retry_after = exc.headers.get("Retry-After") if exc.headers else None
        try:
            if retry_after is not None:
                return min(max(float(retry_after), 0.0), 120.0)
        except ValueError:
            pass
        return self._backoff[min(attempt - 1, len(self._backoff) - 1)]


def _detail(exc: urllib.error.HTTPError) -> str:
    """Fehlercode aus dem Body von strata (z. B. structured_output_failed), ohne den Body selbst weiterzugeben."""
    try:
        err = json.loads(exc.read().decode("utf-8")).get("error") or {}
    except Exception:  # noqa: BLE001 - Body ist optional und beliebig
        return ""
    code = err.get("code") or err.get("type")
    return f" ({code})" if isinstance(code, str) and code.isidentifier() else ""


def server_health(base_url: str, timeout_s: float = 3.0) -> dict[str, Any] | None:
    """GET /health von strata (ohne Key, ohne Modellaufruf). None, wenn nicht erreichbar oder unlesbar."""
    root = base_url.rstrip("/")
    if root.endswith("/v1"):
        root = root[: -len("/v1")]
    try:
        with urllib.request.urlopen(root + "/health", timeout=timeout_s) as response:
            data = json.loads(response.read().decode("utf-8"))
    except (OSError, ValueError, http.client.HTTPException):
        return None
    return data if isinstance(data, dict) else None
