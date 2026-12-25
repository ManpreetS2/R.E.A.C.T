"""HTTP transport. Tests pass a fake transport and never open a socket."""

from __future__ import annotations

import ipaddress
import json
import time
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Mapping, Protocol

RETRYABLE_STATUS = frozenset({408, 409, 429, 500, 502, 503, 504})


@dataclass(frozen=True)
class HttpRequest:
    method: str
    url: str
    headers: Mapping[str, str]
    body: bytes
    timeout_s: float


@dataclass(frozen=True)
class HttpResponse:
    status: int
    headers: Mapping[str, str]
    body: bytes
    latency_seconds: float


class Transport(Protocol):
    def send(self, request: HttpRequest) -> HttpResponse: ...


class TransportError(Exception):
    """A socket, DNS, or timeout failure before an HTTP status arrived."""

    def __init__(self, message: str, *, retryable: bool) -> None:
        super().__init__(message)
        self.retryable = retryable


class HttpCallError(Exception):
    """The provider responded with an error status or an unreadable body."""

    def __init__(
        self,
        message: str,
        *,
        status: int | None,
        retryable: bool,
        latency_seconds: float = 0.0,
        usage: Mapping[str, int] | None = None,
        retry_after_s: float | None = None,
    ) -> None:
        super().__init__(message)
        self.status = status
        self.retryable = retryable
        self.latency_seconds = latency_seconds
        self.usage = dict(usage or {})
        self.retry_after_s = retry_after_s


def _is_loopback(url: str) -> bool:
    host = urllib.parse.urlsplit(url).hostname or ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.rstrip(".").lower() == "localhost"


class _RefuseRedirects(urllib.request.HTTPRedirectHandler):
    """urllib would repeat the request, headers and all, at whatever address the answer names."""

    def http_error_302(self, req, fp, code, msg, headers):
        fp.close()
        raise TransportError(
            f"the provider answered with a redirect (HTTP {code}); refused, because following it would send the API key to another address",
            retryable=False,
        )

    http_error_301 = http_error_303 = http_error_307 = http_error_308 = http_error_302


def _open(request: urllib.request.Request, timeout: float):
    """Never follows a redirect. A server on this computer is always reached directly: a proxy would see the whole request,
    key included."""
    handlers: list[urllib.request.BaseHandler] = [_RefuseRedirects()]
    if _is_loopback(request.full_url):
        handlers.append(urllib.request.ProxyHandler({}))
    return urllib.request.build_opener(*handlers).open(request, timeout=timeout)


class UrllibTransport:
    """Stdlib client used only when a live adapter is actually called."""

    def send(self, request: HttpRequest) -> HttpResponse:
        outbound = urllib.request.Request(
            request.url,
            data=request.body,
            headers=dict(request.headers),
            method=request.method,
        )
        started = time.perf_counter()
        try:
            with _open(outbound, timeout=request.timeout_s) as response:
                body = response.read()
                status = int(response.status)
                headers = {key: value for key, value in response.headers.items()}
        except urllib.error.HTTPError as exc:
            body = exc.read()
            latency = time.perf_counter() - started
            headers = {key: value for key, value in (exc.headers.items() if exc.headers else [])}
            return HttpResponse(status=int(exc.code), headers=headers, body=body, latency_seconds=latency)
        except TimeoutError as exc:
            raise TransportError("provider request timed out", retryable=True) from exc
        except urllib.error.URLError as exc:
            reason = exc.reason
            timed_out = isinstance(reason, TimeoutError) or "timed out" in str(reason).lower()
            message = "provider request timed out" if timed_out else "provider request failed"
            raise TransportError(message, retryable=True) from exc
        latency = time.perf_counter() - started
        return HttpResponse(status=status, headers=headers, body=body, latency_seconds=latency)


def dump_json(payload: Mapping[str, object]) -> bytes:
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def read_json_object(body: bytes) -> dict[str, object]:
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise HttpCallError(
            "provider response was not JSON",
            status=200,
            retryable=False,
        ) from exc
    if not isinstance(parsed, dict):
        raise HttpCallError(
            "provider response JSON must be an object",
            status=200,
            retryable=False,
        )
    return parsed


def error_text(body: bytes) -> str:
    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return body.decode("utf-8", errors="replace")[:300]
    if isinstance(parsed, dict):
        error = parsed.get("error")
        if isinstance(error, dict):
            message = error.get("message") or error.get("status") or error
            return str(message)[:300]
        if isinstance(error, str):
            return error[:300]
        message = parsed.get("message")
        if isinstance(message, str):
            return message[:300]
    return body.decode("utf-8", errors="replace")[:300]


def retry_after_seconds(headers: Mapping[str, str]) -> float | None:
    raw = None
    for key, value in headers.items():
        if key.lower() == "retry-after":
            raw = value
            break
    if raw is None:
        return None
    try:
        seconds = float(raw)
    except (TypeError, ValueError):
        return None
    if seconds < 0:
        return None
    return seconds


def status_error(response: HttpResponse) -> HttpCallError:
    return HttpCallError(
        f"provider HTTP {response.status}: {error_text(response.body)}",
        status=response.status,
        retryable=response.status in RETRYABLE_STATUS,
        latency_seconds=response.latency_seconds,
        usage=usage_from_body(response.body),
        retry_after_s=retry_after_seconds(response.headers),
    )


def usage_from_body(body: bytes) -> dict[str, int]:
    """Read token counts from an error body so a billed failure is not dropped."""

    try:
        parsed = json.loads(body.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError):
        return {}
    if not isinstance(parsed, dict):
        return {}
    usage = parsed.get("usage")
    if not isinstance(usage, dict):
        error = parsed.get("error")
        usage = error.get("usage") if isinstance(error, dict) else None
    if not isinstance(usage, dict):
        usage = parsed.get("usageMetadata")
    if not isinstance(usage, dict):
        return {}
    details = usage.get("completion_tokens_details")
    reasoning = _usage_int(details.get("reasoning_tokens")) if isinstance(details, dict) else 0
    prompt = _usage_int(
        usage.get("prompt_tokens", usage.get("input_tokens", usage.get("promptTokenCount")))
    )
    completion = _usage_int(
        usage.get(
            "completion_tokens",
            usage.get("output_tokens", usage.get("candidatesTokenCount")),
        )
    )
    if reasoning == 0:
        reasoning = _usage_int(usage.get("thoughtsTokenCount", usage.get("thinking_tokens")))
    total = _usage_int(usage.get("total_tokens", usage.get("totalTokenCount")))
    if total == 0:
        total = prompt + completion
    return {
        "prompt_tokens": prompt,
        "completion_tokens": completion,
        "reasoning_tokens": reasoning,
        "total_tokens": total,
        "cache_read_input_tokens": _usage_int(usage.get("cache_read_input_tokens")),
        "cache_creation_input_tokens": _usage_int(usage.get("cache_creation_input_tokens")),
        "cache_write_input_tokens": _usage_int(usage.get("cache_write_input_tokens")),
    }


def _usage_int(value: object) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0:
        return 0
    return value
