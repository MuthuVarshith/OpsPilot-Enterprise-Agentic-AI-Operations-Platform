from __future__ import annotations

import json
import uuid
from collections.abc import AsyncIterator
from typing import Any

from redis.asyncio import Redis
from redis.exceptions import RedisError
from sqlalchemy import select

from app.core.redaction import redact
from app.database.session import Database
from app.models import WorkflowEvent
from app.observability.logging import get_logger

log = get_logger(__name__)


def serialize(event: WorkflowEvent) -> dict[str, Any]:
    return {
        "seq": event.seq,
        "workflow_id": str(event.workflow_id),
        "type": event.type,
        "agent": event.agent,
        "payload": event.payload,
        "created_at": event.created_at.isoformat(),
    }


class EventBus:
    """PostgreSQL holds the events, Redis only announces them. A client that missed some reads them back by number."""

    def __init__(self, db: Database, redis: Redis) -> None:
        self._db, self._redis = db, redis

    @staticmethod
    def _channel(workflow_id: uuid.UUID) -> str:
        return f"workflow:{workflow_id}"

    async def emit(
        self, workflow_id: uuid.UUID, type_: str, agent: str | None = None, **payload: Any
    ) -> None:
        async with self._db.session() as s:
            event = WorkflowEvent(workflow_id=workflow_id, type=type_, agent=agent, payload=redact(payload))
            s.add(event)
            await s.flush()
            data = serialize(event)
        try:
            await self._redis.publish(self._channel(workflow_id), json.dumps(data))
        except RedisError as exc:  # the event is saved, a live viewer sees it on the next poll or reconnect
            log.warning("event_publish_failed", error=str(exc))

    async def history(
        self, workflow_id: uuid.UUID, after: int = 0, limit: int = 1000
    ) -> list[dict[str, Any]]:
        async with self._db.session() as s:
            rows = await s.scalars(
                select(WorkflowEvent)
                .where(WorkflowEvent.workflow_id == workflow_id, WorkflowEvent.seq > after)
                .order_by(WorkflowEvent.seq)
                .limit(limit)
            )
            return [serialize(r) for r in rows]

    async def stream(self, workflow_id: uuid.UUID, after: int = 0) -> AsyncIterator[dict[str, Any] | None]:
        """Saved events, then live ones. Yields None when idle. Subscribes first, so nothing falls in between."""
        async with self._redis.pubsub() as pubsub:
            await pubsub.subscribe(self._channel(workflow_id))
            sent: set[int] = set()
            newest = after
            while True:
                # Sequence numbers are assigned before commit, so with parallel agents a lower number can appear
                # late. Reading back a little and skipping what was sent delivers those too.
                for event in await self.history(workflow_id, max(after, newest - 100)):
                    if event["seq"] not in sent:
                        sent.add(event["seq"])
                        newest = max(newest, event["seq"])
                        yield event
                if await pubsub.get_message(ignore_subscribe_messages=True, timeout=15) is None:
                    yield None
