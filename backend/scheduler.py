"""Single-provider maintenance worker. No prompts or credentials in the queue."""
import asyncio
from time import time
from contextlib import suppress
from .store import now


class BackgroundQueue:
    def __init__(self, store, busy):
        self.store, self.busy = store, busy
        self.wake = asyncio.Event()
        self.active = None
        self.key = None
        self.others = []        # more background work that steps aside

    def start(self, handler, task_handler=None):
        with self.store.connection() as db:
            db.execute("UPDATE work SET state='interrupted' WHERE state='running'")
            if task_handler:
                db.execute("UPDATE work SET state='missed' WHERE state='queued' AND id IN (SELECT id FROM task_text WHERE due<?)", (time(),))
        self.worker = asyncio.create_task(self.run(handler, task_handler))
        self.wake.set()

    def enqueue(self, chat, first):
        with self.store.connection() as db:
            db.execute("INSERT OR IGNORE INTO work(id,kind,priority,chat,state,created) VALUES(?, 'title', 10, ?, 'queued', ?)",
                       (first, chat, now()))
        self.wake.set()

    def list_recent(self):
        with self.store.connection() as db:
            return [dict(row) for row in db.execute("SELECT * FROM work ORDER BY created DESC LIMIT 100")]

    async def preempt(self):
        for step_aside in self.others:
            await step_aside()
        if job := self.active:
            job.cancel()
            with suppress(asyncio.CancelledError):
                await job

    async def close(self):
        self.worker.cancel()
        with suppress(asyncio.CancelledError):
            await self.worker

    async def run(self, handler, task_handler):
        while True:
            await self.wake.wait()
            self.wake.clear()
            while True:
                await asyncio.sleep(.35)
                if self.busy():
                    continue
                with self.store.connection() as db:
                    if task_handler:
                        db.execute("UPDATE work SET state='missed' WHERE state='queued' AND id IN (SELECT id FROM task_text WHERE due<?)", (time()-60,))
                    row = db.execute("SELECT w.*,t.due,t.prompt,t.provider,t.model,t.budget FROM work w LEFT JOIN task_text t USING(id) "
                                     "WHERE state='queued' AND (kind='title' OR t.due<=?) ORDER BY priority,created LIMIT 1",(time() if task_handler else -1,)).fetchone()
                    due = db.execute("SELECT min(due) FROM task_text JOIN work USING(id) WHERE state='queued'").fetchone()[0] if task_handler and not row else None
                    if row:
                        db.execute("UPDATE work SET state='running', attempts=attempts+1 WHERE id=?", (row["id"],))
                if not row:
                    if due:
                        with suppress(TimeoutError):
                            await asyncio.wait_for(self.wake.wait(),max(.1,due-time()))
                        self.wake.set()
                    break
                self.key = row["id"]
                state = 'interrupted'
                try:
                    if row["kind"]=="task":
                        self.active=asyncio.create_task(task_handler(row))
                        state=await self.active
                        continue
                    source = self.store.title_source(row["chat"])
                    if source and source[0] == row["id"]:
                        self.active = asyncio.create_task(handler(row["chat"]))
                        state = 'completed' if await self.active else 'fallback'
                    else:
                        state = 'superseded'
                except asyncio.CancelledError:
                    if asyncio.current_task().cancelling():
                        raise
                    state = 'preempted'
                except Exception:
                    state = 'failed'
                finally:
                    self.active = self.key = None
                    with self.store.connection() as db:
                        db.execute("UPDATE work SET state=? WHERE id=? AND state='running'", (state, row["id"]))
