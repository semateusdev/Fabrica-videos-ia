import sqlite3
from backend.config import DATABASE

class Connection(sqlite3.Connection):
    def __exit__(self, *args):
        try: return super().__exit__(*args)
        finally: self.close()

def connect():
    DATABASE.parent.mkdir(parents=True, exist_ok=True)
    db = sqlite3.connect(str(DATABASE), timeout=20, factory=Connection)
    db.row_factory = sqlite3.Row
    db.execute('PRAGMA busy_timeout=20000')
    return db

def initialize():
    with connect() as db:
        db.executescript('''CREATE TABLE IF NOT EXISTS jobs (
          id TEXT PRIMARY KEY, channel TEXT NOT NULL, project TEXT NOT NULL, kind TEXT NOT NULL,
          source TEXT, branding INTEGER NOT NULL DEFAULT 0, state TEXT NOT NULL,
          created_at TEXT NOT NULL, updated_at TEXT NOT NULL, error TEXT, pid INTEGER);
          CREATE UNIQUE INDEX IF NOT EXISTS active_project ON jobs(channel,project)
          WHERE state IN ('queued','running','cancellation_requested','interrupted');
          CREATE TABLE IF NOT EXISTS events (id INTEGER PRIMARY KEY AUTOINCREMENT,
          job_id TEXT NOT NULL, type TEXT NOT NULL, data TEXT NOT NULL, created_at TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS delivery_candidates (
          job_id TEXT PRIMARY KEY, relative_path TEXT NOT NULL);
          CREATE TABLE IF NOT EXISTS production_delivery_outbox (
          job_id TEXT PRIMARY KEY, channel TEXT NOT NULL, project TEXT NOT NULL,
          artifact_path TEXT NOT NULL, artifact_hash TEXT NOT NULL, created_at TEXT NOT NULL,
          state TEXT NOT NULL DEFAULT 'pending');''')
        if 'parameters' not in {r['name'] for r in db.execute('PRAGMA table_info(jobs)')}:
            db.execute('ALTER TABLE jobs ADD COLUMN parameters TEXT')
