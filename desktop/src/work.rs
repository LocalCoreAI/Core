//! What surrounds a Core chat while it works: Git in its folder, programs in the background, and words for the running task.
use std::collections::HashSet;

use iced::{Task, widget::text_editor};
use serde::Deserialize;
use uuid::Uuid;

use crate::{
    app::{CoreApp, Message, focus_box},
    domain::Space,
    steps,
};

#[derive(Debug, Clone, Default, Deserialize, PartialEq, Eq)]
#[serde(default)]
pub struct File {
    pub path: String,
    pub state: String,
    pub added: u64,
    pub removed: u64,
    /// Its name says that it can hold passwords or keys.
    pub private: bool,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Git {
    pub repository: bool,
    pub branch: String,
    pub files: Vec<File>,
    pub more: u64,
    pub ahead: u64,
    pub behind: u64,
    pub branches: Vec<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Shown {
    pub path: String,
    pub diff: String,
    pub cut: bool,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Made {
    pub commit: String,
    pub title: String,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Program {
    pub number: u32,
    pub command: String,
    pub running: bool,
    pub stopped: bool,
    pub exit_code: Option<i64>,
    pub seconds: f64,
    pub output: String,
}

#[derive(Debug, Clone)]
pub enum Act {
    /// Look at the folder again.
    Refresh,
    Git(Uuid, Result<Git, String>),
    Page,
    Choose(String),
    ChooseAll,
    Show(String),
    Shown(Uuid, Result<Shown, String>),
    Words(text_editor::Action),
    Commit,
    Committed(Uuid, Result<Made, String>),
    Branch(String, bool),
    BranchName(String),
    Switched(Uuid, Result<Git, String>),
    NewBranch,
    Poll,
    Programs(Uuid, Result<Vec<Program>, String>),
    Open,
    Stop(u32),
    Said(Result<(), String>, String),
}

#[derive(Default)]
pub struct State {
    pub git: Option<Git>,
    /// The page with the changes is open.
    pub page: bool,
    /// Files that stay out of the commit. New ones are in, so nothing is forgotten without a word.
    pub left_out: HashSet<String>,
    /// Files with a private name that the user put in on purpose.
    pub put_in: HashSet<String>,
    pub shown: Option<(String, Vec<(char, String)>, bool)>,
    pub words: text_editor::Content,
    pub branch: Option<String>,
    pub working: bool,
    pub programs: Vec<Program>,
    pub open: bool,
    /// Words on their way to the running task.
    pub sending: bool,
}

impl State {
    pub fn chosen(&self, file: &File) -> bool {
        file.state != "conflict" && if file.private { self.put_in.contains(&file.path) } else { !self.left_out.contains(&file.path) }
    }

    pub fn running(&self) -> usize {
        self.programs.iter().filter(|p| p.running).count()
    }

    fn choose(&mut self, file: &File, on: bool) {
        let set = if file.private { &mut self.put_in } else { &mut self.left_out };
        if on == file.private {
            set.insert(file.path.clone());
        } else {
            set.remove(&file.path);
        }
    }
}

impl CoreApp {
    /// Whether a message can reach the task that runs on screen.
    pub fn may_add(&self) -> bool {
        self.in_core()
            && self.busy_here()
            && !self.stopping()
            && !self.desk_work.sending
            && self.pictures.is_empty()
            && self.running_reply().is_some()
            && !self.composer.text().trim().is_empty()
    }

    /// A chat that opens starts with an empty desk.
    pub fn clear_work(&mut self) {
        self.desk_work = State::default();
    }

    /// Git and the programs of the chat on screen.
    pub fn look_at_work(&self) -> Task<Message> {
        let (Some(bridge), Some(id), Space::Core) = (self.bridge.clone(), self.selected, self.core.space) else {
            return Task::none();
        };
        if self.folder().is_none() {
            return Task::none();
        }
        let other = bridge.clone();
        Task::batch([
            Task::perform(async move { bridge.git(id).await.map_err(|e| e.to_string()) }, move |r| Message::Work(Act::Git(id, r))),
            Task::perform(async move { other.programs(id).await.map_err(|e| e.to_string()) }, move |r| Message::Work(Act::Programs(id, r))),
        ])
    }

    pub fn add_words(&mut self) -> Task<Message> {
        let (Some(bridge), Some(reply)) = (self.bridge.clone(), self.running_reply()) else {
            return Task::none();
        };
        let words = self.composer.text().trim().to_owned();
        self.desk_work.sending = true;
        self.composer = text_editor::Content::new();
        self.persist_prompt();
        Task::perform(
            async move { (bridge.say(reply, &words).await.map_err(|e| e.to_string()), words) },
            |(result, words)| Message::Work(Act::Said(result, words)),
        )
    }

    pub fn work_act(&mut self, act: Act) -> Task<Message> {
        let here = self.selected;
        match act {
            Act::Refresh => return self.look_at_work(),
            Act::Git(id, result) if here == Some(id) => match result {
                Ok(git) => {
                    let paths: HashSet<_> = git.files.iter().map(|f| f.path.as_str()).collect();
                    self.desk_work.left_out.retain(|p| paths.contains(p.as_str()));
                    self.desk_work.put_in.retain(|p| paths.contains(p.as_str()));
                    if self.desk_work.shown.as_ref().is_some_and(|(p, ..)| !paths.contains(p.as_str())) {
                        self.desk_work.shown = None;
                    }
                    self.desk_work.git = Some(git);
                }
                // Without Git the chat works as before, so only the page says what is wrong.
                Err(error) => {
                    self.desk_work.git = None;
                    if self.desk_work.page {
                        self.desk_work.page = false;
                        self.error = Some(error);
                    }
                }
            },
            Act::Page => {
                self.desk_work.page = !self.desk_work.page && self.desk_work.git.as_ref().is_some_and(|g| g.repository);
                return if self.desk_work.page { self.look_at_work() } else { focus_box() };
            }
            Act::Choose(path) => {
                if let Some(file) = self.desk_work.git.as_ref().and_then(|g| g.files.iter().find(|f| f.path == path)).cloned() {
                    let on = !self.desk_work.chosen(&file);
                    self.desk_work.choose(&file, on);
                }
            }
            Act::ChooseAll => {
                let files: Vec<_> = self.desk_work.git.iter().flat_map(|g| &g.files).filter(|f| !f.private).cloned().collect();
                let on = !files.iter().all(|f| self.desk_work.chosen(f));
                files.iter().for_each(|f| self.desk_work.choose(f, on));
            }
            Act::Show(path) => {
                if self.desk_work.shown.take().is_some_and(|(p, ..)| p == path) {
                    return Task::none();
                }
                if let (Some(bridge), Some(id)) = (self.bridge.clone(), here) {
                    return Task::perform(
                        async move { bridge.git_diff(id, &path).await.map_err(|e| e.to_string()) },
                        move |r| Message::Work(Act::Shown(id, r)),
                    );
                }
            }
            Act::Shown(id, result) if here == Some(id) => match result {
                Ok(shown) => {
                    // The first lines only repeat the name of the file.
                    let body = shown.diff.find("\n@@").map_or(shown.diff.as_str(), |at| &shown.diff[at + 1..]);
                    self.desk_work.shown = Some((shown.path, steps::diff(body), shown.cut));
                }
                Err(error) => self.error = Some(error),
            },
            Act::Words(action) => self.desk_work.words.perform(action),
            Act::Commit if self.may_commit() => {
                if let (Some(bridge), Some(id), Some(git)) = (self.bridge.clone(), here, &self.desk_work.git) {
                    let paths: Vec<_> = git.files.iter().filter(|f| self.desk_work.chosen(f)).map(|f| f.path.clone()).collect();
                    let words = self.desk_work.words.text().trim().to_owned();
                    self.desk_work.working = true;
                    return Task::perform(
                        async move { bridge.git_commit(id, &words, &paths).await.map_err(|e| e.to_string()) },
                        move |r| Message::Work(Act::Committed(id, r)),
                    );
                }
            }
            Act::Committed(id, result) => {
                if here != Some(id) {
                    return Task::none();
                }
                self.desk_work.working = false;
                match result {
                    Ok(made) => {
                        self.desk_work.words = text_editor::Content::new();
                        self.desk_work.shown = None;
                        self.desk_work.put_in.clear();
                        self.flash(format!("Committed {}  ·  {}", made.commit, made.title));
                        return self.look_at_work();
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Act::BranchName(name) => self.desk_work.branch = Some(name),
            Act::NewBranch => self.desk_work.branch = if self.desk_work.branch.is_some() { None } else { Some(String::new()) },
            Act::Branch(name, new) if self.settings_editable() && !self.desk_work.working && !name.trim().is_empty() => {
                if !new && self.desk_work.git.as_ref().is_some_and(|g| g.branch == name) {
                    return Task::none();
                }
                if let (Some(bridge), Some(id)) = (self.bridge.clone(), here) {
                    self.desk_work.working = true;
                    return Task::perform(
                        async move { bridge.git_switch(id, name.trim(), new).await.map_err(|e| e.to_string()) },
                        move |r| Message::Work(Act::Switched(id, r)),
                    );
                }
            }
            Act::Switched(id, result) if here == Some(id) => {
                self.desk_work.working = false;
                match result {
                    Ok(git) => {
                        self.desk_work.branch = None;
                        self.desk_work.shown = None;
                        self.flash(format!("Now on {}", git.branch));
                        return self.work_act(Act::Git(id, Ok(git)));
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Act::Poll => {
                if let (Some(bridge), Some(id)) = (self.bridge.clone(), here) {
                    return Task::perform(async move { bridge.programs(id).await.map_err(|e| e.to_string()) }, move |r| Message::Work(Act::Programs(id, r)));
                }
            }
            Act::Programs(id, Ok(programs)) if here == Some(id) => self.desk_work.programs = programs,
            Act::Open => self.desk_work.open = !self.desk_work.open,
            Act::Stop(number) => {
                if let (Some(bridge), Some(id)) = (self.bridge.clone(), here) {
                    return Task::perform(
                        async move { bridge.stop_program(id, number).await.map_err(|e| e.to_string()) },
                        move |r| Message::Work(Act::Programs(id, r)),
                    );
                }
            }
            Act::Said(result, words) => {
                self.desk_work.sending = false;
                if let Err(error) = result {
                    // The words come back, in front of what was typed since.
                    let typed = self.composer.text();
                    self.composer = text_editor::Content::with_text(if typed.trim().is_empty() { words } else { format!("{words}\n\n{typed}") }.trim_end());
                    self.flash(error);
                }
            }
            _ => {}
        }
        Task::none()
    }

    pub fn may_commit(&self) -> bool {
        self.settings_editable()
            && !self.desk_work.working
            && !self.desk_work.words.text().trim().is_empty()
            && self.desk_work.git.as_ref().is_some_and(|g| g.files.iter().any(|f| self.desk_work.chosen(f)))
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn file(path: &str, private: bool) -> File {
        File { path: path.into(), state: "changed".into(), private, ..Default::default() }
    }

    #[test]
    fn a_commit_takes_everything_but_secrets_and_what_was_left_out() {
        let mut app = crate::app::connected_for_test();
        let id = Uuid::from_u128(9);
        app.selected = Some(id);
        let git = Git { repository: true, branch: "main".into(), files: vec![file("a.py", false), file("b.py", false), file(".env", true)], ..Default::default() };
        let chosen = |app: &CoreApp| app.desk_work.git.as_ref().unwrap().files.iter().filter(|f| app.desk_work.chosen(f)).map(|f| f.path.clone()).collect::<Vec<_>>();
        let _ = app.work_act(Act::Git(Uuid::from_u128(1), Ok(git.clone())));
        assert!(app.desk_work.git.is_none(), "an answer for another chat is ignored");
        let _ = app.work_act(Act::Git(id, Ok(git.clone())));
        assert_eq!(chosen(&app), ["a.py", "b.py"]);
        let _ = app.work_act(Act::Choose("a.py".into()));
        let _ = app.work_act(Act::Choose(".env".into()));
        assert_eq!(chosen(&app), ["b.py", ".env"]);
        assert!(!app.may_commit());
        app.desk_work.words = text_editor::Content::with_text("Fix it");
        assert!(app.may_commit());
        let _ = app.work_act(Act::ChooseAll);
        assert_eq!(chosen(&app), ["a.py", "b.py", ".env"]);
        // What is gone from the list is not remembered for later.
        let _ = app.work_act(Act::Git(id, Ok(Git { files: vec![], ..git.clone() })));
        let _ = app.work_act(Act::Git(id, Ok(git)));
        assert_eq!(chosen(&app), ["a.py", "b.py"]);
    }

    #[test]
    fn words_that_did_not_arrive_come_back() {
        let mut app = crate::app::connected_for_test();
        app.composer = text_editor::Content::with_text("typed since");
        app.desk_work.sending = true;
        let _ = app.work_act(Act::Said(Err("Core has just finished.".into()), "first".into()));
        assert_eq!(app.composer.text().trim(), "first\n\ntyped since");
        assert!(!app.desk_work.sending);
    }
}
