"""Service Bus is a wake-up signal on top of the Postgres job table; the table stays the source of truth."""

from collections.abc import Iterator
from types import SimpleNamespace
from typing import Any

import pytest

from db.models import IngestionJob
from db.queue_servicebus import ServiceBusJobQueue
from tests.api.conftest import World


class FakeBus:
    """Just enough of ServiceBusClient: a list of sent messages and a list of messages waiting to be received."""

    def __init__(self) -> None:
        self.sent: list[str] = []
        self.waiting: list[SimpleNamespace] = []
        self.completed: list[SimpleNamespace] = []
        self.fail_send = False
        self.fail_receive = False
        self.waited: list[int] = []

    def get_queue_sender(self, name: str) -> Any:
        bus = self

        class Sender:
            def __enter__(self) -> "Sender":
                return self

            def __exit__(self, *a: object) -> None:
                return None

            def send_messages(self, message: Any) -> None:
                if bus.fail_send:
                    raise ConnectionError("bus down")
                bus.sent.append(str(message))

        return Sender()

    def get_queue_receiver(self, name: str, max_wait_time: int = 0) -> Any:
        bus = self
        bus.waited.append(max_wait_time)

        class Receiver:
            def __enter__(self) -> "Receiver":
                return self

            def __exit__(self, *a: object) -> None:
                return None

            def receive_messages(self, max_message_count: int, max_wait_time: int) -> Iterator[SimpleNamespace]:
                if bus.fail_receive:
                    raise ConnectionError("bus down")
                yield from bus.waiting

            def complete_message(self, m: SimpleNamespace) -> None:
                bus.completed.append(m)

        return Receiver()


@pytest.fixture
def bus_world(world: World) -> tuple[World, FakeBus, ServiceBusJobQueue]:
    bus = FakeBus()
    queue = ServiceBusJobQueue(world.app.state.sessionmaker, "ingest", client=bus, clock=world.clock)
    return world, bus, queue


def make_version(world: World) -> Any:
    doc = world.add_document(world.add_collection("c"), "d.pdf")
    from sqlalchemy import select

    from db.models import Document

    with world.db() as db:
        return db.scalars(select(Document).where(Document.id == doc)).one().current_version_id


def test_a_job_is_announced_only_after_the_transaction_commits(
    bus_world: tuple[World, FakeBus, ServiceBusJobQueue],
) -> None:
    world, bus, queue = bus_world
    version = make_version(world)
    with world.db() as db:
        job_id = queue.enqueue(db, version)
        assert bus.sent == []  # not yet: the row is not visible to other processes
        db.commit()
    assert bus.sent == [str(job_id)]


def test_a_rolled_back_upload_announces_nothing(bus_world: tuple[World, FakeBus, ServiceBusJobQueue]) -> None:
    world, bus, queue = bus_world
    version = make_version(world)
    with world.db() as db:
        queue.enqueue(db, version)
        db.rollback()
    assert bus.sent == []


def test_a_lost_announcement_does_not_lose_the_job(bus_world: tuple[World, FakeBus, ServiceBusJobQueue]) -> None:
    world, bus, queue = bus_world
    bus.fail_send = True
    version = make_version(world)
    with world.db() as db:
        job_id = queue.enqueue(db, version)
        db.commit()
    claimed = queue.claim()  # the table is still the source of truth
    assert claimed is not None and claimed.id == job_id
    with world.db() as db:
        assert db.get(IngestionJob, job_id).state == "processing"


def test_waiting_ends_at_the_first_signal_and_completes_it(
    bus_world: tuple[World, FakeBus, ServiceBusJobQueue],
) -> None:
    _, bus, queue = bus_world
    bus.waiting = [SimpleNamespace(name="one"), SimpleNamespace(name="two")]
    queue.wait(7)
    assert len(bus.completed) == 1 and bus.waited == [7]


def test_waiting_falls_back_to_a_plain_sleep_when_the_bus_is_unreachable(
    bus_world: tuple[World, FakeBus, ServiceBusJobQueue], monkeypatch: pytest.MonkeyPatch
) -> None:
    _, bus, queue = bus_world
    bus.fail_receive = True
    slept: list[float] = []
    monkeypatch.setattr("db.queue.time.sleep", slept.append)
    queue.wait(3)
    assert slept == [3]


def test_it_needs_a_namespace_or_a_connection_string(world: World) -> None:
    with pytest.raises(RuntimeError, match="SERVICEBUS_NAMESPACE"):
        ServiceBusJobQueue(world.app.state.sessionmaker, "ingest")
