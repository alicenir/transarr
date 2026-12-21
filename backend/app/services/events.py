"""In-process pub/sub for live UI updates (pushed to browsers over /api/ws) and a log ring buffer.

Event types:
  request.progress  {id, status, progress, done_lines, total_lines, flagged_lines, error}
  request.line      {request_id, position, source, target, status, service_name, flag_reason}
  request.created   {id, ...}            request.deleted {id}
  active.count      {count}
  task.state        {name, status, message, last_run_at}
  library.changed   {kind}
  log               {time, level, source, message}
"""
from __future__ import annotations

import asyncio
import logging
from collections import deque
from datetime import datetime, timezone
from typing import Any

from ..config import redact


class EventBus:
    def __init__(self, max_queue: int = 1000):
        self._subscribers: set[asyncio.Queue] = set()
        self._max_queue = max_queue

    def subscribe(self) -> asyncio.Queue:
        q: asyncio.Queue = asyncio.Queue(maxsize=self._max_queue)
        self._subscribers.add(q)
        return q

    def unsubscribe(self, q: asyncio.Queue) -> None:
        self._subscribers.discard(q)

    def publish(self, type_: str, data: dict[str, Any]) -> None:
        msg = {"type": type_, "data": data}
        for q in list(self._subscribers):
            try:
                q.put_nowait(msg)
            except asyncio.QueueFull:
                # slow client: drop the oldest event rather than block the pipeline
                try:
                    q.get_nowait()
                    q.put_nowait(msg)
                except (asyncio.QueueEmpty, asyncio.QueueFull):
                    pass

    @property
    def subscriber_count(self) -> int:
        return len(self._subscribers)


bus = EventBus()


class LogBuffer(logging.Handler):
    """Keeps the last N log records and forwards new ones to the event bus."""

    def __init__(self, capacity: int = 1000, event_bus: EventBus | None = None):
        super().__init__(level=logging.INFO)
        self.records: deque[dict] = deque(maxlen=capacity)
        self.bus = event_bus or bus

    def emit(self, record: logging.LogRecord) -> None:
        try:
            msg = record.getMessage()
            if record.exc_info:
                msg += "\n" + logging.Formatter().formatException(record.exc_info)
            entry = {
                "time": datetime.fromtimestamp(record.created, timezone.utc).isoformat(),
                "level": record.levelname,
                "source": record.name,
                "message": redact(msg),  # shown in the UI, tracebacks included
            }
            self.records.append(entry)
            try:
                asyncio.get_running_loop()
                self.bus.publish("log", entry)
            except RuntimeError:
                pass  # no loop (e.g. during import): buffered only
        except Exception:  # pragma: no cover
            self.handleError(record)


log_buffer = LogBuffer()
