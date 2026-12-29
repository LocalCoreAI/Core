"""Task files from chats made before Core had its own space. They can be read, reviewed and exported, never changed."""
from difflib import unified_diff
from hashlib import sha256
import json
import re
from uuid import UUID, uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from pydantic import Field
from .contracts import AppError, Contract

SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}\.(py|txt|json|csv|md)\Z")
RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9]|barnum_check|barnum_tests|evidence|acceptance)\.")


def valid(name):
    return bool(SAFE.fullmatch(name) and not RESERVED.match(name))


def digest(files):
    return sha256(json.dumps(files,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def load_workspace(store,chat,run):
    with store.connection() as db:
        row=db.execute("SELECT a.document FROM artifacts a JOIN messages m ON a.run=m.id WHERE a.run=? AND m.conversation_id=?",
                       (str(run),str(chat))).fetchone()
    if not row:
        raise AppError("No artifact is available for this turn.",404)
    return json.loads(row[0])

class Review(Contract):
    revision: str = Field(pattern="^[0-9a-f]{64}$")
    index: int = Field(ge=0,lt=16)
    reviewed: bool


def changes(record):
    baseline = record.get("passing")
    if not baseline:
        return {}
    current = record["files"]
    result = {}
    for name in sorted(set(current) | set(baseline)):
        if current.get(name)==baseline.get(name):
            continue
        before = baseline.get(name,"").splitlines(True)
        after = current.get(name,"").splitlines(True)
        # Bound SequenceMatcher cost on large repetitive inputs.
        if len(before)*len(after)>1_000_000 or max(len(before),len(after))>5000:
            result[name]="Large change. Compare the two files in the exported ZIP."
            continue
        lines = unified_diff(before,after,"passing/"+name if name in baseline else "/dev/null",
                             name if name in current else "/dev/null")
        result[name]="".join(line if line.endswith("\n") else line+"\n\\ No newline at end of file\n"
                             for line in lines) or ("Empty file added" if name in current else "Empty file removed")
    return result


def routes(app,store):
    @app.get("/api/conversations/{chat}/artifacts/{run}/inspect")
    def details(chat:UUID,run:UUID):
        record=load_workspace(store,chat,run)
        return dict(record,changes=changes(record))

    @app.post("/api/conversations/{chat}/artifacts/{run}/review")
    def review(chat:UUID,run:UUID,request:Review):
        with store.connection() as db:
            db.execute("BEGIN IMMEDIATE")
            row=db.execute("""SELECT a.document, json_extract(m.document,'$.status')
                FROM artifacts a JOIN messages m ON a.run=m.id WHERE a.run=? AND m.conversation_id=?""",
                (str(run),str(chat))).fetchone()
            if not row:
                raise AppError("This task is unavailable.",404)
            record=json.loads(row[0])
            if (row[1]=="running" or request.revision!=digest(record["files"])
                    or request.index>=len(record.get("criteria",[]))):
                raise AppError("Reopen this task to review the current files.",409)
            reviewed=set(record.get("reviewed",[]))
            (reviewed.add if request.reviewed else reviewed.discard)(request.index)
            record["reviewed"]=sorted(reviewed)
            db.execute("UPDATE artifacts SET document=? WHERE run=?",(json.dumps(record),str(run)))
        return record["reviewed"]

    @app.get("/api/conversations/{chat}/artifacts/{run}")
    async def inspect(chat:UUID,run:UUID):
        return load_workspace(store,chat,run)

    @app.post("/api/conversations/{chat}/artifacts/{run}/export")
    async def export(chat:UUID,run:UUID):
        record=load_workspace(store,chat,run)
        folder=store.path.parent/"exports"
        folder.mkdir(exist_ok=True)
        if folder.is_symlink() or folder.resolve().parent!=store.path.parent.resolve():
            raise AppError("Use a local export folder.",409)
        path=folder/f"Core-{uuid4().hex[:12]}.zip"
        with ZipFile(path,"x",compression=ZIP_DEFLATED) as archive:
            for prefix,items in (("",record.pop("files")),("passing/",record.pop("passing") or {})):
                for name,source in items.items():
                    if valid(name):
                        archive.writestr(prefix+name,source)
            if record.get("tests"):
                archive.writestr("acceptance.py",record.pop("tests"))
            archive.writestr("evidence.json",json.dumps(record,indent=2))
        return {"directory":str(path)}
