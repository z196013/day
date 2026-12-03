"""Forward-only SQLite changes shared by all research-state entry points."""

import hashlib
import sqlite3
from contextlib import closing
from pathlib import Path


MIGRATIONS = ("001_pr4_state.sql", "002_governance.sql")
DIRECTORY = Path(__file__).resolve().parent.parent / "resources" / "migrations"


def statements(sql: str):
    pending = ""
    for line in sql.splitlines(keepends=True):
        pending += line
        if sqlite3.complete_statement(pending):
            yield pending
            pending = ""
    if pending.strip():
        raise ValueError("Incomplete research migration")


def check_structure(conn: sqlite3.Connection, migrations: list[tuple[str, str]]) -> None:
    """Verify the live contract; optional non-unique indexes do not change write semantics."""
    with closing(sqlite3.connect(":memory:")) as reference:
        for _, sql in migrations:
            reference.executescript(sql)
        for (table,) in reference.execute("SELECT name FROM sqlite_schema WHERE type='table'"):
            for query in ("SELECT * FROM pragma_table_info(?)",
                          "SELECT * FROM pragma_foreign_key_list(?)"):
                expected = reference.execute(query, (table,)).fetchall()
                actual = [tuple(row) for row in conn.execute(query, (table,))]
                if actual != expected:
                    raise ValueError(f"Incompatible research table structure in {table}")
            names = "SELECT name, [unique], origin, partial FROM pragma_index_list(?)"
            expected_indexes = set(reference.execute(names, (table,)))
            actual_indexes = {tuple(row) for row in conn.execute(names, (table,))}
            if expected_indexes - actual_indexes or any(row[1] for row in actual_indexes - expected_indexes):
                raise ValueError(f"Incompatible research indexes in {table}")
            for name, *_ in expected_indexes:
                columns = "SELECT * FROM pragma_index_xinfo(?) ORDER BY seqno"
                if reference.execute(columns, (name,)).fetchall() != [tuple(r) for r in conn.execute(columns, (name,))]:
                    raise ValueError(f"Incompatible research index columns in {table}")
            triggers = "SELECT name,sql FROM sqlite_schema WHERE type='trigger' AND tbl_name=? ORDER BY name"
            if reference.execute(triggers, (table,)).fetchall() != [tuple(r) for r in conn.execute(triggers, (table,))]:
                raise ValueError(f"Incompatible research triggers in {table}")


def migrate(conn: sqlite3.Connection) -> None:
    """Check contiguous history and apply pending scripts under one exclusive writer reservation."""
    scripts = [(name, (DIRECTORY / name).read_text(encoding="utf-8")) for name in MIGRATIONS]
    with conn:
        conn.execute("BEGIN IMMEDIATE")
        tables = {row[0] for row in conn.execute("SELECT name FROM sqlite_schema WHERE type='table'")}
        if tables and "research_projects" not in tables:
            raise ValueError("The target is not a research-state database")
        conn.execute("""CREATE TABLE IF NOT EXISTS research_migrations (
            version INTEGER PRIMARY KEY, name TEXT NOT NULL, sha256 TEXT NOT NULL)""")
        history = [tuple(row) for row in conn.execute("SELECT version,name,sha256 FROM research_migrations ORDER BY version")]
        expected = [(n, name, hashlib.sha256(sql.encode()).hexdigest()) for n, (name, sql) in enumerate(scripts, 1)]
        if history != expected[:len(history)]:
            raise ValueError("Unsupported or altered research migration history; restore a compatible release")
        for (_, sql), record in zip(scripts[len(history):], expected[len(history):]):
            for statement in statements(sql):
                conn.execute(statement)
            conn.execute("INSERT INTO research_migrations VALUES (?,?,?)", record)
        check_structure(conn, scripts)
        if len(history) < len(scripts):
            if conn.execute("PRAGMA foreign_key_check").fetchone():
                raise ValueError("Research migration rejected inconsistent historical references")
