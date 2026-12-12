"""Azure Service Bus on top of the Postgres job table.

The job row stays the source of truth: its state, progress and retries are what the Documents page shows, and
`claim` still takes rows with SELECT ... FOR UPDATE SKIP LOCKED, so a job is never handed to two workers.

Service Bus adds two things. One message per new job wakes an idle worker straight away instead of after the
next poll, and the queue length is what Azure Container Apps scales the worker on. The message is sent after
the upload's transaction commits and is best effort: if it is lost, the job is still found by the next poll.
"""

import logging
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any

from sqlalchemy import event
from sqlalchemy.orm import Session, sessionmaker

from db.queue import PostgresJobQueue

log = logging.getLogger("retriv.queue")


class ServiceBusJobQueue(PostgresJobQueue):
    def __init__(
        self,
        sessions: sessionmaker[Session],
        queue_name: str,
        *,
        namespace: str = "",
        connection_string: str = "",
        credential: Any = None,
        client: Any = None,
        clock: Callable[[], datetime] = lambda: datetime.now(UTC),
    ):
        super().__init__(sessions, clock)
        if client is None:
            from azure.servicebus import ServiceBusClient

            if connection_string:
                client = ServiceBusClient.from_connection_string(connection_string)
            elif namespace:
                if credential is None:
                    from azure.identity import DefaultAzureCredential

                    credential = DefaultAzureCredential()
                client = ServiceBusClient(namespace, credential)
            else:
                raise RuntimeError("Set SERVICEBUS_NAMESPACE (or SERVICEBUS_CONNECTION_STRING for a local emulator)")
        self._client, self._queue_name = client, queue_name

    def enqueue(self, db: Session, document_version_id: uuid.UUID) -> uuid.UUID:
        job_id = super().enqueue(db, document_version_id)
        # Only announce the job once it exists for everyone, that is after the caller's commit.
        event.listen(db, "after_commit", lambda _session: self._announce(job_id), once=True)
        return job_id

    def _announce(self, job_id: uuid.UUID) -> None:
        from azure.servicebus import ServiceBusMessage

        try:
            with self._client.get_queue_sender(self._queue_name) as sender:
                sender.send_messages(ServiceBusMessage(str(job_id)))
        except Exception as e:  # noqa: BLE001 - a lost wake-up only delays the job until the next poll
            log.warning("job_announce_failed error=%s", type(e).__name__)

    def wait(self, seconds: float) -> None:
        """Wait for a wake-up message, at most `seconds`. Messages are only a signal, so they are completed at once."""
        try:
            with self._client.get_queue_receiver(self._queue_name, max_wait_time=max(1, int(seconds))) as receiver:
                for message in receiver.receive_messages(max_message_count=20, max_wait_time=max(1, int(seconds))):
                    receiver.complete_message(message)
                    return  # one signal is enough: the worker claims jobs until none are due
        except Exception as e:  # noqa: BLE001 - fall back to plain polling when Service Bus is unreachable
            log.warning("job_wait_failed error=%s", type(e).__name__)
            super().wait(seconds)
