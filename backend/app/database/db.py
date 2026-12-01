"""SQLite database initialization and connection management."""

from __future__ import annotations

import sqlite3
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

from app.core.config import get_settings

SCHEMA_SQL = """
CREATE TABLE IF NOT EXISTS user_requests (
    request_id TEXT PRIMARY KEY,
    raw_request TEXT NOT NULL,
    analysis_json TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS system_scans (
    scan_id TEXT PRIMARY KEY,
    scanned_at TEXT NOT NULL,
    os_name TEXT NOT NULL,
    scan_json TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS installation_plans (
    plan_id TEXT PRIMARY KEY,
    request_id TEXT,
    scan_id TEXT NOT NULL,
    status TEXT NOT NULL,
    summary TEXT NOT NULL,
    plan_checksum TEXT NOT NULL,
    plan_json TEXT NOT NULL,
    created_at TEXT NOT NULL,
    expires_at TEXT NOT NULL,
    approved_at TEXT,
    approved_by TEXT,
    rejected_at TEXT,
    rejection_reason TEXT,
    FOREIGN KEY (request_id) REFERENCES user_requests(request_id),
    FOREIGN KEY (scan_id) REFERENCES system_scans(scan_id)
);

CREATE TABLE IF NOT EXISTS installation_jobs (
    job_id TEXT PRIMARY KEY,
    plan_id TEXT NOT NULL,
    status TEXT NOT NULL,
    progress_percent INTEGER NOT NULL DEFAULT 0,
    current_step TEXT NOT NULL DEFAULT 'Queued',
    started_at TEXT,
    completed_at TEXT,
    logs_json TEXT NOT NULL DEFAULT '[]',
    error_summary TEXT,
    troubleshooting_json TEXT NOT NULL DEFAULT '[]',
    final_report TEXT,
    FOREIGN KEY (plan_id) REFERENCES installation_plans(plan_id)
);

CREATE TABLE IF NOT EXISTS software_history (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    plan_id TEXT NOT NULL,
    catalog_id TEXT NOT NULL,
    package_id TEXT NOT NULL,
    action TEXT NOT NULL,
    status TEXT NOT NULL,
    message TEXT NOT NULL,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS error_logs (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT,
    plan_id TEXT,
    stage TEXT NOT NULL,
    error_message TEXT NOT NULL,
    troubleshooting TEXT,
    created_at TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS verification_results (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    job_id TEXT NOT NULL,
    environment TEXT NOT NULL,
    check_name TEXT NOT NULL,
    passed INTEGER NOT NULL,
    command TEXT NOT NULL,
    output TEXT NOT NULL DEFAULT '',
    error TEXT NOT NULL DEFAULT '',
    troubleshooting TEXT NOT NULL DEFAULT '',
    created_at TEXT NOT NULL
);
"""


def get_db_path(db_path: Path | None = None) -> Path:
    """Return the configured SQLite database file path."""
    if db_path is not None:
        return db_path
    return get_settings().database_path


def init_db(db_path: Path | None = None) -> None:
    """Initialize all SQLite tables if they do not exist."""
    path = get_db_path(db_path)
    path.parent.mkdir(parents=True, exist_ok=True)
    with sqlite3.connect(path, timeout=30.0) as conn:
        conn.execute("PRAGMA journal_mode=WAL;")
        conn.execute("PRAGMA foreign_keys=ON;")
        conn.executescript(SCHEMA_SQL)
        conn.commit()


@contextmanager
def get_connection(db_path: Path | None = None) -> Iterator[sqlite3.Connection]:
    """Yield a SQLite connection with row_factory enabled and automatic commit/close."""
    path = get_db_path(db_path)
    conn = sqlite3.connect(path, timeout=30.0, check_same_thread=False)
    conn.row_factory = sqlite3.Row
    try:
        conn.execute("PRAGMA foreign_keys=ON;")
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()
