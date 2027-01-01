use std::time::Duration;

use async_stream::try_stream;
use futures_util::{Stream, StreamExt};
use reqwest::{Client, RequestBuilder, Response, StatusCode, Url};
use serde::de::DeserializeOwned;
use uuid::Uuid;

use crate::{domain::*, sse};

pub const DEFAULT_URL: &str = "http://127.0.0.1:7342";
const UI_INTERVAL: Duration = Duration::from_millis(45);

#[derive(Clone, Debug)]
pub struct Bridge {
    http: Client,
    url: Url,
}

#[derive(Debug, thiserror::Error)]
pub enum Error {
    #[error(
        "Use a loopback HTTP URL such as http://127.0.0.1:7342, without a path or credentials."
    )]
    Endpoint,
    #[error("Core lost its local connection. Your saved history remains on disk. Reconnecting…")]
    Offline,
    #[error("Core did not respond in time.")]
    Timeout,
    #[error("The connection to Core was interrupted.")]
    Transport,
    #[error("{message}")]
    Rejected { status: u16, message: String },
    #[error("Core returned an unexpected {0}.")]
    Protocol(&'static str),
    #[error("The generation stream ended before a final status arrived.")]
    Incomplete,
    #[error(transparent)]
    Stream(#[from] sse::Error),
}

/// The chat that the first message or file opens.
#[derive(Debug, Clone)]
pub enum NewChat {
    Thread(Option<Uuid>),
    Core(Option<String>, Access),
}

#[derive(Debug, Clone)]
pub struct Snapshot {
    pub history: Vec<Conversation>,
    pub projects: Vec<Project>,
    pub inference: Endpoint,
    pub settings: Settings,
    pub provider: ProviderStatus,
}

#[derive(Debug, Clone, Default)]
pub struct Delta {
    pub reasoning: String,
    pub answer: String,
}

impl Delta {
    fn pending(&self) -> bool {
        !self.reasoning.is_empty() || !self.answer.is_empty()
    }
}

#[derive(Debug, Clone)]
pub enum Change {
    Opened(History),
    Started {
        id: Uuid,
        messages: Vec<Turn>,
    },
    Delta {
        id: Uuid,
        text: Delta,
    },
    Metrics {
        id: Uuid,
        metrics: Metrics,
    },
    Tools {
        id: Uuid,
        runs: Vec<ToolRun>,
    },
    Verification {
        id: Uuid,
        report: VerificationReport,
    },
    AnswerReset {
        id: Uuid,
    },
    Progress {
        id: Uuid,
        updates: Vec<crate::domain::ProgressNote>,
    },
    Work {
        id: Uuid,
        work: crate::domain::WorkReport,
    },
    Checks {
        id: Uuid,
        checks: Vec<crate::domain::AnswerCheck>,
    },
    Finished(Box<Turn>),
}

#[derive(Default)]
struct StreamState {
    id: Option<Uuid>,
    pending: Delta,
    ended: bool,
}

impl StreamState {
    fn flush(&mut self) -> Option<Change> {
        if !self.pending.pending() {
            return None;
        }
        self.id.map(|id| Change::Delta {
            id,
            text: std::mem::take(&mut self.pending),
        })
    }

    fn event(&mut self, event: Event) -> Result<Option<Change>, Error> {
        if self.ended || self.id.is_some_and(|id| id != event.id()) {
            return Err(Error::Protocol("generation ID"));
        }
        if let Event::GenerationStarted {
            generation_id,
            messages,
        } = event
        {
            if self.id.is_some()
                || !messages.last().is_some_and(|turn| {
                    turn.id == generation_id
                        && turn.role == Role::Assistant
                        && turn.status == Status::Running
                })
            {
                return Err(Error::Protocol("initial generation event"));
            }
            self.id = Some(generation_id);
            return Ok(Some(Change::Started {
                id: generation_id,
                messages,
            }));
        }
        let Some(id) = self.id else {
            return Err(Error::Protocol("event before generation start"));
        };
        Ok(match event {
            Event::GenerationStarted { .. } => unreachable!(),
            Event::ReasoningDelta { text, .. } => {
                self.pending.reasoning.push_str(&text);
                None
            }
            Event::AnswerReset { .. } => Some(Change::AnswerReset { id }),
            Event::AnswerDelta { text, .. } => {
                self.pending.answer.push_str(&text);
                None
            }
            Event::MetricsUpdate { metrics, .. } => Some(Change::Metrics { id, metrics }),
            Event::ToolUpdate { tool_runs, .. } => Some(Change::Tools {
                id,
                runs: tool_runs,
            }),
            Event::VerificationUpdate {
                verification_report,
                ..
            } => Some(Change::Verification {
                id,
                report: verification_report,
            }),
            Event::Progress { updates, .. } => Some(Change::Progress { id, updates }),
            Event::WorkUpdate { work, .. } => Some(Change::Work { id, work }),
            Event::ChecksUpdate { checks, .. } => Some(Change::Checks { id, checks }),
            Event::GenerationFinished { message, .. }
            | Event::GenerationCancelled { message, .. }
            | Event::GenerationError { message, .. } => {
                if message.id != id
                    || message.role != Role::Assistant
                    || message.status == Status::Running
                {
                    return Err(Error::Protocol("final generation message"));
                }
                self.ended = true;
                Some(Change::Finished(message))
            }
        })
    }
}

impl Bridge {
    pub fn new(value: &str) -> Result<Self, Error> {
        let url = Url::parse(value).map_err(|_| Error::Endpoint)?;
        if url.scheme() != "http"
            || !matches!(url.host_str(), Some("127.0.0.1" | "localhost" | "[::1]"))
            || url.path() != "/"
            || !url.username().is_empty()
            || url.password().is_some()
            || url.query().is_some()
            || url.fragment().is_some()
            || url.port() == Some(0)
        {
            return Err(Error::Endpoint);
        }
        let mut headers = reqwest::header::HeaderMap::new();
        if let Ok(token) = std::env::var("CORE_SESSION") {
            if std::env::var("WORKBENCH_DESKTOP_URL").as_deref() != Ok(value) {
                return Err(Error::Endpoint);
            }
            let mut secret =
                reqwest::header::HeaderValue::from_str(&token).map_err(|_| Error::Endpoint)?;
            secret.set_sensitive(true);
            headers.insert("x-core-session", secret);
        }
        let http = Client::builder()
            .default_headers(headers)
            .connect_timeout(Duration::from_secs(3))
            .read_timeout(Duration::from_secs(180))
            .no_proxy()
            .redirect(reqwest::redirect::Policy::none())
            .build()
            .map_err(transport)?;
        Ok(Self { http, url })
    }

    fn endpoint(&self, path: &str) -> Url {
        let mut url = self.url.clone();
        let (path, query) = path
            .split_once('?')
            .map_or((path, None), |(p, q)| (p, Some(q)));
        url.set_path(path);
        url.set_query(query);
        url
    }

    pub async fn pulse(&self, retry: bool) -> Result<String, Error> {
        if retry {
            let _: serde_json::Value = self
                .json(self.http.post(self.endpoint("/api/provider/reconnect")))
                .await?;
        }
        let status: serde_json::Value = self
            .json_with_timeout(
                self.http.get(self.endpoint("/api/health")),
                Duration::from_secs(3),
            )
            .await?;
        Ok(status["engine"].as_str().unwrap_or("external").to_string())
    }

    pub async fn status(&self) -> Result<ProviderStatus, Error> {
        self.json_with_timeout(
            self.http.get(self.endpoint("/api/provider/status")),
            Duration::from_secs(6),
        )
        .await
    }

    pub async fn find(&self) -> Result<Vec<crate::domain::Found>, Error> {
        self.json_with_timeout(
            self.http.get(self.endpoint("/api/provider/find")),
            Duration::from_secs(8),
        )
        .await
    }

    /// What Core knows about its model file. Null gets llama.cpp, an object changes the choice.
    pub async fn model_file(&self, change: Option<serde_json::Value>) -> Result<crate::model_file::ModelFile, Error> {
        let request = match change {
            None => self.http.get(self.endpoint("/api/engine/file")),
            Some(serde_json::Value::Null) => self.http.post(self.endpoint("/api/engine/program")),
            Some(body) => self.http.put(self.endpoint("/api/engine/file")).json(&body),
        };
        // Changing over first closes the engine that runs now.
        self.json_with_timeout(request, Duration::from_secs(45)).await
    }

    pub async fn search_history(
        &self,
        text: String,
        project: Option<Uuid>,
    ) -> Result<std::collections::HashMap<Uuid, SearchHit>, Error> {
        self.json(
            self.http
                .post(self.endpoint("/api/history/search"))
                .json(&serde_json::json!({"text":text,"project":project,"archived":null})),
        )
        .await
    }

    pub async fn open(&self) -> Result<Snapshot, Error> {
        #[derive(serde::Deserialize)]
        struct Health {
            service: String,
        }
        let health: Health = self
            .json(self.http.get(self.endpoint("/api/health")))
            .await?;
        if health.service != "workbench" {
            return Err(Error::Protocol("service identity"));
        }
        let (history, settings, provider) = tokio::try_join!(
            self.conversations(),
            self.json(self.http.get(self.endpoint("/api/settings"))),
            self.json(self.http.get(self.endpoint("/api/provider/status"))),
        )?;
        Ok(Snapshot {
            inference: self
                .json(self.http.get(self.endpoint("/api/provider")))
                .await?,
            projects: self
                .json(self.http.get(self.endpoint("/api/projects")))
                .await?,
            history,
            settings,
            provider,
        })
    }

    pub async fn lab(&self, operation: &str, payload: serde_json::Value) -> Result<Lab, Error> {
        let url = self.endpoint("/api/lab");
        self.json(match operation {
            "stop" => self.http.post(self.endpoint("/api/lab/stop")),
            "run" => self.http.post(url).json(&payload),
            _ => self.http.get(url),
        })
        .await
    }
    pub async fn evidence(&self, id: uuid::Uuid) -> Result<String, Error> {
        self.json(
            self.http
                .get(self.endpoint(&format!("/api/lab/evidence/{id}"))),
        )
        .await
    }
    pub async fn export_lab(&self) -> Result<Export, Error> {
        self.json(self.http.post(self.endpoint("/api/lab/export")))
            .await
    }

    pub async fn configure(&self, kind: String, base_url: String) -> Result<Endpoint, Error> {
        self.json(
            self.http
                .put(self.endpoint("/api/provider"))
                .json(&serde_json::json!({"kind":kind,"base_url":base_url})),
        )
        .await
    }

    /// A request whose answer is read as the wanted type.
    pub async fn call<T: serde::de::DeserializeOwned>(&self, method: reqwest::Method, path: &str, body: Option<serde_json::Value>) -> Result<T, Error> {
        let mut request = self.http.request(method, self.endpoint(path));
        if let Some(body) = body {
            request = request.json(&body);
        }
        self.json_with_timeout(request, Duration::from_secs(45)).await
    }

    pub async fn pilot(&self, since: i64) -> Result<crate::flight::Snapshot, Error> {
        self.json_with_timeout(self.http.get(self.endpoint(&format!("/api/pilot?since={since}&opened={}&own={}", since < 0, std::process::id()))), Duration::from_secs(30)).await
    }

    pub async fn pilot_say(&self, text: &str, voice: bool, how: crate::flight::Words, every: bool, picture: bool) -> Result<crate::flight::Snapshot, Error> {
        let said = serde_json::json!({"task": text, "voice": voice, "partial": how == crate::flight::Words::Partial, "draft": how == crate::flight::Words::Draft, "mode": if every { "every" } else { "risky" }, "picture": picture, "own": [std::process::id()]});
        self.json(self.http.post(self.endpoint("/api/pilot/say")).json(&said)).await
    }

    pub async fn pilot_words(&self, on: bool) -> Result<crate::flight::Snapshot, Error> {
        self.json(self.http.post(self.endpoint("/api/pilot/words")).json(&serde_json::json!({"on": on}))).await
    }

    pub async fn pilot_hold(&self) -> Result<crate::flight::Snapshot, Error> {
        self.json(self.http.post(self.endpoint("/api/pilot/hold"))).await
    }

    pub async fn pilot_stop(&self) -> Result<crate::flight::Snapshot, Error> {
        self.json(self.http.post(self.endpoint("/api/pilot/stop"))).await
    }

    pub async fn pilot_reply(&self, key: &str, allow: bool) -> Result<crate::flight::Snapshot, Error> {
        let reply = serde_json::json!({"key": key, "allow": allow});
        self.json(self.http.post(self.endpoint("/api/pilot/reply")).json(&reply)).await
    }

    pub async fn pilot_forget(&self) -> Result<crate::flight::Snapshot, Error> {
        self.json(self.http.delete(self.endpoint("/api/pilot"))).await
    }

    pub async fn daily(&self) -> Result<Vec<crate::domain::UsageDay>, Error> {
        self.json(self.http.get(self.endpoint("/api/profile/days"))).await
    }

    pub async fn usage(&self) -> Result<Vec<crate::domain::UsageWindow>, Error> {
        self.json(self.http.get(self.endpoint("/api/profile/usage")))
            .await
    }
    pub async fn network(&self) -> Result<Vec<serde_json::Value>, Error> {
        self.json(self.http.get(self.endpoint("/api/network")))
            .await
    }

    pub async fn set_network(&self, mode: &str) -> Result<(), Error> {
        let _: serde_json::Value = self
            .json(
                self.http
                    .put(self.endpoint("/api/network"))
                    .json(&serde_json::json!({ "mode": mode })),
            )
            .await?;
        Ok(())
    }

    pub async fn archive(&self, id: Uuid, archived: bool) -> Result<Conversation, Error> {
        self.json(self.http.post(self.endpoint(&format!(
            "/api/conversations/{id}/archive?archived={archived}"
        ))))
        .await
    }
    pub async fn artifact(&self, chat: Uuid, run: Uuid) -> Result<crate::domain::Artifact, Error> {
        self.json(self.http.get(self.endpoint(&format!(
            "/api/conversations/{chat}/artifacts/{run}/inspect"
        ))))
        .await
    }

    pub async fn review_item(
        &self,
        chat: Uuid,
        run: Uuid,
        revision: String,
        index: usize,
        reviewed: bool,
    ) -> Result<Vec<usize>, Error> {
        self.json(
            self.http
                .post(self.endpoint(&format!("/api/conversations/{chat}/artifacts/{run}/review")))
                .json(&serde_json::json!({"revision":revision,"index":index,"reviewed":reviewed})),
        )
        .await
    }

    pub async fn export_artifact(&self, chat: Uuid, run: Uuid) -> Result<Export, Error> {
        self.json(
            self.http
                .post(self.endpoint(&format!("/api/conversations/{chat}/artifacts/{run}/export"))),
        )
        .await
    }

    pub async fn export_chat(&self, id: Option<Uuid>) -> Result<Export, Error> {
        let path = id.map_or_else(
            || "/api/backup".into(),
            |id| format!("/api/conversations/{id}/export"),
        );
        self.json(self.http.post(self.endpoint(&path))).await
    }
    pub async fn import_chat(&self, bundle: String) -> Result<History, Error> {
        self.json(
            self.http
                .post(self.endpoint("/api/import"))
                .header("content-type", "application/json")
                .body(bundle),
        )
        .await
    }
    pub async fn tools(&self) -> Result<Vec<AvailableTool>, Error> {
        self.json(self.http.get(self.endpoint("/api/tools"))).await
    }

    pub async fn conversations(&self) -> Result<Vec<Conversation>, Error> {
        self.json(self.http.get(self.endpoint("/api/conversations")))
            .await
    }

    pub async fn conversation(&self, id: Uuid) -> Result<History, Error> {
        self.json(
            self.http
                .get(self.endpoint(&format!("/api/conversations/{id}"))),
        )
        .await
    }

    pub async fn project(
        &self,
        id: Option<Uuid>,
        name: String,
        instructions: String,
        denied: Vec<String>,
    ) -> Result<Project, Error> {
        self.json(
            (match id {
                Some(k) => self.http.put(self.endpoint(&format!("/api/projects/{k}"))),
                None => self.http.post(self.endpoint("/api/projects")),
            })
            .json(&serde_json::json!({"name":name,"instructions":instructions,"denied":denied})),
        )
        .await
    }

    pub async fn preference(
        &self,
        id: Uuid,
        key: Uuid,
        body: String,
    ) -> Result<Vec<Source>, Error> {
        self.checked(
            self.http
                .put(self.endpoint(&format!("/api/conversations/{id}/documents/{key}")))
                .json(&serde_json::json!({"body":body})),
        )
        .await?;
        self.sources(id, None, None).await
    }

    /// Sends one file to be read. Long documents and scans take a while.
    pub async fn add_file(
        &self,
        chat: Uuid,
        name: &str,
        shared: bool,
        bytes: Vec<u8>,
    ) -> Result<FileRef, Error> {
        #[derive(serde::Deserialize)]
        struct Added {
            id: Uuid,
            name: String,
            info: Info,
        }
        #[derive(serde::Deserialize)]
        struct Info {
            #[serde(default)]
            pages: Option<u32>,
        }
        let mut url = self.endpoint(&format!("/api/conversations/{chat}/files"));
        url.query_pairs_mut()
            .append_pair("name", name)
            .append_pair("shared", if shared { "true" } else { "false" });
        let added: Added = self
            .json_with_timeout(self.http.post(url).body(bytes), Duration::from_secs(400))
            .await?;
        Ok(FileRef {
            id: added.id,
            name: added.name,
            pages: added.info.pages,
        })
    }

    pub async fn source_text(&self, chat: Uuid, id: Uuid) -> Result<String, Error> {
        #[derive(serde::Deserialize)]
        struct Whole {
            body: String,
        }
        let whole: Whole = self
            .json(self.http.get(self.endpoint(&format!(
                "/api/conversations/{chat}/documents/{id}"
            ))))
            .await?;
        Ok(whole.body)
    }

    pub async fn speech(&self, step: &str) -> Result<SpeechStatus, Error> {
        let url = self.endpoint("/api/speech");
        self.json(match step {
            "install" => self.http.post(self.endpoint("/api/speech/install")),
            "remove" => self.http.delete(url),
            _ => self.http.get(url),
        })
        .await
    }

    /// A request whose answer is empty.
    pub async fn order(&self, path: &str) -> Result<(), Error> {
        self.checked(self.http.post(self.endpoint(path))).await.map(|_| ())
    }

    pub async fn speech_order(&self, order: &str) -> Result<(), Error> {
        self.checked(
            self.http
                .post(self.endpoint(&format!("/api/speech/{order}"))),
        )
        .await
        .map(|_| ())
    }

    pub async fn speech_settings(&self) -> Result<SpeechSettings, Error> {
        self.json(self.http.get(self.endpoint("/api/speech/settings")))
            .await
    }

    pub async fn save_speech(&self, settings: &SpeechSettings) -> Result<(), Error> {
        self.checked(
            self.http
                .put(self.endpoint("/api/speech/settings"))
                .json(settings),
        )
        .await
        .map(|_| ())
    }

    /// Listens until the person stops. Dropping the stream turns the microphone off.
    /// Live, it keeps listening from phrase to phrase.
    pub fn dictate(self, live: bool) -> impl Stream<Item = Result<SpeechEvent, Error>> + Send + 'static {
        try_stream! {
            let response = self.checked(self.http.post(self.endpoint(if live { "/api/speech/record?live=true" } else { "/api/speech/record" }))).await?;
            let mut bytes = response.bytes_stream();
            let mut line = Vec::new();
            while let Some(chunk) = bytes.next().await {
                for part in chunk.map_err(transport)?.split_inclusive(|byte| *byte == b'\n') {
                    line.extend_from_slice(part);
                    if line.last() != Some(&b'\n') {
                        continue;
                    }
                    if let Some(body) = line.strip_prefix(b"data: ") {
                        // Events that this version does not know are skipped.
                        if let Ok(event) = serde_json::from_slice::<SpeechEvent>(body) {
                            yield event;
                        }
                    }
                    line.clear();
                }
            }
        }
    }

    pub async fn memories(&self) -> Result<Vec<Memory>, Error> {
        self.json(self.http.get(self.endpoint("/api/memories")))
            .await
    }

    pub async fn save_memory(&self, id: Option<Uuid>, text: &str) -> Result<Vec<Memory>, Error> {
        let body = serde_json::json!({"text": text});
        self.checked(
            match id {
                Some(id) => self.http.put(self.endpoint(&format!("/api/memories/{id}"))),
                None => self.http.post(self.endpoint("/api/memories")),
            }
            .json(&body),
        )
        .await?;
        self.memories().await
    }

    /// Deletes one memory, or all of them.
    pub async fn forget(&self, id: Option<Uuid>) -> Result<Vec<Memory>, Error> {
        let path = id.map_or_else(
            || "/api/memories".to_owned(),
            |id| format!("/api/memories/{id}"),
        );
        self.checked(self.http.delete(self.endpoint(&path))).await?;
        self.memories().await
    }

    pub async fn export_memories(&self) -> Result<String, Error> {
        #[derive(serde::Deserialize)]
        struct Saved {
            directory: String,
        }
        let saved: Saved = self
            .json(self.http.post(self.endpoint("/api/memories/export")))
            .await?;
        Ok(saved.directory)
    }

    pub async fn add_image(&self, name: &str, bytes: Vec<u8>) -> Result<ImageRef, Error> {
        let mut url = self.endpoint("/api/images");
        url.query_pairs_mut().append_pair("name", name);
        self.json(self.http.post(url).body(bytes)).await
    }

    pub async fn image(&self, id: Uuid) -> Result<Vec<u8>, Error> {
        self.checked(
            self.http
                .get(self.endpoint(&format!("/api/images/{id}")))
                .timeout(Duration::from_secs(14)),
        )
        .await?
        .bytes()
        .await
        .map(|bytes| bytes.to_vec())
        .map_err(transport)
    }

    /// Checks image support, or with "install" and "load" adds it.
    pub async fn vision(&self, step: &str) -> Result<Vision, Error> {
        let request = if step == "check" {
            self.http.get(self.endpoint("/api/vision"))
        } else {
            self.http
                .post(self.endpoint(&format!("/api/vision/{step}")))
        };
        // Loading restarts the engine once.
        let wait = if step == "load" { 550 } else { 14 };
        self.json_with_timeout(request, Duration::from_secs(wait))
            .await
    }

    pub async fn project_sources(&self, id: Uuid) -> Result<Vec<Source>, Error> {
        self.json(
            self.http
                .get(self.endpoint(&format!("/api/projects/{id}/documents"))),
        )
        .await
    }

    pub async fn sources(
        &self,
        id: Uuid,
        change: Option<(String, String, bool)>,
        remove: Option<Uuid>,
    ) -> Result<Vec<Source>, Error> {
        let path = format!("/api/conversations/{id}/documents");
        if let Some((name, body, shared)) = change {
            let kind = if name == "Saved preference" {
                "memory"
            } else {
                "file"
            };
            self.checked(
                self.http
                    .post(self.endpoint(&format!("{path}?shared={shared}")))
                    .json(&serde_json::json!({"name":name,"body":body,"kind":kind})),
            )
            .await?;
        }
        if let Some(key) = remove {
            self.checked(self.http.delete(self.endpoint(&format!("{path}/{key}"))))
                .await?;
        }
        self.json(self.http.get(self.endpoint(&path))).await
    }

    pub async fn create(&self, new: &NewChat) -> Result<History, Error> {
        let mut url = self.endpoint("/api/conversations");
        let body = match new {
            NewChat::Thread(project) => {
                if let Some(id) = project {
                    url.set_query(Some(&format!("project={id}")));
                }
                serde_json::json!({ "kind": "thread" })
            }
            NewChat::Core(folder, access) => {
                serde_json::json!({ "kind": "core", "folder": folder, "access": access })
            }
        };
        self.json(self.http.post(url).json(&body)).await
    }

    pub async fn change_core(
        &self,
        id: Uuid,
        folder: Option<String>,
        access: Option<Access>,
    ) -> Result<Conversation, Error> {
        self.json(
            self.http
                .patch(self.endpoint(&format!("/api/conversations/{id}/core")))
                .json(&serde_json::json!({ "folder": folder, "access": access })),
        )
        .await
    }

    pub async fn compact(&self, id: Uuid) -> Result<Compacted, Error> {
        self.json_with_timeout(
            self.http
                .post(self.endpoint(&format!("/api/conversations/{id}/compact"))),
            Duration::from_secs(300),
        )
        .await
    }

    /// Words for the task that runs now.
    pub async fn say(&self, reply: Uuid, words: &str) -> Result<(), Error> {
        self.checked(self.http.post(self.endpoint(&format!("/api/generations/{reply}/say"))).json(&serde_json::json!({ "content": words })).timeout(Duration::from_secs(8))).await?;
        Ok(())
    }

    pub async fn programs(&self, id: Uuid) -> Result<Vec<crate::work::Program>, Error> {
        self.json(self.http.get(self.endpoint(&format!("/api/conversations/{id}/programs")))).await
    }

    pub async fn stop_program(&self, id: Uuid, number: u32) -> Result<Vec<crate::work::Program>, Error> {
        self.json(self.http.post(self.endpoint(&format!("/api/conversations/{id}/programs/{number}/stop")))).await
    }

    pub async fn git(&self, id: Uuid) -> Result<crate::work::Git, Error> {
        self.json_with_timeout(self.http.get(self.endpoint(&format!("/api/conversations/{id}/git"))), Duration::from_secs(60)).await
    }

    pub async fn git_diff(&self, id: Uuid, path: &str) -> Result<crate::work::Shown, Error> {
        self.json_with_timeout(self.http.post(self.endpoint(&format!("/api/conversations/{id}/git/diff"))).json(&serde_json::json!({ "path": path })), Duration::from_secs(60)).await
    }

    /// Hooks of the project run with it and may take a while.
    pub async fn git_commit(&self, id: Uuid, message: &str, paths: &[String]) -> Result<crate::work::Made, Error> {
        self.json_with_timeout(
            self.http.post(self.endpoint(&format!("/api/conversations/{id}/git/commit"))).json(&serde_json::json!({ "message": message, "paths": paths })),
            Duration::from_secs(200),
        )
        .await
    }

    pub async fn git_switch(&self, id: Uuid, name: &str, new: bool) -> Result<crate::work::Git, Error> {
        self.json_with_timeout(self.http.post(self.endpoint(&format!("/api/conversations/{id}/git/switch"))).json(&serde_json::json!({ "name": name, "new": new })), Duration::from_secs(90)).await
    }

    pub async fn undo(&self, id: Uuid, reply: Uuid) -> Result<Undone, Error> {
        self.json(
            self.http
                .post(self.endpoint(&format!("/api/conversations/{id}/undo/{reply}"))),
        )
        .await
    }

    pub async fn delete(&self, id: Uuid) -> Result<(), Error> {
        self.checked(
            self.http
                .delete(self.endpoint(&format!("/api/conversations/{id}")))
                .timeout(Duration::from_secs(10)),
        )
        .await?;
        Ok(())
    }

    pub async fn update_title(&self, id: Uuid, title: &str) -> Result<Conversation, Error> {
        self.json(
            self.http
                .patch(self.endpoint(&format!("/api/conversations/{id}")))
                .json(&serde_json::json!({ "title": title })),
        )
        .await
    }

    pub async fn save_settings(&self, settings: &Settings) -> Result<Settings, Error> {
        self.json(self.http.put(self.endpoint("/api/settings")).json(settings))
            .await
    }

    pub async fn change_context(&self, context: EngineContext) -> Result<ContextChanged, Error> {
        self.json_with_timeout(
            self.http
                .put(self.endpoint("/api/provider/context"))
                .json(&serde_json::json!({ "tokens": context })),
            Duration::from_secs(550),
        )
        .await
    }

    /// `remember` also allows the same request later in this Core chat.
    pub async fn approve(
        &self,
        id: Uuid,
        key: Uuid,
        allow: bool,
        remember: bool,
    ) -> Result<(), Error> {
        let mut url = self.endpoint(&format!("/api/generations/{id}/approval/{key}"));
        url.set_query(Some(&format!("allow={allow}&remember={remember}")));
        self.checked(self.http.post(url)).await?;
        Ok(())
    }

    pub async fn cancel(&self, id: Uuid) -> Result<(), Error> {
        match self
            .checked(
                self.http
                    .post(self.endpoint(&format!("/api/generations/{id}/cancel")))
                    .timeout(Duration::from_secs(8)),
            )
            .await
        {
            Ok(_) | Err(Error::Rejected { status: 404, .. }) => Ok(()),
            Err(error) => Err(error),
        }
    }

    pub fn generate(
        self,
        conversation: Option<Uuid>,
        request: Generate,
        new: NewChat,
    ) -> impl Stream<Item = Result<Change, Error>> + Send + 'static {
        try_stream! {
            let id = if let Some(id) = conversation {
                id
            } else {
                let history = self.create(&new).await?;
                let id = history.summary.id;
                yield Change::Opened(history);
                id
            };
            let response = self.checked(
                self.http.post(self.endpoint(&format!("/api/conversations/{id}/generate")))
                    .header(reqwest::header::ACCEPT, "text/event-stream")
                    .header("x-barnum-tool-events", "2")
                    .json(&request),
            ).await?;
            let content_type = response.headers().get(reqwest::header::CONTENT_TYPE)
                .and_then(|value| value.to_str().ok()).unwrap_or_default();
            if !content_type.starts_with("text/event-stream") {
                Err(Error::Protocol("response stream"))?;
            }
            let mut bytes = response.bytes_stream();
            let mut decoder = sse::Decoder::default();
            let mut state = StreamState::default();
            let mut interval = tokio::time::interval(UI_INTERVAL);
            interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            loop {
                let next = tokio::select! {
                    biased;
                    _ = interval.tick(), if state.pending.pending() => None,
                    chunk = bytes.next() => Some(chunk),
                };
                match next {
                    None => if let Some(delta) = state.flush() { yield delta; },
                    Some(next) => {
                        let Some(chunk) = next else { break };
                        for event in decoder.push(&chunk.map_err(transport)?)? {
                            if let Some(change) = state.event(event)? {
                                if let Some(delta) = state.flush() { yield delta; }
                                yield change;
                            }
                            if state.ended { return; }
                        }
                    }
                }
            }
            if let Some(delta) = state.flush() { yield delta; }
            Err(Error::Incomplete)?;
        }
    }

    async fn json<T: DeserializeOwned>(&self, request: RequestBuilder) -> Result<T, Error> {
        self.json_with_timeout(request, Duration::from_secs(14))
            .await
    }

    async fn json_with_timeout<T: DeserializeOwned>(
        &self,
        request: RequestBuilder,
        timeout: Duration,
    ) -> Result<T, Error> {
        self.checked(request.timeout(timeout))
            .await?
            .json()
            .await
            .map_err(|error| {
                if error.is_decode() {
                    Error::Protocol("JSON response")
                } else {
                    transport(error)
                }
            })
    }

    async fn checked(&self, request: RequestBuilder) -> Result<Response, Error> {
        let response = request.send().await.map_err(transport)?;
        let status = response.status();
        if status.is_success() {
            return Ok(response);
        }
        #[derive(serde::Deserialize)]
        struct Rejection {
            detail: String,
        }
        let message = response
            .json::<Rejection>()
            .await
            .ok()
            .map(|body| body.detail)
            .filter(|detail| !detail.is_empty() && detail.len() <= 600)
            .unwrap_or_else(|| format!("The Core service returned HTTP {}.", status.as_u16()));
        Err(Error::Rejected {
            status: status.as_u16(),
            message,
        })
    }
}

fn transport(error: reqwest::Error) -> Error {
    if error.is_timeout() {
        Error::Timeout
    } else if error.is_connect() || error.status() == Some(StatusCode::SERVICE_UNAVAILABLE) {
        Error::Offline
    } else {
        Error::Transport
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    /// Needs a running service, model and installed speech recognition: set WORKBENCH_DESKTOP_URL, CORE_SESSION,
    /// CORE_LIVE_FILE, CORE_LIVE_QUESTION, CORE_LIVE_ANSWER and CORE_LIVE_DEVICE.
    #[test]
    fn live_file_memory_and_speech_round_trip() {
        let Ok(path) = std::env::var("CORE_LIVE_FILE") else {
            return;
        };
        let set = |name: &str| std::env::var(name).unwrap();
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                let bridge = Bridge::new(&set("WORKBENCH_DESKTOP_URL")).unwrap();
                let snapshot = bridge.open().await.unwrap();
                let chat = bridge.create(&NewChat::Thread(None)).await.unwrap().summary.id;
                let name = path.rsplit(['/', '\\']).next().unwrap();
                let bytes = std::fs::read(&path).unwrap();
                let file = bridge.add_file(chat, name, false, bytes).await.unwrap();
                println!("file {file:?}");
                let sources = bridge.sources(chat, None, None).await.unwrap();
                assert!(sources[0].id == file.id);
                let whole = bridge.source_text(chat, file.id).await.unwrap();
                assert_eq!(whole.chars().count(), sources[0].size);
                let request = Generate {
                    spoken: false,
                    files: vec![file.id],
                    ask_execution: true,
                    allow_execution: false,
                    include_sources: true,
                    action: GenerateAction::Send {
                        content: set("CORE_LIVE_QUESTION"),
                    },
                    images: vec![],
                    settings: snapshot.settings,
                    tools: vec![],
                    verification_tests: None,
                };
                let mut stream = Box::pin(bridge.clone().generate(Some(chat), request, NewChat::Thread(None)));
                while let Some(change) = stream.next().await {
                    if let Change::Finished(turn) = change.unwrap() {
                        println!("{}\n{:?}\n{:?}", turn.content, turn.readings, turn.checks);
                        assert!(turn.content.contains(&set("CORE_LIVE_ANSWER")));
                        assert!(!turn.readings.is_empty());
                    }
                }
                let kept = bridge.save_memory(None, "Prefers tests").await.unwrap();
                assert!(kept.iter().any(|row| row.text == "Prefers tests"));
                let id = kept[0].id;
                assert!(!bridge.forget(Some(id)).await.unwrap().iter().any(|row| row.id == id));
                assert_eq!(bridge.speech("check").await.unwrap().state, "ready");
                let mut settings = bridge.speech_settings().await.unwrap();
                settings.device = set("CORE_LIVE_DEVICE");
                assert!(settings.devices.contains(&settings.device));
                bridge.save_speech(&settings).await.unwrap();
                for order in ["stop", "cancel"] {
                    let mut events = Box::pin(bridge.clone().dictate(false));
                    let mut last = None;
                    while let Some(event) = events.next().await {
                        let event = event.unwrap();
                        if matches!(event, SpeechEvent::Listening { .. }) {
                            bridge.speech_order(order).await.unwrap();
                        }
                        last = Some(event);
                    }
                    println!("{order} {last:?}");
                    assert!(match order {
                        "stop" => matches!(last, Some(SpeechEvent::Final { .. })),
                        _ => matches!(last, Some(SpeechEvent::Cancelled)),
                    });
                }
                // Leaving in the middle turns the microphone off, so that it can start again.
                let mut events = Box::pin(bridge.clone().dictate(false));
                while !matches!(
                    events.next().await,
                    Some(Ok(SpeechEvent::Listening { .. }))
                ) {}
                drop(events);
                tokio::time::sleep(Duration::from_secs(2)).await;
                let mut again = Box::pin(bridge.clone().dictate(false));
                assert!(matches!(again.next().await, Some(Ok(SpeechEvent::Listening { .. }))));
            });
    }

    /// Needs a running service and a model with tools: set WORKBENCH_DESKTOP_URL, CORE_SESSION and CORE_LIVE_FOLDER,
    /// an empty folder. Allows every step.
    #[test]
    fn live_core_round_trip() {
        let Ok(folder) = std::env::var("CORE_LIVE_FOLDER") else {
            return;
        };
        let url = std::env::var("WORKBENCH_DESKTOP_URL").unwrap();
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                let bridge = Bridge::new(&url).unwrap();
                let snapshot = bridge.open().await.unwrap();
                assert!(snapshot.provider.models[0].capabilities.native_tools);
                let request = Generate {
                    spoken: false,
                    files: Vec::new(),
                    ask_execution: true,
                    allow_execution: false,
                    include_sources: true,
                    action: GenerateAction::Send {
                        content: "Create hello.py that prints hello, then run it with Python.".into(),
                    },
                    images: Vec::new(),
                    settings: snapshot.settings,
                    tools: Vec::new(),
                    verification_tests: None,
                };
                let new = NewChat::Core(Some(folder.clone()), Access::Edit);
                let mut stream = Box::pin(bridge.clone().generate(None, request, new));
                let (mut chat, mut reply, mut asked, mut last) = (None, None, Vec::new(), None);
                while let Some(change) = stream.next().await {
                    match change.unwrap() {
                        Change::Opened(history) => {
                            assert_eq!(history.summary.kind, Space::Core);
                            chat = Some(history.summary.id);
                        }
                        Change::Started { id, .. } => reply = Some(id),
                        Change::Tools { runs, .. } => {
                            for run in &runs {
                                if let Some(key) = run.approval.filter(|key| !asked.contains(key)) {
                                    asked.push(key);
                                    println!("allowed {} {:?}", run.name, run.inputs);
                                    bridge.approve(reply.unwrap(), key, true, false).await.unwrap();
                                }
                            }
                        }
                        Change::Finished(turn) => last = Some(turn),
                        _ => {}
                    }
                }
                let (chat, turn) = (chat.unwrap(), last.unwrap());
                let work = crate::steps::Work::of(&turn);
                println!("{:#?}\n{}", work.lines, turn.content);
                assert!(turn.status == Status::Complete && turn.error.is_none());
                assert!(!asked.is_empty(), "A command must ask in this mode");
                let file = std::path::Path::new(&folder).join("hello.py");
                assert!(file.is_file() && turn.has_changes && work.files.len() == 1);
                assert!(turn.metrics.contains_key("core_context_tokens"));
                assert!(bridge.undo(chat, turn.id).await.unwrap().restored.len() == 1 && !file.exists());
                assert!(bridge.compact(chat).await.unwrap().before > 0.);
                let changed = bridge.change_core(chat, None, Some(Access::Read)).await.unwrap();
                assert_eq!(changed.access, Access::Read);
            });
    }

    /// Needs a running service and model: set WORKBENCH_DESKTOP_URL, CORE_SESSION and CORE_LIVE_IMAGE.
    #[test]
    fn live_picture_round_trip() {
        let Ok(path) = std::env::var("CORE_LIVE_IMAGE") else {
            return;
        };
        let url = std::env::var("WORKBENCH_DESKTOP_URL").unwrap();
        tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap()
            .block_on(async {
                let bridge = Bridge::new(&url).unwrap();
                let snapshot = bridge.open().await.unwrap();
                assert!(snapshot.provider.models[0].capabilities.images);
                assert!(!bridge.vision("check").await.unwrap().state.is_empty());
                let clock = std::time::Instant::now();
                let picture = crate::pictures::open(std::path::Path::new(&path)).unwrap();
                let size = picture.bytes.len();
                let image = bridge
                    .add_image(&picture.name, picture.bytes)
                    .await
                    .unwrap();
                println!("ready {size} bytes in {:?}", clock.elapsed());
                let back = bridge.image(image.id).await.unwrap();
                assert!(back.len() == size && crate::pictures::thumb(&back).is_some());
                let request = Generate {
                    spoken: false,
                    files: Vec::new(),
                    ask_execution: true,
                    allow_execution: false,
                    include_sources: false,
                    action: GenerateAction::Send {
                        content: "Describe this image.".into(),
                    },
                    images: vec![image.id],
                    settings: snapshot.settings,
                    tools: vec![],
                    verification_tests: None,
                };
                let mut stream = Box::pin(bridge.generate(None, request, NewChat::Thread(None)));
                let mut first = None;
                while let Some(change) = stream.next().await {
                    match change.unwrap() {
                        Change::Delta { .. } => {
                            first.get_or_insert(clock.elapsed());
                        }
                        Change::Started { messages, .. } => {
                            assert_eq!(messages[0].images[0].id, image.id);
                        }
                        Change::Finished(turn) => {
                            println!(
                                "first {first:?} total {:?}\n{}",
                                clock.elapsed(),
                                turn.content
                            );
                            assert!(turn.status == Status::Complete && !turn.content.is_empty());
                        }
                        _ => {}
                    }
                }
            });
    }

    #[test]
    fn query_parameters_are_not_part_of_the_path() {
        let bridge = Bridge::new("http://127.0.0.1:7342").unwrap();
        let url = bridge.endpoint("/api/conversations?project=abc");
        assert_eq!(url.path(), "/api/conversations");
        assert_eq!(url.query(), Some("project=abc"));
        assert_eq!(
            bridge
                .endpoint("/api/conversations/abc/documents?shared=true")
                .query(),
            Some("shared=true")
        );
    }

    #[test]
    fn accepts_only_loopback_service_urls() {
        for url in [
            "http://127.0.0.1:7342",
            "http://localhost:7332",
            "http://[::1]:7342",
        ] {
            assert!(Bridge::new(url).is_ok());
        }
        for url in [
            "http://example.com",
            "http://user@localhost:7342",
            "http://localhost:0",
            "http://localhost:7342/api",
            "http://localhost:7342/?key=123",
            "https://localhost",
        ] {
            assert!(matches!(Bridge::new(url), Err(Error::Endpoint)));
        }
    }

    #[test]
    fn batches_visible_and_reasoning_text_and_keeps_finish_reason() {
        let id = Uuid::nil();
        let mut stream = StreamState::default();
        assert!(
            stream
                .event(Event::AnswerDelta {
                    generation_id: id,
                    text: "early".into()
                })
                .is_err()
        );
        let turn = serde_json::from_value(serde_json::json!({
            "id":id, "role":"assistant", "content":"", "status":"running"
        }))
        .unwrap();
        stream
            .event(Event::GenerationStarted {
                generation_id: id,
                messages: vec![turn],
            })
            .unwrap();
        stream
            .event(Event::ReasoningDelta {
                generation_id: id,
                text: "First".into(),
            })
            .unwrap();
        stream
            .event(Event::ReasoningDelta {
                generation_id: id,
                text: " check".into(),
            })
            .unwrap();
        stream
            .event(Event::AnswerDelta {
                generation_id: id,
                text: "42".into(),
            })
            .unwrap();
        assert!(matches!(stream.flush(), Some(Change::Delta { text, .. })
            if text.reasoning == "First check" && text.answer == "42"));
        let message = serde_json::from_value(serde_json::json!({
            "id": id, "role":"assistant", "content":"42", "status":"complete", "finish_reason":"length"
        })).unwrap();
        let final_event = stream
            .event(Event::GenerationFinished {
                generation_id: id,
                message,
            })
            .unwrap();
        assert!(
            matches!(final_event, Some(Change::Finished(turn)) if turn.finish_reason.as_deref() == Some("length"))
        );
        assert!(stream.ended);
    }
}
