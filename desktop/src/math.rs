//! Conservative presentation of simple TeX. Original text remains available for copy.
use std::borrow::Cow;
type Chars<'a> = std::iter::Peekable<std::str::Chars<'a>>;
fn group(it: &mut Chars<'_>) -> Option<String> {
    if it.next()? != '{' {
        return None;
    }
    let mut depth = 1;
    let mut body = String::new();
    for c in it.by_ref() {
        if c == '{' {
            depth += 1;
        }
        if c == '}' {
            depth -= 1;
        }
        if depth == 0 {
            return Some(body);
        }
        body.push(c);
    }
    None
}
fn formula(expr: &str) -> Option<String> {
    render(expr, 0)
}
fn render(expr: &str, depth: u8) -> Option<String> {
    if depth > 10 {
        return None;
    }
    if expr.is_empty() || expr.len() > 600 {
        return None;
    }
    let mut out = String::new();
    let mut it = expr.chars().peekable();
    while let Some(c) = it.next() {
        match c {
            '\\' => {
                let mut cmd = String::new();
                while it.peek().is_some_and(char::is_ascii_alphabetic) {
                    cmd.push(it.next()?);
                }
                let symbol = match cmd.as_str() {
                    "phi" => "φ",
                    "Phi" => "Φ",
                    "epsilon" => "ε",
                    "delta" => "δ",
                    "omega" => "ω",
                    "Omega" => "Ω",
                    "rho" => "ρ",
                    "tau" => "τ",
                    "eta" => "η",
                    "partial" => "∂",
                    "nabla" => "∇",
                    "prod" => "∏",
                    "in" => "∈",
                    "notin" => "∉",
                    "subseteq" => "⊆",
                    "cup" => "∪",
                    "cap" => "∩",
                    "forall" => "∀",
                    "exists" => "∃",
                    "rightarrow" => "→",
                    "Rightarrow" => "⇒",
                    "equiv" => "≡",
                    "propto" => "∝",
                    "sin" | "cos" | "tan" | "log" | "ln" | "exp" | "lim" | "min" | "max" => {
                        cmd.as_str()
                    }
                    "pi" => "π",
                    "alpha" => "α",
                    "beta" => "β",
                    "theta" => "θ",
                    "gamma" => "γ",
                    "Delta" => "Δ",
                    "lambda" => "λ",
                    "sigma" => "σ",
                    "mu" => "μ",
                    "times" => "×",
                    "cdot" => "·",
                    "div" => "÷",
                    "pm" => "±",
                    "approx" => "≈",
                    "le" | "leq" => "≤",
                    "ge" | "geq" => "≥",
                    "neq" => "≠",
                    "infty" => "∞",
                    "sum" => "∑",
                    "int" => "∫",
                    "to" => "→",
                    "sqrt" | "frac" | "dfrac" | "tfrac" => {
                        let a = render(&group(&mut it)?, depth + 1)?;
                        if cmd == "sqrt" {
                            out.push_str(&format!("√({a})"));
                        } else {
                            let b = render(&group(&mut it)?, depth + 1)?;
                            out.push_str(&format!("({a})⁄({b})"));
                        }
                        continue;
                    }
                    _ => return None,
                };
                out.push_str(symbol);
            }
            '^' | '_' => {
                let body = if it.peek() == Some(&'{') {
                    group(&mut it)?
                } else {
                    it.next()?.to_string()
                };
                if body.is_empty() {
                    return None;
                }
                let (base, set) = if c == '^' {
                    ("0123456789+-=()ni", "⁰¹²³⁴⁵⁶⁷⁸⁹⁺⁻⁼⁽⁾ⁿⁱ")
                } else {
                    ("0123456789+-=()aeioxn", "₀₁₂₃₄₅₆₇₈₉₊₋₌₍₎ₐₑᵢₒₓₙ")
                };
                for ch in body.chars() {
                    out.push(set.chars().nth(base.find(ch)?)?);
                }
            }
            '{' | '}' => return None,
            _ => out.push(c),
        }
    }
    Some(out)
}

pub fn display(raw: &str) -> Cow<'_, str> {
    if !raw.contains(['$', '\\']) {
        return Cow::Borrowed(raw);
    }
    let mut output = String::new();
    let mut fence = false;
    for line in raw.split_inclusive('\n') {
        if line.trim_start().starts_with(&"\u{60}".repeat(3))
            || line.trim_start().starts_with("~~~")
        {
            fence = !fence;
        }
        if fence || line.contains('\u{60}') || line.starts_with("    ") {
            output.push_str(line);
            continue;
        }
        let mut rest = line;
        while let Some((pos, left, right)) =
            [("$$", "$$"), ("$", "$"), ("\\(", "\\)"), ("\\[", "\\]")]
                .into_iter()
                .filter_map(|(a, b)| rest.find(a).map(|p| (p, a, b)))
                .min_by_key(|item| item.0)
        {
            output.push_str(&rest[..pos]);
            rest = &rest[pos..];
            let Some((body, tail)) = rest[left.len()..].split_once(right) else {
                break;
            };
            if body.trim() != body
                || body.matches('{').count() != body.matches('}').count()
                || body.len() > 600
            {
                break;
            }
            if let Some(result) = formula(body) {
                output.push_str(&result);
            } else {
                output.push_str(&rest[..rest.len() - tail.len()]);
            }
            rest = tail;
        }
        output.push_str(rest);
    }
    Cow::Owned(output)
}

#[test]
fn math_preserves_code_currency_and_unknown_tex() {
    assert_eq!(display(r"$x^2 + \pi$"), "x² + π");
    assert_eq!(display(r"$\frac{1}{2}$"), "(1)⁄(2)");
    for raw in ["\u{60}$x^2$\u{60}", "Costs $5 and $6", r"$\unknown{x}$"] {
        assert_eq!(display(raw), raw);
    }
}

#[test]
fn nested_formulas_preserve_uncertain_input() {
    assert_eq!(
        display(r"$\frac{\sqrt{x_i^2+1}}{10^{-3}}$"),
        "(√(xᵢ²+1))⁄(10⁻³)"
    );
    assert_eq!(display(r"$\sum_{i=1}^{n}$"), "∑ᵢ₌₁ⁿ");
    for bad in [r"$\frac{x}{y$", r"$\sqrt{\unsupported}$", r"$y^{}$"] {
        assert_eq!(display(bad), bad);
    }
}
