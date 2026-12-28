"""Re-evaluate recorded code with the current acceptance harness, without inference."""
import asyncio
import hashlib
import json
from pathlib import Path
import sqlite3
import sys
from time import monotonic
from backend.challenges import CASES,grade
from backend.lab import compare


async def main(name):
    if name not in ("challenge","challenge-paired","challenge-checked"):
        raise ValueError("Unknown run")
    path=Path("build",name,"trials.sqlite3").resolve()
    with sqlite3.connect(path.as_uri()+"?mode=ro",uri=True) as db:
        rows=[v for (s,) in db.execute("SELECT document FROM trials ORDER BY rowid") if (v:=json.loads(s)).get("case")]
    for row in rows:
        case=row["case"]
        assert row["prompt"]==CASES[case][0]
        answer=row.get("answer","")
        row["response_sha256"]=hashlib.sha256(answer.encode()).hexdigest()
        row["original_grade"]=row["success"]
        if case in ("orchard","intervals") and answer and row.get("finish")=="stop":
            started=monotonic()
            ok,detail=await grade(case,answer)
            row["recheck_ms"]=round(1000*(monotonic()-started))
            row["answer_correct"]=ok
            row["success"]=ok and row.get("status","complete")=="complete" and row.get("grade")!="Deadline exceeded"
            row["result"]=("passed" if ok else "entry loop did not advance" if ("advance the snake" in detail or "moving game" in detail)
                           else "temporary directory unsupported" if "temporary directory" in detail
                           else "failed supplied checks" if "AssertionError" in detail else "execution failed")
            print(row["suite"],row["trial"],row["result"],flush=True)
        elif row.get("grade")=="Deadline exceeded":
            row["result"]="deadline"
        if row.get("suite")=="math-core" and row.get("rounds")==0 and row.get("successful_calls")==1:
            row["output_tokens"]=0
            row["input_tokens"]=0
            row["route"]="local calculator without model inference"
        for key in ("answer","prompt","grade","round_log","calls"):
            row.pop(key,None)
    report=dict(rows=rows,comparisons=compare(rows),timing="Original wall times. Recheck durations excluded.")
    Path("docs",name+"-regraded.json").write_text(json.dumps(report,indent=2),encoding="utf8")


if __name__=="__main__":
    asyncio.run(main(sys.argv[1]))
