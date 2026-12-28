import asyncio
import os
import time
import pytest
from backend import sandbox
from backend.python_tool import python_checks
from backend.tool_registry import ToolFailure

pytestmark=pytest.mark.skipif(not sandbox.wasi_installed(),reason="needs installed Core WASI assets")


def run(code,artifacts=None):
    return asyncio.run(sandbox.run_python({"candidate.py":code},"candidate.py",artifacts or []))


def test_guest_isolation(monkeypatch):
    monkeypatch.setenv("CORE_SESSION","PRIVATE_FIXTURE")
    result=run(r"""
import os, sys, pathlib
assert sys.platform=='wasi'
assert not os.environ
assert 'PRIVATE_FIXTURE' not in repr(sys.argv)
assert sys.stdin.read()==''
for path in ('../secret','/etc/passwd',r'C:\Windows\win.ini','/python/lib/../../../Windows/win.ini'):
    try:
        os.open(path,os.O_RDONLY)
    except OSError:
        pass
    else:
        raise AssertionError('read outside grant')
for path in ('test.txt','../outside','/python/lib/denied.txt','/python/lib/python3.15/denied.txt'):
    try:
        os.open(path,os.O_WRONLY|os.O_CREAT)
    except OSError:
        pass
    else:
        raise AssertionError('real disk write')
try:
    os.symlink('/python/lib','link')
except (AttributeError,NotImplementedError,OSError):
    pass
else:
    raise AssertionError('symlink')
try:
    import socket
    socket.socket().connect(('127.0.0.1',8080))
except (ImportError,AttributeError,NotImplementedError,OSError):
    pass
else:
    raise AssertionError('socket')
try:
    import subprocess
    subprocess.run(['whoami'])
except (ImportError,AttributeError,NotImplementedError,OSError):
    pass
else:
    raise AssertionError('child process')
pathlib.Path('out.txt').write_text('allowed')
pathlib.Path('private.txt').write_text('omit')
print('guest done')
""",["out.txt","missing.txt"])
    assert result.exit_code==0, result.stderr
    assert result.stdout.strip()=="guest done"
    assert result.artifacts=={"out.txt":"allowed"} and result.omitted_artifacts==["missing.txt"]


def test_traversal():
    with pytest.raises(ToolFailure,match="simple filenames"):
        asyncio.run(sandbox.run_python({"../a.py":"pass"},"../a.py",[]))


def test_assertions():
    good="from candidate import square\ndef test_four(): assert square(4)==16, 'wrong square'"
    assert asyncio.run(python_checks("def square(x): return x*x",good,{}))[0]
    ok,detail=asyncio.run(python_checks("def square(x): return x+x",good,{}))
    assert not ok and "wrong square" in detail and "assert square(" in detail
    assert not asyncio.run(python_checks("import os;os._exit(0)","import candidate\nassert False",{}))[0]


def test_output_and_memory_limits():
    assert run("print('x'*5000)").truncated
    with pytest.raises(ToolFailure,match="Output limit"):
        run("print('x'*300000)")
    result=run("x=bytearray(200*1024*1024)")
    assert result.exit_code!=0


def test_cpu_limit_and_cancellation():
    with pytest.raises(ToolFailure):
        run("while True: pass")
    async def cancel():
        job=asyncio.create_task(sandbox.run_python({"main.py":"while True: pass"},"main.py",[]))
        await asyncio.sleep(.2)
        start=time.monotonic()
        job.cancel()
        with pytest.raises(asyncio.CancelledError):
            await job
        assert time.monotonic()-start<3
    asyncio.run(cancel())


def test_temporary_directory_is_virtual():
    result=run("""
import os, tempfile
from pathlib import Path
with tempfile.TemporaryDirectory() as folder:
    path=Path(folder)/'result.txt'
    path.write_text('guest')
    assert path.read_text()=='guest'
    try:
        open(folder+'/../escape.txt','w')
    except PermissionError:
        pass
    else:
        raise AssertionError('traversal')
try:
    path.read_text()
except OSError:
    print('removed')
""")
    assert result.stdout.strip()=="removed",result.stderr
