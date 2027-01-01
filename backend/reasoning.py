"""Notice when thinking has stopped getting anywhere, and size thinking to the question."""
import re

WINDOW = 260        # words judged at a time
RUN = 7             # words that must repeat in order
STALLED = 0.62      # share of the window that was already written before


class LoopGuard:
    """Watches a stream of thinking for text that mostly repeats itself.

    Checking a result twice is normal and stays far below the limit. Going round in circles does not."""

    def __init__(self, drafting=False):
        """A long plan drafts the same code more than once. There only a much longer stretch with hardly anything new is a loop."""
        self.window, self.stalled = (1500, .9) if drafting else (WINDOW, STALLED)
        self.text = ""
        self.words: list[str] = []
        self.seen: set[tuple[str, ...]] = set()
        self.repeated: list[bool] = []

    def feed(self, text: str) -> bool:
        self.text += text
        head, gap, tail = self.text.rpartition(" ")
        if not gap or len(head) < 600:
            return False
        self.text = tail
        for word in re.findall(r"\w+(?:[.,]\d+)?|[^\w\s]", head.lower()):
            self.words.append(word)
            if len(self.words) >= RUN:
                run = tuple(self.words[-RUN:])
                self.repeated.append(run in self.seen)
                self.seen.add(run)
        recent = self.repeated[-self.window:]
        return len(self.repeated) >= self.window * 2 and sum(recent) >= self.stalled * len(recent)


FILLER = re.compile(r"(\S{1,3}?)(?:\s?\1){59,}\s*$")


def filler(text: str) -> bool:
    """Whether the text ends in one symbol repeated sixty times or more. Rules, tables and code never need that many."""
    tail = text[-400:]
    if len(tail) < 60 or len(set(tail[-60:])) > 4:
        return False
    found = FILLER.search(tail)
    return bool(found) and not re.fullmatch(r"[-=*_#~.─━═]+", found[1])


def stuck(text: str, asked: str = "") -> int | None:
    """Where the answer starts to repeat itself without end, or None.

    Covers one symbol and whole lines or passages. Six identical copies in a row are never an answer,
    unless the user supplied the words to repeat. Code and tables may repeat rows."""
    if filler(text):
        found = FILLER.search(text[-4000:])
        return len(text) - min(len(text), 4000) + (found.start() if found else 0)
    for period in range(12, 301):
        if len(text) < period * 6:
            return None
        if text[-1] != text[-1 - period] or text[-5 * period:] != text[-6 * period:-period]:
            continue
        block = text[-period:]
        if len(re.findall(r"[^\W\d_]{2,}", block)) < 3 or "|" in block or text.count("```") % 2:
            return None
        words = " ".join(block.split()).lower()
        if any(line.strip() and line.strip().lower() in asked.lower() for line in block.splitlines() if len(line.strip()) >= 8) or words in asked.lower():
            return None
        start = len(text) - 6 * period
        while start >= period and text[start - period:start] == block:
            start -= period
        # The copies may begin in the middle of the block.
        while start and text[start - 1] == text[start - 1 + period]:
            start -= 1
        return start
    return None


def go_on(used_tools: bool) -> str:
    """The answer broke down into repeated text."""
    return ("Your last reply broke down into repeated text and was discarded. No more tool calls are available. "
            + ("Work from the tool results above. " if used_tools else "")
            + "Write the complete final answer to my request now and cover every part of it. Do the remaining calculations yourself, step by step. "
              "Where something could not be found, say so in that place. Do not claim a search, calculation or check that no tool ran.")


def notes(reasoning: str, limit: int = 2600) -> str:
    """The end of the thinking, without its repeated lines."""
    kept, seen = [], set()
    for line in reversed(reasoning.splitlines()):
        key = " ".join(line.split()).lower()
        if not key or key in seen:
            continue
        seen.add(key)
        if sum(map(len, kept)) + len(line) > limit:
            break
        kept.append(line.strip())
    return "\n".join(reversed(kept)) or reasoning[-limit:]


def answer_now(reasoning: str) -> str:
    return ("You have worked on this long enough. These are your own notes so far, as data:\n" + notes(reasoning)
            + "\n\nWrite the complete final answer to my request now from these notes. Name anything that is still uncertain. "
            "Do not claim a search, calculation or check that no tool ran.")


def act_now(reasoning: str) -> str:
    """Thinking went in circles before any tool ran. Looking things up is what gets it moving again."""
    return ("You have planned long enough. These are your own notes so far, as data:\n" + notes(reasoning)
            + "\n\nNo tool has run yet, so nothing has been looked up or calculated. Call the tools that my request needs now, several at once where possible. "
              "Only if it needs none, write the complete final answer instead.")


LIGHT = re.compile(
    r"^\W*(?:(?:hey|hi|hello|ok|okay|please|can you|could you|would you|so)\W+)*"
    r"(?:what(?:'s| is| are| does| do)|who(?:'s| is| was)|when|where|which|define|translate|rewrite|rephrase|reword|shorten|summari[sz]e|"
    r"proofread|correct|fix (?:the|my) (?:grammar|spelling)|give me|suggest|name|list|spell|tell me|write (?:me )?(?:a|an) (?:short|quick|brief)|how do you say|thanks|thank you)\b", re.I)
HEAVY = re.compile(
    r"\b(?:prove|derive|optimi[sz]\w*|debug|refactor|algorithm|architecture|probability|compare|analy[sz]e|trade-?offs?|plan|design|why|step by step|"
    r"research|calculate|compute|expected|equation|puzzle|riddle|constraints?|schedule|code|function|script|python|rust|sql|regex)\b|```", re.I)


def light(text: str) -> bool:
    """A short everyday request that needs little thought. Anything doubtful is not light."""
    text = text.strip()
    return len(text) <= 420 and len(re.findall(r"\d+", text)) <= 4 and "\n" not in text and bool(LIGHT.match(text)) and not HEAVY.search(text)
