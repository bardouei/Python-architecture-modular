import asyncio
import time
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping, Sequence
from contextlib import asynccontextmanager, nullcontext
from email.utils import parsedate_to_datetime
from http.cookiejar import CookieJar, DefaultCookiePolicy
from pathlib import Path
from types import MappingProxyType
from uuid import uuid4

import anyio
import httpx
from base_core import ConfigurationError
from base_core.observability import trace

from .cache import NetworkCache
from .models import NetworkError, NetworkRequest, NetworkResponse, TokenProvider
from .queue import RequestQueue
from .resilience import CircuitBreaker, ConnectionPool, RateLimiter

_UPLOAD_LIMIT = 20 * 1024 * 1024
_TRANSIENT = {429, 502, 503, 504}


def _retry_after(response: httpx.Response) -> float | None:
    raw = response.headers.get("retry-after")
    if raw is None:
        return None
    try:
        if raw.isdecimal():
            return float(raw)
        return max(0, parsedate_to_datetime(raw).timestamp() - time.time())
    except (ValueError, TypeError, OverflowError):
        return None


def _check(response: httpx.Response) -> None:
    if not response.is_success:
        raise NetworkError(
            f"HTTP {response.status_code}",
            status_code=response.status_code,
            retry_after=_retry_after(response),
        )


class HTTPClient:
    """One trusted origin per client. Cookies and redirects are disabled by default."""

    def __init__(
        self,
        base_url: str,
        *,
        timeout: float = 15,
        max_concurrent: int = 6,
        retries: int = 1,
        rate_limiter: RateLimiter | None = None,
        circuit: CircuitBreaker | None = None,
        pool: ConnectionPool | None = None,
        propagate_trace: bool = False,
        tokens: TokenProvider | None = None,
        cache: NetworkCache | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        on_request: Callable[[httpx.Request], Awaitable[None]] | None = None,
        on_response: Callable[[httpx.Response], Awaitable[None]] | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
    ):
        self._base = httpx.URL(base_url)
        if (
            self._base.scheme not in {"http", "https"}
            or not self._base.host
            or self._base.userinfo
            or self._base.query
            or self._base.fragment
            or timeout <= 0
            or retries < 0
        ):
            raise ConfigurationError("Invalid HTTP client configuration")
        self._rate_limiter = rate_limiter
        self._circuit = circuit
        self._propagate = propagate_trace
        self._client = httpx.AsyncClient(
            limits=(pool or ConnectionPool()).limits(),
            timeout=timeout,
            transport=transport,
            follow_redirects=False,
            trust_env=False,
            cookies=CookieJar(policy=DefaultCookiePolicy(allowed_domains=[])),
        )
        self._queue = RequestQueue(max_concurrent)
        self._tokens = tokens
        self._refresh = asyncio.Lock()
        self._cache = cache
        self._retries = retries
        self._sleep = sleep
        self._on_request = on_request
        self._on_response = on_response

    async def __aenter__(self) -> "HTTPClient":
        return self

    async def __aexit__(self, *exc: object) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        await self._client.aclose()

    def _check_origin(self, url: httpx.URL) -> None:
        if url.userinfo or (url.scheme, url.host, url.port) != (
            self._base.scheme,
            self._base.host,
            self._base.port,
        ):
            raise NetworkError("Cross-origin requests are not allowed")

    async def _build(self, spec: NetworkRequest) -> tuple[httpx.Request, str | None]:
        relative = httpx.URL(spec.path)
        if relative.scheme or relative.host or spec.path.startswith("//") or "\\" in spec.path:
            raise NetworkError("Expected a relative HTTP path")
        url = self._base.join(relative)
        self._check_origin(url)
        if spec.query:
            url = url.copy_merge_params(spec.query)
        request = self._client.build_request(
            spec.method, url, content=spec.content, headers=spec.headers
        )
        if spec.timeout is not None:
            if spec.timeout <= 0:
                raise NetworkError("Invalid timeout")
            request.extensions["timeout"] = httpx.Timeout(spec.timeout).as_dict()
        if self._on_request:
            await self._on_request(request)
            self._check_origin(request.url)
            if request.method != spec.method.upper():
                raise NetworkError("An interceptor cannot change the request method")
        token = None
        if self._tokens:
            token = await self._tokens.token()
            request.headers["authorization"] = "Bearer " + token
        return request, token

    @asynccontextmanager
    async def _open(self, request: httpx.Request, priority: int) -> AsyncIterator[httpx.Response]:
        try:
            async with self._queue.slot(priority):
                if self._rate_limiter:
                    await self._rate_limiter.acquire()
                with (
                    self._circuit.attempt() if self._circuit else nullcontext(),
                    trace("http.client") as span,
                ):
                    if self._propagate:
                        request.headers["traceparent"] = span.traceparent
                    response = await self._client.send(request, stream=True)
                    try:
                        if self._on_response:
                            await self._on_response(response)
                        yield response
                    finally:
                        await response.aclose()
        except httpx.TransportError as error:
            raise NetworkError("HTTP transport failed") from error

    async def send(self, request: NetworkRequest, *, priority: int = 0) -> NetworkResponse:
        safe = request.method.upper() in {"GET", "HEAD"} and request.content is None
        refreshed = False
        attempt = 0
        while True:
            built, token = await self._build(request)
            key = NetworkCache.key(built) if safe and self._cache and request.cache_public else None
            if self._cache and key is not None:
                cached = self._cache.get(key)
                if cached is not None:
                    return cached
            try:
                async with self._open(built, priority) as raw:
                    _check(raw)
                    result = NetworkResponse(
                        raw.status_code, await raw.aread(), MappingProxyType(dict(raw.headers))
                    )
                    if self._cache and key is not None:
                        self._cache.store(key, result)
                    return result
            except NetworkError as error:
                if not safe:
                    raise
                if error.status_code == 401 and self._tokens and not refreshed:
                    async with self._refresh:
                        if await self._tokens.token() == token:
                            await self._tokens.refresh()
                    refreshed = True
                    continue
                transient = error.status_code in _TRANSIENT or isinstance(
                    error.__cause__, (httpx.TimeoutException, httpx.NetworkError)
                )
                if not transient or attempt >= self._retries:
                    raise
                delay = (
                    error.retry_after
                    if error.retry_after is not None
                    else 0.25 * 2 ** min(attempt, 6)
                )
                if delay > 30:
                    raise
                attempt += 1
                await self._sleep(delay)

    async def send_multiple(self, requests: Sequence[NetworkRequest]) -> list[NetworkResponse]:
        async with asyncio.TaskGroup() as group:
            tasks = [group.create_task(self.send(request)) for request in requests]
        return [task.result() for task in tasks]

    async def download(
        self, path: str, destination: Path, *, headers: Mapping[str, str] | None = None
    ) -> Path:
        request, _ = await self._build(NetworkRequest(path, headers=headers or {}))
        temp = anyio.Path(destination.with_name(f".{uuid4().hex}.part"))
        try:
            async with self._open(request, 0) as response:
                _check(response)
                await temp.parent.mkdir(parents=True, exist_ok=True)
                async with await anyio.open_file(temp, "xb") as file:
                    async for chunk in response.aiter_bytes():
                        await file.write(chunk)
            await temp.replace(destination)
            return destination
        finally:
            await temp.unlink(missing_ok=True)

    async def upload(
        self,
        path: str,
        file: Path,
        *,
        mime_type: str = "application/octet-stream",
        fields: Mapping[str, str] | None = None,
        part: str = "file",
    ) -> NetworkResponse:
        async with await anyio.open_file(file, "rb") as source:
            data = await source.read(_UPLOAD_LIMIT + 1)
        if len(data) > _UPLOAD_LIMIT:
            raise NetworkError("Upload exceeds 20 MiB")
        if fields is not None:
            prepared = httpx.Request(
                "POST", self._base, files={part: (file.name, data, mime_type)}, data=dict(fields)
            )
            data = prepared.read()
            mime_type = prepared.headers["content-type"]
            if len(data) > _UPLOAD_LIMIT:
                raise NetworkError("Multipart body exceeds 20 MiB")
        return await self.send(
            NetworkRequest(path, "POST", headers={"content-type": mime_type}, content=data)
        )
