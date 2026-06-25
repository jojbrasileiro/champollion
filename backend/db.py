"""SQLite para metadata de usuários, sessões e jobs.
O conteúdo pesado (vídeo, áudio, transcrição) continua em data/{job_id}/.
"""
import sqlite3
from contextlib import contextmanager

from .settings import settings

# colunas que podem ter sido adicionadas depois do CREATE TABLE inicial
# (executadas de forma idempotente — ignora se já existe)
_MIGRATIONS = [
    "ALTER TABLE jobs ADD COLUMN processing_seconds REAL",
]

DB_PATH = settings.DATA_DIR / "champollion.db"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
  id INTEGER PRIMARY KEY AUTOINCREMENT,
  email TEXT NOT NULL UNIQUE COLLATE NOCASE,
  password_hash TEXT NOT NULL,
  created_at INTEGER NOT NULL
);

CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL
);
CREATE INDEX IF NOT EXISTS idx_sessions_expires ON sessions(expires_at);

CREATE TABLE IF NOT EXISTS jobs (
  id TEXT PRIMARY KEY,
  user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
  filename TEXT NOT NULL,
  title TEXT,
  duration REAL,
  processing_seconds REAL,     -- tempo total da pipeline (preenchido ao terminar)
  status TEXT NOT NULL,        -- queued|processing|done|error|expired
  error TEXT,
  created_at INTEGER NOT NULL,
  expires_at INTEGER NOT NULL  -- created_at + 24h
);
CREATE INDEX IF NOT EXISTS idx_jobs_user ON jobs(user_id, created_at DESC);
CREATE INDEX IF NOT EXISTS idx_jobs_expires ON jobs(expires_at);
"""


@contextmanager
def get_conn():
    conn = sqlite3.connect(DB_PATH, isolation_level=None)  # autocommit
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    try:
        yield conn
    finally:
        conn.close()


def init_db() -> None:
    with get_conn() as c:
        c.executescript(SCHEMA)
        for stmt in _MIGRATIONS:
            try:
                c.execute(stmt)
            except sqlite3.OperationalError:
                pass  # coluna/índice já existe
