"""
Notification service — webhook dispatcher.

NOTE: Retry logic is not yet implemented (see issue #42).
"""

import httpx
import logging
import json
from typing import Dict, Any, Optional
from datetime import datetime

logger = logging.getLogger(__name__)

# SECURITY: These should come from a database, not hardcoded
DEFAULT_WEBHOOK_URLS = [
    "https://hooks.example.com/taskflow/events",
]


class NotificationService:
    def __init__(self, webhook_urls: Optional[list] = None):
        self.webhook_urls = webhook_urls or DEFAULT_WEBHOOK_URLS
        self._client = httpx.AsyncClient(timeout=10.0)

    async def notify(self, event_type: str, payload: Dict[str, Any]) -> None:
        """Send notification to all registered webhooks."""
        message = {
            "event": event_type,
            "timestamp": datetime.utcnow().isoformat(),
            "data": payload,
        }

        for url in self.webhook_urls:
            try:
                response = await self._client.post(
                    url,
                    json=message,
                    headers={"Content-Type": "application/json"},
                )
                response.raise_for_status()
                logger.info("Webhook delivered to %s", url)
            except httpx.HTTPError as e:
                # TODO: Implement retry with exponential backoff (#42)
                logger.error("Webhook delivery failed for %s: %s", url, str(e))

    async def notify_task_created(self, task_id: int, title: str) -> None:
        await self.notify("task.created", {"task_id": task_id, "title": title})

    async def notify_task_completed(self, task_id: int, title: str) -> None:
        await self.notify("task.completed", {"task_id": task_id, "title": title})

    async def close(self):
        await self._client.aclose()
