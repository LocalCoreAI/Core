"""Windows worker peak sampling from the parent. Run with PolyStrata's psutil venv."""
import json
from pathlib import Path
import os
import subprocess
import sys
import time
import psutil

rows=[]
for i in range(3):
    started=time.monotonic()
    child=subprocess.Popen([sys.executable,"-I","-B","backend/wasi_worker.py"], stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,env={"SystemRoot":os.environ["SystemRoot"],"RAYON_NUM_THREADS":"3"},
        creationflags=subprocess.CREATE_NO_WINDOW)
    child.stdin.write(json.dumps(dict(files={"sample.py":"print(sum(range(1000)))"},entry="sample.py",artifacts=[])).encode())
    child.stdin.close()
    process=psutil.Process(child.pid)
    peak=0
    while child.poll() is None:
        try:
            peak=max(peak,sum(p.memory_info().rss for p in [process,*process.children(recursive=True)]))
        except psutil.NoSuchProcess:
            pass
        time.sleep(.01)
    elapsed=time.monotonic()-started
    result=json.load(child.stdout)
    assert not child.returncode and not result["exit_code"] and result["stdout"].strip()=="499500"
    rows.append(dict(trial=i+1,elapsed_ms=round(elapsed*1000),peak_sampled_working_set_mib=round(peak/1048576,1),correct=True))
Path("docs/wasi-cost.json").write_text(json.dumps(rows,indent=2))
print(rows)
