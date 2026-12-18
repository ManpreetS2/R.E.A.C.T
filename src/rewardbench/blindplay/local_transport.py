"""Fail-closed localhost-only transport and memory preflight for Track B local VLM testing.

Never shares credentials or wire allowlists with ``live_transport.py``. Remote URLs, cloud endpoints, ambient cloud
keys, and unverified request fields are rejected fail-closed.
"""

from __future__ import annotations

import http.client
import ipaddress
import json
import os
import re
import socket
import subprocess
import sys
from dataclasses import dataclass
from typing import Any, Callable, Mapping

from rewardbench.blindplay import contract, model_gateway, model_providers as providers

LOCAL_VLM_PERMITTED = False

CHAT_COMPLETIONS_PATH = "/v1/chat/completions"
MODELS_PATH = "/v1/models"
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})
_ALLOWED_LOCAL_WIRE_FIELDS = frozenset({
    "model",
    "messages",
    "tools",
    "tool_choice",
    "max_tokens",
    "stream",
    "temperature",
    "top_p",
    "seed",
})
DISABLED_MESSAGE = (
    "local VLM calls are disabled (local_transport.LOCAL_VLM_PERMITTED is False). Enabling them requires an "
    "owner-approved Track B local addendum and reviewed commit."
)


class LocalGateRefused(RuntimeError):
    """Local transport or memory preflight refused before any request could run."""


@dataclass(frozen=True)
class LocalAuthorization:
    """Explicit host-only local inference configuration bound into transport checks."""

    config_sha256: str
    model_id: str
    host: str
    port: int
    max_model_calls: int
    keyset: str = contract.V2.keyset

    def __post_init__(self) -> None:
        if not isinstance(self.config_sha256, str) or not _SHA256_RE.fullmatch(self.config_sha256):
            raise LocalGateRefused("config_sha256 must be a lowercase 64-hex SHA-256 digest")
        if type(self.port) is not int or not (1 <= self.port <= 65535):
            raise LocalGateRefused(f"invalid loopback port {self.port!r}")
        if self.host not in _LOOPBACK_HOSTS:
            raise LocalGateRefused(f"refusing non-loopback host {self.host!r}; local transport accepts loopback only")
        resolved = socket.getaddrinfo(self.host, self.port, type=socket.SOCK_STREAM)
        if not resolved or has_non_loopback_peer(resolved):
            raise LocalGateRefused(f"host {self.host!r} did not resolve strictly to loopback addresses")
        if type(self.max_model_calls) is not int or self.max_model_calls < 1:
            raise LocalGateRefused("max_model_calls must be a positive integer")
        if not isinstance(self.model_id, str) or not self.model_id.strip():
            raise LocalGateRefused("model_id must be a non-empty string")


def has_non_loopback_peer(resolved: list[Any]) -> bool:
    """Return True if resolved peer list is empty, malformed, or contains any non-loopback IP."""
    if not resolved:
        return True
    for item in resolved:
        try:
            addr = item[4][0]
            if not ipaddress.ip_address(addr).is_loopback:
                return True
        except (IndexError, KeyError, TypeError, ValueError):
            return True
    return False


_PROXY_ENV_NAMES = frozenset({
    "HTTP_PROXY",
    "http_proxy",
    "HTTPS_PROXY",
    "https_proxy",
    "ALL_PROXY",
    "all_proxy",
})


def reject_ambient_proxies(environ: Mapping[str, str] | None = None) -> None:
    """Refuse local loopback transport when ambient HTTP(S)/ALL proxy variables are set."""
    env = os.environ if environ is None else environ
    found = sorted(name for name in _PROXY_ENV_NAMES if env.get(name, "").strip())
    if found:
        raise LocalGateRefused(f"refusing ambient proxy variables during local VLM transport: {found!r}")


def _http_connection(host: str, port: int, timeout: float) -> http.client.HTTPConnection:
    resolved = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    if not resolved or has_non_loopback_peer(resolved):
        raise LocalGateRefused(f"refusing non-loopback resolved peer for {host!r}")
    return http.client.HTTPConnection(resolved[0][4][0], port, timeout=timeout)


def _macos_free_memory_gb() -> float:
    """Estimate readily available macOS unified memory (free + inactive pages) in GiB using ``vm_stat``."""
    out = subprocess.check_output(["vm_stat"], text=True, timeout=5)
    page_match = re.search(r"page size of (\d+) bytes", out)
    page_size = int(page_match.group(1)) if page_match else int(os.sysconf("SC_PAGE_SIZE"))
    counts: dict[str, int] = {}
    for line in out.splitlines():
        m = re.match(r"^([^:]+):\s+(\d+)\.", line.strip())
        if m:
            counts[m.group(1).strip()] = int(m.group(2))
    pages = counts.get("Pages free", 0) + counts.get("Pages inactive", 0)
    return (pages * page_size) / (1024 ** 3)


def check_local_memory_budget(
    *,
    required_free_gb: float = 10.0,
    free_gb_provider: Callable[[], float] | None = None,
) -> float:
    """Verify sufficient memory headroom remains alongside Chromium + Seatbelt before local VLM launch."""
    if required_free_gb <= 0:
        raise ValueError("required_free_gb must be positive")
    if free_gb_provider is not None:
        available = float(free_gb_provider())
    elif sys.platform == "darwin":
        available = _macos_free_memory_gb()
    else:
        raise LocalGateRefused("local unified memory check is implemented for macOS or explicit test providers only")
    if available < required_free_gb:
        raise LocalGateRefused(
            f"insufficient available memory ({available:.2f} GiB < {required_free_gb:.2f} GiB required)"
        )
    return available


class LoopbackLocalTransport:
    """``POST http://127.0.0.1:<port>/v1/chat/completions``, strictly loopback-only and fail-closed."""

    is_offline = False
    is_local = True

    def __init__(
        self,
        authorization: LocalAuthorization,
        connection_factory: Callable[[str, int, float], http.client.HTTPConnection] | None = None,
    ) -> None:
        self.authorization = authorization
        self.authorized_config_sha256 = authorization.config_sha256
        self._connect = connection_factory or _http_connection
        self.requests_sent = 0
        self.last_probed_model: dict[str, Any] | None = None

    def probe_model_id(self, timeout: float = 5.0) -> str:
        """Query ``GET /v1/models`` on loopback and verify the authorized ``model_id`` is registered."""
        if LOCAL_VLM_PERMITTED is not True:
            raise model_gateway.LiveCallsDisabled(DISABLED_MESSAGE)
        reject_ambient_proxies()
        conn = self._connect(self.authorization.host, self.authorization.port, timeout)
        try:
            conn.request(
                "GET",
                MODELS_PATH,
                headers={"accept": "application/json", "host": f"{self.authorization.host}:{self.authorization.port}"},
            )
            resp = conn.getresponse()
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            status = resp.status
        except (socket.timeout, TimeoutError):
            raise providers.TransportTimeout("local model probe timed out") from None
        finally:
            conn.close()
        if 300 <= status < 400:
            raise LocalGateRefused(f"refusing HTTP redirect ({status}) from local loopback endpoint")
        if status != 200 or len(raw) > MAX_RESPONSE_BYTES:
            raise LocalGateRefused(f"local model probe failed with status {status}")
        try:
            data = json.loads(raw)
        except ValueError:
            raise LocalGateRefused("local model probe returned non-JSON") from None
        entries = data.get("data") if isinstance(data, Mapping) else None
        if not isinstance(entries, list):
            raise LocalGateRefused("local /v1/models response missing data list")
        matched = next(
            (dict(item) for item in entries if isinstance(item, Mapping) and item.get("id") == self.authorization.model_id),
            None,
        )
        if matched is None:
            ids = [item.get("id") for item in entries if isinstance(item, Mapping)]
            raise LocalGateRefused(f"authorized model {self.authorization.model_id!r} not listed by local server ({ids!r})")
        self.last_probed_model = matched
        return self.authorization.model_id

    def send(self, wire_request: dict[str, Any], timeout: float) -> providers.TransportResponse:
        if LOCAL_VLM_PERMITTED is not True:
            raise model_gateway.LiveCallsDisabled(DISABLED_MESSAGE)
        reject_ambient_proxies()
        extra = set(wire_request) - _ALLOWED_LOCAL_WIRE_FIELDS
        if extra:
            raise model_gateway.LiveCallsDisabled(f"refusing unexpected local wire fields: {sorted(extra)}")
        if wire_request.get("model") != self.authorization.model_id:
            raise model_gateway.LiveCallsDisabled("refusing request for unauthorized local model id")
        if self.requests_sent >= self.authorization.max_model_calls:
            raise model_gateway.LiveCallsDisabled("the authorized number of local model calls has been used")
        self.requests_sent += 1

        body = json.dumps(wire_request).encode("utf-8")
        headers = {
            "content-type": "application/json",
            "accept": "application/json",
            "host": f"{self.authorization.host}:{self.authorization.port}",
        }
        conn = self._connect(self.authorization.host, self.authorization.port, timeout)
        try:
            conn.request("POST", CHAT_COMPLETIONS_PATH, body=body, headers=headers)
            resp = conn.getresponse()
            raw = resp.read(MAX_RESPONSE_BYTES + 1)
            received = {k.lower(): v for k, v in resp.getheaders()}
            status = resp.status
        except (socket.timeout, TimeoutError):
            raise providers.TransportTimeout("local model server did not answer in time") from None
        finally:
            conn.close()
        if 300 <= status < 400:
            raise LocalGateRefused(f"refusing HTTP redirect ({status}) from local loopback endpoint")
        if len(raw) > MAX_RESPONSE_BYTES:
            return providers.TransportResponse(status, None, received)
        try:
            parsed: Any = json.loads(raw)
        except ValueError:
            parsed = raw[:2000].decode("utf-8", errors="replace")
        return providers.TransportResponse(status, parsed, received)
