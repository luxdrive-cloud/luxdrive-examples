"""Per-job log fan-out for the SSE endpoint.

Lines are appended to the job's `stdout.log` as they arrive and simultaneously
pushed to any live subscribers. A subscriber that cannot keep up loses the
oldest lines rather than stalling the job - a slow HTTP client must never apply
back-pressure to a Blender process.
"""

from __future__ import annotations

import asyncio
from collections import defaultdict
from typing import Any


class LogBus:
    def __init__(self, queue_size: int = 2048):
        self._subs: dict[str, set[asyncio.Queue]] = defaultdict(set)
        self._queue_size = queue_size
        self._dropped: dict[str, int] = defaultdict(int)

    def subscribe(self, job_id: str) -> asyncio.Queue:
        queue: asyncio.Queue = asyncio.Queue(maxsize=self._queue_size)
        self._subs[job_id].add(queue)
        return queue

    def unsubscribe(self, job_id: str, queue: asyncio.Queue) -> None:
        subs = self._subs.get(job_id)
        if not subs:
            return
        subs.discard(queue)
        if not subs:
            self._subs.pop(job_id, None)
            self._dropped.pop(job_id, None)

    def publish(self, job_id: str, event: dict[str, Any]) -> None:
        for queue in list(self._subs.get(job_id, ())):
            try:
                queue.put_nowait(event)
            except asyncio.QueueFull:
                self._dropped[job_id] += 1
                try:
                    queue.get_nowait()  # drop the oldest, keep the newest
                    queue.put_nowait(event)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    def close(self, job_id: str) -> None:
        """Tell every subscriber the job is over."""
        self.publish(job_id, {"type": "end"})

    def dropped(self, job_id: str) -> int:
        return self._dropped.get(job_id, 0)

    def subscriber_count(self, job_id: str) -> int:
        return len(self._subs.get(job_id, ()))
