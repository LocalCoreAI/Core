"""Trusted single-use host. Guest code and arguments go only to WebAssembly."""
import ctypes
import hashlib
import json
import os
from pathlib import Path
import sys


def restrict():
    # Job extended limit structure offsets are for Windows x64.
    if os.name!="nt" or ctypes.sizeof(ctypes.c_void_p)!=8:
        raise RuntimeError("Unsupported worker platform")
    api=ctypes.WinDLL("kernel32",use_last_error=True)
    api.CreateJobObjectW.restype=ctypes.c_void_p
    api.GetCurrentProcess.restype=ctypes.c_void_p
    job=ctypes.c_void_p(api.CreateJobObjectW(None,None))
    limits=ctypes.create_string_buffer(144)
    ctypes.c_int64.from_buffer(limits,0).value=12*10_000_000
    ctypes.c_uint32.from_buffer(limits,16).value=0x2|0x8|0x100
    ctypes.c_uint32.from_buffer(limits,40).value=1
    ctypes.c_uint64.from_buffer(limits,112).value=512<<20
    if not job or not api.SetInformationJobObject(job,9,limits,144) or not api.AssignProcessToJobObject(
            job,ctypes.c_void_p(api.GetCurrentProcess())):
        raise RuntimeError("Worker resource control unavailable")


def main():
    restrict()
    os.environ["RAYON_NUM_THREADS"]="3"
    base=Path(__file__).resolve().parents[1]
    assets=base/"isolation"
    if not assets.is_dir():
        assets=base/"build"
    wasm=assets/"wasi/python.wasm"
    dll=assets/"worker/wasmtime/win32-x86_64/_wasmtime.dll"
    for path,digest in [(wasm,"dd076791fb6d1286a5dfe105852dfb3367e10562de68ca0a618e615625cdf636"),
                        (dll,"f16bb1d2d866d927d62f39fc316a74eb1fbc16be6e203436872e99b30c57ab56")]:
        with path.open("rb") as f:
            if hashlib.file_digest(f,"sha256").hexdigest()!=digest:
                raise RuntimeError("Worker integrity check failed")
    sys.path.insert(0,str(assets/"worker"))
    import wasmtime as wasmrt
    config=wasmrt.Config()
    config.consume_fuel=True
    config.cranelift_opt_level="none"
    engine=wasmrt.Engine(config)
    module=wasmrt.Module.from_file(engine,str(wasm))
    store=wasmrt.Store(engine)
    store.set_limits(memory_size=128<<20,instances=1,memories=1,tables=1)
    store.set_fuel(20_000_000_000)
    wasi=wasmrt.WasiConfig()
    payload=json.loads(sys.stdin.buffer.read(80001))
    payload["marker"]=os.urandom(20).hex()
    guest=Path(__file__).with_name("wasi_guest.txt").read_text(encoding="utf8")
    wasi.argv=["python","-B","-S","-c",guest,json.dumps(payload,ensure_ascii=False)]
    wasi.env=[("PYTHONHOME","/python")]
    wasi.preopen_dir(str(assets/"wasi/lib"),"/python/lib",fs_mutable=False)
    out,err=bytearray(),bytearray()
    def capture(target,block):
        if len(target)+len(block)>131072:
            os._exit(73)
        target.extend(block)
    wasi.stdout_custom=lambda b:capture(out,b)
    wasi.stderr_custom=lambda b:capture(err,b)
    store.set_wasi(wasi)
    linker=wasmrt.Linker(engine)
    linker.define_wasi()
    instance=linker.instantiate(store,module)
    code=0
    try:
        instance.exports(store)["_start"](store)
    except wasmrt.ExitTrap as exit:
        code=exit.code
    except wasmrt.Trap:
        sys.exit(74)
    output,marker,raw=out.decode("utf8","replace").rpartition("\n"+payload["marker"])
    artifacts={}
    if marker:
        values=json.loads(raw)
        artifacts={k:v for k,v in values.items() if k in payload["artifacts"] and
                   isinstance(v,str) and len(v.encode())<=(32000 if k.endswith(".py") else 1200)}
    else:
        code=1
        output=raw
        err.extend(b"\nGuest stopped before completing the run.")
    stderr=err.decode("utf8","replace")
    print(json.dumps(dict(exit_code=code, stdout=output[:1800],stderr=stderr[-1800:],
                          truncated=len(output)>1800 or len(stderr)>1800,artifacts=artifacts,
                          omitted_artifacts=[n for n in payload["artifacts"] if n not in artifacts])))


if __name__=="__main__":
    main()
