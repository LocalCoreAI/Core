"""Trusted bootstrap passed to Python inside the container only."""
import ctypes
import json
import os
import resource
import subprocess
import sys
import tempfile
from pathlib import Path


def artifact(path):
    import stat

    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    with os.fdopen(fd, "rb") as file:
        if not stat.S_ISREG(os.fstat(file.fileno()).st_mode):
            raise ValueError("Not a regular file")
        limit = 32000 if path.endswith(".py") else 1200
        data = file.read(limit + 1)
        if len(data) > limit:
            raise ValueError("Artifact too large")
        return data.decode("utf-8")


def bounded_text(file, *, diagnostics=False):
    file.seek(0)
    data = file.read(1801)
    if len(data) <= 1800:
        return data.decode("utf-8", "replace"), False
    if diagnostics:
        # Preserve more than the last traceback when unittest reports several errors.
        file.seek(0)
        log = file.read(65536)
        errors = [line[:140] for line in log.splitlines()
                  if line.startswith((b"FAIL: ", b"ERROR: ")) or
                  (not line.startswith(b" ") and b"Error:" in line)]
        if errors:
            summary = b"\n".join(dict.fromkeys(errors))[:950]
            return (b"[diagnostic summary]\n" + summary + b"\n[tail]\n" + log[-800:]).decode("utf-8", "replace"), True
    file.seek(-1200, os.SEEK_END)
    return (data[:600].decode("utf-8", "replace") + "\n[output shortened]\n" +
            file.read(1200).decode("utf-8", "replace")), True


def main():
    # Block a child of the same UID from reopening the bootstrap's stdout via /proc.
    if ctypes.CDLL(None).prctl(4, 0, 0, 0, 0) != 0:
        raise RuntimeError("Could not protect the bootstrap process")
    payload = json.load(sys.stdin)
    os.mkdir("/scratch/work")
    os.chdir("/scratch/work")
    for name, text in payload["files"].items():
        Path(name).write_text(text, encoding="utf-8")

    def restrict_writes():
        resource.setrlimit(resource.RLIMIT_FSIZE, (65536, 65536))
        resource.setrlimit(resource.RLIMIT_CORE, (0, 0))

    with tempfile.TemporaryFile(dir="/scratch") as stdout, tempfile.TemporaryFile(dir="/scratch") as stderr:
        result = subprocess.run(
            [sys.executable, "-B", "-u", *(["-P"] if payload["entry"] == "barnum_check.py" else []),
             payload["entry"]],
            stdin=subprocess.DEVNULL, stdout=stdout, stderr=stderr,
            env={"PATH": "/usr/local/bin:/usr/bin:/bin", "TMPDIR": "/scratch/work",
                 "HOME": "/scratch/work", "LC_ALL": "C.UTF-8", "PYTHONIOENCODING": "utf-8"},
            check=False, preexec_fn=restrict_writes,
        )
        out, out_cut = bounded_text(stdout)
        err, err_cut = bounded_text(stderr, diagnostics=True)
    outputs = {}
    missing = []
    for name in payload["artifacts"]:
        try:
            value = artifact(name)
            if len(json.dumps({**outputs, name: value}, ensure_ascii=False).encode()) > 40000:
                raise ValueError("Total artifact limit")
            outputs[name] = value
        except (OSError, ValueError):
            missing.append(name)
    print(json.dumps({
        "exit_code": result.returncode, "stdout": out, "stderr": err,
        "truncated": out_cut or err_cut, "artifacts": outputs, "omitted_artifacts": missing,
    }, ensure_ascii=False))


if __name__ == "__main__":
    main()

