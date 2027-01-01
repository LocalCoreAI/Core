//! Models on the internet that a person signs in to, and the first model of someone who has none.
use crate::app::{CoreApp, Message};
use iced::Task;
use serde::Deserialize;
use std::time::Duration;

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Service {
    pub id: String,
    pub name: String,
    pub base_url: String,
    /// The page where keys are made.
    pub keys: String,
    pub saved: bool,
}

impl std::fmt::Display for Service {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(&self.name)
    }
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Plan {
    pub state: String,
    pub account: String,
    pub detail: String,
    pub noticed: bool,
    pub manage: String,
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Cloud {
    pub services: Vec<Service>,
    pub chatgpt: Plan,
    /// The server on this PC that was used before.
    pub local: Option<crate::domain::Endpoint>,
}

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Offer {
    pub tag: String,
    pub name: String,
    pub size: f32,
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Starter {
    pub graphics: f32,
    pub memory: f32,
    pub offers: Vec<Offer>,
    pub active: String,
    pub done: u64,
    pub total: u64,
    pub finished: String,
    pub detail: String,
}

impl Starter {
    pub fn machine(&self) -> String {
        if self.graphics < 1. { format!("{:.0} GB of memory, no graphics card of its own", self.memory) } else { format!("{:.0} GB of graphics memory", self.graphics) }
    }

    pub fn progress(&self) -> String {
        if self.total == 0 {
            return "Starting the download…".into();
        }
        format!("{:.1} of {:.1} GB", self.done as f64 / 1e9, self.total as f64 / 1e9)
    }
}

#[derive(Debug, Clone)]
pub enum Act {
    Look,
    Came(Box<Result<Cloud, String>>),
    SignIn,
    Page(Result<String, String>),
    SignOut,
    Noticed,
    /// Which service the key field is for.
    Pick(Service),
    Address(String),
    Key(String),
    Save,
    Forget(String),
    /// Goes back to the server on this PC.
    Local,
    Starter,
    Started(Box<Result<Starter, String>>),
    Pull(String),
    StopPull,
}

#[derive(Debug, Clone, Default)]
pub struct Desk {
    pub cloud: Option<Cloud>,
    pub starter: Option<Starter>,
    pub picked: Option<Service>,
    pub address: String,
    pub key: String,
    /// Asks again while a sign-in or download runs. Only one timer at a time.
    timer: bool,
}

/// One line of the model list: a model of the service in use, or a step to another place that has models.
#[derive(Debug, Clone, PartialEq)]
pub enum Choice {
    Model(crate::domain::Model),
    Place { label: String, kind: String, url: String },
}

impl std::fmt::Display for Choice {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        match self {
            Self::Model(model) => model.fmt(f),
            Self::Place { label, .. } => f.write_str(label),
        }
    }
}

impl Choice {
    pub fn message(self) -> Message {
        match self {
            Self::Model(model) => Message::PickModel(model),
            Self::Place { kind, url, .. } => Message::UseServer(kind, url),
        }
    }
}

impl CoreApp {
    /// Where else models are: this PC while a service answers, and each service that someone signed in to.
    pub fn places(&self) -> Vec<Choice> {
        let Some(cloud) = &self.desk.cloud else {
            return Vec::new();
        };
        let mut list = Vec::new();
        if self.leaves().is_some() {
            let (kind, url) = cloud.local.as_ref().map_or(("polystrata".into(), "http://127.0.0.1:8080/v1".into()), |e| (e.kind.clone(), e.base_url.clone()));
            let name = if kind == "polystrata" {
                "Qwen 4".into()
            } else if url == "http://127.0.0.1:7343/v1" {
                self.model_file.as_ref().map_or("Model file".into(), |file| file.name().to_owned())
            } else {
                "Local models".into()
            };
            list.push(Choice::Place { label: format!("{name} · on this PC"), kind, url });
        }
        let here = |kind: &str, url: &str| self.inference.as_ref().is_some_and(|e| e.kind == kind && e.base_url == url);
        const PLAN: &str = "https://api.openai.com/v1";
        if cloud.chatgpt.state == "ready" && !here("chatgpt", PLAN) {
            list.push(Choice::Place { label: "ChatGPT plan · online".into(), kind: "chatgpt".into(), url: PLAN.into() });
        }
        for service in cloud.services.iter().filter(|s| s.saved && !here("cloud", &s.base_url)) {
            list.push(Choice::Place { label: format!("{} · online", service.name), kind: "cloud".into(), url: service.base_url.clone() });
        }
        list
    }

    /// The name of the service that gets the chats now. None for a model on this PC.
    pub fn leaves(&self) -> Option<String> {
        let here = self.inference.as_ref().filter(|e| matches!(e.kind.as_str(), "cloud" | "chatgpt"))?;
        if here.kind == "chatgpt" {
            return Some("ChatGPT plan".into());
        }
        let known = self.desk.cloud.as_ref().and_then(|c| c.services.iter().find(|s| s.base_url == here.base_url)).map(|s| s.name.clone());
        Some(known.unwrap_or_else(|| here.base_url.trim_start_matches("https://").split('/').next().unwrap_or_default().to_owned()))
    }

    pub fn cloud_step(&mut self, act: Act) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let ask = |method, path: &'static str, body: Option<serde_json::Value>| {
            let bridge = bridge.clone();
            Task::perform(async move { bridge.call(method, path, body).await.map_err(|e| e.to_string()) }, |r| Message::Cloud(Act::Came(Box::new(r))))
        };
        let starter = |method, body: Option<serde_json::Value>| {
            let bridge = bridge.clone();
            Task::perform(async move { bridge.call(method, "/api/starter", body).await.map_err(|e| e.to_string()) }, |r| Message::Cloud(Act::Started(Box::new(r))))
        };
        use reqwest::Method;
        match act {
            Act::Look => {
                self.desk.timer = false;
                return ask(Method::GET, "/api/cloud", None);
            }
            Act::SignIn => {
                let bridge = bridge.clone();
                return Task::perform(
                    async move {
                        let found: serde_json::Value = bridge.call(Method::POST, "/api/cloud/chatgpt", None).await.map_err(|e| e.to_string())?;
                        Ok(found["url"].as_str().unwrap_or_default().to_owned())
                    },
                    |r| Message::Cloud(Act::Page(r)),
                );
            }
            // Only the sign-in page of OpenAI may open from here.
            Act::Page(Ok(url)) if url.starts_with("https://auth.openai.com/") => {
                let open = self.update(Message::OpenLink(url));
                return Task::batch([open, ask(Method::GET, "/api/cloud", None)]);
            }
            Act::Page(Ok(_)) => self.error = Some("The sign-in page has an unexpected address.".into()),
            Act::Page(Err(error)) => self.error = Some(error),
            Act::SignOut if self.settings_editable() => return ask(Method::DELETE, "/api/cloud/chatgpt", None),
            Act::Noticed => return ask(Method::POST, "/api/cloud/chatgpt/noticed", None),
            Act::Came(result) => match *result {
                Err(error) => self.error = Some(error),
                Ok(cloud) => {
                    let waited = self.desk.cloud.as_ref().is_some_and(|c| c.chatgpt.state == "waiting");
                    let ready = cloud.chatgpt.state == "ready";
                    let waiting = cloud.chatgpt.state == "waiting";
                    self.desk.cloud = Some(cloud);
                    if waiting && !self.desk.timer {
                        self.desk.timer = true;
                        return Task::perform(tokio::time::sleep(Duration::from_millis(1200)), |()| Message::Cloud(Act::Look));
                    }
                    // Someone who just signed in wants to use it.
                    if waited && ready && self.settings_editable() {
                        return self.update(Message::UseServer("chatgpt".into(), "https://api.openai.com/v1".into()));
                    }
                }
            },
            Act::Pick(service) => {
                self.desk.key.clear();
                self.desk.address = if service.id == "custom" { "https://".into() } else { service.base_url.clone() };
                self.desk.picked = Some(service);
            }
            Act::Address(text) => self.desk.address = text,
            Act::Key(text) => self.desk.key = text,
            Act::Save if self.settings_editable() && !self.desk.key.trim().is_empty() => {
                let (url, key) = (self.desk.address.trim().trim_end_matches('/').to_owned(), std::mem::take(&mut self.desk.key));
                self.desk.picked = None;
                self.saving = true;
                let bridge = bridge.clone();
                return Task::perform(
                    async move {
                        let _: Cloud = bridge.call(Method::PUT, "/api/cloud/key", Some(serde_json::json!({"base_url": url, "key": key}))).await.map_err(|e| e.to_string())?;
                        bridge.configure("cloud".into(), url).await.map_err(|e| e.to_string())
                    },
                    Message::Configured,
                );
            }
            Act::Forget(url) if self.settings_editable() => return ask(Method::PUT, "/api/cloud/key", Some(serde_json::json!({"base_url": url, "key": ""}))),
            Act::Local if self.settings_editable() => {
                let to = self.desk.cloud.as_ref().and_then(|c| c.local.clone());
                let (kind, url) = to.map_or(("polystrata".into(), "http://127.0.0.1:8080/v1".into()), |e| (e.kind, e.base_url));
                return self.update(Message::UseServer(kind, url));
            }
            Act::Starter => {
                self.desk.timer = false;
                return starter(Method::GET, None);
            }
            Act::Pull(tag) => return starter(Method::POST, Some(serde_json::json!({ "tag": tag }))),
            Act::StopPull => return starter(Method::DELETE, None),
            Act::Started(result) => match *result {
                Err(error) => self.error = Some(error),
                Ok(state) => {
                    let running = !state.active.is_empty();
                    let came = self.desk.starter.as_ref().is_some_and(|old| !old.active.is_empty()) && !running && !state.finished.is_empty();
                    self.desk.starter = Some(state);
                    if running && !self.desk.timer {
                        self.desk.timer = true;
                        return Task::perform(tokio::time::sleep(Duration::from_millis(900)), |()| Message::Cloud(Act::Starter));
                    }
                    if came && self.modelless() && !self.busy() {
                        return self.update(Message::UseServer("openai".into(), "http://127.0.0.1:11434/v1".into()));
                    }
                }
            },
            _ => {}
        }
        Task::none()
    }
}

#[test]
fn the_first_model_is_described_for_a_beginner() {
    let mut starter = Starter { graphics: 11.9, memory: 32., ..Starter::default() };
    assert_eq!(starter.machine(), "12 GB of graphics memory");
    assert_eq!(starter.progress(), "Starting the download…");
    (starter.done, starter.total, starter.graphics) = (1_500_000_000, 8_000_000_000, 0.);
    assert_eq!((starter.progress().as_str(), starter.machine().as_str()), ("1.5 of 8.0 GB", "32 GB of memory, no graphics card of its own"));
}
