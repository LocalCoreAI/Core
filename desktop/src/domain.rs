use std::{collections::BTreeMap, fmt};

use serde::{Deserialize, Serialize};
use uuid::Uuid;

#[derive(Debug, Clone, Default, Deserialize)]
pub struct LocalTask {
    pub id: Uuid,
    pub state: String,
    pub prompt: String,
    pub result: String,
    pub due: f64,
    pub due_local: Option<String>,
    pub budget: u32,
    pub attempts: u32,
}

#[derive(Debug, Clone, Default, Deserialize)]
pub struct Lab {
    pub state: String,
    pub progress: String,
    pub rows: Vec<Trial>,
    #[serde(default)]
    pub comparisons: Vec<serde_json::Value>,
}
#[derive(Debug, Clone, Deserialize)]
pub struct UsageWindow {
    pub days: Option<u32>,
    pub replies: u64,
    pub measured: u64,
    pub input_tokens: Option<u64>,
    pub output_tokens: Option<u64>,
}
#[derive(Debug, Clone, Deserialize)]
pub struct Trial {
    pub id: String,
    pub created: Option<String>,
    pub reasoning: Option<String>,
    pub target: Option<u32>,
    pub failure: Option<String>,
    #[serde(default)]
    pub suite: String,
    pub success: bool,
    pub elapsed_ms: f64,
    pub input_tokens: Option<f64>,
    pub output_tokens: Option<f64>,
    pub first_answer_ms: Option<f64>,
    pub decode_tokens_per_second: Option<f64>,
    pub rounds: Option<u32>,
    pub capacity: Option<u32>,
    pub model: String,
}
#[derive(Debug, Clone, Deserialize)]
pub struct Export {
    #[serde(default)]
    pub preview: String,
    pub directory: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Endpoint {
    pub kind: String,
    pub base_url: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Conversation {
    #[serde(default)]
    pub archived: bool,
    #[serde(default)]
    pub updated_at: String,
    pub project_id: Option<Uuid>,
    pub id: Uuid,
    pub title: String,
}

/// A file attached to a message. Its text lives with the chat's sources.
#[derive(Debug, Clone, Deserialize)]
pub struct FileRef {
    pub id: Uuid,
    pub name: String,
    #[serde(default)]
    pub pages: Option<u32>,
}

/// Whether the model got a whole file or only parts of it.
#[derive(Debug, Clone, Deserialize)]
pub struct Reading {
    pub name: String,
    pub whole: bool,
    #[serde(default)]
    pub detail: String,
}

/// One kind of automatic check that ran on an answer.
#[derive(Debug, Clone, Deserialize)]
pub struct AnswerCheck {
    pub kind: String,
    pub status: String,
    pub count: u32,
    #[serde(default)]
    pub detail: String,
}

/// A line written before using tools, shown above the answer.
#[derive(Debug, Clone, Deserialize)]
pub struct ProgressNote {
    pub text: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Memory {
    pub id: Uuid,
    pub text: String,
    pub kind: String,
    #[serde(default)]
    pub previous: Option<String>,
    pub origin: String,
    pub updated: String,
    #[serde(default)]
    pub chat_title: Option<String>,
    #[serde(default)]
    pub project: Option<String>,
}

impl Source {
    /// Whether only the beginning of the text has arrived.
    pub fn partial(&self) -> bool {
        self.size > self.body.chars().count()
    }
}

/// When Core saves something it learned about the person.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum MemoryMode {
    #[default]
    Auto,
    Ask,
    Off,
}

impl MemoryMode {
    pub const ALL: [(Self, &'static str, &'static str); 3] = [
        (
            Self::Auto,
            "Automatic",
            "Core saves lasting facts and preferences you mention, and tells you when it does.",
        ),
        (
            Self::Ask,
            "When I ask",
            "Core saves only what you ask it to remember.",
        ),
        (
            Self::Off,
            "Off",
            "Core neither uses nor saves memories, and does not look through earlier chats.",
        ),
    ];
}

#[derive(Debug, Clone, Deserialize)]
pub struct SpeechStatus {
    pub state: String,
    pub done: u64,
    pub total: u64,
    #[serde(default)]
    pub detail: String,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct SpeechSettings {
    pub device: String,
    pub vocabulary: Vec<String>,
    #[serde(default, skip_serializing)]
    pub devices: Vec<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "event", rename_all = "snake_case")]
pub enum SpeechEvent {
    Loading,
    Listening {},
    Level {
        value: f32,
    },
    Partial {
        text: String,
    },
    Phrase {
        text: String,
    },
    Finishing,
    Final {
        text: String,
        #[serde(default)]
        changes: Vec<(String, String)>,
        #[serde(default)]
        note: String,
    },
    Cancelled,
    Error {
        text: String,
    },
}

#[derive(Debug, Clone, Deserialize)]
pub struct Source {
    #[serde(default)]
    pub shared: bool,
    #[serde(default)]
    pub pages: Option<u32>,
    #[serde(default)]
    pub note: String,
    /// Characters in the whole text. `body` holds the beginning of a long file.
    #[serde(default)]
    pub size: usize,
    pub id: Uuid,
    pub name: String,
    pub body: String,
    pub kind: String,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct Project {
    #[serde(default)]
    pub denied: Vec<String>,
    pub id: Uuid,
    pub name: String,
    pub instructions: String,
}
impl fmt::Display for Project {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.name)
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct History {
    #[serde(flatten)]
    pub summary: Conversation,
    pub messages: Vec<Turn>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Role {
    User,
    Assistant,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Status {
    Complete,
    Running,
    Cancelled,
    Error,
}

#[derive(Debug, Clone, Deserialize)]
pub struct Turn {
    #[serde(default)]
    pub images: Vec<ImageRef>,
    #[serde(default)]
    pub has_artifact: bool,
    pub id: Uuid,
    pub role: Role,
    pub content: String,
    #[serde(default)]
    pub reasoning: String,
    pub status: Status,
    pub error: Option<String>,
    pub finish_reason: Option<String>,
    #[serde(default)]
    pub metrics: Metrics,
    pub context: Option<Context>,
    pub settings: Option<Settings>,
    #[serde(default)]
    pub tool_runs: Vec<ToolRun>,
    pub verification_report: Option<VerificationReport>,
    pub verification_tests: Option<String>,
    #[serde(default)]
    pub files: Vec<FileRef>,
    #[serde(default)]
    pub readings: Vec<Reading>,
    #[serde(default)]
    pub checks: Vec<AnswerCheck>,
    #[serde(default)]
    pub updates: Vec<ProgressNote>,
}

/// A picture saved with a message.
#[derive(Debug, Clone, Deserialize)]
pub struct ImageRef {
    pub id: Uuid,
    pub name: String,
}

/// Whether the local model can read pictures, and the download that adds it.
#[derive(Debug, Clone, Default, Deserialize)]
pub struct Vision {
    pub state: String,
    #[serde(default)]
    pub done: u64,
    #[serde(default)]
    pub total: u64,
    #[serde(default)]
    pub detail: String,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ToolRun {
    pub approval: Option<Uuid>,
    pub name: String,
    pub ok: bool,
    pub output: String,
    pub display_name: Option<String>,
    pub activity: Option<String>,
    pub status: Option<String>,
    #[serde(default)]
    pub duration_ms: f64,
    pub approval_ms: Option<f64>,
    pub timeout_seconds: Option<f64>,
    pub error_code: Option<String>,
    pub inputs: Option<serde_json::Value>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct VerificationReport {
    #[serde(default)]
    pub method: String,
    pub status: String,
    pub detail: String,
    pub provenance: Option<String>,
    pub attempt: Option<u32>,
    pub candidate: Option<String>,
}

#[derive(Debug, Clone, Deserialize, PartialEq, Eq)]
pub struct AvailableTool {
    pub name: String,
    pub display_name: String,
    pub permission: String,
    pub confirmation: bool,
    pub unavailable: Option<String>,
}

impl fmt::Display for AvailableTool {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.display_name)
    }
}

#[derive(Debug, Clone, PartialEq, Eq, Serialize, Deserialize)]
pub struct AgentLimits {
    #[serde(default)]
    pub wall_seconds: Option<u32>,
    pub calls: u32,
    pub rounds: u32,
    pub reasoning_tokens: Option<u32>,
    pub verification_attempts: u32,
}

impl AgentLimits {
    fn is_default(&self) -> bool {
        self == &Self::default()
    }
}

impl Default for AgentLimits {
    fn default() -> Self {
        Self {
            wall_seconds: None,
            calls: 6,
            rounds: 5,
            reasoning_tokens: None,
            verification_attempts: 3,
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct PlanStep {
    pub kind: String,
    pub label: String,
}
#[derive(Debug, Clone, Deserialize)]
pub struct Context {
    #[serde(default)]
    pub steps: Vec<PlanStep>,
    pub context_window: Option<u32>,
    pub effective_max_tokens: u32,
    pub requested_max_tokens: u32,
    pub provider_context_window: Option<u32>,
    pub available_generation_tokens: Option<u32>,
    pub prompt_tokens: Option<Metric>,
    pub requested_reasoning_budget: Option<u32>,
    pub effective_reasoning_budget: Option<u32>,
    pub answer_reserve_tokens: Option<u32>,
    #[serde(default)]
    pub omitted_message_ids: Vec<String>,
    #[serde(default)]
    pub estimated_tokens_saved: u32,
    #[serde(default)]
    pub budget_notes: Vec<String>,
    #[serde(default)]
    pub provider_parameters: BTreeMap<String, serde_json::Value>,
    pub optimization_route: Option<String>,
    pub optimization_rationale: Option<String>,
    pub effective_reasoning: Option<Effort>,
    pub policy: Option<PolicyReport>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct PolicyReport {
    pub verification: Verification,
    #[serde(default)]
    pub tool_states: BTreeMap<String, String>,
    pub offered_tools: Vec<String>,
    pub speed_components: Vec<String>,
    pub tool_mode: Option<ToolMode>,
    pub local_tool: Option<String>,
    #[serde(default)]
    pub unavailable_tools: BTreeMap<String, String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ToolMode {
    Direct,
    BeforeInference,
    ModelSelected,
}

pub type Metrics = BTreeMap<String, Metric>;

#[derive(Debug, Clone, Deserialize)]
pub struct Metric {
    pub value: f64,
    pub source: Provenance,
}

#[derive(Debug, Clone, Copy, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Provenance {
    Backend,
    App,
    Derived,
    Estimate,
    BackendSample,
}

impl Provenance {
    pub fn label(self) -> &'static str {
        match self {
            Self::Backend => "Provider",
            Self::App => "App observed",
            Self::Derived => "Derived",
            Self::Estimate => "Estimate",
            Self::BackendSample => "Device sample",
        }
    }
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Effort {
    #[default]
    Default,
    Instant,
    Low,
    High,
    Xhigh,
}

impl fmt::Display for Effort {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Default => "Model default",
            Self::Instant => "Instant",
            Self::Low => "Low",
            Self::High => "High",
            Self::Xhigh => "Extra high",
        })
    }
}

#[derive(Debug, Clone, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum PromptPolicy {
    #[default]
    Default,
    Efficient,
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Verbosity {
    #[default]
    Auto,
    Concise,
    Balanced,
    Detailed,
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Optimization {
    #[default]
    Standard,
    Speed,
    Deep,
}

impl Optimization {
    pub const ALL: [Self; 3] = [Self::Standard, Self::Speed, Self::Deep];
}

impl fmt::Display for Optimization {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Standard => "Standard",
            Self::Speed => "Adaptive Speed",
            Self::Deep => "Deep reasoning",
        })
    }
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum ContextPolicy {
    #[default]
    Keep,
    Recent,
}

impl ContextPolicy {
    pub const ALL: [Self; 2] = [Self::Keep, Self::Recent];
}

impl fmt::Display for ContextPolicy {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Keep => "Keep all exchanges",
            Self::Recent => "Prioritize recent exchanges",
        })
    }
}

#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "snake_case")]
pub enum Verification {
    Off,
    #[default]
    Auto,
    Local,
}

impl Verification {
    pub const ALL: [Self; 3] = [Self::Off, Self::Auto, Self::Local];
}

impl fmt::Display for Verification {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Off => "Direct",
            Self::Auto => "Thread",
            Self::Local => "Core",
        })
    }
}

impl Verbosity {
    pub const ALL: [Self; 4] = [Self::Auto, Self::Concise, Self::Balanced, Self::Detailed];
}

impl fmt::Display for Verbosity {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Auto => "Auto",
            Self::Concise => "Concise",
            Self::Balanced => "Balanced",
            Self::Detailed => "Detailed",
        })
    }
}

/// What happens when Qwen wants to use the web.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum WebApproval {
    #[default]
    Ask,
    Auto,
}

impl WebApproval {
    pub const ALL: [Self; 2] = [Self::Auto, Self::Ask];
}

impl fmt::Display for WebApproval {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Ask => "Ask each time",
            Self::Auto => "Search freely",
        })
    }
}

fn auto_output() -> String {
    "auto".into()
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct Settings {
    pub model: String,
    pub temperature: f64,
    pub top_p: f64,
    pub top_k: Option<u32>,
    pub min_p: Option<f64>,
    pub repetition_penalty: Option<f64>,
    pub presence_penalty: Option<f64>,
    pub frequency_penalty: Option<f64>,
    pub seed: Option<u32>,
    pub max_tokens: u32,
    /// "auto" follows the context window. "fixed" keeps max_tokens.
    #[serde(default = "auto_output")]
    pub output: String,
    pub context_window: Option<u32>,
    pub system_prompt: String,
    #[serde(default = "enabled")]
    pub core_prompt: bool,
    pub reasoning: Effort,
    pub prompt_policy: PromptPolicy,
    #[serde(default)]
    pub verbosity: Verbosity,
    #[serde(default)]
    pub optimization: Optimization,
    #[serde(default)]
    pub speed_disabled: Vec<String>,
    #[serde(default)]
    pub verification: Verification,
    #[serde(default)]
    pub tool_permissions: Vec<String>,
    #[serde(default)]
    pub web_approval: WebApproval,
    #[serde(default)]
    pub memory: MemoryMode,
    #[serde(default)]
    pub auto_verify: bool,
    #[serde(default, skip_serializing_if = "AgentLimits::is_default")]
    pub agent: AgentLimits,
    #[serde(default)]
    pub provider_sampling_defaults: bool,
    #[serde(default)]
    pub reasoning_budget_tokens: Option<u32>,
    pub answer_reserve: Option<u32>,
    #[serde(default)]
    pub context_policy: ContextPolicy,
}

fn enabled() -> bool {
    true
}

impl Settings {
    pub fn select_model(&mut self, model: &Model) {
        self.model.clone_from(&model.id);
        self.context_window = None;
        let caps = &model.capabilities;
        self.top_k = self.top_k.filter(|_| caps.top_k);
        self.min_p = self.min_p.filter(|_| caps.min_p);
        self.repetition_penalty = self.repetition_penalty.filter(|_| caps.repetition_penalty);
        self.presence_penalty = self.presence_penalty.filter(|_| caps.presence_penalty);
        self.frequency_penalty = self.frequency_penalty.filter(|_| caps.frequency_penalty);
        self.seed = self.seed.filter(|_| caps.seed);
        self.reasoning_budget_tokens = self
            .reasoning_budget_tokens
            .filter(|_| caps.reasoning_budget);
        self.answer_reserve = self.answer_reserve.filter(|_| caps.reasoning_budget);
        if !caps.reasoning.contains(&self.reasoning) {
            self.reasoning = Effort::Default;
        }
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct Model {
    pub id: String,
    pub context: Option<u32>,
    pub capabilities: Capabilities,
}

impl fmt::Display for Model {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(&self.id)
    }
}

impl PartialEq for Model {
    fn eq(&self, other: &Self) -> bool {
        self.id == other.id
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct Capabilities {
    pub top_k: bool,
    pub min_p: bool,
    pub repetition_penalty: bool,
    #[serde(default)]
    pub presence_penalty: bool,
    #[serde(default)]
    pub frequency_penalty: bool,
    pub seed: bool,
    pub reasoning: Vec<Effort>,
    #[serde(default)]
    pub reasoning_budget: bool,
    #[serde(default)]
    pub images: bool,
}

#[derive(Debug, Clone, Deserialize)]
pub struct ProviderStatus {
    pub online: bool,
    pub models: Vec<Model>,
    pub detail: Option<String>,
    pub engine_context: Option<EngineContext>,
    #[serde(default)]
    pub context_choices: Vec<EngineContext>,
    #[serde(default)]
    pub context_notes: std::collections::HashMap<String, String>,
}

#[derive(Debug, Clone, Copy, PartialEq, Eq, Deserialize, Serialize)]
#[serde(transparent)]
pub struct EngineContext(pub u32);

impl EngineContext {
    pub fn short(self) -> String {
        if self.0 >= 1024 * 1024 && self.0.is_multiple_of(1024 * 1024) {
            format!("{}M", self.0 / (1024 * 1024))
        } else {
            format!("{}K", self.0 / 1024)
        }
    }
}

impl fmt::Display for EngineContext {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{} tokens", self.short())
    }
}

#[derive(Debug, Clone, Deserialize)]
pub struct ContextChanged {
    pub provider: ProviderStatus,
    pub settings: Settings,
}

#[derive(Debug, Clone, Serialize)]
#[serde(tag = "mode", rename_all = "snake_case")]
pub enum GenerateAction {
    Send { content: String },
    Regenerate,
    Continue,
    Edit { message_id: Uuid, content: String },
}

#[derive(Debug, Clone, Serialize)]
pub struct Generate {
    #[serde(skip_serializing_if = "Option::is_none")]
    pub resume_run: Option<Uuid>,
    pub resume_passing: bool,
    pub ask_execution: bool,
    pub allow_execution: bool,
    pub include_sources: bool,
    #[serde(flatten)]
    pub action: GenerateAction,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub images: Vec<Uuid>,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub files: Vec<Uuid>,
    pub settings: Settings,
    #[serde(skip_serializing_if = "Vec::is_empty")]
    pub tools: Vec<String>,
    #[serde(skip_serializing_if = "Option::is_none")]
    pub verification_tests: Option<String>,
}

#[derive(Debug, Clone, Deserialize)]
#[serde(tag = "type", rename_all = "snake_case")]
pub enum Event {
    GenerationStarted {
        generation_id: Uuid,
        messages: Vec<Turn>,
    },
    ReasoningDelta {
        generation_id: Uuid,
        text: String,
    },
    AnswerReset {
        generation_id: Uuid,
    },
    AnswerDelta {
        generation_id: Uuid,
        text: String,
    },
    MetricsUpdate {
        generation_id: Uuid,
        metrics: Metrics,
    },
    ToolUpdate {
        generation_id: Uuid,
        tool_runs: Vec<ToolRun>,
    },
    VerificationUpdate {
        generation_id: Uuid,
        verification_report: VerificationReport,
    },
    Progress {
        generation_id: Uuid,
        updates: Vec<ProgressNote>,
    },
    ChecksUpdate {
        generation_id: Uuid,
        checks: Vec<AnswerCheck>,
    },
    GenerationFinished {
        generation_id: Uuid,
        message: Box<Turn>,
    },
    GenerationCancelled {
        generation_id: Uuid,
        message: Box<Turn>,
    },
    GenerationError {
        generation_id: Uuid,
        message: Box<Turn>,
    },
}

impl Event {
    pub fn id(&self) -> Uuid {
        match self {
            Self::GenerationStarted { generation_id, .. }
            | Self::ReasoningDelta { generation_id, .. }
            | Self::AnswerReset { generation_id, .. }
            | Self::AnswerDelta { generation_id, .. }
            | Self::MetricsUpdate { generation_id, .. }
            | Self::ToolUpdate { generation_id, .. }
            | Self::VerificationUpdate { generation_id, .. }
            | Self::Progress { generation_id, .. }
            | Self::ChecksUpdate { generation_id, .. }
            | Self::GenerationFinished { generation_id, .. }
            | Self::GenerationCancelled { generation_id, .. }
            | Self::GenerationError { generation_id, .. } => *generation_id,
        }
    }
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct Artifact {
    pub revision: String,
    pub remaining: String,
    pub files: BTreeMap<String, String>,
    pub passing: Option<BTreeMap<String, String>>,
    pub changes: BTreeMap<String, String>,
    pub tests: Option<String>,
    pub criteria: Vec<String>,
    pub reviewed: Vec<usize>,
    pub events: Vec<CheckEvent>,
}

#[derive(Debug, Clone, Deserialize)]
pub struct CheckEvent {
    pub attempt: usize,
    pub sha256: String,
    pub status: String,
    pub detail: String,
    pub provenance: String,
    pub duration_ms: f64,
}

#[derive(Debug, Clone, Deserialize)]
pub struct SearchHit {
    pub snippet: String,
    pub messages: Vec<Uuid>,
}
