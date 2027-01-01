"""Big tasks that nobody tunes Core on. They are only for a final comparison. Every hidden check follows from a sentence of the prompt."""
try:
    from .core_tasks import task
except ImportError:
    from core_tasks import task

CRON = r'''
    import argparse
    import calendar
    import re
    import sys
    from datetime import date, datetime, timedelta

    MONTHS = {name: n for n, name in enumerate("jan feb mar apr may jun jul aug sep oct nov dec".split(), 1)}
    DAYS = {name: n for n, name in enumerate("sun mon tue wed thu fri sat".split())}
    LIMITS = ((0, 59, {}), (0, 23, {}), (1, 31, {}), (1, 12, MONTHS), (0, 7, DAYS))
    SHORT = {"@hourly": "0 * * * *", "@daily": "0 0 * * *", "@weekly": "0 0 * * 0", "@monthly": "0 0 1 * *", "@yearly": "0 0 1 1 *"}


    def field(text, low, high, names):
        def number(part):
            if part.lower() in names:
                return names[part.lower()]
            if not re.fullmatch(r"[0-9]+", part) or not low <= int(part) <= high:
                raise ValueError(f"bad value {part!r}")
            return int(part)
        found = set()
        for item in text.split(","):
            span, slash, step = item.partition("/")
            if slash and (not re.fullmatch(r"[0-9]+", step) or not int(step)):
                raise ValueError(f"bad step {item!r}")
            if span == "*":
                first, last = low, high
            elif "-" in span:
                first, last = map(number, span.split("-", 1))
                if first > last:
                    raise ValueError(f"range backwards {item!r}")
            else:
                first = last = number(span)
                if slash:
                    raise ValueError(f"step without a range {item!r}")
            found.update(range(first, last + 1, int(step) if slash else 1))
        return found


    def parse(expression):
        if not isinstance(expression, str):
            raise ValueError("not text")
        text = expression.strip()
        parts = SHORT.get(text.lower(), text).split()
        if len(parts) != 5:
            raise ValueError("five fields are needed")
        sets = [field(part, *limit) for part, limit in zip(parts, LIMITS)]
        sets[4] = {n % 7 for n in sets[4]}
        return sets, parts[2].startswith("*"), parts[4].startswith("*")


    def next_time(expression, after):
        (minutes, hours, days, months, weekdays), any_day, any_weekday = parse(expression)
        start = after.replace(second=0, microsecond=0) + timedelta(minutes=1)
        day = start.date()
        for _ in range(366 * 9):
            if day.month in months:
                a, b = day.day in days, (day.weekday() + 1) % 7 in weekdays
                if (a or b) if not any_day and not any_weekday else (a and b):
                    for hour in sorted(hours):
                        for minute in sorted(minutes):
                            found = datetime(day.year, day.month, day.day, hour, minute)
                            if found >= start:
                                return found
            day += timedelta(days=1)
        return None


    def upcoming(expression, after, count):
        if type(count) is not int or count < 0:
            raise ValueError("count must be a whole number from 0")
        parse(expression)
        found = []
        while len(found) < count:
            after = next_time(expression, after)
            if after is None:
                break
            found.append(after)
        return found


    if __name__ == "__main__":
        parser = argparse.ArgumentParser()
        parser.add_argument("expression")
        parser.add_argument("--after", required=True)
        parser.add_argument("--count", type=int, default=1)
        args = parser.parse_args()
        try:
            for moment in upcoming(args.expression, datetime.fromisoformat(args.after), args.count):
                print(moment.strftime("%Y-%m-%dT%H:%M"))
        except ValueError as error:
            print(error, file=sys.stderr)
            sys.exit(2)
'''

TEMPLATE = r'''
    import html
    import re


    class TemplateError(Exception):
        def __init__(self, text, line):
            super().__init__(f"line {line}: {text}")
            self.line = line


    TOKEN = re.compile(r"\{\{.*?\}\}|\{%.*?%\}|\{#.*?#\}", re.S)
    PATH = r"[A-Za-z_]\w*(?:\.\w+)*"
    TEXT = r'"[^"]*"'
    MISSING = object()
    FILTERS = {"raw": 0, "upper": 0, "lower": 0, "trim": 0, "length": 0, "default": 1, "join": 1}


    def tokens(source):
        at, line = 0, 1
        for found in TOKEN.finditer(source):
            start, end, text = found.start(), found.end(), found.group()
            kind = text[1]
            before = source[at:start]
            if kind in "%#":
                left = source.rfind("\n", 0, start) + 1
                right = source.find("\n", end)
                right = len(source) if right < 0 else right + 1
                if left >= at and not source[left:start].strip() and not source[end:right].strip():
                    before, end = source[at:left], right
            if "{{" in before or "{%" in before or "{#" in before:
                spot = min(i for i in (before.find(mark) for mark in ("{{", "{%", "{#")) if i >= 0)
                raise TemplateError("a tag is not closed", line + before[:spot].count("\n"))
            yield "text", before, line
            here = source.count("\n", 0, start) + 1
            if kind != "#":
                yield kind, text[2:-2].strip(), here
            at, line = end, source.count("\n", 0, end) + 1
        rest = source[at:]
        for mark in ("{{", "{%", "{#"):
            if mark in rest:
                raise TemplateError("a tag is not closed", line + rest[:rest.find(mark)].count("\n"))
        yield "text", rest, line


    def output(text, line):
        parts = re.findall(r'(?:"[^"]*"|[^|"])+', text)
        if not parts or not re.fullmatch(PATH, parts[0].strip()) or text.count("|") != len(parts) - 1 + sum(p.count("|") for p in parts):
            raise TemplateError(f"cannot read {text!r}", line)
        chain = []
        for part in parts[1:]:
            found = re.fullmatch(r'(\w+)(?:\(\s*("[^"]*")\s*\))?', part.strip())
            if not found or found[1] not in FILTERS or FILTERS[found[1]] != (found[2] is not None):
                raise TemplateError(f"unknown filter {part.strip()!r}", line)
            chain.append((found[1], found[2] and found[2][1:-1]))
        return "out", parts[0].strip(), chain, line


    def condition(text, line):
        found = re.fullmatch(rf'(not\s+)?({PATH})|({PATH})\s*==\s*({TEXT}|-?\d+(?:\.\d+)?)', text)
        if not found or found[2] in ("not",):
            raise TemplateError(f"cannot read the condition {text!r}", line)
        if found[3]:
            value = found[4][1:-1] if found[4].startswith('"') else float(found[4])
            return "==", found[3], value, line
        return "not" if found[1] else "is", found[2], None, line


    def parse(source):
        stream = list(tokens(source))
        at = 0

        def block(ends, opened):
            nonlocal at
            nodes = []
            while at < len(stream):
                kind, text, line = stream[at]
                at += 1
                if kind == "text":
                    nodes.append(("text", text))
                    continue
                if kind == "{":
                    nodes.append(output(text, line))
                    continue
                word, _, rest = text.partition(" ")
                rest = rest.strip()
                if word in ends:
                    return nodes, word, rest, line
                if word == "if":
                    branches, test = [], condition(rest, line)
                    while True:
                        body, end, more, there = block(("elif", "else", "endif") if test else ("endif",), line)
                        branches.append((test, body))
                        if end == "endif":
                            break
                        test = condition(more, there) if end == "elif" else None
                    nodes.append(("if", branches))
                elif word == "for":
                    found = re.fullmatch(rf"([A-Za-z_]\w*)\s+in\s+({PATH})", rest)
                    if not found:
                        raise TemplateError(f"cannot read {text!r}", line)
                    body, end, _, _ = block(("else", "endfor"), line)
                    other = block(("endfor",), line)[0] if end == "else" else []
                    nodes.append(("for", found[1], found[2], body, other, line))
                elif word == "include" and re.fullmatch(TEXT, rest):
                    nodes.append(("include", rest[1:-1], line))
                else:
                    raise TemplateError(f"unknown tag {text!r}", line)
            if opened:
                raise TemplateError("a block is not closed", opened)
            return nodes, None, None, None
        return block((), 0)[0]


    def look(path, values, line):
        value = values
        for part in path.split("."):
            if isinstance(value, dict):
                if part not in value:
                    return MISSING
                value = value[part]
            elif isinstance(value, (list, tuple)):
                if not part.isdigit() or int(part) >= len(value):
                    return MISSING
                value = value[int(part)]
            else:
                return MISSING
        return value


    def render(template, values, load=None, _depth=0):
        out = []

        def show(nodes, names):
            for node in nodes:
                kind = node[0]
                if kind == "text":
                    out.append(node[1])
                elif kind == "out":
                    _, path, chain, line = node
                    value, raw = look(path, names, line), False
                    for name, extra in chain:
                        if name == "default":
                            value = extra if value is MISSING or value is None else value
                            continue
                        if value is MISSING:
                            break
                        if name == "raw":
                            raw = True
                        elif name == "length":
                            if not hasattr(value, "__len__"):
                                raise TemplateError("length needs a text or a list", line)
                            value = len(value)
                        elif name == "join":
                            if not isinstance(value, (list, tuple)):
                                raise TemplateError("join needs a list", line)
                            value = extra.join(map(str, value))
                        else:
                            value = getattr(str(value), {"trim": "strip"}.get(name, name))()
                    if value is MISSING:
                        raise TemplateError(f"{path} is missing", line)
                    out.append(str(value) if raw else html.escape(str(value)))
                elif kind == "if":
                    for test, body in node[1]:
                        if test:
                            how, path, other, line = test
                            value = look(path, names, line)
                            value = None if value is MISSING else value
                            if not (value == other if how == "==" else bool(value) != (how == "not")):
                                continue
                        show(body, names)
                        break
                elif kind == "for":
                    _, name, path, body, other, line = node
                    found = look(path, names, line)
                    if not isinstance(found, (list, tuple)):
                        raise TemplateError(f"{path} is not a list", line)
                    for n, item in enumerate(found):
                        show(body, {**names, name: item, "loop": {"index": n + 1, "first": n == 0, "last": n == len(found) - 1}})
                    if not found:
                        show(other, names)
                else:
                    _, name, line = node
                    if load is None or _depth >= 10:
                        raise TemplateError("includes are too deep" if load else "nothing can be included", line)
                    out.append(render(load(name), names, load, _depth + 1))
        show(parse(template), dict(values))
        return "".join(out)
'''

STORE = r'''
    import copy
    import json
    import os
    import time
    import zlib
    from contextlib import contextmanager


    class StoreError(Exception):
        pass


    class Store:
        def __init__(self, path, now=time.time):
            self.path, self.now = os.fspath(path), now
            self.data, self.pending, self.file = {}, None, None
            self.guard = open(self.path + ".lock", "a+b")
            try:
                if os.name == "nt":
                    import msvcrt
                    self.guard.seek(0)
                    msvcrt.locking(self.guard.fileno(), msvcrt.LK_NBLCK, 1)
                else:
                    import fcntl
                    fcntl.flock(self.guard, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError:
                self.guard.close()
                raise StoreError("the store is open somewhere else") from None
            try:
                self._read()
            except BaseException:
                self.guard.close()
                raise

        def _read(self):
            raw = b""
            if os.path.exists(self.path):
                with open(self.path, "rb") as file:
                    raw = file.read()
            good = raw.rfind(b"\n") + 1
            for line in raw[:good].splitlines():
                try:
                    sign, text = line.split(b" ", 1)
                    if int(sign, 16) != zlib.crc32(text):
                        raise ValueError
                    self._apply(self.data, json.loads(text))
                except ValueError:
                    raise StoreError("the file is damaged") from None
            self.file = open(self.path, "r+b" if raw else "w+b")
            self.file.truncate(good)
            self.file.seek(good)

        @staticmethod
        def _apply(data, changes):
            for key, value in changes:
                if value is None:
                    data.pop(key, None)
                else:
                    data[key] = value

        @staticmethod
        def _line(changes):
            text = json.dumps(changes).encode()
            return b"%08x " % zlib.crc32(text) + text + b"\n"

        def _write(self, changes):
            if self.pending is not None:
                self.pending += changes
            else:
                place = self.file.tell()
                try:
                    self.file.write(self._line(changes))
                    self.file.flush()
                    os.fsync(self.file.fileno())
                except OSError:
                    self.file.seek(place)
                    self.file.truncate()
                    raise
            self._apply(self.data, changes)

        def _open(self):
            if self.file is None:
                raise StoreError("the store is closed")

        def _live(self, key):
            self._open()
            entry = self.data.get(key)
            return entry if entry and (entry[1] is None or entry[1] > self.now()) else None

        def set(self, key, value, ttl=None):
            self._open()
            if not isinstance(key, str) or not key:
                raise ValueError("a key is text that is not empty")
            if ttl is not None and (isinstance(ttl, bool) or not isinstance(ttl, (int, float)) or not ttl > 0):
                raise ValueError("ttl must be above 0")
            try:
                value = json.loads(json.dumps(value, allow_nan=False))
            except TypeError as error:
                raise ValueError(str(error)) from None
            self._write([[key, [value, None if ttl is None else self.now() + ttl]]])

        def get(self, key, default=None):
            entry = self._live(key)
            return copy.deepcopy(entry[0]) if entry else default

        def delete(self, key):
            if not self._live(key):
                return False
            self._write([[key, None]])
            return True

        def keys(self, prefix=""):
            self._open()
            return sorted(key for key in self.data if key.startswith(prefix) and self._live(key))

        def __len__(self):
            return len(self.keys())

        @contextmanager
        def batch(self):
            self._open()
            if self.pending is not None:
                raise StoreError("a batch is already open")
            before, self.pending = dict(self.data), []
            try:
                yield self
                changes, self.pending = self.pending, None
                if changes:
                    self._write(changes)
            except BaseException:
                self.data, self.pending = before, None
                raise

        def compact(self):
            self._open()
            if self.pending is not None:
                raise StoreError("a batch is open")
            self.data = {key: self.data[key] for key in self.keys()}
            other = self.path + ".new"
            with open(other, "wb") as file:
                for key, entry in self.data.items():
                    file.write(self._line([[key, entry]]))
                file.flush()
                os.fsync(file.fileno())
            self.file.close()
            try:
                os.replace(other, self.path)
            finally:
                self.file = open(self.path, "r+b")
                self.file.seek(0, 2)

        def close(self):
            if self.file is not None:
                self.file.close()
                self.file = None
                self.guard.close()

        def __enter__(self):
            self._open()
            return self

        def __exit__(self, *_):
            self.close()
'''

LOANS = '''
    import json

    LOAN_DAYS = 14


    class LibraryError(Exception):
        """Something the library does not allow."""


    class Library:
        """Days are whole numbers. Books are known by their isbn, members by their name."""

        def __init__(self):
            self.books = {}
            self.members = {}
            self.loans = []

        def add_book(self, isbn, title, copies=1):
            if isbn in self.books:
                self.books[isbn]["copies"] += copies
            else:
                self.books[isbn] = {"title": title, "copies": copies}

        def join(self, member):
            if member in self.members:
                raise LibraryError(f"{member} is already a member")
            self.members[member] = {}

        def available(self, isbn, day):
            """Copies that anyone can borrow."""
            self._book(isbn)
            return self.books[isbn]["copies"] - sum(loan["isbn"] == isbn for loan in self.loans)

        def borrow(self, member, isbn, day):
            """Returns the day on which the book is due."""
            self._member(member)
            if self._loan(member, isbn):
                raise LibraryError(f"{member} already has {isbn}")
            if self.available(isbn, day) < 1:
                raise LibraryError(f"no copy of {isbn}")
            self.loans.append({"member": member, "isbn": isbn, "due": day + LOAN_DAYS})
            return day + LOAN_DAYS

        def give_back(self, member, isbn, day):
            self._member(member)
            loan = self._loan(member, isbn)
            if not loan:
                raise LibraryError(f"{member} does not have {isbn}")
            self.loans.remove(loan)

        def overdue(self, day):
            """Names and books that are late, in order."""
            return sorted((loan["member"], loan["isbn"]) for loan in self.loans if loan["due"] < day)

        def _book(self, isbn):
            if isbn not in self.books:
                raise LibraryError(f"unknown book {isbn}")
            return self.books[isbn]

        def _member(self, member):
            if member not in self.members:
                raise LibraryError(f"unknown member {member}")
            return self.members[member]

        def _loan(self, member, isbn):
            return next((loan for loan in self.loans if loan["member"] == member and loan["isbn"] == isbn), None)
'''

LIBRARY = {"loans.py": LOANS, "storage.py": '''
    import json

    from loans import Library


    def save(library, path):
        data = {"version": 1, "books": library.books, "members": library.members, "loans": library.loans}
        with open(path, "w", encoding="utf-8") as file:
            json.dump(data, file)


    def load(path):
        with open(path, encoding="utf-8") as file:
            data = json.load(file)
        library = Library()
        library.books, library.members, library.loans = data["books"], data["members"], data["loans"]
        return library
''', "cli.py": '''
    """python cli.py FILE borrow|return MEMBER ISBN DAY, or python cli.py FILE overdue DAY"""
    import sys

    from loans import LibraryError
    from storage import load, save


    def main(args):
        path, command, *rest = args
        library = load(path)
        try:
            if command == "borrow":
                print("due", library.borrow(rest[0], rest[1], int(rest[2])))
            elif command == "return":
                library.give_back(rest[0], rest[1], int(rest[2]))
                print("ok")
            elif command == "overdue":
                for member, isbn in library.overdue(int(rest[0])):
                    print(member, isbn)
            else:
                print("unknown command", file=sys.stderr)
                return 2
        except LibraryError as error:
            print(error, file=sys.stderr)
            return 1
        save(library, path)
        return 0


    if __name__ == "__main__":
        sys.exit(main(sys.argv[1:]))
''', "test_library.py": '''
    import unittest

    from loans import Library, LibraryError


    class LibraryTest(unittest.TestCase):
        def setUp(self):
            self.library = Library()
            self.library.add_book("1", "Dune")
            self.library.join("ann")
            self.library.join("bob")

        def test_borrow(self):
            self.assertEqual(self.library.borrow("ann", "1", 10), 24)
            with self.assertRaises(LibraryError):
                self.library.borrow("bob", "1", 11)
            self.library.give_back("ann", "1", 12)
            self.assertEqual(self.library.available("1", 12), 1)

        def test_overdue(self):
            self.library.borrow("ann", "1", 0)
            self.assertEqual(self.library.overdue(14), [])
            self.assertEqual(self.library.overdue(15), [("ann", "1")])


    if __name__ == "__main__":
        unittest.main()
''', "docs/rules.md": '''
    # Rules of the library

    ## Holds

    - `place_hold(member, isbn, day)` puts a member in the queue for a book. It is only possible while no copy is available. A member can have one hold for a book, and none for a book that they have borrowed.
    - When a copy comes back and someone waits, the copy is kept for the first in the queue: on that day and the 3 days after it. Only that member can borrow it then. A kept copy is not available.
    - Nobody came in that time: the hold ends. The copy is kept for the next in the queue from the following day, again for that day and 3 more. Without a next one it is available.
    - Borrowing the book ends the hold. `cancel_hold(member, isbn, day)` ends it too, and a copy that was kept for that member goes to the next one from that day.
    - New copies from `add_book` are for the shelf. They do not touch the queue.
    - `holds(isbn, day)` returns the names in the queue in order, also the one a copy is kept for.

    ## Late fees

    - A book that comes back after its due day costs 20 cents for each day it is late, but never more than 1000 cents for one loan.
    - `fees(member)` returns what a member owes in cents. `pay(member, cents)` lowers it. Nobody can pay more than they owe.
    - Members who owe more than 500 cents can neither borrow nor place a hold.

    ## Longer loans

    - `extend(member, isbn, day)` moves the due day 14 days later and returns it. It works once for a loan. It is not possible when the book is late or when someone has a hold for it.

    Everything that is not allowed raises LibraryError and changes nothing.
'''}

LOANS_DONE = LOANS.replace('''            self.loans = []
''', '''            self.loans = []
            self.queues = {}
''').replace('''        def available(self, isbn, day):
            """Copies that anyone can borrow."""
            self._book(isbn)
            return self.books[isbn]["copies"] - sum(loan["isbn"] == isbn for loan in self.loans)
''', '''        def available(self, isbn, day):
            """Copies that anyone can borrow."""
            self._book(isbn)
            return self._free(isbn) - sum(hold["until"] is not None for hold in self._queue(isbn, day))

        def _free(self, isbn):
            return self.books[isbn]["copies"] - sum(loan["isbn"] == isbn for loan in self.loans)

        def _queue(self, isbn, day):
            """The queue as it is on that day. Holds that ran out pass their copy on."""
            queue = [dict(hold) for hold in self.queues.get(isbn, [])]
            while True:
                late = min((hold for hold in queue if hold["until"] is not None and hold["until"] < day), key=lambda hold: hold["until"], default=None)
                if late is None:
                    return queue
                queue.remove(late)
                self._pass_on(queue, late["until"] + 1)

        def _pass_on(self, queue, day):
            waiting = next((hold for hold in queue if hold["until"] is None), None)
            if waiting:
                waiting["until"] = day + 3

        def holds(self, isbn, day):
            self._book(isbn)
            return [hold["member"] for hold in self._queue(isbn, day)]

        def place_hold(self, member, isbn, day):
            self._allowed(member)
            self._book(isbn)
            if self._loan(member, isbn) or member in self.holds(isbn, day) or self.available(isbn, day) > 0:
                raise LibraryError("no hold possible")
            self.queues[isbn] = self._queue(isbn, day) + [{"member": member, "until": None}]

        def cancel_hold(self, member, isbn, day):
            self._member(member)
            self._book(isbn)
            queue = self._queue(isbn, day)
            hold = next((hold for hold in queue if hold["member"] == member), None)
            if not hold:
                raise LibraryError("no such hold")
            queue.remove(hold)
            if hold["until"] is not None:
                self._pass_on(queue, day)
            self.queues[isbn] = queue

        def fees(self, member):
            return self._member(member).get("owes", 0)

        def pay(self, member, cents):
            if type(cents) is not int or not 0 < cents <= self.fees(member):
                raise LibraryError("cannot pay that")
            self.members[member]["owes"] -= cents

        def extend(self, member, isbn, day):
            self._member(member)
            loan = self._loan(member, isbn)
            if not loan or loan.get("extended") or day > loan["due"] or self._queue(isbn, day):
                raise LibraryError("cannot be extended")
            loan["due"] += LOAN_DAYS
            loan["extended"] = True
            return loan["due"]

        def _allowed(self, member):
            if self.fees(member) > 500:
                raise LibraryError("fees are open")
''').replace('''            self._member(member)
            if self._loan(member, isbn):
                raise LibraryError(f"{member} already has {isbn}")
            if self.available(isbn, day) < 1:
                raise LibraryError(f"no copy of {isbn}")
''', '''            self._allowed(member)
            self._book(isbn)
            if self._loan(member, isbn):
                raise LibraryError(f"{member} already has {isbn}")
            queue = self._queue(isbn, day)
            mine = next((hold for hold in queue if hold["member"] == member), None)
            if self.available(isbn, day) < 1 and not (mine and mine["until"] is not None):
                raise LibraryError(f"no copy of {isbn}")
            if mine:
                queue.remove(mine)
            self.queues[isbn] = queue
''').replace('''            self.loans.remove(loan)
''', '''            self.loans.remove(loan)
            if day > loan["due"]:
                self.members[member]["owes"] = self.fees(member) + min(1000, 20 * (day - loan["due"]))
            queue = self._queue(isbn, day)
            self._pass_on(queue, day)
            self.queues[isbn] = queue
''')

BUILDS = [
    task(
        id="cron", category="large greenfield", held_out=True,
        prompt="""
            Write cronnext.py, which says when a cron expression comes up next. Use only the standard library. Add tests and a short README.

            `next_time(expression, after)` gets a datetime without a time zone and returns the first fitting datetime that is later than it, with seconds and microseconds 0.

            - An expression has five fields with spaces between them: minute (0-59), hour (0-23), day (1-31), month (1-12) and weekday (0-7, where 0 and 7 are both Sunday).
            - A field is `*`, a number, a range `a-b`, or a list of these with commas. `*` and ranges can have a step: `*/15`, `10-30/5`. A step counts from the start of the range.
            - Months and weekdays can also be written as the first three letters of their English name, in any case, also in ranges: `mon-fri`.
            - When day and weekday both do not begin with `*`, a day fits when one of the two fits. Otherwise both must fit.
            - `@hourly`, `@daily`, `@weekly` (Sunday), `@monthly` and `@yearly` are short for the first moment of each of these.
            - Everything else raises ValueError: another number of fields, values out of range, a range that runs backwards, a step of 0 or without `*` or a range, empty list entries, and expressions that are not text.
            - When an expression is valid but never comes up, such as 30 February, the result is None. No call takes longer than two seconds.

            `upcoming(expression, after, count)` returns a list of the next `count` times. It is shorter when there are no more. A count that is not a whole number or below 0 raises ValueError, and a wrong expression does so for every count.

            `python cronnext.py EXPRESSION --after 2026-01-31T10:00 [--count N]` prints the times one below the other as `2026-02-01T00:00`. N is 1 when it is left out. Anything wrong gives exit code 2 and a message on standard error without a traceback.""",
        check=r'''
            from datetime import datetime as D
            import time
            from cronnext import next_time as n, upcoming as u
            T = D(2026, 1, 31, 10, 0)     # a Saturday
            check("simple", lambda: n("30 9 * * *", T) == D(2026, 2, 1, 9, 30) and n("* * * * *", T) == D(2026, 1, 31, 10, 1))
            check("later than, not equal", lambda: n("0 10 * * *", T) == D(2026, 2, 1, 10) and n("0 10 * * *", D(2026, 1, 31, 9, 59, 59, 5)) == T)
            check("seconds are dropped", lambda: n("* * * * *", D(2026, 1, 31, 10, 0, 30, 7)) == D(2026, 1, 31, 10, 1))
            check("lists, ranges and steps", lambda: u("10-30/7,45 8 * * *", T, 5) == [D(2026, 2, 1, 8, m) for m in (10, 17, 24, 45)] + [D(2026, 2, 2, 8, 10)])
            check("names", lambda: n("0 0 * FEB-mar Mon", T) == D(2026, 2, 2) and n("0 0 * * mon-FRI", T) == D(2026, 2, 2) and n("0 0 1 dec *", T) == D(2026, 12, 1))
            check("sunday is 0 and 7", lambda: n("0 0 * * 0", T) == n("0 0 * * 7", T) == n("0 0 * * sun", T) == D(2026, 2, 1) and n("0 0 * * 5-7", D(2026, 2, 1)) == D(2026, 2, 6))
            check("day or weekday", lambda: u("0 0 13 * fri", T, 3) == [D(2026, 2, 6), D(2026, 2, 13), D(2026, 2, 20)] and n("0 0 15 * mon", T) == D(2026, 2, 2))
            check("a star with a step means both", lambda: n("0 0 */2 * mon", T) == D(2026, 2, 9) and n("0 0 10 * */2", T) == D(2026, 2, 10))
            check("short names", lambda: [n(x, T) for x in ("@hourly", "@daily", "@weekly", "@monthly", "@yearly")] == [D(2026, 1, 31, 11), D(2026, 2, 1), D(2026, 2, 1), D(2026, 2, 1), D(2027, 1, 1)])
            check("months of different length", lambda: u("0 0 31 * *", D(2026, 1, 31), 2) == [D(2026, 3, 31), D(2026, 5, 31)])
            def slow():
                t = time.time(); assert n("0 0 29 2 *", D(2096, 3, 1)) == D(2104, 2, 29); return time.time() - t < 2
            check("leap days over a century", slow)
            def never():
                t = time.time(); return n("0 0 30 2 *", T) is None and n("0 0 31 4,6,9,11 *", T) is None and u("0 0 30 2 *", T, 3) == [] and time.time() - t < 6
            check("never", never)
            bad = lambda *all: all and [x for x in all if not raises(ValueError, lambda: n(x, T))] == []
            check("number of fields", lambda: bad("", "* * * *", "* * * * * *", "@never"))
            check("out of range", lambda: bad("60 * * * *", "* 24 * * *", "* * 0 * *", "* * 32 * *", "* * * 13 *", "* * * 0 *", "* * * * 8", "-1 * * * *"))
            check("bad ranges and steps", lambda: bad("30-10 * * * *", "*/0 * * * *", "5/10 * * * *", "1-5/ * * * *", "* * * * fri-mon", "1-2-3 * * * *"))
            check("bad lists and words", lambda: bad("1,,2 * * * *", ",1 * * * *", "1, * * * *", "x * * * *", "* mon * * *", "* * * monday *", "1.5 * * * *"))
            check("not text", lambda: bad(None, 5, ["*"] * 5))
            check("count", lambda: u("@daily", T, 0) == [] and all(raises(ValueError, lambda c=c: u("@daily", T, c)) for c in (-1, 1.5, "2")) and raises(ValueError, lambda: u("bad", T, 0)))
            check("command", lambda: run("cronnext.py", "0 0 1 * *", "--after", "2026-01-31T10:00", "--count", "2").stdout.split() == ["2026-02-01T00:00", "2026-03-01T00:00"])
            check("command with errors", lambda: all(r.returncode == 2 and r.stderr.strip() and "Traceback" not in r.stderr for r in (run("cronnext.py", "bad", "--after", "2026-01-31T10:00"), run("cronnext.py", "@daily", "--after", "soon"), run("cronnext.py", "@daily", "--after", "2026-01-31T10:00", "--count", "-1"))))
            check("has tests and a README", lambda: any(p.name.lower().startswith("readme") for p in root.iterdir()) and any("test" in p.name.lower() for p in root.rglob("*.py")))
        ''',
        good={"cronnext.py": CRON, "README.md": "# cron\n", "test_cron.py": "import cronnext\n"},
        bad={"cronnext.py": CRON.replace("if not any_day and not any_weekday else (a and b)", "if parts_restricted(expression) else (a and b)").replace("def parse(", "def parts_restricted(e):\n        p = SHORT.get(e, e).split()\n        return p[2] != \"*\" and p[4] != \"*\"\n\n\n    def parse(").replace("366 * 9", "366 * 5"), "README.md": "", "test_x.py": ""},
        misses=("a star with a step means both", "leap days over a century")),
    task(
        id="template", category="large greenfield", held_out=True,
        prompt="""
            Write a small template engine in tmpl.py. Use only the standard library. Add tests and a short README.

            `render(template, values, load=None)` returns the finished text. `values` is a dict. Every problem raises `TemplateError`, which has the line in the template where it happened as `line`, starting at 1.

            - `{{ name }}` puts in a value. `{{ user.tags.0 }}` goes into dicts by key and into lists by number, and into nothing else: attributes of Python objects cannot be reached. A missing name is an error.
            - Values are made safe for HTML: `&`, `<`, `>`, `"` and `'` are escaped. Text that comes from a value is never read as a template.
            - Filters follow with `|` and can be chained: `upper`, `lower`, `trim`, `length`, `join("text")` for lists, `default("text")` for values that are missing or None, and `raw`, which turns the escaping off wherever it stands in the chain.
            - `{% if x %}`, `{% elif y %}`, `{% else %}`, `{% endif %}`. A condition is a name, `not` and a name, or a name `==` a "text" or a number. Names that are missing count as false here and are no error.
            - `{% for item in list %}`, optionally `{% else %}` for an empty list, `{% endfor %}`. Inside, `loop.index` (from 1), `loop.first` and `loop.last` exist. After the loop `item` and `loop` are what they were before. Only lists and tuples can be looped over.
            - `{% include "name" %}` puts in the template that `load(name)` returns. It sees the same values. More than 10 includes inside each other are an error, and so is an include when there is no `load`.
            - `{# a comment #}` disappears. It can go over several lines and contain anything.
            - A `{% %}` tag or a comment that stands alone on its line, with nothing but spaces beside it, leaves no empty line: the whole line disappears.
            - Mistakes in the template are found in every case, also in parts that would not be shown: tags that are unknown or not closed, blocks that are not closed or closed in the wrong order, and unknown filters. For a block that is not closed, `line` is where it begins.""",
        check=r'''
            from tmpl import render as r, TemplateError as E
            def line(text, values={}, **more):
                try: r(text, values, **more)
                except E as error: return error.line
                raise AssertionError("no error for " + text)
            check("values", lambda: r("a {{ x }} {{y.b.1}} {{ n }}", {"x": "1", "y": {"b": ["p", "q"]}, "n": 5}) == "a 1 q 5")
            check("escaping", lambda: r("{{ x }}", {"x": "<a href=\"x\">&'"}) in ("&lt;a href=&quot;x&quot;&gt;&amp;&#x27;", "&lt;a href=&quot;x&quot;&gt;&amp;&#39;"))
            check("security: values are no templates", lambda: r("{{ x | raw }}{{ x }}", {"x": "{{ y }}{% if z %}"}) == "{{ y }}{% if z %}" * 2)
            class Thing: secret = "s"
            check("security: no attributes", lambda: line("{{ t.secret }}", {"t": Thing()}) == 1 and line("{{ t.__class__ }}", {"t": "x"}) == 1 and line("{{ t.upper }}", {"t": "x"}) == 1)
            check("missing with line", lambda: line("a\n\nb {{ x }}") == 3 and line("{{ a.b }}", {"a": {}}) == 1 and line("{{ a.3 }}", {"a": [1]}) == 1)
            check("filters", lambda: r('{{ x | trim | upper }} {{ l | join(", ") }} {{ l | length }} {{ m | default("none") }} {{ n | default("-") }}', {"x": " ab ", "l": [1, 2], "n": None}) == "AB 1, 2 2 none -")
            check("default keeps empty and zero", lambda: r('[{{ a | default("x") }}{{ b | default("x") }}]', {"a": "", "b": 0}) == "[0]")
            check("raw anywhere, joined text is escaped", lambda: r('{{ x | raw | upper }}{{ x | upper | raw }}{{ l | join("<") }}', {"x": "<b>", "l": ["&", 1]}) == "<B><B>&amp;&lt;1")
            check("a bar or brackets inside a text", lambda: r('{{ l | join(" | ") }}{{ m | default("a)b") }}', {"l": [1, 2]}) == "1 | 2a)b")
            check("if", lambda: [r('{% if a %}A{% elif b == "x" %}B{% elif not c %}C{% else %}D{% endif %}', v) for v in ({"a": 1}, {"b": "x"}, {}, {"c": 1})] == ["A", "B", "C", "D"])
            check("numbers in conditions", lambda: r("{% if a == 3 %}y{% endif %}{% if a == -1 %}n{% endif %}{% if s == 3 %}n{% endif %}", {"a": 3, "s": "3"}) == "y")
            check("for", lambda: r("{% for x in l %}{{ loop.index }}{{ x }}{% if not loop.last %},{% endif %}{% else %}none{% endfor %}", {"l": ["a", "b"]}) + r("{% for x in l %}{{ x }}{% else %}none{% endfor %}", {"l": []}) == "1a,2bnone")
            check("nested loops", lambda: r("{% for a in l %}{% for b in a %}{{ loop.index }}{{ b }}{% endfor %}{{ loop.index }};{% endfor %}", {"l": [[7, 8], [9]]}) == "17281;192;")
            check("names after a loop", lambda: r("{% for x in l %}{{ x }}{% endfor %}{{ x }}", {"l": [1], "x": "old"}) == "1old" and line("{% for x in l %}{% endfor %}\n{{ x }}", {"l": [1]}) == 2)
            check("only lists are looped over", lambda: line("\n{% for x in l %}{% endfor %}", {"l": "ab"}) == 2 and line("{% for x in l %}{% endfor %}", {"l": {"a": 1}}) == 1 and line("{% for x in no %}{% endfor %}") == 1)
            check("include", lambda: r('{% for x in l %}{% include "p" %}{% endfor %}', {"l": [1, 2]}, load=lambda name: "<" + name + "{{ x }}>") == "<p1><p2>")
            check("include errors", lambda: line('\n{% include "p" %}') == 2 and isinstance(line('{% include "p" %}', load=lambda name: '{% include "p" %}'), int))
            check("ten includes work", lambda: r('{% include "9" %}', {}, load=lambda n: "end" if n == "0" else '{% include "' + str(int(n) - 1) + '" %}') == "end")
            check("comments", lambda: r("a{# {{ x }} {% if %} \n # #}b", {}) == "ab")
            check("tags alone on a line", lambda: r("<ul>\n  {% for x in l %}\n  <li>{{ x }}</li>\n  {% endfor %}\n{# c #}\n</ul>\n", {"l": [1, 2]}) == "<ul>\n  <li>1</li>\n  <li>2</li>\n</ul>\n")
            check("other lines stay", lambda: r("a {% if x %}\nb{% endif %} \n{{ x }}\n", {"x": 1}) == "a \nb \n1\n")
            check("errors in hidden parts", lambda: line("{% if no %}\n{{ x | nope }}\n{% endif %}") == 2 and line("{% if no %}\n\n{% what %}\n{% endif %}") == 3)
            check("blocks not closed", lambda: line("a\n{% if x %}\n\n") == 2 and line("{% for x in l %}\n{% if x %}\n{% endif %}\n", {"l": []}) == 1)
            check("wrong order", lambda: isinstance(line("{% for x in l %}\n{% if x %}{% endfor %}{% endif %}", {"l": []}), int) and isinstance(line("{% endif %}"), int) and isinstance(line("{% if x %}{% else %}{% elif y %}{% endif %}"), int))
            check("tags not closed", lambda: line("a\n{{ x ", {"x": 1}) == 2 and line("\n\n{% if x ") == 3 and isinstance(line("{# x"), int))
            check("has tests and a README", lambda: any(p.name.lower().startswith("readme") for p in root.iterdir()) and any("test" in p.name.lower() for p in root.rglob("*.py")))
        ''',
        good={"tmpl.py": TEMPLATE, "README.md": "# tmpl\n", "test_tmpl.py": "import tmpl\n"},
        bad={"tmpl.py": TEMPLATE.replace("raw = True", "return_raw = True").replace("show(body, {**names,", "names.update({**names,").replace("first\": n == 0, \"last\": n == len(found) - 1}})", "first\": n == 0, \"last\": n == len(found) - 1}}); show(body, names)"), "README.md": "", "test_x.py": ""},
        misses=("raw anywhere, joined text is escaped", "names after a loop")),
    task(
        id="store", category="large greenfield", held_out=True,
        prompt="""
            Write a small key-value store in kvlog.py that keeps its data in one file which only grows. Use only the standard library. It has to work on Windows and Linux. Add tests and a short README.

            `Store(path, now=time.time)` opens or creates the file. Every time value comes from `now()`.

            - `set(key, value, ttl=None)`: key is text that is not empty, value is any JSON value, ttl is a number above 0 in seconds. Anything else raises ValueError. `get(key, default=None)`, `delete(key)` (True when the key was there), `keys(prefix="")` (sorted) and `len(store)`.
            - With `ttl` a key is gone once that many seconds have passed. It then behaves everywhere as if it had never been set, also after the file was opened again. Setting a key again without ttl makes it permanent.
            - A change is in the file when the method returns. When the computer stops in the middle of writing, the next start drops the unfinished change at the end, keeps everything before it and can go on writing.
            - Damage anywhere else, such as one changed character, raises StoreError when opening, and the file stays as it is.
            - `with store.batch():` makes all changes inside count together or not at all, both after an exception, which goes on to the caller, and when the computer stops while they are written. Reading inside the block shows the changes. A batch inside a batch raises StoreError.
            - `compact()` rewrites the file with only what is still valid. When it is interrupted the old file is still there. Lifetimes stay as they were. Inside a batch it raises StoreError.
            - Changing a value that was passed in or returned never changes the store.
            - A file can be open only once at a time, in this or another program. A second `Store` raises StoreError. A program that crashed does not keep the file locked.
            - `close()` ends it and can be called twice. After that, everything else raises StoreError. `with Store(path) as store:` closes at the end.""",
        check=r'''
            import shutil, tempfile, time
            from kvlog import Store, StoreError
            base = pathlib.Path(tempfile.mkdtemp()); count = [0]
            class Clock:
                t = 1000.0
                def __call__(self): return self.t
            def fresh(): count[0] += 1; return base / f"s{count[0]}.db"
            def reopen(s, p, c=None): s.close(); return Store(p, now=c) if c else Store(p)
            def basic():
                p = fresh(); s = Store(str(p)); s.set("b", {"x": [1, None, "ü"]}); s.set("a", 0); assert s.keys() == ["a", "b"] and len(s) == 2 and s.get("a", 7) == 0 and s.get("no", 7) == 7
                assert s.delete("a") is True and s.delete("a") is False; s = reopen(s, p); ok = s.keys() == ["b"] and s.get("b") == {"x": [1, None, "ü"]}; s.close(); return ok
            check("set, get, delete and open again", basic)
            def none():
                p = fresh(); s = Store(p); s.set("a", None); s = reopen(s, p); ok = s.get("a", 5) is None and s.keys() == ["a"]; s.close(); return ok
            check("None is a value", none)
            def prefix():
                with Store(fresh()) as s:
                    for k in ("user:2", "user:10", "x"): s.set(k, 1)
                    return s.keys("user:") == ["user:10", "user:2"]
            check("prefix", prefix)
            def wrong():
                with Store(fresh()) as s:
                    bad = [("", 1, None), (5, 1, None), ("a", {1}, None), ("a", float("nan"), None), ("a", 1, 0), ("a", 1, -1), ("a", 1, "5")]
                    return all(raises(ValueError, lambda b=b: s.set(*b)) for b in bad) and len(s) == 0
            check("bad keys, values and ttl", wrong)
            def ttl():
                p, c = fresh(), Clock(); s = Store(p, now=c); s.set("a", 1, ttl=10); s.set("b", 1, ttl=10); s.set("b", 2); c.t += 9; assert s.get("a") == 1; c.t += 1.5
                assert s.get("a") is None and s.keys() == ["b"] and len(s) == 1 and s.delete("a") is False; s = reopen(s, p, c); ok = s.keys() == ["b"] and s.get("a", "no") == "no"; s.close(); return ok
            check("ttl", ttl)
            def on_disk():
                p = fresh(); s = Store(p); s.set("a", 1); size = p.stat().st_size; s.set("a", 2); grown = p.stat().st_size; s.delete("a"); ok = 0 < size < grown < p.stat().st_size; s.close(); return ok
            check("in the file at once", on_disk)
            def cut(amount):
                p = fresh(); s = Store(p); s.set("a", "first"); s.set("b", "second"); s.close(); raw = p.read_bytes(); p.write_bytes(raw[:-amount])
                s = Store(p); assert s.keys() == ["a"], s.keys(); s.set("c", 3); s = reopen(s, p); ok = s.keys() == ["a", "c"] and s.get("a") == "first"; s.close(); return ok
            check("a cut change at the end is dropped", lambda: cut(3) and cut(8))
            def garbage():
                p = fresh(); s = Store(p); s.set("a", "first"); s.close(); p.write_bytes(p.read_bytes() + b'\x00\xff{"a": "unfin'); s = Store(p); s.set("b", 1); s = reopen(s, p); ok = s.keys() == ["a", "b"]; s.close(); return ok
            check("half a change at the end is dropped", garbage)
            def damaged():
                p = fresh(); s = Store(p); s.set("a", "first"); s.set("b", "second"); s.set("c", "third"); s.close(); raw = p.read_bytes(); assert raw.count(b"first") == 1, "values are not readable in the file"
                hurt = raw.replace(b"first", b"fjrst"); p.write_bytes(hurt); return raises(StoreError, lambda: Store(p)) and p.read_bytes() == hurt
            check("damage in the middle", damaged)
            def after_damage():
                p = fresh(); s = Store(p); s.set("a", "first"); s.set("b", 2); s.close(); raw = p.read_bytes(); p.write_bytes(raw.replace(b"first", b"fjrst")); raises(StoreError, lambda: Store(p)); p.write_bytes(raw); s = Store(p); ok = s.get("a") == "first"; s.close(); return ok
            check("a failed start does not keep the lock", after_damage)
            def batch():
                p = fresh(); s = Store(p); s.set("a", 1)
                with s.batch(): s.set("a", 2); s.set("b", 3); assert s.get("a") == 2 and s.keys() == ["a", "b"]; s.delete("a"); assert s.get("a") is None
                s = reopen(s, p); ok = s.keys() == ["b"]; s.close(); return ok
            check("batch", batch)
            def undone():
                p = fresh(); s = Store(p); s.set("a", 1)
                def work():
                    with s.batch(): s.set("a", 2); s.set("b", 3); s.delete("a"); raise KeyError("x")
                assert raises(KeyError, work) and s.get("a") == 1 and s.keys() == ["a"]; s.set("c", 1); s = reopen(s, p); ok = s.keys() == ["a", "c"] and s.get("a") == 1; s.close(); return ok
            check("batch after an exception", undone)
            def cut_batch():
                p = fresh(); s = Store(p); s.set("a", 1); before = p.stat().st_size
                with s.batch(): s.set("a", 2); s.set("b", "x" * 50); s.set("c", 4)
                s.close(); raw = p.read_bytes()
                for end in range(before, len(raw), 7):
                    p.write_bytes(raw[:end]); s = Store(p); assert s.keys() == ["a"] and s.get("a") == 1, end; s.close()
                return True
            check("half a batch counts as nothing", cut_batch)
            def nested():
                with Store(fresh()) as s:
                    def work():
                        with s.batch():
                            s.set("a", 1)
                            assert raises(StoreError, lambda: s.batch().__enter__()) and raises(StoreError, s.compact)
                    work(); return s.get("a") == 1
            check("no batch and no compact inside a batch", nested)
            def compacted():
                p, c = fresh(), Clock(); s = Store(p, now=c)
                for n in range(50): s.set("a", "v" * 50 + str(n))
                s.set("t", 1, ttl=100); s.set("gone", "expired", ttl=1); s.set("d", 1); s.delete("d"); c.t += 5; size = p.stat().st_size; s.compact(); assert p.stat().st_size < size / 5 and b"expired" not in p.read_bytes()
                s.set("n", 1); assert s.keys() == ["a", "n", "t"]; s = reopen(s, p, c); assert s.keys() == ["a", "n", "t"]; c.t += 94; assert s.get("t") == 1; c.t += 2; ok = s.keys() == ["a", "n"]; s.close(); return ok
            check("compact", compacted)
            def interrupted():
                p = fresh(); s = Store(p); s.set("a", 1); s.set("a", 2); real = os.replace, os.rename
                def stop(*a, **k): raise OSError("power")
                os.replace = os.rename = stop
                try: raises(OSError, s.compact)
                finally: os.replace, os.rename = real
                assert s.get("a") == 2; s.set("b", 1); s = reopen(s, p); ok = s.keys() == ["a", "b"] and s.get("a") == 2; s.close(); return ok
            check("an interrupted compact loses nothing", interrupted)
            def copies():
                with Store(fresh()) as s: v = {"l": [1]}; s.set("a", v); v["l"].append(2); s.get("a")["l"].append(3); return s.get("a") == {"l": [1]}
            check("values are copies", copies)
            def once():
                p = fresh(); s = Store(p); assert raises(StoreError, lambda: Store(p)); r = subprocess.run([sys.executable, "-c", "import sys; from kvlog import *\ntry: Store(sys.argv[1])\nexcept StoreError: print('locked')", str(p)], capture_output=True, text=True, cwd=root, timeout=20); assert "locked" in r.stdout, r.stderr[-200:]; s.close(); Store(p).close(); return True
            check("open only once", once)
            def crashed():
                p = fresh(); subprocess.run([sys.executable, "-c", "import sys, os; from kvlog import Store\ns = Store(sys.argv[1]); s.set('a', 1); os._exit(1)", str(p)], cwd=root, timeout=20); s = Store(p); ok = s.get("a") == 1; s.close(); return ok
            check("a crashed program leaves no lock", crashed)
            def closed():
                s = Store(fresh()); s.close(); s.close(); return all(raises(StoreError, f) for f in (lambda: s.get("a"), lambda: s.set("a", 1), lambda: s.delete("a"), s.keys, lambda: len(s), s.compact, lambda: s.batch().__enter__()))
            check("after close", closed)
            check("has tests and a README", lambda: any(p.name.lower().startswith("readme") for p in root.iterdir()) and any("test" in p.name.lower() for p in root.rglob("*.py")))
            shutil.rmtree(base, ignore_errors=True)
        ''',
        good={"kvlog.py": STORE, "README.md": "# kvlog\n", "test_kvlog.py": "import kvlog\n"},
        bad={"kvlog.py": STORE.replace("if not self._live(key):\n                return False", "if key not in self.data:\n                return False").replace("self.data, self.pending = before, None", "self.pending = None").replace("copy.deepcopy(entry[0])", "entry[0]"), "README.md": "", "test_x.py": ""},
        misses=("ttl", "batch after an exception", "values are copies")),
    task(
        id="library", category="large change", held_out=True,
        prompt="""
            Add holds, late fees and longer loans to this library program. docs/rules.md says how they work. Put the new methods on `Library` in loans.py.

            Everything must survive `save` and `load`, and files written by the current version must still load. The command line gets `hold MEMBER ISBN DAY`, which prints "ok", and `fees MEMBER`, which prints the number. What works now must keep working. Follow the style of the code and extend the tests.""",
        files=LIBRARY,
        check=r'''
            import tempfile
            from loans import Library, LibraryError as E
            from storage import save, load
            base = pathlib.Path(tempfile.mkdtemp())
            def lib(copies=1):
                l = Library(); l.add_book("1", "Dune", copies); [l.join(m) for m in "abcd"]; return l
            def out():
                l = lib(); l.borrow("a", "1", 0); return l
            def queue():
                l = out(); l.place_hold("b", "1", 1); l.place_hold("c", "1", 1); return l
            check("hold and queue", lambda: queue().holds("1", 2) == ["b", "c"])
            check("hold only without a free copy", lambda: raises(E, lambda: lib().place_hold("b", "1", 0)) and raises(E, lambda: queue().place_hold("b", "1", 2)) and raises(E, lambda: out().place_hold("a", "1", 1)))
            check("hold of unknown members and books", lambda: raises(E, lambda: out().place_hold("x", "1", 1)) and raises(E, lambda: out().place_hold("b", "9", 1)))
            def kept():
                l = queue(); l.give_back("a", "1", 5); assert l.available("1", 5) == 0 and raises(E, lambda: l.borrow("c", "1", 6)) and raises(E, lambda: l.borrow("d", "1", 6)); assert l.borrow("b", "1", 8) == 22; return l.holds("1", 8) == ["c"]
            check("a copy is kept for the first", kept)
            def passed():
                l = queue(); l.give_back("a", "1", 5); assert raises(E, lambda: l.borrow("b", "1", 9)) and l.holds("1", 9) == ["c"]; assert raises(E, lambda: l.borrow("d", "1", 12)); return l.borrow("c", "1", 12) == 26
            check("the next one gets it after 3 days", passed)
            def ended():
                l = queue(); l.give_back("a", "1", 5); assert l.available("1", 12) == 0 and l.available("1", 13) == 1 and l.holds("1", 13) == []; return l.borrow("d", "1", 13) == 27
            check("available when all holds ended", ended)
            def looking():
                l = queue(); l.give_back("a", "1", 5); l.available("1", 30); l.holds("1", 30); return l.borrow("b", "1", 6) == 20
            check("asking about a later day changes nothing", looking)
            def cancel():
                l = queue(); l.give_back("a", "1", 5); l.cancel_hold("b", "1", 7); assert l.holds("1", 7) == ["c"] and l.borrow("c", "1", 10) == 24; return raises(E, lambda: l.cancel_hold("b", "1", 11))
            check("cancel passes the copy on", cancel)
            def cancel_waiting():
                l = queue(); l.cancel_hold("b", "1", 2); l.give_back("a", "1", 5); return l.borrow("c", "1", 5) == 19
            check("cancel while waiting", cancel_waiting)
            def two():
                l = lib(2); l.borrow("a", "1", 0); l.borrow("b", "1", 0); l.place_hold("c", "1", 1); l.place_hold("d", "1", 1); l.give_back("a", "1", 2); l.give_back("b", "1", 3); assert l.available("1", 3) == 0; l.borrow("d", "1", 4); l.borrow("c", "1", 5); return l.holds("1", 5) == []
            check("two copies for two holds", two)
            def shelf():
                l = queue(); l.add_book("1", "Dune", 1); return l.available("1", 2) == 1 and l.borrow("d", "1", 2) == 16 and l.holds("1", 2) == ["b", "c"]
            check("new copies are for the shelf", shelf)
            def fee():
                l = out(); l.give_back("a", "1", 14); assert l.fees("a") == 0; l.borrow("a", "1", 20); l.give_back("a", "1", 37); assert l.fees("a") == 60; l.pay("a", 20); return l.fees("a") == 40 and raises(E, lambda: l.pay("a", 41)) and l.fees("a") == 40
            check("fees and paying", fee)
            check("bad payments", lambda: (lambda l: l.give_back("a", "1", 20) or all(raises(E, lambda c=c: l.pay("a", c)) for c in (0, -5)) and l.fees("a") == 120)(out()))
            def most():
                l = out(); l.give_back("a", "1", 500); assert l.fees("a") == 1000 and raises(E, lambda: l.borrow("a", "1", 501)); l.borrow("b", "1", 501); assert raises(E, lambda: l.place_hold("a", "1", 502)); l.pay("a", 500); l.place_hold("a", "1", 503); return l.holds("1", 503) == ["a"]
            check("at most 1000, and 500 is still fine", most)
            def longer():
                l = out(); assert l.extend("a", "1", 14) == 28 and raises(E, lambda: l.extend("a", "1", 15)) and l.overdue(28) == []; l.give_back("a", "1", 29); return l.fees("a") == 20
            check("extend once", longer)
            check("extend refused", lambda: raises(E, lambda: out().extend("a", "1", 15)) and raises(E, lambda: queue().extend("a", "1", 3)) and raises(E, lambda: out().extend("b", "1", 3)))
            def saved():
                l = queue(); l.extend if False else None; l.give_back("a", "1", 20); p = base / "l.json"; save(l, p); l = load(p); assert l.fees("a") == 120 and l.holds("1", 20) == ["b", "c"] and l.available("1", 20) == 0; l.borrow("b", "1", 21); l.cancel_hold("c", "1", 21); assert l.extend("b", "1", 22) == 49; save(l, p); return raises(E, lambda: load(p).extend("b", "1", 23))
            check("save and load", saved)
            def old():
                p = base / "old.json"; p.write_text('{"version": 1, "books": {"1": {"title": "Dune", "copies": 1}}, "members": {"a": {}, "b": {}}, "loans": [{"member": "a", "isbn": "1", "due": 14}]}'); l = load(p); l.place_hold("b", "1", 2); assert l.extend and l.fees("a") == 0; l.give_back("a", "1", 15); return l.fees("a") == 20 and l.borrow("b", "1", 15) == 29
            check("regression: old files load", old)
            def command():
                p = base / "c.json"; save(out(), p); a = run("cli.py", p, "hold", "b", "1", "3"); b = run("cli.py", p, "hold", "b", "1", "3"); c = run("cli.py", p, "return", "a", "1", "16"); d = run("cli.py", p, "fees", "a"); return (a.returncode, a.stdout.strip(), b.returncode, c.returncode, d.stdout.strip()) == (0, "ok", 1, 0, "40") and b.stderr.strip() and "Traceback" not in b.stderr
            check("command line", command)
            check("regression: borrow and overdue", lambda: (lambda l: l.available("1", 1) == 0 and l.overdue(15) == [("a", "1")] and raises(E, lambda: l.borrow("b", "1", 1)) and raises(E, lambda: l.borrow("b", "7", 1)))(out()))
            check("regression: own tests pass", lambda: run("-m", "unittest").returncode == 0)
        ''',
        good={"loans.py": LOANS_DONE, "storage.py": LIBRARY["storage.py"].replace('"loans": library.loans}', '"loans": library.loans, "queues": library.queues}').replace('data["loans"]\n', 'data["loans"]\n        library.queues = data.get("queues", {})\n'),
              "cli.py": LIBRARY["cli.py"].replace('''            else:
                print("unknown''', '''            elif command == "hold":
                library.place_hold(rest[0], rest[1], int(rest[2]))
                print("ok")
            elif command == "fees":
                print(library.fees(rest[0]))
            else:
                print("unknown''')},
        bad={"loans.py": LOANS_DONE.replace('late["until"] + 1', 'day').replace("> 500", ">= 500"), "storage.py": LIBRARY["storage.py"].replace('"loans": library.loans}', '"loans": library.loans, "queues": library.queues}').replace('data["loans"]\n', 'data["loans"]\n        library.queues = data["queues"]\n')},
        misses=("available when all holds ended", "at most 1000, and 500 is still fine", "regression: old files load")),
]
