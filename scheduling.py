"""Track inline-query age on arrival without discarding ordinary messages."""

import asyncio
import time
from collections import OrderedDict


class UpdateQueue(asyncio.Queue):
    def __init__(self, *, max_inline_age=10.0, max_users=1024, clock=time.monotonic):
        super().__init__()
        self.max_inline_age = max_inline_age
        self.max_users = max_users
        self.clock = clock
        self.latest_inline = OrderedDict()

    def put_nowait(self, update):
        super().put_nowait(update)
        inline = getattr(update, "inline_query", None)
        if inline is not None:
            self.latest_inline[inline.from_user.id] = (inline.id, self.clock())
            self.latest_inline.move_to_end(inline.from_user.id)
            while len(self.latest_inline) > self.max_users:
                self.latest_inline.popitem(last=False)

    def remaining(self, inline):
        latest = self.latest_inline.get(inline.from_user.id)
        if latest is None or latest[0] != inline.id:
            return 0.0
        return max(0.0, self.max_inline_age - (self.clock() - latest[1]))
