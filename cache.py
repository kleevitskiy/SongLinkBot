"""Bounded in-memory TTL cache with one shared task per pending lookup."""

import asyncio
import time
from collections import OrderedDict


class AsyncTTLCache:
    def __init__(self, *, ttl=300, max_size=512, clock=time.monotonic):
        if ttl <= 0 or max_size < 1:
            raise ValueError("Cache TTL and size must be positive")
        self.ttl = ttl
        self.max_size = max_size
        self.clock = clock
        self.entries = OrderedDict()
        self.pending = {}

    async def get_or_create(self, key, fetch):
        cached = self.entries.get(key)
        if cached is not None:
            expires, value = cached
            if expires > self.clock():
                self.entries.move_to_end(key)
                return value
            del self.entries[key]
        task = self.pending.get(key)
        if task is None:
            task = asyncio.create_task(self._fetch(key, fetch))
            self.pending[key] = task
            # A caller may disconnect while the shared lookup is still running.
            task.add_done_callback(lambda completed: None if completed.cancelled() else completed.exception())
        return await asyncio.shield(task)

    async def _fetch(self, key, fetch):
        try:
            value = await fetch()
            self.entries[key] = (self.clock() + self.ttl, value)
            self.entries.move_to_end(key)
            while len(self.entries) > self.max_size:
                self.entries.popitem(last=False)
            return value
        finally:
            self.pending.pop(key, None)

    async def aclose(self):
        tasks = list(self.pending.values())
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.pending.clear()
        self.entries.clear()
