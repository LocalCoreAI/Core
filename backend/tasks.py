"""Opt-in, one-shot local jobs. No inherited tools, chat history, project, memory or profile."""
import asyncio
import os
from contextlib import aclosing
from time import time
from datetime import datetime
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field

from .contracts import AppError, Contract, PromptMessage, Settings
from .store import now


def enabled():
    """Local tasks are switched off for now. Saved ones stay in the database and do not run."""
    return os.environ.get("CORE_LOCAL_TASKS") == "1"


class Action(Contract):
    operation: Literal["create", "edit", "pause", "resume", "cancel", "delete"]
    id: UUID | None = None
    prompt: str = Field(default="", max_length=4000)
    minutes: int = Field(default=0, ge=0, le=43200)
    budget: int = Field(default=512, ge=32, le=2048)


def listings(store):
    with store.connection() as db:
        return [dict(r, due_local=datetime.fromtimestamp(r["due"]).strftime("%a %d %b, %H:%M")) for r in db.execute(
            "SELECT w.id,w.state,w.attempts,t.prompt,t.result,t.budget,t.due FROM work w JOIN task_text t USING(id) "
            "ORDER BY created DESC")]


async def run(row, store, harness, factory):
    config = store.provider()
    if config.model_dump_json() != row["provider"]:
        return "provider_changed"
    harness.maintenance = True
    try:
        async with asyncio.timeout(120):
            provider = factory(config)
            models = await provider.list_models()
            model = next((m for m in models if not row["model"] or m.id == row["model"]), None)
            if not model:
                return "unavailable"
            settings = Settings(model=model.id,max_tokens=row["budget"],output="fixed",verification="off",tool_permissions=(),
                                auto_verify=False,reasoning="instant" if "instant" in model.capabilities.reasoning else "default")
            messages = [PromptMessage(role="user",content=row["prompt"])]
            count = await provider.count_prompt(messages, settings)
            if not model.context or (count if count is not None else len(row["prompt"].encode())) + row["budget"] + 64 > model.context:
                return "context_limit"
            answer, finish = "", None
            async with aclosing(provider.stream(messages,settings)) as stream:
                async for event in stream:
                    if event.type=="answer":
                        answer += event.text or ""
                        if len(answer)>32000:
                            return "output_limit"
                    if event.type=="finished":
                        finish=event.finish_reason
            if not answer.strip() or finish not in ("stop","length"):
                return "failed"
            with store.connection() as db:
                db.execute("UPDATE task_text SET result=? WHERE id=?", (answer, row["id"]))
            return "completed" if finish=="stop" else "truncated"
    finally:
        harness.maintenance = False


def routes(app, store, queue):
    @app.get("/api/tasks")
    async def tasks():
        return listings(store)

    @app.post("/api/tasks")
    async def change(action: Action):
        key = str(action.id or uuid4())
        op = action.operation
        prompt = action.prompt.strip()
        if op in ("create","edit") and not prompt:
            raise AppError("Enter a task objective.",422)
        provider = store.provider().model_dump_json()
        model = store.settings().model
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = db.execute("SELECT state FROM work WHERE id=? AND kind='task'",(key,)).fetchone()
            if op=="create":
                if action.id or db.execute("SELECT count(*) FROM task_text").fetchone()[0]>=100:
                    raise AppError("Remove old tasks before adding more.",409)
                db.execute("INSERT INTO work(id,kind,priority,state,created) VALUES(?,'task',20,'queued',?)",(key,now()))
                db.execute("INSERT INTO task_text VALUES(?,?,?,?,?,?,?)",(key,prompt,"",time()+action.minutes*60,action.budget,provider,model))
            elif not row:
                raise AppError("Task not found.",404)
            elif op=="delete":
                db.execute("DELETE FROM work WHERE id=?",(key,))
            elif op in ("edit","resume"):
                if row["state"]=="running":
                    raise AppError("Pause the task first.",409)
                if op=="edit":
                    db.execute("UPDATE task_text SET prompt=?,budget=? WHERE id=?", (prompt,action.budget,key))
                db.execute("UPDATE task_text SET due=?,result='',provider=?,model=? WHERE id=?",
                           (time()+action.minutes*60,provider,model,key))
                db.execute("UPDATE work SET state='queued' WHERE id=?",(key,))
            else:
                if row["state"] not in ("queued","running","paused","preempted","missed","interrupted"):
                    raise AppError("This task already ended.",409)
                db.execute("UPDATE work SET state=? WHERE id=?",("paused" if op=="pause" else "cancelled",key))
        if queue.key==key and op in ("pause","cancel","delete"):
            await queue.preempt()
        queue.wake.set()
        return listings(store)
