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

PLANNING = """(Core: this request sets about {count} rules. Take your time once, now, before the first code. Mistakes are cheap here and expensive later.
Design the whole program in your head: for each rule what it means for a value, a mode or an exit that another rule is about, which inputs a simple solution
gets wrong, and which one place in the code enforces it. Work out the difficult parts in detail. After that, write the code and think briefly again.)"""

CHECK = """Before you finish, try to break what you built. These are the rules of the request, word for word:
{rules}

Your own tests only hold what you already thought of, so do not list or repeat them.
1. Read the code you wrote once more from the file, not from memory, and hold it against these rules. Look at each branch: which rules are about it, and does it obey all of them, also in every mode, after an error and together with the other options? Fix what is wrong.
2. Then write one short script, trial.py, with the ten cases that are most likely to fail and that no test has yet: allowed by the words of a rule, but easy to get wrong, such as an unusual spelling, nesting or order, a value of a neighbouring kind, two rules at once. Where two ways must give the same result, run both on equal input and compare all of it. Take each expected result from the words of the rule, never from the code. Put each case in its own function with its own data, catch what it raises, and print only the cases that differ.
3. For each difference read the rule again and decide who is right. Fix the cause everywhere and add that case to the project's tests. Run the script and all tests once more, then delete trial.py.
Then write the final reply about the whole work. The user sees neither these rules nor the reply you just wrote."""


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
