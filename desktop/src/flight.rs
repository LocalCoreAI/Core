//! Pilot in the app: a small island at the top of the screen. The user types or talks to it while it works.
use std::time::Duration;

use iced::{Subscription, Task, task, window};
use serde::Deserialize;

use crate::{
    app::{CoreApp, Message},
    assist::Phase,
    chrome,
    domain::SpeechEvent,
};

pub const TASK: &str = "pilot-task";
pub const ROW: f32 = 54.;
const STEPS: f32 = 230.;

#[derive(Debug, Clone, Default, Deserialize)]
pub struct Snapshot {
    pub version: i64,
    /// idle, starting, working, asking, done, failed or stopped.
    pub state: String,
    pub task: String,
    pub steps: Vec<Step>,
    pub answer: String,
    pub note: String,
    pub ask: Option<Ask>,
    pub app: String,
    pub fps: u32,
    pub seconds: u64,
    /// The log keeps what the user said.
    #[serde(default)]
    pub words: bool,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Step {
    pub text: String,
    /// doing, done, failed, stopped, or said for words of the user.
    pub state: String,
    pub detail: String,
}

#[derive(Debug, Clone, Deserialize, PartialEq)]
pub struct Ask {
    pub key: String,
    pub title: String,
    /// A question to answer in words, not with yes or no.
    pub answer: bool,
}

#[derive(Debug, Clone)]
pub enum Act {
    Open,
    Close,
    Write(String),
    Send,
    Stop,
    Answer(bool),
    /// Turns the microphone on, until it is turned off.
    Voice,
    Heard(u64, Result<SpeechEvent, String>),
    Silent(u64),
    /// Takes the next microphone.
    Mic,
    MicSet(Result<String, String>),
    /// Shows the steps, or puts the answer away.
    Unfold,
    /// Ask before risky steps only, or before every step.
    Every,
    /// Send a picture with every step. Slower, for windows that name nothing.
    Picture,
    /// Keep what the user says in pilot.log, or only how it went.
    Log,
    New,
    Seen(u64, Result<Snapshot, String>),
    Told(Result<Snapshot, String>),
    Grow,
    Follow,
    Placed,
}

/// How far a sentence is.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Words {
    Whole,
    /// Still being spoken, and begins like a change of mind.
    Partial,
    /// Maybe over. Pilot begins to think and does nothing yet.
    Draft,
}

pub struct Voice {
    pub phase: Phase,
    pub level: f32,
    /// What is being said right now.
    pub partial: String,
    /// When Pilot was last told that someone speaks, so that it reads the screen before the sentence is over.
    ahead: Option<std::time::Instant>,
    /// "Wait" was passed on for this sentence.
    warned: bool,
    epoch: u64,
    handle: task::Handle,
}

#[derive(Default)]
pub struct State {
    pub open: bool,
    pub draft: String,
    pub now: Snapshot,
    pub every: bool,
    pub picture: bool,
    pub error: Option<String>,
    pub voice: Option<Voice>,
    pub unfolded: bool,
    /// The microphone that listens, by its short name.
    pub mic: String,
    /// The answer was read and put away.
    pub read: bool,
    pub size: (f32, f32),
    epoch: u64,
    held: Option<std::time::Instant>,
    /// Only the newest watcher counts.
    watch: u64,
}

/// "Microphone (fifine Microphone)" is "fifine Microphone" to a person. Windows cuts long names off.
fn short_name(device: &str) -> String {
    device.split_once('(').map_or(device, |(_, inner)| inner).trim_end_matches([')', ' ', '-']).to_owned()
}

/// Lines a text takes at this width, roughly. Too many is better than cut off.
fn lines(text: &str, a_line: usize, most: usize) -> f32 {
    text.lines().map(|l| l.chars().count().div_ceil(a_line).max(1)).sum::<usize>().clamp(1, most) as f32
}

impl State {
    pub fn running(&self) -> bool {
        matches!(self.now.state.as_str(), "starting" | "working" | "asking")
    }

    pub fn written(&self) -> bool {
        !self.draft.trim().is_empty()
    }

    pub fn answer(&self) -> Option<&str> {
        let ended = !self.running() && !self.read && !self.now.answer.is_empty();
        ended.then_some(self.now.answer.as_str())
    }

    pub fn partial(&self) -> Option<&str> {
        self.voice.as_ref().map(|v| v.partial.as_str()).filter(|t| !t.is_empty())
    }

    /// The small line under the bar: a problem first, then a note of the service.
    pub fn note(&self) -> Option<&str> {
        self.error.as_deref().or((self.running() && !self.now.note.is_empty()).then_some(self.now.note.as_str()))
    }

    /// How large the island wants to be for what it has to show.
    pub fn wanted(&self) -> (f32, f32) {
        let mut below = 0.;
        if let Some(ask) = &self.now.ask {
            below += lines(&ask.title, 50, 4) * 21. + if ask.answer { 8. } else { 52. };
        } else if let Some(answer) = self.answer() {
            below += lines(answer, 54, 8) * 20. + 10.;
        }
        if let Some(note) = self.note() {
            below += lines(note, 60, 3) * 17. + 8.;
        }
        if let Some(partial) = self.partial() {
            below += lines(partial, 54, 3) * 19. + 8.;
        }
        if self.unfolded {
            below += STEPS;
        }
        let wide = below > 0. || self.running() || self.written();
        (if wide { 460. } else { 380. }, ROW + if below > 0. { below + 8. } else { 0. })
    }
}

/// Asks the service what changed. The answer comes as soon as something does.
fn look(bridge: crate::bridge::Bridge, watch: u64, since: i64, wait: bool) -> Task<Message> {
    Task::perform(
        async move {
            if wait {
                tokio::time::sleep(Duration::from_millis(1200)).await;
            }
            bridge.pilot(since).await.map_err(|e| e.to_string())
        },
        move |result| Message::Pilot(Act::Seen(watch, result)),
    )
}

fn shape(change: impl Fn(&dyn window::Window) + Send + Sync + 'static) -> Task<Message> {
    let change = std::sync::Arc::new(change);
    window::oldest().and_then(move |id| {
        let change = change.clone();
        window::run(id, move |w| change(w)).map(|_| Message::Pilot(Act::Placed))
    })
}

fn smallest(size: iced::Size) -> Task<Message> {
    window::oldest().and_then(move |id| window::set_min_size(id, Some(size)))
}

/// Words that begin a change of mind.
fn wavers(text: &str) -> bool {
    let first = text.split_whitespace().next().unwrap_or_default().trim_matches(|c: char| !c.is_alphanumeric()).to_lowercase();
    matches!(first.as_str(), "no" | "stop" | "wait" | "hold" | "hang" | "actually" | "cancel" | "not" | "don't" | "pilot")
}

impl CoreApp {
    /// While the island shows, keys and menus meant for the large window do nothing.
    pub(crate) fn grounded(&self, message: &Message) -> bool {
        self.pilot.open
            && matches!(
                message,
                Message::Create
                    | Message::Palette
                    | Message::SearchHistory
                    | Message::ToggleSidebar
                    | Message::OpenSettings
                    | Message::QuickSetup
                    | Message::EffortMenu
                    | Message::Browse
                    | Message::Dictate
                    | Message::CopyChat
                    | Message::PasteImage
                    | Message::MenuEnter
                    | Message::Restrict(_)
                    | Message::Travel(_)
                    | Message::DropText(_)
                    | Message::Dragging(_)
                    | Message::Maximize
                    | Message::Core(crate::space::Act::Go(_))
            )
    }

    pub(crate) fn island_ticks(&self) -> Subscription<Message> {
        if !self.pilot.open {
            return Subscription::none();
        }
        Subscription::batch([
            iced::time::every(Duration::from_millis(700)).map(|_| Message::Pilot(Act::Follow)),
            if self.pilot.size == self.pilot.wanted() {
                Subscription::none()
            } else {
                iced::time::every(Duration::from_millis(16)).map(|_| Message::Pilot(Act::Grow))
            },
        ])
    }

    /// Esc ends the nearest thing: the work, the microphone, then the island.
    pub(crate) fn step_back(&mut self) -> Task<Message> {
        self.fly(if self.pilot.running() {
            Act::Stop
        } else if self.pilot.voice.is_some() {
            Act::Voice
        } else {
            Act::Close
        })
    }

    fn told(&self, work: impl Future<Output = Result<Snapshot, crate::bridge::Error>> + Send + 'static) -> Task<Message> {
        Task::perform(async move { work.await.map_err(|e| e.to_string()) }, |r| Message::Pilot(Act::Told(r)))
    }

    /// Passes words on: a new task, a change to the one that runs, or an answer.
    fn say(&mut self, text: String, voice: bool, how: Words) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else { return Task::none() };
        self.pilot.error = None;
        let (every, picture) = (self.pilot.every, self.pilot.picture);
        let send = self.told(async move { bridge.pilot_say(&text, voice, how, every, picture).await });
        if how == Words::Partial {
            return send;
        }
        // Pilot does not see the island in its pictures, and may bring other windows to the front.
        chrome::let_others_front();
        Task::batch([shape(|w| chrome::unseen(w, true)), send])
    }

    fn hush(&mut self) {
        if let Some(voice) = self.pilot.voice.take() {
            // Closing the stream makes the service stop the microphone.
            voice.handle.abort();
        }
    }

    fn sized(&self) -> Task<Message> {
        let size = self.pilot.size;
        shape(move |w| chrome::island(w, Some(size)))
    }

    pub(crate) fn fly(&mut self, act: Act) -> Task<Message> {
        match act {
            Act::Placed => Task::none(),
            Act::Open => {
                if self.pilot.open {
                    return Task::none();
                }
                // One microphone, one listener.
                self.stop_voice();
                self.pilot.open = true;
                self.pilot.error = None;
                self.pilot.now.version = -1;
                self.pilot.watch += 1;
                self.pilot.size = self.pilot.wanted();
                let watch = self.pilot.watch;
                let task = self.bridge.clone().map_or_else(Task::none, |b| look(b, watch, -1, false));
                // A new smallest size also changes the window. So its place is noted before, and set again after.
                Task::batch([self.sized().chain(smallest(iced::Size::new(200., 40.))).chain(self.sized()), iced::widget::operation::focus(TASK), task])
            }
            Act::Close => {
                self.pilot.open = false;
                self.pilot.unfolded = false;
                self.pilot.watch += 1;
                self.hush();
                let stop = if self.pilot.running() { self.fly(Act::Stop) } else { Task::none() };
                Task::batch([
                    stop,
                    smallest(iced::Size::new(520., 500.)).chain(shape(|w| {
                        chrome::unseen(w, false);
                        chrome::island(w, None);
                    })),
                ])
            }
            Act::Grow => {
                let (want, now) = (self.pilot.wanted(), self.pilot.size);
                let near = |a: f32, b: f32| if self.reduced() || (a - b).abs() < 2. { b } else { a + (b - a) * 0.34 };
                self.pilot.size = (near(now.0, want.0), near(now.1, want.1));
                self.sized()
            }
            Act::Follow => {
                let size = self.pilot.size;
                shape(move |w| chrome::follow(w, size))
            }
            Act::Write(text) => {
                self.pilot.draft = text;
                // While the user types here, no window may take the keys away.
                let due = self.pilot.held.is_none_or(|at| at.elapsed() > Duration::from_millis(700));
                if let Some(bridge) = self.bridge.clone().filter(|_| due && self.pilot.running()) {
                    self.pilot.held = Some(std::time::Instant::now());
                    return Task::perform(async move { bridge.pilot_hold().await }, |_| Message::Pilot(Act::Placed));
                }
                Task::none()
            }
            Act::Send => {
                if !self.pilot.written() {
                    return Task::none();
                }
                self.pilot.held = None;
                let text = std::mem::take(&mut self.pilot.draft).trim().to_owned();
                self.say(text, false, Words::Whole)
            }
            Act::Stop => self.bridge.clone().map_or_else(Task::none, |bridge| self.told(async move { bridge.pilot_stop().await })),
            Act::Answer(allow) => {
                let (Some(bridge), Some(ask)) = (self.bridge.clone(), self.pilot.now.ask.take()) else {
                    return Task::none();
                };
                chrome::let_others_front();
                self.told(async move { bridge.pilot_reply(&ask.key, allow).await })
            }
            Act::Voice => {
                if self.pilot.voice.is_some() {
                    self.hush();
                    return Task::none();
                }
                let Some(bridge) = self.bridge.clone() else { return Task::none() };
                self.pilot.error = None;
                self.pilot.epoch += 1;
                let epoch = self.pilot.epoch;
                let (task, handle) = Task::run(bridge.dictate(true), move |event| Message::Pilot(Act::Heard(epoch, event.map_err(|e| e.to_string()))))
                    .chain(Task::done(Message::Pilot(Act::Silent(epoch))))
                    .abortable();
                self.pilot.voice = Some(Voice { phase: Phase::Loading, level: 0., partial: String::new(), warned: false, ahead: None, epoch, handle });
                task
            }
            Act::Silent(epoch) => {
                if self.pilot.voice.as_ref().is_some_and(|v| v.epoch == epoch) {
                    self.pilot.voice = None;
                }
                Task::none()
            }
            Act::Mic => {
                let Some(bridge) = self.bridge.clone() else { return Task::none() };
                Task::perform(
                    async move {
                        let mut settings = bridge.speech_settings().await.map_err(|e| e.to_string())?;
                        // After the last one comes automatic again.
                        let next = settings.devices.iter().position(|d| *d == settings.device).map_or(0, |at| at + 1);
                        settings.device = settings.devices.get(next).cloned().unwrap_or_default();
                        bridge.save_speech(&settings).await.map_err(|e| e.to_string())?;
                        Ok(settings.device)
                    },
                    |result| Message::Pilot(Act::MicSet(result)),
                )
            }
            Act::MicSet(Err(error)) => {
                self.pilot.error = Some(error);
                Task::none()
            }
            Act::MicSet(Ok(device)) => {
                self.pilot.mic = if device.is_empty() { "automatic".into() } else { short_name(&device) };
                self.pilot.error = None;
                if self.pilot.voice.is_none() {
                    return Task::none();
                }
                // The old one has to let go first.
                self.hush();
                Task::perform(tokio::time::sleep(Duration::from_millis(500)), |()| Message::Pilot(Act::Voice))
            }
            Act::Heard(epoch, event) => self.overheard(epoch, event),
            Act::Unfold => {
                if self.pilot.answer().is_some() {
                    self.pilot.read = true;
                } else {
                    self.pilot.unfolded = !self.pilot.unfolded;
                }
                Task::none()
            }
            Act::Every => {
                self.pilot.every = !self.pilot.every;
                Task::none()
            }
            Act::Picture => {
                self.pilot.picture = !self.pilot.picture;
                Task::none()
            }
            Act::Log => {
                let on = !self.pilot.now.words;
                self.bridge.clone().map_or_else(Task::none, |bridge| self.told(async move { bridge.pilot_words(on).await }))
            }
            Act::New => {
                self.pilot.error = None;
                self.pilot.unfolded = false;
                self.bridge.clone().filter(|_| !self.pilot.running()).map_or_else(Task::none, |bridge| self.told(async move { bridge.pilot_forget().await }))
            }
            Act::Told(Ok(now)) => self.take(now),
            Act::Told(Err(error)) => {
                self.pilot.error = Some(error);
                if self.pilot.running() { Task::none() } else { shape(|w| chrome::unseen(w, false)) }
            }
            Act::Seen(watch, _) if watch != self.pilot.watch || !self.pilot.open => Task::none(),
            Act::Seen(watch, result) => {
                let failed = result.is_err();
                if failed {
                    // A service that starts anew counts from the beginning.
                    self.pilot.now.version = -1;
                }
                let shown = result.map_or_else(|_| Task::none(), |now| self.take(now));
                let since = if failed { -1 } else { self.pilot.now.version };
                let next = self.bridge.clone().map_or_else(Task::none, |b| look(b, watch, since, failed));
                Task::batch([shown, next])
            }
        }
    }

    fn overheard(&mut self, epoch: u64, event: Result<SpeechEvent, String>) -> Task<Message> {
        let running = self.pilot.running();
        let Some(voice) = self.pilot.voice.as_mut().filter(|v| v.epoch == epoch) else { return Task::none() };
        match event.unwrap_or_else(|text| SpeechEvent::Error { text }) {
            SpeechEvent::Loading => {}
            SpeechEvent::Listening { device } => {
                voice.phase = Phase::Listening;
                self.pilot.mic = short_name(&device);
            }
            SpeechEvent::Silent { device } => {
                self.pilot.error = Some(format!("{} sends no sound. Is it muted? The arrow, then “Mic”, takes another one.", short_name(&device)));
            }
            // Quick to rise, slow to fall, so that the bars do not flicker.
            SpeechEvent::Level { value } => voice.level = value.max(voice.level * 0.6),
            SpeechEvent::Partial { text, settled } => {
                self.pilot.error = None;
                let warn = running && !voice.warned && wavers(&text);
                voice.partial.clone_from(&text);
                if warn {
                    voice.warned = true;
                    return self.say(text, true, Words::Partial);
                }
                if !running && !settled && text.split_whitespace().count() >= 2 && spoken_part(&text).is_none() && voice.ahead.is_none_or(|at| at.elapsed().as_secs() >= 6) {
                    voice.ahead = Some(std::time::Instant::now());
                    return self.say(text, true, Words::Partial);
                }
                if settled {
                    return self.say(text, true, Words::Draft);
                }
                // Pilot begins with the first part while the user still says the second.
                if let Some(part) = spoken_part(&text) {
                    return self.say(part.to_owned(), true, Words::Draft);
                }
            }
            SpeechEvent::Phrase { text } => {
                voice.partial.clear();
                voice.warned = false;
                return self.say(text, true, Words::Whole);
            }
            SpeechEvent::Finishing => voice.phase = Phase::Finishing,
            // Every phrase was passed on already.
            SpeechEvent::Final { note, .. } => {
                self.pilot.voice = None;
                self.pilot.error = Some(note).filter(|n| !n.is_empty());
            }
            SpeechEvent::Cancelled => self.pilot.voice = None,
            SpeechEvent::Error { text } => {
                self.pilot.voice = None;
                self.pilot.error = Some(if text.contains("not installed") { "Voice needs a download first: Settings, Voice.".into() } else { text });
            }
        }
        Task::none()
    }

    fn take(&mut self, now: Snapshot) -> Task<Message> {
        // Answers can overtake each other. An older one says nothing new.
        if now.version < self.pilot.now.version {
            return Task::none();
        }
        let (before, steps) = (self.pilot.running(), self.pilot.now.steps.len());
        self.pilot.now = now;
        let mut tasks = Vec::new();
        if self.pilot.running() != before {
            self.pilot.read = false;
            if before {
                tasks.push(shape(|w| chrome::unseen(w, false)));
            }
        }
        if self.pilot.now.steps.len() != steps {
            tasks.push(iced::widget::operation::snap_to_end("pilot-steps"));
        }
        Task::batch(tasks)
    }
}

/// The part of a sentence that is surely over: "Open Brave and sea" is "Open Brave". Half a name or half a wish only misleads.
fn spoken_part(text: &str) -> Option<&str> {
    let lower = text.to_ascii_lowercase();
    let end = [" and ", " then ", ". "].iter().filter_map(|word| lower.rfind(word)).max()?;
    let part = text[..end].trim_end_matches([',', ' ']).trim_end_matches(" and").trim_end_matches(',').trim();
    (part.split(' ').count() >= 2).then_some(part)
}

#[cfg(test)]
impl State {
    pub fn pretend_voice(&mut self, level: f32, partial: &str) {
        let (_, handle) = Task::<()>::none().abortable();
        self.epoch = 1;
        self.voice = Some(Voice { phase: Phase::Listening, level, partial: partial.into(), warned: false, ahead: None, epoch: 1, handle });
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn only_a_finished_part_is_passed_on_early() {
        assert_eq!(spoken_part("Go to the Chess"), None);
        assert_eq!(spoken_part("Open Brave and sea"), Some("Open Brave"));
        assert_eq!(spoken_part("Go to Brave, open a new tab, and then se"), Some("Go to Brave, open a new tab"));
        assert_eq!(spoken_part("And then"), None);
    }


    fn snapshot(version: i64, state: &str) -> Snapshot {
        Snapshot { version, state: state.into(), ..Snapshot::default() }
    }

    fn opened() -> CoreApp {
        let (mut app, _) = CoreApp::boot();
        let _ = app.update(Message::Pilot(Act::Open));
        app
    }

    #[test]
    fn the_service_and_the_app_agree_on_a_snapshot() {
        let now: Snapshot = serde_json::from_str(
            r#"{"state":"asking","task":"Save","steps":[{"text":"Click Save","state":"doing","detail":""}],"answer":"","note":"",
                "ask":{"key":"k","title":"Use Notepad?","answer":false,"voice":true},"app":"Notepad","fps":40,"seconds":0,"version":4}"#,
        )
        .unwrap();
        assert!(now.steps.len() == 1 && now.ask.unwrap().title == "Use Notepad?");
    }

    #[test]
    fn microphones_have_short_names() {
        assert_eq!(short_name("Microphone (fifine Microphone)"), "fifine Microphone");
        assert_eq!(short_name("Microphone (BlackShark V3 Pro -"), "BlackShark V3 Pro");
        assert_eq!(short_name("Desk"), "Desk");
    }

    #[test]
    fn esc_ends_the_work_then_the_microphone_then_the_island() {
        let mut app = opened();
        assert!(app.grounded(&Message::Create) && app.grounded(&Message::Palette));
        app.pilot.pretend_voice(0.2, "");
        let _ = app.update(Message::Pilot(Act::Told(Ok(snapshot(1, "working")))));
        let _ = app.update(Message::Escape);
        assert!(app.pilot.open && app.pilot.voice.is_some());
        let _ = app.update(Message::Pilot(Act::Told(Ok(snapshot(2, "stopped")))));
        let _ = app.update(Message::Escape);
        assert!(app.pilot.open && app.pilot.voice.is_none());
        let _ = app.update(Message::Escape);
        assert!(!app.pilot.open && !app.grounded(&Message::Create));
    }

    #[test]
    fn an_older_answer_changes_nothing() {
        let mut app = opened();
        let _ = app.update(Message::Pilot(Act::Told(Ok(snapshot(7, "done")))));
        let _ = app.update(Message::Pilot(Act::Told(Ok(snapshot(5, "working")))));
        assert_eq!(app.pilot.now.state, "done");
        let _ = app.update(Message::Pilot(Act::Told(Err("The model is writing a reply.".into()))));
        assert!(app.pilot.note().is_some());
    }

    #[test]
    fn the_island_grows_only_for_what_it_shows() {
        let mut app = opened();
        assert_eq!(app.pilot.wanted(), (380., ROW));
        app.pilot.now = Snapshot { answer: "Saved.".into(), ..snapshot(1, "done") };
        let answer = app.pilot.wanted();
        assert!(answer.1 > ROW && answer.1 < 110.);
        for _ in 0..40 {
            let _ = app.update(Message::Pilot(Act::Grow));
        }
        assert_eq!(app.pilot.size, answer);
        let _ = app.update(Message::Pilot(Act::Unfold));
        assert_eq!(app.pilot.wanted(), (380., ROW));
        app.pilot.pretend_voice(0.4, "Open the second one");
        assert!(app.pilot.wanted().1 > ROW);
        // Old listeners say nothing to a new one.
        let _ = app.update(Message::Pilot(Act::Heard(0, Ok(SpeechEvent::Partial { text: "other".into(), settled: false }))));
        assert_eq!(app.pilot.partial(), Some("Open the second one"));
        let _ = app.update(Message::Pilot(Act::Heard(1, Ok(SpeechEvent::Phrase { text: "Open the second one".into() }))));
        assert!(app.pilot.partial().is_none() && app.pilot.voice.is_some(), "it goes on listening");
        assert!(wavers("No, not that") && wavers("wait") && !wavers("Now open Paint"));
    }
}
