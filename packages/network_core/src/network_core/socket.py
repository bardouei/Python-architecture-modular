from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection


@asynccontextmanager
async def websocket(
    url: str,
    *,
    headers: Mapping[str, str] | None = None,
    open_timeout: float = 10,
    max_size: int = 1048576,
) -> AsyncIterator["ClientConnection"]:
    """One explicit connection. No automatic replay after a disconnect."""
    from websockets.asyncio.client import connect

    async with connect(
        url, proxy=None, additional_headers=headers, open_timeout=open_timeout, max_size=max_size
    ) as socket:
        yield socket
