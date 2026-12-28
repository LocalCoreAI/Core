"""Run-local, versioned text workspaces. Names never resolve to host paths."""
from difflib import unified_diff
from hashlib import sha256
from time import monotonic
import json
import re
from typing import Literal
from uuid import UUID, uuid4
from zipfile import ZipFile, ZIP_DEFLATED

from pydantic import Field
from .contracts import AppError, Contract, VerificationReport
from .tool_registry import Tool, ToolLimits, ToolFailure
from . import sandbox
from .verification import candidate_digest

SAFE = re.compile(r"[A-Za-z0-9][A-Za-z0-9_-]{0,39}\.(py|txt|json|csv|md)\Z")
RESERVED = re.compile(r"(?i)(con|prn|aux|nul|com[0-9]|lpt[0-9]|barnum_check|barnum_tests|evidence|acceptance)\.")


def valid(name):
    return bool(SAFE.fullmatch(name) and not RESERVED.match(name))


def digest(files):
    return sha256(json.dumps(files,sort_keys=True,ensure_ascii=False).encode()).hexdigest()


def criteria(request):
    """Keep user-authored prose separate from example implementations."""
    items = []
    fence = None
    for line in request.splitlines():
        line = line.strip()
        if line.startswith(("~~~", chr(96)*3)):
            if not fence:
                fence = line[:3]
            elif line.startswith(fence):
                fence = None
            continue
        if fence or not line or line.endswith(":"):
            continue
        item = re.sub(r"^(?:[-*+] |\d+[.)] )(?:\[[ xX]\] )?", "", line).strip()
        for clause in re.split(r"(?<=[.!?;])\s+(?=[A-Z])", item):
            if clause and clause not in items:
                items.append(clause[:299]+"…" if len(clause)>300 else clause)
            if len(items)==12:
                return items
    return items


class Workspace:
    def __init__(self, store, run, request, tests, settings):
        from .tool_routing import excludes_files
        self.chat_only = excludes_files(request)
        self.store,self.run=store,run
        self.files={}
        self.last={}
        self.saved=None
        self.events=[]
        self.request=request
        self.tests=tests
        self.budget=dict(settings.agent.model_dump(),output_tokens=settings.max_tokens)
        self.remaining="Create the implementation and run checks."
        self.failures=[]
        self.parent=None
        self.requirements=criteria(request)

    def restore(self,record,parent):
        self.parent=str(parent)
        self.requirements=list(dict.fromkeys(record.get("criteria",[]) + self.requirements))[-16:]
        self.saved=record.get("passing")
        self.update(record["files"].copy())
        self.remaining="Resumed from a previous revision. Rerun all relevant checks."
        self.persist()

    def persist(self):
        if self.chat_only:
            return
        record=dict(version=2,parent=self.parent,criteria=self.requirements,revision=digest(self.files),requirements=self.request,tests=self.tests,budget=self.budget,
                    files=self.files,events=self.events,passing=self.saved,remaining=self.remaining)
        with self.store.connection() as db:
            db.execute("INSERT INTO artifacts VALUES(?,?) ON CONFLICT(run) DO UPDATE SET document=excluded.document",
                       (self.run,json.dumps(record,ensure_ascii=False)))

    def update(self, proposed):
        if (not all(valid(n) for n in proposed) or len(proposed)>12 or
            len(set(k.lower() for k in proposed))!=len(proposed) or
            sum(len(v.encode()) for v in proposed.values())>68000):
            raise ToolFailure("input_limit","Use up to 12 unique flat text files totalling 68 KB.")
        if self.files==proposed:
            return
        self.last,self.files=self.files,proposed
        self.remaining="The latest edit needs checks."
        self.persist()

    def record(self,status,detail,provenance="none",duration=0):
        version=digest(self.files)
        evidence=dict(attempt=len(self.events)+1,sha256=version,status=status,detail=detail[-1800:],
                      provenance=provenance,duration_ms=duration)
        if self.events and all(self.events[-1][k]==evidence[k] for k in ("sha256","status","detail","provenance")):
            return
        self.events.append(evidence)
        if status=="verified" and provenance=="user":
            self.saved=self.files.copy()
            self.remaining="Supplied checks passed. Visual behavior has not been inspected."
        elif status=="failed":
            self.failures.append(re.sub(r"\bline \d+\b","line",detail.strip().split("\n")[-1])[:260])
            self.remaining="Repair the failure and rerun the same checks."
        else:
            self.remaining="Independent behavior checks are outstanding."
        self.persist()

    def capture(self,context):
        if self.chat_only:
            return
        report=context.verification
        code=(report.candidate if report else None) or context.state.get("candidate")
        if not code:
            return
        extras={k:v for k,v in context.state.get("python_files",{}).items()
                if valid(k) and k.lower()!="candidate.py"}
        source={"candidate.py":code}
        for k,v in extras.items():
            if len(source)<12 and k.lower() not in {n.lower() for n in source} and sum(
                len(t.encode()) for t in source.values())+len(v.encode())<=68000:
                source[k]=v
        if len(code.encode())>68000:
            return
        self.update(source)
        if report and report.candidate_sha256==candidate_digest(code):
            status=report.status
            if status=="partially_verified" and report.provenance=="none":
                status="executed"
            self.record(status,report.detail,report.provenance,report.duration_ms)


class Action(Contract):
    operation: Literal["list","read","search","write","patch","diff","compile","run","test","lint"]
    name: str=Field(default="candidate.py",max_length=48)
    text: str=Field(default="",max_length=40000)
    find: str=Field(default="",max_length=6000)
    offset: int=Field(default=0,ge=0,le=68000)


class Result(Contract):
    revision: str
    detail: str
    passed: bool=True


async def operate(args,context):
    workspace=context.state.get("workspace")
    if workspace is None or not valid(args.name):
        raise ToolFailure("invalid_arguments","Choose a flat .py, .txt, .md, .csv or .json filename.")
    op,name=args.operation,args.name
    files=workspace.files
    source=files.get(name)
    def result(text,ok=True):
        return Result(revision=digest(workspace.files)[:16],detail=text[:2400],passed=ok)
    if op=="list":
        return result(json.dumps({n:len(v) for n,v in files.items()}))
    if op=="search":
        if not args.find.strip():
            raise ToolFailure("invalid_arguments","Provide a literal search string in find.")
        return result("\n".join(f"{n}:{i} {line[:180]}" for n,v in files.items()
                          for i,line in enumerate(v.splitlines(),1) if args.find in line) or "No matches.")
    if op=="write":
        if source is not None:
            raise ToolFailure("conflict","File exists. Use patch with a unique exact match.")
        updated=args.text
    elif source is None:
        raise ToolFailure("missing","Create the file with write first.")
    elif op=="read":
        return result(source[args.offset:])
    elif op=="diff":
        return result("".join(unified_diff(workspace.last.get(name,"").splitlines(True),
                    source.splitlines(True),fromfile="before",tofile=name))[args.offset:] or "No changes.")
    elif op=="patch":
        if not args.find or source.count(args.find)!=1 or args.find==args.text:
            raise ToolFailure("conflict","Patch needs one unique unchanged match and a different replacement.")
        updated=source.replace(args.find,args.text,1)
    if op in ("patch","write"):
        workspace.update({**files,name:updated})
        current=workspace.files.get("candidate.py")
        context.verification=VerificationReport(status="untested",method="edit",provenance="none",
            attempt=context.verification_attempts,candidate_sha256=candidate_digest(current) if current else "",
            candidate=current,detail="The workspace changed. Run the checks again.")
        context.state.pop("candidate",None)
        context.checked_answer=None
        return result("Updated "+name+". Run the checks again.")
    if not name.endswith(".py"):
        raise ToolFailure("invalid_arguments","Select a Python module.")
    if context.verification_attempts>=context.settings.agent.verification_attempts:
        raise ToolFailure("budget","Check budget exhausted.")
    if op=="test" and (name!="candidate.py" or not context.trusted_tests):
        raise ToolFailure("invalid_arguments","Attach independent tests for candidate.py before starting the turn.")
    context.verification_attempts+=1
    started=monotonic()
    origin="none"
    if op=="test":
        from .python_tool import python_checks
        ok,detail=await python_checks(source,context.trusted_tests,{k:v for k,v in files.items() if k!=name})
        origin="user"
        status="verified" if ok else "failed"
    else:
        entry=name
        if op in ("compile","lint"):
            entry="barnum_check.py"
            program=f"import ast\ns=open({name!r}).read()\ncompile(s,{name!r},'exec')\n"
            if op=="lint":
                program+="for n in ast.walk(ast.parse(s)):\n if isinstance(n,ast.ExceptHandler) and n.type is None: raise ValueError(f'Bare except at line {n.lineno}')\n"
            files={**files,entry:program}
        run=await sandbox.run_python(files,entry,[])
        ok=run.exit_code==0
        status=("executed" if op=="run" else "syntax_checked") if ok else "failed"
        detail=(run.stderr or run.stdout or ("Completed "+op))[-1600:]
    duration=round((monotonic()-started)*1000,2)
    workspace.record(status,detail,origin,duration)
    context.verification=VerificationReport(status={"syntax_checked":"untested","executed":"partially_verified"}.get(status,status),
        method=op,duration_ms=duration,provenance=origin,attempt=context.verification_attempts,candidate_sha256=candidate_digest(source),
        candidate=source,detail=status+" · "+detail)
    return result(status+" · "+detail,ok)


WORKSPACE=Tool("workspace","Task files",
    "Private in-memory files. Create with write, inspect with list/read/search/diff. Patch replaces one literal find with text. Compile checks syntax, lint also rejects bare except, run executes, test runs attached checks on candidate.py.",
    Action,Result,operate,permission="sandbox_python",availability=sandbox.availability,
    limits=ToolLimits(timeout=22,argument_bytes=80000,result_bytes=12000),success=lambda r:r.passed,
    hint=re.compile(r"\bworkspace\b",re.I),activity="Working on task files")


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
