"""The rules a request sets, in its own words.

A big request holds many small rules. A model that writes the whole program at once loses a few of them, and its tests agree with its code,
so nothing shows that. Core counts the rules before the work, which decides how much thinking the plan is worth, and lists them again after it,
so that each one gets a test. Small requests have few rules and pay nothing for this."""
import re
from pathlib import Path

MANY = 16                # rules from which a request counts as demanding
MOST = 60                # rules in one list
PAPERS = (".md", ".txt", ".rst", ".adoc")
NAMED = re.compile(r"(?<![\w/\\.-])((?:[\w.-]+[/\\])*[\w.-]+\.(?:md|txt|rst|adoc))\b", re.I)
WORKING = re.compile(r"\b(?:write|build|create|make|add|implement|develop|program|port|extend|change|rewrite|code)\b", re.I)
# What a text says about the order and the tools of the work is no rule for the result.
ABOUT_WORK = re.compile(r"^(?:use only the standard library|add tests|write tests|follow the style|tell me|list what you|thanks?|please)\b", re.I)

PLANNING = """(Core: this request sets about {count} rules. Before you write code, think them through once: what each one means for a value, a mode or an exit
that another rule is about, and what has to be true in every combination. Then write the code so that one place enforces each rule.)"""

CHECK = """Before you finish, compare the work with the request, rule by rule. These are its rules, word for word:
{rules}

1. Write one short line for each rule: its number, and the name of the test that would fail if the code broke it, or NONE. A rule about several functions, modes or kinds of values needs all of them: a test of one case does not prove the others. Do not trust your memory of the code, look at what the rule really says.
2. In one step, add a test to the project's own tests for every NONE and for every place where two rules meet that no test covers, such as an option together with an error, a replacement or an exclusion. Use values that the rule itself names. Take the expected result from the words of the rule, not from the code. Run them.
3. Fix the cause of what fails, in every function that the rule is about, and run all tests again.
Then write the final reply about the whole work. The user sees neither this list nor the reply you just wrote."""


def sentences(text: str) -> list[str]:
    """Statements of a text, without headings, code blocks and comments."""
    text = re.sub(r"<!--.*?-->|^\s*(```|~~~).*?^\s*\1", "", text, flags=re.S | re.M)
    found = []
    for block in re.split(r"\n\s*\n|\n(?=\s*(?:[-*•]|\d+[.)])\s)", text):
        block = " ".join(block.split())
        if not block or block.startswith("#") and not re.search(r"[.:]\s", block):
            continue
        block = re.sub(r"^(?:[-*•]|\d+[.)])\s+", "", block)
        # A point inside `code` or "text", or in a name such as "e.g.", ends no sentence.
        found += re.split(r"(?<=[.!?])(?<!e\.g\.)(?<!i\.e\.)(?<!etc\.)\s+(?=[A-Z`\"'@0-9*])", block)
    return [part for part in (part.strip() for part in found) if len(part.split()) >= 4 and not ABOUT_WORK.match(part)]


def papers(request: str, folder: Path) -> list[Path]:
    """Documents in the project that the request names."""
    found = []
    for name in dict.fromkeys(NAMED.findall(request)):
        try:
            path = (folder / name).resolve()
            if path.is_relative_to(folder.resolve()) and path.is_file() and path.stat().st_size < 60_000:
                found.append(path)
        except (OSError, ValueError):
            continue
    return found[:4]


def rules(request: str, folder: Path) -> list[str]:
    """Every rule of the request and of the documents it names. Empty when it does not ask for code."""
    if not WORKING.search(request):
        return []
    found = sentences(request)
    for path in papers(request, folder):
        try:
            found += sentences(path.read_text(encoding="utf-8-sig", errors="replace"))
        except OSError:
            continue
    return list(dict.fromkeys(found))[:MOST]


def listed(found: list[str]) -> str:
    return "\n".join(f"{n}. {text[:600]}" for n, text in enumerate(found, 1))
