//! Connected services and plugins: what a person adds so that Core can do more.
use crate::app::{CoreApp, Message};
use iced::{Task, widget::text_editor};
use reqwest::Method;
use serde::Deserialize;
use std::{path::PathBuf, time::Duration};

#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Ask {
    Always,
    #[default]
    Changes,
    Never,
}

impl Ask {
    pub const ALL: [Self; 3] = [Self::Changes, Self::Always, Self::Never];

    fn key(self) -> &'static str {
        match self {
            Self::Always => "always",
            Self::Changes => "changes",
            Self::Never => "never",
        }
    }
}

impl std::fmt::Display for Ask {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        f.write_str(match self {
            Self::Always => "Ask every time",
            Self::Changes => "Ask before changes",
            Self::Never => "Never ask",
        })
    }
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Connector {
    pub id: String,
    pub name: String,
    pub enabled: bool,
    pub ask: Ask,
    #[serde(rename = "where")]
    pub place: String,
    pub remote: bool,
    pub state: String,
    pub detail: String,
    pub tools: Vec<String>,
}

impl Connector {
    pub fn about(&self) -> String {
        if !self.enabled {
            return format!("Off. {}", self.place);
        }
        match self.state.as_str() {
            "ready" => format!("{} tool{}: {}", self.tools.len(), if self.tools.len() == 1 { "" } else { "s" }, self.tools.iter().take(6).cloned().collect::<Vec<_>>().join(", ") + if self.tools.len() > 6 { "…" } else { "" }),
            "starting" => "Starting. The first time can take a few minutes, because it may download its files.".into(),
            "waiting" => "Finish the sign-in in your browser.".into(),
            "sign_in" if self.detail.is_empty() => "Sign in to use it.".into(),
            _ if self.detail.is_empty() => "Not started.".into(),
            _ => self.detail.clone(),
        }
    }

    fn moving(&self) -> bool {
        self.enabled && matches!(self.state.as_str(), "starting" | "waiting")
    }
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Skill {
    pub name: String,
    pub about: String,
    pub path: String,
}

#[derive(Debug, Clone, Default, PartialEq, Deserialize)]
pub struct Plugin {
    pub id: String,
    pub name: String,
    pub about: String,
    pub version: String,
    pub enabled: bool,
    pub skills: Vec<Skill>,
    pub connectors: Vec<String>,
}

impl Plugin {
    /// Skills that were written in Core live in one plugin of their own.
    pub fn own(&self) -> bool {
        self.id == "my-skills"
    }

    pub fn summary(&self) -> String {
        let mut parts = vec![];
        if !self.about.is_empty() {
            parts.push(self.about.clone());
        }
        if !self.skills.is_empty() {
            parts.push(format!("Skills: {}.", self.skills.iter().map(|s| s.name.as_str()).collect::<Vec<_>>().join(", ")));
        }
        if !self.connectors.is_empty() {
            parts.push(format!("Brings connectors: {}.", self.connectors.join(", ")));
        }
        parts.join(" ")
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct Written {
    pub name: String,
    pub about: String,
    pub text: String,
}

#[derive(Debug, Clone)]
pub enum Act {
    Load,
    Connectors(Box<Result<Vec<Connector>, String>>),
    Plugins(Box<Result<Vec<Plugin>, String>>),
    Source(String),
    Token(String),
    Add,
    Enable(String, bool),
    Ask(String, Ask),
    Retry(String),
    SignIn(String),
    Page(Result<String, String>),
    /// The first press only asks. The second one removes.
    Remove(String),
    PickFolder,
    PickFile,
    Install(Option<PathBuf>),
    Turn(String, bool),
    RemovePlugin(String),
    Bring(String),
    Compose(bool),
    Name(String),
    About(String),
    Text(text_editor::Action),
    SaveSkill,
    OpenSkill(String),
    Opened(Box<Result<Written, String>>),
    DropSkill(String),
}

#[derive(Default)]
pub struct Extras {
    pub connectors: Option<Vec<Connector>>,
    pub plugins: Vec<Plugin>,
    pub source: String,
    pub token: String,
    pub leaving: Option<String>,
    pub writing: bool,
    pub name: String,
    pub about: String,
    pub text: text_editor::Content,
    timer: bool,
}

impl CoreApp {
    pub fn extras_step(&mut self, act: Act) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let connectors = |method: Method, path: String, body: Option<serde_json::Value>| {
            let bridge = bridge.clone();
            Task::perform(async move { bridge.call(method, &path, body).await.map_err(|e| e.to_string()) }, |r| Message::Extras(Act::Connectors(Box::new(r))))
        };
        let plugins = |method: Method, path: String, body: Option<serde_json::Value>| {
            let bridge = bridge.clone();
            Task::perform(async move { bridge.call(method, &path, body).await.map_err(|e| e.to_string()) }, |r| Message::Extras(Act::Plugins(Box::new(r))))
        };
        let one = |id: &str| format!("/api/connectors/{id}");
        if !matches!(act, Act::Remove(_) | Act::RemovePlugin(_) | Act::Connectors(_) | Act::Plugins(_) | Act::Load) {
            self.extras.leaving = None;
        }
        let live = self.settings_editable();
        match act {
            Act::Load => {
                self.extras.timer = false;
                return Task::batch([connectors(Method::GET, "/api/connectors".into(), None), plugins(Method::GET, "/api/plugins".into(), None)]);
            }
            Act::Connectors(result) => {
                self.saving = false;
                match *result {
                    Err(error) => self.error = Some(error),
                    Ok(list) => {
                        let moving = list.iter().any(Connector::moving);
                        self.extras.connectors = Some(list);
                        if moving && !self.extras.timer {
                            self.extras.timer = true;
                            return Task::perform(tokio::time::sleep(Duration::from_millis(1200)), |()| Message::Extras(Act::Load));
                        }
                    }
                }
            }
            Act::Plugins(result) => {
                self.saving = false;
                match *result {
                    Err(error) => self.error = Some(error),
                    Ok(list) => self.extras.plugins = list,
                }
            }
            Act::Source(text) => self.extras.source = text,
            Act::Token(text) => self.extras.token = text,
            Act::Add if live && !self.extras.source.trim().is_empty() => {
                let body = serde_json::json!({"source": std::mem::take(&mut self.extras.source), "token": std::mem::take(&mut self.extras.token)});
                self.error = None;
                self.saving = true;
                return connectors(Method::POST, "/api/connectors".into(), Some(body));
            }
            Act::Enable(id, on) if live => return connectors(Method::PATCH, one(&id), Some(serde_json::json!({ "enabled": on }))),
            Act::Ask(id, ask) if live => return connectors(Method::PATCH, one(&id), Some(serde_json::json!({ "ask": ask.key() }))),
            Act::Retry(id) if live => return connectors(Method::POST, one(&id) + "/retry", None),
            Act::SignIn(id) if live => {
                let path = one(&id) + "/sign-in";
                return Task::perform(
                    async move {
                        let found: serde_json::Value = bridge.call(Method::POST, &path, None).await.map_err(|e| e.to_string())?;
                        Ok(found["url"].as_str().unwrap_or_default().to_owned())
                    },
                    |r| Message::Extras(Act::Page(r)),
                );
            }
            Act::Page(Ok(url)) if url.starts_with("https://") => {
                let open = self.update(Message::OpenLink(url));
                return Task::batch([open, connectors(Method::GET, "/api/connectors".into(), None)]);
            }
            Act::Page(Ok(_)) => self.error = Some("The sign-in page has an unexpected address.".into()),
            Act::Page(Err(error)) => self.error = Some(error),
            Act::Remove(id) if live => {
                if self.extras.leaving.as_ref() == Some(&id) {
                    self.extras.leaving = None;
                    return connectors(Method::DELETE, one(&id), None);
                }
                self.extras.leaving = Some(id);
            }
            Act::PickFolder if live => {
                self.saving = true;
                return Task::perform(async { tokio::task::spawn_blocking(crate::chrome::choose_folder).await.ok().flatten() }, |path| Message::Extras(Act::Install(path)));
            }
            Act::PickFile if live => {
                self.saving = true;
                return Task::perform(async { tokio::task::spawn_blocking(|| crate::chrome::choose_file(crate::chrome::PLUGINS)).await.ok().flatten() }, |path| Message::Extras(Act::Install(path)));
            }
            Act::Install(path) => {
                self.saving = false;
                if let Some(path) = path {
                    self.error = None;
                    return plugins(Method::POST, "/api/plugins".into(), Some(serde_json::json!({ "path": path.to_string_lossy() })));
                }
            }
            Act::Turn(id, on) if live => return plugins(Method::PATCH, format!("/api/plugins/{id}"), Some(serde_json::json!({ "enabled": on }))),
            Act::RemovePlugin(id) if live => {
                if self.extras.leaving.as_ref() == Some(&id) {
                    self.extras.leaving = None;
                    return plugins(Method::DELETE, format!("/api/plugins/{id}"), None);
                }
                self.extras.leaving = Some(id);
            }
            Act::Bring(id) if live => return connectors(Method::POST, format!("/api/plugins/{id}/connectors"), None),
            Act::Compose(open) => {
                self.extras.writing = open;
                self.extras.name.clear();
                self.extras.about.clear();
                self.extras.text = text_editor::Content::new();
            }
            Act::Name(text) => self.extras.name = text,
            Act::About(text) => self.extras.about = text,
            Act::Text(action) => self.extras.text.perform(action),
            Act::SaveSkill if live && self.extras.complete() => {
                let body = serde_json::json!({"name": self.extras.name.trim(), "about": self.extras.about.trim(), "text": self.extras.text.text().trim()});
                self.extras.writing = false;
                return plugins(Method::PUT, "/api/skills".into(), Some(body));
            }
            Act::OpenSkill(path) => {
                return Task::perform(async move { bridge.call(Method::GET, &format!("/api/skills/my-skills?path={path}"), None).await.map_err(|e| e.to_string()) }, |r| {
                    Message::Extras(Act::Opened(Box::new(r)))
                });
            }
            Act::Opened(result) => match *result {
                Err(error) => self.error = Some(error),
                Ok(skill) => {
                    (self.extras.name, self.extras.about, self.extras.text, self.extras.writing) = (skill.name, skill.about, text_editor::Content::with_text(&skill.text), true);
                }
            },
            Act::DropSkill(path) if live => return plugins(Method::DELETE, format!("/api/plugins/my-skills?skill={path}"), None),
            _ => {}
        }
        Task::none()
    }
}

impl Extras {
    pub fn complete(&self) -> bool {
        !self.name.trim().is_empty() && !self.about.trim().is_empty() && !self.text.text().trim().is_empty()
    }
}

#[test]
fn connectors_say_what_is_going_on() {
    let mut item: Connector = serde_json::from_value(serde_json::json!({"id":"a","name":"A","enabled":true,"ask":"changes","where":"npx a","remote":false,"state":"ready","detail":"","tools":["x"],"plugin":null})).unwrap();
    assert_eq!(item.about(), "1 tool: x");
    item.state = "failed".into();
    item.detail = "The program ended.".into();
    assert_eq!(item.about(), "The program ended.");
    item.enabled = false;
    assert_eq!(item.about(), "Off. npx a");
    assert!(!item.moving());
}
