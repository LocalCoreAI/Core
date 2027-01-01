use std::{collections::BTreeMap, fmt};

use serde::{Deserialize, Serialize};
use uuid::Uuid;

#[derive(Debug, Clone, Default, Deserialize)]
pub struct Lab {
    pub state: String,
    pub progress: String,
    pub rows: Vec<Trial>,
    #[serde(default)]
    pub comparisons: Vec<serde_json::Value>,
}
#[derive(Debug, Clone, Deserialize)]
pub struct UsageDay {
    pub day: String,
    pub input: u64,
    pub output: u64,
    pub replies: u64,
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

#[derive(Debug, Clone, PartialEq, Deserialize)]
pub struct Endpoint {
    pub kind: String,
    pub base_url: String,
}

/// A model server that runs on this PC and is not connected yet.
#[derive(Debug, Clone, PartialEq, Eq, Deserialize)]
pub struct Found {
    pub name: String,
    pub kind: String,
    pub base_url: String,
    pub models: usize,
    pub tools: usize,
}

impl Found {
    pub fn about(&self) -> String {
        match (self.models, self.tools) {
            (0, _) => "It has no model yet. Download one there first.".into(),
            (1, 0) => "1 model, for chatting only".into(),
            (1, _) => "1 model, and it can use tools".into(),
            (n, 0) => format!("{n} models, for chatting only"),
            (n, t) => format!("{n} models, {t} can use tools"),
        }
    }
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
    #[serde(default)]
    pub kind: Space,
    /// Where a Core chat works.
    #[serde(default)]
    pub folder: Option<String>,
    #[serde(default)]
    pub access: Access,
}

/// Thread is for talking. Core works on files. Each has its own chats.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Hash, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Space {
    #[default]
    Thread,
    Core,
}

impl Space {
    pub const ALL: [Self; 2] = [Self::Thread, Self::Core];
}

impl fmt::Display for Space {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Thread => "Thread",
            Self::Core => "Core",
        })
    }
}

/// What Core may do in a chat without asking.
#[derive(Debug, Clone, Copy, Default, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Access {
    Read,
    Ask,
    #[default]
    Edit,
    Full,
}

impl Access {
    pub const ALL: [Self; 4] = [Self::Read, Self::Ask, Self::Edit, Self::Full];

    pub fn about(self) -> &'static str {
        match self {
            Self::Read => "Core can look at files. It cannot change anything or run commands.",
            Self::Ask => "Core asks before every change and every command.",
            Self::Edit => "Core changes files in this folder by itself. It asks before it runs a command or touches anything else.",
            Self::Full => "Core changes files and runs commands without asking. It still asks before commands that publish, delete outside the folder or change Windows.",
        }
    }
}

impl fmt::Display for Access {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Read => "Read only",
            Self::Ask => "Ask first",
            Self::Edit => "Edit files",
            Self::Full => "Full access",
        })
    }
}

/// What tidying up a Core chat did, in tokens.
#[derive(Debug, Clone, Deserialize)]
pub struct Compacted {
    pub kind: String,
    pub before: f64,
    pub after: f64,
}

/// Files put back after an undo, and files that changed since and stay as they are.
#[derive(Debug, Clone, Deserialize)]
pub struct Undone {
    pub restored: Vec<String>,
    pub skipped: Vec<String>,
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
    /// How many tools had run when this was said.
    #[serde(default)]
    pub tools: usize,
    /// The user said this, not Core.
    #[serde(default)]
    pub user: bool,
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
            "Core picks out lasting facts and preferences you mention, also a little after a chat. They are all listed here.",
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
    Listening {
        #[serde(default)]
        device: String,
    },
    /// The microphone is open but sends nothing at all, as a muted one does.
    Silent {
        device: String,
    },
    Level {
        value: f32,
    },
    Partial {
        text: String,
        /// A pause came after it, so the sentence may be over.
        #[serde(default)]
        settled: bool,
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
    /// Core kept the originals of the files this reply changed.
    #[serde(default)]
    pub has_changes: bool,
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
    /// How far a Core task is, and what supports its result.
    pub work: Option<WorkReport>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct WorkReport {
    pub objective: String,
    pub stage: String,
    pub verification: String,
    pub detail: String,
    pub tests: Option<TestCount>,
    /// What the second reading suspected, whether or not it was right.
    pub points: Vec<String>,
    pub recovered: u32,
    pub limits: Vec<String>,
}

#[derive(Debug, Clone, Default, Deserialize)]
#[serde(default)]
pub struct TestCount {
    pub command: String,
    pub passed: Option<u64>,
    pub failed: Option<u64>,
    pub ok: bool,
    pub stale: bool,
}

/// A picture saved with a message.
#[derive(Debug, Clone, Deserialize)]
pub struct ImageRef {
    pub id: Uuid,
    pub name: String,
    /// Set when this is the first frame of a video that Core made.
    #[serde(default)]
    pub clip: Option<String>,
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
pub struct Context {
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

impl fmt::Display for Verification {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        f.write_str(match self {
            Self::Off => "Direct",
            Self::Auto => "Thread",
            Self::Local => "Core mode (earlier versions)",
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

/// The manner Core keeps in every reply.
#[derive(Debug, Default, Clone, Copy, PartialEq, Eq, Serialize, Deserialize)]
#[serde(rename_all = "lowercase")]
pub enum Personality {
    #[default]
    Default,
    Friendly,
    Professional,
    Direct,
    Playful,
}

impl Personality {
    pub const ALL: [Self; 5] = [
        Self::Default,
        Self::Friendly,
        Self::Professional,
        Self::Direct,
        Self::Playful,
    ];

    pub fn about(self) -> &'static str {
        match self {
            Self::Default => "Warm, direct and plain.",
            Self::Friendly => "Relaxed and interested, in everyday words.",
            Self::Professional => "Polite, precise and neutral. No jokes or slang.",
            Self::Direct => "Blunt and brief. Names problems openly.",
            Self::Playful => "Witty where it fits. The facts stay exact.",
        }
    }
}

impl fmt::Display for Personality {
    fn fmt(&self, f: &mut fmt::Formatter<'_>) -> fmt::Result {
        write!(f, "{self:?}")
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
    /// Empty means Core.
    #[serde(default)]
    pub assistant_name: String,
    #[serde(default)]
    pub user_name: String,
    #[serde(default = "enabled")]
    pub date_awareness: bool,
    #[serde(default)]
    pub personality: Personality,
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
    /// Tokens a Core chat may use before it is tidied up. None follows the model.
    #[serde(default)]
    pub core_context: Option<u32>,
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
    #[serde(default)]
    pub native_tools: bool,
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
    pub ask_execution: bool,
    pub allow_execution: bool,
    pub include_sources: bool,
    /// The person hears the reply.
    pub spoken: bool,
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
    WorkUpdate {
        generation_id: Uuid,
        work: WorkReport,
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
            | Self::WorkUpdate { generation_id, .. }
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
