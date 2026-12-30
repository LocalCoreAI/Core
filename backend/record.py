"""Compares what a finished reply says about its tools with what is on record.

Two slips are common in local models: they name the wrong tool for a result, and they retype output in another order. Both can be
settled without a model, because Core knows what ran. Only a clear contradiction is touched."""
import json
import re

RECORD = "The tool record"    # Starts the detail of these checks, so Details can name them.

_NOT_NOW = re.compile(r"\b(?:earlier|previous(?:ly)?|before|last time|would|could|can|you|if|did(?:n['’]t| not)|not|never|without|instead of|unable|couldn['’]t|cannot|can['’]t|wasn['’]t)\b", re.I)
_DID = r"(?:ran|used|executed|comput(?:ed|es)|calculated|checked|verified|confirmed|evaluated|worked (?:it |this |that )?out|added (?:it |them )?up|summed|found)"


def _claim(tool: str) -> tuple[re.Pattern, re.Pattern]:
    """What the writer says it did, and wording that a lesson about the tool could use too."""
    tool += r"(?!['’]s)"
    return re.compile(
        rf"\b(?:I|we)(?:['’]ve| have)?\s+(?:just |also |then |first )?{_DID}\b[^.!?\n]{{0,90}}\b{tool}\b", re.I | re.M), re.compile(
        rf"(?:^|[(*_,;:–—]|\b(?:is|was|were|are|result|and|as)\s)\s*{_DID}\b[^.!?\n]{{0,60}}\b(?:in|with|using|via|by|through) (?:the |a |local )?{tool}\b"
        rf"|\b{tool}\b(?: sandbox| code| script| run| tool)?\s+(?:returned|gave|confirm(?:s|ed)|computed|calculated|printed|says|said|shows|showed|found|got)\b"
        rf"|\b(?:according to|per|output (?:of|from)|result (?:of|from)|(?:in|with|using|via) the local) (?:the )?{tool}\b", re.I | re.M)


CLAIMS = {"python": _claim("python"), "calculate": _claim("calculator")}
NAMES = {"python": "Python", "calculate": "the calculator"}
SENTENCE = re.compile(r"[^.!?\n]*(?:[.!?](?=\S)[^.!?\n]*)*(?:[.!?]+|\n|\Z)")
FENCE = re.compile(r"^(?P<mark>`{3,}|~{3,})(?P<lang>[^\n`]*)\n(?P<body>.*?)\n(?P=mark)[ \t]*$", re.M | re.S)
NUMBER = re.compile(r"(?<![\w.])-?\d[\d,]*(?:\.\d+)?")


def _numbers(text: str) -> set[str]:
    return {number.replace(",", "").rstrip(".") for number in NUMBER.findall(text)}


def _values(run) -> dict:
    try:
        value = json.loads(run.output)
    except ValueError:
        return {}
    return value if isinstance(value, dict) else {}


def ran(run) -> bool:
    """A program that ended with an error did run."""
    return run.ok or _values(run).get("exit_code") is not None


def prose(answer: str) -> str:
    """The answer with its code blanked out, so places stay the same."""
    return re.sub(r"`[^`\n]*`", lambda m: " " * len(m[0]), FENCE.sub(lambda m: re.sub(r"[^\n]", " ", m[0]), answer))


def _shown(number: str) -> str:
    return f"{int(number):,}" if re.fullmatch(r"\d{5,}", number) else number


def wrong_tools(answer: str, runs, asked_python: bool = False, reason: str = "", lesson: bool = False) -> str:
    """A line that says which tool did the work, when the reply names another one or passes over a request for Python."""
    done = {name: [run for run in runs if run.name == name and ran(run)] for name in CLAIMS}
    text, notes = prose(answer), []
    results = {name: set().union(*(_numbers(run.output) | (_numbers(json.dumps(run.inputs)) if name == "python" else set()) for run in found)) if found else set()
               for name, found in done.items()}
    loose = not lesson and (asked_python or any(done.values()))
    for name, patterns in CLAIMS.items():
        other = "calculate" if name == "python" else "python"
        for match in sorted((m for pattern in patterns[:2 if loose else 1] for m in pattern.finditer(text)), key=lambda m: m.start()):
            # Look at the whole sentence and at the one before it, which often holds the number.
            start = max((m.start() for m in SENTENCE.finditer(text) if m.start() <= match.start() and m[0]), default=0)
            end = next((m.end() for m in SENTENCE.finditer(text, match.start()) if m[0].strip()), len(text))
            if _NOT_NOW.search(text[start:end]) or re.search(r"\bcalculator\b" if name == "python" else r"\bpython\b", text[start:end], re.I):
                continue
            line = text.rfind("\n", 0, match.start()) + 1
            stated = _numbers(text[line:end])
            borrowed = sorted((stated & results[other]) - results[name], key=lambda n: -len(n))
            if done[name] and not (borrowed and len(borrowed[0].lstrip("-")) > 1):
                continue
            helper = f" {NAMES[other][0].upper()}{NAMES[other][1:]} worked out {_shown(borrowed[0])}." if borrowed else ""
            if done[name]:
                notes.append(helper.strip()[:-1] + f", not {NAMES[name]}.")
            else:
                notes.append(f"{NAMES[name][0].upper()}{NAMES[name][1:]} did not run for this reply.{helper}")
            break
    if asked_python and not done["python"] and not notes and not re.search(
            r"\bpython\b[^.!?\n]{0,80}\b(?:not|n['’]t|unavailable|off|failed|declined)\b|\b(?:not|n['’]t|unable|without|instead of)\b[^.!?\n]{0,80}\bpython\b", text, re.I):
        instead = " The calculator did the arithmetic." if done["calculate"] else ""
        notes.append(f"You asked for Python, but it did not run for this reply.{' ' + reason if reason else ''}{instead}")
    return " ".join(dict.fromkeys(notes))


# Output that is quoted -------------------------------------------------------------------------------------------------

OUTPUT = re.compile(r"\b(?:output|outputs|result|results|prints?|printed|returned|stdout|stderr|console|terminal|log|trace)\b", re.I)
EXACT = re.compile(r"\b(?:exact(?:ly)?|verbatim|word for word|unmodified|unaltered|raw|literal(?:ly)?|as printed|character for character)\b", re.I)
ASKS_EXACT = re.compile(r"\b(?:exact|verbatim|raw|literal|unmodified|full)\b[^.!?\n]{0,60}\boutput\b|\boutput\b[^.!?\n]{0,40}\b(?:exactly|verbatim|word for word|unmodified|as is)\b", re.I)
ARRANGED = re.compile(r"\b(?:sort(?:ed|ing)?|reorder(?:ed)?|re-?arrang\w+|rank(?:ed)?|group(?:ed)?|alphabetical\w*|ascending|descending|revers\w+|summar\w+|filter(?:ed)?|simplified|shortened|abridged|order(?:ed)? by)\b", re.I)
GAP = re.compile(r"\s*(?:\[?(?:…|\.\.\.)\]?.*|\[(?:snip|truncated|cut).*\])\s*", re.I)
FRAME = re.compile(r"\s*(?:PS [^>\n]*>|>>?>? |\$ |C:\\[^>\n]*>).*|\s*\[?(?:process )?exit(?:ed)?(?: with)?(?: code| status)?[:= ]+-?\d+\]?\.?\s*", re.I)
LOST = "characters left out"
MIXED = "*Core records normal output and errors separately. In which order the two were mixed is not known.*"
SHORTENED = "*This is not the complete output. Core kept only its beginning and end.*"


REPEATED = re.compile(r"\[the line above came (\d+) times\]")


def _lines(text: str) -> list[str]:
    lines = [line.rstrip() for line in text.replace("\r\n", "\n").split("\n")]
    while lines and not lines[0]:
        lines.pop(0)
    while lines and not lines[-1]:
        lines.pop()
    return lines


def _expanded(text: str) -> list[str]:
    lines = []
    for line in _lines(text):
        # Core shortens equal lines for the model. The program printed all of them.
        again = REPEATED.fullmatch(line) if lines else None
        lines += [lines[-1]] * (min(int(again[1]), 500) - 1) if again else [line]
    return lines


def streams(runs) -> list[list[str]]:
    """Every output on record, newest first. The two streams of one command may also be quoted together."""
    found = []
    for run in reversed(runs):
        value = _values(run)
        out, err = (str(value.get(a) or value.get(b) or "") for a, b in (("output", "stdout"), ("errors", "stderr"))) if run.name in ("run_command", "python") else ("", "")
        for text in (out, err, *((f"{out}\n{err}", f"{err}\n{out}") if out.strip() and err.strip() else ())):
            if lines := _expanded(text):
                found.append(lines)
    return found


def _woven(block: list[str], runs) -> bool:
    """Both streams of one command, mixed line by line, each still in its own order."""
    for run in runs:
        value = _values(run) if run.name == "run_command" else {}
        out, err = (_expanded(str(value.get(name) or "")) for name in ("output", "errors"))
        if not out or not err or len(block) != len(out) + len(err) or len(block) > 400:
            continue
        reached = {0}    # how many lines of normal output can be used up so far
        for at, line in enumerate(block):
            reached = {used + 1 for used in reached if used < len(out) and out[used] == line} | {
                used for used in reached if at - used < len(err) and err[at - used] == line}
        if len(out) in reached:
            return True
    return False


def _within(block: list[str], lines: list[str]) -> bool:
    return any(lines[n:n + len(block)] == block for n in range(len(lines) - len(block) + 1))


def _faithful(block: list[str], lines: list[str]) -> bool:
    """The block is on record as it stands. Marks for left out parts are fine."""
    at, part = 0, []
    for line in [*block, "…"]:
        if not GAP.fullmatch(line):
            part.append(line)
            continue
        if part:
            place = next((n for n in range(at, len(lines) - len(part) + 1) if lines[n:n + len(part)] == part), None)
            if place is None:
                return False
            at, part = place + len(part), []
    return True


def true_output(answer: str, request: str, runs) -> tuple[str, list[str]]:
    """The reply with quoted output as it was printed, and what was changed."""
    known, changes = streams(runs), []
    if not known or ARRANGED.search(request):
        return answer, []
    for match in reversed(list(FENCE.finditer(answer))):
        before = [line for line in answer[:match.start()].split("\n") if line.strip()][-2:]
        label = " ".join([*before, match["lang"]])[-300:]
        if not OUTPUT.search(label) or ARRANGED.search(label) or match["lang"].strip().lower() in ("diff", "mermaid"):
            continue
        whole = match["body"].split("\n")
        block = [line.rstrip() for line in whole if not FRAME.fullmatch(line)]
        block = _lines("\n".join(block))
        if not block or any(_faithful(block, lines) for lines in known):
            continue
        exact = bool(EXACT.search(label) or ASKS_EXACT.search(request))
        if _woven(block, runs):
            if exact:
                answer = f"{answer[:match.end()]}\n\n{MIXED}{answer[match.end():]}"
                changes.append(f"{RECORD} keeps normal output and errors apart. The reply says so now.")
            continue
        order = sorted(block)
        right = next((lines[n:n + len(block)] for lines in known for n in range(len(lines) - len(block) + 1) if sorted(lines[n:n + len(block)]) == order), None)
        what = "in another order than they were printed"
        if right is None:
            if not exact:
                continue
            # Which output was meant is clear only when at least half of the lines are from it.
            real = [line for line in block if line and not GAP.fullmatch(line)]
            right = max((lines for lines in known if len(real) > 1), key=lambda lines: sum(line in lines for line in real), default=None)
            if right is None or sum(line in right for line in real) * 2 < len(real):
                continue
            if any(LOST in line for line in right):
                answer = f"{answer[:match.end()]}\n\n{SHORTENED}{answer[match.end():]}"
                changes.append(f"{RECORD} only has the beginning and the end of this long output. The reply says so now.")
                continue
            what = "differently from what was printed"
            if len(right) > 60:
                note = "\n\n*This block is not the exact output. The complete one is in the step above.*"
                answer = answer[:match.end()] + note + answer[match.end():]
                changes.append(f"{RECORD} differs from the output in the reply. The reply says so now.")
                continue
        framed, first = [], True
        for line in whole:
            if FRAME.fullmatch(line):
                framed.append(line)
            elif first:
                framed, first = [*framed, *right], False
        start, end = match.span("body")
        answer = answer[:start] + "\n".join(framed) + answer[end:]
        changes.append(f"{RECORD} was used for the output in the reply, which showed lines {what}.")
    return answer, changes[::-1]


def settled(answer: str, request: str, runs, asked_python: bool = False, reason: str = "", lesson: bool = False) -> tuple[str, list[str]]:
    """Everything above for a Thread reply."""
    answer, changes = true_output(answer, request, runs)
    if note := wrong_tools(answer, runs, asked_python, reason, lesson):
        answer = f"{answer.rstrip()}\n\n> **What ran:** {note}"
        changes.append(f"{RECORD} says: {note}")
    return answer, changes
