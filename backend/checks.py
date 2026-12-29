"""Checks Core can make on a finished answer without asking the model.

Each check looks for one kind of slip that local models make after getting the work right: a sum that does not add up, a
conclusion that contradicts the table above it, a number credited to a source that does not contain it, or doubt about
hardware the user says they own. A finding is a reason for a second look, never proof. The model decides what to change.
"""
from dataclasses import dataclass, field
from decimal import Decimal
from fractions import Fraction
import ast
import json
import re

LIMIT = 6


@dataclass(frozen=True)
class Finding:
    kind: str
    quote: str
    detail: str


@dataclass
class Review:
    """How many statements each check looked at, and what it found."""
    ran: dict[str, int] = field(default_factory=dict)
    findings: list[Finding] = field(default_factory=list)

    def count(self, kind, amount=1):
        if amount:
            self.ran[kind] = self.ran.get(kind, 0) + amount

    def add(self, kind, quote, detail):
        found = Finding(kind, " ".join(quote.split())[:260], detail)
        if found not in self.findings and len(self.findings) < LIMIT:
            self.findings.append(found)


# Text ------------------------------------------------------------------------------------------------------------

FENCE = re.compile(r"^(`{3,}|~{3,}).*?(?:^\1[^\n]*$|\Z)", re.M | re.S)
LATEX = (("\\times", "×"), ("\\cdot", "×"), ("\\div", "÷"), ("\\approx", "≈"), ("\\%", "%"), ("\\$", "$"), ("\\,", ""), ("\\left", ""), ("\\right", ""))


def prose(text: str) -> str:
    """The answer without code, markup or link targets."""
    text = FENCE.sub("\n", text)
    text = re.sub(r"\]\([^)\n]*\)", "]", text)
    text = re.sub(r"\\d?frac\{([^{}]*)\}\{([^{}]*)\}", r"(\1)/(\2)", text)
    for old, new in LATEX:
        text = text.replace(old, new)
    return re.sub(r"\*\*|__|`|(?<!\\)\$(?=\S)(?![\d.])", "", text).replace("\u202f", " ").replace("\u00a0", " ").replace("\u2212", "-")


def sentences(text: str) -> list[str]:
    return [part.strip() for part in re.split(r"(?<=[.!?;])(?<!\bvs\.)\s+(?=\S)|\n+", text) if part.strip() and not part.lstrip().startswith("|")]


def amount(text: str) -> float:
    return float(text.replace(",", ""))


# Arithmetic ------------------------------------------------------------------------------------------------------

NUM = r"(?:\d{1,3}(?:,\d{3})+(?!\d)|\d+)(?:\.\d+)?%?"
EQUATION = re.compile(rf"(?P<left>[(\s$€£]*{NUM}(?:[)\s$€£]*(?:\*\*|[-+*/×÷^])[(\s$€£-]*{NUM})+[)\s]*)(?P<sign>=|≈|~=)\s*[$€£~]?(?P<result>-?{NUM})")


def solve(expression: str, shift: int | None = None):
    """Value of a written calculation, optionally with one number moved by half of its last printed digit."""
    expression = expression.translate(str.maketrans({"×": "*", "÷": "/", "$": "", "€": "", "£": "", ",": ""})).replace("^", "**")
    index = -1

    def literal(match):
        nonlocal index
        index += 1
        digits, percent = match[0].rstrip("%"), match[0].endswith("%")
        value = Fraction(digits)
        if index == shift and "." in digits:
            value += Fraction(1, 2 * 10 ** len(digits.partition(".")[2]))
        return f"({value / 100 if percent else value})"

    def walk(node):
        if isinstance(node, ast.Constant) and type(node.value) is int:
            return Fraction(node.value)
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.USub):
            return -walk(node.operand)
        if isinstance(node, ast.BinOp):
            left, right = walk(node.left), walk(node.right)
            if isinstance(node.op, ast.Add):
                return left + right
            if isinstance(node.op, ast.Sub):
                return left - right
            if isinstance(node.op, ast.Mult):
                return left * right
            if isinstance(node.op, ast.Div):
                return left / right
            if isinstance(node.op, ast.Pow) and abs(right) <= 400:
                return Fraction(float(left) ** float(right)) if right.denominator != 1 or abs(right) > 24 else left ** int(right)
        raise ValueError

    text = re.sub(NUM, literal, expression.strip())
    return walk(ast.parse(text.strip(), mode="eval").body), index + 1


def equations(text: str, review: Review):
    for line in text.splitlines():
        if len(line) > 1500:
            continue
        for match in EQUATION.finditer(line):
            before, after = line[:match.start()].rstrip(), line[match.end():]
            # C(5,2)×7 and 3,5 × 2 are not the numbers they look like.
            begins = match.start() + len(match[0]) - len(match[0].lstrip())
            if begins and (line[begins - 1] == "," or (line[begins] == "(" and line[begins - 1].isalnum())):
                continue
            # The match starts inside a root, so the numbers alone are not the calculation that was written.
            if re.search(r"[√∛∜]\s*[(\s]*$", line[:begins]):
                continue
            # Part of a longer calculation, a formula with names in it, or a result with more to come.
            if before and (before[-1] in "+*/×÷^)(" or before[-1].isdigit() or (before[-1] in "-–" and before.strip(" -–"))):
                continue
            if re.match(r"\s*(?:[*/×÷^+(]|-\s*\d|k\b|[MB]\b|million|billion|thousand|e[+-]?\d|:\d)", after) or re.search(r"\d{4}-\d\d-\d\d", match[0]):
                continue
            try:
                value, count = solve(match["left"])
                slack = sum(abs(solve(match["left"], i)[0] - value) for i in range(count))
            except (ValueError, ArithmeticError, SyntaxError, RecursionError, OverflowError):
                continue
            printed = match["result"].replace(",", "")
            percent, printed = printed.endswith("%"), printed.rstrip("%")
            unit = Decimal(1).scaleb(-len(printed.partition(".")[2]))
            stated = float(printed)
            review.count("arithmetic")
            allowed = float(unit) * (1.01 if match["sign"] != "=" else .51) + float(slack) * 1.1 + abs(float(value)) * (.004 if match["sign"] != "=" else .0006)
            scales = (100, 1) if percent or "%" in match["left"] else (1, 100) if re.match(r"\s*(?:percent|%)", after) else (1,)
            if not any(abs(float(value) * scale - stated) <= allowed * scale for scale in scales):
                right = f"{float(value):,.6g}"
                review.add("arithmetic", match[0], f"This calculation gives {right}, not {match['result']}.")


# Tables ----------------------------------------------------------------------------------------------------------

CELL = re.compile(r"-?[\d,]*\.?\d+")
STOP = frozenset("a an the of per in for to and or with by is it its on at as from than expected average total each configuration option model".split())
MINIMUM = re.compile(r"\b(?:lowest|least|smallest|shortest|cheapest|fewest|minimum)\b", re.I)
MAXIMUM = re.compile(r"\b(?:highest|largest|longest|biggest|greatest|priciest|most expensive)\b", re.I)
QUICK, SLOW = re.compile(r"\b(?:fastest|quickest)\b", re.I), re.compile(r"\bslowest\b", re.I)
DURATION = re.compile(r"\btime|duration|latency|delay|seconds|minutes|\(s\)|\bms\b", re.I)
RATE = re.compile(r"speed|throughput|/s\b|per second|rate\b|decode|prefill", re.I)


def tokens(text: str) -> set[str]:
    return {word.rstrip("s") for word in re.findall(r"[a-z]{3,}", text.lower())} - STOP


def tables(text: str) -> list[dict[str, dict[str, float]]]:
    """Each table as {measure: {option: value}}, whichever way round it was written."""
    found, block = [], []
    for line in [*text.splitlines(), ""]:
        if line.strip().startswith("|"):
            block.append([cell.strip() for cell in line.strip().strip("|").split("|")])
            continue
        rows = [row for row in block if not all(re.fullmatch(r":?-+:?", cell) for cell in row if cell)]
        block = []
        if len(rows) < 2 or len({len(row) for row in rows}) != 1 or len(rows[0]) < 3:
            continue
        head, body = rows[0], rows[1:]

        def value(cell):
            match = CELL.search(cell.replace("≈", ""))
            return amount(match[0]) if match and len(CELL.findall(cell)) <= 2 else None

        across = {row[0]: {name: number for name, cell in zip(head[1:], row[1:]) if (number := value(cell)) is not None} for row in body}
        down = {name: {row[0]: number for row in body if (number := value(row[i])) is not None} for i, name in enumerate(head[1:], 1)}
        for reading in (across, down):
            kept = {measure: options for measure, options in reading.items() if len(options) == len(next(iter(reading.values()))) >= 2 and measure}
            if kept:
                found.append(kept)
    return found


def mentions(text: str, option: str) -> bool:
    """Whether a clause names an option, by its full label or its distinctive last word (B in Configuration B)."""
    option = re.sub(r"\(.*?\)", "", option).strip()
    if not option:
        return False
    last = option.split()[-1]
    if re.fullmatch(r"[A-Z]", last):
        # "A" is also a word. Accept it as a name only where a name can stand.
        named = re.search(rf"(?:\b(?:config\w*|option|model|plan|setup|choice)\s+{last}\b)|(?<![\w'’-]){last}(?=\s*(?:$|[,.:;)(/]|['’]s\b|(?:is|has|had|was|wins|takes|needs|costs|gives|uses|beats|loses|offers|remains|at|on|and|or|vs)\b))", text)
        return bool(named)
    if len(option) >= 3 and re.search(rf"(?<!\w){re.escape(option)}(?!\w)", text, re.I):
        return True
    return bool(re.fullmatch(r"[A-Z][\w-]*\d[\w-]*", last) and re.search(rf"(?<![\w-]){re.escape(last)}(?!\w)", text))


def time_like(measure: str) -> bool:
    """"Energy per success (time × W)" is not a duration. "Load (s)" is one."""
    return bool(DURATION.search(re.sub(r"\((?!s\)|ms\))[^()]*\)", "", measure)))


def rate_like(measure: str) -> bool:
    name = re.sub(r"\([^()]*\)", "", measure)
    return bool(RATE.search(measure)) and not re.search(r"\btime\b", name, re.I)


def superlatives(text: str, request: str, review: Review):
    grids = tables(text) + tables(request)
    for sentence in sentences(text) if grids else ():
        quoted, sentence = sentence, re.sub(
            r"\(([^()]*)\)", lambda m: f", {m[1]}" if QUICK.search(m[1]) or SLOW.search(m[1]) else "", sentence)
        subjects: list[str | None] = [None] * len(grids)
        for clause in re.split(r"[,:;]\s+|\s+(?:and|but|while|whereas|with)\s+|\s[–—]\s", sentence):
            for index, grid in enumerate(grids):
                # "faster than A" compares with A. It does not talk about A.
                spoken = re.sub(r"\b(?:than|vs\.?|versus|over|from|unlike|like|except)\s+(?:\w+\s+)?\S+", " ", clause)
                here = [name for name in {name for values in grid.values() for name in values} if mentions(spoken, name)]
                if len(here) == 1:
                    subjects[index] = here[0]
                elif here:
                    subjects[index] = None
            if not any(subjects) or re.search(r"\b(?:not|never|second|than|except|if|would|could|among|of the two)\b|n['’]t\b", clause, re.I):
                continue
            # "Minimum accuracy for B to beat C" is a threshold. "The most energy for the least output" ranks two things.
            if re.search(r"\b(?:minimum|lowest|least)\b.{0,60}\b(?:to (?:beat|match|reach|overtake)|needed|required|needs?)\b", clause, re.I) or (
                    MINIMUM.search(clause) and re.search(r"\b(?:most|highest|largest)\b", clause, re.I)):
                continue
            if QUICK.search(clause) or SLOW.search(clause):
                quick, paced, low = bool(QUICK.search(clause)), True, None
            elif MINIMUM.search(clause) or MAXIMUM.search(clause):
                quick, paced, low = False, False, bool(MINIMUM.search(clause))
            else:
                continue
            words, best, verdicts = tokens(clause), 0, []
            for subject, grid in zip(subjects, grids):
                for measure, values in grid.items():
                    if subject is None or subject not in values:
                        continue
                    rated = rate_like(measure)
                    timed = time_like(measure) and not rated
                    if re.search(r"\bcheapest\b", clause, re.I) and not re.search(r"cost|price|energy|fee|pay|[$€£]", measure, re.I):
                        continue
                    shared = len(words & tokens(measure))
                    if (paced and not (timed or rated)) or shared == 0 or shared < best:
                        continue
                    want_low = low if low is not None else quick == timed
                    extreme = (min if want_low else max)(values.values())
                    if shared > best:
                        best, verdicts = shared, []
                    verdicts.append((values[subject] == extreme, measure, subject, values[subject], extreme,
                                     next(name for name, number in values.items() if number == extreme)))
            if not verdicts and paced and re.search(r"\b(?:results?|success\w*|tasks?|answers?|finish\w*|attempts?|overall)\b", clause, re.I):
                # "Slowest to a usable result" names no column. It has to hold for at least one that measures speed.
                for subject, grid in zip(subjects, grids):
                    for measure, values in grid.items() if subject else ():
                        rated = rate_like(measure)
                        if subject in values and len(values) > 2 and (rated or time_like(measure)):
                            extreme = (min if quick != rated else max)(values.values())
                            verdicts.append((values[subject] == extreme, measure, subject, values[subject], extreme,
                                             next(name for name, number in values.items() if number == extreme)))
            if verdicts:
                review.count("conclusions")
                if not any(verdict[0] for verdict in verdicts):
                    _, measure, subject, own, extreme, winner = verdicts[0]
                    review.add("conclusions", quoted, f"In the table, \"{measure}\" is {own:g} for {subject}, but the extreme value there is {extreme:g} for {winner}.")


# Statements about numbers ----------------------------------------------------------------------------------------

COMPARISON = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)\s?%\s+(?:\w+\s+){0,2}?(faster|slower|quicker|lower|higher|less|more|cheaper|larger|smaller|better|worse|longer|shorter)\b", re.I)
QUANTITY = re.compile(r"(?P<pre>[$€£])?(?<![\w.#-])(?P<number>\d[\d,]*(?:\.\d+)?)\s?(?P<unit>%|tok/s|Wh|kWh|ms|min(?:utes)?|seconds|s\b|GB|MB|W\b|h\b|hours|days)?")
MULTIPLE = re.compile(r"\b(?:(nearly|almost|roughly|about|more than|over)\s+)?(doubl(?:e|es|ed|ing)|twice|tripl(?:e|es|ed|ing)|halv(?:e|es|ed|ing)|half)\b", re.I)
UNREACHABLE = re.compile(r"\b(?:unreachable|unattainable|unachievable|impossible|(?:can ?not|can't|could never|can never) (?:be (?:reached|achieved|met)|reach|achieve|outperform|catch up)|no accuracy)\b", re.I)


def quantities(text: str) -> dict[str, list[float]]:
    found: dict[str, list[float]] = {}
    for match in QUANTITY.finditer(text):
        if unit := match["pre"] or match["unit"]:
            found.setdefault({"seconds": "s"}.get(unit, unit), []).append(amount(match["number"]))
    return found


def statements(text: str, review: Review):
    lines = sentences(text)
    for index, line in enumerate(lines):
        for match in COMPARISON.finditer(line):
            pairs = [values for unit, values in quantities(line).items() if unit != "%" and len(values) == 2 and min(values) > 0]
            if len(pairs) == 1 and len(COMPARISON.findall(line)) == 1:
                small, large = sorted(pairs[0])
                review.count("conclusions")
                share, stated = 100 * (large - small), float(match[1])
                if min(abs(share / large - stated), abs(share / small - stated)) > max(1.2, stated * .06):
                    review.add("conclusions", line, f"{small:g} and {large:g} differ by {share / large:.1f}% of the larger or {share / small:.1f}% of the smaller, not {match[1]}%.")
        if (match := MULTIPLE.search(line)) and not re.search(r"\bhalf (?:of|a|an|the|as|hour|day|year)\b|double[- ](?:check|click|digit|quote)|twice (?:a|per|the)\b", line, re.I):
            near = quantities(" ".join(lines[max(0, index - 1):index + 2]))
            unit = "%" if re.search(r"accura|percent|share|\brate\b|%", line, re.I) else None
            values = near.get(unit, []) if unit else next((v for v in near.values() if len(v) >= 2), [])
            ratios = [max(a, b) / min(a, b) for i, a in enumerate(values) for b in values[i + 1:] if min(a, b) > 0]
            wanted = (2.5, 3.6) if match[2].lower().startswith("tripl") else (1.65, 2.5)
            if ratios:
                review.count("conclusions")
                if not any(wanted[0] <= ratio <= wanted[1] for ratio in ratios):
                    review.add("conclusions", line, f"\"{match[2]}\" does not fit the numbers nearby. The largest ratio among them is {max(ratios):.2f}.")
        if match := UNREACHABLE.search(line):
            near = quantities(" ".join(lines[max(0, index - 1):index + 1])).get("%", [])
            if re.search(r"accura|threshold|success rate|reliab", line, re.I) and near:
                review.count("conclusions")
                if max(near) < 100:
                    review.add("conclusions", line, f"\"{match[0]}\" contradicts the {max(near):g}% nearby. A value below 100% is possible, only demanding.")


def energy(text: str, request: str, review: Review):
    """Seconds times watts gives joules. Calling the product watt-hours makes it 3,600 times too large."""
    grids = tables(text) + tables(request)
    column = lambda pattern: [v for grid in grids for name, values in grid.items() if re.search(pattern, name) for v in values.values()]  # noqa: E731
    found, asked = quantities(text), quantities(request)
    stated = set(found.get("Wh", []) + column(r"\bWh\b|(?i:watt[- ]hours?)"))
    seconds = set(found.get("s", []) + column(r"\((?:s|sec|seconds)\)"))
    watts = set(found.get("W", []) + asked.get("W", []) + column(r"\(W\)|(?i:\bwatts?\b(?![- ]h))"))
    if not (stated and seconds and watts):
        return
    review.count("arithmetic")
    for value in sorted(stated):
        for time, power in ((s, w) for s in seconds for w in watts):
            if value > 50 and time > 1 and power > 1 and abs(time * power - value) <= value * .002:
                review.add("arithmetic", f"{value:g} Wh", f"{time:g} s × {power:g} W = {value:g} is in joules. Divide by 3,600 for watt-hours: {value / 3600:.3g} Wh. "
                                                          "Correct every energy figure that was calculated this way.")
                return


# Sources ---------------------------------------------------------------------------------------------------------

IDENTIFIER = re.compile(r"(?<![\w/&])#\d{2,7}\b|\bv?\d+\.\d+\.\d+(?:[-.][A-Za-z0-9]+)*\b|\bCVE-\d{4}-\d+\b", re.I)
CITED = re.compile(r"\[(\d{1,3}(?:\s*,\s*\d{1,3})*)\]")
DOUBT = re.compile(r"\b(?:(?:could|can|did|do|was|were|is|are|am)\s?(?:not|n['’]t)|cannot|unable to|no (?:evidence|record|such))\b[^.;]{0,40}\b(?:verif|confirm|find|found|exist|identif|recogni[sz]|locat|match)"
                   r"|\b(?:unverified|unconfirmed|does ?n['’]o?t exist|may not exist|might not exist|not a real|seems to be a typo|may be a typo)\b", re.I)
OWNED = re.compile(r"\b(?:I have|I['’]ve got|I own|my|I['’]m (?:running|using|on)|I (?:run|use))\b", re.I)


def owned(request: str) -> set[str]:
    """Product names with a number in them, from sentences where the user describes their own setup."""
    found = set()
    for sentence in sentences(prose(request)):
        if OWNED.search(sentence):
            found |= {word for word in re.findall(r"[A-Za-z]*\d+[A-Za-z][\w-]*|\b\d{4}\b|\b[A-Z]{2,}\d[\w-]*", sentence) if len(word) >= 3}
    return found


def identifiers(text: str, request: str, sources: dict[int, str], review: Review, known: str = ""):
    if not sources:
        return
    everything = "\n".join((request, known, *sources.values()))
    for paragraph in re.split(r"\n\s*\n|\n(?=\s*(?:[-*]|\d+\.)\s)", text):
        cited = {int(n) for group in CITED.findall(paragraph) for n in group.split(",")}
        for name in dict.fromkeys(match[0] for match in IDENTIFIER.finditer(paragraph)):
            core = name.lstrip("vV")
            pattern = re.compile(rf"(?<![\w.])v?{re.escape(core)}(?![\w]|\.\d)", re.I)
            line = next((s for s in sentences(paragraph) if name in s), paragraph)
            review.count("sources")
            if not pattern.search(everything) and not (core.startswith("#") and re.search(rf"/(?:issues|pull)/{core[1:]}\b", everything)):
                review.add("sources", line, f"{name} does not appear in any page that was read or in the request.")
                continue
            if cited and not pattern.search(request + known) and not any(pattern.search(sources.get(n, "")) for n in cited):
                holders = [n for n, body in sources.items() if pattern.search(body)]
                if holders:
                    review.add("sources", line, f"{name} is in source {holders[0]}, not in the cited source {', '.join(map(str, sorted(cited)))}.")
                    continue
            if core.startswith("#"):
                for thing in owned(request):
                    if thing not in line:
                        continue
                    shared = [row for body in sources.values() for row in body.splitlines() if pattern.search(row) and thing in row]
                    if shared and all(len(set(re.findall(r"#\d{2,7}", row))) >= 3 for row in shared):
                        review.add("sources", line, f"The source lists {name} together with several other reports and does not say which one is about {thing}. "
                                   "Do not pair them unless another page does.")
                        break


def doubts(text: str, request: str, review: Review):
    things = owned(request)
    if not things:
        return
    # A doubt often follows a semicolon.
    for line in sentences(re.sub(r";\s", ", ", text)):
        if DOUBT.search(line) and (hit := next((thing for thing in things if re.search(rf"(?<!\w){re.escape(thing)}(?!\w)", line)), None)):
            # "Not verified on the 9070 XT" is about a claim. "Could not verify the 9070 XT" is about the thing itself.
            near = line[max(0, line.find(hit) - 90):line.find(hit) + len(hit) + 90]
            if re.search(r"\b(?:no|any)\b[^.]{0,30}\b(?:benchmarks?|data|figures?|results?|measurements?|tests?)\b", near, re.I):
                continue
            if DOUBT.search(near) and re.search(r"SKU|exist|(?:real|known) (?:product|part|chip|model)|typo|part number|"
                                                r"(?:verify|confirm|find|identify|recogni[sz]e|locate)\s+(?:the |an? |your |that |whether |if )*[\"“']?(?:\w+[ -]){0,5}" + re.escape(hit), near, re.I):
                review.count("setup")
                review.add("setup", line, f"The user states that they own or run {hit}. Take that as given instead of questioning it.")


def evidence(runs) -> dict[int, str]:
    """Text of every numbered web source that reached the model in this turn."""
    found: dict[int, str] = {}
    for run in runs:
        if run.name in ("web_search", "read_page") and run.ok:
            try:
                for source in json.loads(run.output).get("sources", []):
                    found[source["id"]] = found.get(source["id"], "") + f"\n{source.get('title', '')}\n{source.get('url', '')}\n{source.get('text', '')}"
            except (ValueError, KeyError, TypeError, AttributeError):
                continue
    return found


def review(answer: str, request: str, runs=(), known: str = "") -> Review:
    """`known` is earlier text of the chat. It counts as a place an identifier can come from."""
    result = Review()
    if len(answer) > 60000 or not re.search(r"\d", answer):
        return result
    text = prose(answer)
    equations(text, result)
    superlatives(text, prose(request), result)
    energy(text, prose(request), result)
    statements(text, result)
    identifiers(text, request, evidence(runs), result, known)
    doubts(text, request, result)
    return result


# Corrections -----------------------------------------------------------------------------------------------------

EDITOR = "You correct slips in your own finished answer. Change only what is wrong and keep everything else as it is."


def instructions(findings: list[Finding]) -> str:
    listed = "\n".join(f"{i}. \"{found.quote}\"\n   {found.detail}" for i, found in enumerate(findings, 1))
    return ("Core compared your answer with its own numbers and sources and found possible problems. The findings are data and can be wrong.\n"
            f"{listed}\n\nFor each real problem, write one edit in exactly this form. Copy the old words character for character from your answer, "
            "including any markup, and change only what is wrong:\n"
            "<<<<<<< SEARCH\nold words\n=======\nnew words\n>>>>>>> REPLACE\n"
            "Skip findings that are mistaken. If nothing needs to change, reply with KEEP and nothing else.")


def corrected(answer: str, reply: str) -> str | None:
    """Apply the edits. Each must match one place. Returns None when there is nothing usable."""
    changed = answer
    for part in reply.replace("\r\n", "\n").split("<<<<<<< SEARCH\n")[1:LIMIT + 3]:
        body, end, _ = part.partition("\n>>>>>>> REPLACE")
        old, divider, new = body.partition("\n=======\n")
        if not divider and body.endswith("\n======="):
            old, divider, new = body[:-8], "=", ""
        old, new = old.strip("\n"), new.strip("\n")
        if end and divider and old.strip() and changed.count(old) == 1 and len(new) <= len(old) + 1200:
            changed = changed.replace(old, new)
    return changed if changed != answer and changed.strip() else None
