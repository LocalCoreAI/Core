import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

from .contracts import (
    AppError, ContextReport, Conversation, ConversationDetail, Generate, Message,
    ProviderConfig, Settings, UsageDay, UsageWindow,
)

from .files import references as file_references
from .images import references, sweep


MIGRATIONS = (
    """
    CREATE TABLE preferences (name TEXT PRIMARY KEY, document TEXT NOT NULL);
    CREATE TABLE conversations (
        id TEXT PRIMARY KEY, title TEXT NOT NULL, created_at TEXT NOT NULL,
        updated_at TEXT NOT NULL, automatic_title INTEGER NOT NULL DEFAULT 1
    );
    CREATE TABLE messages (
        id TEXT PRIMARY KEY, conversation_id TEXT NOT NULL REFERENCES conversations(id) ON DELETE CASCADE,
        position INTEGER NOT NULL, role TEXT NOT NULL CHECK (role IN ('user', 'assistant')),
        document TEXT NOT NULL, UNIQUE(conversation_id, position)
    );
    CREATE INDEX conversations_recency ON conversations(updated_at DESC);
    """,
    """
    CREATE TABLE work (
        id TEXT PRIMARY KEY, kind TEXT NOT NULL, priority INTEGER NOT NULL,
        chat TEXT REFERENCES conversations(id) ON DELETE CASCADE,
        state TEXT NOT NULL, created TEXT NOT NULL, attempts INTEGER DEFAULT 0
    );
    CREATE INDEX work_ready ON work(state,priority,created);
    CREATE TABLE projects(id TEXT PRIMARY KEY, name TEXT NOT NULL, instructions TEXT NOT NULL);
    ALTER TABLE conversations ADD COLUMN project_id TEXT REFERENCES projects(id);
    ALTER TABLE conversations ADD COLUMN archived INTEGER NOT NULL DEFAULT 0;
    CREATE TABLE knowledge(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE,
        chat TEXT REFERENCES conversations(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        name TEXT NOT NULL, body TEXT NOT NULL, created TEXT NOT NULL);
    CREATE INDEX scoped ON knowledge(project_id,chat);
    UPDATE messages SET document=json_remove(document,'$.reasoning') WHERE json_type(document,'$.reasoning') IS NOT NULL;
    """,
    """CREATE TABLE trials(id TEXT PRIMARY KEY, document TEXT NOT NULL);""",
    """CREATE TABLE task_text(id TEXT PRIMARY KEY REFERENCES work(id) ON DELETE CASCADE,
        prompt TEXT NOT NULL, result TEXT NOT NULL, due REAL NOT NULL, budget INTEGER NOT NULL,
        provider TEXT NOT NULL, model TEXT NOT NULL);""",
    """CREATE TABLE artifacts(run TEXT PRIMARY KEY REFERENCES messages(id) ON DELETE CASCADE, document TEXT NOT NULL);""",
    """ALTER TABLE projects ADD COLUMN denied TEXT NOT NULL DEFAULT '[]';""",
    """UPDATE messages SET document=json_remove(document,'$.reasoning')
        WHERE json_type(document,'$.reasoning') IS NOT NULL;""",
    """CREATE TABLE images(id TEXT PRIMARY KEY, name TEXT NOT NULL, mime TEXT NOT NULL, width INTEGER NOT NULL,
        height INTEGER NOT NULL, data BLOB NOT NULL, created TEXT NOT NULL);""",
    """ALTER TABLE knowledge ADD COLUMN info TEXT NOT NULL DEFAULT '{}';
    CREATE TABLE sheets(document TEXT PRIMARY KEY REFERENCES knowledge(id) ON DELETE CASCADE, data BLOB NOT NULL);
    CREATE TABLE memories(id TEXT PRIMARY KEY, project_id TEXT REFERENCES projects(id) ON DELETE CASCADE, kind TEXT NOT NULL,
        text TEXT NOT NULL, previous TEXT, origin TEXT NOT NULL, chat TEXT REFERENCES conversations(id) ON DELETE SET NULL,
        message TEXT, created TEXT NOT NULL, updated TEXT NOT NULL);""",
    """ALTER TABLE conversations ADD COLUMN kind TEXT NOT NULL DEFAULT 'thread';
    ALTER TABLE conversations ADD COLUMN folder TEXT;
    ALTER TABLE conversations ADD COLUMN access TEXT NOT NULL DEFAULT 'edit';
    CREATE TABLE core_context(chat TEXT PRIMARY KEY REFERENCES conversations(id) ON DELETE CASCADE,
        after TEXT NOT NULL, document TEXT NOT NULL);""",
    """ALTER TABLE memories ADD COLUMN topics TEXT NOT NULL DEFAULT '';
    ALTER TABLE memories ADD COLUMN uses INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE memories ADD COLUMN used TEXT;""",
)


def now() -> str:
    return datetime.now(timezone.utc).isoformat(timespec="milliseconds")


class Store:
    def __init__(self, path: Path):
        self.path = path

    @contextmanager
    def connection(self):
        db = sqlite3.connect(self.path, timeout=5)
        db.row_factory = sqlite3.Row
        db.execute("PRAGMA foreign_keys = ON")
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self, provider: ProviderConfig):
        self.path.parent.mkdir(parents=True, exist_ok=True)
        with self.connection() as db:
            db.execute("PRAGMA journal_mode = WAL")
            version = db.execute("PRAGMA user_version").fetchone()[0]
            if version > len(MIGRATIONS):
                raise RuntimeError("The Core database requires a newer application version.")
            for index in range(version, len(MIGRATIONS)):
                db.executescript(
                    f"BEGIN IMMEDIATE;\n{MIGRATIONS[index]}\nPRAGMA user_version = {index + 1};\nCOMMIT;"
                )
            for name, data in (("provider", provider), ("settings", Settings())):
                db.execute("INSERT OR IGNORE INTO preferences VALUES (?, ?)", (name, data.model_dump_json()))
            interrupted = db.execute(
                """UPDATE messages
                   SET document = json_set(document, '$.status', 'error', '$.error', ?, '$.finish_reason', 'interrupted')
                   WHERE json_extract(document, '$.status') = 'running'""",
                ("The application stopped before this generation finished.",),
            )
            if interrupted.rowcount:
                rows = db.execute(
                    "SELECT id, document FROM messages "
                    "WHERE json_extract(document, '$.finish_reason') = 'interrupted'"
                ).fetchall()
                for row in rows:
                    message = Message.model_validate_json(row["document"])
                    active = [run for run in message.tool_runs if run.status == "running"]
                    for run in active:
                        run.status = "interrupted"
                        run.error_code = "interrupted"
                        run.output = '{"error":"Application closed during tool execution."}'
                    if active:
                        db.execute("UPDATE messages SET document = ? WHERE id = ?", (message.model_dump_json(exclude={"reasoning"}), row["id"]))

    def _preference(self, name: str) -> str:
        with self.connection() as db:
            return db.execute("SELECT document FROM preferences WHERE name = ?", (name,)).fetchone()[0]

    def provider(self) -> ProviderConfig:
        return ProviderConfig.model_validate_json(self._preference("provider"))

    def settings(self) -> Settings:
        return Settings.model_validate_json(self._preference("settings"))

    def engine_context(self) -> int:
        with self.connection() as db:
            from .engine_profiles import DEFAULT_CONTEXT
            row = db.execute("SELECT document FROM preferences WHERE name = 'engine_context'").fetchone()
            return int(row[0]) if row else DEFAULT_CONTEXT

    def save_engine_context(self, tokens: int, models: set[str]) -> Settings:
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            raw = db.execute("SELECT document FROM preferences WHERE name = 'settings'").fetchone()[0]
            settings = Settings.model_validate_json(raw)
            update = {}
            if settings.model in models:
                update["model"] = ""
            if settings.context_window is not None and settings.context_window > tokens:
                update["context_window"] = None
            effective = settings.model_copy(update=update)
            if update:
                db.execute("UPDATE preferences SET document = ? WHERE name = 'settings'", (effective.model_dump_json(),))
            db.execute("INSERT OR REPLACE INTO preferences VALUES ('engine_context', ?)", (str(tokens),))
        return effective

    def fit_context(self, tokens: int) -> Settings:
        """A limit someone set themselves cannot be larger than what the engine holds."""
        settings = self.settings()
        if settings.context_window is not None and settings.context_window > tokens:
            settings = settings.model_copy(update={"context_window": None})
            self.save_preference("settings", settings)
        return settings

    def save_preference(self, name: str, value: ProviderConfig | Settings):
        with self.connection() as db:
            db.execute("UPDATE preferences SET document = ? WHERE name = ?", (value.model_dump_json(), name))

    def configure_provider(self, value: ProviderConfig):
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            old = db.execute("SELECT document FROM preferences WHERE name = 'provider'").fetchone()[0]
            if ProviderConfig.model_validate_json(old) == value:
                return
            db.execute("UPDATE preferences SET document = ? WHERE name = 'provider'", (value.model_dump_json(),))
            raw = db.execute("SELECT document FROM preferences WHERE name = 'settings'").fetchone()[0]
            settings = Settings.model_validate_json(raw).model_copy(update={
                "model": "", "top_k": None, "min_p": None, "repetition_penalty": None, "seed": None,
                "presence_penalty": None, "frequency_penalty": None, "reasoning_budget_tokens": None,
                "answer_reserve": None, "reasoning": "default", "context_window": None,
            })
            db.execute("UPDATE preferences SET document = ? WHERE name = 'settings'", (settings.model_dump_json(),))

    def search_history(self, text, project, archived):
        """Search visible text without indexing reasoning, tests, tool inputs or files."""
        hits, sides = {}, {}
        needle = text.lower()
        with self.connection() as db:
            rows = db.execute("""SELECT c.id, m.id, json_extract(m.document,'$.content'), c.archived
                FROM conversations c JOIN messages m ON c.id=m.conversation_id
                WHERE c.project_id IS ? AND c.archived=coalesce(?,c.archived)
                ORDER BY c.updated_at DESC, c.id, m.position DESC""", (project,archived))
            for chat, message, body, side in rows:
                if chat in hits and len(hits[chat]["messages"])>=100:
                    continue
                pos = (body or "").lower().find(needle)
                if pos<0:
                    continue
                if chat not in hits:
                    if sides.get(side,0)>=100:
                        continue
                    sides[side] = sides.get(side,0)+1
                    excerpt = ("…" if pos>12 else "")+" ".join(body[max(0,pos-12):pos+80].split())
                    hits[chat] = dict(snippet=excerpt, messages=[])
                hits[chat]["messages"].append(message)
        return hits

    def profile_usage(self) -> list[UsageWindow]:
        # Aggregate saved turn totals only. Inference rounds are already included.
        with self.connection() as db:
            rows = db.execute("""
                WITH replies AS (
                    SELECT julianday('now') - julianday(json_extract(document,'$.created_at')) age,
                        CASE WHEN json_extract(document,'$.metrics.input_tokens.source') = 'backend'
                            THEN json_extract(document,'$.metrics.input_tokens.value') END AS inp,
                        CASE WHEN json_extract(document,'$.metrics.output_tokens.source') = 'backend'
                            THEN json_extract(document,'$.metrics.output_tokens.value') END AS outp
                    FROM messages WHERE role='assistant' AND json_extract(document,'$.status') != 'running'
                    AND json_extract(document,'$.finish_reason') IS NOT 'imported'
                ), windows(days) AS (VALUES (1),(7),(30),(NULL))
                SELECT days, count(age) replies,
                    count(CASE WHEN inp IS NOT NULL AND outp IS NOT NULL THEN 1 END) measured,
                    sum(inp) input_tokens, sum(outp) output_tokens
                FROM windows LEFT JOIN replies ON days IS NULL OR age <= days
                GROUP BY days ORDER BY days IS NULL, days
            """).fetchall()
        return [UsageWindow(**dict(row)) for row in rows]

    def daily_usage(self) -> list[UsageDay]:
        """Tokens for each of the last 30 days on this PC's calendar. Days without replies are left out."""
        def count(name):
            return (f"sum(CASE WHEN json_extract(document,'$.metrics.{name}.source') = 'backend' "
                    f"THEN json_extract(document,'$.metrics.{name}.value') ELSE 0 END)")
        with self.connection() as db:
            rows = db.execute(f"""
                SELECT date(json_extract(document,'$.created_at'),'localtime') AS day,
                    CAST({count('input_tokens')} AS INTEGER) AS input,
                    CAST({count('output_tokens')} AS INTEGER) AS output, count(*) AS replies
                FROM messages WHERE role='assistant' AND json_extract(document,'$.status') != 'running'
                    AND json_extract(document,'$.finish_reason') IS NOT 'imported'
                GROUP BY day HAVING day > date('now','localtime','-30 days') ORDER BY day
            """).fetchall()
        return [UsageDay(**dict(row)) for row in rows]

    def conversations(self) -> list[Conversation]:
        with self.connection() as db:
            rows = db.execute("SELECT * FROM conversations ORDER BY updated_at DESC, id").fetchall()
        return [self._conversation(row) for row in rows]

    @staticmethod
    def _conversation(row: sqlite3.Row) -> Conversation:
        return Conversation(**{key: row[key] for key in Conversation.model_fields if key in row.keys()})

    @staticmethod
    def _row(db: sqlite3.Connection, conversation_id: str):
        row = db.execute("SELECT * FROM conversations WHERE id = ?", (conversation_id,)).fetchone()
        if row is None:
            raise AppError("Conversation not found.", 404)
        return row

    @staticmethod
    def _messages(db: sqlite3.Connection, conversation_id: str) -> list[Message]:
        rows = db.execute(
            "SELECT document FROM messages WHERE conversation_id = ? ORDER BY position", (conversation_id,)
        )
        return [Message.model_validate_json(row[0]) for row in rows]

    def conversation(self, conversation_id: str) -> ConversationDetail:
        with self.connection() as db:
            db.execute("BEGIN")
            row = self._row(db, conversation_id)
            return ConversationDetail(
                **self._conversation(row).model_dump(), messages=self._messages(db, conversation_id)
            )

    def create(self, project_id: str | None = None, *, kind: str = "thread", folder: str | None = None,
               access: str = "edit") -> ConversationDetail:
        created = now()
        conversation = ConversationDetail(kind=kind, folder=folder, access=access, project_id=project_id, id=str(uuid4()), title="New conversation", created_at=created, updated_at=created,
                                          messages=[])
        with self.connection() as db:
            if project_id and not db.execute("SELECT 1 FROM projects WHERE id=?", (project_id,)).fetchone():
                raise AppError("Project not found.", 404)
            db.execute(
                "INSERT INTO conversations(id,title,created_at,updated_at,project_id,kind,folder,access) VALUES (?,?,?,?,?,?,?,?)",
                (conversation.id, conversation.title, created, created, project_id, kind, folder, access),
            )
        return conversation

    def summary(self, conversation_id: str) -> Conversation:
        with self.connection() as db:
            return self._conversation(self._row(db, conversation_id))

    def change_core(self, conversation_id: str, folder: str | None, access: str | None) -> Conversation:
        with self.connection() as db:
            if self._row(db, conversation_id)["kind"] != "core":
                raise AppError("Only Core chats have a folder and access level.", 409)
            db.execute("UPDATE conversations SET folder = coalesce(?, folder), access = coalesce(?, access) WHERE id = ?",
                       (folder, access, conversation_id))
            return self._conversation(self._row(db, conversation_id))

    def core_context(self, conversation_id: str) -> tuple[str, str] | None:
        """What the model still remembers of a Core chat, and the reply it goes up to."""
        with self.connection() as db:
            row = db.execute("SELECT after, document FROM core_context WHERE chat = ?", (conversation_id,)).fetchone()
        return (row[0], row[1]) if row else None

    def save_core_context(self, conversation_id: str, after: str, document: str):
        with self.connection() as db:
            db.execute("INSERT OR REPLACE INTO core_context VALUES (?,?,?)", (conversation_id, after, document))

    def rename(self, conversation_id: str, title: str) -> Conversation:
        with self.connection() as db:
            result = db.execute(
                "UPDATE conversations SET title = ?, automatic_title = 0, updated_at = ? WHERE id = ?",
                (title, now(), conversation_id),
            )
            if result.rowcount == 0:
                raise AppError("Conversation not found.", 404)
            return self._conversation(self._row(db, conversation_id))

    def delete(self, conversation_id: str):
        with self.connection() as db:
            if db.execute("DELETE FROM conversations WHERE id = ?", (conversation_id,)).rowcount == 0:
                raise AppError("Conversation not found.", 404)
            sweep(db)

    def plan(self, conversation_id: str, action: Generate) -> list[Message]:
        chat = self.conversation(conversation_id)
        messages = chat.messages
        if action.mode == "continue" and chat.kind == "core" and messages and messages[-1].role == "assistant" and messages[-1].status != "complete":
            # A stopped task goes on from its saved steps, whatever stopped it.
            return [*messages, Message(id=str(uuid4()), role="user", content="Carry on.", created_at=now())]
        if action.mode == "continue":
            if not messages or messages[-1].role != "assistant" or messages[-1].finish_reason != "length":
                raise AppError("Continue is available on the latest reply that reached its token limit.", 409)
            if messages[-1].content.strip():
                instruction = ("Continue the previous partial answer from where it stopped. "
                               "Finish the original request without repeating sections already delivered.")
            else:
                instruction = "Answer the previous request. Start with the result and include the essential explanation."
            return [*messages, Message(id=str(uuid4()), role="user", content=instruction, created_at=now())]
        if action.mode == "regenerate":
            for index in range(len(messages) - 1, -1, -1):
                if messages[index].role == "user":
                    return messages[:index + 1]
            raise AppError("Send a message before regenerating.", 409)
        if action.mode == "edit":
            latest_user = next((message.id for message in reversed(messages) if message.role == "user"), None)
            for index, message in enumerate(messages):
                if message.id == str(action.message_id) and message.role == "user":
                    if message.id != latest_user:
                        raise AppError("Only the latest prompt can be edited.", 409)
                    messages = messages[:index]
                    break
            else:
                raise AppError("User message not found.", 404)
        return [
            *messages,
            Message(id=str(uuid4()), role="user", content=action.content or "", created_at=now(),
                    images=references(self, action.images) if action.images else (),
                    files=file_references(self, conversation_id, action.files) if action.files else (),
                    selected_tools=action.tools, verification_tests=action.verification_tests),
        ]

    def begin(self, conversation_id: str, planned: list[Message], context: ContextReport,
              settings: Settings, provider: ProviderConfig) -> Message:
        assistant = Message(
            id=str(uuid4()), role="assistant", content="", created_at=now(), status="running",
            context=context, settings=settings, provider=provider,
        )
        with self.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row = self._row(db, conversation_id)
            current = self._messages(db, conversation_id)
            common = 0
            for old, new in zip(current, planned):
                if old.id != new.id:
                    break
                common += 1
            if common < len(current):
                branch = str(uuid4())
                db.execute("INSERT INTO conversations(id,title,created_at,updated_at,automatic_title,project_id,kind,folder,access) VALUES(?,?,?,?,0,?,?,?,?)",
                           (branch, ("Original · " + row["title"])[:120], now(), now(), row["project_id"], row["kind"], row["folder"], row["access"]))
                for index, old in enumerate(current):
                    clone = old.model_copy(update={"id": str(uuid4())})
                    db.execute("INSERT INTO messages VALUES(?,?,?,?,?)",
                               (clone.id, branch, index, clone.role, clone.model_dump_json(exclude={"reasoning"})))
                    db.execute("INSERT INTO artifacts SELECT ?,document FROM artifacts WHERE run=?", (clone.id,old.id))
            db.execute("DELETE FROM messages WHERE conversation_id = ? AND position >= ?", (conversation_id, common))
            db.executemany(
                "INSERT INTO messages VALUES (?,?,?,?,?)",
                [(m.id, conversation_id, index, m.role, m.model_dump_json(exclude={"reasoning"}))
                 for index, m in enumerate([*planned, assistant]) if index >= common],
            )
            if row["automatic_title"] and common == 0:
                db.execute("UPDATE conversations SET title = ?, automatic_title = 1 WHERE id = ?",
                           (" ".join(planned[0].content.split())[:60], conversation_id))
            db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
        return assistant

    def title_source(self, conversation_id: str) -> tuple[str, str] | None:
        with self.connection() as db:
            row = self._row(db, conversation_id)
            if row["automatic_title"] != 1:
                return None
            first = db.execute(
                "SELECT id, json_extract(document, '$.content') FROM messages "
                "WHERE conversation_id = ? AND role = 'user' ORDER BY position LIMIT 1", (conversation_id,),
            ).fetchone()
            return (first[0], first[1]) if first else None

    def save_automatic_title(self, conversation_id: str, first_id: str, title: str) -> bool:
        with self.connection() as db:
            changed = db.execute(
                """UPDATE conversations SET title = ?, automatic_title = 2
                   WHERE id = ? AND automatic_title = 1 AND EXISTS
                   (SELECT 1 FROM messages WHERE conversation_id = ? AND position = 0 AND id = ?)""",
                (title, conversation_id, conversation_id, first_id),
            )
            return changed.rowcount == 1

    def save_message(self, conversation_id: str, message: Message):
        with self.connection() as db:
            db.execute(
                "UPDATE messages SET document = ? WHERE id = ? AND conversation_id = ?",
                (message.model_dump_json(exclude={"reasoning"}), message.id, conversation_id),
            )
            if message.status != "running":
                db.execute("UPDATE conversations SET updated_at = ? WHERE id = ?", (now(), conversation_id))
