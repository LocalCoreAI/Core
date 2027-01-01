//! Core as its own place: separate chats, a folder to work in, and what it may do there.
use std::{
    collections::HashSet,
    path::{Path, PathBuf},
    time::Instant,
};

use iced::Task;
use uuid::Uuid;

use crate::{
    app::{CoreApp, Message, focus_box},
    bridge::NewChat,
    domain::{Access, Compacted, Conversation, Project, Space, Undone},
};

/// Names the unsent draft of a new Core chat, so that it never mixes with one in Thread.
const DRAFT: Uuid = Uuid::from_u128(0xC0DE);

#[derive(Debug, Clone)]
pub enum Act {
    Go(Space),
    Folders,
    PickFolder,
    Folder(Option<PathBuf>),
    Recent(String),
    Access(Access),
    Changed(Result<Conversation, String>),
    Compact,
    Compacted(Uuid, Result<Compacted, String>),
    Budget(Budget),
    Always(Uuid, Uuid),
    Undo(Uuid),
    Undone(Uuid, Result<Undone, String>),
    /// Open or close the detail of one step.
    Step(Uuid, usize),
    /// Open or close the steps of a finished reply.
    Work(Uuid),
    Show(String),
}

/// How large a Core chat may grow before it is tidied up.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub struct Budget(pub Option<u32>);

impl std::fmt::Display for Budget {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self.0 {
            None => f.write_str("Automatic"),
            Some(n) => write!(f, "{}K tokens", n / 1024),
        }
    }
}

impl Budget {
    pub fn choices(window: u32) -> Vec<Self> {
        std::iter::once(Self(None))
            .chain(
                [8, 16, 24, 32, 48, 64, 96, 128, 200]
                    .into_iter()
                    .map(|k| k * 1024)
                    .filter(|n| *n < window)
                    .map(|n| Self(Some(n))),
            )
            .collect()
    }
}

#[derive(Default)]
pub struct State {
    pub space: Space,
    /// The chat that was open in the other space, and the project there.
    pub(crate) left: Option<Uuid>,
    pub(crate) project: Option<Project>,
    pub toggled: HashSet<(Uuid, usize)>,
    pub opened: HashSet<Uuid>,
    /// The list of recent folders is open.
    pub folders: bool,
    pub tidying: bool,
    /// Size after tidying up by hand, until the next reply reports its own.
    pub tidied: Option<(Uuid, f64)>,
    pub since: Option<Instant>,
}

impl CoreApp {
    pub fn in_core(&self) -> bool {
        self.core.space == Space::Core
    }

    /// Whether a chat belongs in the list on screen.
    pub fn listed(&self, chat: &Conversation) -> bool {
        chat.kind == self.core.space
            && (self.in_core() || chat.project_id == self.project.as_ref().map(|p| p.id))
    }

    fn chat(&self) -> Option<&Conversation> {
        self.selected
            .and_then(|id| self.conversations.iter().find(|chat| chat.id == id))
    }

    pub fn folder(&self) -> Option<&str> {
        match self.chat() {
            Some(chat) => chat.folder.as_deref(),
            None => self.preferences.core_folder.as_deref(),
        }
    }

    pub fn access(&self) -> Access {
        self.chat().map_or(self.preferences.core_access, |chat| chat.access)
    }

    pub fn recent_folders(&self) -> &[String] {
        &self.preferences.core_recent
    }

    pub fn new_chat(&self) -> NewChat {
        if self.in_core() {
            NewChat::Core(self.preferences.core_folder.clone(), self.preferences.core_access)
        } else {
            NewChat::Thread(self.project.as_ref().map(|p| p.id))
        }
    }

    /// Where an unsent message is kept.
    pub fn draft_slot(&self) -> Option<Uuid> {
        self.selected.or(if self.in_core() {
            Some(DRAFT)
        } else {
            self.project.as_ref().map(|p| p.id)
        })
    }

    /// Tokens in the working context and the size at which it is tidied up.
    pub fn context_size(&self) -> Option<(f64, f64)> {
        let turn = self
            .transcript
            .iter()
            .rev()
            .map(|entry| &entry.turn)
            .find(|turn| turn.metrics.contains_key("core_context_tokens"))?;
        let used = match self.core.tidied {
            Some((id, size)) if id == turn.id => size,
            _ => turn.metrics["core_context_tokens"].value,
        };
        Some((used, turn.metrics.get("core_context_budget")?.value))
    }

    /// A chat that opens decides which space is on screen.
    pub fn enter(&mut self, space: Space) {
        if self.core.space != space {
            self.core.space = space;
            self.core.left = None;
            self.preferences.space = space;
        }
        self.core.folders = false;
    }

    fn go(&mut self, space: Space) -> Task<Message> {
        if self.core.space == space || !self.can_browse() {
            return Task::none();
        }
        self.park();
        self.remember_draft();
        self.clear_search();
        let back = self.core.left.take();
        self.core.left = self.selected.take();
        std::mem::swap(&mut self.core.project, &mut self.project);
        self.core.space = space;
        self.core.folders = false;
        self.preferences.space = space;
        self.projects_open = false;
        self.project_form = false;
        self.source_panel = false;
        self.save_preferences();
        self.transcript.clear();
        self.switch_chat(None);
        self.error = None;
        match back.filter(|id| self.conversations.iter().any(|chat| chat.id == *id)) {
            Some(id) => self.load(id),
            None => focus_box(),
        }
    }

    fn change(&mut self, folder: Option<String>, access: Option<Access>) -> Task<Message> {
        if let Some(folder) = &folder {
            let recent = &mut self.preferences.core_recent;
            recent.retain(|old| !old.eq_ignore_ascii_case(folder));
            recent.insert(0, folder.clone());
            recent.truncate(8);
        }
        let Some(id) = self.selected else {
            if folder.is_some() {
                self.preferences.core_folder = folder;
            }
            if let Some(access) = access {
                self.preferences.core_access = access;
            }
            self.save_preferences();
            return focus_box();
        };
        self.save_preferences();
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        self.saving = true;
        Task::perform(
            async move {
                bridge
                    .change_core(id, folder, access)
                    .await
                    .map_err(|e| e.to_string())
            },
            |result| Message::Core(Act::Changed(result)),
        )
    }

    pub fn core_act(&mut self, act: Act) -> Task<Message> {
        match act {
            Act::Go(space) => return self.go(space),
            Act::Folders if self.settings_editable() => self.core.folders = !self.core.folders,
            Act::PickFolder if self.settings_editable() => {
                self.saving = true;
                return Task::perform(
                    async {
                        tokio::task::spawn_blocking(crate::chrome::choose_folder)
                            .await
                            .ok()
                            .flatten()
                    },
                    |path| Message::Core(Act::Folder(path)),
                );
            }
            Act::Folder(path) => {
                self.saving = false;
                if let Some(path) = path {
                    self.core.folders = false;
                    return self.change(Some(path.to_string_lossy().into_owned()), None);
                }
            }
            Act::Recent(folder) if self.settings_editable() => {
                self.core.folders = false;
                if !Path::new(&folder).is_dir() {
                    self.preferences.core_recent.retain(|old| *old != folder);
                    self.save_preferences();
                    self.flash("That folder is gone");
                    return Task::none();
                }
                return self.change(Some(folder), None);
            }
            Act::Access(access) if self.settings_editable() => return self.change(None, Some(access)),
            Act::Changed(result) => {
                self.saving = false;
                match result {
                    Ok(chat) => {
                        if let Some(row) = self.conversations.iter_mut().find(|row| row.id == chat.id) {
                            *row = chat;
                        }
                        self.clear_work();
                        return Task::batch([focus_box(), self.look_at_work()]);
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Act::Compact if self.settings_editable() && self.in_core() => {
                let (Some(bridge), Some(id)) = (self.bridge.clone(), self.selected) else {
                    return Task::none();
                };
                self.saving = true;
                self.core.tidying = true;
                return Task::perform(
                    async move { bridge.compact(id).await.map_err(|e| e.to_string()) },
                    move |result| Message::Core(Act::Compacted(id, result)),
                );
            }
            Act::Compacted(id, result) => {
                self.saving = false;
                self.core.tidying = false;
                match result {
                    Ok(done) if done.kind == "none" => self.flash("The context is already small"),
                    Ok(done) => {
                        if self.selected == Some(id)
                            && let Some((used, _)) = self.context_size()
                            && let Some(turn) = self.transcript.iter().rev().find(|e| e.turn.metrics.contains_key("core_context_tokens"))
                        {
                            // The measured size also counts the instructions and tools, which stay.
                            self.core.tidied = Some((turn.turn.id, (used - (done.before - done.after)).max(done.after)));
                        }
                        self.flash(format!(
                            "Context reduced by {} tokens",
                            crate::steps::thousands(done.before - done.after)
                        ));
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Act::Budget(budget) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.core_context = budget.0;
                    return self.save_settings(settings);
                }
            }
            Act::Always(id, key) => {
                self.review_key = None;
                if let Some(bridge) = self.bridge.clone() {
                    return Task::perform(
                        async move { bridge.approve(id, key, true, true).await.map_err(|e| e.to_string()) },
                        Message::Approved,
                    );
                }
            }
            Act::Undo(reply) if self.settings_editable() => {
                if let (Some(bridge), Some(chat)) = (self.bridge.clone(), self.selected) {
                    self.saving = true;
                    return Task::perform(
                        async move { bridge.undo(chat, reply).await.map_err(|e| e.to_string()) },
                        move |result| Message::Core(Act::Undone(reply, result)),
                    );
                }
            }
            Act::Undone(reply, result) => {
                self.saving = false;
                match result {
                    Ok(done) => {
                        if let Some(entry) = self.transcript.iter_mut().find(|e| e.turn.id == reply) {
                            entry.turn.has_changes = !done.skipped.is_empty();
                        }
                        let files = |n: usize| if n == 1 { "1 file".to_owned() } else { format!("{n} files") };
                        self.flash(match (done.restored.len(), done.skipped.len()) {
                            (n, 0) => format!("Put back {}", files(n)),
                            (0, n) => format!("{} changed since then, so nothing was undone", files(n)),
                            (n, m) => format!("Put back {}. {} changed since then and stayed", files(n), files(m)),
                        });
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Act::Step(id, step) => {
                if !self.core.toggled.remove(&(id, step)) {
                    self.core.toggled.insert((id, step));
                }
            }
            Act::Work(id) => {
                if !self.core.opened.remove(&id) {
                    self.core.opened.insert(id);
                }
            }
            Act::Show(path) => reveal(&path),
            _ => {}
        }
        Task::none()
    }
}

/// Shows a file in Explorer without opening it.
#[cfg(windows)]
fn reveal(path: &str) {
    use std::os::windows::process::CommandExt;
    if Path::new(path).is_absolute() && !path.contains('"') && Path::new(path).exists() {
        let _ = std::process::Command::new("explorer.exe")
            .raw_arg(format!("/select,\"{path}\""))
            .spawn();
    }
}
#[cfg(not(windows))]
fn reveal(path: &str) {
    let path = Path::new(path);
    if !path.is_absolute() || !path.exists() {
        return;
    }
    let mut show = if cfg!(target_os = "macos") {
        let mut open = std::process::Command::new("open");
        open.arg("-R").arg(path);
        open
    } else {
        let mut open = std::process::Command::new("xdg-open");
        open.arg(path.parent().unwrap_or(path));
        open
    };
    let _ = show.spawn();
}

#[cfg(test)]
mod tests {
    use super::*;
    use iced::widget::text_editor;

    fn chat(id: u128, kind: &str) -> Conversation {
        serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(id),"title":"Chat","kind":kind,"folder":"C:\\work"})).unwrap()
    }

    #[test]
    fn thread_and_core_keep_their_own_chats_and_drafts() {
        let mut app = crate::app::connected_for_test();
        app.conversations = vec![chat(1, "thread"), chat(2, "core")];
        app.composer = text_editor::Content::with_text("for Thread");
        let listed = |app: &CoreApp| app.conversations.iter().filter(|c| app.listed(c)).map(|c| c.id.as_u128()).collect::<Vec<_>>();
        assert_eq!(listed(&app), [1]);
        let _ = app.update(Message::Core(Act::Go(Space::Core)));
        assert!(app.in_core() && app.composer.text().trim().is_empty());
        assert_eq!(listed(&app), [2]);
        app.composer = text_editor::Content::with_text("for Core");
        let _ = app.update(Message::Core(Act::Go(Space::Thread)));
        assert_eq!(app.composer.text().trim(), "for Thread");
        let _ = app.update(Message::Core(Act::Go(Space::Core)));
        assert_eq!(app.composer.text().trim(), "for Core");
        assert!(matches!(app.new_chat(), NewChat::Core(..)));
    }

    #[test]
    fn core_does_not_start_without_a_folder() {
        let mut app = crate::app::connected_for_test();
        app.preferences.core_folder = None;
        let _ = app.update(Message::Core(Act::Go(Space::Core)));
        app.composer = text_editor::Content::with_text("Fix it");
        let _ = app.update(Message::Send);
        assert!(!app.busy() && app.core.folders && app.composer.text().contains("Fix it"));
        let _ = app.update(Message::Core(Act::Folder(Some("C:\\work".into()))));
        assert_eq!(app.folder(), Some("C:\\work"));
        assert_eq!(app.recent_folders(), ["C:\\work"]);
    }

    #[test]
    fn budgets_fit_the_window() {
        assert_eq!(Budget::choices(32768).len(), 4);
        assert_eq!(Budget::choices(32768)[1].to_string(), "8K tokens");
    }
}
