//! Turns what Core did into lines a person can follow: what ran, on what, and how it went.
use serde_json::Value;

use crate::domain::{ToolRun, Turn};

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Kind {
    Folder,
    Read,
    Search,
    Edit,
    Run,
    Web,
    Tidy,
    Other,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum State {
    Running,
    Waiting,
    Done,
    Failed,
    Declined,
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub enum Detail {
    None,
    Text(String),
    /// Each line with its first character: added, removed, a new place in the file, or unchanged.
    Diff(Vec<(char, String)>),
}

#[derive(Debug, Clone)]
pub struct Step {
    /// Position among the tool runs of the reply.
    pub run: usize,
    pub kind: Kind,
    pub state: State,
    pub verb: &'static str,
    pub target: String,
    pub stat: String,
    /// The whole command, when the line cannot show it.
    pub script: Option<String>,
    /// What a command wrote to its error stream.
    pub errors: Option<String>,
    pub detail: Detail,
}

#[derive(Debug, Clone)]
pub enum Line {
    Note(String),
    /// What the user added while the work went on.
    Heard(String),
    Step(Step),
    /// Several looks in a row, shown as one line.
    Group(Vec<Step>),
}

impl Line {
    fn of(note: &crate::domain::ProgressNote) -> Self {
        if note.user { Self::Heard(note.text.clone()) } else { Self::Note(note.text.clone()) }
    }
}

#[derive(Debug, Clone, PartialEq, Eq)]
pub struct Changed {
    pub path: String,
    pub added: u64,
    pub removed: u64,
    pub created: bool,
    pub deleted: bool,
    /// Whether Undo can put it back.
    pub kept: bool,
}

#[derive(Debug, Clone, Default)]
pub struct Work {
    pub lines: Vec<Line>,
    /// Text and state ("todo", "doing" or "done") of each step in the latest plan.
    pub plan: Vec<(String, String)>,
    pub files: Vec<Changed>,
    /// Changed files that a command left out of its list because there were too many.
    pub more_files: u64,
    pub steps: usize,
}

/// One line that says what a command is. A script handed over in quotes starts with "@'", which tells nobody anything.
pub fn headline(command: &str) -> String {
    let command = command.trim();
    let first = command.lines().next().unwrap_or_default().trim();
    let more = command.lines().count().saturating_sub(1);
    let Some(quote) = ["'", "\""].into_iter().find(|q| first.ends_with(&format!("@{q}"))) else {
        return if more > 0 { format!("{first}  (+{more} {})", if more == 1 { "line" } else { "lines" }) } else { first.to_owned() };
    };
    let end = format!("{quote}@");
    let inner = command.lines().skip(1).take_while(|line| !line.starts_with(&end)).count();
    let mut rest = command.lines().skip(1 + inner);
    let runner = rest.next().unwrap_or_default().trim_start_matches(&end).trim().trim_start_matches('|').trim();
    let runner = if runner.is_empty() { rest.map(str::trim).find(|line| !line.is_empty()).unwrap_or_default() } else { runner };
    let size = if inner == 1 { "1-line script".to_owned() } else { format!("{inner}-line script") };
    if runner.is_empty() { size } else { format!("{runner}  ·  {size}") }
}

fn field<'a>(value: &'a Value, name: &str) -> &'a str {
    value[name].as_str().unwrap_or_default()
}

pub fn thousands(tokens: f64) -> String {
    if tokens < 1000. {
        format!("{tokens:.0}")
    } else if tokens < 10_000. {
        format!("{:.1}k", tokens / 1000.)
    } else {
        format!("{:.0}k", tokens / 1000.)
    }
}

pub fn time(ms: f64) -> String {
    let seconds = (ms / 1000.).round() as u64;
    match seconds {
        0 => String::new(),
        1..60 => format!("{seconds} s"),
        60..3600 => format!("{} min {} s", seconds / 60, seconds % 60),
        _ => format!("{} h {} min", seconds / 3600, seconds % 3600 / 60),
    }
}

/// A path as people say it: relative to the folder that Core works in.
pub fn short<'a>(path: &'a str, folder: Option<&str>) -> &'a str {
    let Some(folder) = folder.map(|f| f.trim_end_matches('\\')) else {
        return path;
    };
    match path.get(..folder.len()) {
        Some(start) if start.eq_ignore_ascii_case(folder) => {
            match path[folder.len()..].strip_prefix('\\') {
                Some("") => path,
                Some(rest) => rest,
                None => path,
            }
        }
        _ => path,
    }
}

pub fn diff(text: &str) -> Vec<(char, String)> {
    text.lines()
        .map(|line| {
            let mark = line.chars().next().unwrap_or(' ');
            match mark {
                '+' | '-' => (mark, line[1..].to_owned()),
                '@' => ('@', line.to_owned()),
                _ => (' ', line.strip_prefix(' ').unwrap_or(line).to_owned()),
            }
        })
        .collect()
}

impl Step {
    fn new(index: usize, run: &ToolRun) -> Self {
        let output: Value = serde_json::from_str(&run.output).unwrap_or(Value::Null);
        let none = Value::Null;
        let inputs = run.inputs.as_ref().unwrap_or(&none);
        let state = match (run.status.as_deref(), run.error_code.as_deref()) {
            _ if run.approval.is_some() => State::Waiting,
            (Some("running"), _) => State::Running,
            (_, Some("denied" | "approval_timeout")) => State::Declined,
            _ if run.ok => State::Done,
            _ => State::Failed,
        };
        // Verbs for: running, waiting, done, failed.
        let (kind, verbs) = match run.name.as_str() {
            "list_files" => (Kind::Folder, ["Looking in", "Wants to look in", "Looked in", "Could not look in"]),
            "find_files" => (Kind::Search, ["Finding files", "Wants to find", "Found files", "Could not find"]),
            "search_text" => (Kind::Search, ["Searching for", "Wants to search", "Searched for", "Could not search"]),
            "read_file" => (Kind::Read, ["Reading", "Wants to read", "Read", "Could not read"]),
            "write_file" => (Kind::Edit, ["Writing", "Wants to write", "Wrote", "Could not write"]),
            "edit_file" => (Kind::Edit, ["Editing", "Wants to edit", "Edited", "Could not edit"]),
            "run_command" if inputs["background"].as_bool() == Some(true) => (Kind::Run, ["Starting", "Wants to start in the background", "Started in the background", "Could not keep running"]),
            "background_program" if field(inputs, "action") == "stop" => (Kind::Run, ["Stopping", "", "Stopped", "Could not stop"]),
            "background_program" => (Kind::Run, ["Watching", "", "Looked at the output of", "Could not look at"]),
            "run_command" => (Kind::Run, ["Running", "Wants to run", "Ran", "Could not run"]),
            "view_page" => (Kind::Web, ["Looking at", "Wants to look at", "Looked at", "Could not look at"]),
            "web_search" => (Kind::Web, ["Searching the web", "Wants to search the web", "Searched the web", "Web search failed"]),
            "read_page" => (Kind::Web, ["Opening", "Wants to open", "Opened", "Could not open"]),
            "compact" => (Kind::Tidy, ["Tidying up the context", "", "Tidied up the context", "Could not tidy up"]),
            _ => (Kind::Other, ["Using", "Wants to use", "Used", "Could not use"]),
        };
        let mut verb = match state {
            State::Running => verbs[0],
            State::Waiting => verbs[1],
            State::Done => verbs[2],
            State::Failed => verbs[3],
            State::Declined => "You declined",
        };
        let mut target = match run.name.as_str() {
            "run_command" => headline(field(inputs, "command")),
            "view_page" => field(inputs, "address").to_owned(),
            "background_program" => format!("program {}", inputs["number"]),
            "search_text" => field(inputs, "text").to_owned(),
            "find_files" => field(inputs, "pattern").to_owned(),
            "web_search" => field(inputs, "query").to_owned(),
            "read_page" => inputs["pages"]
                .as_array()
                .into_iter()
                .flatten()
                .filter_map(Value::as_str)
                .map(crate::sources::site)
                .collect::<Vec<_>>()
                .join(", "),
            "compact" => String::new(),
            _ if inputs["path"].is_string() => field(inputs, "path").to_owned(),
            _ => run.display_name.clone().unwrap_or_else(|| run.name.clone()),
        };
        if target.is_empty() && inputs["preview"].is_string() {
            target = field(inputs, "preview").chars().take(160).collect();
        }
        let mut stat = String::new();
        let mut detail = Detail::None;
        let text = |name: &str| {
            let body = field(&output, name);
            if body.is_empty() { Detail::None } else { Detail::Text(body.to_owned()) }
        };
        match run.name.as_str() {
            "view_page" if output["text"].is_string() => {
                let notes: Vec<_> = output["notes"].as_array().into_iter().flatten().filter_map(Value::as_str).collect();
                let clicks = inputs["steps"].as_array().map_or(0, Vec::len);
                let mut facts = Vec::new();
                if clicks > 0 {
                    facts.push(if clicks == 1 { "1 action".to_owned() } else { format!("{clicks} actions") });
                }
                if !notes.is_empty() {
                    facts.push(if notes.len() == 1 { "1 message".to_owned() } else { format!("{} messages", notes.len()) });
                }
                stat = facts.join("  ·  ");
                let parts = [field(&output, "problem").to_owned(), notes.join("\n"), field(&output, "text").to_owned()];
                detail = Detail::Text(parts.into_iter().filter(|p| !p.is_empty()).collect::<Vec<_>>().join("\n\n"));
            }
            "run_command" | "background_program" if output["program"].is_number() => {
                detail = text("output");
                if output["running"].as_bool() == Some(false)
                    && let Some(code) = output["exit_code"].as_i64()
                    && field(inputs, "action") != "stop"
                {
                    stat = format!("ended with exit {code}");
                }
            }
            "run_command" => {
                detail = text("output");
                if let Some(code) = output["exit_code"].as_i64() {
                    verb = verbs[2];
                    stat = if code != 0 && output["expected"].as_bool() == Some(true) { format!("exit {code}, as expected") } else { format!("exit {code}") };
                } else if output["timed_out"].as_bool() == Some(true) {
                    verb = "Stopped at the time limit";
                }
                let took = time(run.duration_ms - run.approval_ms.unwrap_or_default());
                if state != State::Running && !took.is_empty() {
                    stat = if stat.is_empty() { took } else { format!("{stat}  ·  {took}") };
                }
            }
            "write_file" | "edit_file" if run.ok => {
                if output["created"].as_bool() == Some(true) {
                    verb = "Created";
                }
                stat = format!("+{} −{}", output["added"], output["removed"]);
                detail = Detail::Diff(diff(field(&output, "diff")));
            }
            "read_file" if run.ok => {
                let (start, end, total) = (output["start"].as_u64(), output["end"].as_u64(), output["total"].as_u64());
                if let (Some(start), Some(end), Some(total)) = (start, end, total)
                    && (start > 1 || end < total)
                {
                    stat = format!("lines {start}–{end}");
                }
                detail = text("text");
            }
            "search_text" | "find_files" if run.ok => {
                stat = match output["count"].as_u64() {
                    Some(0) => "nothing found".into(),
                    Some(1) => "1 match".into(),
                    Some(n) => format!("{n} matches"),
                    None => String::new(),
                };
                detail = text("text");
            }
            "list_files" if run.ok => detail = text("text"),
            "compact" if run.ok => {
                stat = format!(
                    "{} → {} tokens",
                    thousands(output["before"].as_f64().unwrap_or_default()),
                    thousands(output["after"].as_f64().unwrap_or_default())
                );
                detail = text("notes");
            }
            "web_search" | "read_page" if run.ok => {
                let found = crate::view::web_results(&output);
                if !found.is_empty() {
                    detail = Detail::Text(found);
                }
            }
            _ => {}
        }
        if state == State::Failed && matches!(detail, Detail::None) {
            // A failure explains itself without a click.
            let reason = [&output["error"], &output["detail"], &output["message"]]
                .into_iter()
                .find_map(|v| v.as_str().or_else(|| v["message"].as_str()).or_else(|| v["detail"].as_str()));
            let reason = reason.map_or_else(
                || if output.is_null() { run.output.clone() } else { String::new() },
                str::to_owned,
            );
            if !reason.is_empty() {
                detail = Detail::Text(reason);
            }
        }
        // What ran can be read in full whenever the line does not show all of it.
        let command = if run.name == "run_command" { field(inputs, "command").trim() } else { "" };
        let script = (command.contains('\n') || command.chars().count() > 40).then(|| command.to_owned());
        let errors = Some(field(&output, "errors")).filter(|e| run.name == "run_command" && !e.is_empty()).map(str::to_owned);
        Self { run: index, kind, state, verb, target, stat, script, errors, detail }
    }

    fn quiet(&self) -> bool {
        self.state == State::Done && matches!(self.kind, Kind::Folder | Kind::Read | Kind::Search)
    }
}

impl Work {
    /// Adds one change to the list, which shows the difference to how things were before the reply.
    fn touch(&mut self, value: &Value, created: bool, deleted: bool, kept: bool) {
        let path = field(value, "path");
        let (added, removed) = (value["added"].as_u64().unwrap_or(0), value["removed"].as_u64().unwrap_or(0));
        let Some(at) = self.files.iter().position(|f| f.path.eq_ignore_ascii_case(path)) else {
            self.files.push(Changed { path: path.to_owned(), added, removed, created, deleted, kept });
            return;
        };
        let file = &mut self.files[at];
        if deleted && file.created {
            // Made and removed again by the same reply.
            self.files.remove(at);
            return;
        }
        file.added += added;
        file.removed += removed;
        file.deleted = deleted;
        file.kept |= kept;
    }

    /// The files a task changed.
    pub fn of(turn: &Turn) -> Self {
        let mut work = Self::default();
        let mut notes = turn.updates.iter().peekable();
        for (index, run) in turn.tool_runs.iter().enumerate() {
            while let Some(note) = notes.next_if(|note| note.tools <= index) {
                work.lines.push(Line::of(note));
            }
            let output = || serde_json::from_str::<Value>(&run.output).unwrap_or(Value::Null);
            if run.name == "update_plan" {
                if run.ok {
                    work.plan = output()["steps"]
                        .as_array()
                        .into_iter()
                        .flatten()
                        .map(|step| (field(step, "text").to_owned(), field(step, "status").to_owned()))
                        .collect();
                }
                continue;
            }
            if run.ok && matches!(run.name.as_str(), "write_file" | "edit_file") {
                let value = output();
                work.touch(&value, value["created"].as_bool() == Some(true), false, true);
            } else if run.name == "run_command" && run.output.contains("\"files\"") {
                // Also a command that failed or was stopped can have changed files.
                let value = output();
                for file in value["files"].as_array().into_iter().flatten() {
                    let state = field(file, "state");
                    work.touch(file, state == "created", state == "deleted", file["kept"].as_bool() != Some(false));
                }
                work.more_files += value["more_files"].as_u64().unwrap_or(0);
            }
            work.steps += 1;
            let step = Step::new(index, run);
            match work.lines.last_mut() {
                Some(Line::Group(group)) if step.quiet() => group.push(step),
                Some(Line::Step(last)) if step.quiet() && last.quiet() => {
                    let first = last.clone();
                    *work.lines.last_mut().unwrap() = Line::Group(vec![first, step]);
                }
                _ => work.lines.push(Line::Step(step)),
            }
        }
        work.lines.extend(notes.map(Line::of));
        work
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn turn(runs: Value, updates: Value) -> Turn {
        serde_json::from_value(serde_json::json!({"id":uuid::Uuid::nil(),"role":"assistant","status":"complete","content":"","tool_runs":runs,"updates":updates})).unwrap()
    }

    #[test]
    fn a_reply_reads_as_a_story() {
        let ok = |name: &str, inputs: Value, output: Value| serde_json::json!({"name":name,"ok":true,"status":"succeeded","duration_ms":2400,"inputs":inputs,"output":output.to_string()});
        let turn = turn(
            serde_json::json!([
                ok("update_plan", serde_json::json!({}), serde_json::json!({"steps":[{"text":"Look","status":"done"},{"text":"Fix","status":"doing"}]})),
                ok("read_file", serde_json::json!({"path":"C:\\p\\a.py"}), serde_json::json!({"path":"C:\\p\\a.py","text":"x","start":1,"end":1,"total":1})),
                ok("search_text", serde_json::json!({"text":"add","path":"C:\\p"}), serde_json::json!({"text":"a.py:1","count":1})),
                ok("edit_file", serde_json::json!({"path":"C:\\p\\a.py"}), serde_json::json!({"path":"C:\\p\\a.py","added":1,"removed":1,"created":false,"diff":"@@ -1 +1 @@\n-old\n+new"})),
                ok("edit_file", serde_json::json!({"path":"C:\\p\\a.py"}), serde_json::json!({"path":"C:\\p\\a.py","added":2,"removed":0,"created":false,"diff":""})),
                {"name":"run_command","ok":false,"status":"failed","error_code":"unsuccessful_result","duration_ms":61000,"inputs":{"command":"pytest"},"output":"{\"exit_code\":1,\"output\":\"boom\",\"timed_out\":false}"},
                {"name":"run_command","ok":false,"status":"failed","error_code":"denied","duration_ms":5,"inputs":{"command":"del x"},"output":"{\"error\":\"no\"}"},
            ]),
            serde_json::json!([{"text":"Start","tools":0},{"text":"Fixing","tools":3}]),
        );
        let work = Work::of(&turn);
        assert_eq!(work.plan, [("Look".into(), "done".into()), ("Fix".into(), "doing".into())]);
        assert_eq!(work.files, [Changed { path: "C:\\p\\a.py".into(), added: 3, removed: 1, created: false, deleted: false, kept: true }]);
        assert_eq!(work.steps, 6);
        let [Line::Note(a), Line::Group(group), Line::Note(b), Line::Step(edit), Line::Step(_), Line::Step(run), Line::Step(denied)] = &work.lines[..] else {
            panic!("{:?}", work.lines)
        };
        assert_eq!((a.as_str(), b.as_str(), group.len()), ("Start", "Fixing", 2));
        assert_eq!((edit.verb, edit.stat.as_str()), ("Edited", "+1 −1"));
        assert_eq!(edit.detail, Detail::Diff(vec![('@', "@@ -1 +1 @@".into()), ('-', "old".into()), ('+', "new".into())]));
        assert_eq!((run.verb, run.stat.as_str(), run.state), ("Ran", "exit 1  ·  1 min 1 s", State::Failed));
        assert_eq!((denied.verb, denied.state), ("You declined", State::Declined));
    }

    #[test]
    fn files_changed_by_commands_join_the_list() {
        let command = |ok: bool, files: Value| serde_json::json!({"name":"run_command","ok":ok,"status":if ok {"succeeded"} else {"cancelled"},"duration_ms":5,"inputs":{"command":"x"},
            "output":serde_json::json!({"exit_code":0,"output":"","files":files,"more_files":2}).to_string()});
        let file = |name: &str, state: &str, kept: bool| serde_json::json!({"path":format!("C:\\p\\{name}"),"state":state,"added":2,"removed":1,"kept":kept});
        let turn = turn(
            serde_json::json!([
                {"name":"write_file","ok":true,"status":"succeeded","duration_ms":5,"output":"{\"path\":\"C:\\\\p\\\\a.py\",\"added\":1,\"removed\":0,\"created\":true}"},
                command(true, serde_json::json!([file("A.py", "changed", true), file("temp.txt", "created", true), file("b.py", "deleted", true), file("big.bin", "changed", false)])),
                command(false, serde_json::json!([file("temp.txt", "deleted", true), file("b.py", "created", true)])),
            ]),
            serde_json::json!([]),
        );
        let work = Work::of(&turn);
        let shown: Vec<_> = work.files.iter().map(|f| (f.path.as_str(), f.added, f.created, f.deleted, f.kept)).collect();
        assert_eq!(shown, [("C:\\p\\a.py", 3, true, false, true), ("C:\\p\\b.py", 4, false, false, true), ("C:\\p\\big.bin", 2, false, false, false)]);
        assert_eq!(work.more_files, 4);
    }

    #[test]
    fn an_announced_exit_code_is_a_success() {
        let turn = turn(
            serde_json::json!([
                {"name":"run_command","ok":true,"status":"succeeded","duration_ms":100,"inputs":{"command":"app check"},"output":"{\"exit_code\":2,\"expected\":true,\"output\":\"\",\"timed_out\":false}"},
            ]),
            serde_json::json!([]),
        );
        let work = Work::of(&turn);
        let Some(Line::Step(run)) = work.lines.last() else { panic!("{:?}", work.lines) };
        assert_eq!((run.state, run.stat.as_str()), (State::Done, "exit 2, as expected"));
    }

    #[test]
    fn commands_say_what_they_are() {
        assert_eq!(headline("pytest -q"), "pytest -q");
        assert_eq!(headline("cd app\npytest"), "cd app  (+1 line)");
        assert_eq!(headline("@'\nimport sys\nprint(1)\n'@ | python -"), "python -  ·  2-line script");
        assert_eq!(headline("$code = @\"\nprint(1)\n\"@\n$code | python -"), "$code | python -  ·  1-line script");
        assert_eq!(headline("@'\nx"), "1-line script");
        let turn = turn(
            serde_json::json!([{"name":"run_command","ok":true,"status":"succeeded","duration_ms":100,"inputs":{"command":"@'\nprint(1)\n'@ | python -"},"output":"{\"exit_code\":0,\"output\":\"\",\"errors\":\"Ran 2 tests\"}"}]),
            serde_json::json!([]),
        );
        let work = Work::of(&turn);
        let Some(Line::Step(run)) = work.lines.last() else { panic!("{:?}", work.lines) };
        assert_eq!((run.stat.as_str(), run.script.as_deref()), ("exit 0", Some("@'\nprint(1)\n'@ | python -")));
        assert_eq!(run.errors.as_deref(), Some("Ran 2 tests"));
    }

    #[test]
    fn paths_and_numbers_stay_short() {
        assert_eq!(short("C:\\Work\\app\\a.py", Some("c:\\work\\app")), "a.py");
        assert_eq!(short("C:\\Work\\apple\\a.py", Some("C:\\Work\\app")), "C:\\Work\\apple\\a.py");
        assert_eq!(short("C:\\x", Some("C:\\")), "x");
        assert_eq!(short("é", Some("C:\\ab")), "é");
        assert_eq!((thousands(940.), thousands(4210.), thousands(44_900.)), ("940".into(), "4.2k".into(), "45k".into()));
    }

    #[test]
    fn programs_in_the_background_are_named_as_such() {
        let run = |name: &str, inputs: Value, output: Value| serde_json::json!({"name":name,"ok":true,"status":"succeeded","duration_ms":2500,"inputs":inputs,"output":output.to_string()});
        let work = Work::of(&turn(serde_json::json!([
            run("run_command", serde_json::json!({"command":"npm run dev","background":true}), serde_json::json!({"program":1,"running":true,"output":"ready"})),
            run("background_program", serde_json::json!({"number":1,"action":"read"}), serde_json::json!({"program":1,"running":false,"exit_code":3,"output":""})),
            run("background_program", serde_json::json!({"number":1,"action":"stop"}), serde_json::json!({"program":1,"running":false,"exit_code":1,"output":""}))]),
            serde_json::json!([{"text":"Use port 90","tools":1,"user":true}])));
        let said = work.lines.iter().map(|line| match line { Line::Step(s) => format!("{} {} {}", s.verb, s.target, s.stat), Line::Heard(w) => w.clone(), _ => String::new() }).collect::<Vec<_>>();
        assert_eq!(said, ["Started in the background npm run dev ", "Use port 90", "Looked at the output of program 1 ended with exit 3", "Stopped program 1 "]);
    }
}
