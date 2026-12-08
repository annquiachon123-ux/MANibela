"""Per-session event history with a cooldown, so alerts don't spam the list."""

import time

MAX_EVENTS = 8
EVENT_COOLDOWN = 5.0  # seconds before the same event can be logged again


class EventLog:

    def __init__(self, max_events: int = MAX_EVENTS, cooldown: float = EVENT_COOLDOWN):
        self.max_events = max_events
        self.cooldown = cooldown
        self._events = []
        self._last_times = {}

    def add(self, name: str, now: float | None = None) -> bool:
        """Log an event. Returns False if it was skipped by the cooldown."""

        now = time.time() if now is None else now

        last = self._last_times.get(name)
        if last is not None and now - last < self.cooldown:
            return False

        self._last_times[name] = now

        # Epoch milliseconds: the browser formats it in the visitor's own timezone.
        self._events.insert(0, {"ts": int(time.time() * 1000), "event": name})
        del self._events[self.max_events:]

        return True

    def to_list(self) -> list:
        return list(self._events)
