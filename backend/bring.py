"""Brings chats over from the export files of ChatGPT and Claude. Nothing leaves the PC, and the export file is only read."""
import asyncio
from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Annotated
from uuid import NAMESPACE_URL, uuid4, uuid5
import zipfile

from pydantic import Field

from .contracts import AppError, Contract, Message

LARGEST = 800 << 20
MARKS = re.compile("\ue200.*?\ue201|[\ue200-\ue2ff]", re.S)       # sources, as ChatGPT writes them


class Export(Contract):
    path: Annotated[str, Field(min_length=1, max_length=1000)]


def read(path: Path) -> list[dict]:
    """The chats in an export: the whole ZIP file, or the conversations file from it."""
    try:
        if zipfile.is_zipfile(path):
            with zipfile.ZipFile(path) as pack:
                names = [item for item in pack.infolist() if re.fullmatch(r"(?:.*/)?conversations(?:[-_]\d+)?\.json", item.filename)]
                if sum(item.file_size for item in names) > LARGEST:
                    raise AppError("That export is too large.", 413)
                parts = [json.loads(pack.read(item)) for item in names]
        elif path.stat().st_size > LARGEST:
            raise AppError("That export is too large.", 413)
        else:
            parts = [json.loads(path.read_bytes())]
    except (OSError, ValueError, RuntimeError, NotImplementedError, zipfile.BadZipFile):
        raise AppError("That file could not be read. Choose the ZIP file from the export.", 422) from None
    chats = [chat for part in parts if isinstance(part, list) for chat in part if isinstance(chat, dict)]
    if not any("mapping" in chat or "chat_messages" in chat for chat in chats):
        raise AppError("There are no ChatGPT or Claude chats in that file.", 422)
    return chats


def moment(value, other=None) -> str:
    """One way to write a time, so that chats sort correctly."""
    try:
        found = datetime.fromtimestamp(value, timezone.utc) if isinstance(value, (int, float)) else datetime.fromisoformat(value).astimezone(timezone.utc)
        return found.isoformat(timespec="milliseconds")
    except (TypeError, ValueError, OverflowError, OSError):
        return other or datetime.now(timezone.utc).isoformat(timespec="milliseconds")


def from_chatgpt(chat: dict):
    """The branch that was open last, oldest message first."""
    nodes, at, seen, said = chat.get("mapping") or {}, chat.get("current_node"), set(), []
    while at in nodes and at not in seen:
        seen.add(at)
        message = nodes[at].get("message") or {}
        role = (message.get("author") or {}).get("role")
        content = message.get("content") or {}
        hidden = (message.get("metadata") or {}).get("is_visually_hidden_from_conversation")
        if role in ("user", "assistant") and not hidden and message.get("recipient", "all") == "all" and content.get("content_type") in ("text", "multimodal_text"):
            parts = [part if isinstance(part, str) else part.get("text") or "" if part.get("content_type") == "audio_transcription" else "[Picture]" if "image" in str(part.get("content_type")) else ""
                     for part in content.get("parts") or () if isinstance(part, (str, dict))]
            said.append((role, MARKS.sub("", "\n\n".join(filter(None, parts))).strip(), message.get("create_time")))
        at = nodes[at].get("parent")
    return "ChatGPT", chat.get("conversation_id") or chat.get("id"), chat.get("title"), chat.get("create_time"), chat.get("update_time"), said[::-1]


def from_claude(chat: dict):
    said = []
    for message in chat.get("chat_messages") or ():
        parts = [part.get("text") or "" for part in message.get("content") or () if isinstance(part, dict) and part.get("type") == "text"]
        said.append(({"human": "user", "assistant": "assistant"}.get(message.get("sender")), ("\n\n".join(filter(None, parts)) or message.get("text") or "").strip(), message.get("created_at")))
    return "Claude", chat.get("uuid"), chat.get("name"), chat.get("created_at"), chat.get("updated_at"), said


def turns(said, started: str) -> list[Message]:
    """Question and answer in turn. Core's own chats always look like that."""
    out: list[Message] = []
    for role, text, at in said:
        if role is None or not text or (not out and role == "assistant"):
            continue
        if out and out[-1].role == role:
            out[-1] = out[-1].model_copy(update={"content": f"{out[-1].content}\n\n{text}"})
        else:
            out.append(Message(id=str(uuid4()), role=role, content=text, created_at=moment(at, started), finish_reason="imported" if role == "assistant" else None))
    if out and out[-1].role == "user":
        out.append(Message(id=str(uuid4()), role="assistant", content="[The export has no answer to this message.]", created_at=out[-1].created_at, finish_reason="imported"))
    return out


def bring(store, path: Path) -> dict:
    added = known = skipped = 0
    projects: dict[str, str] = {}
    chats = read(path)
    with store.connection() as db:
        db.execute("BEGIN IMMEDIATE")
        for chat in chats:
            try:
                source, key, title, created, updated, said = (from_chatgpt if "mapping" in chat else from_claude)(chat)
                started = moment(created)
                messages = turns(said, started)
            except (AttributeError, TypeError, KeyError, ValueError):
                skipped += 1
                continue
            if not messages:
                skipped += 1
                continue
            name = str(uuid5(NAMESPACE_URL, f"{source}:{key or json.dumps(chat, sort_keys=True)}"))
            if db.execute("SELECT 1 FROM conversations WHERE id=?", (name,)).fetchone():
                known += 1
                continue
            if source not in projects:
                label = f"From {source}"
                row = db.execute("SELECT id FROM projects WHERE name=?", (label,)).fetchone()
                projects[source] = row[0] if row else str(uuid4())
                if not row:
                    db.execute("INSERT INTO projects(id,name,instructions) VALUES (?,?,'')", (projects[source], label))
            db.execute("INSERT INTO conversations(id,title,created_at,updated_at,project_id,automatic_title) VALUES (?,?,?,?,?,0)",
                       (name, " ".join(str(title or "Chat").split())[:120] or "Chat", started, moment(updated, started), projects[source]))
            db.executemany("INSERT INTO messages(id,conversation_id,position,role,document) VALUES (?,?,?,?,?)",
                           [(message.id, name, index, message.role, message.model_dump_json(exclude_defaults=False)) for index, message in enumerate(messages)])
            added += 1
    return {"added": added, "known": known, "skipped": skipped}


def routes(app, store, editable):
    @app.post("/api/import/app")
    async def import_chats(export: Export):
        editable()
        return await asyncio.to_thread(bring, store, Path(export.path))
