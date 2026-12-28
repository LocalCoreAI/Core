import os
from pathlib import Path
import sqlite3
import pytest

from backend.upgrade import upgrade


@pytest.mark.skipif(not os.getenv("CORE_UPGRADE_CHECK"),reason="explicit legacy read-only snapshot")
def test_snapshot(tmp_path):
    source = Path(os.environ["CORE_UPGRADE_CHECK"]).resolve()
    target = tmp_path/"scratch.db"
    upgrade(target, source)
    upgrade(target, source)
    backup, = tmp_path.glob("before*.sqlite3")
    with sqlite3.connect(target) as db:
        db.execute("ATTACH DATABASE ? AS old",(str(backup),))
        for table,fields in (("conversations","id,title,created_at,updated_at,automatic_title"),
                             ("messages","id,conversation_id,position,role,json_extract(document,'$.content')"),
                             ("preferences","name,document")):
            assert not db.execute(f"SELECT {fields} FROM old.{table} EXCEPT SELECT {fields} FROM main.{table}").fetchall()
            print(table,db.execute(f"SELECT count(*) FROM {table}").fetchone()[0])
        assert not db.execute("SELECT 1 FROM messages WHERE json_extract(document,'$.reasoning') IS NOT NULL").fetchone()
