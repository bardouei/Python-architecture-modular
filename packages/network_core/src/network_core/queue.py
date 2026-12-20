import asyncio
import heapq
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from itertools import count


class RequestQueue:
    """Bounded admission. Larger priority first, FIFO for ties. One loop per queue."""

    def __init__(self, limit: int):
        if limit < 1:
            raise ValueError("Concurrency must be positive")
        self._free = limit
        self._sequence = count()
        self._waiting: list[tuple[int, int, asyncio.Future[None]]] = []

    def _release(self) -> None:
        while self._waiting:
            _, _, future = heapq.heappop(self._waiting)
            if not future.done():
                future.set_result(None)
                return
        self._free += 1

    @asynccontextmanager
    async def slot(self, priority: int = 0) -> AsyncIterator[None]:
        if self._free:
            self._free -= 1
        else:
            ticket = asyncio.get_running_loop().create_future()
            heapq.heappush(self._waiting, (-priority, next(self._sequence), ticket))
            try:
                await ticket
            except asyncio.CancelledError:
                if not ticket.cancelled():
                    self._release()
                raise
        try:
            yield
        finally:
            self._release()
