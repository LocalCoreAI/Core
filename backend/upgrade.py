"""Online backup and atomic promotion. Run under the launcher's single-writer lock."""
import os
from pathlib import Path
import sqlite3
import tempfile
from contextlib import closing

from .contracts import ProviderConfig
from .store import Store, MIGRATIONS


def snapshot(source: Path, target: Path):
    with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as src:
        with closing(sqlite3.connect(target)) as dst:
            src.backup(dst)
            if dst.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Database integrity check failed.")


def upgrade(target: Path, legacy: Path | None = None):
    target.parent.mkdir(parents=True, exist_ok=True)
    source = target if target.exists() else legacy
    if source:
        if not source.is_file():
            raise FileNotFoundError(source)
        with closing(sqlite3.connect(source.resolve().as_uri() + "?mode=ro", uri=True)) as db:
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if not 1 <= version <= len(MIGRATIONS):
                raise ValueError("Unsupported database version")
            if source == target and version == len(MIGRATIONS):
                return
    with tempfile.TemporaryDirectory(dir=target.parent) as folder:
        stage = Path(folder) / "stage.db"
        if source:
            backup = target.with_name(f"before-v{version}-{os.urandom(6).hex()}.sqlite3")
            snapshot(source, backup)
            snapshot(backup, stage)
        store = Store(stage)
        store.initialize(ProviderConfig(base_url=os.getenv("WORKBENCH_PROVIDER_URL", ProviderConfig().base_url)))
        store.settings()
        store.provider()
        with store.connection() as db:
            if db.execute("PRAGMA foreign_key_check").fetchone() or db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
                raise ValueError("Migration validation failed.")
            db.execute("PRAGMA wal_checkpoint(TRUNCATE)")
            db.execute("PRAGMA journal_mode=DELETE")
        if source == target:
            # A read-only WAL connection can leave an empty WAL and SHM on disk.
            # Ask SQLite to establish exclusivity and checkpoint before replacing.
            with closing(sqlite3.connect(target, timeout=1)) as original:
                if original.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()[0]:
                    raise RuntimeError("The database is still in use.")
                if original.execute("PRAGMA journal_mode=DELETE").fetchone()[0] != "delete":
                    raise RuntimeError("Could not leave WAL mode.")
        if any(Path(str(target)+ext).exists() for ext in ("-wal", "-shm")):
            raise RuntimeError("Close other database connections before upgrading.")
        os.replace(stage, target)
