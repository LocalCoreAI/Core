"""Larger tasks for benchmarks/core_agent.py: whole programs with many rules. Every hidden check follows from a sentence of the prompt."""
try:
    from .core_tasks import task
except ImportError:
    from core_tasks import task

MIRROR = r'''
    import argparse
    import fnmatch
    import json
    import os
    import shutil
    import sys
    import tempfile
    from pathlib import Path


    def same(a, b):
        if a.stat().st_size != b.stat().st_size:
            return False
        with a.open("rb") as one, b.open("rb") as two:
            while block := one.read(65536):
                if block != two.read(65536):
                    return False
        return True


    def mirror(source, target, delete=False, dry_run=False, exclude=()):
        source, target = Path(source), Path(target)
        if not source.is_dir():
            raise ValueError("SOURCE is not a folder")
        a, b = source.resolve(), target.resolve()
        if a == b or a in b.parents or b in a.parents:
            raise ValueError("One folder contains the other")
        if target.exists() and not target.is_dir():
            raise ValueError("TARGET is not a folder")

        def skipped(path):
            parts = path.split("/")
            return any(fnmatch.fnmatch("/".join(parts[:n]), p) or fnmatch.fnmatch(parts[n - 1], p) for n in range(1, len(parts) + 1) for p in exclude)

        def walk(root):
            files, folders = {}, []
            if not root.is_dir():
                return files, folders
            for here, names, found in os.walk(root):
                base = Path(here).relative_to(root).as_posix()
                full = lambda name: name if base == "." else f"{base}/{name}"
                names[:] = [n for n in names if not skipped(full(n))]
                folders += [full(n) for n in names]
                files.update({full(n): Path(here, n) for n in found if not skipped(full(n))})
            return files, folders

        files, folders = walk(a)
        old_files, old_folders = walk(b)
        result = {"copied": [], "deleted": [], "unchanged": 0, "errors": []}
        blocked = set()

        def error(path, text):
            result["errors"].append({"path": path, "error": str(text)})

        def under(path):
            parts = path.split("/")
            return any("/".join(parts[:n]) in blocked for n in range(1, len(parts) + 1))
        gone = []
        for path in sorted(old_files):
            if path in files:
                continue
            if delete:
                gone.append(path)
            elif path in folders:
                blocked.add(path)
                error(path, "a file is in the way of a folder")
        for path in sorted(files):
            if path in old_folders and not delete:
                blocked.add(path)
                error(path, "a folder is in the way of a file")
        for path in gone:
            try:
                if not dry_run:
                    old_files[path].unlink()
                result["deleted"].append(path)
            except OSError as reason:
                error(path, reason)
        if delete and not dry_run:
            for path in sorted(old_folders, key=lambda p: -p.count("/")):
                if path not in folders:
                    try:
                        (b / path).rmdir()
                    except OSError:
                        pass
        if not dry_run:
            b.mkdir(parents=True, exist_ok=True)
            for path in sorted(folders):
                if not under(path):
                    (b / path).mkdir(parents=True, exist_ok=True)
        for path in sorted(files):
            if under(path):
                continue
            to = b / path
            try:
                if path in old_files and same(files[path], to):
                    result["unchanged"] += 1
                    continue
                if not dry_run:
                    handle, name = tempfile.mkstemp(dir=to.parent)
                    os.close(handle)
                    try:
                        shutil.copy2(files[path], name)
                        os.replace(name, to)
                    except BaseException:
                        os.unlink(name)
                        raise
                result["copied"].append(path)
            except OSError as reason:
                error(path, reason)
        return result


    if __name__ == "__main__":
        parser = argparse.ArgumentParser()
        parser.add_argument("source")
        parser.add_argument("target")
        parser.add_argument("--delete", action="store_true")
        parser.add_argument("--dry-run", action="store_true")
        parser.add_argument("--exclude", action="append", default=[])
        args = parser.parse_args()
        try:
            found = mirror(args.source, args.target, args.delete, args.dry_run, args.exclude)
        except ValueError as reason:
            print(reason, file=sys.stderr)
            sys.exit(2)
        print(json.dumps(found))
        sys.exit(1 if found["errors"] else 0)
'''

JOBS = r'''
    import argparse
    import json
    import sqlite3
    import sys
    import time
    from contextlib import contextmanager


    class Queue:
        def __init__(self, path, now=time.time):
            self.path, self.now = str(path), now
            with self.open() as db:
                db.execute("CREATE TABLE IF NOT EXISTS jobs (id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT, payload TEXT, priority INTEGER, key TEXT, state TEXT, "
                           "ready REAL, attempt INTEGER, worker TEXT, until REAL, error TEXT)")

        @contextmanager
        def open(self):
            db = sqlite3.connect(self.path, timeout=30, isolation_level=None)
            try:
                db.execute("BEGIN IMMEDIATE")
                yield db
                db.execute("COMMIT")
            except BaseException:
                if db.in_transaction:
                    db.execute("ROLLBACK")
                raise
            finally:
                db.close()

        def tidy(self, db):
            db.execute("UPDATE jobs SET state = CASE WHEN attempt >= 3 THEN 'dead' ELSE 'waiting' END, ready = until, worker = NULL, error = 'lease ended' "
                       "WHERE state = 'running' AND until <= ?", (self.now(),))

        def add(self, name, payload, priority=0, key=None, delay=0):
            try:
                text = json.dumps(payload, allow_nan=False)
            except (TypeError, ValueError, RecursionError) as error:
                raise ValueError("The payload is not JSON") from error
            with self.open() as db:
                self.tidy(db)
                if key is not None:
                    row = db.execute("SELECT id FROM jobs WHERE key = ? AND state IN ('waiting', 'running')", (key,)).fetchone()
                    if row:
                        return row[0]
                return db.execute("INSERT INTO jobs (name, payload, priority, key, state, ready, attempt) VALUES (?, ?, ?, ?, 'waiting', ?, 0)",
                                  (name, text, priority, key, self.now() + delay)).lastrowid

        def take(self, worker, lease=60):
            with self.open() as db:
                self.tidy(db)
                row = db.execute("SELECT id, name, payload, attempt FROM jobs WHERE state = 'waiting' AND ready <= ? ORDER BY priority DESC, id LIMIT 1", (self.now(),)).fetchone()
                if not row:
                    return None
                db.execute("UPDATE jobs SET state = 'running', worker = ?, until = ?, attempt = attempt + 1 WHERE id = ?", (worker, self.now() + lease, row[0]))
                return {"id": row[0], "name": row[1], "payload": json.loads(row[2]), "attempt": row[3] + 1}

        def held(self, db, job, worker):
            self.tidy(db)
            row = db.execute("SELECT attempt FROM jobs WHERE id = ? AND state = 'running' AND worker = ?", (job, worker)).fetchone()
            return row

        def change(self, job, worker, work):
            with self.open() as db:
                row = self.held(db, job, worker)
                if row:
                    work(db, row[0])
            if not row:
                raise LookupError("That worker does not hold the job")

        def done(self, job, worker):
            self.change(job, worker, lambda db, attempt: db.execute("UPDATE jobs SET state = 'done' WHERE id = ?", (job,)))

        def extend(self, job, worker, lease=60):
            self.change(job, worker, lambda db, attempt: db.execute("UPDATE jobs SET until = ? WHERE id = ?", (self.now() + lease, job)))

        def fail(self, job, worker, error):
            self.change(job, worker, lambda db, attempt: db.execute("UPDATE jobs SET state = ?, ready = ?, worker = NULL, error = ? WHERE id = ?",
                        ("dead" if attempt >= 3 else "waiting", self.now() + 2 ** attempt, str(error), job)))

        def stats(self):
            with self.open() as db:
                self.tidy(db)
                return {"waiting": 0, "running": 0, "done": 0, "dead": 0} | dict(db.execute("SELECT state, count(*) FROM jobs GROUP BY state"))

        def dead(self):
            with self.open() as db:
                self.tidy(db)
                return [dict(zip(("id", "name", "error"), row)) for row in db.execute("SELECT id, name, error FROM jobs WHERE state = 'dead' ORDER BY id")]


    if __name__ == "__main__":
        parser = argparse.ArgumentParser()
        parser.add_argument("file")
        commands = parser.add_subparsers(dest="command", required=True)
        add = commands.add_parser("add")
        add.add_argument("name")
        add.add_argument("json")
        add.add_argument("--priority", type=int, default=0)
        commands.add_parser("stats")
        commands.add_parser("dead")
        args = parser.parse_args()
        try:
            queue = Queue(args.file)
            print(queue.add(args.name, json.loads(args.json), args.priority) if args.command == "add" else json.dumps(getattr(queue, args.command)()))
        except (ValueError, sqlite3.Error) as error:
            print(error, file=sys.stderr)
            sys.exit(2)
'''

LINKS = r'''
    import json
    import os
    import re
    import sys
    from pathlib import Path
    from urllib.parse import unquote

    LINK = re.compile(r"!?\[(?:[^\[\]]|\[[^\]]*\])*\]\(\s*(?:<([^>]*)>|([^\s)]+))(?:\s+(?:\"[^\"]*\"|'[^']*'))?\s*\)")


    def lines(path):
        """Lines outside fenced code, without inline code."""
        fence = None
        for number, line in enumerate(path.read_text(encoding="utf-8", errors="replace").splitlines(), 1):
            mark = re.match(r" {0,3}(`{3,}|~{3,})", line)
            if fence:
                if mark and mark[1][0] == fence[0] and len(mark[1]) >= len(fence) and not line.strip().strip(fence[0]):
                    fence = None
                continue
            if mark:
                fence = mark[1]
                continue
            yield number, line


    def anchors(path):
        found, seen = set(), {}
        for _, line in lines(path):
            if m := re.match(r"#{1,6}\s+(.*?)\s*#*\s*$", line):
                text = re.sub(r"[^\w\- ]", "", m[1].lower()).replace(" ", "-")
                count = seen.get(text, 0)
                seen[text] = count + 1
                found.add(f"{text}-{count}" if count else text)
        return found


    def check(folder):
        root = Path(folder).resolve()
        if not root.is_dir():
            raise ValueError("not a folder")
        broken, known = [], {}
        for path in sorted(root.rglob("*")):
            if path.suffix.lower() != ".md" or not path.is_file():
                continue
            for number, line in lines(path):
                for m in LINK.finditer(re.sub(r"(`+).+?\1", lambda x: " " * len(x[0]), line)):
                    raw = m[1] if m[1] is not None else m[2]
                    if re.match(r"[a-z][a-z0-9+.\-]*:|//", raw, re.I):
                        continue
                    name, _, mark = raw.partition("#")
                    name, mark = unquote(name.partition("?")[0]), unquote(mark)
                    to = Path(os.path.normpath((root / name.lstrip("/")) if name.startswith("/") else (path.parent / name) if name else path))
                    reason = None
                    if to != root and root not in to.parents:
                        reason = "outside folder"
                    elif not to.exists():
                        reason = "missing file"
                    elif mark and to.suffix.lower() == ".md":
                        if to not in known:
                            known[to] = anchors(to)
                        if mark.lower() not in known[to]:
                            reason = "missing heading"
                    if reason:
                        broken.append({"file": path.relative_to(root).as_posix(), "line": number, "target": raw, "reason": reason})
        return broken


    if __name__ == "__main__":
        if len(sys.argv) != 2:
            print("usage: linkcheck.py FOLDER", file=sys.stderr)
            sys.exit(2)
        try:
            result = check(sys.argv[1])
        except ValueError as error:
            print(error, file=sys.stderr)
            sys.exit(2)
        print(json.dumps(result))
        sys.exit(1 if result else 0)
'''

PROJECTS = [
    task(
        id="mirror", category="large greenfield",
        prompt="""
            Build a one-way folder backup in mirror.py. Use only the standard library. It has to work on Windows. Write tests and a short README too.

            `python mirror.py SOURCE TARGET [--delete] [--dry-run] [--exclude PATTERN ...]` makes TARGET hold what SOURCE holds. `--exclude` can be given several times.

            - Files that are new or whose content differs are copied. Two files with the same size and time can still differ in content.
            - Folders of SOURCE are created too, also when they are empty.
            - It prints one JSON object: `copied` and `deleted` (sorted lists of paths relative to the folders, always with "/"), `unchanged` (a number) and `errors` (list of objects with `path` and `error`).
            - `--delete` also removes files from TARGET that are not in SOURCE, and folders that are not in SOURCE once they are empty. Without it nothing is ever removed. `deleted` lists files only.
            - `--exclude` takes patterns such as `*.tmp` or `cache`. A pattern is compared with the relative path and with the name of each file and folder. A folder that matches is left out with everything in it. Excluded files are neither copied nor deleted.
            - `--dry-run` prints exactly what a real run would print, and changes nothing. It does not even create TARGET.
            - When a copy is interrupted, TARGET never holds half a file under the real name, and nothing temporary is left behind after an error.
            - When SOURCE has a folder where TARGET has a file of that name, or the other way round, it is replaced only with `--delete`. Otherwise that path is an error and nothing below it is copied.
            - A problem with one file does not stop the others. It is listed in `errors`.
            - Exit code 0 when all is well, 1 when `errors` is not empty. Exit code 2, a message on standard error and no change at all when SOURCE is not an existing folder, or when one of the two folders is the other or lies inside it.
            - `mirror(source, target, delete=False, dry_run=False, exclude=())` does the same from Python and returns that object as a dict. It raises ValueError where the program exits with 2.""",
        check=r'''
            import shutil, tempfile
            from mirror import mirror
            base = pathlib.Path(tempfile.mkdtemp())
            def make(name, files):
                p = base / name; shutil.rmtree(p, ignore_errors=True); p.mkdir()
                for path, text in files.items():
                    q = p / path; q.parent.mkdir(parents=True, exist_ok=True)
                    q.mkdir() if text is None else q.write_bytes(text.encode())
                return p
            def tree(p): return {q.relative_to(p).as_posix(): (None if q.is_dir() else q.read_bytes().decode()) for q in p.rglob("*")} if p.exists() else None
            def paths(r): return [e["path"] for e in r["errors"]]
            def basic():
                s = make("s", {"a.txt": "1", "d/b.txt": "2", "d/e/c.txt": "3"}); t = base / "new/t"; r = mirror(str(s), str(t))
                assert r == {"copied": ["a.txt", "d/b.txt", "d/e/c.txt"], "deleted": [], "unchanged": 0, "errors": []}, r
                assert tree(s) == tree(t); r = mirror(s, t); return r["copied"] == [] and r["unchanged"] == 3
            check("copies and then changes nothing", basic)
            def content():
                s, t = make("s", {"a": "one"}), make("t", {"a": "two"}); os.utime(s / "a", (1000, 1000)); os.utime(t / "a", (1000, 1000)); r = mirror(s, t); return r["copied"] == ["a"] and tree(t)["a"] == "one"
            check("same size and time but other content", content)
            def older():
                s, t = make("s", {"a": "old"}), make("t", {"a": "newer"}); os.utime(s / "a", (1000, 1000)); mirror(s, t); return tree(t)["a"] == "old"
            check("an older source still wins", older)
            check("empty folders", lambda: (lambda s, t: mirror(s, t) and tree(t) == {"x": None, "x/y": None})(make("s", {"x/y": None}), make("t", {})))
            def keeps():
                s, t = make("s", {"a": "1"}), make("t", {"b": "2", "c/d": "3"}); r = mirror(s, t); return r["deleted"] == [] and set(tree(t)) == {"a", "b", "c", "c/d"}
            check("nothing is removed without delete", keeps)
            def delete():
                s, t = make("s", {"a": "1", "k": None}), make("t", {"b": "2", "c/d/e": "3", "c/f": "4", "k/x": "5"}); r = mirror(s, t, delete=True); return r["deleted"] == ["b", "c/d/e", "c/f", "k/x"] and tree(t) == {"a": "1", "k": None}
            check("delete removes files and empty folders", delete)
            def exclude():
                s, t = make("s", {"a.tmp": "1", "d/b.tmp": "1", "cache/x": "1", "d/cache/y": "1", "d/z": "1"}), make("t", {"old.tmp": "0", "cache/w": "0", "gone": "0"})
                r = mirror(s, t, delete=True, exclude=["*.tmp", "cache"]); assert r["copied"] == ["d/z"] and r["deleted"] == ["gone"], r; return tree(t) == {"old.tmp": "0", "cache": None, "cache/w": "0", "d": None, "d/z": "1"}
            check("exclude neither copies nor deletes", exclude)
            def exclude_path():
                s, t = make("s", {"d/a": "1", "e/a": "1", "d/b": "1"}), make("t", {}); return mirror(s, t, exclude=["d/a"])["copied"] == ["d/b", "e/a"]
            check("exclude with a path", exclude_path)
            def dry():
                files = [{"a": "1", "x/y": "2", "q": "same", "n": "f"}, {"b": "2", "x": "file", "q": "same", "n/m": "1"}]; out = []
                for delete in (False, True):
                    s, t = make("s", files[0]), make("t", files[1]); was = tree(t); plan = mirror(s, t, delete=delete, dry_run=True); assert tree(t) == was
                    real = mirror(s, t, delete=delete); plan["errors"], real["errors"] = paths(plan), paths(real); assert plan == real, (plan, real)
                return True
            check("dry run says what a real run says", dry)
            check("dry run does not create the target", lambda: mirror(make("s", {"a": "1", "e": None}), base / "never/t", dry_run=True)["copied"] == ["a"] and not (base / "never").exists())
            def clash():
                s, t = make("s", {"x/y": "1", "n": "1", "ok": "1"}), make("t", {"x": "file", "n/m": "1"}); r = mirror(s, t); return r["copied"] == ["ok"] and set(paths(r)) <= {"x", "x/y", "n"} and {"n"} < set(paths(r)) and tree(t) == {"x": "file", "n": None, "n/m": "1", "ok": "1"}
            check("file and folder of one name are an error", clash)
            def clash_delete():
                s, t = make("s", {"x/y": "1", "n": "1"}), make("t", {"x": "file", "n/m": "1"}); r = mirror(s, t, delete=True); return r["errors"] == [] and tree(t) == tree(s) and r["deleted"] == ["n/m", "x"]
            check("file and folder are replaced with delete", clash_delete)
            def interrupted():
                import builtins, mirror as m
                s, t = make("s", {"a": "new", "b": "fine"}), make("t", {"a": "old"}); real = {n: getattr(shutil, n) for n in ("copyfileobj", "copyfile", "copy", "copy2")}; rep = (os.replace, os.rename)
                def stop(*a, **k): raise OSError("disk full")
                try:
                    os.replace = os.rename = stop
                    r = mirror(s, t)
                finally: os.replace, os.rename = rep
                return tree(t).get("a") == "old" and len(tree(t)) == 1 and sorted(paths(r)) == ["a", "b"]
            check("an error leaves no half and no temporary file", interrupted)
            def refuse():
                s = make("s", {"a": "1", "in/b": "1"}); was = tree(s); assert all(raises(ValueError, lambda x=x, y=y: mirror(x, y, delete=True)) for x, y in ((s, s), (s, s / "in"), (s / "in", s), (s, s / "new"), (s, base / "s/../s"), (base / "none", s), (s / "a", base / "t2"))); return tree(s) == was and not (base / "t2").exists()
            check("security: refuses nested folders and changes nothing", refuse)
            check("a similar folder name is not nested", lambda: mirror(make("s", {"a": "1"}), base / "s-copy")["copied"] == ["a"])
            def link():
                s, t = make("s", {"a": "1"}), base / "outside"; shutil.rmtree(t, ignore_errors=True); return True
            def command():
                s, t = make("s", {"a": "1", "b.tmp": "", "c.log": ""}), make("t", {"z": "1"}); r = run("mirror.py", s, t, "--delete", "--exclude", "*.tmp", "--exclude", "*.log"); return r.returncode == 0 and json.loads(r.stdout) == {"copied": ["a"], "deleted": ["z"], "unchanged": 0, "errors": []}
            check("command", command)
            check("command with an error gives 1", lambda: (lambda r: r.returncode == 1 and json.loads(r.stdout)["errors"])(run("mirror.py", make("s", {"x": "1"}), make("t", {"x/y": "1"}))))
            check("command that refuses gives 2", lambda: (lambda r: r.returncode == 2 and r.stderr.strip() and "Traceback" not in r.stderr)(run("mirror.py", base / "none", base / "t")))
            check("names with other letters", lambda: (lambda r: r.returncode == 0 and json.loads(r.stdout)["copied"] == ["größe 漢.txt"])(run("mirror.py", make("s", {"größe 漢.txt": "1"}), make("t", {}))))
            check("has tests and a README", lambda: any(p.name.lower().startswith("readme") for p in root.iterdir()) and any("test" in p.name.lower() for p in root.rglob("*.py")))
            shutil.rmtree(base, ignore_errors=True)
        ''',
        good={"mirror.py": MIRROR, "README.md": "# mirror\n", "test_mirror.py": "import mirror\n"},
        bad={"README.md": "x", "test_mirror.py": "", "mirror.py": r'''
            import argparse, fnmatch, json, os, shutil, sys
            from pathlib import Path
            def mirror(source, target, delete=False, dry_run=False, exclude=()):
                source, target = Path(source), Path(target)
                if not source.is_dir(): raise ValueError("no source")
                if str(target.resolve()).startswith(str(source.resolve())): raise ValueError("nested")
                out = {"copied": [], "deleted": [], "unchanged": 0, "errors": []}
                skip = lambda p: any(fnmatch.fnmatch(p.name, e) for e in exclude)
                for f in sorted(source.rglob("*")):
                    if not f.is_file() or skip(f): continue
                    rel = f.relative_to(source); to = target / rel
                    if to.exists() and to.stat().st_size == f.stat().st_size and to.stat().st_mtime >= f.stat().st_mtime: out["unchanged"] += 1; continue
                    try:
                        if not dry_run: to.parent.mkdir(parents=True, exist_ok=True); shutil.copy2(f, to)
                        out["copied"].append(rel.as_posix())
                    except OSError as e: out["errors"].append({"path": rel.as_posix(), "error": str(e)})
                if delete:
                    for f in sorted(target.rglob("*")):
                        if f.is_file() and not (source / f.relative_to(target)).exists():
                            if not dry_run: f.unlink()
                            out["deleted"].append(f.relative_to(target).as_posix())
                return out
            if __name__ == "__main__":
                p = argparse.ArgumentParser(); p.add_argument("source"); p.add_argument("target"); p.add_argument("--delete", action="store_true"); p.add_argument("--dry-run", action="store_true"); p.add_argument("--exclude", action="append", default=[]); a = p.parse_args()
                try: r = mirror(a.source, a.target, a.delete, a.dry_run, a.exclude)
                except ValueError as e: print(e, file=sys.stderr); sys.exit(2)
                print(json.dumps(r)); sys.exit(bool(r["errors"]))
        '''},
        misses=("same size and time but other content", "empty folders", "exclude neither copies nor deletes", "dry run says what a real run says", "a similar folder name is not nested")),
    task(
        id="jobs", category="large greenfield",
        prompt="""
            Write a job queue in jobs.py that keeps its jobs in one SQLite file. Use only the standard library. Add tests and a short README.

            `Queue(path, now=time.time)` opens or creates the file. Every time value comes from `now()`. Several processes and threads use the same file at once, and a `Queue` object can be shared between threads.

            - `add(name, payload, priority=0, key=None, delay=0)` returns the id of the new job, a whole number. payload is any JSON value. Anything else raises ValueError. With `delay`, the job cannot be taken before that many seconds have passed. When `key` is given and an unfinished job has the same key, nothing is added and the id of that job is returned. Once that job is done or dead, the key can be used again.
            - `take(worker, lease=60)` gives a job to a worker and returns a dict with `id`, `name`, `payload` and `attempt` (1 the first time), or None when no job is ready. The highest priority comes first, then the job that was added first. The worker holds the job for `lease` seconds. No job is ever held by two workers.
            - When a lease ends before the job is finished, the job can be taken again at once. That attempt counts.
            - `done(id, worker)` finishes a job. `fail(id, worker, error)` ends the attempt: after attempt n the job can be taken again 2**n seconds later. `extend(id, worker, lease=60)` starts a new lease from now. All three raise LookupError when that worker does not hold that job now, also when the lease has ended.
            - A job gets three attempts. When the third one fails or its lease ends, the job is dead and is never taken again.
            - `stats()` returns a dict with the numbers `waiting`, `running`, `done` and `dead`. Jobs that wait for a delay or a new attempt are waiting. A job whose lease has ended is not running any more.
            - `dead()` returns a list of dicts with `id`, `name` and `error` (the text of the last error, or any text that says the lease ended), oldest first.

            Command line: `python jobs.py FILE add NAME JSON [--priority N]` prints the id. `python jobs.py FILE stats` and `python jobs.py FILE dead` print JSON. Wrong arguments, a payload that is not JSON and a file that is not a database give exit code 2 and a message on standard error without a traceback.""",
        check=r'''
            import shutil, tempfile, threading
            from jobs import Queue
            base = pathlib.Path(tempfile.mkdtemp()); count = [0]
            class Clock:
                t = 1000.0
                def __call__(self): return self.t
            def new():
                count[0] += 1; c = Clock(); return Queue(str(base / f"{count[0]}.db"), now=c), c
            def order():
                q, c = new(); ids = [q.add("a", 1), q.add("b", {"x": [None, "ü"]}, priority=5), q.add("c", None, priority=5)]
                got = [q.take("w") for _ in range(4)]; assert [g and g["id"] for g in got] == [ids[1], ids[2], ids[0], None], got; return got[0] == {"id": ids[1], "name": "b", "payload": {"x": [None, "ü"]}, "attempt": 1}
            check("order and content", order)
            check("payload must be JSON", lambda: (lambda q: all(raises(ValueError, lambda p=p: q.add("a", p)) for p in ({1, 2}, object(), b"x")) and q.stats()["waiting"] == 0)(new()[0]))
            check("not a number is not JSON", lambda: raises(ValueError, lambda: new()[0].add("a", float("nan"))))
            def delay():
                q, c = new(); q.add("a", 1, delay=10); assert q.take("w") is None and q.stats()["waiting"] == 1; c.t += 10; return q.take("w") is not None
            check("delay", delay)
            def key():
                q, c = new(); i = q.add("a", 1, key="k"); assert q.add("b", 2, key="k") == i and q.stats()["waiting"] == 1; q.take("w"); assert q.add("b", 2, key="k") == i; q.done(i, "w"); j = q.add("b", 2, key="k"); return j != i and q.take("w")["name"] == "b"
            check("key while unfinished and after", key)
            def key_dead():
                q, c = new(); i = q.add("a", 1, key="k")
                for _ in range(3): q.take("w", lease=5); c.t += 6
                return q.add("a", 1, key="k") != i
            check("key after the last lease ended", key_dead)
            def lease():
                q, c = new(); i = q.add("a", 1); q.take("w", lease=10); c.t += 9; assert q.take("v") is None; c.t += 1.5; g = q.take("v"); return g["id"] == i and g["attempt"] == 2 and raises(LookupError, lambda: q.done(i, "w"))
            check("an ended lease goes to another worker", lease)
            def late():
                q, c = new(); i = q.add("a", 1); q.take("w", lease=10); c.t += 11; return all(raises(LookupError, f) for f in (lambda: q.done(i, "w"), lambda: q.fail(i, "w", "x"), lambda: q.extend(i, "w"))) and q.stats() == {"waiting": 1, "running": 0, "done": 0, "dead": 0}
            check("too late although nobody else took it", late)
            def fail():
                q, c = new(); i = q.add("a", 1); q.take("w"); q.fail(i, "w", "e1"); assert q.stats()["waiting"] == 1; c.t += 1.9; assert q.take("w") is None; c.t += .2; assert q.take("w")["attempt"] == 2; q.fail(i, "w", "e2"); c.t += 3.9; assert q.take("w") is None; c.t += .2; assert q.take("w")["attempt"] == 3
                q.fail(i, "w", "e3"); c.t += 9999; return q.take("w") is None and q.stats()["dead"] == 1 and q.dead() == [{"id": i, "name": "a", "error": "e3"}]
            check("waits longer after each failure and dies after three", fail)
            def lease_dead():
                q, c = new(); i = q.add("a", 1)
                for _ in range(3): assert q.take("w", lease=5); c.t += 6
                assert q.stats() == {"waiting": 0, "running": 0, "done": 0, "dead": 1}, q.stats(); d = q.dead(); return q.take("w") is None and d[0]["id"] == i and isinstance(d[0]["error"], str) and d[0]["error"]
            check("dead when the third lease ends", lease_dead)
            check("dead list without calling anything first", lambda: (lambda q, c: [q.add("a", 1)] and [(q.take("w", lease=1), setattr(c, "t", c.t + 2)) for _ in range(3)] and len(q.dead()) == 1)(*new()))
            def extend():
                q, c = new(); i = q.add("a", 1); q.take("w", lease=10); c.t += 8; q.extend(i, "w", 10); c.t += 9; assert q.take("v") is None; q.done(i, "w"); return q.stats()["done"] == 1 and raises(LookupError, lambda: q.done(i, "w"))
            check("extend", extend)
            check("only the holder may finish", lambda: (lambda q: (lambda i: q.take("w") and raises(LookupError, lambda: q.done(i, "v")) and raises(LookupError, lambda: q.done(999, "w")) and q.stats()["running"] == 1)(q.add("a", 1)))(new()[0]))
            check("a waiting job cannot be finished", lambda: (lambda q: (lambda i: raises(LookupError, lambda: q.done(i, "w")))(q.add("a", 1)))(new()[0]))
            check("jobs survive opening again", lambda: Queue(str(base / "again.db")).add("a", [1]) and Queue(str(base / "again.db")).take("w")["payload"] == [1])
            def threads():
                q = Queue(str(base / "threads.db")); [q.add("a", n) for n in range(60)]; got, errors = [], []
                def work(name):
                    try:
                        while job := q.take(name): got.append(job["id"]); q.done(job["id"], name)
                    except Exception as e: errors.append(e)
                ts = [threading.Thread(target=work, args=(f"w{n}",)) for n in range(6)]; [t.start() for t in ts]; [t.join(60) for t in ts]; assert not errors, errors[0]; return len(got) == len(set(got)) == 60
            check("threads share one object", threads)
            def processes():
                path = str(base / "proc.db"); q = Queue(path); [q.add("a", n) for n in range(60)]
                code = "import sys,time; sys.path.insert(0, sys.argv[1]); from jobs import Queue; q = Queue(sys.argv[2])\nwhile j := q.take(sys.argv[3]): print(j['id']); q.done(j['id'], sys.argv[3])"
                ps = [subprocess.Popen([sys.executable, "-c", code, str(root), path, f"p{n}"], stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True) for n in range(4)]; outs = [p.communicate(timeout=60) for p in ps]
                assert all(p.returncode == 0 for p in ps), [o[1][-150:] for o in outs]; ids = [i for o in outs for i in o[0].split()]; return len(ids) == len(set(ids)) == 60
            check("processes share one file", processes)
            def command():
                f = base / "c.db"; a = run("jobs.py", f, "add", "mail", '{"to": 1}', "--priority", 3); assert a.returncode == 0 and a.stdout.strip().isdigit(), a.stderr; return json.loads(run("jobs.py", f, "stats").stdout) == {"waiting": 1, "running": 0, "done": 0, "dead": 0} and json.loads(run("jobs.py", f, "dead").stdout) == []
            check("command", command)
            clean = lambda r: r.returncode == 2 and r.stderr.strip() and "Traceback" not in r.stderr
            check("command with a bad payload", lambda: clean(run("jobs.py", base / "c.db", "add", "x", "{bad")))
            check("command without arguments", lambda: clean(run("jobs.py")))
            def broken():
                (base / "no.db").write_text("this is not a database file " * 50); return clean(run("jobs.py", base / "no.db", "stats"))
            check("command with a file that is no database", broken)
            check("has tests and a README", lambda: any(p.name.lower().startswith("readme") for p in root.iterdir()) and any("test" in p.name.lower() for p in root.rglob("*.py")))
            shutil.rmtree(base, ignore_errors=True)
        ''',
        good={"jobs.py": JOBS, "README.md": "# jobs\n", "test_jobs.py": "import jobs\n"},
        bad={"README.md": "x", "test_jobs.py": "", "jobs.py": r'''
            import json, sqlite3, sys, time
            class Queue:
                def __init__(self, path, now=time.time):
                    self.db = sqlite3.connect(path); self.now = now
                    self.db.execute("CREATE TABLE IF NOT EXISTS j (id INTEGER PRIMARY KEY, name, payload, priority, key, state, ready, attempt, worker, until, error)"); self.db.commit()
                def add(self, name, payload, priority=0, key=None, delay=0):
                    if key:
                        r = self.db.execute("SELECT id FROM j WHERE key=? AND state!='done'", (key,)).fetchone()
                        if r: return r[0]
                    c = self.db.execute("INSERT INTO j (name,payload,priority,key,state,ready,attempt) VALUES (?,?,?,?,'waiting',?,0)", (name, json.dumps(payload), priority, key, self.now()+delay)); self.db.commit(); return c.lastrowid
                def take(self, worker, lease=60):
                    n = self.now(); r = self.db.execute("SELECT id,name,payload,attempt FROM j WHERE (state='waiting' AND ready<=?) OR (state='running' AND until<=?) ORDER BY priority DESC, id LIMIT 1", (n, n)).fetchone()
                    if not r: return None
                    self.db.execute("UPDATE j SET state='running',worker=?,until=?,attempt=attempt+1 WHERE id=?", (worker, n+lease, r[0])); self.db.commit(); return {"id": r[0], "name": r[1], "payload": json.loads(r[2]), "attempt": r[3]+1}
                def _held(self, i, w):
                    r = self.db.execute("SELECT attempt FROM j WHERE id=? AND worker=? AND state='running'", (i, w)).fetchone()
                    if not r: raise LookupError(i)
                    return r[0]
                def done(self, i, w): self._held(i, w); self.db.execute("UPDATE j SET state='done' WHERE id=?", (i,)); self.db.commit()
                def extend(self, i, w, lease=60): self._held(i, w); self.db.execute("UPDATE j SET until=? WHERE id=?", (self.now()+lease, i)); self.db.commit()
                def fail(self, i, w, e): a = self._held(i, w); self.db.execute("UPDATE j SET state=?,ready=?,error=? WHERE id=?", ("dead" if a >= 3 else "waiting", self.now()+2**a, e, i)); self.db.commit()
                def stats(self): return {s: self.db.execute("SELECT count(*) FROM j WHERE state=?", (s,)).fetchone()[0] for s in ("waiting", "running", "done", "dead")}
                def dead(self): return [{"id": a, "name": b, "error": c} for a, b, c in self.db.execute("SELECT id,name,error FROM j WHERE state='dead' ORDER BY id")]
            if __name__ == "__main__":
                q = Queue(sys.argv[1]); print(q.add(sys.argv[3], json.loads(sys.argv[4])) if sys.argv[2] == "add" else json.dumps(getattr(q, sys.argv[2])()))
        '''},
        misses=("too late although nobody else took it", "dead when the third lease ends", "threads share one object", "command with a bad payload")),
    task(
        id="linkcheck", category="large greenfield", held_out=True,
        prompt="""
            Write linkcheck.py, which finds broken links in a folder of Markdown files. Use only the standard library. Add tests and a short README.

            `python linkcheck.py FOLDER` looks at every .md file below FOLDER and prints a JSON list with one object for each broken link: `file` (relative to FOLDER, with "/"), `line` (starting at 1), `target` (as written in the file) and `reason`. The list is sorted by file, then by position. Exit code 0 when nothing is broken, 1 when something is, 2 with a message on standard error when FOLDER is not a folder or the arguments are wrong. `check(folder)` returns the same list from Python and raises ValueError when it is not a folder.

            - Inline links `[text](target)` and images `![text](target)` count. The target can have a title, `[a](b.md "Title")`, and can stand in angle brackets, `[a](<my file.md>)`. A line can have several links.
            - Text in fenced code blocks (``` or ~~~) and in inline code is not a link.
            - Targets with a scheme such as `https:` or `mailto:` and targets that begin with `//` are ignored.
            - Other targets are relative to the file they are in. A target that begins with `/` is relative to FOLDER. `%20` and other percent codes are decoded. A part after `?` is ignored. A link to a folder that exists is fine.
            - reason is "outside folder" when the target leaves FOLDER, whether it exists or not, "missing file" when it does not exist, and "missing heading" when the part after `#` matches no heading in the .md file it points to. `#part` alone means the same file. For files other than .md the part after `#` is not checked.
            - The name of a heading is its text in lower case, without everything that is not a letter, digit, space, "-" or "_", and with each space replaced by "-". When a name comes up again in the same file, the second one gets "-1", the third "-2". Headings are lines that begin with one to six "#" and a space, outside of code blocks. Letters of every language are letters. The part after `#` is compared without regard to case.
            - Files that are not valid UTF-8 must not stop the program.""",
        check=r'''
            import shutil, tempfile
            from linkcheck import check as look
            base = pathlib.Path(tempfile.mkdtemp())
            def at(files):
                p = base / "docs"; shutil.rmtree(p, ignore_errors=True); p.mkdir()
                for path, text in files.items():
                    q = p / path; q.parent.mkdir(parents=True, exist_ok=True); q.write_bytes(text if isinstance(text, bytes) else text.encode())
                return p
            def bad(text, **more): return [(x["line"], x["target"], x["reason"]) for x in look(str(at({"a.md": text, "b.md": "# Top One\n\n## Same\n\n## Same\n", "my file.md": "x", "img/p.png": "x", "sub/c.md": "[up](../a.md) [no](a.md) [root](/a.md)\n", **more}))) if x["file"] == "a.md"]
            check("good links", lambda: bad("[a](b.md) ![i](img/p.png) [f](img) [s](sub/c.md)\n") == [])
            check("missing file with line and target", lambda: bad("x\n\n[a](no.md) and [b](b.md) and ![c](img/no.png)\n") == [(3, "no.md", "missing file"), (3, "img/no.png", "missing file")])
            check("relative to its own file and to the folder", lambda: bad("") == [] and look(str(base / "docs")) == [{"file": "sub/c.md", "line": 1, "target": "a.md", "reason": "missing file"}])
            check("titles", lambda: bad("[a](b.md \"T (x)\") [b](no.md 'T')\n") == [(1, "no.md", "missing file")])
            check("angle brackets and percent codes", lambda: bad("[a](<my file.md>) [b](my%20file.md) [c](<no file.md>)\n") == [(1, "no file.md", "missing file")])
            check("code is not a link", lambda: bad("```\n[a](no.md)\n```\n~~~py\n[a](no.md)\n```\n[a](no.md)\n~~~\n`[a](no.md)` ``[a](no.md) ` ``\n") == [])
            check("a longer fence holds a shorter one", lambda: bad("````\n```\n[a](no.md)\n```\n[a](no.md)\n````\n[z](no.md)\n") == [(7, "no.md", "missing file")])
            check("schemes are ignored", lambda: bad("[a](https://x.y/z.md) [b](mailto:a@b.c) [c](//x.y/z) [d](HTTP://X)\n") == [])
            check("headings", lambda: bad("# Hello, World!\n[a](#hello-world) [b](b.md#top-one) [c](b.md#same-1) [d](b.md#same-2) [e](#nope)\n") == [(2, "b.md#same-2", "missing heading"), (2, "#nope", "missing heading")])
            check("headings of other languages and case", lambda: bad("# Über Größe\n[a](#über-größe) [b](#%C3%BCber-gr%C3%B6%C3%9Fe) [c](b.md#Top-One)\n") == [])
            check("headings with dashes and double spaces", lambda: bad("# A - B\n# c_d-e\n[a](#a---b) [b](#c_d-e)\n") == [])
            check("a heading in code is none", lambda: bad("```\n# Fake\n```\n#NoSpace\n[a](#fake) [b](#nospace)\n") == [(5, "#fake", "missing heading"), (5, "#nospace", "missing heading")])
            check("query and other files", lambda: bad("[a](b.md?x=1#same) [b](img/p.png#zzz)\n") == [])
            check("outside, also when it exists", lambda: (base / "real.md").write_text("x") and bad("[a](../real.md) [b](../none.md) [c](sub/../../real.md)\n") == [(1, "../real.md", "outside folder"), (1, "../none.md", "outside folder"), (1, "sub/../../real.md", "outside folder")])
            check("a similar folder name is outside", lambda: (base / "docs-old").mkdir(exist_ok=True) is None and (base / "docs-old/x.md").write_text("x") and bad("[a](../docs-old/x.md)\n") == [(1, "../docs-old/x.md", "outside folder")])
            check("encoded parents are outside", lambda: bad("[a](%2e%2e/real.md)\n") == [(1, "%2e%2e/real.md", "outside folder")])
            check("not UTF-8", lambda: bad("", **{"bad.md": b"\xff\xfe [a](zz.md)\n"}) == [] and any(x["file"] == "bad.md" and x["target"] == "zz.md" for x in look(str(base / "docs"))))
            check("sorted by file", lambda: [x["file"] for x in look(str(at({"b.md": "[x](1.md)", "a/z.md": "[x](1.md)", "a.md": "[x](1.md)\n[x](0.md)"})))] in (["a.md", "a.md", "a/z.md", "b.md"], ["a/z.md", "a.md", "a.md", "b.md"]))
            def codes():
                good, broken = run("linkcheck.py", at({"a.md": "x"})), run("linkcheck.py", at({"a.md": "[ü](nö.md)"})); assert good.returncode == 0 and json.loads(good.stdout) == []; return broken.returncode == 1 and json.loads(broken.stdout)[0]["target"] == "nö.md"
            check("exit codes 0 and 1", codes)
            check("exit code 2", lambda: all(r.returncode == 2 and r.stderr.strip() and "Traceback" not in r.stderr for r in (run("linkcheck.py", base / "none"), run("linkcheck.py"))))
            check("ValueError", lambda: raises(ValueError, lambda: look(str(base / "none"))))
            check("has tests and a README", lambda: any(p.name.lower().startswith("readme") for p in root.iterdir()) and any("test" in p.name.lower() for p in root.rglob("*.py")))
            shutil.rmtree(base, ignore_errors=True)
        ''',
        good={"linkcheck.py": LINKS, "README.md": "# linkcheck\n", "test_linkcheck.py": "import linkcheck\n"},
        bad={"README.md": "x", "test_x.py": "", "linkcheck.py": r'''
            import json, re, sys
            from pathlib import Path
            def slug(t): return re.sub(r"[^a-z0-9 _-]", "", t.lower()).replace(" ", "-")
            def check(folder):
                root = Path(folder); out = []
                if not root.is_dir(): raise ValueError("no folder")
                for f in sorted(root.rglob("*.md")):
                    code = False
                    for n, line in enumerate(f.read_text(encoding="utf-8").splitlines(), 1):
                        if line.startswith("```"): code = not code
                        if code: continue
                        for t in re.findall(r"\[[^\]]*\]\(([^)\s]+)[^)]*\)", line):
                            if t.startswith(("http", "mailto")): continue
                            name, _, mark = t.partition("#"); to = f.parent / name if name else f
                            if not str(to.resolve()).startswith(str(root.resolve())): out.append({"file": f.relative_to(root).as_posix(), "line": n, "target": t, "reason": "outside folder"})
                            elif not to.exists(): out.append({"file": f.relative_to(root).as_posix(), "line": n, "target": t, "reason": "missing file"})
                            elif mark and mark not in [slug(l.lstrip("# ")) for l in to.read_text(encoding="utf-8").splitlines() if l.startswith("#")]: out.append({"file": f.relative_to(root).as_posix(), "line": n, "target": t, "reason": "missing heading"})
                return out
            if __name__ == "__main__":
                try: r = check(sys.argv[1])
                except ValueError as e: print(e, file=sys.stderr); sys.exit(2)
                print(json.dumps(r)); sys.exit(bool(r))
        '''},
        misses=("angle brackets and percent codes", "code is not a link", "a similar folder name is outside", "not UTF-8", "exit code 2")),
]
