//! What Core keeps about its own crashes, and the report a person can send. Nothing is sent by itself.
use std::{io::Write, path::Path};

const FILE: &str = "crash.log";
const LARGEST: u64 = 200 * 1024;

/// Paths hold the name of the person. It does not help to find a bug.
fn clean(text: &str, home: Option<&str>) -> String {
    match home.filter(|h| h.len() > 3) {
        Some(home) => text
            .replace(home, "~")
            .replace(&home.replace('\\', "/"), "~")
            .replace(&home.replace('\\', "\\\\"), "~"),
        None => text.to_owned(),
    }
}

fn home() -> Option<String> {
    std::env::var(if cfg!(windows) { "USERPROFILE" } else { "HOME" }).ok()
}

/// The place in the code and the kind of failure. A message can hold words from a chat, so only a known harmless start is kept.
fn describe(payload: &str) -> &str {
    const KNOWN: [&str; 9] = [
        "index out of bounds", "called `Option::unwrap()` on a `None` value", "called `Result::unwrap()` on an `Err` value",
        "byte index", "slice index", "attempt to", "already borrowed", "already mutably borrowed", "capacity overflow",
    ];
    KNOWN.into_iter().find(|start| payload.starts_with(start)).unwrap_or("message left out")
}

fn append(folder: &Path, entry: &str) -> std::io::Result<()> {
    let path = folder.join(FILE);
    if std::fs::metadata(&path).is_ok_and(|m| m.len() > LARGEST) {
        std::fs::remove_file(&path)?;
    }
    std::fs::OpenOptions::new().create(true).append(true).open(path)?.write_all(entry.as_bytes())
}

pub fn watch() {
    let before = std::panic::take_hook();
    std::panic::set_hook(Box::new(move |info| {
        if let Some(folder) = crate::update::profile() {
            let said = info.payload().downcast_ref::<&str>().copied().or_else(|| info.payload().downcast_ref::<String>().map(String::as_str)).unwrap_or_default();
            let place = info.location().map_or_else(String::new, |l| format!("{}:{}", l.file(), l.line()));
            let seconds = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |d| d.as_secs());
            let entry = format!("[{seconds}] window · Core {} · {}\n  {}\n", crate::update::CURRENT, clean(&place, home().as_deref()), describe(said));
            let _ = append(&folder, &entry);
        }
        before(info);
    }));
}

/// The end of the log, starting at a whole entry.
fn latest(log: &str) -> &str {
    let from = log.len().saturating_sub(3000);
    let from = (from..=log.len()).find(|i| log.is_char_boundary(*i)).unwrap_or(0);
    if from == 0 { log } else { log[from..].find("\n[").map_or("", |i| &log[from + i + 1..]) }
}

/// The text for a bug report. It holds no chats, names of files or settings.
pub fn text(system: &str, server: &str) -> String {
    let log = crate::update::profile().and_then(|f| std::fs::read_to_string(f.join(FILE)).ok()).unwrap_or_default();
    let crashes = clean(latest(&log).trim(), home().as_deref());
    format!(
        "**What happened**\n\n**What I did before**\n\n**Core**\n{} · {}\n{system}\nModel server: {server}\n\n**Crash log**\n```\n{}\n```\n",
        crate::update::CURRENT,
        crate::update::build(),
        if crashes.is_empty() { "No crashes were recorded." } else { &crashes }
    )
}

#[test]
fn a_report_names_no_person_and_no_words() {
    assert_eq!(clean(r"C:\Users\Alex\Core\a.rs C:/Users/Alex/b", Some(r"C:\Users\Alex")), r"~\Core\a.rs ~/b");
    assert_eq!(describe("my diary says"), "message left out");
    assert_eq!(describe("byte index 3 is not a char boundary; it is inside 'é' of `my diary`"), "byte index");
    let long = format!("[1] old\n{}\n[2] new\n  x\n", "é".repeat(2000));
    assert_eq!(latest(&long), "[2] new\n  x\n");
    let folder = std::env::temp_dir().join(format!("core-report-{}", std::process::id()));
    std::fs::create_dir_all(&folder).unwrap();
    append(&folder, "[1] a\n").unwrap();
    append(&folder, "[2] b\n").unwrap();
    assert_eq!(std::fs::read_to_string(folder.join(FILE)).unwrap(), "[1] a\n[2] b\n");
    std::fs::remove_dir_all(folder).unwrap();
}
