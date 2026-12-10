"""Process-local concurrency limits for a text task's API keys."""

import threading
import time
from dataclasses import dataclass, replace

from .tuzi import TuziTextGateway


@dataclass
class KeySlot:
    client: TuziTextGateway
    limit: int
    active: int = 0
    ready_at: float = 0


class TextKeyPool:
    def __init__(self, gateway_config, entries, cooldown=15):
        if not isinstance(entries, list) or not entries:
            raise ValueError("gateway.key_pool 必须为非空数组")
        self.slots = []
        names, keys = set(), set()
        for entry in entries:
            if not isinstance(entry, dict):
                raise ValueError("key_pool 每项必须为对象")
            name, env, limit = (entry.get(k) for k in ("name", "api_key_env", "concurrency"))
            if not all(isinstance(v, str) and v.strip() for v in (name, env)):
                raise ValueError("key_pool 需要 name 和 api_key_env")
            if type(limit) is not int or limit < 1:
                raise ValueError("key_pool.concurrency 必须为正整数")
            config = replace(gateway_config, api_key_env=env, api_key_value=None)
            key = config.api_key()
            if name in names or key in keys:
                raise ValueError("key_pool 不允许重复名称或密钥")
            names.add(name)
            keys.add(key)
            self.slots.append(KeySlot(TuziTextGateway(config), limit))
        self.capacity = sum(slot.limit for slot in self.slots)
        self.cooldown = cooldown
        self.changed = threading.Condition()

    def call(self, *, limiter, **kwargs):
        with self.changed:
            while True:
                now = time.monotonic()
                available = [slot for slot in self.slots if slot.active < slot.limit]
                ready = [slot for slot in available if slot.ready_at <= now]
                if ready:
                    slot = min(ready, key=lambda item: item.active / item.limit)
                    slot.active += 1
                    break
                self.changed.wait(min((slot.ready_at - now for slot in available), default=None))
        try:
            limiter.wait()
            return slot.client.call(**kwargs)
        except RuntimeError as exc:
            if str(exc).startswith("HTTP 429:"):
                with self.changed:
                    slot.ready_at = time.monotonic() + self.cooldown
            raise
        finally:
            with self.changed:
                slot.active -= 1
                self.changed.notify_all()
