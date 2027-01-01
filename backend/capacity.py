"""Read-only host snapshots and managed configuration estimates."""
import ctypes
import json
import sys


def memory():
    if sys.platform != "win32":
        return {}
    class MemoryStatus(ctypes.Structure):
        _fields_ = [("length",ctypes.c_uint32),("load",ctypes.c_uint32)] + [
            (field,ctypes.c_uint64) for field in ("physical","available","page","free_page",
                                                     "virtual","free_virtual","extended")]
    info=MemoryStatus()
    info.length=ctypes.sizeof(info)
    if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(info)):
        return {}
    return {"available_ram_mib":info.available//1048576, "physical_ram_mib":info.physical//1048576}


def profile_notes(terminal, choices):
    from .engine_profiles import config_filename, ram_mib, tuned
    info=memory()
    notes={}
    for n in choices:
        try:
            config=json.loads((terminal/config_filename(n)).read_bytes())
            args=tuned(config)["args"]
            if int(args[args.index("--max-context")+1])!=n:
                continue
            reserve=int(args[args.index("--vram-reserve-mib")+1])
            if reserve<0:
                continue
            parts=[f"Configured GPU reserve {reserve} MiB."]
            if "available_ram_mib" in info:
                free=info["available_ram_mib"]
                parts.append(f"{free:,} MiB system RAM available with the current model loaded.")
                if free<3072:
                    parts.append("Low memory. Defer increases until more memory is available.")
            cache=ram_mib(args,n)
            if cache:
                parts.append(f"Reserves about {cache/1024:.1f} GB of system RAM for the chat while loaded. "
                             "An empty chat takes no extra GPU memory.")
                if "--basinkv" in args:
                    parts.append("BasinKV reads the most relevant parts of a long chat, so a count over the whole text can miss items.")
                else:
                    parts.append("Reading stays exact.")
                if "available_ram_mib" in info and info["available_ram_mib"]<cache:
                    parts.append("Close other apps first. Free memory is below that now.")
            elif "--basinkv" in args:
                if n==32768 and config["model_name"].startswith("qwen4-35b-a3b-ud-iq4_xs"):
                    parts.append("Estimated BasinKV cache alone ≈67 MiB GPU and 358 MiB pinned RAM from a local 32K run.")
                parts.append("BasinKV keeps a subset on the GPU and uses host memory for older tokens.")
            else:
                parts.append("Whole KV cache. Longer inputs can displace experts to RAM or disk.")
            if not cache:
                parts.append("Local 8K and 32K runs left about 9 GiB of experts outside VRAM. Total headroom varies with other applications.")
            notes[n]=" ".join(parts)
        except (KeyError,IndexError,TypeError,ValueError,OSError,AttributeError):
            continue
    return notes
