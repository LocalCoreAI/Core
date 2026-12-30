"""Bounded deterministic tools and their optional direct request matchers."""

import ast
import json
import operator
import re
from datetime import UTC, datetime
from decimal import Context, Decimal, Underflow, localcontext
from fractions import Fraction
from math import comb, factorial, isqrt, perm
from typing import Annotated, Literal

from pydantic import StringConstraints

from .identity import clock_question, day_text, time_text
from .contracts import Contract
from .tool_registry import Tool, ToolFailure, ToolLimits


class TextResult(Contract):
    result: str
    approximate: bool | None = None


def text_result(operation):
    def handler(arguments, _context):
        result = operation(arguments)
        return TextResult(result=str(result), approximate=True if isinstance(result, Decimal) else None)
    return handler


class CalculatorArguments(Contract):
    expression: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2400)]


DECIMAL_LITERAL = r"(?:[0-9]+(?:\.[0-9]*)?|\.[0-9]+)(?:[eE]([+-]?[0-9]+))?"
NUMBER = re.compile(DECIMAL_LITERAL + r"\Z")
ARITHMETIC = re.compile(r"[0-9.a-zE()+*/%, \t-]+\Z")
LOGARITHMS = {"log10": Decimal.log10, "ln": Decimal.ln}
OPERATORS = {
    ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul,
    ast.Div: operator.truediv, ast.Mod: operator.mod,
    ast.FloorDiv: lambda left, right: Fraction(left // right),
}


def bounded(value: Fraction) -> Fraction:
    if max(value.numerator.bit_length(), value.denominator.bit_length()) > 1024:
        raise ValueError("Intermediate value is too large")
    return value


def as_decimal(value: Fraction | Decimal) -> Decimal:
    if isinstance(value, Decimal):
        return value
    return Decimal(value.numerator) / Decimal(value.denominator)


def evaluated(expression: str, names: dict[str, Fraction | Decimal]) -> Fraction | Decimal:
    """Evaluate one arithmetic expression. Only the syntax listed here can run."""
    tree = ast.parse(expression, mode="eval")
    if sum(1 for _ in ast.walk(tree)) > (160 if names else 96):
        raise ValueError("Expression has too many operations")

    def evaluate(node) -> Fraction | Decimal:
        if isinstance(node, ast.Constant):
            literal = ast.get_source_segment(expression, node) or ""
            match = NUMBER.fullmatch(literal)
            if match and (match[1] is None or abs(int(match[1])) <= 128):
                return bounded(Fraction(literal))
        if isinstance(node, ast.Name) and node.id in names:
            return names[node.id]
        if isinstance(node, ast.UnaryOp) and type(node.op) in (ast.UAdd, ast.USub):
            value = evaluate(node.operand)
            return -value if isinstance(node.op, ast.USub) else value
        if isinstance(node, ast.BinOp):
            left, right = evaluate(node.left), evaluate(node.right)
            if isinstance(node.op, ast.Pow) and abs(right) <= 1200:
                if isinstance(left, Fraction) and isinstance(right, Fraction) and right.denominator == 1 and abs(right) <= 16:
                    return bounded(left ** right.numerator)
                return as_decimal(left) ** as_decimal(right)
            if operation := OPERATORS.get(type(node.op)):
                if isinstance(left, Fraction) and isinstance(right, Fraction):
                    return bounded(operation(left, right))
                if not isinstance(node.op, (ast.Mod, ast.FloorDiv)):
                    return operation(as_decimal(left), as_decimal(right))
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.func.id == "sum" and len(node.args) == 1 and isinstance(node.args[0], ast.GeneratorExp):
            return series(node.args[0])
        if isinstance(node, ast.Call) and isinstance(node.func, ast.Name) and node.args and not node.keywords:
            name, values = node.func.id, [evaluate(item) for item in node.args]
            if name in ("min", "max", "sum") and len(values) <= 40:
                if any(isinstance(value, Decimal) for value in values):
                    values = [as_decimal(value) for value in values]
                return {"min": min, "max": max, "sum": sum}[name](values)
            if name == "round" and len(values) <= 2:
                places = values[1] if len(values) == 2 else Fraction(0)
                if isinstance(places, Fraction) and places.denominator == 1 and 0 <= places <= 12:
                    # Half away from zero, the way people round money.
                    scale = 10 ** int(places)
                    scaled = Fraction(values[0]) * scale
                    return bounded(Fraction(int(abs(scaled) + Fraction(1, 2)) * (1 if scaled >= 0 else -1), scale))
            if name in ("comb", "perm"):
                if len(values) == 2 and all(isinstance(v, Fraction) and v.denominator == 1 and 0 <= v <= 1000 for v in values):
                    return bounded(Fraction((comb if name == "comb" else perm)(*map(int, values))))
                raise ValueError(f"{name} needs two integers from 0 to 1000, such as {name}(12, 3)")
            if len(values) == 1:
                value = values[0]
                if name == "abs":
                    return abs(value)
                if name == "factorial":
                    if isinstance(value, Fraction) and value.denominator == 1 and 0 <= value <= 170:
                        return bounded(Fraction(factorial(int(value))))
                    raise ValueError("Factorials require an integer from 0 to 170")
                if name == "sqrt":
                    if value >= 0 and isinstance(value, Fraction):
                        numerator, denominator = isqrt(value.numerator), isqrt(value.denominator)
                        if numerator**2 == value.numerator and denominator**2 == value.denominator:
                            return Fraction(numerator, denominator)
                    return as_decimal(value).sqrt()
                if name == "exp" and abs(value) <= 700:
                    return as_decimal(value).exp()
                if logarithm := LOGARITHMS.get(name):
                    value = as_decimal(value)
                    if value > 0:
                        return logarithm(value)
        raise ValueError(f"{(ast.get_source_segment(expression, node) or 'This')[:60]} is not supported here. Use numbers, + - * / // % **, the listed functions "
                         "or sum(n**2 for n in range(1, 101)). Anything else needs Python")

    def series(node: ast.GeneratorExp) -> Fraction | Decimal:
        """sum(... for n in range(...)), which is how a model writes a sum over many terms."""
        nonlocal names
        loop = node.generators[0]
        reach = loop.iter
        if (len(node.generators) != 1 or loop.ifs or not isinstance(loop.target, ast.Name) or not isinstance(reach, ast.Call) or
                not isinstance(reach.func, ast.Name) or reach.func.id != "range" or not 1 <= len(reach.args) <= 3 or reach.keywords or
                any(isinstance(part, ast.GeneratorExp) for part in ast.walk(node.elt))):
            raise ValueError("A sum over many terms must look like sum(n**2 for n in range(1, 101)), with one loop and no condition")
        limits = [evaluate(part) for part in reach.args]
        if any(not isinstance(limit, Fraction) or limit.denominator != 1 for limit in limits) or (len(limits) == 3 and limits[2] == 0):
            raise ValueError("range needs whole numbers and a step other than 0")
        terms = range(*map(int, limits))
        if abs(terms.stop - terms.start) // abs(terms.step) > 5000:
            raise ValueError("A sum can have at most 5,000 terms")
        outer, total = names, Fraction(0)
        try:
            for term in terms:
                names = outer | {loop.target.id: Fraction(term)}
                value = evaluate(node.elt)
                total = total + value if isinstance(total, Fraction) and isinstance(value, Fraction) else as_decimal(total) + as_decimal(value)
                if isinstance(total, Fraction):
                    bounded(total)
        finally:
            names = outer
        return total

    return evaluate(tree.body)


FUNCTIONS = frozenset(("min", "max", "sum", "round", "abs", "factorial", "comb", "perm", "sqrt", "exp", "log10", "ln"))
SYMBOLS = str.maketrans({"×": "*", "÷": "/", "−": "-", "–": "-", "^": "**", "·": "*"})
STEP = re.compile(r"(?:([A-Za-z_]\w{0,39})\s*=(?!=)\s*)?(.+)", re.S)
PERCENT = re.compile(r"([\d.)])\s*%(?!\s*[\w.(])")
WORKSHEET = re.compile(r"[\w.()+*/%, \t-]+\Z", re.A)


def percentages(text: str) -> str:
    """88% as a value, kept together so that 5 / 88% divides by 0.88. A remainder has something after the sign."""
    while match := PERCENT.search(text):
        start = end = match.end(1)
        depth = 0
        while start > 0:
            char = text[start - 1]
            depth += (char == ")") - (char == "(")
            if depth < 0 or (depth == 0 and not (char.isdigit() or char in ".(")):
                break
            start -= 1
            if depth == 0 and char == "(":
                break
        text = f"{text[:start]}({text[start:end]}/100){text[match.end():]}"
    return text


def shown(value: Fraction | Decimal) -> str:
    """Ten significant digits are plenty for a written answer."""
    if isinstance(value, Fraction) and value.denominator == 1:
        return str(value.numerator)
    short = as_decimal(value)
    short = short.quantize(Decimal(1).scaleb(short.adjusted() - 9)).normalize() if short else short
    return format(short, "f") if -7 < short.adjusted() < 21 else str(short)


def worksheet(steps: list[str]) -> str:
    """Several named steps in one call, so that long calculations need neither many calls nor mental arithmetic."""
    names: dict[str, Fraction | Decimal] = {}
    lines = []
    for index, step in enumerate(steps, 1):
        name, expression = STEP.fullmatch(step).groups()
        expression = expression.strip().rstrip(",")
        if not any(word + "(" in expression for word in ("min", "max", "sum", "round")):
            expression = ungroup(expression)
        written, expression = expression, percentages(expression)
        try:
            if name in FUNCTIONS:
                raise ValueError("That name is a function")
            if not WORKSHEET.fullmatch(expression):
                raise ValueError("Use numbers, names of earlier steps and arithmetic operators")
            value = evaluated(expression, names)
            if isinstance(value, Decimal) and not value.is_finite():
                raise ValueError("Non-finite result")
        except (ValueError, ArithmeticError, SyntaxError, RecursionError, TypeError) as error:
            unknown = [] if " for " in expression else [word for word in re.findall(r"[A-Za-z_]\w*", expression) if word not in names and word not in FUNCTIONS]
            reason = f"Unknown name {unknown[0]}" if unknown else "Division by zero" if isinstance(error, ZeroDivisionError) else (
                str(error) if type(error) is ValueError else "Not a valid expression")
            raise ToolFailure("invalid_arguments", f"Step {index} ({step[:80]}): {reason}. Correct it and send every step again.") from None
        if name:
            names[name] = value
        lines.append(f"{name or written[:60]} = {shown(value)}")
    return "\n".join(lines)


def listed(step: str) -> list[str]:
    """`a, b, c` asks for three values. Commas inside brackets and in 12,000 stay where they are."""
    if "=" in step or "," not in step:
        return [step]
    parts, depth, start = [], 0, 0
    for at, char in enumerate(step):
        depth += (char == "(") - (char == ")")
        if char == "," and depth == 0 and not (step[at - 1:at].isdigit() and re.match(r"\d{3}(?!\d)", step[at + 1:])):
            parts.append(step[start:at])
            start = at + 1
    return [part.strip() for part in (*parts, step[start:]) if part.strip()]


def calculate(arguments: CalculatorArguments) -> str | Decimal:
    expression = arguments.expression.translate(SYMBOLS)
    steps = [step.strip() for step in re.split(r"[\n;]+", re.sub(r"#[^\n]*", "", expression)) if step.strip()]
    steps = [part for step in steps for part in listed(step)]
    if len(steps) > 60:
        raise ToolFailure("invalid_arguments", "Use at most 60 steps.")
    with localcontext(Context(prec=34, Emin=-320, Emax=320)) as context:
        context.traps[Underflow] = True
        if len(steps) != 1 or "=" in expression:
            return worksheet(steps)
        expression = percentages(expression)
        if not ARITHMETIC.fullmatch(expression):
            raise ToolFailure("invalid_arguments", "Use numbers, arithmetic operators and the listed functions, or sum(n**2 for n in range(1, 101)). Lists, text and conditions need Python.")
        try:
            value = evaluated(expression, {})
        except ValueError as error:
            # Say what is wrong. A model that only reads "invalid" tries the same thing again.
            raise ToolFailure("invalid_arguments", f"{error}.") from None
        except ZeroDivisionError:
            raise ToolFailure("invalid_arguments", "Division by zero.") from None
        if isinstance(value, Decimal):
            if value.is_finite():
                return value.normalize()
            raise ValueError("Non-finite result")
        # 1989/5 is exact but hard to read. Write it as 397.8 when the decimal is exact too.
        short = Decimal(value.numerator) / Decimal(value.denominator)
        if value.denominator != 1 and Fraction(short) == value and len(format(short, "f")) <= 20:
            return format(short.normalize(), "f")
        # A bare fraction with long terms says little to a reader, so its decimal value goes with it.
        return f"{value} (about {shown(value)})" if value.denominator > 999 else str(value)


class ConversionArguments(Contract):
    value: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=50)]
    from_unit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=18)]
    to_unit: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=18)]


# Each unit stores an exact scale and offset to the category's SI base unit.
UNIT_GROUPS = {
    "length": {
        "mm": ("0.001", 0, "millimeter millimeters millimetre millimetres"), "cm": ("0.01", 0, "centimeter centimeters centimetre centimetres"),
        "m": ("1", 0, "meter meters metre metres"), "km": ("1000", 0, "kilometer kilometers kilometre kilometres"),
        "in": ("0.0254", 0, "inch inches"), "ft": ("0.3048", 0, "foot feet"),
        "yd": ("0.9144", 0, "yard yards"), "mi": ("1609.344", 0, "mile miles"),
    },
    "mass": {
        "mg": ("0.000001", 0, "milligram milligrams"), "g": ("0.001", 0, "gram grams"),
        "kg": ("1", 0, "kilogram kilograms"), "oz": ("0.028349523125", 0, "ounce ounces"),
        "lb": ("0.45359237", 0, "pound pounds lbs"),
    },
    "time": {
        "ms": ("0.001", 0, "millisecond milliseconds"), "s": ("1", 0, "second seconds sec secs"),
        "min": ("60", 0, "minute minutes mins"), "h": ("3600", 0, "hour hours hr hrs"),
        "d": ("86400", 0, "day days"),
    },
    "volume": {
        "mL": ("0.001", 0, "milliliter milliliters millilitre millilitres"),
        "L": ("1", 0, "liter liters litre litres"),
    },
    "temperature": {
        "K": ("1", 0, "kelvin kelvins"), "°C": ("1", "273.15", "c celsius"),
        "°F": ("5/9", "45967/180", "f fahrenheit"),
    },
}
UNITS = {
    alias.casefold(): (category, symbol, Fraction(scale), Fraction(offset))
    for category, units in UNIT_GROUPS.items()
    for symbol, (scale, offset, aliases) in units.items()
    for alias in (symbol, *aliases.split())
}


def unit(name):
    # SI mega and milli differ by nine orders of magnitude.
    if name in {"Mm", "MM", "ML", "Ml", "MG", "Mg", "MS", "Ms"}:
        return None
    return UNITS.get(name.casefold())


def convert_units(arguments: ConversionArguments) -> str:
    source = unit(arguments.from_unit)
    target = unit(arguments.to_unit)
    value = arguments.value.replace("−", "-")
    match = NUMBER.fullmatch(value.lstrip("+-"))
    if not source or not target or not match or (match[1] and abs(int(match[1])) > 32):
        raise ValueError("Unknown unit or invalid amount")
    if source[0] != target[0]:
        raise ValueError("Units describe different quantities")
    base = Fraction(value) * source[2] + source[3]
    if source[0] == "temperature" and base < 0:
        raise ValueError("Temperature is below absolute zero")
    converted = (base - target[3]) / target[2]
    with localcontext(Context(prec=28)) as context:
        decimal_value = as_decimal(converted)
        if Fraction(decimal_value) == converted and len(format(decimal_value, "f")) <= 80:
            return f"{format(decimal_value.normalize(context), 'f')} {target[1]}"
        return f"{converted} {target[1]} (approximately {format(decimal_value, '.12g')} {target[1]})"


class ClockArguments(Contract):
    part: Literal["date", "time", "datetime"]
    zone: Literal["local", "utc"] = "local"


def read_clock(arguments: ClockArguments) -> str:
    current = datetime.now(UTC)
    if arguments.zone == "local":
        current = current.astimezone()
    day, zone = day_text(current.date()), " UTC" if arguments.zone == "utc" else ""
    if arguments.part == "date":
        return f"It’s **{day}**{zone and ' in UTC'}."
    if arguments.part == "time":
        return f"It’s **{time_text(current)}{zone}** on {day}."
    return f"It’s **{day}**, {time_text(current)}{zone}."


class JsonArguments(Contract):
    text: Annotated[str, StringConstraints(min_length=1, max_length=2048)]


def reject_json_constant(value: str):
    raise ValueError(f"{value} is not a JSON number")


def validate_json(arguments: JsonArguments) -> str:
    try:
        json.loads(arguments.text.removeprefix("\ufeff"), parse_constant=reject_json_constant)
    except json.JSONDecodeError as error:
        return f"Invalid JSON at line {error.lineno}, column {error.colno}. {error.msg}."
    except ValueError:
        return "Invalid JSON. Use standard JSON values and finite numeric literals."
    except RecursionError:
        return "JSON nesting exceeds the validator's limit."
    return "Valid JSON."


EXPRESSION = re.compile(r"(?:(?:log10|ln|sqrt|factorial)|[0-9.Ee()+*/%^×÷− \t-])+\Z")
ARITHMETIC_WORDS = {"times": "*", "multiplied by": "*", "divided by": "/", "plus": "+", "minus": "-"}
ARITHMETIC_WORD = re.compile(r"(?<=\s)(?:times|multiplied by|divided by|plus|minus)(?=\s)", re.I)
CALCULATE = re.compile(r"^(?:(?:please )?(?:calculate|evaluate|compute)|what is|/calc) (.+)$", re.I)
USE_CALCULATOR = re.compile(
    r"^(?:please )?use (?:the |a )?calculator(?: tool)? to (?:calculate|evaluate|compute) (.+)$", re.I
)
EXPLANATION = re.compile(r"^(.+?)(?:[.!?;]\s+|\s+and\s+)((?:explain|show)\b.+)$", re.I)
FORMAT_ONLY = re.compile(
    r"^(.+?)[.!?]\s+return (?:only|just) (?:the )?(?:result|answer|value|integer|number|fraction)[.!]?$", re.I
)
CONVERT = re.compile(
    rf"^(?:please )?(?:convert|/convert) (?P<amount>[+−-]?{DECIMAL_LITERAL})\s*"
    r"(?P<source>[\w°]+)\s+(?:to|in|into)\s+(?P<target>[\w°]+)[?!.]?$", re.I,
)
JSON_REQUEST = re.compile(r"^(?:/json\s+|(?:please )?validate (?:(?:this|the|my) )?json\s*:\s*)(.+)$", re.I | re.S)
JSON_FENCE = re.compile(r"^(\x60{3}|~~~)(?:json)?[ \t]*\r?\n(.*?)\r?\n\1$", re.I | re.S)


def match_json(text: str):
    if match := JSON_REQUEST.fullmatch(text):
        raw = match[1]
        if fence := JSON_FENCE.fullmatch(raw):
            raw = fence[2]
        if len(raw) <= 2048:
            return {"text": raw}, False
    return None


def match_conversion(text: str):
    text = re.sub(r"°\s+(?=[CF]\b)", "°", ungroup(text), flags=re.I)
    if match := CONVERT.fullmatch(text):
        if not unit(match["source"]) or not unit(match["target"]):
            return None
        return {"value": match["amount"], "from_unit": match["source"], "to_unit": match["target"]}, False
    return None


def match_clock(text: str):
    plain = re.sub(r"\s*\b(?:in )?(?:utc|gmt)\b", "", text, flags=re.I)
    part = clock_question(re.sub(r"\blocal\b", "", plain, flags=re.I))
    return ({"part": part, "zone": "local" if plain == text else "utc"}, False) if part else None


def ungroup(text):
    return re.sub(r"(?<![0-9.,])\d{1,3}(?:,\d{3})+(?![\d,])", lambda m:m[0].replace(",", ""), text)


def match_calculation(text: str):
    text = " ".join(ungroup(text).replace("’", "'").split())
    text = re.sub(r"^what's ", "what is ", text, flags=re.I)
    text = re.sub(r"^(calculate|compute|evaluate):\s*", r"\1 ", text, flags=re.I)
    text = text.replace("–","-").replace("√(","sqrt(").replace("²","^2").replace("³","^3")
    remainder = re.fullmatch(
        r"(?:(?:return|give|compute|calculate|find|what is) (?:only )?(?:the )?)?"
        r"(?:integer )?remainder of ([\d()+*/%^ .-]{1,100}) (?:modulo|mod|divided by) (\d{1,20})[.?!]?", text, re.I)
    if remainder:
        text = f"calculate ({remainder[1]})%{remainder[2]}"
    numeric = CALCULATE.fullmatch(text) or USE_CALCULATOR.fullmatch(text)
    expression = numeric[1] if numeric else text
    if not numeric or text.lower().startswith("what is "):
        if re.fullmatch(r"\d{4}[-/]\d{1,2}[-/]\d{1,2}[?.!]?", expression):
            return None
    if re.search(r"(?:\d+\.){2,}\d+",expression):
        return None
    if not numeric and not re.fullmatch(r"[\d.()! \t]+(?:[+*/%^×÷−-][\d.()! \t]+)+[?]?|\d+!", expression):
        return None
    explain = EXPLANATION.fullmatch(expression)
    exact = FORMAT_ONLY.fullmatch(expression)
    expression = (explain or exact)[1] if explain or exact else expression
    expression = expression.strip().removesuffix("?").removesuffix(".").removesuffix("=").strip().lower()
    expression = re.sub(r"\b(?:x|times)\b", "*", expression)
    expression = re.sub(r"\bmod(?:ulo)?\b", "%", expression)
    expression = re.sub(r"\s+(?:to the power of)\s+", "^", expression)
    expression = re.sub(r"\s+squared\b", "^2", expression)
    expression = re.sub(r"(?<![\w.])(\d+(?:\.\d+)?|\.\d+)\s*%\s+of\s+", r"(\1/100)*", expression)
    expression = re.sub(r"(?<![\w.])0+(?=\d)", "", expression)
    expression = re.sub(r"(?<![\w.])(\d+)!(?!!)",r"factorial(\1)",expression)
    expression = re.sub(r"(?<!log10)(?<=[0-9)])\(", "*(", expression)
    floor = re.fullmatch(r"([+-]?\d+)\s*//\s*([+-]?\d+)", expression)
    if floor:
        left, right = floor.groups()
        expression = f"(({left})-({left})%({right}))/({right})"
    if "!" in expression or "//" in expression:
        return None
    expression = ARITHMETIC_WORD.sub(lambda word: ARITHMETIC_WORDS[word[0].casefold()], expression)
    if (len(expression) > 128 or not EXPRESSION.fullmatch(expression) or
            not any(char.isascii() and char.isdigit() for char in expression)):
        return None
    if text.casefold().startswith("what is ") and not re.search(r"[()+*/%^×÷−-]", expression):
        return None
    try:
        parsed = ast.parse(expression.replace("^", "**").replace("×","*").replace("÷","/").replace("−","-"),mode="eval")
    except (SyntaxError, ValueError, RecursionError):
        return None
    if any(isinstance(n, ast.Name) and n.id not in ("sqrt","log10","ln","factorial") for n in ast.walk(parsed)):
        return None
    return {"expression": expression}, bool(explain)


CALCULATOR = Tool(
    "calculate", "Calculator",
    "Exact arithmetic. Send one expression, or a whole calculation as named steps on separate lines that reuse earlier names, for example "
    "rate = 0.064/12\\npay = 18500*rate/(1-(1+rate)**-48)\\ninterest = round(pay*48-18500, 2). Put every step you need in one call. "
    "Operators + - * / // % **. Functions sqrt, exp, ln, log10, factorial, comb(n, k), perm(n, k), abs, min, max, sum, round(x, places). A series: sum(n**2 for n in range(1, 101)).",
    CalculatorArguments, TextResult,
    text_result(calculate),
    "Invalid or out-of-range arithmetic expression.",
    capabilities=frozenset({'arithmetic'}), direct=match_calculation,
    hint=re.compile(r"\b(?:use (?:the |a )?calculator|(?:check|verify) (?:the |my )?(?:arithmetic|calculation)|(?:calculate|compute|find) (?:the )?(?:sum|product|quotient))\b", re.I),
    title='Calculator Result', activity='Calculating', cacheable=True, parallel_safe=True,
    show_inputs=True, limits=ToolLimits(argument_bytes=6000, result_bytes=6000),
)


CONVERTER = Tool(
    "convert_units", "Unit converter",
    "Convert a decimal value between compatible length, mass, duration, metric volume or temperature units. "
    "Examples: km and mi, kg and lb, min and s, mL and L, °C and °F. Supply the value as a string.",
    ConversionArguments, TextResult,
    text_result(convert_units),
    "Use a valid number and compatible supported units.",
    capabilities=frozenset({'units'}), direct=match_conversion,
    hint=re.compile(r"\b(?:use (?:the |a )?(?:unit )?converter|convert [+-]?\d)\b", re.I),
    title='Unit Conversion', cacheable=True, parallel_safe=True,
    show_inputs=True,
)


CLOCK = Tool(
    "read_clock", "Local clock", "Read the computer's current date, time, or both in local time or UTC.",
    ClockArguments, TextResult, text_result(read_clock), "Choose date, time, or datetime and local or UTC.",
    capabilities=frozenset({'clock'}), direct=match_clock,
    hint=re.compile(r"\b(?:use (?:the |a )?clock|current (?:date|time))\b", re.I),
    title='Local Time Check', cacheable=False, parallel_safe=True,
    show_inputs=True,
)


JSON_VALIDATOR = Tool(
    "validate_json", "JSON validator", "Check inline JSON text for syntax errors. Returns the location of a syntax error when available.",
    JsonArguments, TextResult, text_result(validate_json), "Supply inline JSON text of up to 2,048 characters.",
    capabilities=frozenset({'json'}), direct=match_json,
    hint=re.compile(r"\b(?:validate (?:this |the |my )?json|use (?:the |a )?json validator)\b", re.I),
    title='JSON Validation', cacheable=True, parallel_safe=True,
    show_inputs=False, limits=ToolLimits(argument_bytes=12500),
)


class PaletteArguments(Contract):
    rows: Annotated[str, StringConstraints(min_length=1, max_length=2200)]
    uppercase: bool = True


RGB_ROW = re.compile(r"(?:rgb)?\(\s*(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})\s*\)|(\d{1,3})\s*,\s*(\d{1,3})\s*,\s*(\d{1,3})", re.I)


def rgb_hex(args):
    output = []
    for row in args.rows.strip().splitlines():
        match = RGB_ROW.fullmatch(row.strip())
        if not match or len(output) >= 128:
            raise ValueError("Use up to 128 RGB triples")
        rgb = bytes(int(n) for n in match.groups() if n is not None)
        output.append("#"+rgb.hex())
    if not output:
        raise ValueError("No colors")
    result = "\n".join(output)
    return result.upper() if args.uppercase else result


def match_rgb(text):
    if text.lower().startswith("/rgb "):
        return {"rows":text[5:]}, False
    header, sep, data = text.partition("\n")
    if not sep:
        header, sep, data = text.partition(":")
    if not sep or len(header)>400:
        return None
    # Direct results only for plain RGB to hex with no additional operations.
    if not re.fullmatch(
        r"(?:[^.!?\n]{0,100}palette[^.!?\n]{0,50}\.\s+)?"
        r"(?:please )?convert (?:these |the following )?rgb(?: triplets| values| colors)? to "
        r"(?:(?:upper|lower)case )?(?:#rrggbb|(?:css )?hex(?: colors| codes)?)"
        r"[.:]?(?:\s+one per line(?: in (?:the )?original order)?"
        r"(?:, no (?:bullets, fences or explanations|other text))?\.?)?(?:\s+no python\.?)?",
        header.strip(),re.I):
        return None
    args = {"rows":data.strip(), "uppercase":"lowercase" not in header.lower()}
    try:
        rgb_hex(PaletteArguments(**args))
    except ValueError:
        return None
    return args, False


PALETTE = Tool(
    "rgb_to_hex", "RGB to CSS", "Convert rows of decimal RGB values to six-digit CSS hex. One triple per line.",
    PaletteArguments, TextResult, text_result(rgb_hex), "Use at most 128 comma-separated RGB rows with channels from 0 to 255.",
    capabilities=frozenset({"colors"}), direct=match_rgb, cacheable=True, parallel_safe=True,
    hint=re.compile(r"\brgb\b.{0,70}(?:\bhex\b|#rrggbb)",re.I),
    limits=ToolLimits(result_bytes=1500), title="CSS colors", show_inputs=False,
)
