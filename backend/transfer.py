"""Local portable text bundle. Imports never restore execution state or tool records."""
from typing import Literal
from uuid import UUID, uuid4

from pydantic import Field
from .contracts import AppError, Contract, Message, Title
from .knowledge import Document
from .store import now
from .upgrade import snapshot


class Turn(Contract):
    role: Literal["user","assistant"]
    content: str = Field(max_length=500000)
    status: Literal["complete","cancelled","error"]


class Bundle(Contract):
    version: Literal[1]
    title: Title
    messages: list[Turn] = Field(max_length=1500)
    sources: list[Document] = Field(max_length=40)


def routes(app,store,editable):
    def destination(suffix):
        folder=store.path.parent/"exports"
        folder.mkdir(exist_ok=True)
        return folder/(uuid4().hex+suffix)

    @app.post("/api/backup")
    async def backup():
        editable()
        path=destination(".sqlite3")
        snapshot(store.path,path)
        return {"directory":str(path)}

    @app.post("/api/conversations/{chat}/archive")
    async def archive(chat:UUID, archived:bool):
        editable()
        with store.connection() as db:
            store._row(db,str(chat))
            db.execute("UPDATE conversations SET archived=? WHERE id=?",(archived,str(chat)))
            return store._conversation(store._row(db,str(chat)))

    @app.post("/api/conversations/{chat}/export")
    async def export(chat:UUID):
        editable()
        detail=store.conversation(str(chat))
        with store.connection() as db:
            sources=[dict(r) for r in db.execute("SELECT name,body,kind FROM knowledge WHERE chat=?",(str(chat),))]
        if any(len(s["body"])>250000 for s in sources):
            raise AppError("This chat contains a file that is too large to export. Use a database backup instead.",422)
        bundle=Bundle(version=1,title=detail.title,sources=sources,messages=[
            Turn(role=t.role,content=t.content+"".join(f"\n\n[Image: {i.name}]" for i in t.images)+"".join(f"\n\n[File: {i.name}]" for i in t.files),status=t.status) for t in detail.messages])
        data=bundle.model_dump_json().encode()
        if len(data)>1_900_000:
            raise AppError("This chat exceeds the import limit. Use a database backup instead.",422)
        path=destination(".corechat")
        path.write_bytes(data)
        return {"directory":str(path)}

    @app.post("/api/import")
    async def restore(bundle:Bundle):
        editable()
        if sum(len(s.body) for s in bundle.sources)>1000000:
            raise AppError("Source text exceeds the chat limit.",422)
        chat=str(uuid4())
        with store.connection() as db:
            db.execute("INSERT INTO conversations(id,title,created_at,updated_at,automatic_title) VALUES(?,?,?,?,0)",
                       (chat,bundle.title,now(),now()))
            for i,turn in enumerate(bundle.messages):
                msg=Message(id=str(uuid4()),created_at=now(),**turn.model_dump())
                db.execute("INSERT INTO messages VALUES(?,?,?,?,?)",(msg.id,chat,i,msg.role,msg.model_dump_json(exclude={"reasoning"})))
            for doc in bundle.sources:
                db.execute("INSERT INTO knowledge(id,chat,kind,name,body,created) VALUES(?,?,?,?,?,?)",(str(uuid4()),chat,doc.kind,doc.name,doc.body,now()))
        return store.conversation(chat)
