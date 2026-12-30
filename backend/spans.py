"""Checks the steps between dates that a reply shows, such as `Dec 29 ──2 days──▶ Dec 31`.

A model can get the final date from a tool and still make up the steps in between. Dates and day counts can be settled without a
model, whatever day the counting starts on, so this works for invented dates too. Only steps that are written out in a form that is
understood for certain are touched. What stands in the request, in a quote or in recorded output is not Core's to change."""
import re
from datetime import date, timedelta
from typing import NamedTuple

RECORD = "The calendar"    # Starts the detail of these checks, so Details can name them.

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MONTHS = ("January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December")
_month = "|".join(sorted({name for month in MONTHS for name in (month, month[:3], "Sept")}, key=lambda name: -len(name)))
_day = "|".join(name for day in DAYS for name in (day, day[:3]))
DATE = re.compile(rf"(?<![\w/-])(?:(?P<weekday>{_day})\.?,?\s+)?(?:(?P<month>{_month})\.?\s+(?P<day>\d{{1,2}})(?:st|nd|rd|th)?(?![\d:%])(?:,?\s+(?P<year>\d{{4}})(?!\d))?"
                  rf"|(?P<day2>\d{{1,2}})(?:st|nd|rd|th)?\s+(?P<month2>{_month})\b\.?(?:,?\s+(?P<year2>\d{{4}})(?!\d))?|(?P<iso>\d{{4}}-\d\d-\d\d)(?![\w-]))")

FENCE = re.compile(r"^(?P<mark>`{3,}|~{3,})(?P<lang>[^\n`]*)\n(?P<body>.*?)(?:\n(?P=mark)[ \t]*$|\Z)", re.M | re.S)
QUOTE = re.compile(r"^>[^\n]*$|~~[^~\n]+~~|“[^”\n]*”|\"[^\"\n]*\"", re.M)
OTHER_COUNT = re.compile(r"\b(?:(?:business|working|work|school|trading|banking) ?days?|week ?days|excluding|skipping|not counting|counting both|inclusive(?:ly)?|both (?:days|ends))\b|30/360", re.I)
OTHER_CALENDAR = re.compile(r"\b(?:fictional|invented|imaginary|made-up|own|different|alien|fantasy|lunar|hebrew|islamic|julian) calendar\b|\b\d+[- ]day months?\b|\bmonths? (?:all |each |always )?(?:has|have|having|with|of) \d+ days\b", re.I)
DENIED = re.compile(r"\b(?:not|n['’]t|wrong(?:ly)?|incorrect(?:ly)?|mistake[ns]?|instead of|rather than|claim(?:s|ed)?|said|says|should (?:be|have)|if|unless)\b", re.I)

ARROW = re.compile(r"[→▶►➜➔➡⟶⇒↓▼⬇▾]|[-=─━═]+>|>[-=]+")
_DRAWN = re.compile(r"[\s─━═╌┄│┃|\-–—>→▶►➜➔➡⟶⇒↓▼⬇▾*_=~()\[\]+]+")
LABEL = re.compile(r"(?P<n>\d{1,5})\s*(?P<unit>days?|d)?(?P<rest>\s+(?:later|more|pass|passes))?")
AFTER = re.compile(r"\s*[*_]*\s*(?::|=|\(|\||│|is|are)\s*[*_]*(?P<n>\d{1,5})\s*(?P<unit>days?)\b", re.I)
IS = r"(?:is|was|will be|falls on|lands on|gives|makes|=|→)"
FROM = re.compile(r"(?<![\d.,])(?P<n>\d{1,5})\s+(?P<unit>days?)\s+(?P<way>from|after|past|before)\s+[*_]*$", re.I)
LEADS = re.compile(rf"[*_]*,?\s+{IS}\s+(?:on\s+)?(?:an?\s+)?[*_]*$|[*_]*\s*[=→]\s*[*_]*$", re.I)
BOTH = re.compile(r"(?P<n>\d{1,5})?\s*(?P<unit>days?)?\s*\b(?P<way>from|between)\s+[*_]*$", re.I)
TAKES = re.compile(r"[*_]*,?\s+(?:is|are|=|takes|spans|makes|gives|there are|that is|that['’]s|equals)\s+(?:exactly |only |just )?[*_]*(?P<n>\d{1,5})\s+(?P<unit>days?)\b", re.I)
STEP = re.compile(r"(?<![\d.,/-])(?P<n>\d{1,4})(?:\s+(?:more|further|additional|remaining|other))?(?:\s+(?P<unit>days?))?(?:\s+(?:more|later|remaining))?"
                  r"(?:(?:\s+(?:to|gets?|takes?|brings?|carries|carry|leads?|goes|go|reach(?:es)?|you|us|it|that|end|ends|up|lands?|falls?|then|will))*\s+(?:to|until|reach(?:es)?)"
                  r"|(?:\s+(?:that|then|will|it))*\s+(?:lands?|falls?|ends?|arrives?)\s+(?:you\s+|us\s+)?(?:up\s+)?(?:on|at))\s+(?:the\s+)?[*_]*$", re.I)
ORDERED = re.compile(r"\b(?:more|remaining|another|then|further|rest|additional|finally|left)\b", re.I)
STATED = re.compile(r"\b(?:today|now|the (?:current )?date|the day|current date)(?:['’]s date)?\s*(?:is|was|were|=|:)\s*(?:currently\s+|really\s+)?[*_]*$", re.I)


DAYS_SHORT = [day[:3] for day in DAYS]
WEEK = re.compile(rf"\b(?P<from>{_day})\s*(?:\+|plus)\s*(?P<n>\d{{1,5}})(?:\s+days?)?\s+(?:=|→|is|gives|makes|falls on|lands on)\s+(?:an?\s+)?[*_]*(?P<to>{_day})\b")


class Node(NamedTuple):
    start: int
    end: int
    month: int
    day: int
    year: int | None
    weekday: str | None
    text: str


class Edge(NamedTuple):
    """`count` days lead from `first` to `last`. The premise is what a mistake is not blamed on."""
    first: Node
    last: Node
    count: int
    place: tuple[int, int]
    unit: bool
    premise: str = ""        # "count" when the sentence asks which day follows
    loose: bool = False      # one day less is fine too, as in "between"


def nodes(text: str) -> list[Node]:
    found = []
    for match in DATE.finditer(text):
        if match["iso"]:
            year, month, day = map(int, match["iso"].split("-"))
        else:
            name = match["month"] or match["month2"]
            month = next(n for n, full in enumerate(MONTHS, 1) if full.startswith(name[:3]))
            day, year = int(match["day"] or match["day2"]), int(match["year"] or match["year2"] or 0) or None
        if 1 <= month <= 12 and 1 <= day <= (29 if month == 2 else 30 if month in (4, 6, 9, 11) else 31):
            found.append(Node(*match.span(), month, day, year, match["weekday"], match[0]))
    return found


def stated_day(text: str, today: date) -> date | None:
    """The day that a message sets as today, such as "assume today is January 1, 2020"."""
    for node in nodes(text):
        if STATED.search(text[max(0, node.start - 60):node.start]):
            return _at(node, node.year or today.year)
    return None


def _at(node: Node, year: int) -> date | None:
    try:
        return date(year, node.month, node.day)
    except ValueError:
        return None


def _near(node: Node, other: date, forward: bool) -> date | None:
    """The closest such day on or after another one, or on or before it."""
    for step in range(9):
        day = _at(node, other.year + (step if forward else -step))
        if day and (day >= other if forward else day <= other):
            return day
    return None


class Calendar:
    """Gives dates without a year the one that the rest of the text means."""

    def __init__(self, texts, anchor: date | None):
        self.known: dict[tuple[int, int], int] = {}
        for text in texts:
            for node in nodes(text):
                if node.year:
                    self.known.setdefault((node.month, node.day), node.year)
        if anchor:
            self.known.setdefault((anchor.month, anchor.day), anchor.year)

    def pairs(self, first: Node, last: Node) -> list[tuple[date, date]]:
        """Every reading that is possible. Without any year, whether February has 29 days can stay open."""
        a = first.year or self.known.get((first.month, first.day))
        b = last.year or self.known.get((last.month, last.day))
        start, end = a and _at(first, a), b and _at(last, b)
        if a and not start or b and not end:
            return []
        if start and end:
            # A year that was only looked up must not turn a short step around.
            if end < start and not last.year:
                end = _near(last, start, True)
            return [(start, end)]
        if start:
            return [(start, _near(last, start, True))]
        if end:
            return [(_near(first, end, False), end)]
        found = []
        for year in (2023, 2024, 2025):
            if (start := _at(first, year)) and (end := _near(last, start, True)):
                found.append((start, end))
        return found

    def days(self, first: Node, last: Node) -> set[int]:
        return {(end - start).days for start, end in self.pairs(first, last) if start and end}

    def walk(self, stops: list[Node]) -> list[list[date]]:
        """The dates of connected steps. A year that one of them has counts for all."""
        sure = next((n for n, stop in enumerate(stops) if stop.year or self.known.get((stop.month, stop.day))), None)
        if sure is None:
            begins = [day for year in (2023, 2024, 2025) if (day := _at(stops[0], year))]
            sure = 0
        else:
            begins = [_at(stops[sure], stops[sure].year or self.known[stops[sure].month, stops[sure].day])]
        found = []
        for begin in begins:
            days = [begin]
            for stop in stops[sure + 1:]:
                days.append(days[-1] and (_at(stop, stop.year) if stop.year else _near(stop, days[-1], True)))
            for stop in reversed(stops[:sure]):
                days.insert(0, days[0] and (_at(stop, stop.year) if stop.year else _near(stop, days[0], False)))
            if all(days):
                found.append(days)
        return found


def _edges(text: str, base: int = 0) -> list[Edge]:
    """Every written step in a piece of text that has no other line in between."""
    found, dates = [], nodes(text)
    for first, last in zip(dates, dates[1:]):
        gap = text[first.end:last.start]
        inner = _DRAWN.sub(" ", gap).strip()
        arrow = bool(ARROW.search(gap))
        if label := LABEL.fullmatch(inner):
            minus = re.search(r"[-−–]\s*\d+\s*days?\s*=", gap)
            if not minus and (arrow or "+" in gap and "=" in gap):
                spot = re.search(r"\d{1,5}(?:\s*days?\b)?", gap)
                found.append(Edge(first, last, int(label["n"]), (first.end + spot.start(), first.end + spot.end()), bool(label["unit"])))
        elif re.fullmatch(r"\s*[*_]*\s*(?:\+|plus)\s*\d{1,5}\s+days\s+(?:is|=|gives|makes|lands on|→)\s+(?:an?\s+)?[*_]*", gap, re.I):
            spot = re.search(r"\d{1,5}\s+days?", gap)
            found.append(Edge(first, last, int(spot[0].split()[0]), (first.end + spot.start(), first.end + spot.end()), True, "count"))
        elif (lead := FROM.search(text[:first.start])) and LEADS.fullmatch(gap):
            a, b = (last, first) if lead["way"].lower() == "before" else (first, last)
            found.append(Edge(a, b, int(lead["n"]), (lead.start("n"), lead.end("unit")), True, "count"))
        elif not inner and arrow or re.fullmatch(r"[*_]*\s+(?:to|until|and)\s+[*_]*", gap, re.I):
            lead = BOTH.search(text[:first.start])
            tail = (TAKES if lead else AFTER).match(text, last.end) or (AFTER.match(text, last.end) if lead else None)
            alone = not ARROW.search(text[:first.start].rsplit("\n", 1)[-1]) and not ARROW.match(text[last.end:].lstrip(" *_"))
            loose = bool(lead and lead["way"].lower() == "between")
            if lead and lead["n"] and lead["unit"]:
                found.append(Edge(first, last, int(lead["n"]), (lead.start("n"), lead.end("unit")), True, "", loose))
            elif tail and alone and (arrow or lead):
                found.append(Edge(first, last, int(tail["n"]), (tail.start("n"), tail.end("unit")), True, "", loose))
    return found


def _steps(sentence: str, anchor: Node | None) -> list[tuple[Node, Node, Edge]]:
    """Steps told in words: "2 days get you to December 31, 31 more to January 31"."""
    found, before, begin = [], anchor, None
    if not ORDERED.search(sentence) or not re.search(r"\d\s+(?:more\s+)?days?\b", sentence):
        return []
    at = 0
    for node in nodes(sentence):
        lead = sentence[at:node.start]
        step = STEP.search(lead)
        if step and before and not re.search(r"\d|\byear['’-]?s?[ -]end\b|\bend of\b", lead[:step.start()]):
            begin = begin or before
            found.append((before, begin, Edge(before, node, int(step["n"]), (at + step.start("n"), at + (step.end("unit") if step["unit"] else step.end("n"))), bool(step["unit"]))))
            before = node
        elif step or found:
            # Something in between is not understood, so what follows it is not judged.
            before, begin = (None, None) if step else (node, node)
        else:
            before = node
        at = node.end
    return found


def _write(node: Node, day: date) -> str:
    """Another day in the form of the first one."""
    old = node.text
    if re.fullmatch(r"\d{4}-\d\d-\d\d", old):
        return day.isoformat()
    match = DATE.fullmatch(old)
    parts = []
    if match["weekday"]:
        parts.append((match.span("weekday"), DAYS[day.weekday()][:None if len(match["weekday"]) > 3 else 3]))
    name = "month" if match["month"] else "month2"
    parts.append((match.span(name), MONTHS[day.month - 1][:None if len(match[name]) > 4 or match[name] in MONTHS else 3]))
    spot = match.span("day" if match["day"] else "day2")
    end = re.match(r"(?:st|nd|rd|th)", old[spot[1]:])
    suffix = "th" if 10 < day.day % 100 < 14 else {1: "st", 2: "nd", 3: "rd"}.get(day.day % 10, "th")
    parts.append(((spot[0], spot[1] + (2 if end else 0)), f"{day.day}{suffix if end else ''}"))
    if match["year"] or match["year2"]:
        parts.append((match.span("year" if match["year"] else "year2"), str(day.year)))
    for (start, stop), new in sorted(parts, reverse=True):
        old = old[:start] + new + old[stop:]
    return old


def _count(text: str, place: tuple[int, int], number: int) -> str:
    """The right number in place of the wrong one, as wide as before when it is part of a drawing."""
    old = text[slice(*place)]
    digits = re.match(r"\d+", old)[0]
    new = str(number) + old[len(digits):]
    new = re.sub(r"\bdays?\b", "day" if number == 1 else "days", new) if re.search(r"\bdays?\b", new) else new
    line = text[place[0] - 1:place[0]]
    return line * (len(old) - len(new)) + new if line in tuple("─━═") else new


def _parts(answer: str) -> list[tuple[int, str]]:
    """Pieces that can hold connected steps: a whole drawing, or one line of text."""
    parts, at = [], 0
    for fence in FENCE.finditer(answer):
        parts += _split(answer, at, fence.start())
        if fence["lang"].strip().lower() in ("", "text", "txt", "plain", "plaintext", "ascii", "diagram", "mermaid"):
            body, start = fence["body"], fence.start("body")
            # Steps drawn from top to bottom belong together. Lines that each hold their own steps do not.
            lines = body.split("\n")
            if sum(len(nodes(line)) > 1 for line in lines):
                for line in lines:
                    parts.append((start, line))
                    start += len(line) + 1
            else:
                parts.append((start, body))
        at = fence.end()
    return parts + _split(answer, at, len(answer))


def _split(answer: str, start: int, end: int) -> list[tuple[int, str]]:
    return [(start + line.start(), line[0]) for line in re.finditer(r"[^\n]+", answer[start:end])]


def right_steps(answer: str, request: str, today: date | None = None, outputs=()) -> tuple[str, list[str]]:
    """The reply with wrong steps between dates put right, and what was changed. `today` is only used for its year."""
    if not (DATE.search(answer) or WEEK.search(answer)) or OTHER_COUNT.search(request) or OTHER_CALENDAR.search(request):
        return answer, []
    anchor_day = stated_day(request, today or date.today()) or today
    calendar = Calendar((request, answer), anchor_day)
    asked = {int(n) for n in re.findall(r"(?<![\d.,])(\d{1,5})[ -]days?\b", request, re.I)}
    given = {(node.month, node.day) for node in nodes(request)}
    printed = {line.strip() for lines in outputs for line in lines if line.strip()}
    edits: dict[tuple[int, int], str] = {}
    changes, unclear = [], []

    def plain(day: date) -> str:
        return f"{MONTHS[day.month - 1]} {day.day}"

    def fix_count(offset, text, edge, right, between):
        start, end = between
        edits[(offset + edge.place[0], offset + edge.place[1])] = _count(text, edge.place, right)
        changes.append(f"{RECORD} has {right} day{'s' * (right != 1)} from {plain(start)} to {plain(end)}, not {edge.count}.")

    def fix_day(offset, node, day):
        if (new := _write(node, day)) != node.text:
            edits[(offset + node.start, offset + node.end)] = new
            changes.append(f"{RECORD} gives {DAYS[day.weekday()]}, {plain(day)}, {day.year}, not {node.text}.")

    def begin(edge):
        return min(edge.first.start, edge.last.start, edge.place[0])

    for offset, text in _parts(answer):
        if text.strip() in printed or text.strip() and text.strip() in request or QUOTE.match(text) or OTHER_COUNT.search(text):
            continue
        edges = _edges(text)
        hidden = [match.span() for match in QUOTE.finditer(text)]
        edges = [edge for edge in edges if not any(a <= edge.place[0] < b for a, b in hidden)
                 and not DENIED.search(text[max(text.rfind(". ", 0, begin(edge)), text.rfind("\n", 0, begin(edge)), 0):begin(edge)])
                 and text[begin(edge):max(edge.first.end, edge.last.end)] not in request]
        if not any(edge.unit for edge in edges) and not asked:
            edges = []
        while edges:
            chain = [edges.pop(0)]
            while edges and edges[0].first.start == chain[-1].last.start and not chain[-1].premise:
                chain.append(edges.pop(0))
            ways = calendar.walk([chain[0].first, *(edge.last for edge in chain)])
            spans = [{(way[n + 1] - way[n]).days for way in ways} for n in range(len(chain))]
            stops = [chain[0].first, *(edge.last for edge in chain)]
            sure = len(ways) == 1 and any(stop.year or (stop.month, stop.day) in calendar.known for stop in stops)
            wrong = [edge for edge, days in zip(chain, spans) if days and edge.count not in days and not (edge.loose and edge.count + 1 in days)]
            if not wrong:
                if sure:
                    for stop, day in zip(stops, ways[0]):
                        calendar.known.setdefault((day.month, day.day), day.year)    # the next line can go on from here
                        if stop.weekday and not DAYS[day.weekday()].startswith(stop.weekday[:3]):
                            fix_day(offset, stop, day)
                continue
            whole = {(way[-1] - way[0]).days for way in ways}
            start = ways[0][0] if len(whole) == 1 else None
            total, reached = sum(edge.count for edge in chain), next(iter(whole))
            known = bool(chain[0].first.year or calendar.known.get((chain[0].first.month, chain[0].first.day)))
            fixed = {(edge.last.month, edge.last.day) for edge in chain} & given
            by_count = start and known and not fixed and (chain[0].premise == "count" or total in asked and reached not in asked)
            if chain[0].premise == "count" and known is not None and fixed and (chain[0].first.month, chain[0].first.day) not in given and len(ways) == 1:
                fix_day(offset, chain[0].first, ways[0][1] - timedelta(days=chain[0].count))    # "60 days before March 1"
            elif by_count:
                # The number of days was asked for, so a date must be wrong.
                day = start
                for edge in chain:
                    day += timedelta(days=edge.count)
                    fix_day(offset, edge.last, day)
            elif all(len(days) == 1 for edge, days in zip(chain, spans) if edge in wrong) and not (asked and total not in asked and reached not in asked and len(chain) > 1) \
                    and not any(edge.premise == "count" or edge.count in asked and len(chain) == 1 for edge in wrong):
                for n, (edge, days) in enumerate(zip(chain, spans)):
                    if edge in wrong:
                        fix_count(offset, text, edge, next(iter(days)), ways[0][n:n + 2])
            else:
                for n, (edge, days) in enumerate(zip(chain, spans)):
                    if edge in wrong and len(days) == 1:
                        unclear.append(f"{plain(ways[0][n])} to {plain(ways[0][n + 1])} is {next(iter(days))} days, not {edge.count}.")
        for match in WEEK.finditer(text):
            right = DAYS[(DAYS_SHORT.index(match["from"][:3]) + int(match["n"])) % 7]
            line = text[text.rfind("\n", 0, match.start()) + 1:match.end()]
            if right[:3] != match["to"][:3] and not DENIED.search(line) and match[0] not in request and not any(a <= match.start() < b for a, b in hidden):
                edits[(offset + match.start("to"), offset + match.end("to"))] = right if len(match["to"]) > 3 else right[:3]
                changes.append(f"{RECORD} gives {right} for {match['from']} plus {match['n']} days, not {match['to']}.")
        if text in answer and not any(a >= offset and b <= offset + len(text) for a, b in edits):
            at = 0
            origin = Node(0, 0, anchor_day.month, anchor_day.day, anchor_day.year, None, "") if anchor_day else None
            for sentence in re.split(r"(?<=[.!?;:])\s+(?=[A-Z(\d])", text):
                at = text.index(sentence, at)
                quoted = any(a <= at < b for a, b in hidden)
                if not DENIED.search(sentence) and not quoted and sentence not in request:
                    for before, first, edge in _steps(sentence, origin):
                        step, whole = calendar.days(before, edge.last), calendar.days(first, edge.last)
                        if len(step) == 1 and edge.count not in step | whole:
                            fix_count(offset + at, sentence, edge, next(iter(step)), calendar.pairs(before, edge.last)[0])
                at += len(sentence)
    for (start, end), new in sorted(edits.items(), reverse=True):
        answer = answer[:start] + new + answer[end:]
    if unclear and (note := " ".join(dict.fromkeys(unclear))) not in answer:
        answer = f"{answer.rstrip()}\n\n> **Dates checked:** {note}"
        changes.append(f"{RECORD}: {note}")
    return answer, list(dict.fromkeys(changes))
