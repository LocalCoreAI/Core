//! Sources in an answer, shown as one small bubble at the end of a paragraph or list.
//! The saved text keeps ordinary links, so copies and exports stay readable everywhere.

/// Marks a link that stands for one or more sources. Never leaves the app.
const SCHEME: &str = "core-sources:";
/// Cannot appear in a web address.
const JOIN: char = '^';

/// The name people know a page by, such as example.com.
pub fn site(link: &str) -> &str {
    let rest = link.split_once("://").map_or(link, |(_, rest)| rest);
    let host = rest.split(['/', '?', '#']).next().unwrap_or(rest);
    host.strip_prefix("www.").unwrap_or(host)
}

/// The addresses behind a bubble, or nothing for an ordinary link.
pub fn links(uri: &str) -> Option<Vec<&str>> {
    uri.strip_prefix(SCHEME)
        .map(|rest| rest.split(JOIN).collect())
}

fn bubble(urls: &[&str]) -> String {
    let Some(first) = urls.first() else {
        return String::new();
    };
    let more = if urls.len() > 1 {
        format!("\u{a0}+{}", urls.len() - 1)
    } else {
        String::new()
    };
    // Fixed spaces keep the bubble clear of the last word, and on the same line as it.
    format!(
        "\u{a0}\u{a0}\u{a0}[{}{more}]({SCHEME}{})",
        site(first).replace('-', "\u{2011}"),
        urls.join(&JOIN.to_string())
    )
}

/// Reads "([example.org](https://example.org/a), [b.com](https://b.com))" at the start of the text.
/// Only Core writes links whose text is exactly the site of their address.
fn group(text: &str) -> Option<(Vec<&str>, usize)> {
    let mut rest = text.strip_prefix('(')?;
    let mut urls = Vec::new();
    loop {
        let (label, tail) = rest.strip_prefix('[')?.split_once("](")?;
        let (url, tail) = tail.split_once(')')?;
        if !url.starts_with("https://") || site(url) != label || url.contains([JOIN, ' ', '\n']) {
            return None;
        }
        urls.push(url);
        if let Some(tail) = tail.strip_prefix(')') {
            return Some((urls, text.len() - tail.len()));
        }
        rest = tail.strip_prefix(", ")?;
    }
}

/// Removes source groups from a line and hands their addresses to `found`.
fn take<'a>(line: &'a str, found: &mut dyn FnMut(Vec<&'a str>) -> String) -> String {
    let (mut out, mut rest) = (String::with_capacity(line.len()), line);
    while let Some(at) = rest.find("([") {
        if let Some((urls, length)) = group(&rest[at..]) {
            out.push_str(rest[..at].trim_end_matches(' '));
            out.push_str(&found(urls));
            rest = &rest[at + length..];
        } else {
            out.push_str(&rest[..at + 2]);
            rest = &rest[at + 2..];
        }
    }
    out.push_str(rest);
    out
}

fn item(line: &str) -> bool {
    let line = line.trim_start();
    let after = line.trim_start_matches(|c: char| c.is_ascii_digit());
    ["- ", "* ", "+ "].iter().any(|mark| line.starts_with(mark))
        || (after.len() < line.len() && (after.starts_with(". ") || after.starts_with(") ")))
}

/// Gathers the sources of each paragraph, or of a whole list, into one bubble at its end.
pub fn bubbles(text: &str) -> String {
    if !text.contains("([") {
        return text.to_owned();
    }
    let mut out: Vec<String> = Vec::new();
    let mut urls: Vec<&str> = Vec::new();
    // The last line with words in the current block, where its bubble goes.
    let (mut end, mut list, mut fence) = (None::<usize>, false, false);
    let mut words = None::<usize>;
    fn close(out: &mut [String], end: &mut Option<usize>, urls: &mut Vec<&str>) {
        if let Some(line) = end.take().and_then(|at| out.get_mut(at)) {
            let kept = line.trim_end().len();
            line.truncate(kept);
            line.push_str(&bubble(urls));
            urls.clear();
        }
    }
    for line in text.split('\n') {
        let bare = line.trim_start();
        if bare.starts_with("```") || bare.starts_with("~~~") {
            close(&mut out, &mut end, &mut urls);
            (fence, list) = (!fence, false);
            out.push(line.to_owned());
            continue;
        }
        if fence {
            out.push(line.to_owned());
            continue;
        }
        if bare.starts_with('|') {
            close(&mut out, &mut end, &mut urls);
            list = false;
            out.push(take(line, &mut |found| bubble(&found)));
            continue;
        }
        if bare.is_empty() {
            // A blank line inside a list does not end the list.
            if !list {
                close(&mut out, &mut end, &mut urls);
            }
            out.push(line.to_owned());
            continue;
        }
        // The sources of a heading belong to the text below it.
        let heading = bare.starts_with('#');
        if heading {
            close(&mut out, &mut end, &mut urls);
        }
        let entry = item(line);
        let after_gap = out.last().is_some_and(|last| last.trim().is_empty());
        if (entry && !list) || (list && !entry && after_gap && bare.len() == line.len()) {
            close(&mut out, &mut end, &mut urls);
        }
        list = entry || (list && !(after_gap && bare.len() == line.len()));
        let cleaned = take(line, &mut |found| {
            for url in found {
                if !urls.contains(&url) {
                    urls.push(url);
                }
            }
            String::new()
        });
        if cleaned.trim().is_empty() {
            // A line of nothing but sources belongs to the text above it.
            end = end.or(words);
        } else {
            if !heading {
                end = Some(out.len());
                words = end;
            }
            out.push(cleaned);
        }
    }
    end = end.or(words.filter(|_| !urls.is_empty()));
    close(&mut out, &mut end, &mut urls);
    out.join("\n")
}

/// Hides source numbers such as [2] while an answer is still being written. Returns the text
/// that is ready to show and how much of the input it used; an unfinished "[1" waits for more.
pub fn settled(before: &str, text: &str) -> (String, usize) {
    let mut out = String::with_capacity(text.len());
    let mut at = 0;
    let mut fence = before.matches("```").count() % 2 == 1;
    let mut inline = before
        .rsplit('\n')
        .next()
        .is_some_and(|line| line.matches('`').count() % 2 == 1);
    while let Some(c) = text[at..].chars().next() {
        let rest = &text[at..];
        if rest.starts_with("```") {
            fence = !fence;
            out.push_str("```");
            at += 3;
            continue;
        }
        match c {
            '`' => inline = !inline,
            '\n' => inline = false,
            '[' | '【' | ' ' if !fence && !inline => {
                let body = rest.trim_start_matches(' ');
                let close = match body.chars().next() {
                    Some('[') => ']',
                    Some('【') => '】',
                    // The space may belong to a number that has not arrived yet.
                    None => return (out, at),
                    _ => {
                        out.push(c);
                        at += c.len_utf8();
                        continue;
                    }
                };
                let inner = &body[body.chars().next().map_or(0, char::len_utf8)..];
                let number = |s: &str| {
                    s.len() < 40
                        && s.split('†').next().is_some_and(|n| {
                            n.chars()
                                .all(|c| c.is_ascii_digit() || matches!(c, ',' | ';' | ' '))
                        })
                };
                match inner.split_once(close) {
                    Some((value, after)) if !value.is_empty() && number(value) => {
                        if after.is_empty() {
                            return (out, at);
                        }
                        if !after.starts_with('(') {
                            at = text.len() - after.len();
                            continue;
                        }
                    }
                    None if number(inner) => return (out, at),
                    _ => {}
                }
            }
            _ => {}
        }
        out.push(c);
        at += c.len_utf8();
    }
    (out, at)
}

#[cfg(test)]
mod tests {
    use super::*;

    const A: &str = "([example.org](https://www.example.org/a))";
    const AB: &str = "([example.org](https://www.example.org/a), [b-c.com](https://b-c.com/x?y=1))";

    #[test]
    fn a_paragraph_gets_one_bubble_at_its_end() {
        let shown = bubbles(&format!("One {A}. Two {AB}.\nThree.\n\nNo sources."));
        assert_eq!(shown.matches(SCHEME).count(), 1);
        assert!(shown.starts_with("One. Two.\nThree.\u{a0}"), "{shown}");
        assert!(shown.contains(
            "[example.org\u{a0}+1](core-sources:https://www.example.org/a^https://b-c.com/x?y=1)"
        ));
        assert!(shown.ends_with("\n\nNo sources."));
    }

    #[test]
    fn a_list_gets_one_bubble_on_its_last_item() {
        let shown = bubbles(&format!(
            "Intro {A}\n- one {A}\n- two {AB}\n\n- three\n\nAfter {A}"
        ));
        let lines: Vec<_> = shown.lines().collect();
        assert!(lines[0].contains(SCHEME) && lines[1] == "- one" && lines[2] == "- two");
        assert!(lines[4].starts_with("- three\u{a0}") && lines[4].contains("+1]"));
        assert!(lines[6].contains(SCHEME) && !lines[6].contains("+1"));
    }

    #[test]
    fn headings_and_lone_sources_join_the_nearest_text() {
        let shown = bubbles(&format!("# Title {A}\n\nText.\n\nMore.\n\n{A}\n\nLast."));
        let lines: Vec<_> = shown.lines().collect();
        assert_eq!(lines[0], "# Title");
        assert!(lines[2].starts_with("Text.") && lines[2].contains(SCHEME));
        assert!(lines[4].starts_with("More.") && lines[4].contains(SCHEME));
        assert_eq!(*lines.last().unwrap(), "Last.");
    }

    #[test]
    fn code_tables_and_other_links_keep_their_place() {
        let code = format!("```\nx {A}\n```");
        assert_eq!(bubbles(&code), code);
        let own = "See ([the docs](https://example.org/a)) and [x](https://x.org).";
        assert_eq!(bubbles(own), own);
        let table = bubbles(&format!("| a | b |\n|---|---|\n| 1 {A} | 2 {A} |"));
        assert_eq!(table.matches(SCHEME).count(), 2);
        assert_eq!(table.lines().last().unwrap().matches('|').count(), 3);
        assert_eq!(
            links("core-sources:https://a.org/^https://b.org/").unwrap(),
            ["https://a.org/", "https://b.org/"]
        );
        assert!(links("https://a.org").is_none());
    }

    #[test]
    fn numbers_stay_hidden_while_the_answer_arrives() {
        let full = "It is 5 [1]. Both [1, 2][3] agree【2†source】, see [x](u) and `a [1]`.\n```\nb [2]\n```\nEnd [4].";
        for step in [1, 2, 3, 7, 200] {
            let (mut seen, mut done, mut raw) = (String::new(), 0, String::new());
            let chars: Vec<char> = full.chars().collect();
            for part in chars.chunks(step) {
                raw.extend(part);
                let (text, used) = settled(&raw[..done], &raw[done..]);
                seen.push_str(&text);
                done += used;
            }
            assert_eq!(
                seen, "It is 5. Both agree, see [x](u) and `a [1]`.\n```\nb [2]\n```\nEnd.",
                "step {step}"
            );
        }
    }
}
