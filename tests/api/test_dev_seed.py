from pathlib import Path

import pytest
from sqlalchemy import select

from api.config import Settings
from api.dev_seed import run
from core.files import LocalFileStore
from db.models import Collection, Document, IngestionJob, User
from tests import files
from tests.api.conftest import PASSWORD, World


def seed(world: World, tmp_path: Path, paths: list[Path], **kw: object) -> list[str]:
    settings = Settings(
        database_url=world.settings.database_url, app_env="test", argon2_memory_kib=1024, argon2_time_cost=1,
        file_store_dir=str(tmp_path / "store"), **kw,
    )  # fmt: skip
    return run(
        settings, email="Dev@Example.com", name="Dev Admin", password=PASSWORD, collection="Handbook", files=paths
    )


def test_it_creates_an_admin_a_collection_and_queued_documents_the_worker_can_index(
    world: World, tmp_path: Path
) -> None:
    pdf, md = tmp_path / "guide.pdf", tmp_path / "notes.md"
    pdf.write_bytes(files.pdf_bytes())
    md.write_bytes(files.markdown_bytes())
    out = seed(world, tmp_path, [pdf, md])
    assert out[0] == "created admin dev@example.com" and "queued guide.pdf" in out and "queued notes.md" in out
    with world.db() as db:
        admin = db.scalars(select(User)).one()
        assert admin.role == "admin" and not admin.must_change_password
        assert db.scalars(select(Collection)).one().name == "Handbook"
        assert db.query(Document).count() == 2 and db.query(IngestionJob).count() == 2

    # the worker, pointed at the same store, turns them into searchable passages
    world.store = LocalFileStore(tmp_path / "store")
    world.clock.advance(days=400)  # the script stamps jobs with the real time; the test clock starts in January
    assert world.work() == 2
    with world.db() as db:
        assert {d.status for d in db.scalars(select(Document))} == {"ready"}


def test_running_it_again_changes_nothing_and_bad_files_are_skipped(world: World, tmp_path: Path) -> None:
    good, junk = tmp_path / "a.txt", tmp_path / "junk.bin"
    good.write_bytes(files.text_bytes())
    junk.write_bytes(bytes(range(256)) * 8)
    seed(world, tmp_path, [good, junk])
    again = seed(world, tmp_path, [good, junk])
    assert again[0].endswith("already exists (password unchanged)")
    assert "skipped a.txt: already in the collection" in again and any(
        line.startswith("skipped junk.bin") for line in again
    )
    with world.db() as db:
        assert db.query(User).count() == 1 and db.query(Collection).count() == 1 and db.query(Document).count() == 1


def test_it_refuses_to_run_in_production(world: World, tmp_path: Path) -> None:
    settings = Settings(app_env="production", database_url=world.settings.database_url)
    with pytest.raises(SystemExit, match="production"):
        run(settings, email="a@b.co", name="A", password=PASSWORD, collection="C", files=[])
    with world.db() as db:
        assert db.query(User).count() == 0
