"""Verify reversible SQLite migrations and compile PostgreSQL DDL without a server."""

import json
import os
import sqlite3
import subprocess
import sys
import tempfile
from pathlib import Path


def main() -> None:
    root = Path(__file__).resolve().parents[1]
    tables = {
        "workspace_versions",
        "workspace_heads",
        "research_topics",
        "research_topic_items",
        "research_followups",
        "conversations",
        "conversation_messages",
        "conversation_turns",
        "conversation_events",
        "context_checkpoints",
        "context_manifests",
        "memory_items",
        "memory_links",
    }
    with tempfile.TemporaryDirectory(prefix="openthesis-migration-") as directory:
        database = Path(directory) / "migration.db"
        environment = {**os.environ, "OPENTHESIS_DATABASE_URL": f"sqlite+aiosqlite:///{database}"}
        for command in (("upgrade", "head"), ("downgrade", "0001"), ("upgrade", "head")):
            subprocess.run(
                [sys.executable, "-m", "alembic", "-c", str(root / "alembic.ini"), *command],
                cwd=directory,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
            )
            with sqlite3.connect(database) as connection:
                actual = {
                    row[0]
                    for row in connection.execute(
                        "SELECT name FROM sqlite_master WHERE type='table'"
                    )
                }
                assert tables <= actual if command[0] == "upgrade" else not tables & actual
                assert connection.execute("PRAGMA foreign_key_check").fetchall() == []
                assert connection.execute("SELECT version_num FROM alembic_version").fetchone()[
                    0
                ] == ("0003" if command[0] == "upgrade" else "0001")
        environment["OPENTHESIS_DATABASE_URL"] = (
            "postgresql+asyncpg://migration:placeholder@127.0.0.1/migration"
        )
        compiled = subprocess.run(
            [
                sys.executable,
                "-m",
                "alembic",
                "-c",
                str(root / "alembic.ini"),
                "upgrade",
                "head",
                "--sql",
            ],
            cwd=directory,
            env=environment,
            capture_output=True,
            text=True,
            check=True,
        )
        for table in tables:
            assert f"CREATE TABLE {table}" in compiled.stdout
            assert f'ALTER TABLE "{table}" ENABLE ROW LEVEL SECURITY' in compiled.stdout
        assert "DEFERRABLE INITIALLY DEFERRED" in compiled.stdout
    print(
        json.dumps(
            {
                "sqlite_upgrade_downgrade_upgrade": "passed",
                "sqlite_foreign_keys": "passed",
                "postgresql_offline_ddl": "passed",
                "postgresql_live": "not_run",
            },
            indent=2,
        )
    )


if __name__ == "__main__":
    main()
