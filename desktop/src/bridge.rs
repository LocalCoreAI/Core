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

    pub async fn search_history(
        &self,
        text: String,
        project: Option<Uuid>,
        archived: bool,
    ) -> Result<std::collections::HashMap<Uuid, SearchHit>, Error> {
        self.json(
            self.http
                .post(self.endpoint("/api/history/search"))
                .json(&serde_json::json!({"text":text,"project":project,"archived":archived})),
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

    pub async fn tasks(&self, data: Option<serde_json::Value>) -> Result<Vec<LocalTask>, Error> {
        let url = self.endpoint("/api/tasks");
        if let Some(body) = data {
            self.json(self.http.post(url).json(&body)).await
        } else {
            self.json(self.http.get(url)).await
        }
    }

    pub async fn usage(&self) -> Result<Vec<crate::domain::UsageWindow>, Error> {
        self.json(self.http.get(self.endpoint("/api/profile/usage")))
            .await
    }
    pub async fn network(&self) -> Result<Vec<serde_json::Value>, Error> {
        self.json(self.http.get(self.endpoint("/api/network")))
            .await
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

    pub async fn word_text(&self, bytes: Vec<u8>) -> Result<String, Error> {
        self.json(
            self.http
                .post(self.endpoint("/api/documents/word-text"))
                .body(bytes),
        )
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

    pub async fn create(&self, project: Option<Uuid>) -> Result<History, Error> {
        let path = project.map_or_else(
            || "/api/conversations".to_string(),
            |id| format!("/api/conversations?project={id}"),
        );
        self.json(self.http.post(self.endpoint(&path))).await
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

    pub async fn approve(&self, id: Uuid, key: Uuid, allow: bool) -> Result<(), Error> {
        let mut url = self.endpoint(&format!("/api/generations/{id}/approval/{key}"));
        url.set_query(Some(&format!("allow={allow}")));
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
        project: Option<Uuid>,
    ) -> impl Stream<Item = Result<Change, Error>> + Send + 'static {
        try_stream! {
            let id = if let Some(id) = conversation {
                id
            } else {
                let history = self.create(project).await?;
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
