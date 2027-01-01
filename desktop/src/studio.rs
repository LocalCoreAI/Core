//! Pictures and videos that Core makes, and talking with Core by voice.
use crate::app::{CoreApp, Message};
use crate::assist::{Phase, Session};
use iced::Task;
use reqwest::Method;
use serde::Deserialize;
use std::{path::PathBuf, time::Duration};
use uuid::Uuid;

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Maker {
    pub id: String,
    pub name: String,
    pub kind: String,
    #[serde(default)]
    pub remote: bool,
}

impl std::fmt::Display for Maker {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.name)
    }
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Makers {
    pub makers: Vec<Maker>,
    pub image: String,
    pub video: String,
    pub workflows: Vec<String>,
}

impl Makers {
    pub fn of(&self, kind: &str) -> (Vec<Maker>, Option<Maker>) {
        let chosen = if kind == "video" { &self.video } else { &self.image };
        (self.makers.iter().filter(|m| m.kind == kind).cloned().collect(), self.makers.iter().find(|m| m.id == *chosen).cloned())
    }
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Tongue {
    pub id: String,
    pub name: String,
}

impl std::fmt::Display for Tongue {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.name)
    }
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Voice {
    pub voices: Vec<Tongue>,
    pub voice: String,
    pub rate: i32,
    pub detail: String,
}

/// What the next message asks for, instead of words.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Making {
    Image,
    Video,
}

impl Making {
    pub fn tool(self) -> &'static str {
        match self {
            Self::Image => "create_image",
            Self::Video => "create_video",
        }
    }

    pub fn label(self) -> &'static str {
        match self {
            Self::Image => "Image",
            Self::Video => "Video",
        }
    }
}

#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Talk {
    Listening,
    Answering,
}

#[derive(Default)]
pub struct Studio {
    pub makers: Option<Makers>,
    pub making: Option<Making>,
    pub voice: Option<Voice>,
    pub talk: Option<Talk>,
    /// Counts conversations, so that an answer for an ended one is ignored.
    round: u64,
    /// The person wanted to talk, but speech recognition is not there yet.
    pub wants_talk: bool,
}

#[derive(Debug, Clone)]
pub enum Act {
    Look,
    Came(Box<Result<Makers, String>>),
    Pick(Maker),
    AddWorkflow,
    Workflow(Option<PathBuf>),
    DropWorkflow(String),
    Make(Option<Making>),
    Save(Uuid),
    Play(Uuid),
    Saved(Result<String, String>),
    /// Chats from another app.
    Import,
    ImportFile(Option<PathBuf>),
    Imported(Result<serde_json::Value, String>),
    // Voice
    Voice,
    VoiceCame(Box<Result<Voice, String>>),
    Speaker(Tongue),
    Rate(i32),
    Say(String),
    Hush,
    Talk,
    EndTalk,
    /// Cuts the reply short and listens again.
    Interrupt,
    Quiet(u64, bool),
}

fn imported(found: &serde_json::Value) -> String {
    let count = |key: &str| found[key].as_u64().unwrap_or(0);
    let chats = |n: u64| format!("{n} chat{}", if n == 1 { "" } else { "s" });
    match (count("added"), count("known")) {
        (0, 0) => "There were no chats with words in that file".into(),
        (0, _) => "You already have all of these chats".into(),
        (new, 0) => format!("Added {} under Projects", chats(new)),
        (new, old) => format!("Added {} under Projects. You already had {old}.", chats(new)),
    }
}

/// Words that end a spoken conversation when they are all that was said.
pub fn farewell(text: &str) -> bool {
    let plain: String = text.to_lowercase().chars().filter(|c| c.is_alphanumeric() || *c == ' ' || *c == '\'').collect();
    matches!(plain.trim(), "stop" | "goodbye" | "good bye" | "bye" | "bye bye" | "bye core" | "stop talking" | "stop listening" | "that's all" | "that is all" | "end conversation" | "goodbye core")
}

impl CoreApp {
    pub fn studio_step(&mut self, act: Act) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let makers = |method: Method, path: String, body: Option<serde_json::Value>| {
            let bridge = bridge.clone();
            Task::perform(async move { bridge.call(method, &path, body).await.map_err(|e| e.to_string()) }, |r| Message::Studio(Act::Came(Box::new(r))))
        };
        let voice = |method: Method, body: Option<serde_json::Value>| {
            let bridge = bridge.clone();
            Task::perform(async move { bridge.call(method, "/api/voice", body).await.map_err(|e| e.to_string()) }, |r| Message::Studio(Act::VoiceCame(Box::new(r))))
        };
        let tell = |path: &'static str, body: Option<serde_json::Value>| {
            let bridge = bridge.clone();
            Task::perform(async move { bridge.call::<serde_json::Value>(Method::POST, path, body).await.map(|_| String::new()).map_err(|e| e.to_string()) }, |r| Message::Studio(Act::Saved(r)))
        };
        match act {
            Act::Look => return makers(Method::GET, "/api/create".into(), None),
            Act::Came(result) => match *result {
                Ok(found) => self.studio.makers = Some(found),
                Err(error) => self.error = Some(error),
            },
            Act::Pick(maker) => {
                let old = self.studio.makers.clone().unwrap_or_default();
                let (image, video) = if maker.kind == "video" { (old.image, maker.id) } else { (maker.id, old.video) };
                return makers(Method::PUT, "/api/create".into(), Some(serde_json::json!({"maker": image, "video": video})));
            }
            Act::AddWorkflow if self.settings_editable() => {
                return Task::perform(async { tokio::task::spawn_blocking(|| crate::chrome::choose_file(crate::chrome::WORKFLOWS)).await.ok().flatten() }, |path| Message::Studio(Act::Workflow(path)));
            }
            Act::Workflow(Some(path)) => return makers(Method::POST, "/api/create/workflows".into(), Some(serde_json::json!({ "path": path.to_string_lossy() }))),
            Act::DropWorkflow(name) => {
                let path = "/api/create/workflows?name=".to_owned() + &name.bytes().map(|b| if b.is_ascii_alphanumeric() { char::from(b).to_string() } else { format!("%{b:02X}") }).collect::<String>();
                return makers(Method::DELETE, path, None);
            }
            Act::Make(kind) => {
                self.studio.making = kind;
                return crate::app::focus_box();
            }
            Act::Save(id) => {
                return Task::perform(
                    async move {
                        let found: serde_json::Value = bridge.call(Method::POST, &format!("/api/images/{id}/save"), None).await.map_err(|e| e.to_string())?;
                        Ok(format!("Saved to {}", found["path"].as_str().unwrap_or("your pictures")))
                    },
                    |r| Message::Studio(Act::Saved(r)),
                );
            }
            Act::Play(id) => {
                return Task::perform(async move { bridge.order(&format!("/api/images/{id}/play")).await.map(|()| String::new()).map_err(|e| e.to_string()) }, |r| Message::Studio(Act::Saved(r)));
            }
            Act::Saved(Ok(text)) if !text.is_empty() => self.flash(text),
            Act::Saved(Err(error)) => self.error = Some(error),
            Act::Import if self.settings_editable() => {
                return Task::perform(async { tokio::task::spawn_blocking(|| crate::chrome::choose_file(crate::chrome::EXPORTS)).await.ok().flatten() }, |path| Message::Studio(Act::ImportFile(path)));
            }
            Act::ImportFile(Some(path)) => {
                self.flash("Reading your chats…");
                return Task::perform(
                    async move { bridge.call(Method::POST, "/api/import/app", Some(serde_json::json!({ "path": path.to_string_lossy() }))).await.map_err(|e| e.to_string()) },
                    |r| Message::Studio(Act::Imported(r)),
                );
            }
            Act::Imported(Ok(found)) => {
                self.flash(imported(&found));
                return self.connect();
            }
            Act::Imported(Err(error)) => self.error = Some(error),
            Act::Voice => return voice(Method::GET, None),
            Act::VoiceCame(result) => match *result {
                Ok(found) => self.studio.voice = Some(found),
                Err(error) => self.error = Some(error),
            },
            Act::Speaker(tongue) => {
                let rate = self.studio.voice.as_ref().map_or(1, |v| v.rate);
                return voice(Method::PUT, Some(serde_json::json!({"voice": tongue.id, "rate": rate})));
            }
            Act::Rate(rate) => {
                let id = self.studio.voice.as_ref().map(|v| v.voice.clone()).unwrap_or_default();
                return voice(Method::PUT, Some(serde_json::json!({"voice": id, "rate": rate.clamp(-5, 8)})));
            }
            Act::Say(text) => return tell("/api/voice/say", Some(serde_json::json!({ "text": text }))),
            Act::Hush => return tell("/api/voice/stop", None),
            Act::Talk if self.studio.talk.is_none() && self.can_dictate() => {
                if self.speech.status.as_ref().is_none_or(|s| s.state != "ready") {
                    self.studio.wants_talk = true;
                    self.speech.offered = true;
                    return self.dictation(crate::assist::Dictation::Check);
                }
                self.studio.round += 1;
                return self.listen();
            }
            Act::EndTalk => return self.end_talk(),
            Act::Interrupt if self.studio.talk == Some(Talk::Answering) => {
                let stop = if self.busy() { self.update(Message::Stop) } else { Task::none() };
                return Task::batch([tell("/api/voice/stop", None), stop]);
            }
            Act::Quiet(round, quiet) if round == self.studio.round && self.studio.talk == Some(Talk::Answering) => {
                if quiet && !self.busy() {
                    return if self.error.is_some() { self.end_talk() } else { self.listen() };
                }
                return self.wait_quiet();
            }
            _ => {}
        }
        Task::none()
    }

    /// Ends the conversation. What Core is writing stays, only the sound stops.
    pub fn end_talk(&mut self) -> Task<Message> {
        if self.studio.talk.take().is_none() {
            return Task::none();
        }
        self.studio.round += 1;
        self.stop_voice();
        Task::batch([self.studio_step(Act::Hush), crate::app::focus_box()])
    }

    fn listen(&mut self) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        self.studio.talk = Some(Talk::Listening);
        self.speech.offered = false;
        self.speech.epoch += 1;
        let epoch = self.speech.epoch;
        let (task, handle) = Task::run(bridge.dictate(true), move |event| Message::Dictation(crate::assist::Dictation::Event(epoch, event.map_err(|e| e.to_string())))).abortable();
        self.speech.session = Some(Session { phase: Phase::Loading, epoch, settled: String::new(), partial: String::new(), level: 0., handle });
        task
    }

    /// Something was said in a spoken conversation.
    pub fn said(&mut self, text: String) -> Task<Message> {
        // Core must not hear itself, so the microphone is off while it answers.
        self.stop_voice();
        if farewell(&text) {
            return self.end_talk();
        }
        self.studio.talk = Some(Talk::Answering);
        self.composer = iced::widget::text_editor::Content::with_text(&text);
        let send = self.update(Message::Send);
        if !self.busy() {
            self.studio.talk = None;
            self.flash("Core could not send what you said. It is in the message box.");
            return send;
        }
        Task::batch([send, self.wait_quiet()])
    }

    fn wait_quiet(&self) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let round = self.studio.round;
        let busy = self.busy();
        Task::perform(
            async move {
                tokio::time::sleep(Duration::from_millis(if busy { 300 } else { 120 })).await;
                // Without an answer the service is gone. The next check sees that.
                !busy && bridge.call::<serde_json::Value>(Method::GET, "/api/voice/quiet", None).await.is_ok_and(|v| v["quiet"] == true)
            },
            move |quiet| Message::Studio(Act::Quiet(round, quiet)),
        )
    }
}

#[test]
fn imports_are_told_plainly() {
    assert_eq!(imported(&serde_json::json!({"added": 1, "known": 0, "skipped": 4})), "Added 1 chat under Projects");
    assert_eq!(imported(&serde_json::json!({"added": 0, "known": 9})), "You already have all of these chats");
}

#[test]
fn only_a_goodbye_ends_a_conversation() {
    for text in ["Stop.", "Goodbye!", "That's all.", "bye"] {
        assert!(farewell(text), "{text}");
    }
    for text in ["Stop the server when it is idle", "What does goodbye mean?", ""] {
        assert!(!farewell(text), "{text}");
    }
}
