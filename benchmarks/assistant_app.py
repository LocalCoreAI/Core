"""Backend entry point for benchmarks/assistant.py. Web pages are recorded once and replayed with their
original delay, so two versions of Core see the same web and the same network time."""
import asyncio
import hashlib
import json
import os
from pathlib import Path
import sys
from time import monotonic

sys.path.insert(0, os.environ["CORE_BENCH_ROOT"])
from backend import web_tools  # noqa: E402
from backend.app import create_app  # noqa: E402,F401

CACHE = Path(os.environ["CORE_BENCH_WEB"])
CACHE.mkdir(parents=True, exist_ok=True)
live = web_tools.fetch


async def fetch(url, **options):
    key = hashlib.sha256(json.dumps([str(url), options.get("data")], sort_keys=True, default=str).encode()).hexdigest()[:32]
    path = CACHE / f"{key}.json"
    started = monotonic()
    if path.is_file():
        saved = json.loads(path.read_text(encoding="utf8"))
        await asyncio.sleep(saved["seconds"])
        return saved["url"], saved["kind"], saved["body"]
    final, kind, body = await live(url, **options)
    if isinstance(body, str):
        path.write_text(json.dumps(dict(url=str(final), kind=kind, body=body, seconds=round(monotonic() - started, 3))), encoding="utf8")
    return final, kind, body


web_tools.fetch = fetch
