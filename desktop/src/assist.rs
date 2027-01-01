//! Dictation, attached files and saved memories: the state behind them and what each step does.
use std::path::PathBuf;

use iced::{Task, task, widget::text_editor};
use uuid::Uuid;

use crate::{
    app::{CoreApp, Message},
    domain::{
        FileRef, History, Memory, MemoryMode, Source, SpeechEvent, SpeechSettings, SpeechStatus,
    },
};

pub const FILE_LIMIT: u64 = 60 * 1024 * 1024;

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Phase {
    Loading,
    Listening,
    Finishing,
}

/// One dictation. Its text joins the draft only when it is complete.
#[derive(Debug)]
pub struct Session {
    pub phase: Phase,
    pub epoch: u64,
    pub settled: String,
    pub partial: String,
    pub level: f32,
    pub handle: task::Handle,
}

#[derive(Default)]
pub struct Speech {
    pub session: Option<Session>,
    pub epoch: u64,
    pub status: Option<SpeechStatus>,
    /// The person pressed the microphone before the speech model was there.
    pub offered: bool,
    pub settings: Option<SpeechSettings>,
    pub vocabulary: text_editor::Content,
    /// Terms Core spelled the person's way in the last dictation, as heard and as written.
    pub changes: Vec<(String, String)>,
}

#[cfg(test)]
impl Speech {
    pub fn begin(&mut self, epoch: u64) {
        let (_, handle) = Task::<()>::none().abortable();
        self.epoch = epoch;
        self.session = Some(Session {
            phase: Phase::Loading,
            epoch,
            settled: String::new(),
            partial: String::new(),
            level: 0.,
            handle,
        });
    }
}

#[derive(Debug, Clone)]
pub enum Dictation {
    Toggle,
    Cancel,
    Install,
    Later,
    Check,
    Remove,
    Status(Result<SpeechStatus, String>),
    Event(u64, Result<SpeechEvent, String>),
    Open,
    Settings(Result<SpeechSettings, String>),
    Device(String),
    Edit(text_editor::Action),
    Save,
}

#[derive(Default)]
pub struct Memories {
    pub rows: Vec<Memory>,
    pub loaded: bool,
    pub editing: Option<Uuid>,
    pub text: String,
    pub clearing: bool,
}

#[derive(Debug, Clone)]
pub enum Remember {
    Load,
    Loaded(Result<Vec<Memory>, String>),
    Mode(MemoryMode),
    Edit(Option<Memory>),
    Text(String),
    Save,
    Delete(Uuid),
    Clear(bool),
    Export,
    Exported(Result<String, String>),
}

/// What came of adding files: a new chat when there was none, its sources, and a reason for each file left out.
#[derive(Debug, Clone)]
pub struct Batch {
    pub opened: Option<History>,
    pub chat: Option<Uuid>,
    pub sources: Option<Vec<Source>>,
    pub added: Vec<FileRef>,
    pub errors: Vec<String>,
}

fn local_file(path: &std::path::Path) -> Result<(String, Vec<u8>), String> {
    let name = path
        .file_name()
        .and_then(|name| name.to_str())
        .unwrap_or("File")
        .to_owned();
    if path.to_string_lossy().starts_with(r"\\") {
        return Err(format!("{name}: copy it to this PC first."));
    }
    match path.symlink_metadata() {
        Ok(meta) if meta.is_file() && meta.len() <= FILE_LIMIT => std::fs::read(path)
            .map(|bytes| (name.clone(), bytes))
            .map_err(|_| format!("{name}: Core could not open it.")),
        Ok(meta) if meta.is_file() => Err(format!("{name}: the limit is 60 MB.")),
        _ => Err(format!("{name}: only files can be attached.")),
    }
}

impl CoreApp {
    pub fn listening(&self) -> bool {
        self.speech.session.is_some()
    }

    pub fn stop_voice(&mut self) {
        if let Some(session) = self.speech.session.take() {
            // Closing the stream makes the service stop the microphone.
            session.handle.abort();
        }
    }

    /// Adds text at the end of the draft, where the person can change it before sending.
    fn add_to_draft(&mut self, text: &str) {
        if text.is_empty() {
            return;
        }
        let mut draft = self.composer.text();
        if !draft.is_empty() && !draft.ends_with(char::is_whitespace) {
            draft.push(' ');
        }
        draft.push_str(text);
        self.composer = text_editor::Content::with_text(&draft);
        self.composer
            .perform(text_editor::Action::Move(text_editor::Motion::DocumentEnd));
        self.persist_prompt();
    }

    pub fn dictation(&mut self, message: Dictation) -> Task<Message> {
        let message = match message {
            Dictation::Event(epoch, event) => return self.heard(epoch, event),
            Dictation::Cancel => {
                self.stop_voice();
                self.speech.offered = false;
                return crate::app::focus_box();
            }
            other => other,
        };
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let step = |step: &'static str| {
            let bridge = bridge.clone();
            Task::perform(
                async move { bridge.speech(step).await.map_err(|e| e.to_string()) },
                |result| Message::Dictation(Dictation::Status(result)),
            )
        };
        match message {
            Dictation::Toggle => {
                if let Some(session) = &mut self.speech.session {
                    if session.phase == Phase::Listening {
                        session.phase = Phase::Finishing;
                        return Task::perform(
                            async move { bridge.speech_order("stop").await.map_err(|e| e.to_string()) },
                            |_| Message::Dictation(Dictation::Check),
                        );
                    }
                    if session.phase == Phase::Loading {
                        self.stop_voice();
                    }
                    return crate::app::focus_box();
                }
                if !self.can_dictate() {
                    return Task::none();
                }
                if self
                    .speech
                    .status
                    .as_ref()
                    .is_none_or(|status| status.state != "ready")
                {
                    self.speech.offered = true;
                    return step("check");
                }
                self.speech.offered = false;
                self.speech.epoch += 1;
                let epoch = self.speech.epoch;
                let (task, handle) = Task::run(bridge.dictate(false), move |event| {
                    Message::Dictation(Dictation::Event(epoch, event.map_err(|e| e.to_string())))
                })
                .abortable();
                self.speech.changes.clear();
                self.speech.session = Some(Session {
                    phase: Phase::Loading,
                    epoch,
                    settled: String::new(),
                    partial: String::new(),
                    level: 0.,
                    handle,
                });
                return task;
            }
            Dictation::Later => (self.speech.offered, self.studio.wants_talk) = (false, false),
            Dictation::Install => return step("install"),
            Dictation::Check => return step("check"),
            Dictation::Remove => return step("remove"),
            Dictation::Status(Ok(status)) => {
                let arrived = status.state == "ready"
                    && self
                        .speech
                        .status
                        .as_ref()
                        .is_some_and(|old| old.state == "downloading");
                let fetching = status.state == "downloading";
                let ready = status.state == "ready";
                self.speech.status = Some(status);
                if fetching {
                    return Task::perform(
                        tokio::time::sleep(std::time::Duration::from_millis(800)),
                        |()| Message::Dictation(Dictation::Check),
                    );
                }
                if arrived {
                    self.speech.offered = false;
                    self.flash("Dictation is ready. Press the microphone to start.");
                } else if ready && std::mem::take(&mut self.studio.wants_talk) {
                    self.speech.offered = false;
                    return self.studio_step(crate::studio::Act::Talk);
                } else if ready && self.speech.offered {
                    return self.dictation(Dictation::Toggle);
                }
            }
            Dictation::Status(Err(error)) | Dictation::Settings(Err(error)) => {
                self.error = Some(error)
            }
            Dictation::Event(..) | Dictation::Cancel => {}
            Dictation::Open => {
                return Task::batch([
                    step("check"),
                    Task::perform(
                        async move { bridge.speech_settings().await.map_err(|e| e.to_string()) },
                        |result| Message::Dictation(Dictation::Settings(result)),
                    ),
                ]);
            }
            Dictation::Settings(Ok(settings)) => {
                self.speech.vocabulary =
                    text_editor::Content::with_text(&settings.vocabulary.join("\n"));
                self.speech.settings = Some(settings);
            }
            Dictation::Device(name) => {
                if let Some(settings) = &mut self.speech.settings {
                    settings.device = if name == DEFAULT_DEVICE {
                        String::new()
                    } else {
                        name
                    };
                    return self.dictation(Dictation::Save);
                }
            }
            Dictation::Edit(action) => self.speech.vocabulary.perform(action),
            Dictation::Save => {
                if let Some(settings) = &mut self.speech.settings {
                    settings.vocabulary = self
                        .speech
                        .vocabulary
                        .text()
                        .lines()
                        .map(str::trim)
                        .filter(|line| !line.is_empty())
                        .map(str::to_owned)
                        .collect();
                    let settings = settings.clone();
                    return Task::perform(
                        async move {
                            bridge
                                .save_speech(&settings)
                                .await
                                .map_err(|e| e.to_string())
                        },
                        |result| match result {
                            Ok(()) => Message::Flash("Dictation settings saved"),
                            Err(error) => Message::Dictation(Dictation::Status(Err(error))),
                        },
                    );
                }
            }
        }
        Task::none()
    }

    fn heard(&mut self, epoch: u64, event: Result<SpeechEvent, String>) -> Task<Message> {
        let Some(session) = self
            .speech
            .session
            .as_mut()
            .filter(|session| session.epoch == epoch)
        else {
            return Task::none();
        };
        let event = event.unwrap_or_else(|text| SpeechEvent::Error { text });
        match event {
            SpeechEvent::Loading => {}
            SpeechEvent::Listening { .. } => session.phase = Phase::Listening,
            SpeechEvent::Silent { device } => {
                self.flash(format!("{device} sends no sound. Is it muted? Settings, Voice has the others."));
                return Task::none();
            }
            SpeechEvent::Level { value } => session.level = value,
            SpeechEvent::Partial { text, .. } => session.partial = text,
            SpeechEvent::Phrase { text } if self.studio.talk.is_some() => return self.said(text),
            SpeechEvent::Phrase { text } => {
                session.partial.clear();
                if !session.settled.is_empty() {
                    session.settled.push(' ');
                }
                session.settled.push_str(&text);
            }
            SpeechEvent::Finishing => session.phase = Phase::Finishing,
            SpeechEvent::Final {
                text,
                changes,
                note,
            } => {
                self.speech.session = None;
                if self.studio.talk.is_some() {
                    // Listening reached its longest time.
                    return self.end_talk();
                }
                if text.is_empty() {
                    self.flash("No speech was heard. Check the microphone in Settings.");
                } else if !changes.is_empty() {
                    let shown: Vec<_> = changes
                        .iter()
                        .take(3)
                        .map(|(heard, term)| format!("“{heard}” as {term}"))
                        .collect();
                    self.flash(format!("Spelled {}", shown.join(", ")));
                }
                if !note.is_empty() {
                    self.error = Some(note);
                }
                self.speech.changes = changes;
                self.add_to_draft(&text);
                return crate::app::focus_box();
            }
            SpeechEvent::Cancelled => {
                self.speech.session = None;
                return crate::app::focus_box();
            }
            SpeechEvent::Error { text } => {
                // What was already settled is kept.
                let settled = std::mem::take(&mut session.settled);
                self.speech.session = None;
                self.add_to_draft(&settled);
                let _ = self.end_talk();
                self.error = Some(text);
                return crate::app::focus_box();
            }
        }
        Task::none()
    }

    pub fn can_dictate(&self) -> bool {
        self.connected() && self.can_draft() && !self.saving && !self.switching()
    }

    /// Reads files one after another. Files dropped meanwhile wait for their turn.
    pub fn add_files(&mut self, paths: Vec<PathBuf>) -> Task<Message> {
        self.file_queue.extend(paths);
        if self.saving || self.file_queue.is_empty() {
            return Task::none();
        }
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let paths = std::mem::take(&mut self.file_queue);
        self.reading = paths
            .iter()
            .filter_map(|path| path.file_name()?.to_str().map(str::to_owned))
            .collect();
        self.source_epoch += 1;
        self.saving = true;
        let shared = self.source_panel && self.share && self.project.is_some();
        let (chat, new) = (self.selected, self.new_chat());
        Task::perform(
            async move {
                let mut batch = Batch {
                    opened: None,
                    chat,
                    sources: None,
                    added: Vec::new(),
                    errors: Vec::new(),
                };
                for path in paths {
                    let read = tokio::task::spawn_blocking(move || local_file(&path)).await;
                    let (name, bytes) = match read {
                        Ok(Ok(file)) => file,
                        Ok(Err(error)) => {
                            batch.errors.push(error);
                            continue;
                        }
                        Err(_) => continue,
                    };
                    let id = match batch.chat {
                        Some(id) => id,
                        None => match bridge.create(&new).await {
                            Ok(history) => {
                                let id = history.summary.id;
                                batch.chat = Some(id);
                                batch.opened = Some(history);
                                id
                            }
                            Err(error) => {
                                batch.errors.push(error.to_string());
                                break;
                            }
                        },
                    };
                    match bridge.add_file(id, &name, shared, bytes).await {
                        Ok(file) => batch.added.push(file),
                        Err(error) => batch.errors.push(format!("{name}: {error}")),
                    }
                }
                if let Some(id) = batch.chat {
                    batch.sources = bridge.sources(id, None, None).await.ok();
                }
                batch
            },
            Message::FilesAdded,
        )
    }

    pub fn files_added(&mut self, batch: Batch) -> Task<Message> {
        self.saving = false;
        self.reading.clear();
        if let Some(history) = batch.opened
            && self.selected.is_none()
        {
            self.preferences.draft_tests.remove(&self.draft_key());
            self.preferences.prompts.remove(&self.draft_key());
            self.selected = Some(history.summary.id);
            self.persist_prompt();
            self.conversations.insert(0, history.summary);
        }
        if self.selected == batch.chat {
            if let Some(sources) = batch.sources {
                self.sources = sources;
            }
            for file in batch.added {
                if !self.fresh_files.iter().any(|old| old.id == file.id) {
                    self.fresh_files.push(file);
                }
            }
        }
        if !batch.errors.is_empty() {
            self.error = Some(batch.errors.join("\n"));
        }
        if !self.file_queue.is_empty() {
            return self.add_files(Vec::new());
        }
        crate::app::focus_box()
    }

    pub fn remember(&mut self, message: Remember) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let loaded = |result| Message::Memories(Remember::Loaded(result));
        match message {
            Remember::Load => {
                self.memories.clearing = false;
                return Task::perform(
                    async move { bridge.memories().await.map_err(|e| e.to_string()) },
                    loaded,
                );
            }
            Remember::Loaded(Ok(rows)) => {
                self.memories.rows = rows;
                self.memories.loaded = true;
                self.memories.editing = None;
                self.memories.text.clear();
            }
            Remember::Loaded(Err(error)) | Remember::Exported(Err(error)) => {
                self.error = Some(error);
            }
            Remember::Mode(mode) => {
                if let Some(mut settings) =
                    self.settings.clone().filter(|_| self.settings_editable())
                {
                    settings.memory = mode;
                    return self.save_settings(settings);
                }
            }
            Remember::Edit(row) => {
                self.memories.editing = row.as_ref().map(|row| row.id);
                self.memories.text = row.map(|row| row.text).unwrap_or_default();
            }
            Remember::Text(text) => self.memories.text = text,
            Remember::Save if !self.memories.text.trim().is_empty() => {
                let (id, text) = (self.memories.editing, self.memories.text.trim().to_owned());
                return Task::perform(
                    async move {
                        bridge
                            .save_memory(id, &text)
                            .await
                            .map_err(|e| e.to_string())
                    },
                    loaded,
                );
            }
            Remember::Save => {}
            Remember::Delete(id) => {
                return Task::perform(
                    async move { bridge.forget(Some(id)).await.map_err(|e| e.to_string()) },
                    loaded,
                );
            }
            Remember::Clear(false) => self.memories.clearing = !self.memories.clearing,
            Remember::Clear(true) => {
                self.memories.clearing = false;
                return Task::perform(
                    async move { bridge.forget(None).await.map_err(|e| e.to_string()) },
                    loaded,
                );
            }
            Remember::Export => {
                return Task::perform(
                    async move { bridge.export_memories().await.map_err(|e| e.to_string()) },
                    |result| Message::Memories(Remember::Exported(result)),
                );
            }
            Remember::Exported(Ok(path)) => self.flash(format!("Saved to {path}")),
        }
        Task::none()
    }
}

pub const DEFAULT_DEVICE: &str = "Automatic";
