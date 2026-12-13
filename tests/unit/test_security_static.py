"""Rules from the security requirements that are properties of the source code, checked on every push."""

import ast
import re
from pathlib import Path

import pytest

ROOT = Path(__file__).parents[2]
SOURCE_DIRS = ("api", "core", "rag", "db", "worker", "evals")


def python_files() -> list[Path]:
    return [p for d in SOURCE_DIRS for p in (ROOT / d).rglob("*.py") if "migrations" not in p.parts]


def test_nothing_imports_pickle_or_its_relatives() -> None:
    banned = {"pickle", "cPickle", "shelve", "marshal", "dill", "joblib"}
    offenders = []
    for path in python_files():
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
            names = (
                [a.name.split(".")[0] for a in node.names]
                if isinstance(node, ast.Import)
                else [(node.module or "").split(".")[0]]
                if isinstance(node, ast.ImportFrom)
                else []
            )
            if banned & set(names):
                offenders.append(f"{path.relative_to(ROOT)}: imports {sorted(banned & set(names))}")
    assert offenders == []


def test_numpy_files_are_never_loaded_with_pickle_enabled() -> None:
    for path in python_files():
        text = path.read_text(encoding="utf-8")
        assert "allow_pickle=True" not in text, path


# SQL text built from strings is how injection happens. Every query goes through SQLAlchemy constructs or
# text() with bound :parameters.
_FORMATTED_SQL = re.compile(r"""(?:text|execute|exec_driver_sql)\(\s*(?:f["']|["'][^"']*["']\s*(?:%|\.format\())""")


def test_sql_is_never_built_with_string_formatting() -> None:
    offenders = []
    for path in python_files():
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            if _FORMATTED_SQL.search(line):
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert offenders == []


def test_the_sql_rule_would_catch_a_violation() -> None:
    assert _FORMATTED_SQL.search('db.execute(text(f"select * from users where id = {user_id}"))')
    assert _FORMATTED_SQL.search('db.execute(text("select %s" % x))')
    assert not _FORMATTED_SQL.search('db.execute(text("select * from users where id = :id"), {"id": 1})')


def test_no_secret_looking_default_is_set_in_settings() -> None:
    """A real key must come from the environment: the settings class holds only empty defaults for them."""
    text = (ROOT / "api/config.py").read_text(encoding="utf-8")
    for name in ("secret_key", "totp_encryption_key", "anthropic_api_key", "azure_search_key", "azure_openai_key"):
        match = re.search(rf'^\s+{name}: str = "(.*)"', text, re.M)
        assert match is not None and match.group(1) == "", name


@pytest.mark.parametrize("module", ["api/routes", "api/streaming.py"])
def test_the_code_that_handles_text_never_logs_it(module: str) -> None:
    """Rule 5: question, answer and passage text never reach logs. A log call may name an error type or a count,
    never one of these variables."""
    target = ROOT / module
    files = list(target.rglob("*.py")) if target.is_dir() else [target]
    risky = re.compile(
        r"\blog(?:ger)?\.\w+\([^)]*\b(?:question|answer|text|passage|prompt|body\.question)\b(?!_)[^)]*\)"
    )
    offenders = []
    for path in files:
        for number, line in enumerate(path.read_text(encoding="utf-8").splitlines(), start=1):
            stripped = line.split("#")[0]
            if risky.search(stripped) and "error=%s" not in stripped and "%d" not in stripped:
                offenders.append(f"{path.relative_to(ROOT)}:{number}: {line.strip()}")
    assert offenders == []
