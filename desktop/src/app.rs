use iced::Animation;
use std::collections::{HashMap, HashSet};
use std::time::{Duration, Instant};

use iced::{
    Subscription, Task, Theme, clipboard, event, keyboard, task,
    widget::{image, markdown, operation, scrollable, text_editor},
    window,
};
use uuid::Uuid;

use crate::update;
use crate::{
    bridge::{Bridge, Change, DEFAULT_URL, Snapshot},
    domain::{
        AvailableTool, ContextChanged, ContextPolicy, Conversation, Effort, EngineContext,
        Generate, GenerateAction, History, ImageRef, Model, Optimization, Personality, Project, ProviderStatus,
        Access, Role, Settings, Source, Space, Status, Turn, Verbosity, Verification, Vision, WebApproval,
    },
};

/// What a popup above the message box shows.
#[derive(Debug, Clone, Copy, PartialEq, Eq, Default)]
pub enum Pop {
    #[default]
    Attach,
    Effort,
    Access,
    Project,
    Context,
}

impl Pop {
    /// The container the popup belongs to.
    pub fn anchor(self) -> &'static str {
        match self {
            Self::Attach => "attach-anchor",
            Self::Effort => "effort-anchor",
            Self::Access => "access-anchor",
            Self::Project => "project-anchor",
            Self::Context => "context-anchor",
        }
    }
}

pub const MENUS: [&str; 4] = ["File", "Edit", "View", "Help"];

/// One line of a menu: icon, words, shortcut and what it does. Without words it is a dividing line.
pub type Entry = (&'static str, std::borrow::Cow<'static, str>, &'static str, Option<Message>);

const LINE: Entry = ("", std::borrow::Cow::Borrowed(""), "", None);

/// A page that Back and Forward return to.
#[derive(Debug, Clone, PartialEq)]
struct Place {
    space: Space,
    project: Option<Uuid>,
    chat: Option<Uuid>,
    settings: bool,
}

/// Archived chats that wait for a second click before they are deleted.
#[derive(Debug, Clone, Copy, PartialEq, Eq)]
pub enum Forget {
    One(Uuid),
    All,
}

pub const TRANSCRIPT: &str = "transcript";
pub const COMPOSER: &str = "composer";
pub const SELECT_TEXT: &str = "select-text";
/// What the service calls a chat before it has a name.
const UNNAMED: &str = "New conversation";
pub const SEARCH_HISTORY: &str = "search-history";
pub const SETTINGS_BODY: &str = "settings-body";

#[derive(Debug, Clone, Copy, PartialEq, Eq, Hash)]
pub enum TokenLimit {
    Output,
    Thinking,
    AnswerReserve,
    Context,
    ToolCalls,
    AgentRounds,
    AgentThinking,
    WallTime,
    VerificationAttempts,
}

pub struct Presented {
    pub turn: Turn,
    pub answer: markdown::Content,
    pub reasoning: markdown::Content,
    /// What Core did, ready to draw.
    pub work: crate::steps::Work,
    /// How much of the reply is on screen. A source number still arriving waits for its end.
    shown: usize,
}

impl Presented {
    fn new(turn: Turn) -> Self {
        let (answer, reasoning) = if turn.role == Role::User {
            (markdown::Content::new(), markdown::Content::new())
        } else {
            (
                markdown::Content::parse(&crate::math::display(&crate::sources::bubbles(
                    &turn.content,
                ))),
                markdown::Content::parse(&turn.reasoning),
            )
        };
        Self {
            shown: turn.content.len(),
            work: crate::steps::Work::of(&turn),
            turn,
            answer,
            reasoning,
        }
    }

    /// Adds streamed text. Source numbers stay hidden, because they become bubbles at the end.
    fn grow(&mut self, text: &str, sourced: bool) {
        self.turn.content.push_str(text);
        let (before, new) = self.turn.content.split_at(self.shown);
        if sourced {
            let (ready, used) = crate::sources::settled(before, new);
            self.answer.push_str(&ready);
            self.shown += used;
        } else {
            self.answer.push_str(new);
            self.shown = self.turn.content.len();
        }
    }
}

struct Active {
    epoch: u64,
    id: Option<Uuid>,
    handle: task::Handle,
    stopping: bool,
    consumes_draft: bool,
    /// The chat it answers in, once the service has accepted it.
    chat: Option<Uuid>,
}

pub struct Selection {
    pub id: Uuid,
    pub reasoning: bool,
    pub content: text_editor::Content,
}

#[derive(Default)]
struct Draft {
    prompt: text_editor::Content,
    tests: text_editor::Content,
    edit: Option<Uuid>,
    pictures: Vec<ImageRef>,
}

#[derive(Default, serde::Serialize, serde::Deserialize)]
pub(crate) struct Preferences {
    pins: HashSet<Uuid>,
    #[serde(default)]
    sidebar_size: Option<f32>,
    #[serde(default)]
    sidebar_visible: Option<bool>,
    #[serde(default)]
    pub(crate) prompts: HashMap<String, String>,
    #[serde(default)]
    pub(crate) draft_tests: HashMap<String, String>,
    pub(crate) reduce_motion: bool,
    #[serde(default)]
    pub(crate) gpu: bool,
    #[serde(default)]
    network_mode: Option<String>,
    /// The space that was open last, and what a new Core chat starts with.
    #[serde(default)]
    pub(crate) space: Space,
    #[serde(default)]
    pub(crate) core_folder: Option<String>,
    #[serde(default)]
    pub(crate) core_recent: Vec<String>,
    #[serde(default)]
    pub(crate) core_access: Access,
    #[serde(default)]
    pub(crate) appearance: u8,
    /// None until the person has answered. Nothing is contacted before that.
    #[serde(default)]
    updates: Option<bool>,
    #[serde(default)]
    neutral: bool,
    #[serde(default)]
    pub(crate) name: String,
}

impl Preferences {
    fn path(endpoint: &str) -> Option<std::path::PathBuf> {
        if std::env::var_os("CORE_SESSION").is_some() {
            return Some(update::profile()?.join("desktop-7342.json"));
        }
        let root = std::env::var_os("LOCALAPPDATA")?;
        let port = reqwest::Url::parse(endpoint)
            .ok()?
            .port_or_known_default()?;
        Some(
            std::path::PathBuf::from(root)
                .join("Core")
                .join(format!("desktop-{port}.json")),
        )
    }

    fn load(endpoint: &str) -> Self {
        // Tests share one profile and run at the same time.
        if cfg!(test) {
            return Self::default();
        }
        Self::path(endpoint)
            .and_then(|path| std::fs::read(path).ok())
            .and_then(|bytes| serde_json::from_slice(&bytes).ok())
            .unwrap_or_default()
    }

    fn store(&self, endpoint: &str) -> std::io::Result<()> {
        let path = Self::path(endpoint)
            .ok_or_else(|| std::io::Error::other("Missing preferences path"))?;
        std::fs::create_dir_all(path.parent().unwrap())?;
        let tmp = path.with_extension(format!("{}.tmp", std::process::id()));
        std::fs::write(&tmp, serde_json::to_vec(self)?)?;
        std::fs::rename(tmp, path)
    }
}

/// A reply that ended out of sight.
#[derive(Debug, Clone, PartialEq)]
pub struct Ended {
    pub chat: Option<Uuid>,
    title: String,
    pub how: Ending,
}

#[derive(Debug, Clone, PartialEq)]
pub enum Ending {
    Done,
    Stopped,
    Failed(String),
}

pub struct CoreApp {
    pub pilot: crate::flight::State,
    pub update: update::State,
    pub updatable: bool,
    pub update_later: bool,
    pub search_open: bool,
    pub projects_open: bool,
    pub plus: Option<iced::Rectangle>,
    pub pop: Pop,
    /// The open menu in the title bar.
    pub menu: Option<usize>,
    trail: Vec<Place>,
    trail_at: usize,
    /// Which greeting the start page shows, and the hour it was chosen at.
    pub greeting: (u32, Option<u8>),
    pub archive_query: String,
    pub forgetting: Option<Forget>,
    /// Release notes, ready to draw.
    pub release: Option<markdown::Content>,
    pub daily: Vec<crate::domain::UsageDay>,
    pub menu_index: Option<usize>,
    pub usage: Option<Result<Vec<crate::domain::UsageWindow>, String>>,
    pub usage_days: Option<u32>,
    pub instructions_editor: text_editor::Content,
    pub lab_filter: &'static str,
    pub compare: Vec<String>,
    pub lab: crate::domain::Lab,
    pub lab_open: bool,
    pub trial_detail: Option<(String, String)>,
    pub chrome: bool,
    pub maximized: bool,
    pub challenge_confirm: bool,
    pub archived: bool,
    pub engine_state: String,
    probing: bool,
    pub import: Option<String>,
    pub transfer_path: String,
    /// The chat that is being answered, while another one is on screen.
    parked: Option<Vec<Presented>>,
    /// How a reply ended while another chat was on screen, until that chat is opened or the note is closed.
    pub ended: Option<Ended>,
    pub network: Vec<serde_json::Value>,
    pub lab_wait: bool,
    pub lab_input: String,
    pub lab_answer: String,
    pub lab_tokens: u32,
    pub repeats: u32,
    pub export_path: String,
    pub payload: String,
    pub preview_open: bool,
    pub projects: Vec<Project>,
    pub project: Option<Project>,
    pub project_name: String,
    pub instructions: text_editor::Content,
    pub effort_menu: Option<usize>,
    /// The network mode the running service uses now.
    pub network_live: String,
    pub core: crate::space::State,
    pub effort_focus: bool,
    pub speech: crate::assist::Speech,
    pub memories: crate::assist::Memories,
    /// Files being read now, files waiting, and files that go with the next message.
    pub reading: Vec<String>,
    pub(crate) file_queue: Vec<std::path::PathBuf>,
    pub fresh_files: Vec<crate::domain::FileRef>,
    pub review_key: Option<Uuid>,
    pub editing_project: Option<Uuid>,
    pub denied: Vec<String>,
    pub editing_memory: Option<Uuid>,
    pub project_form: bool,
    pub source_panel: bool,
    pub sources: Vec<Source>,
    pub source_page: usize,
    pub source_query: String,
    pub source_matches: Vec<(usize, usize)>,
    pub(crate) source_epoch: u64,
    pub include_sources: bool,
    pub preview_source: Option<Uuid>,
    pub visible_turns: usize,
    pub workspace: Option<(Uuid, crate::domain::Artifact)>,
    pub workspace_tab: &'static str,
    pub file_index: usize,
    pub allow_execution: bool,
    draft_due: Option<Instant>,
    pub memory: String,
    pub share: bool,
    pub(crate) bridge: Option<Bridge>,
    endpoint: String,
    pub endpoint_edit: Option<String>,
    pub inference: Option<crate::domain::Endpoint>,
    pub adapter: &'static str,
    pub personal_instructions: Option<String>,
    /// The assistant's name while it is being changed.
    pub assistant_name: Option<String>,
    pub conversations: Vec<Conversation>,
    pub palette: Option<String>,
    pub command_index: usize,
    pub hits: HashMap<Uuid, crate::domain::SearchHit>,
    pub searching: bool,
    /// Messages could not be searched, so only titles are compared.
    pub search_failed: bool,
    query_epoch: u64,
    pub found: Option<usize>,
    pub history_query: String,
    pub selected: Option<Uuid>,
    pub transcript: Vec<Presented>,
    pub settings: Option<Settings>,
    pub token_limit_edits: HashMap<TokenLimit, String>,
    pub provider: Option<ProviderStatus>,
    /// Model servers on this PC, looked for while none is connected.
    pub servers: Option<Vec<crate::domain::Found>>,
    pub model_file: Option<crate::model_file::ModelFile>,
    pub desk: crate::cloud::Desk,
    pub extras: crate::extras::Extras,
    pub studio: crate::studio::Studio,
    pub desk_work: crate::work::State,
    pub composer: text_editor::Content,
    pub verification_tests: text_editor::Content,
    pub tool_catalog: Vec<AvailableTool>,
    drafts: HashMap<Option<Uuid>, Draft>,
    before_edit: HashMap<Uuid, Draft>,
    pub panel_motion: Animation<bool>,
    pub(crate) preferences: Preferences,
    pub more: bool,
    pub confirming_delete: bool,
    start_time: Instant,
    pub now: Instant,
    pub resizing_side: bool,
    pub sidebar_motion: Animation<bool>,
    pub entrance: Animation<bool>,
    pub send_motion: Animation<bool>,
    pub pulse: f32,
    notice_until: Option<Instant>,
    pub tool_details: HashSet<Uuid>,
    pub raw_tools: HashSet<Uuid>,
    pub test_options: bool,
    pub settings_section: &'static str,
    pub match_open: bool,
    pub settings_query: String,
    pub edit: Option<Uuid>,
    /// Pictures waiting in the message box.
    pub pictures: Vec<ImageRef>,
    pub adding: usize,
    pub thumbs: HashMap<Uuid, crate::pictures::Thumb>,
    thumbs_asked: HashSet<Uuid>,
    draft_epoch: u64,
    pub dropping: bool,
    pub viewing: Option<(Uuid, Option<image::Handle>)>,
    /// Title and address of each source behind the bubble that was pressed.
    pub source_list: Vec<(String, String)>,
    pub vision: Option<Vision>,
    pub selection: Option<Selection>,
    pub reasoning_open: HashSet<Uuid>,
    pub sidebar_override: Option<bool>,
    pub inspector_open: bool,
    pub inspector_settings: bool,

    pub width: f32,
    pub height: f32,
    pub pinned: bool,
    pub checking: bool,
    loading_history: bool,
    pub saving: bool,
    pub changing_context: bool,
    pub pending_context: Option<EngineContext>,
    pub rename: Option<String>,
    pub error: Option<String>,
    pub notice: Option<std::borrow::Cow<'static, str>>,
    epoch: u64,
    active: Option<Active>,
}

#[derive(Debug, Clone)]
pub enum Message {
    ProjectsMenu,
    AttachMenu,
    Popup(Pop),
    /// Opens a menu in the title bar, or closes it.
    Menu(usize),
    MenuOver(usize),
    /// Back or forward through visited pages.
    Travel(i32),
    SelectAll,
    CutDraft,
    CopyDraft,
    ArchiveQuery(String),
    Forget(Option<Forget>),
    ForgetNow,
    Forgotten(Vec<Uuid>, Option<String>),
    DailyLoaded(Vec<crate::domain::UsageDay>),
    FocusComposer,
    /// Focus moved from code. Iced repaints after a message, not after a focus change.
    Focused,
    MenuEnter,
    Traverse(bool),
    Nudge(i8),
    Anchored(Pop, iced::Rectangle),
    ClosePopup,
    AddImage,
    AddPictures(Vec<std::path::PathBuf>),
    PasteImage,
    PicturesReady(
        u64,
        usize,
        Result<Vec<(ImageRef, crate::pictures::Thumb)>, String>,
    ),
    RemovePicture(Uuid),
    ViewPicture(Uuid),
    PictureLoaded(Uuid, Option<image::Handle>),
    ThumbLoaded(Uuid, Option<crate::pictures::Thumb>),
    Dragging(bool),
    Vision(&'static str),
    VisionState(&'static str, Result<Vision, String>),
    BrowseImage,
    ImageRead(Result<Option<String>, String>),
    PasteText,
    Pasted(Option<String>),
    UsageLoaded(Result<Vec<crate::domain::UsageWindow>, String>),
    UsageDays(Option<u32>),
    LabFilter(&'static str),
    Compare(String),
    TrialDetail(String),
    TrialLoaded(String, Result<String, String>),
    Lab(&'static str),
    LabUpdated(Result<crate::domain::Lab, String>),
    LabExported(Result<crate::domain::Export, String>),
    LabInput(String),
    LabAnswer(String),
    LabTokens(u32),
    Repeats(u32),
    Attached(Result<(History, Vec<Source>), String>),
    ProjectForm,
    EditProject,
    Restrict(&'static str),
    EditMemory(Option<Uuid>),
    ProjectName(String),
    Instructions(text_editor::Action),
    EffortMenu,
    ReviewPayload(Option<Uuid>),
    SaveProject,
    ProjectSaved(Result<Project, String>),
    PickProject(Option<Project>),
    QuickSetup,
    ProjectSources(Uuid, Result<Vec<Source>, String>),
    Sources,
    IncludeSources,
    AllowExecution,
    Memory(String),
    Remember,
    Share,
    Browse,
    FileChosen(Option<std::path::PathBuf>),
    PreviewSource(Uuid),
    SourceQuery(String),
    SourcePage(usize),
    SourceSync(u64, Uuid, Vec<Source>),
    CopySource(Uuid),
    Earlier,
    DropText(std::path::PathBuf),
    RemoveSource(Uuid),
    LoadedSources(Uuid, Result<Vec<Source>, String>),
    Reconnect,
    Quit,
    FrameReady(window::Id),
    Pilot(crate::flight::Act),
    Chrome(bool),
    Minimize,
    Maximize,
    Zoomed(bool),
    Pulse,
    Refreshed(Option<ProviderStatus>),
    Probed(Result<String, String>, bool),
    ServersFound(Vec<crate::domain::Found>),
    ModelFile(crate::model_file::Step),
    Cloud(crate::cloud::Act),
    Extras(crate::extras::Act),
    Studio(crate::studio::Act),
    Work(crate::work::Act),
    UseServer(String, String),
    EditEndpoint,
    ToggleAdapter,
    Configured(Result<crate::domain::Endpoint, String>),
    EndpointInput(String),
    SaveEndpoint,
    CancelEndpoint,
    Connected(Result<Box<Snapshot>, String>),
    HistoryUpdated(Result<Vec<Conversation>, String>),
    Opened(Result<History, String>),
    Create,
    Open(Uuid),
    FilterHistory(String),
    Palette,
    Query(String),
    Step(i32),
    Choose(usize),
    Preferences(&'static str),
    Updates(bool),
    CheckUpdate,
    UpdateChecked(Result<Option<update::Offer>, String>),
    UpdateReady(Result<update::Offer, String>),
    UpdateLater,
    InstallUpdate,
    SearchHistory,
    SearchDue(u64),
    Found(u64, Result<HashMap<Uuid, crate::domain::SearchHit>, String>),
    MatchAt(usize),
    Compose(text_editor::Action),
    SelectAction(text_editor::Action),
    Send,
    Regenerate,
    Continue,
    Edit(Uuid),
    CancelEdit,
    Stop,
    StopResult(u64, Result<(), String>),
    DismissEnded,
    Approve(Uuid, Uuid, bool),
    Approved(Result<(), String>),
    Stream(u64, Result<Change, String>),
    PickModel(Model),
    PickEffort(Effort),
    PickVerbosity(Verbosity),
    PickOptimization(Optimization),
    PickVerification(Verification),
    ToolCatalog(Result<Vec<AvailableTool>, String>),
    ToggleToolDetails(Uuid),
    ToggleRawTools(Uuid),
    ToggleTestOptions,
    Section(&'static str),
    OpenMatch,
    SettingsQuery(String),
    ToggleToolPermission(String),
    ToggleAutoVerify,
    EditVerificationTests(text_editor::Action),
    PickContextPolicy(ContextPolicy),
    PickEngineContext(EngineContext),
    PickCap(EngineContext),
    ConfirmContext(bool),
    EngineContextChanged(Result<Box<ContextChanged>, String>),

    EditLimit(TokenLimit, String),
    SaveLimit(TokenLimit),
    StepLimit(TokenLimit, u32),
    SettingsSaved(Result<Settings, String>),
    ToggleReasoning(Uuid),
    ToggleSidebar,
    DragSide,
    MoveSide(f32),
    ReleaseSide,
    ToggleInspector,
    OpenAdvanced,
    OpenSettings,
    Escape,
    Frame(Instant),
    ToggleMotion,
    Network,
    NetworkLoaded(Result<Vec<serde_json::Value>, String>),
    ToggleGpu,
    SetTheme(u8),
    Neutral,
    ProfileName(String),
    PersonalInstructions(text_editor::Action),
    SaveInstructions,
    ToggleCorePrompt,
    ToggleDate,
    PickPersonality(Personality),
    AssistantName(String),
    SaveAssistantName,
    SaveProfile,
    ToggleMore,
    TogglePin,
    Archive(Uuid, bool),
    ArchivedList,
    ExportChat(Option<Uuid>),
    Dictate,
    Dictation(crate::assist::Dictation),
    Memories(crate::assist::Remember),
    AddFiles(Vec<std::path::PathBuf>),
    FilesAdded(crate::assist::Batch),
    SourceText(Uuid, Result<String, String>),
    Flash(&'static str),
    NetworkMode(&'static str),
    NetworkChanged(Result<String, String>),
    Core(crate::space::Act),
    Web,
    PickWebApproval(WebApproval),
    WebSaved(Result<(Option<String>, Settings), String>),
    OpenLink(String),
    InspectTask(Uuid),
    Inspected(Uuid, Uuid, Result<Box<crate::domain::Artifact>, String>),
    TaskTab(&'static str, usize),
    ReviewItem(usize, bool),
    Reviewed(Uuid, Result<Vec<usize>, String>),
    ExportArtifact(Uuid),
    Exported(Result<crate::domain::Export, String>),
    Import(bool),
    HideTransfer,
    CopyChat,
    ConfirmDelete(bool),
    Delete,
    Deleted(Uuid, Result<(), String>),
    Resize(f32, f32),
    Scrolled(scrollable::Viewport),
    Bottom,
    Copy(Uuid, bool),
    Select(Uuid, bool),
    CopyDiagnostics(String),
    CopyReport,
    CopyCode(String),
    Rename,
    RenameInput(String),
    SaveTitle,
    CancelRename,
    TitleSaved(Result<Conversation, String>),
    Dismiss,
}

// Resolve the actual anchor after layout, including DPI and resized panels.
struct Anchor(Pop, Option<iced::Rectangle>);
impl iced::advanced::widget::Operation<iced::Rectangle> for Anchor {
    fn traverse(
        &mut self,
        visit: &mut dyn FnMut(&mut dyn iced::advanced::widget::Operation<iced::Rectangle>),
    ) {
        visit(self)
    }
    fn container(&mut self, id: Option<&iced::advanced::widget::Id>, bounds: iced::Rectangle) {
        if id == Some(&iced::advanced::widget::Id::new(self.0.anchor())) {
            self.1 = Some(bounds);
        }
    }
    fn finish(&self) -> iced::advanced::widget::operation::Outcome<iced::Rectangle> {
        use iced::advanced::widget::operation::Outcome;
        self.1.map_or(Outcome::None, Outcome::Some)
    }
}

/// A new greeting. Tests always see the same one.
fn greeting(before: u32) -> (u32, Option<u8>) {
    if cfg!(test) {
        return (before, Some(20));
    }
    let nanos = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .map_or(0, |t| t.subsec_nanos() / 100);
    // The clock ticks in steps, so the last choice is mixed in.
    (before.wrapping_mul(1_664_525).wrapping_add(nanos | 1), crate::day::hour())
}

pub const PROJECT_ACCESS: [&str; 6] = [
    "documents",
    "sandbox_python",
    "specialist",
    "mcp",
    "web_search",
    "web_read",
];
pub const WEB_ACCESS: [&str; 2] = ["web_search", "web_read"];

/// The address to hand to the browser. Anything but a web page is refused.
fn load_thumb(bridge: Bridge, id: Uuid) -> Task<Message> {
    Task::perform(
        async move {
            let bytes = bridge.image(id).await.ok()?;
            tokio::task::spawn_blocking(move || crate::pictures::thumb(&bytes))
                .await
                .ok()?
        },
        move |thumb| Message::ThumbLoaded(id, thumb),
    )
}

pub fn browsable(link: &str) -> Option<String> {
    let url = reqwest::Url::parse(link).ok()?;
    (matches!(url.scheme(), "https" | "http") && url.host_str().is_some())
        .then(|| url.as_str().to_owned())
}

impl CoreApp {
    pub fn boot() -> (Self, Task<Message>) {
        let endpoint =
            std::env::var("WORKBENCH_DESKTOP_URL").unwrap_or_else(|_| DEFAULT_URL.to_owned());
        let preferences = Preferences::load(&endpoint);
        let now = Instant::now();
        let visible = preferences.sidebar_visible;
        let space = preferences.space;
        let mut state = Self {
            pilot: Default::default(),
            update: Default::default(),
            updatable: !cfg!(test) && update::installed(),
            update_later: false,
            search_open: false,
            projects_open: false,
            pop: Pop::Attach,
            menu: None,
            trail: vec![],
            trail_at: 0,
            greeting: greeting(0),
            archive_query: String::new(),
            forgetting: None,
            release: None,
            daily: vec![],
            plus: None,
            menu_index: None,
            usage: None,
            usage_days: Some(7),
            instructions_editor: text_editor::Content::new(),
            lab_filter: "All",
            compare: vec![],
            lab: Default::default(),
            lab_open: false,
            trial_detail: None,
            chrome: false,
            maximized: false,
            challenge_confirm: false,
            archived: false,
            engine_state: String::new(),
            probing: false,
            import: None,
            transfer_path: String::new(),
            network: vec![],
            parked: None,
            lab_wait: false,
            lab_input: String::new(),
            lab_answer: String::new(),
            lab_tokens: 4096,
            repeats: 1,
            export_path: String::new(),
            payload: String::new(),
            preview_open: false,
            projects: vec![],
            project: None,
            project_name: String::new(),
            instructions: text_editor::Content::new(),
            effort_menu: None,
            network_live: std::env::var("CORE_NETWORK").unwrap_or_else(|_| "offline".into()),
            core: crate::space::State {
                space,
                ..Default::default()
            },
            effort_focus: false,
            speech: Default::default(),
            memories: Default::default(),
            reading: Vec::new(),
            file_queue: Vec::new(),
            fresh_files: Vec::new(),
            review_key: None,
            editing_memory: None,
            editing_project: None,
            denied: vec![],
            project_form: false,
            sources: vec![],
            source_page: 0,
            source_query: String::new(),
            source_matches: vec![],
            source_epoch: 0,
            source_panel: false,
            include_sources: true,
            preview_source: None,
            visible_turns: 48,
            workspace: None,
            workspace_tab: "Files",
            file_index: 0,
            allow_execution: false,
            draft_due: None,
            memory: String::new(),
            share: false,
            bridge: None,
            endpoint,
            endpoint_edit: None,
            inference: None,
            adapter: "polystrata",
            personal_instructions: None,
            assistant_name: None,
            conversations: Vec::new(),
            palette: None,
            command_index: 0,
            history_query: String::new(),
            hits: HashMap::new(),
            query_epoch: 0,
            searching: false,
            search_failed: false,
            ended: None,
            found: None,
            selected: None,
            transcript: Vec::new(),
            settings: None,
            token_limit_edits: HashMap::new(),
            provider: None,
            servers: None,
            model_file: None,
            desk: Default::default(),
            extras: Default::default(),
            studio: Default::default(),
            desk_work: Default::default(),
            composer: text_editor::Content::with_text(
                preferences
                    .prompts
                    .get("personal")
                    .map(String::as_str)
                    .unwrap_or(""),
            ),
            verification_tests: text_editor::Content::new(),
            tool_catalog: Vec::new(),
            preferences,
            drafts: HashMap::new(),
            before_edit: HashMap::new(),
            panel_motion: Animation::new(false).quick(),
            more: false,
            confirming_delete: false,
            start_time: now,
            now,
            resizing_side: false,
            sidebar_motion: Animation::new(visible.unwrap_or(true)).quick(),
            entrance: Animation::new(false)
                .duration(Duration::from_millis(360))
                .go(true, now),
            send_motion: Animation::new(false),
            pulse: 0.0,
            notice_until: None,
            tool_details: HashSet::new(),
            raw_tools: HashSet::new(),
            test_options: false,
            settings_section: "Appearance",
            match_open: false,
            settings_query: String::new(),
            edit: None,
            pictures: vec![],
            adding: 0,
            thumbs: HashMap::new(),
            thumbs_asked: HashSet::new(),
            draft_epoch: 0,
            dropping: false,
            viewing: None,
            source_list: vec![],
            vision: None,
            selection: None,
            reasoning_open: HashSet::new(),
            sidebar_override: visible,
            inspector_open: false,
            inspector_settings: false,

            width: 1190.0,
            height: 770.,
            pinned: true,
            checking: false,
            loading_history: false,
            saving: false,
            changing_context: false,
            pending_context: None,
            rename: None,
            error: None,
            notice: None,
            epoch: 0,
            active: None,
        };
        let mut start = state.connect();
        if state.updatable {
            match update::finish() {
                Some(Ok(())) => state.flash("Core was updated"),
                Some(Err(error)) => state.update = update::State::Failed(error),
                None => {}
            }
            if state.updates() == Some(true) {
                start = Task::batch([start, state.handle(Message::CheckUpdate)]);
            }
        }
        (state, start)
    }

    pub fn theme(&self) -> Theme {
        crate::view::theme(self.light())
    }

    /// Around the island there is nothing. The desktop shows through its round corners.
    pub fn style(&self, theme: &Theme) -> iced::theme::Style {
        let style = iced::theme::Base::base(theme);
        if self.pilot.open { iced::theme::Style { background_color: iced::Color::TRANSPARENT, ..style } } else { style }
    }

    pub fn subscription(&self) -> Subscription<Message> {
        Subscription::batch([
            self.island_ticks(),
            window::open_events().map(Message::FrameReady),
            window::close_requests().map(|_| Message::Quit),
            iced::time::every(Duration::from_secs(
                if self.provider.as_ref().is_some_and(|p| p.online) {
                    10
                } else {
                    2
                },
            ))
            .map(|_| Message::Pulse),
            if self.updatable && self.updates() == Some(true) {
                iced::time::every(Duration::from_secs(6 * 60 * 60)).map(|_| Message::CheckUpdate)
            } else {
                Subscription::none()
            },
            if !self.reduced()
                && (self.sidebar_motion.is_animating(self.now)
                    || self.panel_motion.is_animating(self.now)
                    || self.entrance.is_animating(self.now)
                    || self.send_motion.is_animating(self.now))
            {
                window::frames().map(Message::Frame)
            } else if self.draft_due.is_some()
                || self.notice.is_some()
                || (self.busy() && !self.reduced())
            {
                iced::time::every(Duration::from_millis(if self.busy() { 60 } else { 150 }))
                    .map(Message::Frame)
            } else {
                Subscription::none()
            },
            // A program can start in the middle of a reply, and end by itself at any time.
            if self.in_core() && self.selected.is_some() && (self.desk_work.running() > 0 || self.busy_here()) {
                iced::time::every(Duration::from_secs(3)).map(|_| Message::Work(crate::work::Act::Poll))
            } else {
                Subscription::none()
            },
            if self.lab_open && self.lab.state == "running" {
                iced::time::every(Duration::from_millis(900)).map(|_| Message::Lab("status"))
            } else {
                Subscription::none()
            },
            if self.resizing_side {
                event::listen_with(|event, _, _| match event {
                    iced::Event::Mouse(iced::mouse::Event::CursorMoved { position }) => {
                        Some(Message::MoveSide(position.x))
                    }
                    iced::Event::Mouse(iced::mouse::Event::ButtonReleased(_))
                    | iced::Event::Window(window::Event::Unfocused) => Some(Message::ReleaseSide),
                    _ => None,
                })
            } else {
                Subscription::none()
            },
            window::resize_events().map(|(_, size)| Message::Resize(size.width, size.height)),
            event::listen_with(|event, _, _| {
                match &event {
                    iced::Event::Window(window::Event::FileDropped(path)) => {
                        return Some(Message::DropText(path.clone()));
                    }
                    iced::Event::Window(window::Event::FileHovered(_)) => {
                        return Some(Message::Dragging(true));
                    }
                    iced::Event::Window(window::Event::FilesHoveredLeft) => {
                        return Some(Message::Dragging(false));
                    }
                    iced::Event::Mouse(iced::mouse::Event::ButtonPressed(iced::mouse::Button::Back)) => {
                        return Some(Message::Travel(-1));
                    }
                    iced::Event::Mouse(iced::mouse::Event::ButtonPressed(iced::mouse::Button::Forward)) => {
                        return Some(Message::Travel(1));
                    }
                    _ => {}
                }
                use keyboard::{Event, Key, key::Named};
                if let iced::Event::Keyboard(Event::KeyPressed {
                    key,
                    modifiers,
                    repeat: false,
                    ..
                }) = event
                {
                    match key.as_ref() {
                        Key::Named(Named::Tab) if !modifiers.command() && !modifiers.alt() => {
                            Some(Message::Traverse(modifiers.shift()))
                        }
                        Key::Named(Named::Enter) => Some(Message::MenuEnter),
                        Key::Named(Named::Escape) => Some(Message::Escape),
                        Key::Character(n) if modifiers.alt() && !modifiers.command() => n
                            .parse::<usize>()
                            .ok()
                            .and_then(|i| i.checked_sub(1))
                            .and_then(|i| PROJECT_ACCESS.get(i))
                            .map(|k| Message::Restrict(k)),
                        // The message box pastes text by itself. Core looks for a picture.
                        Key::Character("v" | "V")
                            if modifiers.command() && !modifiers.alt() && !modifiers.shift() =>
                        {
                            Some(Message::PasteImage)
                        }
                        Key::Character("e") if modifiers.alt() => Some(Message::EffortMenu),
                        Key::Character("b") if modifiers.command() => Some(Message::ToggleSidebar),
                        Key::Character("c" | "C") if modifiers.command() && modifiers.shift() => {
                            Some(Message::CopyChat)
                        }
                        Key::Character(",") if modifiers.command() => Some(Message::OpenSettings),
                        Key::Character(".") if modifiers.command() => Some(Message::QuickSetup),
                        Key::Character("o") if modifiers.command() => Some(Message::Browse),
                        Key::Character("d") if modifiers.command() => Some(Message::Dictate),
                        Key::Character("1") if modifiers.command() => {
                            Some(Message::Core(crate::space::Act::Go(Space::Thread)))
                        }
                        Key::Character("2") if modifiers.command() => {
                            Some(Message::Core(crate::space::Act::Go(Space::Core)))
                        }
                        Key::Character("3") if modifiers.command() => Some(Message::Pilot(crate::flight::Act::Open)),
                        Key::Character("n") if modifiers.command() => Some(Message::Create),
                        Key::Character("k") if modifiers.command() => Some(Message::Palette),
                        Key::Character("f") if modifiers.command() => Some(Message::SearchHistory),
                        Key::Named(Named::ArrowLeft) if modifiers.alt() => Some(Message::Travel(-1)),
                        Key::Named(Named::ArrowRight) if modifiers.alt() => Some(Message::Travel(1)),
                        Key::Named(Named::ArrowDown) => Some(Message::Step(1)),
                        Key::Named(Named::ArrowUp) => Some(Message::Step(-1)),
                        Key::Named(Named::ArrowRight) => Some(Message::Nudge(1)),
                        Key::Named(Named::ArrowLeft) => Some(Message::Nudge(-1)),
                        _ => None,
                    }
                } else {
                    None
                }
            }),
        ])
    }

    /// The open menu, whichever it is. The mouse and the arrow keys share this list.
    pub fn menu_actions(&self) -> Vec<Entry> {
        if let Some(menu) = self.menu {
            return self.title_menu(menu);
        }
        if self.plus.is_some() {
            return match self.pop {
                Pop::Attach => vec![
                    ("\u{eb9f}", "Add image".into(), "Ctrl+V", cfg!(windows).then_some(Message::AddImage)),
                    ("\u{e8e5}", "Open files".into(), "Ctrl+O", Some(Message::Browse)),
                    ("\u{e77f}", "Paste".into(), "Clipboard", Some(Message::PasteText)),
                    ("\u{e8c1}", "Text from image".into(), "", cfg!(windows).then_some(Message::BrowseImage)),
                    LINE,
                    ("\u{e790}", "Create image".into(), "", (!self.in_core()).then_some(Message::Studio(crate::studio::Act::Make(Some(crate::studio::Making::Image))))),
                    ("\u{e714}", "Create video".into(), "", (!self.in_core()).then_some(Message::Studio(crate::studio::Act::Make(Some(crate::studio::Making::Video))))),
                    LINE,
                    ("\u{e8a5}", "Sources & memory".into(), "", Some(Message::Sources)),
                ],
                Pop::Effort => {
                    let now = self.settings.as_ref().map(|s| s.reasoning);
                    self.model()
                        .map(|m| m.capabilities.reasoning.as_slice())
                        .unwrap_or_default()
                        .iter()
                        .map(|effort| {
                            let mark = if now == Some(*effort) { "\u{e73e}" } else { "" };
                            (mark, effort.to_string().into(), "", self.settings_editable().then_some(Message::PickEffort(*effort)))
                        })
                        .collect()
                }
                Pop::Access => Access::ALL
                    .iter()
                    .map(|access| {
                        let mark = if self.access() == *access { "\u{e73e}" } else { "" };
                        let choose = Message::Core(crate::space::Act::Access(*access));
                        (mark, access.to_string().into(), "", self.settings_editable().then_some(choose))
                    })
                    .collect(),
                Pop::Project => self.project_menu(),
                Pop::Context => vec![],
            };
        }
        if let Some(id) = self.selected
            && self.more
            && !self.confirming_delete
        {
            let archived = self.conversations.iter().any(|c| c.id == id && c.archived);
            return vec![
                ("\u{e718}", if self.is_favorite(id) { "Unpin" } else { "Pin chat" }.into(), "", Some(Message::TogglePin)),
                ("\u{e70f}", "Rename".into(), "", Some(Message::Rename)),
                ("\u{e7b8}", if archived { "Unarchive" } else { "Archive" }.into(), "", Some(Message::Archive(id, !archived))),
                LINE,
                ("\u{e898}", "Export".into(), "", Some(Message::ExportChat(Some(id)))),
                ("\u{e8c8}", "Copy chat".into(), "Markdown", (!self.transcript.is_empty()).then_some(Message::CopyChat)),
                ("\u{e9d9}", "Reply details".into(), "Speed, tokens", Some(Message::ToggleInspector)),
                LINE,
                ("\u{e74d}", "Delete…".into(), "", Some(Message::ConfirmDelete(true))),
            ];
        }
        vec![]
    }

    pub fn project_menu(&self) -> Vec<Entry> {
        let live = self.settings_editable();
        let mark = |on: bool| if on { "\u{e73e}" } else { "" };
        let mut list: Vec<Entry> = vec![(mark(self.project.is_none()), "No project".into(), "", live.then_some(Message::PickProject(None)))];
        list.extend(self.projects.iter().map(|p| -> Entry {
            (
                mark(self.project.as_ref().is_some_and(|open| open.id == p.id)),
                crate::view::ellipsize(&p.name, 26).into_owned().into(),
                "",
                live.then(|| Message::PickProject(Some(p.clone()))),
            )
        }));
        list.push(LINE);
        list.push(("\u{e710}", "New project".into(), "", live.then_some(Message::ProjectForm)));
        if self.project.is_some() {
            list.push(("\u{e70f}", "Instructions and access".into(), "", live.then_some(Message::EditProject)));
            list.push(("\u{e8a5}", "Sources & memory".into(), "", live.then_some(Message::Sources)));
        }
        list
    }

    fn title_menu(&self, menu: usize) -> Vec<Entry> {
        use crate::space::Act;
        let live = self.settings_editable();
        let browse = self.can_browse();
        let written = self.composer.selection().is_some();
        let answer = self.transcript.iter().rev().find(|entry| entry.turn.role == Role::Assistant);
        match menu {
            0 => vec![
                ("\u{e70f}", "New chat".into(), "Ctrl+N", browse.then_some(Message::Create)),
                if self.in_core() {
                    ("\u{e8b7}", "Open folder…".into(), "", live.then_some(Message::Core(Act::PickFolder)))
                } else {
                    ("\u{e8b7}", "New project…".into(), "", live.then_some(Message::ProjectForm))
                },
                ("\u{e8e5}", "Add files…".into(), "Ctrl+O", live.then_some(Message::Browse)),
                LINE,
                ("\u{e898}", "Export this chat".into(), "", self.selected.filter(|_| live).map(|id| Message::ExportChat(Some(id)))),
                ("\u{e7b8}", "Archived chats".into(), "", Some(Message::Preferences("Archived chats"))),
                LINE,
                ("\u{e713}", "Settings".into(), "Ctrl+,", Some(Message::OpenSettings)),
                ("\u{e7e8}", "Exit".into(), "Alt+F4", Some(Message::Quit)),
            ],
            1 => vec![
                ("\u{e8c6}", "Cut".into(), "Ctrl+X", written.then_some(Message::CutDraft)),
                ("\u{e8c8}", "Copy".into(), "Ctrl+C", written.then_some(Message::CopyDraft)),
                ("\u{e77f}", "Paste".into(), "Ctrl+V", live.then_some(Message::PasteText)),
                ("\u{e8b3}", "Select all".into(), "Ctrl+A", (!self.composer.text().trim().is_empty()).then_some(Message::SelectAll)),
                LINE,
                ("\u{e70f}", "Edit last message".into(), "", self.latest_prompt().filter(|_| live).map(|p| Message::Edit(p.id))),
                ("\u{e8c8}", "Copy last answer".into(), "", answer.map(|a| Message::Copy(a.turn.id, false))),
                ("\u{e8c8}", "Copy chat".into(), "Ctrl+Shift+C", answer.map(|_| Message::CopyChat)),
                LINE,
                ("\u{e721}", "Search chats".into(), "Ctrl+F", Some(Message::SearchHistory)),
            ],
            2 => vec![
                ("\u{e700}", "Sidebar".into(), "Ctrl+B", Some(Message::ToggleSidebar)),
                (if self.in_core() { "" } else { "\u{e73e}" }, "Thread".into(), "Ctrl+1", browse.then_some(Message::Core(Act::Go(Space::Thread)))),
                (if self.in_core() { "\u{e73e}" } else { "" }, "Core".into(), "Ctrl+2", browse.then_some(Message::Core(Act::Go(Space::Core)))),
                ("\u{e7c9}", "Pilot".into(), "Ctrl+3", Some(Message::Pilot(crate::flight::Act::Open))),
                LINE,
                ("\u{e72b}", "Back".into(), "Alt+Left", self.can_travel(-1).then_some(Message::Travel(-1))),
                ("\u{e72a}", "Forward".into(), "Alt+Right", self.can_travel(1).then_some(Message::Travel(1))),
                LINE,
                ("\u{e9d9}", "Reply details".into(), "", answer.map(|_| Message::ToggleInspector)),
                (
                    "\u{e790}",
                    if self.light() { "Dark theme" } else { "Light theme" }.into(),
                    "",
                    Some(Message::SetTheme(u8::from(!self.light()))),
                ),
            ],
            _ => vec![
                ("\u{e756}", "Commands".into(), "Ctrl+K", Some(Message::Palette)),
                ("\u{e72e}", "Privacy and data".into(), "", Some(Message::Preferences("Privacy"))),
                LINE,
                ("\u{e72c}", "Check for updates".into(), "", self.updatable.then_some(Message::Preferences("About"))),
                ("\u{e946}", "About Core".into(), "", Some(Message::Preferences("About"))),
            ],
        }
    }

    pub fn commands(&self) -> Vec<(String, Message)> {
        use Message::*;
        let q = self.palette.as_deref().unwrap_or("").trim().to_lowercase();
        let mut list = vec![
            ("Search conversations     Ctrl+F", SearchHistory),
            ("Toggle sidebar     Ctrl+B", ToggleSidebar),
            ("Pilot     Let the model use this PC", Pilot(crate::flight::Act::Open)),
            ("Appearance", Preferences("Appearance")),
            ("Your name and instructions", Preferences("Personal")),
            ("Token usage", Preferences("Usage")),
            ("Archived chats", Preferences("Archived chats")),
            ("Memory", Preferences("Projects & memory")),
            ("Images and video", Preferences("Images & video")),
            ("Connectors and plugins", Preferences("Connectors & plugins")),
            ("Dictation and microphone", Preferences("Voice")),
            ("Privacy and data", Preferences("Privacy")),
            ("Models and connection", Preferences("Models")),
            ("Agents and permissions", Preferences("Agents & tools")),
            ("Reply details     Speed and tokens", ToggleInspector),
            ("Updates and version", Preferences("About")),
        ];
        if matches!(self.update, update::State::Ready(_)) && self.can_restart() {
            list.insert(0, ("Restart and update", InstallUpdate));
        } else if self.updatable {
            list.push(("Check for updates", CheckUpdate));
        }
        if self.settings_editable() {
            list.splice(
                0..0,
                [
                    ("New conversation     Ctrl+N", Create),
                    ("Files in this chat", Sources),
                    ("Context     Ctrl+.", QuickSetup),
                    ("Thinking level", Popup(Pop::Effort)),
                    ("New project", ProjectForm),
                    ("Add an image · read text", BrowseImage),
                    ("Paste text into draft", PasteText),
                    ("Attach a local file", Browse),
                    ("Performance lab", Lab("open")),
                ],
            );
        }
        if self.settings_editable() {
            use crate::space::Act;
            list.insert(
                1,
                if self.in_core() {
                    ("Go to Thread     Ctrl+1", Core(Act::Go(Space::Thread)))
                } else {
                    ("Go to Core     Ctrl+2", Core(Act::Go(Space::Core)))
                },
            );
            if self.in_core() {
                list.insert(2, ("Choose the folder Core works in", Core(Act::PickFolder)));
                if self.selected.is_some() {
                    list.insert(3, ("Tidy up the context", Core(Act::Compact)));
                }
            }
        }
        if self.selected.is_some() && self.settings_editable() {
            list.push(("Chat options", ToggleMore));
            if let Some(prompt) = self.latest_prompt() {
                list.push(("Edit last message", Edit(prompt.id)));
            }
            if let Some(answer) = self
                .transcript
                .iter()
                .rev()
                .find(|entry| entry.turn.role == Role::Assistant)
            {
                list.push(("Copy last answer", Copy(answer.turn.id, false)));
            }
            if self.may_generate() {
                list.push(("Regenerate last answer", Regenerate));
            }
        }
        let mut list: Vec<_> = list
            .into_iter()
            .map(|(label, message)| (label.to_owned(), message))
            .collect();
        if self.settings_editable()
            && let Some(provider) = &self.provider
        {
            list.extend(
                provider
                    .models
                    .iter()
                    .map(|m| (format!("Use model · {}", m.id), PickModel(m.clone()))),
            );
        }
        if self.settings_editable() {
            list.extend(self.places().into_iter().map(|place| (format!("Use model · {place}"), place.message())));
        }
        list.retain(|(title, _)| {
            q.split_whitespace()
                .all(|word| title.to_lowercase().contains(word))
        });
        list
    }
    pub fn web_blocked(&self) -> bool {
        self.project
            .as_ref()
            .is_some_and(|p| p.denied.iter().any(|k| WEB_ACCESS.contains(&k.as_str())))
    }
    pub fn web_on(&self) -> bool {
        self.network_live != "offline"
            && !self.web_blocked()
            && self.settings.as_ref().is_some_and(|s| {
                s.verification != Verification::Off
                    && WEB_ACCESS
                        .iter()
                        .all(|k| s.tool_permissions.iter().any(|p| p == k))
            })
    }
    /// Turns web access on or off as one step: the network policy, then the tools.
    fn save_web(&mut self, on: bool) -> Task<Message> {
        let (Some(bridge), Some(mut settings)) = (self.bridge.clone(), self.settings.clone())
        else {
            return Task::none();
        };
        settings
            .tool_permissions
            .retain(|p| !WEB_ACCESS.contains(&p.as_str()));
        if on {
            settings
                .tool_permissions
                .extend(WEB_ACCESS.map(str::to_owned));
            if settings.verification == Verification::Off {
                settings.verification = Verification::Auto;
            }
        }
        // Connected also serves configured services, so only the person changes that one.
        let mode = match (on, self.network_live.as_str()) {
            (true, "offline") => Some("local-first"),
            (false, "local-first") => Some("offline"),
            _ => None,
        };
        self.saving = true;
        Task::perform(
            async move {
                if let Some(mode) = mode {
                    bridge.set_network(mode).await.map_err(|e| e.to_string())?;
                }
                bridge
                    .save_settings(&settings)
                    .await
                    .map(|settings| (mode.map(str::to_owned), settings))
                    .map_err(|e| e.to_string())
            },
            Message::WebSaved,
        )
    }
    pub fn busy(&self) -> bool {
        self.active.is_some()
    }

    /// Other chats can be read while a reply is written, as soon as the service has started it.
    pub fn can_browse(&self) -> bool {
        self.connected()
            && !self.saving
            && !self.switching()
            && self.active.as_ref().is_none_or(|job| job.chat.is_some())
    }

    /// A reply is being written in a chat that is not on screen.
    pub fn away(&self) -> bool {
        self.parked.is_some()
    }

    /// The chat that is being answered.
    /// The reply that is being written.
    pub fn running_reply(&self) -> Option<Uuid> {
        self.active.as_ref().and_then(|job| job.id)
    }

    pub fn working_chat(&self) -> Option<Uuid> {
        self.active.as_ref().and_then(|job| job.chat)
    }

    /// The name of a chat. One that has none yet goes by its first message, so it is not mistaken for an empty one.
    pub fn chat_title(&self, id: Option<Uuid>) -> String {
        let row = id.and_then(|id| self.conversations.iter().find(|row| row.id == id));
        match row {
            Some(row) if row.title != UNNAMED => row.title.clone(),
            _ => self
                .parked
                .as_ref()
                .filter(|_| id == self.working_chat())
                .and_then(|turns| turns.iter().find(|entry| entry.turn.role == Role::User))
                .map(|entry| entry.turn.content.split_whitespace().collect::<Vec<_>>().join(" "))
                .filter(|text| !text.is_empty())
                .unwrap_or_else(|| "another chat".into()),
        }
    }

    /// The name of the chat whose reply ended out of sight. The service may have given it one since.
    pub fn ended_title(&self, ended: &Ended) -> String {
        let now = self.chat_title(ended.chat);
        if now == "another chat" { ended.title.clone() } else { now }
    }

    fn end_away(&mut self, chat: Option<Uuid>, title: String, how: Ending) {
        self.ended = Some(Ended { chat, title, how });
    }

    /// A reply is being written in the chat on screen.
    pub fn busy_here(&self) -> bool {
        self.busy() && !self.away()
    }

    /// Whether the running reply waits for a yes or no.
    pub fn asks(&self) -> bool {
        self.busy()
            && self
                .parked
                .as_ref()
                .unwrap_or(&self.transcript)
                .last()
                .is_some_and(|entry| entry.turn.tool_runs.iter().any(|run| run.approval.is_some()))
    }

    fn live(&mut self) -> Option<&mut Presented> {
        self.parked.as_mut().unwrap_or(&mut self.transcript).last_mut()
    }

    /// Keeps the running reply, which goes on in the background, before another chat takes its place on screen.
    pub(crate) fn park(&mut self) {
        if self.busy() && self.parked.is_none() {
            self.parked = Some(std::mem::take(&mut self.transcript));
            self.review_key = None;
        }
    }

    /// Shows the chat that is being answered again, as far as it is.
    fn come_back(&mut self) -> Task<Message> {
        let (Some(live), Some(chat)) = (self.parked.take(), self.working_chat()) else {
            return Task::none();
        };
        self.switch_chat(Some(chat));
        if let Some(row) = self.conversations.iter().find(|row| row.id == chat).cloned() {
            self.enter(row.kind);
            self.project = self.projects.iter().find(|p| Some(p.id) == row.project_id).cloned();
        }
        self.transcript = live;
        self.error = None;
        let load = match self.bridge.clone() {
            Some(b) => {
                let epoch = self.source_epoch;
                Task::perform(
                    async move { b.sources(chat, None, None).await.unwrap_or_default() },
                    move |rows| Message::SourceSync(epoch, chat, rows),
                )
            }
            None => Task::none(),
        };
        Task::batch([load, bottom(), focus_box()])
    }

    pub fn stopping(&self) -> bool {
        self.active.as_ref().is_some_and(|job| job.stopping)
    }

    fn matching(&self, archived: bool) -> impl Iterator<Item = &Conversation> {
        let query = self.history_query.trim().to_lowercase();
        let project = self.project.as_ref().map(|p| p.id);
        self.conversations.iter().filter(move |c| {
            c.archived == archived
                && c.project_id == project
                && (c.title.to_lowercase().contains(&query) || self.hits.contains_key(&c.id))
        })
    }

    /// The chats a search shows, Thread and Core together. The count, the list and Enter all go by this.
    pub fn matches(&self) -> Vec<&Conversation> {
        let mut rows: Vec<_> = self.matching(self.archived).collect();
        rows.sort_by_key(|c| (c.kind != self.core.space, !self.is_favorite(c.id)));
        rows
    }

    /// Matches on the other side of the archive.
    pub fn matches_elsewhere(&self) -> usize {
        self.matching(!self.archived).count()
    }

    pub fn search_result(&self) -> Option<Uuid> {
        if !self.history_query.trim().is_empty() {
            return self.matches().first().map(|c| c.id);
        }
        self.conversations
            .iter()
            .filter(|c| c.archived == self.archived && self.listed(c))
            .min_by_key(|c| !self.is_favorite(c.id))
            .map(|c| c.id)
    }

    pub fn switching(&self) -> bool {
        self.loading_history || self.checking
    }

    /// Core runs, but no model answers and none is being loaded.
    pub fn modelless(&self) -> bool {
        self.connected()
            && !matches!(self.engine_state.as_str(), "loading" | "restarting" | "ready" | "failed")
            && std::env::var("CORE_MANAGED").as_deref() != Ok("0")
            && self
                .provider
                .as_ref()
                .is_some_and(|p| !p.online || p.models.is_empty())
    }

    fn find_servers(&self) -> Task<Message> {
        match self.bridge.clone() {
            Some(bridge) if self.modelless() => Task::perform(
                async move { bridge.find().await.unwrap_or_default() },
                Message::ServersFound,
            ),
            _ => Task::none(),
        }
    }

    pub fn connected(&self) -> bool {
        self.settings.is_some() && !self.checking
    }

    pub fn sidebar_size(&self) -> f32 {
        let max = (self.width
            - if self.inspector_open && self.width >= 1130. {
                830.
            } else {
                490.
            })
        .clamp(244., 384.);
        self.preferences
            .sidebar_size
            .unwrap_or(258.)
            .clamp(244., max)
    }

    pub fn sidebar_open(&self) -> bool {
        self.sidebar_override.unwrap_or(self.width >= 880.0)
    }

    pub fn model(&self) -> Option<&Model> {
        let models = &self.provider.as_ref()?.models;
        let key = &self.settings.as_ref()?.model;
        if key.is_empty() {
            models.first()
        } else {
            models.iter().find(|model| &model.id == key)
        }
    }

    /// The next message can be written during a reply, once the sent one has left the box.
    /// Pictures can join the message that is being written.
    pub fn can_attach(&self) -> bool {
        self.connected()
            && self.can_draft()
            && !self.switching()
            && !self.saving
            && !self.listening()
            && !self.lab_open
            && !self.inspector_settings_open()
            && self.workspace.is_none()
    }

    fn inspector_settings_open(&self) -> bool {
        self.inspector_open && self.inspector_settings
    }

    pub fn sees_images(&self) -> bool {
        self.model().is_some_and(|model| model.capabilities.images)
    }

    /// Something is ready to send: words, or a picture on its own.
    pub fn has_message(&self) -> bool {
        !self.composer.text().trim().is_empty() || !self.pictures.is_empty()
    }

    pub fn can_draft(&self) -> bool {
        self.active
            .as_ref()
            .is_none_or(|job| job.id.is_some() || !job.consumes_draft)
    }

    pub fn may_generate(&self) -> bool {
        !self.listening()
            && !self.busy()
            && !self.switching()
            && !self.saving
            && self.connected()
            && (self.model().is_some()
                && self
                    .provider
                    .as_ref()
                    .is_some_and(|provider| provider.online)
                || self
                    .settings
                    .as_ref()
                    .is_some_and(|settings| settings.verification != Verification::Off))
    }

    pub fn title(&self) -> &str {
        self.selected
            .and_then(|id| self.conversations.iter().find(|entry| entry.id == id))
            .map_or("New conversation", |entry| &entry.title)
    }

    pub fn latest_prompt(&self) -> Option<&Turn> {
        self.transcript
            .iter()
            .rev()
            .map(|entry| &entry.turn)
            .find(|turn| turn.role == Role::User)
    }

    fn load_usage(&self) -> Task<Message> {
        let Some(b) = self.bridge.clone() else {
            return Task::none();
        };
        let days = b.clone();
        Task::batch([
            Task::perform(async move { b.usage().await.map_err(|e| e.to_string()) }, Message::UsageLoaded),
            Task::perform(async move { days.daily().await.unwrap_or_default() }, Message::DailyLoaded),
        ])
    }

    /// Removes every trace of a deleted chat from the window.
    fn forget(&mut self, id: Uuid) {
        self.conversations.retain(|c| c.id != id);
        if self.selected == Some(id) {
            self.transcript.clear();
            self.switch_chat(None);
        }
        self.drafts.remove(&Some(id));
        self.preferences.draft_tests.remove(&id.to_string());
        self.preferences.prompts.remove(&id.to_string());
        self.preferences.pins.remove(&id);
        self.before_edit.remove(&id);
        self.save_preferences();
    }

    fn place(&self) -> Place {
        Place {
            space: self.core.space,
            project: self.project.as_ref().map(|p| p.id),
            chat: self.selected,
            settings: self.inspector_open && self.inspector_settings,
        }
    }

    /// Remembers the page on screen. Pages on the way, while a chat loads, do not count.
    fn note_place(&mut self) {
        if !self.connected() || self.loading_history {
            return;
        }
        let here = self.place();
        if self.trail.get(self.trail_at) == Some(&here) {
            return;
        }
        self.trail.truncate(self.trail_at + 1);
        self.trail.push(here);
        if self.trail.len() > 60 {
            self.trail.remove(0);
        }
        self.trail_at = self.trail.len() - 1;
    }

    /// The next page in a direction. Deleted chats are passed over.
    fn stop_at(&self, step: i32) -> Option<usize> {
        let here = self.place();
        let mut at = self.trail_at as i32;
        loop {
            at += step.signum();
            let place = self.trail.get(usize::try_from(at).ok()?)?;
            let alive = place.chat.is_none_or(|id| self.conversations.iter().any(|c| c.id == id));
            if alive && *place != here {
                return Some(at as usize);
            }
        }
    }

    pub fn can_travel(&self, step: i32) -> bool {
        self.can_browse() && !self.project_form && step != 0 && self.stop_at(step).is_some()
    }

    fn travel(&mut self, step: i32) -> Task<Message> {
        if !self.can_travel(step) {
            return Task::none();
        }
        let Some(at) = self.stop_at(step) else {
            return Task::none();
        };
        self.trail_at = at;
        let to = self.trail[at].clone();
        self.palette = None;
        self.search_open = false;
        self.workspace = None;
        self.preview_source = None;
        self.source_panel = false;
        self.lab_open = false;
        if to.settings {
            return self.handle(Message::OpenSettings);
        }
        if self.inspector_settings {
            self.inspector_open = false;
        }
        let here = self.place();
        if here == to {
            return focus_box();
        }
        if let Some(id) = to.chat {
            return self.handle(Message::Open(id));
        }
        if here.space != to.space {
            self.core.left = None;
            let _ = self.handle(Message::Core(crate::space::Act::Go(to.space)));
        }
        self.project = self.projects.iter().find(|p| Some(p.id) == to.project).cloned();
        self.handle(Message::Create)
    }

    pub fn is_favorite(&self, id: Uuid) -> bool {
        self.preferences.pins.contains(&id)
    }
    pub fn gpu(&self) -> bool {
        self.preferences.gpu
    }
    pub fn light(&self) -> bool {
        match self.preferences.appearance {
            1 => true,
            2 => std::env::var("CORE_LIGHT").as_deref() == Ok("1"),
            _ => false,
        }
    }
    pub fn appearance(&self) -> &'static str {
        match self.preferences.appearance {
            1 => "Light",
            2 => "System",
            _ => "Dark",
        }
    }
    pub fn name(&self) -> &str {
        &self.preferences.name
    }
    pub fn neutral(&self) -> bool {
        self.preferences.neutral
    }
    pub fn reduced(&self) -> bool {
        self.preferences.reduce_motion
    }

    pub fn updates(&self) -> Option<bool> {
        self.preferences.updates
    }

    /// Setup has to close Core, so it waits for work that would be lost.
    pub fn can_restart(&self) -> bool {
        !self.busy()
            && !self.saving
            && self.lab.state != "running"
    }

    pub(crate) fn save_preferences(&mut self) {
        if self.preferences.store(&self.endpoint).is_err() {
            self.error = Some("Could not save desktop preferences for the next launch.".into());
        }
    }

    pub(crate) fn draft_key(&self) -> String {
        self.draft_slot()
            .map(|id| id.to_string())
            .unwrap_or_else(|| "personal".to_string())
    }

    pub(crate) fn persist_prompt(&mut self) {
        self.draft_due = None;
        if self.edit.is_some() || cfg!(test) {
            return;
        }
        let key = self.draft_key();
        let text = self.composer.text();
        let tests = self.verification_tests.text();
        if tests.trim().is_empty() {
            self.preferences.draft_tests.remove(&key);
        } else {
            self.preferences.draft_tests.insert(key.clone(), tests);
        }
        if text.is_empty() {
            self.preferences.prompts.remove(&key);
        } else {
            self.preferences.prompts.insert(key, text);
        }
        self.save_preferences();
    }

    pub(crate) fn remember_draft(&mut self) {
        if self.draft_due.is_some() {
            self.persist_prompt()
        }
        let draft = Draft {
            prompt: std::mem::take(&mut self.composer),
            tests: std::mem::take(&mut self.verification_tests),
            edit: self.edit.take(),
            pictures: std::mem::take(&mut self.pictures),
        };
        self.draft_epoch += 1;
        self.adding = 0;
        if !draft.pictures.is_empty()
            || draft.edit.is_some()
            || !draft.prompt.text().is_empty()
            || !draft.tests.text().is_empty()
        {
            self.drafts.insert(self.draft_slot(), draft);
        }
    }

    fn finish_composing(&mut self) {
        let saved = self
            .edit
            .take()
            .and_then(|_| self.selected)
            .and_then(|chat| self.before_edit.remove(&chat))
            .unwrap_or_default();
        self.composer = saved.prompt;
        self.pictures = saved.pictures;
        self.verification_tests = saved.tests;
        self.test_options = false;
    }

    pub(crate) fn clear_search(&mut self) {
        self.query_epoch += 1;
        self.hits.clear();
        self.history_query.clear();
        self.searching = false;
        self.search_failed = false;
        self.found = None;
    }

    pub(crate) fn switch_chat(&mut self, id: Option<Uuid>) {
        self.found = None;
        self.stop_voice();
        self.visible_turns = 48;
        self.preview_source = None;
        self.remember_draft();
        self.workspace = None;
        self.allow_execution = false;
        self.include_sources = true;
        self.share = false;
        self.source_epoch += 1;
        self.sources.clear();
        self.fresh_files.clear();
        self.memory.clear();
        self.editing_memory = None;
        self.project_form = false;
        self.source_panel = false;
        self.clear_work();
        self.greeting = greeting(self.greeting.0);
        self.selected = id;
        let draft = self
            .drafts
            .remove(&self.draft_slot())
            .unwrap_or_default();
        self.composer = draft.prompt;
        self.pictures = draft.pictures;
        if self.composer.text().is_empty()
            && let Some(text) = self.preferences.prompts.get(&self.draft_key())
        {
            self.composer = text_editor::Content::with_text(text);
        }
        self.verification_tests = draft.tests;
        if self.verification_tests.text().is_empty()
            && let Some(tests) = self.preferences.draft_tests.get(&self.draft_key())
        {
            self.verification_tests = text_editor::Content::with_text(tests);
        }
        self.edit = draft
            .edit
            .filter(|id| Some(*id) == self.latest_prompt().map(|t| t.id));
        self.test_options = false;
        self.selection = None;
        self.reasoning_open.clear();
        self.tool_details.clear();
        self.raw_tools.clear();
        self.rename = None;
        self.pinned = true;
        self.notice = None;
        self.entrance = Animation::new(false)
            .duration(Duration::from_millis(360))
            .go(true, self.now);
    }

    pub fn has_draft(&self, id: Uuid) -> bool {
        self.drafts.contains_key(&Some(id))
            || self.preferences.prompts.contains_key(&id.to_string())
            || self.preferences.draft_tests.contains_key(&id.to_string())
    }

    fn chat_markdown(&self) -> String {
        let mut out = format!("# {}\n", self.title());
        for entry in &self.transcript {
            let name = if entry.turn.role == Role::User {
                "You"
            } else {
                "Core"
            };
            out.push_str(&format!("\n## {name}\n\n{}\n", entry.turn.content));
        }
        out
    }

    pub fn update(&mut self, message: Message) -> Task<Message> {
        if matches!(message, Message::Focused) || self.grounded(&message) {
            return Task::none();
        }
        if self.pilot.open && matches!(message, Message::Escape) {
            return self.step_back();
        }
        if let Message::Pilot(act) = message {
            return self.fly(act);
        }
        if self.project_form
            && matches!(
                message,
                Message::Palette
                    | Message::OpenSettings
                    | Message::QuickSetup
                    | Message::ToggleSidebar
                    | Message::Browse
                    | Message::Create
                    | Message::SearchHistory
                    | Message::Send
            )
        {
            return Task::none();
        }
        if self.review_key.is_some() && matches!(message, Message::Escape) {
            self.review_key = None;
            return Task::none();
        }
        if let Message::Nudge(delta) = message {
            // Left and right only move the effort shortcut. Text fields handle their own.
            return if let Some(menu) = self.menu {
                self.menu = Some((menu as i32 + i32::from(delta)).rem_euclid(MENUS.len() as i32) as usize);
                self.menu_index = None;
                Task::none()
            } else if self.effort_menu.is_some() {
                self.update(Message::Step(delta.into()))
            } else {
                Task::none()
            };
        }
        if let Some(idx) = self.effort_menu {
            let choices = self
                .model()
                .map(|m| m.capabilities.reasoning.clone())
                .unwrap_or_default();
            match message {
                Message::Escape | Message::EffortMenu => {
                    self.effort_menu = None;
                    self.effort_focus = true;
                    return Task::none();
                }
                Message::Step(_) | Message::Traverse(_) if !choices.is_empty() => {
                    let d = match message {
                        Message::Step(d) => d as i32,
                        Message::Traverse(true) => -1,
                        _ => 1,
                    };
                    self.effort_menu =
                        Some((idx as i32 + d).rem_euclid(choices.len() as i32) as usize);
                    return Task::none();
                }
                Message::MenuEnter => {
                    self.effort_menu = None;
                    if let Some(e) = choices.get(idx) {
                        return self.update(Message::PickEffort(*e));
                    }
                    return Task::none();
                }
                Message::PickEffort(_)
                | Message::Section(_)
                | Message::OpenSettings
                | Message::SettingsQuery(_)
                | Message::Palette
                | Message::QuickSetup
                | Message::SearchHistory
                | Message::ToggleInspector => self.effort_menu = None,
                _ => {}
            }
        }
        if self.effort_focus
            && matches!(message, Message::MenuEnter)
            && self.inspector_open
            && self.settings_section == "Models"
        {
            return self.update(Message::EffortMenu);
        }
        if matches!(
            message,
            Message::Traverse(_)
                | Message::Escape
                | Message::SettingsQuery(_)
                | Message::Section(_)
                | Message::OpenSettings
                | Message::PickModel(_)
        ) {
            self.effort_focus = false;
        }
        if let Message::Traverse(reverse) = message {
            if self.more || self.menu.is_some() || self.plus.is_some() || self.palette.is_some() {
                return self.update(Message::Step(if reverse { -1 } else { 1 }));
            }
            if self.search_open {
                return operation::focus(SEARCH_HISTORY);
            }
            let moved = if reverse {
                operation::focus_previous()
            } else {
                operation::focus_next()
            };
            return if self.inspector_open && self.inspector_settings {
                moved.chain(iced::advanced::widget::operate(crate::view::show_focused(
                    SETTINGS_BODY,
                )))
            } else {
                moved
            };
        }
        if self.more || self.menu.is_some() || self.plus.is_some() {
            let choices = self.menu_actions();
            match message {
                Message::Step(delta) if !choices.is_empty() => {
                    let n = choices.len() as i32;
                    let mut at = self.menu_index.map_or(if delta > 0 { -1 } else { n }, |i| i as i32);
                    // Dividing lines are passed over.
                    for _ in 0..n {
                        at = (at + delta.signum()).rem_euclid(n);
                        if !choices[at as usize].1.is_empty() {
                            break;
                        }
                    }
                    self.menu_index = Some(at as usize);
                    return Task::none();
                }
                Message::MenuEnter => {
                    if let Some(i) = self.menu_index
                        && let Some((_, _, _, Some(choice))) = choices.get(i)
                    {
                        return self.update(choice.clone());
                    }
                    return Task::none();
                }
                Message::Send | Message::Compose(_) => return Task::none(),
                _ => {}
            }
        }
        if matches!(message, Message::MenuEnter) {
            return Task::none();
        }
        if matches!(message, Message::Step(_)) && self.palette.is_none() {
            return Task::none();
        }
        self.now = Instant::now();
        if !matches!(
            message,
            Message::Frame(_)
                | Message::Pulse
                | Message::Refreshed(_)
                | Message::ServersFound(_)
                | Message::ModelFile(crate::model_file::Step::Look | crate::model_file::Step::Came(_))
                | Message::Studio(crate::studio::Act::Look | crate::studio::Act::Came(_) | crate::studio::Act::Voice | crate::studio::Act::VoiceCame(_) | crate::studio::Act::Quiet(..))
                | Message::Extras(crate::extras::Act::Load | crate::extras::Act::Connectors(_) | crate::extras::Act::Plugins(_))
                | Message::Cloud(crate::cloud::Act::Look | crate::cloud::Act::Came(_) | crate::cloud::Act::Starter | crate::cloud::Act::Started(_))
                | Message::Probed(_, _)
                | Message::Scrolled(_)
                | Message::Resize(..)
                | Message::ClosePopup
                | Message::ToggleMore
                | Message::ConfirmDelete(_)
                | Message::Delete
                | Message::DailyLoaded(_)
                | Message::UsageLoaded(_)
                | Message::Chrome(_)
                | Message::Zoomed(_)
                | Message::Escape
                | Message::HistoryUpdated(_)
                | Message::ToolCatalog(_)
        ) {
            self.more = false;
            self.confirming_delete = false;
            if !matches!(
                message,
                Message::Menu(_)
                    | Message::MenuOver(_)
                    | Message::Stream(..)
                    | Message::Found(..)
                    | Message::SearchDue(_)
                    | Message::SourceSync(..)
                    | Message::ThumbLoaded(..)
            ) {
                self.menu = None;
            }
        }
        if matches!(message, Message::Frame(_)) {
            return self.handle(message);
        }
        if matches!(
            message,
            Message::Browse
                | Message::Sources
                | Message::OpenSettings
                | Message::Create
                | Message::Palette
                | Message::ToggleSidebar
                | Message::Menu(_)
                | Message::Open(_)
                | Message::ProjectForm
                | Message::EditProject
                | Message::PickProject(_)
                | Message::PickEffort(_)
                | Message::Travel(_)
                | Message::Preferences(_)
                | Message::Core(crate::space::Act::Access(_) | crate::space::Act::Folders)
        ) {
            self.plus = None;
        }
        if matches!(
            message,
            Message::OpenSettings | Message::Create | Message::Palette
        ) {
            self.search_open = false;
            self.archived = false;
            self.source_panel = false;
        }
        if self.can_browse()
            && matches!(
                message,
                Message::Create
                    | Message::Open(_)
                    | Message::PickProject(_)
                    | Message::Core(crate::space::Act::Go(_))
            )
        {
            // These lead away from Settings and the lab.
            if self.inspector_settings {
                self.inspector_open = false;
            }
            self.lab_open = false;
        }
        let redraws = matches!(
            message,
            Message::Opened(_) | Message::Attached(_) | Message::Stream(..)
        );
        let task = self.handle(message);
        self.panel_motion.go_mut(self.inspector_open, self.now);
        self.sidebar_motion.go_mut(self.sidebar_open(), self.now);
        self.send_motion
            .go_mut(self.listening() || self.has_message(), self.now);
        self.note_place();
        if redraws {
            return Task::batch([task, self.load_thumbs()]);
        }
        task
    }

    fn handle(&mut self, message: Message) -> Task<Message> {
        if matches!(message, Message::Quit) {
            self.stop_voice();
            if self.draft_due.is_some() {
                self.persist_prompt()
            }
            return iced::exit();
        }
        match message {
            Message::Dictation(message) => return self.dictation(message),
            Message::Memories(message) => return self.remember(message),
            Message::Flash(note) => self.flash(note),
            Message::AddFiles(paths) => return self.add_files(paths),
            Message::FilesAdded(batch) => return self.files_added(batch),
            Message::ReviewPayload(key) => self.review_key = key,
            Message::EffortMenu
                if self.inspector_open
                    && self.settings_section == "Models"
                    && self.settings_editable() =>
            {
                self.effort_focus = true;
                self.effort_menu = Some(
                    self.model()
                        .and_then(|m| {
                            m.capabilities.reasoning.iter().position(|e| {
                                Some(*e) == self.settings.as_ref().map(|s| s.reasoning)
                            })
                        })
                        .unwrap_or(0),
                ); // Iced buttons are not text focus targets. Move typing away from search.
                return operation::focus("core-effort-navigation");
            }
            Message::AttachMenu | Message::Sources if self.busy() => {
                self.flash("Files can be added when this reply is done, or after Stop.");
                self.notice_until = Some(self.now + Duration::from_secs(6));
            }
            Message::Escape if self.project_form && !self.saving => {
                self.project_form = false;
                self.editing_project = None;
                return focus_box();
            }
            Message::ProjectsMenu => {
                self.projects_open = !self.projects_open;
                if !self.projects_open {
                    self.project_form = false;
                }
            }
            Message::AttachMenu => return self.handle(Message::Popup(Pop::Attach)),
            Message::Popup(pop) => {
                if self.plus.is_some() && self.pop == pop {
                    self.plus = None;
                    return focus_box();
                }
                return iced::advanced::widget::operate(Anchor(pop, None))
                    .map(move |bounds| Message::Anchored(pop, bounds));
            }
            Message::Anchored(pop, bounds) => {
                self.menu_index = None;
                self.pop = pop;
                self.plus = Some(bounds)
            }
            Message::Menu(menu) => {
                self.menu_index = None;
                self.palette = None;
                self.search_open = false;
                self.menu = (self.menu != Some(menu)).then_some(menu);
            }
            // With one menu open, the mouse opens the others on its way.
            Message::MenuOver(menu) => {
                if self.menu.is_some_and(|open| open != menu) {
                    self.menu_index = None;
                    self.menu = Some(menu);
                }
            }
            Message::Travel(step) => return self.travel(step),
            Message::SelectAll => {
                self.composer.perform(text_editor::Action::SelectAll);
                return focus_box();
            }
            Message::CopyDraft | Message::CutDraft => {
                let Some(words) = self.composer.selection() else {
                    return focus_box();
                };
                if matches!(message, Message::CutDraft) && self.can_draft() {
                    self.composer
                        .perform(text_editor::Action::Edit(text_editor::Edit::Delete));
                    self.persist_prompt();
                }
                return Task::batch([clipboard::write(words), focus_box()]);
            }
            Message::ArchiveQuery(words) => self.archive_query = words.chars().take(150).collect(),
            Message::Forget(what) => self.forgetting = what,
            Message::ForgetNow if self.settings_editable() => {
                let Some(what) = self.forgetting.take() else {
                    return Task::none();
                };
                let ids: Vec<Uuid> = match what {
                    Forget::One(id) => vec![id],
                    Forget::All => self.conversations.iter().filter(|c| c.archived).map(|c| c.id).collect(),
                };
                if let Some(bridge) = self.bridge.clone() {
                    self.saving = true;
                    return Task::perform(
                        async move {
                            let mut gone = vec![];
                            for id in ids {
                                if let Err(error) = bridge.delete(id).await {
                                    return (gone, Some(error.to_string()));
                                }
                                gone.push(id);
                            }
                            (gone, None)
                        },
                        |(gone, error)| Message::Forgotten(gone, error),
                    );
                }
            }
            Message::Forgotten(gone, error) => {
                self.saving = false;
                self.error = error;
                for id in &gone {
                    self.forget(*id);
                }
                if !gone.is_empty() {
                    self.flash(if gone.len() == 1 { "Chat deleted".to_owned() } else { format!("{} chats deleted", gone.len()) });
                }
            }
            Message::DailyLoaded(days) => self.daily = days,
            Message::ClosePopup | Message::Escape
                if self.viewing.is_some() || !self.source_list.is_empty() =>
            {
                self.viewing = None;
                self.source_list.clear();
                return focus_box();
            }
            Message::ClosePopup | Message::Escape
                if self.plus.is_some() || self.search_open || self.more || self.menu.is_some() =>
            {
                self.plus = None;
                self.more = false;
                self.menu = None;
                self.confirming_delete = false;
                if self.search_open {
                    self.search_open = false;
                    self.archived = false;
                    self.clear_search();
                }
                return focus_box();
            }
            Message::Dragging(over) => self.dropping = over && self.can_attach(),
            Message::AddImage if self.can_attach() => {
                self.plus = None;
                return Task::perform(
                    async {
                        tokio::task::spawn_blocking(|| crate::chrome::choose_file(crate::chrome::IMAGES))
                            .await
                            .ok()
                            .flatten()
                    },
                    |path| Message::AddPictures(path.into_iter().collect()),
                );
            }
            Message::AddPictures(paths) if self.can_attach() => {
                if !paths.is_empty() {
                    return self.add_pictures(move || {
                        paths
                            .iter()
                            .map(|path| crate::pictures::open(path))
                            .collect()
                    });
                }
            }
            Message::PasteImage
                if self.can_attach()
                    && self.palette.is_none()
                    && !self.search_open
                    && !self.project_form
                    && !self.source_panel
                    && self.rename.is_none() =>
            {
                return self.add_pictures(crate::pictures::paste);
            }
            Message::PicturesReady(epoch, room, result) if epoch == self.draft_epoch => {
                self.adding = self.adding.saturating_sub(1);
                match result {
                    Ok(ready) => {
                        if ready.is_empty() {
                            return Task::none();
                        }
                        if ready.len() >= room {
                            self.flash("A message holds up to 8 images");
                        }
                        let left = crate::pictures::MAX.saturating_sub(self.pictures.len());
                        for (image, thumb) in ready.into_iter().take(left) {
                            self.thumbs.insert(image.id, thumb);
                            self.pictures.push(image);
                        }
                        let look = if self.sees_images() {
                            Task::none()
                        } else {
                            self.handle(Message::Vision("check"))
                        };
                        return Task::batch([look, focus_box()]);
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Message::RemovePicture(id) if self.can_draft() => {
                self.pictures.retain(|image| image.id != id);
                return focus_box();
            }
            Message::ViewPicture(id) => {
                if let Some(bridge) = self.bridge.clone() {
                    self.viewing = Some((id, None));
                    return Task::perform(
                        async move {
                            let bytes = bridge.image(id).await.ok()?;
                            tokio::task::spawn_blocking(move || crate::pictures::whole(&bytes))
                                .await
                                .ok()?
                        },
                        move |handle| Message::PictureLoaded(id, handle),
                    );
                }
            }
            Message::ThumbLoaded(id, thumb) => {
                if let Some(thumb) = thumb {
                    self.thumbs.insert(id, thumb);
                }
            }
            Message::PictureLoaded(id, handle) => {
                if self.viewing.as_ref().is_some_and(|open| open.0 == id) {
                    if handle.is_none() {
                        self.viewing = None;
                        self.flash("Core could not open this image");
                    } else {
                        self.viewing = Some((id, handle));
                    }
                }
            }
            Message::Vision(step) if step != "load" || self.settings_editable() => {
                if let Some(bridge) = self.bridge.clone() {
                    if step == "load" {
                        self.saving = true;
                        self.notice = None;
                    }
                    return Task::perform(
                        async move { bridge.vision(step).await.map_err(|e| e.to_string()) },
                        move |state| Message::VisionState(step, state),
                    );
                }
            }
            Message::VisionState(step, result) => {
                if step == "load" {
                    self.saving = false;
                }
                match result {
                    Ok(state) => {
                        let fetching = state.state == "downloading";
                        let arrived = state.state == "ready"
                            && self
                                .vision
                                .as_ref()
                                .is_some_and(|old| old.state == "downloading");
                        self.vision = Some(state);
                        if step == "load" {
                            self.flash("Core can see images now");
                            return self.connect();
                        }
                        if arrived && self.settings_editable() {
                            return self.handle(Message::Vision("load"));
                        }
                        if fetching {
                            return Task::perform(
                                tokio::time::sleep(Duration::from_millis(700)),
                                |()| Message::Vision("check"),
                            );
                        }
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Message::BrowseImage if self.settings_editable() => {
                self.plus = None;
                self.saving = true;
                return Task::perform(
                    async {
                        tokio::task::spawn_blocking(|| {
                            crate::chrome::choose_file(crate::chrome::IMAGES)
                                .map(crate::ocr::read_image)
                                .transpose()
                        })
                        .await
                        .unwrap_or_else(|_| Err("Image recognition was interrupted.".into()))
                    },
                    Message::ImageRead,
                );
            }
            Message::ImageRead(result) => {
                self.saving = false;
                match result {
                    Ok(Some(data)) => return self.handle(Message::Pasted(Some(data))),
                    Ok(None) => {}
                    Err(e) => self.error = Some(e),
                }
            }
            Message::PasteText => {
                self.plus = None;
                return clipboard::read().map(Message::Pasted);
            }
            Message::Pasted(value) if self.settings_editable() => {
                if let Some(s) = value.filter(|s| !s.is_empty()) {
                    self.composer
                        .perform(text_editor::Action::Edit(text_editor::Edit::Paste(
                            std::sync::Arc::new(s),
                        )));
                    self.persist_prompt();
                } else {
                    self.error = Some(
                        "Clipboard has no text. Use Image to read text from an image file.".into(),
                    );
                }
                return focus_box();
            }
            Message::UsageLoaded(result) => self.usage = Some(result),
            Message::UsageDays(days) => self.usage_days = days,
            Message::LabFilter(filter) => self.lab_filter = filter,
            Message::TrialDetail(key) => {
                if self.trial_detail.as_ref().is_some_and(|(k, _)| k == &key) {
                    self.trial_detail = None;
                } else if let (Some(b), Ok(id)) = (self.bridge.clone(), Uuid::parse_str(&key)) {
                    self.trial_detail = Some((key.clone(), "Loading local evidence…".into()));
                    return Task::perform(
                        async move { b.evidence(id).await.map_err(|e| e.to_string()) },
                        move |r| Message::TrialLoaded(key.clone(), r),
                    );
                }
            }
            Message::TrialLoaded(key, r)
                if self.lab_open && self.trial_detail.as_ref().is_some_and(|(k, _)| k == &key) =>
            {
                self.trial_detail = Some((key, r.unwrap_or_else(|s| s)))
            }
            Message::Escape if self.lab_open && self.trial_detail.is_some() => {
                self.trial_detail = None
            }
            Message::Compare(key) => {
                if self.compare.contains(&key) {
                    self.compare.retain(|k| k != &key);
                } else {
                    if self.compare.len() == 2 {
                        self.compare.remove(0);
                    }
                    self.compare.push(key);
                }
            }
            Message::NetworkMode(mode) if self.settings_editable() => {
                if let Some(bridge) = self.bridge.clone() {
                    self.saving = true;
                    return Task::perform(
                        async move {
                            bridge
                                .set_network(mode)
                                .await
                                .map(|()| mode.to_owned())
                                .map_err(|e| e.to_string())
                        },
                        Message::NetworkChanged,
                    );
                }
            }
            Message::NetworkChanged(result) => {
                self.saving = false;
                match result {
                    Ok(mode) => {
                        self.preferences.network_mode = Some(mode.clone());
                        self.network_live = mode;
                        self.save_preferences();
                        self.settings_note();
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Message::Web if self.settings_editable() => {
                if self.web_blocked() {
                    self.flash("This project blocks web access");
                } else {
                    return self.save_web(!self.web_on());
                }
            }
            Message::Core(act) => return self.core_act(act),
            Message::Escape if self.core.folders => {
                self.core.folders = false;
                return focus_box();
            }
            Message::PickWebApproval(approval) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.web_approval = approval;
                    return self.save_settings(settings);
                }
            }
            Message::WebSaved(result) => {
                self.saving = false;
                match result {
                    Ok((mode, settings)) => {
                        if let Some(mode) = mode {
                            self.preferences.network_mode = Some(mode.clone());
                            self.network_live = mode;
                            self.save_preferences();
                        }
                        self.settings = Some(settings);
                        self.settings_note();
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Message::OpenLink(link)
                if crate::sources::links(&link).is_some_and(|l| l.len() > 1) =>
            {
                self.source_list = crate::sources::links(&link)
                    .unwrap_or_default()
                    .into_iter()
                    .map(|url| (self.source_title(url), url.to_owned()))
                    .collect();
            }
            Message::OpenLink(link) => {
                self.source_list.clear();
                let link = crate::sources::links(&link)
                    .and_then(|links| links.first().map(|url| (*url).to_owned()))
                    .unwrap_or(link);
                if let Some(url) = browsable(&link)
                    && crate::chrome::browse(&url).is_err()
                {
                    self.flash("The link could not be opened");
                }
            }
            Message::Escape if self.studio.talk.is_some() => return self.end_talk(),
            Message::Escape if self.listening() => {
                return self.dictation(crate::assist::Dictation::Cancel);
            }
            Message::Dictate => return self.dictation(crate::assist::Dictation::Toggle),
            Message::Preferences(section) => {
                let open = self.handle(Message::OpenSettings);
                return Task::batch([open, self.handle(Message::Section(section))]);
            }
            Message::Palette | Message::Escape if self.palette.is_some() => {
                self.palette = None;
                return focus_box();
            }
            Message::Palette if !self.lab_open => {
                self.search_open = false;
                self.palette = Some(String::new());
                self.command_index = 0;
                return operation::focus("command");
            }
            Message::Query(q) => {
                self.palette = Some(q);
                self.command_index = 0;
            }
            Message::Step(d) => {
                self.command_index = (self.command_index as i32 + d)
                    .rem_euclid(self.commands().len().max(1) as i32)
                    as usize;
            }
            Message::Choose(i) => {
                self.preview_source = None;
                self.workspace = None;
                if let Some((_, m)) = self.commands().into_iter().nth(i) {
                    self.palette = None;
                    self.inspector_open = false;
                    return self.handle(m);
                }
            }
            Message::LabInput(s) => self.lab_input = s,
            Message::LabAnswer(s) => self.lab_answer = s,
            Message::LabTokens(n) => self.lab_tokens = n,
            Message::Repeats(n) => self.repeats = n,
            Message::Lab(op) => {
                let Some(b) = self.bridge.clone() else {
                    return Task::none();
                };
                if op == "preview" {
                    self.preview_open = !self.preview_open;
                    return Task::none();
                }
                if op == "confirm" || op == "dismiss" {
                    self.challenge_confirm = op == "confirm";
                    return Task::none();
                }
                if op == "challenge" && !self.challenge_confirm {
                    return Task::none();
                }
                if op != "status" {
                    self.challenge_confirm = false;
                }
                if op == "close" {
                    self.lab_open = false;
                    self.trial_detail = None;
                    return Task::none();
                }
                if op == "open" {
                    self.lab_open = true;
                    self.error = None;
                }
                if self.lab_wait {
                    return Task::none();
                }
                self.lab_wait = true;
                if op == "export" {
                    return Task::perform(
                        async move { b.export_lab().await.map_err(|e| e.to_string()) },
                        Message::LabExported,
                    );
                }
                let operation = match op {
                    "open" | "status" => "status",
                    "stop" => "stop",
                    _ => "run",
                };
                let payload = serde_json::json!({"suite":op,"approve_execution":op=="challenge","tokens":self.lab_tokens,"repeats":self.repeats,
                    "prompt":if op=="custom"{self.lab_input.as_str()}else{""},
                    "expected":if op=="custom"{self.lab_answer.as_str()}else{""}});
                return Task::perform(
                    async move { b.lab(operation, payload).await.map_err(|e| e.to_string()) },
                    Message::LabUpdated,
                );
            }
            Message::LabExported(result) => {
                self.lab_wait = false;
                match result {
                    Ok(e) => {
                        self.payload = e.preview;
                        self.preview_open = false;
                        self.export_path = e.directory;
                    }
                    Err(e) => self.error = Some(e),
                }
            }
            Message::LabUpdated(result) => {
                self.lab_wait = false;
                match result {
                    Ok(l) => {
                        self.lab = l;
                        self.error = None
                    }
                    Err(e) => {
                        self.error = Some(e);
                        return Task::none();
                    }
                }
            }
            Message::Attached(result) => {
                self.saving = false;
                match result {
                    Ok((h, s)) => {
                        self.preferences.draft_tests.remove(&self.draft_key());
                        self.preferences.prompts.remove(&self.draft_key());
                        self.selected = Some(h.summary.id);
                        self.persist_prompt();
                        self.conversations.insert(0, h.summary);
                        self.sources = s;
                        self.memory.clear()
                    }
                    Err(e) => self.error = Some(e),
                }
            }
            Message::ProjectForm => {
                self.projects_open = true;
                self.project_form = !self.project_form || self.editing_project.is_some();
                self.editing_project = None;
                self.project_name.clear();
                self.instructions = text_editor::Content::new();
                self.denied.clear();
                return operation::focus("project-name");
            }
            Message::EditProject => {
                if let Some(p) = &self.project {
                    self.project_form = !self.project_form || self.editing_project.is_none();
                    self.editing_project = Some(p.id);
                    self.project_name = p.name.clone();
                    self.instructions = text_editor::Content::with_text(&p.instructions);
                    self.denied = p.denied.clone();
                    return operation::focus("project-name");
                }
            }
            Message::Restrict(key) if self.project_form && !self.saving => {
                if self.denied.iter().any(|x| x == key) {
                    self.denied.retain(|x| x != key)
                } else {
                    self.denied.push(key.into())
                }
            }
            Message::EditMemory(key) => {
                self.editing_memory = key;
                self.memory = self
                    .sources
                    .iter()
                    .find(|d| Some(d.id) == key)
                    .map(|d| d.body.clone())
                    .unwrap_or_default();
            }
            Message::ProjectName(s) => self.project_name = s,
            Message::Instructions(s) => self.instructions.perform(s),
            Message::SaveProject
                if self.project_form
                    && !self.project_name.trim().is_empty()
                    && self.settings_editable() =>
            {
                if let Some(b) = self.bridge.clone() {
                    let id = self.editing_project;
                    let denied = self.denied.clone();
                    let (n, i) = (self.project_name.clone(), self.instructions.text());
                    self.saving = true;
                    return Task::perform(
                        async move { b.project(id, n, i, denied).await.map_err(|e| e.to_string()) },
                        Message::ProjectSaved,
                    );
                }
            }
            Message::ProjectSaved(result) => {
                self.saving = false;
                match result {
                    Ok(p) => {
                        self.projects.retain(|a| a.id != p.id);
                        self.projects.push(p.clone());
                        self.projects.sort_by_key(|a| a.name.to_lowercase());
                        self.project_form = false;
                        self.project_name.clear();
                        self.instructions = text_editor::Content::new();
                        if self.editing_project.take().is_some() {
                            if self.project.as_ref().is_some_and(|a| a.id == p.id) {
                                if p.denied.iter().any(|d| d == "sandbox_python") {
                                    self.allow_execution = false;
                                }
                                self.project = Some(p);
                            }
                            return Task::none();
                        }
                        return self.handle(Message::PickProject(Some(p)));
                    }
                    Err(e) => self.error = Some(e),
                }
            }
            Message::PickProject(project) if self.settings_editable() => {
                self.remember_draft();
                self.projects_open = false;
                self.project = project;
                return self.handle(Message::Create);
            }
            Message::QuickSetup if self.palette.is_none() && self.workspace.is_none() && self.preview_source.is_none() => {
                return self.handle(Message::Popup(Pop::Context));
            }
            Message::ProjectSources(id, data) => {
                self.saving = false;
                if self.selected.is_none() && self.project.as_ref().is_some_and(|p| p.id == id) {
                    match data {
                        Ok(docs) => self.sources = docs,
                        Err(e) => self.error = Some(e),
                    }
                }
            }
            Message::Sources if self.settings_editable() => {
                self.source_panel = !self.source_panel;
                if self.source_panel
                    && let Some(b) = self.bridge.clone()
                {
                    let catalog = Task::perform(
                        async move { b.tools().await.map_err(|e| e.to_string()) },
                        Message::ToolCatalog,
                    );
                    return if self.selected.is_some() {
                        Task::batch([catalog, self.sources_task(None, None)])
                    } else if let (Some(p), Some(api)) = (&self.project, self.bridge.clone()) {
                        let id = p.id;
                        self.saving = true;
                        Task::batch([
                            catalog,
                            Task::perform(
                                async move { api.project_sources(id).await.map_err(|e| e.to_string()) },
                                move |r| Message::ProjectSources(id, r),
                            ),
                        ])
                    } else {
                        catalog
                    };
                }
            }
            Message::IncludeSources => self.include_sources = !self.include_sources,
            Message::AllowExecution if self.settings_editable() => {
                self.allow_execution = !self.allow_execution
            }
            Message::Share if self.project.is_some() => self.share = !self.share,
            Message::Memory(s) => self.memory = s,
            Message::Remember if self.settings_editable() && !self.memory.trim().is_empty() => {
                if let (Some(key), Some(id), Some(b)) =
                    (self.editing_memory, self.selected, self.bridge.clone())
                {
                    self.saving = true;
                    let body = self.memory.clone();
                    return Task::perform(
                        async move { b.preference(id, key, body).await.map_err(|e| e.to_string()) },
                        move |r| Message::LoadedSources(id, r),
                    );
                }
                return self.sources_task(
                    Some(("Saved preference".into(), self.memory.clone(), self.share)),
                    None,
                );
            }
            Message::RemoveSource(key) if self.selected.is_some() && self.settings_editable() => {
                return self.sources_task(None, Some(key));
            }
            Message::LoadedSources(id, result) => {
                self.saving = false;
                if self.selected == Some(id) {
                    match result {
                        Ok(s) => {
                            self.sources = s;
                            self.preview_source = None;
                            self.editing_memory = None;
                            self.memory.clear()
                        }
                        Err(e) => self.error = Some(e),
                    }
                }
            }
            Message::ArchivedList => {
                self.search_open = true;
                // The words stay, and so do the matches. They cover both sides.
                self.archived = !self.archived;
                self.found = None;
                return operation::focus(SEARCH_HISTORY);
            }
            Message::Archive(id, value) if self.settings_editable() => {
                if let Some(b) = self.bridge.clone() {
                    return Task::perform(
                        async move { b.archive(id, value).await.map_err(|e| e.to_string()) },
                        Message::TitleSaved,
                    );
                }
            }
            Message::InspectTask(run) if self.settings_editable() => {
                if let (Some(b), Some(chat)) = (self.bridge.clone(), self.selected) {
                    self.saving = true;
                    self.error = None;
                    return Task::perform(
                        async move {
                            b.artifact(chat, run)
                                .await
                                .map(Box::new)
                                .map_err(|e| e.to_string())
                        },
                        move |result| Message::Inspected(chat, run, result),
                    );
                }
            }
            Message::Inspected(chat, run, result) => {
                self.saving = false;
                if self.selected == Some(chat) {
                    match result {
                        Ok(data) => {
                            self.workspace = Some((run, *data));
                            self.file_index = 0;
                            self.workspace_tab = "Files";
                            self.transfer_path.clear();
                        }
                        Err(e) => self.error = Some(e),
                    }
                }
            }
            Message::TaskTab(tab, i) => {
                self.workspace_tab = tab;
                self.file_index = i;
                return operation::scroll_to(
                    "task-body",
                    scrollable::AbsoluteOffset::<f32>::default(),
                );
            }
            Message::Escape if self.workspace.is_some() => {
                self.workspace = None;
                return focus_box();
            }
            Message::ReviewItem(index, value) if self.settings_editable() => {
                if let (Some(b), Some(chat), Some((id, data))) =
                    (self.bridge.clone(), self.selected, &self.workspace)
                {
                    let revision = data.revision.clone();
                    let run = *id;
                    self.saving = true;
                    self.error = None;
                    return Task::perform(
                        async move {
                            b.review_item(chat, run, revision, index, value)
                                .await
                                .map_err(|e| e.to_string())
                        },
                        move |result| Message::Reviewed(run, result),
                    );
                }
            }
            Message::Reviewed(run, result) => {
                self.saving = false;
                if let Some((id, data)) = &mut self.workspace
                    && *id == run
                {
                    match result {
                        Ok(items) => data.reviewed = items,
                        Err(e) => self.error = Some(e),
                    }
                }
            }
            Message::ExportArtifact(run) if self.settings_editable() => {
                if let (Some(b), Some(chat)) = (self.bridge.clone(), self.selected) {
                    self.saving = true;
                    return Task::perform(
                        async move {
                            b.export_artifact(chat, run)
                                .await
                                .map_err(|e| e.to_string())
                        },
                        Message::Exported,
                    );
                }
            }
            Message::ExportChat(id) if self.settings_editable() => {
                if let Some(b) = self.bridge.clone() {
                    self.saving = true;
                    return Task::perform(
                        async move { b.export_chat(id).await.map_err(|e| e.to_string()) },
                        Message::Exported,
                    );
                }
            }
            Message::Exported(result) => {
                self.saving = false;
                match result {
                    Ok(path) => self.transfer_path = path.directory,
                    Err(e) => self.error = Some(e),
                }
            }
            Message::HideTransfer => self.transfer_path.clear(),
            Message::Import(accept) => {
                if let Some(data) = self.import.take()
                    && accept
                    && self.settings_editable()
                    && let Some(b) = self.bridge.clone()
                {
                    self.loading_history = true;
                    self.archived = false;
                    return Task::perform(
                        async move { b.import_chat(data).await.map_err(|e| e.to_string()) },
                        Message::Opened,
                    );
                }
            }
            Message::Earlier => {
                self.visible_turns += 48;
                self.pinned = false;
            }
            Message::SourceSync(epoch, id, rows)
                if epoch == self.source_epoch && self.selected == Some(id) =>
            {
                self.sources = rows;
                self.preview_source = None;
            }
            Message::Escape if self.preview_source.is_some() => {
                self.preview_source = None;
                return focus_box();
            }
            Message::PreviewSource(id) if self.sources.iter().any(|s| s.id == id) => {
                self.source_query.clear();
                self.source_matches.clear();
                self.source_page = 0;
                self.preview_source = Some(id);
                let focus = operation::focus("source-query");
                // The list holds the beginning of a long file. Reading and searching need all of it.
                if let (Some(bridge), Some(chat), Some(_)) = (
                    self.bridge.clone(),
                    self.selected,
                    self.sources
                        .iter()
                        .find(|s| s.id == id && s.partial()),
                ) {
                    return Task::batch([
                        focus,
                        Task::perform(
                            async move {
                                bridge
                                    .source_text(chat, id)
                                    .await
                                    .map_err(|e| e.to_string())
                            },
                            move |result| Message::SourceText(id, result),
                        ),
                    ]);
                }
                return focus;
            }
            Message::SourceText(id, Ok(body)) => {
                if let Some(source) = self.sources.iter_mut().find(|s| s.id == id) {
                    source.body = body;
                    if self.preview_source == Some(id) && !self.source_query.is_empty() {
                        return self.handle(Message::SourceQuery(self.source_query.clone()));
                    }
                }
            }
            Message::SourceText(_, Err(error)) => self.error = Some(error),
            Message::SourceQuery(q) => {
                self.source_query = q.chars().take(100).collect();
                self.source_matches = self
                    .sources
                    .iter()
                    .find(|s| Some(s.id) == self.preview_source)
                    .map(|s| source_matches(&s.body, &self.source_query))
                    .unwrap_or_default();
                return self.handle(Message::SourcePage(0));
            }
            Message::SourcePage(page) => {
                self.source_page = page;
                return operation::scroll_to(
                    "source-reader",
                    scrollable::AbsoluteOffset::<f32>::default(),
                );
            }
            Message::CopySource(id) => {
                if let Some(source) = self.sources.iter().find(|s| s.id == id) {
                    let value = source.body.clone();
                    self.flash("Source text copied.");
                    return clipboard::write(value);
                }
            }
            Message::Browse
                if self.settings_editable()
                    && !self.lab_open
                    && self.workspace.is_none()
                    && self.preview_source.is_none()
                    && self.palette.is_none() =>
            {
                self.saving = true;
                return Task::perform(
                    async {
                        tokio::task::spawn_blocking(|| crate::chrome::choose_file(crate::chrome::DOCUMENTS))
                            .await
                            .ok()
                            .flatten()
                    },
                    Message::FileChosen,
                );
            }
            Message::FileChosen(path) => {
                self.saving = false;
                if let Some(path) = path {
                    return self.handle(Message::DropText(path));
                }
            }
            Message::DropText(path) if self.in_core() && path.is_dir() => {
                if self.settings_editable() {
                    return self.core_act(crate::space::Act::Folder(Some(path)));
                }
            }
            Message::DropText(path) if crate::pictures::supported(&path) => {
                self.dropping = false;
                if self.can_attach() {
                    return self.handle(Message::AddPictures(vec![path]));
                }
                self.flash("Open a chat to add images");
            }
            Message::DropText(_) if self.dropping => {
                self.dropping = false;
                return self.handle(message);
            }
            Message::DropText(path)
                if (self.settings_editable() || !self.reading.is_empty())
                    && !self.lab_open
                    && self.workspace.is_none() =>
            {
                if path.extension().and_then(|s| s.to_str()) != Some("corechat") {
                    return self.add_files(vec![path]);
                }
                let bundle = (|| {
                    use std::io::Read;
                    let meta = path.symlink_metadata().ok()?;
                    if path.to_string_lossy().starts_with(r"\\")
                        || !meta.is_file()
                        || meta.len() > 1_900_000
                    {
                        return None;
                    }
                    let mut body = String::new();
                    std::fs::File::open(path)
                        .ok()?
                        .take(1_900_001)
                        .read_to_string(&mut body)
                        .ok()?;
                    Some(body)
                })();
                match bundle {
                    Some(body) => self.import = Some(body),
                    None => self.error = Some("Core could not read this chat file.".into()),
                }
            }
            Message::DropText(_) => self.flash("Wait for Core to finish, then add the file"),
            Message::Pulse | Message::Reconnect
                if !self.busy() && !self.switching() && !self.saving && !self.probing =>
            {
                let retry = matches!(message, Message::Reconnect);
                if let Some(b) = self.bridge.clone() {
                    self.probing = true;
                    return Task::perform(
                        async move { b.pulse(retry).await.map_err(|e| e.to_string()) },
                        move |r| Message::Probed(r, retry),
                    );
                }
                return self.connect();
            }
            Message::Refreshed(status) => {
                self.probing = false;
                if !self.switching()
                    && !self.saving
                    && !self.busy()
                    && self.engine_state == "external"
                    && let Some(value) = status
                {
                    let returned = value.online && self.modelless();
                    self.provider = Some(value);
                    if returned {
                        self.servers = None;
                    }
                    return self.find_servers();
                }
            }
            Message::ServersFound(servers) => self.servers = Some(servers),
            Message::ModelFile(step) => return self.file_step(step),
            Message::Cloud(act) => return self.cloud_step(act),
            Message::Extras(act) => return self.extras_step(act),
            Message::Studio(act) => return self.studio_step(act),
            Message::Work(act) => return self.work_act(act),
            Message::UseServer(kind, url)
                if !self.busy() && !self.switching() && !self.saving =>
            {
                if let Some(b) = self.bridge.clone() {
                    self.saving = true;
                    return Task::perform(
                        async move { b.configure(kind, url).await.map_err(|e| e.to_string()) },
                        Message::Configured,
                    );
                }
            }
            Message::Probed(result, retry) => {
                self.probing = false;
                match result {
                    Ok(state) => {
                        let changed = state != self.engine_state;
                        self.engine_state = state;
                        if !self.busy()
                            && !self.switching()
                            && !self.saving
                            && (retry
                                || self.settings.is_none()
                                || (changed && self.engine_state != "external"))
                        {
                            return self.connect();
                        }
                        if self.engine_state == "external"
                            && !self.busy()
                            && !self.switching()
                            && !self.saving
                            && let Some(b) = self.bridge.clone()
                        {
                            self.probing = true;
                            return Task::perform(
                                async move { b.status().await.ok() },
                                Message::Refreshed,
                            );
                        }
                    }
                    Err(error) => {
                        self.settings = None;
                        self.provider = None;
                        self.error = Some(error);
                    }
                }
            }
            Message::EditEndpoint if !self.busy() && !self.switching() && !self.saving => {
                // The address of the engine that Core runs itself means nothing to a person.
                let theirs = self.inference.as_ref().filter(|_| !self.runs_file());
                self.endpoint_edit = Some(match theirs {
                    Some(e) => e.base_url.clone(),
                    None if self.runs_file() => "http://127.0.0.1:8080/v1".into(),
                    None => self.endpoint.clone(),
                });
                self.adapter = match theirs.map(|e| e.kind.as_str()) {
                    Some("openai") => "openai",
                    Some("anthropic") => "anthropic",
                    _ => "polystrata",
                };
                if !self.inspector_settings {
                    self.inspector_open = false;
                }
            }
            Message::ToggleAdapter => {
                self.adapter = match self.adapter {
                    "polystrata" => "openai",
                    "openai" => "anthropic",
                    _ => "polystrata",
                }
            }
            Message::Configured(result) => {
                self.saving = false;
                match result {
                    Ok(e) => {
                        self.inference = Some(e);
                        self.endpoint_edit = None;
                        // Which place was left is known only now.
                        let places = self.cloud_step(crate::cloud::Act::Look);
                        return Task::batch([self.connect(), places]);
                    }
                    Err(e) => self.error = Some(e),
                }
            }
            Message::EndpointInput(value) if self.endpoint_edit.is_some() => {
                self.endpoint_edit = Some(value);
            }
            Message::CancelEndpoint => self.endpoint_edit = None,
            Message::SaveEndpoint if !self.busy() && !self.switching() && !self.saving => {
                if let Some(value) = self.endpoint_edit.take() {
                    if self.inference.is_some()
                        && let Some(b) = self.bridge.clone()
                    {
                        self.saving = true;
                        self.endpoint_edit = Some(value.clone());
                        let kind = self.adapter;
                        return Task::perform(
                            async move {
                                b.configure(kind.into(), value)
                                    .await
                                    .map_err(|e| e.to_string())
                            },
                            Message::Configured,
                        );
                    }
                    let endpoint = value.trim();
                    if let Err(error) = Bridge::new(endpoint) {
                        self.endpoint_edit = Some(value);
                        self.error = Some(error.to_string());
                    } else {
                        if self.endpoint != endpoint {
                            self.endpoint = endpoint.to_owned();
                            self.preferences = Preferences::load(endpoint);
                            self.drafts.clear();
                            self.before_edit.clear();
                            self.composer = text_editor::Content::new();
                            self.verification_tests = text_editor::Content::new();
                            self.selected = None;
                            self.conversations.clear();
                            self.transcript.clear();
                            self.provider = None;
                            self.settings = None;
                            self.selection = None;
                            self.edit = None;
                            self.reasoning_open.clear();
                        }
                        return self.connect();
                    }
                }
            }
            Message::Connected(result) => {
                self.checking = false;
                match result {
                    Ok(value) => {
                        let Snapshot {
                            inference,
                            projects,
                            history,
                            settings,
                            provider,
                        } = *value;
                        self.inference = Some(inference);
                        self.projects = projects;
                        self.tool_catalog.clear();
                        self.conversations = history;
                        self.settings = Some(settings);
                        self.provider = Some(provider);
                        self.error = None;
                        if let Some(id) = self.selected {
                            if self.conversations.iter().any(|row| row.id == id) {
                                return self.load(id);
                            }
                            self.selected = None;
                            self.transcript.clear();
                        }
                        let file = self.file_step(crate::model_file::Step::Look);
                        let cloud = self.cloud_step(crate::cloud::Act::Look);
                        let starter = if self.modelless() { self.cloud_step(crate::cloud::Act::Starter) } else { Task::none() };
                        return Task::batch([focus_box(), self.load_usage(), self.find_servers(), file, cloud, starter]);
                    }
                    Err(error) => {
                        self.provider = None;
                        self.settings = None;
                        self.error = Some(error);
                    }
                }
            }
            Message::HistoryUpdated(Ok(history)) => {
                self.conversations = history;
                return self.load_usage();
            }
            Message::HistoryUpdated(Err(error)) => self.error = Some(error),
            Message::Opened(result) => {
                self.loading_history = false;
                match result {
                    Ok(history) => {
                        let id = history.summary.id;
                        self.park();
                        self.ended = self.ended.take().filter(|ended| ended.chat != Some(id));
                        self.apply_history(history);
                        let epoch = self.source_epoch;
                        let load = if let Some(b) = self.bridge.clone() {
                            Task::perform(
                                async move { b.sources(id, None, None).await.unwrap_or_default() },
                                move |rows| Message::SourceSync(epoch, id, rows),
                            )
                        } else {
                            Task::none()
                        };
                        let focus = if self.hits.contains_key(&id) {
                            self.handle(Message::MatchAt(0))
                        } else {
                            Task::batch([bottom(), focus_box()])
                        };
                        return Task::batch([load, focus, self.look_at_work()]);
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Message::Create
                if self.can_browse() =>
            {
                self.park();
                self.clear_search();
                self.archived = false;
                if self.width < 880.0 {
                    self.sidebar_override = Some(false);
                }
                if self.width < 1130.0 {
                    self.inspector_open = false;
                }
                self.transcript.clear();
                self.switch_chat(None);
                self.error = None;
                return focus_box();
            }
            Message::Open(id) if self.can_browse() => {
                if self.width < 880.0 {
                    self.sidebar_override = Some(false);
                }
                if self.width < 1130.0 {
                    self.inspector_open = false;
                }
                self.search_open = false;
                self.archived = false;
                if self.busy() && !self.away() && self.selected == Some(id) {
                    return focus_box();
                }
                return self.load(id);
            }
            Message::FilterHistory(value) => {
                self.clear_search();
                self.history_query = value.chars().take(150).collect();
                if self.history_query.trim().chars().count() >= 2 && self.bridge.is_some() {
                    self.searching = true;
                    let epoch = self.query_epoch;
                    return Task::perform(
                        async { tokio::time::sleep(Duration::from_millis(250)).await },
                        move |_| Message::SearchDue(epoch),
                    );
                }
            }
            Message::SearchDue(epoch) if epoch == self.query_epoch => {
                if let Some(b) = self.bridge.clone() {
                    let project = self.project.as_ref().map(|p| p.id);
                    let text = self.history_query.trim().to_owned();
                    return Task::perform(
                        async move {
                            b.search_history(text, project)
                                .await
                                .map_err(|e| e.to_string())
                        },
                        move |result| Message::Found(epoch, result),
                    );
                }
                self.searching = false;
            }
            Message::Found(epoch, result) if epoch == self.query_epoch => {
                self.searching = false;
                match result {
                    Ok(hits) => self.hits = hits,
                    Err(error) => {
                        tracing::warn!(%error, "search failed");
                        self.search_failed = true;
                    }
                }
            }
            Message::MatchAt(i) if !self.busy() || self.away() => {
                if let Some(id) = self
                    .selected
                    .and_then(|id| self.hits.get(&id))
                    .and_then(|hit| hit.messages.get(i))
                    && self.transcript.iter().any(|t| t.turn.id == *id)
                {
                    self.found = Some(i);
                    self.pinned = false;
                    return operation::scroll_to(
                        TRANSCRIPT,
                        scrollable::AbsoluteOffset::<f32>::default(),
                    );
                }
            }
            Message::SearchHistory if self.preview_source.is_some() => {
                return operation::focus("source-query");
            }
            Message::SearchHistory => {
                self.workspace = None;
                self.inspector_open = false;
                self.lab_open = false;
                self.trial_detail = None;
                self.search_open = true;
                self.archived = false;
                self.source_panel = false;
                self.palette = None;
                self.plus = None;
                self.clear_search();
                return operation::focus(SEARCH_HISTORY);
            }
            Message::Compose(_) | Message::Send
                if self.plus.is_some()
                    || self.more
                    || self.menu.is_some()
                    || self.search_open
                    || self.palette.is_some() => {}
            Message::Send if self.in_core() && self.folder().is_none() => {
                self.core.folders = true;
                self.flash("Choose a folder for Core first");
            }
            Message::Compose(action) => {
                if self.can_draft() || !action.is_edit() {
                    if action.is_edit() {
                        self.draft_due = Some(self.now + Duration::from_millis(480));
                    }
                    self.composer.perform(action);
                }
            }
            Message::SelectAction(action) if !action.is_edit() => {
                if let Some(selection) = &mut self.selection {
                    selection.content.perform(action);
                }
            }
            Message::FocusComposer => return focus_box(),
            Message::Send if self.may_add() => return self.add_words(),
            Message::Send if self.busy() && self.has_message() => {
                self.flash(if self.away() { "Core is still replying in another chat. Your message is kept here." } else { "Core is still replying. Your message is kept here." })
            }
            Message::Send if self.may_generate() => {
                let mut draft = self.composer.text();
                if self.adding > 0 {
                    self.flash("Your image is almost ready");
                    return Task::none();
                }
                if !self.pictures.is_empty() {
                    if !self.sees_images() && self.studio.making.is_none() {
                        self.flash("This model cannot see images yet");
                        return self.handle(Message::Vision("check"));
                    }
                    if draft.trim().is_empty() {
                        draft = if self.pictures.len() == 1 {
                            "Describe this image.".into()
                        } else {
                            "Describe these images.".into()
                        };
                    }
                }
                if !draft.trim().is_empty() {
                    let action = self.edit.map_or_else(
                        || GenerateAction::Send {
                            content: draft.clone(),
                        },
                        |message_id| GenerateAction::Edit {
                            message_id,
                            content: draft.clone(),
                        },
                    );
                    return self.generate(action);
                }
            }
            Message::Regenerate if self.may_generate() && self.selected.is_some() => {
                return self.generate(GenerateAction::Regenerate);
            }
            Message::Continue if self.may_generate() && self.selected.is_some() => {
                return self.generate(GenerateAction::Continue);
            }
            Message::Edit(id) if !self.busy() => {
                self.stop_voice();
                if let Some(turn) = self.latest_prompt().filter(|turn| turn.id == id).cloned() {
                    if self.edit.is_none()
                        && let Some(chat) = self.selected
                    {
                        self.before_edit.insert(
                            chat,
                            Draft {
                                prompt: std::mem::take(&mut self.composer),
                                tests: std::mem::take(&mut self.verification_tests),
                                edit: None,
                                pictures: std::mem::take(&mut self.pictures),
                            },
                        );
                    }
                    self.composer = text_editor::Content::with_text(&turn.content);
                    self.pictures.clone_from(&turn.images);
                    self.composer
                        .perform(text_editor::Action::Move(text_editor::Motion::DocumentEnd));
                    self.verification_tests = text_editor::Content::with_text(
                        turn.verification_tests.as_deref().unwrap_or(""),
                    );
                    self.edit = Some(id);
                    return focus_box();
                }
            }
            Message::CancelEdit if self.edit.is_some() && !self.busy() => {
                self.finish_composing();
                return focus_box();
            }
            Message::Stop => return self.stop(),
            Message::Approve(id, key, allow) => {
                self.review_key = None;
                if let Some(b) = self.bridge.clone() {
                    return Task::perform(
                        async move { b.approve(id, key, allow, false).await.map_err(|e| e.to_string()) },
                        Message::Approved,
                    );
                }
            }
            Message::Approved(Err(e)) => self.error = Some(e),
            Message::DismissEnded => self.ended = None,
            Message::StopResult(epoch, Err(error))
                if self.active.as_ref().is_some_and(|job| job.epoch == epoch) =>
            {
                self.abort_stream(Some(error));
            }
            Message::Stream(epoch, result)
                if self.active.as_ref().is_some_and(|job| job.epoch == epoch) =>
            {
                return self.stream(result);
            }
            Message::PickModel(model) if !self.busy() && !self.switching() && !self.saving => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.select_model(&model);
                    return self.save_settings(settings);
                }
            }
            Message::PickEffort(effort) if !self.busy() && !self.switching() && !self.saving => {
                if self
                    .model()
                    .is_some_and(|model| model.capabilities.reasoning.contains(&effort))
                    && let Some(mut settings) = self.settings.clone()
                {
                    settings.reasoning = effort;
                    if effort == Effort::Instant {
                        settings.reasoning_budget_tokens = None;
                        settings.answer_reserve = None;
                    }
                    return self.save_settings(settings);
                }
            }
            Message::PickVerbosity(verbosity) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.verbosity = verbosity;
                    return self.save_settings(settings);
                }
            }
            Message::PickOptimization(optimization) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.optimization = optimization;
                    return self.save_settings(settings);
                }
            }
            Message::PickVerification(verification) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.verification = verification;
                    return self.save_settings(settings);
                }
            }
            Message::ToolCatalog(Ok(tools)) => self.tool_catalog = tools,
            Message::ToolCatalog(Err(error)) => self.error = Some(error),
            Message::ToggleRawTools(id) => {
                if !self.raw_tools.remove(&id) {
                    self.raw_tools.insert(id);
                }
            }
            Message::ToggleToolDetails(id) => {
                if !self.tool_details.remove(&id) {
                    self.tool_details.insert(id);
                }
            }
            Message::ToggleTestOptions => self.test_options = !self.test_options,
            Message::SettingsQuery(q) => {
                self.match_open = false;
                self.settings_query = q
            }
            Message::OpenMatch => {
                if let Some(section) = crate::view::matching_sections(&self.settings_query).first()
                {
                    return self.handle(Message::Section(section));
                }
            }
            Message::Section(section) => {
                self.settings_section = section;
                let top = operation::snap_to(
                    SETTINGS_BODY,
                    scrollable::RelativeOffset {
                        x: None,
                        y: Some(0.),
                    },
                );
                self.match_open = true;
                self.endpoint_edit = None;
                if section == "Voice" {
                    return Task::batch([top, self.dictation(crate::assist::Dictation::Open), self.studio_step(crate::studio::Act::Voice)]);
                }
                if section == "Images & video" {
                    return Task::batch([top, self.studio_step(crate::studio::Act::Look)]);
                }
                if section == "Connectors & plugins" {
                    return Task::batch([top, self.extras_step(crate::extras::Act::Load)]);
                }
                if section == "Projects & memory" {
                    return Task::batch([top, self.remember(crate::assist::Remember::Load)]);
                }
                self.forgetting = None;
                if section == "Personal" && self.personal_instructions.is_none() {
                    self.instructions_editor = text_editor::Content::with_text(
                        self.settings
                            .as_ref()
                            .map_or("", |s| s.system_prompt.as_str()),
                    );
                }
                if section == "Usage" {
                    self.usage = None;
                    return top.chain(self.load_usage());
                }
                if section == "Agents & tools"
                    && let Some(bridge) = self.bridge.clone()
                {
                    return top.chain(Task::perform(
                        async move { bridge.tools().await.map_err(|error| error.to_string()) },
                        Message::ToolCatalog,
                    ));
                }
                return top;
            }
            Message::EditVerificationTests(edit) if !self.busy() => {
                if edit.is_edit() {
                    self.draft_due = Some(self.now + Duration::from_millis(480));
                }
                self.verification_tests.perform(edit)
            }
            Message::ToggleToolPermission(permission) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    if settings.tool_permissions.contains(&permission) {
                        settings
                            .tool_permissions
                            .retain(|value| value != &permission);
                    } else {
                        settings.tool_permissions.push(permission);
                    }
                    return self.save_settings(settings);
                }
            }
            Message::ToggleCorePrompt if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.core_prompt = !settings.core_prompt;
                    return self.save_settings(settings);
                }
            }
            Message::ToggleDate if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.date_awareness = !settings.date_awareness;
                    return self.save_settings(settings);
                }
            }
            Message::PickPersonality(personality) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.personality = personality;
                    return self.save_settings(settings);
                }
            }
            Message::AssistantName(value) => {
                // The same characters the service refuses.
                let name = value.chars().filter(|c| !c.is_control() && !"[]{}<>".contains(*c));
                self.assistant_name = Some(name.take(40).collect());
            }
            Message::SaveAssistantName if self.settings_editable() => {
                if let (Some(mut settings), Some(name)) =
                    (self.settings.clone(), self.assistant_name.clone())
                {
                    settings.assistant_name = name.trim().into();
                    self.assistant_name = Some(settings.assistant_name.clone());
                    return self.save_settings(settings);
                }
            }
            Message::ToggleAutoVerify if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.auto_verify = !settings.auto_verify;
                    return self.save_settings(settings);
                }
            }
            Message::PickContextPolicy(policy) if self.settings_editable() => {
                if let Some(mut settings) = self.settings.clone() {
                    settings.context_policy = policy;
                    return self.save_settings(settings);
                }
            }
            Message::PickCap(context) if self.settings_editable() => {
                self.token_limit_edits
                    .insert(TokenLimit::Context, context.0.to_string());
                return self.save_limit(TokenLimit::Context);
            }
            Message::PickEngineContext(context) if self.settings_editable() => {
                self.pending_context = Some(context);
            }
            Message::ConfirmContext(allow) if self.settings_editable() => {
                let Some(context) = self.pending_context.take() else {
                    return Task::none();
                };
                if !allow {
                    return Task::none();
                }
                if let Some(bridge) = self.bridge.clone() {
                    self.saving = true;
                    self.changing_context = true;
                    self.error = None;
                    return Task::perform(
                        async move {
                            bridge
                                .change_context(context)
                                .await
                                .map(Box::new)
                                .map_err(|error| error.to_string())
                        },
                        Message::EngineContextChanged,
                    );
                }
            }
            Message::EngineContextChanged(result) => {
                self.saving = false;
                self.changing_context = false;
                match result {
                    Ok(result) => {
                        self.settings = Some(result.settings);
                        self.provider = Some(result.provider);
                        self.token_limit_edits.clear();
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Message::EditLimit(field, value) if self.settings_editable() => {
                self.token_limit_edits.insert(field, value);
            }
            Message::SaveLimit(field) if self.settings_editable() => {
                return self.save_limit(field);
            }
            Message::StepLimit(field, value) if self.settings_editable() => {
                self.token_limit_edits.insert(field, value.to_string());
                return self.save_limit(field);
            }
            Message::SettingsSaved(result) => {
                self.saving = false;
                match result {
                    Ok(settings) => {
                        self.settings_note();
                        if self.assistant_name.as_ref() == Some(&settings.assistant_name) {
                            self.assistant_name = None;
                        }
                        if self.personal_instructions.as_ref() == Some(&settings.system_prompt) {
                            self.personal_instructions = None;
                            self.flash("Instructions saved");
                        }
                        self.settings = Some(settings);
                        self.token_limit_edits.clear();
                    }
                    Err(error) => self.error = Some(error),
                }
            }
            Message::ToggleReasoning(id) => {
                if !self.reasoning_open.remove(&id) {
                    self.reasoning_open.insert(id);
                } else if self
                    .selection
                    .as_ref()
                    .is_some_and(|state| state.id == id && state.reasoning)
                {
                    self.selection = None;
                }
            }
            Message::ToggleSidebar => {
                self.sidebar_override = Some(!self.sidebar_open());
                if self.width >= 880. {
                    self.preferences.sidebar_visible = self.sidebar_override;
                    self.save_preferences()
                }
            }
            Message::DragSide => self.resizing_side = true,
            Message::MoveSide(x) if self.resizing_side => {
                self.preferences.sidebar_size = Some(x.clamp(244., 384.))
            }
            Message::ReleaseSide => {
                self.resizing_side = false;
                self.save_preferences()
            }
            Message::OpenAdvanced => {
                self.settings_section = "Advanced";
                return self.handle(Message::OpenSettings);
            }
            Message::OpenSettings => {
                self.preview_source = None;
                self.workspace = None;
                self.inspector_open = true;
                self.inspector_settings = true;
                self.settings_query.clear();
                if self.width < 880.0 {
                    self.sidebar_override = Some(false);
                }
                return operation::focus("settings-search");
            }
            Message::Escape if self.lab_open => {
                self.challenge_confirm = false;
                self.lab_open = false;
                self.trial_detail = None;
            }

            Message::Escape if self.desk_work.page && self.in_core() => self.desk_work.page = false,
            Message::Escape if self.source_panel => {
                self.source_panel = false;
            }
            Message::Escape if self.endpoint_edit.is_some() => self.endpoint_edit = None,
            Message::Escape if self.rename.is_some() => self.rename = None,
            Message::Escape if self.width < 740.0 && self.sidebar_open() => {
                self.sidebar_override = Some(false);
                return focus_box();
            }
            Message::Escape if self.inspector_open => self.inspector_open = false,
            Message::Escape if !self.history_query.is_empty() => {
                self.clear_search();
                return focus_box();
            }
            Message::Escape if self.edit.is_some() && !self.busy() => {
                return self.handle(Message::CancelEdit);
            }
            // Escape stops the reply on screen, never one in another chat.
            Message::Escape if !self.away() => return self.stop(),

            Message::ToggleInspector => {
                self.endpoint_edit = None;
                self.inspector_open = !self.inspector_open;
                self.inspector_settings = false;
            }
            Message::Frame(at) => {
                if self.draft_due.is_some_and(|due| due <= self.now) {
                    self.persist_prompt();
                }
                self.pulse = (at.duration_since(self.start_time).as_secs_f32() * 5.2)
                    % std::f32::consts::TAU;
                if self.notice_until.is_some_and(|end| self.now >= end) {
                    self.notice = None;
                    self.notice_until = None;
                }
            }
            Message::Updates(on) => {
                self.preferences.updates = Some(on);
                self.save_preferences();
                if on {
                    return self.handle(Message::CheckUpdate);
                }
            }
            Message::CheckUpdate
                if self.updatable
                    && !matches!(
                        self.update,
                        update::State::Checking
                            | update::State::Downloading(_)
                            | update::State::Ready(_)
                    ) =>
            {
                self.update = update::State::Checking;
                return Task::perform(update::check(), Message::UpdateChecked);
            }
            Message::UpdateChecked(result) => match result {
                Ok(Some(offer)) => {
                    self.release = Some(markdown::Content::parse(&offer.notes));
                    self.update = update::State::Downloading(offer.clone());
                    return Task::perform(update::download(offer), Message::UpdateReady);
                }
                Ok(None) => self.update = update::State::Current,
                Err(error) => self.update = update::State::Failed(error),
            },
            Message::UpdateReady(result) => {
                self.update = match result {
                    Ok(offer) => update::State::Ready(offer),
                    Err(error) => update::State::Failed(error),
                };
            }
            Message::UpdateLater => self.update_later = true,
            Message::InstallUpdate if self.can_restart() => {
                if let update::State::Ready(offer) = &self.update {
                    match update::request(offer) {
                        Ok(()) => return self.handle(Message::Quit),
                        Err(error) => self.update = update::State::Failed(error),
                    }
                }
            }
            Message::SetTheme(value) if value <= 2 => {
                self.preferences.appearance = value;
                self.save_preferences();
                self.settings_note();
            }
            Message::Neutral => {
                self.preferences.neutral = !self.preferences.neutral;
                self.save_preferences();
                self.settings_note();
            }
            Message::ProfileName(value) => self.preferences.name = value.chars().take(40).collect(),
            Message::PersonalInstructions(s) => {
                let edit = s.is_edit();
                self.instructions_editor.perform(s);
                if edit {
                    self.personal_instructions = Some(self.instructions_editor.text());
                }
            }
            Message::SaveInstructions if self.settings_editable() => {
                if let (Some(mut settings), Some(s)) =
                    (self.settings.clone(), self.personal_instructions.clone())
                {
                    if s.chars().count() > 16000 {
                        self.error =
                            Some("Custom instructions can contain up to 16,000 characters.".into());
                        return Task::none();
                    }
                    settings.system_prompt = s;
                    return self.save_settings(settings);
                }
            }
            Message::SaveProfile => {
                self.save_preferences();
                if self.error.is_none() {
                    self.flash("Profile saved");
                }
            }
            Message::ToggleGpu => {
                self.preferences.gpu = !self.preferences.gpu;
                self.save_preferences();
                self.settings_note();
            }
            Message::Network => {
                if let Some(b) = self.bridge.clone() {
                    return Task::perform(
                        async move { b.network().await.map_err(|e| e.to_string()) },
                        Message::NetworkLoaded,
                    );
                }
            }
            Message::NetworkLoaded(result) => match result {
                Ok(rows) => self.network = rows,
                Err(e) => self.error = Some(e),
            },
            Message::ToggleMotion => {
                self.preferences.reduce_motion = !self.reduced();
                self.save_preferences();
                self.settings_note();
            }
            Message::ToggleMore => {
                self.menu_index = None;
                self.more = !self.more;
                self.confirming_delete = false;
            }
            Message::TogglePin => {
                if let Some(id) = self.selected {
                    if !self.preferences.pins.remove(&id) {
                        self.preferences.pins.insert(id);
                    }
                    self.save_preferences();
                }
            }
            Message::CopyChat if !self.transcript.is_empty() => {
                self.flash("Chat copied as Markdown");
                return clipboard::write(self.chat_markdown());
            }
            Message::ConfirmDelete(value) if self.more => self.confirming_delete = value,
            Message::Delete if self.confirming_delete && self.more && self.settings_editable() => {
                if let (Some(bridge), Some(id)) = (self.bridge.clone(), self.selected) {
                    self.more = false;
                    self.confirming_delete = false;
                    self.loading_history = true;
                    return Task::perform(
                        async move { bridge.delete(id).await.map_err(|e| e.to_string()) },
                        move |result| Message::Deleted(id, result),
                    );
                }
            }
            Message::Deleted(id, result) => {
                self.loading_history = false;
                if let Err(error) = result {
                    self.error = Some(error);
                } else {
                    self.forget(id);
                    return focus_box();
                }
            }
            Message::FrameReady(id) => {
                return window::run(id, crate::chrome::install).map(Message::Chrome);
            }
            Message::Chrome(yes) => self.chrome = yes,
            Message::Minimize => return window::oldest().and_then(|id| window::minimize(id, true)),
            Message::Maximize => return window::oldest().and_then(window::toggle_maximize),
            Message::Zoomed(yes) => self.maximized = yes,
            Message::Resize(width, height) => {
                self.height = height;
                self.plus = None;
                self.width = width;
                return window::oldest()
                    .and_then(window::is_maximized)
                    .map(Message::Zoomed);
            }

            Message::Scrolled(viewport) => {
                self.pinned = viewport.content_bounds().height
                    - viewport.bounds().height
                    - viewport.absolute_offset().y
                    <= 40.0;
            }
            Message::Bottom => {
                self.found = None;
                self.pinned = true;
                return bottom();
            }
            Message::Copy(id, reasoning) => {
                if let Some(value) = self.turn_text(id, reasoning).map(String::from) {
                    self.flash("Copied");
                    return clipboard::write(value);
                }
            }
            Message::CopyReport => {
                let server = self.inference.as_ref().map_or("none", |p| if self.runs_file() { "llama.cpp, run by Core" } else { p.kind.as_str() }).to_owned();
                let system = format!("{} {}", std::env::consts::OS, crate::chrome::system_version());
                self.notice = Some("The report is copied. Paste it on GitHub and read it before you send it.".into());
                return iced::clipboard::write(crate::report::text(&system, &server));
            }
            Message::CopyDiagnostics(data) => {
                self.flash("Diagnostics copied");
                return clipboard::write(data);
            }
            Message::CopyCode(code) => {
                self.flash("Code copied.");
                return clipboard::write(code);
            }
            Message::Select(id, reasoning) => {
                if self
                    .selection
                    .as_ref()
                    .is_some_and(|selection| selection.id == id && selection.reasoning == reasoning)
                {
                    self.selection = None;
                } else if let Some(content) = self
                    .turn_text(id, reasoning)
                    .map(text_editor::Content::with_text)
                {
                    self.selection = Some(Selection {
                        id,
                        reasoning,
                        content,
                    });
                    return operation::focus(SELECT_TEXT);
                }
            }
            Message::Rename if self.selected.is_some() => {
                self.rename = Some(self.title().to_owned());
                return operation::focus("rename-chat");
            }
            Message::RenameInput(value) => self.rename = Some(value),
            Message::CancelRename => self.rename = None,
            Message::SaveTitle => {
                if let (Some(bridge), Some(id), Some(title)) =
                    (&self.bridge, self.selected, self.rename.as_deref())
                    && !title.trim().is_empty()
                {
                    let bridge = bridge.clone();
                    let title = title.trim().chars().take(120).collect::<String>();
                    self.rename = None;
                    return Task::perform(
                        async move {
                            bridge
                                .update_title(id, &title)
                                .await
                                .map_err(|e| e.to_string())
                        },
                        Message::TitleSaved,
                    );
                }
            }
            Message::TitleSaved(Ok(title)) => {
                if let Some(entry) = self
                    .conversations
                    .iter_mut()
                    .find(|entry| entry.id == title.id)
                {
                    *entry = title;
                }
            }
            Message::TitleSaved(Err(error)) => self.error = Some(error),
            Message::Dismiss => {
                self.error = None;
                self.notice = None;
            }
            _ => {}
        }
        Task::none()
    }

    /// A quiet confirmation, only where the settings page can show it.
    fn settings_note(&mut self) {
        if self.inspector_open && self.inspector_settings && self.error.is_none() {
            self.flash("Saved");
        }
    }

    pub(crate) fn flash(&mut self, label: impl Into<std::borrow::Cow<'static, str>>) {
        let label = label.into();
        // Longer notes stay long enough to be read.
        let time = 1850 + 45 * label.len().saturating_sub(40) as u64;
        self.notice = Some(label);
        self.notice_until = Some(self.now + Duration::from_millis(time));
    }

    fn turn_text(&self, id: Uuid, reasoning: bool) -> Option<&str> {
        let entry = self.transcript.iter().find(|entry| entry.turn.id == id)?;
        Some(if reasoning {
            entry.turn.reasoning.as_str()
        } else {
            entry.turn.content.as_str()
        })
        .filter(|text| !text.is_empty())
    }

    fn apply_history(&mut self, history: History) {
        self.switch_chat(Some(history.summary.id));
        self.enter(history.summary.kind);
        self.project = self
            .projects
            .iter()
            .find(|p| Some(p.id) == history.summary.project_id)
            .cloned();
        if !self
            .conversations
            .iter()
            .any(|row| row.id == history.summary.id)
        {
            self.conversations.insert(0, history.summary);
        }
        self.transcript = history.messages.into_iter().map(Presented::new).collect();
    }

    fn sources_task(
        &mut self,
        change: Option<(String, String, bool)>,
        remove: Option<Uuid>,
    ) -> Task<Message> {
        let Some(b) = self.bridge.clone() else {
            return Task::none();
        };
        self.source_epoch += 1;
        self.saving = true;
        let new = self.new_chat();
        if let Some(id) = self.selected {
            Task::perform(
                async move {
                    b.sources(id, change, remove)
                        .await
                        .map_err(|e| e.to_string())
                },
                move |r| Message::LoadedSources(id, r),
            )
        } else {
            Task::perform(
                async move {
                    let h = b.create(&new).await.map_err(|e| e.to_string())?;
                    let sources = b
                        .sources(h.summary.id, change, remove)
                        .await
                        .map_err(|e| e.to_string())?;
                    Ok((h, sources))
                },
                Message::Attached,
            )
        }
    }

    /// Prepares pictures off the interface thread, then saves them with Core.
    fn add_pictures(
        &mut self,
        read: impl FnOnce() -> Result<Vec<crate::pictures::Picture>, String> + Send + 'static,
    ) -> Task<Message> {
        let room = crate::pictures::MAX.saturating_sub(self.pictures.len());
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        if room == 0 {
            self.flash("A message holds up to 8 images");
            return Task::none();
        }
        self.adding += 1;
        let epoch = self.draft_epoch;
        Task::perform(
            async move {
                let ready = tokio::task::spawn_blocking(read)
                    .await
                    .map_err(|_| "Core could not read this image.".to_owned())??;
                let extra = ready.len() > room;
                let mut saved = Vec::new();
                for picture in ready.into_iter().take(room) {
                    let image = bridge
                        .add_image(&picture.name, picture.bytes)
                        .await
                        .map_err(|e| e.to_string())?;
                    saved.push((image, picture.thumb));
                }
                Ok((saved, extra))
            },
            move |result: Result<_, String>| match result {
                Ok((saved, extra)) => {
                    let limit = if extra { saved.len() } else { usize::MAX };
                    Message::PicturesReady(epoch, limit, Ok(saved))
                }
                Err(error) => Message::PicturesReady(epoch, usize::MAX, Err(error)),
            },
        )
    }

    /// Fetches small copies of pictures in the open chat, once each.
    fn load_thumbs(&mut self) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        let wanted: Vec<_> = self
            .transcript
            .iter()
            .flat_map(|entry| &entry.turn.images)
            .map(|image| image.id)
            .filter(|id| !self.thumbs.contains_key(id) && !self.thumbs_asked.contains(id))
            .collect();
        self.thumbs_asked.extend(&wanted);
        Task::batch(wanted.into_iter().map(|id| load_thumb(bridge.clone(), id)))
    }

    /// The title a search gave this page, or its site.
    fn source_title(&self, url: &str) -> String {
        self.transcript
            .iter()
            .rev()
            .flat_map(|entry| &entry.turn.tool_runs)
            .filter(|run| crate::view::web_run(run))
            .filter_map(|run| serde_json::from_str::<serde_json::Value>(&run.output).ok())
            .find_map(|value| {
                value["sources"].as_array()?.iter().find_map(|source| {
                    let same = source["url"]
                        .as_str()?
                        .replace('(', "%28")
                        .replace(')', "%29");
                    let title = source["title"].as_str()?.trim();
                    (same == url && !title.is_empty()).then(|| title.to_owned())
                })
            })
            .unwrap_or_else(|| crate::sources::site(url).to_owned())
    }

    pub fn connect(&mut self) -> Task<Message> {
        match Bridge::new(&self.endpoint) {
            Ok(bridge) => {
                self.bridge = Some(bridge.clone());
                self.checking = true;
                self.error = None;
                Task::perform(
                    async move { bridge.open().await.map(Box::new).map_err(|e| e.to_string()) },
                    Message::Connected,
                )
            }
            Err(error) => {
                self.error = Some(error.to_string());
                Task::none()
            }
        }
    }

    pub(crate) fn load(&mut self, id: Uuid) -> Task<Message> {
        if self.away() && self.working_chat() == Some(id) {
            let back = self.come_back();
            return Task::batch([back, self.look_at_work()]);
        }
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        self.loading_history = true;
        self.error = None;
        Task::perform(
            async move { bridge.conversation(id).await.map_err(|e| e.to_string()) },
            Message::Opened,
        )
    }

    pub fn settings_editable(&self) -> bool {
        !self.listening() && self.connected() && !self.busy() && !self.switching() && !self.saving
    }

    fn save_limit(&mut self, field: TokenLimit) -> Task<Message> {
        let (Some(mut settings), Some(value)) =
            (self.settings.clone(), self.token_limit_edits.get(&field))
        else {
            return Task::none();
        };
        let (min, max) = match field {
            TokenLimit::ToolCalls => (1, 16),
            TokenLimit::AgentRounds => (2, 12),
            TokenLimit::WallTime => (1, 7200),
            TokenLimit::AgentThinking => (0, 32768),
            TokenLimit::VerificationAttempts => (1, 6),
            TokenLimit::Output => (
                settings.reasoning_budget_tokens.unwrap_or_default() + 1,
                32_768,
            ),
            TokenLimit::Thinking if settings.output == "auto" => (1, 32_767),
            TokenLimit::Thinking => (1, settings.max_tokens.saturating_sub(1)),
            TokenLimit::AnswerReserve => (1, 32_767),
            TokenLimit::Context => (
                256,
                self.model()
                    .and_then(|model| model.context)
                    .unwrap_or(1_048_576),
            ),
        };
        let parsed = value
            .trim()
            .parse::<u32>()
            .ok()
            .filter(|value| (min..=max).contains(value));
        if parsed.is_none()
            && (matches!(
                field,
                TokenLimit::ToolCalls | TokenLimit::AgentRounds | TokenLimit::VerificationAttempts
            ) || !value.trim().is_empty())
        {
            self.error = Some(format!("Enter a limit from {min} to {max}."));
            return Task::none();
        }
        match field {
            TokenLimit::Output => {
                settings.output = if parsed.is_some() { "fixed" } else { "auto" }.into();
                settings.max_tokens = parsed.unwrap_or(settings.max_tokens);
            }
            TokenLimit::Thinking => settings.reasoning_budget_tokens = parsed,
            TokenLimit::AnswerReserve => settings.answer_reserve = parsed,
            TokenLimit::Context => settings.context_window = parsed,
            TokenLimit::ToolCalls => settings.agent.calls = parsed.unwrap_or(settings.agent.calls),
            TokenLimit::AgentRounds => {
                settings.agent.rounds = parsed.unwrap_or(settings.agent.rounds)
            }
            TokenLimit::WallTime => settings.agent.wall_seconds = parsed,
            TokenLimit::AgentThinking => settings.agent.reasoning_tokens = parsed,
            TokenLimit::VerificationAttempts => {
                settings.agent.verification_attempts =
                    parsed.unwrap_or(settings.agent.verification_attempts)
            }
        }
        self.save_settings(settings)
    }

    pub(crate) fn save_settings(&mut self, settings: Settings) -> Task<Message> {
        let Some(bridge) = self.bridge.clone() else {
            return Task::none();
        };
        self.saving = true;
        Task::perform(
            async move {
                bridge
                    .save_settings(&settings)
                    .await
                    .map_err(|e| e.to_string())
            },
            Message::SettingsSaved,
        )
    }

    fn generate(&mut self, action: GenerateAction) -> Task<Message> {
        let (Some(bridge), Some(mut settings)) = (self.bridge.clone(), self.settings.clone())
        else {
            return Task::none();
        };
        settings.user_name = self.preferences.name.trim().into();
        self.error = None;
        self.notice = None;
        self.pinned = true;
        self.epoch += 1;
        let epoch = self.epoch;
        let consumes_draft = matches!(
            action,
            GenerateAction::Send { .. } | GenerateAction::Edit { .. }
        );
        self.source_panel = false;
        let tests = self.verification_tests.text();
        let attach = consumes_draft && settings.verification != Verification::Off;
        let include_tests = attach && settings.auto_verify && !tests.trim().is_empty();
        let request = Generate {
            ask_execution: true,
            allow_execution: std::mem::take(&mut self.allow_execution),
            include_sources: self.include_sources,
            spoken: self.studio.talk.is_some(),
            action,
            images: if consumes_draft {
                self.pictures.iter().map(|image| image.id).collect()
            } else {
                Vec::new()
            },
            files: if consumes_draft && self.include_sources {
                self.fresh_files
                    .iter()
                    .filter(|file| self.sources.iter().any(|source| source.id == file.id))
                    .map(|file| file.id)
                    .collect()
            } else {
                Vec::new()
            },
            settings,
            tools: if consumes_draft && !self.in_core() { self.studio.making.take().map(|m| m.tool().to_owned()).into_iter().collect() } else { Vec::new() },
            verification_tests: include_tests.then_some(tests),
        };
        let (task, handle) = Task::run(
            bridge.generate(self.selected, request, self.new_chat()),
            move |change| Message::Stream(epoch, change.map_err(|e| e.to_string())),
        )
        .abortable();
        self.ended = None;
        self.active = Some(Active {
            epoch,
            id: None,
            handle,
            stopping: false,
            consumes_draft,
            chat: None,
        });
        task
    }

    fn stream(&mut self, result: Result<Change, String>) -> Task<Message> {
        match result {
            Ok(Change::Opened(history)) => {
                // The new thread owns the unsent draft until the server accepts it.
                self.preferences.draft_tests.remove(&self.draft_key());
                self.preferences.prompts.remove(&self.draft_key());
                self.selected = Some(history.summary.id);
                self.apply_history(history);
            }
            Ok(Change::Started { id, messages }) => {
                let chat = self.selected;
                if let Some(job) = self.active.as_mut() {
                    job.id = Some(id);
                    job.chat = chat;
                }
                self.core.since = Some(self.now);
                self.core.tidied = None;
                self.entrance = Animation::new(false)
                    .duration(Duration::from_millis(360))
                    .go(true, self.now);
                self.found = None;
                self.transcript = messages.into_iter().map(Presented::new).collect();
                if self.active.as_ref().is_some_and(|job| job.consumes_draft) {
                    self.fresh_files.clear();
                    self.finish_composing();
                    self.persist_prompt();
                }
                self.selection = None;
                tracing::info!(generation_id = %id, "generation started");
                if self.active.as_ref().is_some_and(|job| job.consumes_draft) {
                    // The first message swaps the welcome page for the chat.
                    return Task::batch([self.follow(), focus_box()]);
                }
            }
            Ok(Change::Delta { id, text }) => {
                let sourced = self
                    .parked
                    .as_ref()
                    .unwrap_or(&self.transcript)
                    .iter()
                    .any(|entry| entry.turn.tool_runs.iter().any(crate::view::web_run));
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.grow(&text.answer, sourced);
                    entry.turn.reasoning.push_str(&text.reasoning);
                    entry.reasoning.push_str(&text.reasoning);
                }
            }
            Ok(Change::Metrics { id, metrics }) => {
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.turn.metrics = metrics;
                }
                return Task::none();
            }
            Ok(Change::AnswerReset { id }) => {
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.turn.content.clear();
                    entry.shown = 0;
                    entry.answer = markdown::Content::new();
                }
            }
            Ok(Change::Tools { id, runs }) => {
                let asks = runs.iter().any(|r| r.approval.is_some());
                if !asks {
                    self.review_key = None;
                } else if self.parked.is_none() {
                    }
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.turn.tool_runs = runs;
                    entry.work = crate::steps::Work::of(&entry.turn);
                }
            }
            Ok(Change::Progress { id, updates }) => {
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.turn.updates = updates;
                    entry.work = crate::steps::Work::of(&entry.turn);
                }
            }
            Ok(Change::Work { id, work }) => {
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.turn.work = Some(work);
                }
            }
            Ok(Change::Checks { id, checks }) => {
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.turn.checks = checks;
                }
            }
            Ok(Change::Verification { id, report }) => {
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == id)
                {
                    entry.turn.verification_report = Some(report);
                }
            }
            Ok(Change::Finished(turn)) => {
                tracing::info!(generation_id = %turn.id, status = ?turn.status, "generation ended");
                let ending = match turn.status {
                    Status::Complete => Ending::Done,
                    Status::Error => Ending::Failed(turn.error.clone().unwrap_or_default()),
                    Status::Cancelled | Status::Running => Ending::Stopped,
                };
                if let Some(entry) = self.live()
                    .filter(|entry| entry.turn.id == turn.id)
                {
                    *entry = Presented::new(*turn);
                }
                let away = self.away();
                let chat = self.working_chat();
                let title = self.chat_title(chat);
                self.parked = None;
                self.active = None;
                if away {
                    self.end_away(chat, title, ending);
                }
                if let Some(bridge) = self.bridge.clone() {
                    let refresh = bridge.clone();
                    let later = Task::perform(
                        async move {
                            tokio::time::sleep(Duration::from_secs(12)).await;
                            refresh.conversations().await.map_err(|e| e.to_string())
                        },
                        Message::HistoryUpdated,
                    );
                    let task = Task::perform(
                        async move { bridge.conversations().await.map_err(|e| e.to_string()) },
                        Message::HistoryUpdated,
                    );
                    if away {
                        // The reader is in another chat. Nothing there moves.
                        return Task::batch([task, later]);
                    }
                    return Task::batch([task, later, self.follow(), focus_box(), self.look_at_work()]);
                }
            }
            Err(error) => self.abort_stream(Some(error)),
        }
        self.follow()
    }

    fn stop(&mut self) -> Task<Message> {
        let Some(job) = self.active.as_mut() else {
            return Task::none();
        };
        if job.stopping {
            return Task::none();
        }
        if let (Some(bridge), Some(id)) = (self.bridge.clone(), job.id) {
            job.stopping = true;
            let epoch = job.epoch;
            Task::perform(
                async move { bridge.cancel(id).await.map_err(|e| e.to_string()) },
                move |result| Message::StopResult(epoch, result),
            )
        } else {
            self.abort_stream(None);
            focus_box()
        }
    }

    fn abort_stream(&mut self, error: Option<String>) {
        if self.away() {
            // The chat on screen has nothing to do with it, so it gets no error message either.
            let chat = self.working_chat();
            let title = self.chat_title(chat);
            if let Some(job) = self.active.take() {
                job.handle.abort();
            }
            self.parked = None;
            self.end_away(chat, title, error.map_or(Ending::Stopped, Ending::Failed));
            return;
        }
        if let Some(job) = self.active.take() {
            job.handle.abort();
            if let Some(entry) = self.live()
                .filter(|entry| Some(entry.turn.id) == job.id)
            {
                entry.turn.status = if error.is_some() {
                    Status::Error
                } else {
                    Status::Cancelled
                };
                entry.turn.error.clone_from(&error);
            }
            self.parked = None;
        }
        self.error = error;
    }

    fn follow(&self) -> Task<Message> {
        if self.pinned && self.parked.is_none() { bottom() } else { Task::none() }
    }
}

/// Match folded text and convert positions back to original byte boundaries.
fn source_matches(body: &str, query: &str) -> Vec<(usize, usize)> {
    let needle = query.trim().to_lowercase();
    if needle.is_empty() {
        return vec![];
    }
    let mut map = Vec::with_capacity(body.len() + 1);
    let mut folded = String::with_capacity(body.len());
    for (offset, ch) in body.char_indices() {
        folded.extend(ch.to_lowercase());
        map.resize(folded.len(), offset);
    }
    map.push(body.len());
    folded
        .match_indices(&needle)
        .map(|(i, _)| {
            let start = map[i];
            let last = map[i + needle.len() - 1];
            (
                start,
                last + body[last..].chars().next().unwrap().len_utf8(),
            )
        })
        .collect()
}

pub(crate) fn focus_box() -> Task<Message> {
    operation::focus(COMPOSER).chain(Task::done(Message::Focused))
}

fn bottom() -> Task<Message> {
    operation::snap_to_end(TRANSCRIPT)
}

#[cfg(test)]
pub(crate) fn connected_for_test() -> CoreApp {
    tests::ready()
}

#[cfg(test)]
mod tests {
    use super::*;

    #[tokio::test]
    #[ignore = "writes synthetic frames to CORE_SCREENSHOTS"]
    async fn offscreen() {
        use iced::advanced::renderer::{Headless, Style};
        use iced::{Font, Renderer, Size, mouse};
        use iced_runtime::user_interface::{Cache, UserInterface};
        let folder = std::path::PathBuf::from(std::env::var_os("CORE_SCREENSHOTS").unwrap());
        std::fs::create_dir_all(&folder).unwrap();
        let mut renderer = <Renderer as Headless>::new(
            Font::with_name("Segoe UI"),
            iced::Pixels(16.),
            Some("tiny-skia"),
        )
        .await
        .unwrap();
        for (scene, w, h, scale) in [
            ("reader", 920, 710, 1.),
            ("attached", 1080, 715, 1.),
            ("appearance", 520, 600, 1.5),
            ("light", 1200, 800, 1.),
            ("light", 520, 500, 1.),
            ("project", 520, 500, 1.),
            ("privacy", 520, 600, 1.),
            ("models", 1000, 720, 1.),
            ("context", 1170, 760, 1.),
            ("typing", 1030, 700, 1.),
            ("small", 520, 500, 1.5),
            ("search", 1210, 770, 1.),
            ("changes", 840, 615, 1.),
            ("files", 995, 715, 1.),
            ("checks", 650, 580, 1.25),
            ("requirements", 520, 500, 1.5),
            ("failure", 1000, 660, 1.),
            ("commands", 980, 700, 1.),
            ("home", 1190, 770, 1.),
            ("update-ask", 1190, 770, 1.),
            ("update-ready", 1000, 700, 1.),
            ("update-small", 520, 600, 1.),
            ("about", 1100, 760, 1.),
            ("about-off", 900, 640, 1.),
            ("archive", 1100, 720, 1.),
            ("archive-light", 640, 700, 1.),
            ("plus", 1190, 770, 1.),
            ("options", 1210, 770, 1.),
            ("models", 1100, 710, 1.),
            ("advanced", 1180, 780, 1.),
            ("narrow", 520, 500, 1.5),
            ("settings", 1240, 800, 1.),
            ("lab", 920, 680, 1.),
            ("sources", 650, 630, 1.25),
            ("think", 740, 640, 1.25),
            ("details", 1240, 900, 1.),
            ("pilot", 380, 54, 1.),
            ("pilot-light", 380, 54, 1.),
            ("pilot-work", 460, 54, 1.),
            ("pilot-voice", 460, 89, 1.),
            ("pilot-ask", 460, 135, 1.),
            ("pilot-steps", 460, 292, 1.),
            ("pilot-done", 460, 112, 1.),
            ("pilot-done-light", 460, 112, 1.),
            ("projects", 1190, 800, 1.),
            ("projects-light", 1190, 800, 1.),
            ("project-pick", 1100, 760, 1.),
            ("full", 1100, 760, 1.),
            ("menu-file", 1100, 760, 1.),
            ("menu-edit-light", 900, 640, 1.),
            ("menu-view", 520, 560, 1.),
            ("home-light", 1190, 770, 1.),
            ("first-none", 1190, 770, 1.),
            ("first-found", 1190, 770, 1.),
            ("first-found-light", 1190, 770, 1.),
            ("first-small", 520, 560, 1.),
            ("first-file", 1190, 770, 1.),
            ("models-file", 1190, 1000, 1.),
            ("models-file-light", 1190, 1000, 1.),
            ("models-get", 1190, 1000, 1.),
            ("models-cloud", 1190, 1000, 1.),
            ("first-starter", 1190, 770, 1.),
            ("extras", 1190, 1100, 1.),
            ("studio", 1190, 800, 1.),
            ("voice-own", 1190, 900, 1.),
            ("made", 1190, 860, 1.),
            ("making", 1190, 770, 1.),
            ("talk", 1190, 770, 1.),
            ("talk-light-answer", 700, 700, 1.),
            ("extras-light", 700, 1300, 1.),
            ("usage", 1190, 800, 1.),
            ("usage-light", 600, 800, 1.),
            ("home", 980, 740, 1.5),
            ("personal", 1110, 1200, 1.),
            ("personal", 560, 1700, 1.),
            ("project", 1180, 770, 1.),
            ("chat", 1230, 780, 1.),
            ("verified", 900, 700, 1.),
            ("approval", 675, 680, 1.25),
            ("payload", 750, 640, 1.25),
            ("effort", 1050, 740, 1.),
            ("light-chat", 900, 720, 1.25),
            ("archived-chat", 1050, 720, 1.),
            ("light-project", 600, 640, 1.5),
            ("stream", 790, 690, 1.),
            ("drafting", 1100, 720, 1.),
            ("bubbles", 1190, 860, 1.),
            ("light-bubbles", 900, 760, 1.25),
            ("bubble-list", 1000, 700, 1.),
            ("pictures", 1190, 860, 1.),
            ("light-pictures", 760, 700, 1.25),
            ("picture-need", 900, 640, 1.),
            ("picture-fetch", 640, 600, 1.25),
            ("picture-drop", 1000, 700, 1.),
            ("picture-open", 1000, 700, 1.),
            ("long", 1000, 720, 1.),
            ("light-long", 520, 640, 1.),
            ("web-run", 1100, 700, 1.),
            ("web-answer", 1100, 760, 1.),
            ("web-answer", 560, 640, 1.),
            ("web-approve", 1000, 720, 1.),
            ("web-settings", 1200, 860, 1.),
            ("assist-files", 1100, 760, 1.),
            ("assist-files-light", 620, 700, 1.),
            ("assist-listen", 1100, 760, 1.),
            ("assist-listen-light", 620, 640, 1.),
            ("assist-offer", 900, 640, 1.),
            ("assist-fetch", 620, 640, 1.),
            ("assist-read", 900, 640, 1.),
            ("skim", 1150, 1180, 1.),
            ("skim-light", 900, 1240, 1.),
            ("skim-details", 760, 1500, 1.),
            ("skim-short", 1000, 640, 1.),
            ("core-home", 1190, 770, 1.),
            ("core-start", 1000, 700, 1.),
            ("core-folders", 1100, 760, 1.),
            ("core-run", 1190, 1000, 1.),
            ("core-run-small", 520, 700, 1.),
            ("core-ask", 1100, 760, 1.),
            ("core-ask-edit", 760, 700, 1.),
            ("core-check", 1190, 900, 1.),
            ("core-done", 1190, 860, 1.),
            ("core-done-light", 1190, 860, 1.),
            ("core-open", 1000, 1300, 1.),
            ("core-open-light", 1000, 1300, 1.),
            ("core-run-light", 1190, 1000, 1.),
            ("core-away-light", 1190, 800, 1.),
            ("core-away-small", 640, 700, 1.),
            ("away-new", 1190, 800, 1.),
            ("away-new-light", 1190, 800, 1.),
            ("away-stopped", 1190, 800, 1.),
            ("away-stopped-small", 640, 700, 1.),
            ("search-both", 1100, 760, 1.),
            ("search-both-light", 1100, 760, 1.),
            ("search-archive", 1100, 760, 1.),
            ("limits-light", 1100, 1500, 1.),
            ("privacy", 1100, 1600, 1.),
            ("core-settings-light", 1200, 1000, 1.),
            ("core-context", 1100, 760, 1.),
            ("core-run-said", 1190, 1000, 1.),
            ("core-changes", 1190, 860, 1.),
            ("core-changes-light", 1000, 760, 1.),
            ("core-settings", 1200, 1000, 1.),
        ] {
            // CORE_SCENES=skim,home draws only scenes that start with one of these.
            if std::env::var("CORE_SCENES")
                .is_ok_and(|only| !only.split(',').any(|name| scene.starts_with(name)))
            {
                continue;
            }
            let (mut app, _) = CoreApp::boot();
            // Earlier tests may have saved another space.
            app.enter(Space::Thread);
            app.chrome = true;
            app.entrance = Animation::new(true);
            app.checking = false;
            app.settings=Some(serde_json::from_value(serde_json::json!({"model":"Qwen4-35B-A3B","temperature":0.7,"top_p":0.95,"max_tokens":2048,"system_prompt":"","reasoning":"default","prompt_policy":"default","context_policy":"keep","tool_permissions":["sandbox_python"],"auto_verify":true})).unwrap());
            app.preferences.appearance = if matches!(
                scene,
                "light-bubbles"
                    | "archive-light"
                    | "projects-light"
                    | "pilot-light"
                    | "pilot-done-light"
                    | "menu-edit-light"
                    | "home-light"
                    | "first-found-light"
                    | "models-file-light"
                    | "usage-light"
                    | "skim-light"
                    | "core-done-light"
                    | "core-open-light"
                    | "core-run-light"
                    | "core-away-light"
                    | "away-new-light"
                    | "search-both-light"
                    | "core-settings-light"
                    | "limits-light"
                    | "assist-files-light"
                    | "assist-listen-light"
                    | "light-pictures"
                    | "light"
                    | "privacy"
                    | "models"
                    | "light-chat"
                    | "light-project"
                    | "light-long"
            ) {
                1
            } else {
                0
            };
            app.preferences.name = "Alex".into();
            if matches!(
                scene,
                "web-run" | "web-answer" | "web-approve" | "web-settings"
            ) {
                app.network_live = "local-first".into();
                let settings = app.settings.as_mut().unwrap();
                settings
                    .tool_permissions
                    .extend(WEB_ACCESS.map(str::to_owned));
                settings.web_approval = WebApproval::Auto;
            }
            if scene.starts_with("update") || scene.starts_with("about") {
                app.updatable = true;
                if scene != "update-ask" {
                    app.preferences.updates = Some(scene != "about-off");
                    let offer = update::Offer::sample();
                    app.release = Some(markdown::Content::parse(&offer.notes));
                    app.update = update::State::Ready(offer);
                }
                if scene == "about-off" {
                    app.update = update::State::Failed(
                        "The release page is not available to the public.".into(),
                    );
                }
            }
            if matches!(scene, "long" | "light-long") {
                app.composer = text_editor::Content::with_text(
                    "Please review this plan before the meeting:\n\n1. Open the new interface and try the editor.\n2. Write a short draft with a list, a table and some code.\n3. Change projects, then check that every draft is still there.\n4. Note which shortcuts were easy to find and which were not.\n\nPoint out anything that is missing or in the wrong order.",
                );
                app.send_motion = Animation::new(true);
            }
            if scene == "typing" {
                app.composer = text_editor::Content::with_text(
                    "Help me organize the notes from today's planning meeting.",
                );
                app.send_motion = Animation::new(true);
            }
            app.workspace=matches!(scene,"changes"|"files"|"checks"|"requirements").then(||(Uuid::nil(),serde_json::from_value(serde_json::json!({
                "revision":"913ae371","files":{"candidate.py":"def count(items):\n    return len(set(items))\n","notes.md":"Usage"},
                "passing":{"candidate.py":"def count(items): return 0"},"changes":{"candidate.py":"-return 0\n+return len(set(items))"},
                "remaining":"Run the supplied checks again after editing.","criteria":["Count distinct values in a sequence.","Handle empty lists and duplicate items."],"reviewed":[0],
                "events":[{"attempt":1,"sha256":"55cd90a1","status":"failed","provenance":"user","duration_ms":1024,"detail":"AssertionError: expected 2 distinct values."}]
            })).unwrap()));
            app.workspace_tab = match scene {
                "changes" => "Changes",
                "checks" => "Checks",
                "requirements" => "Requirements",
                _ => "Files",
            };
            app.clear_search();
            app.palette = (scene == "commands").then(String::new);
            app.error = (scene == "failure")
                .then(|| "Inference unavailable. Check the local server or choose a model.".into());
            app.width = w as f32;
            app.height = h as f32;
            app.provider=Some(serde_json::from_value(serde_json::json!({"online":true,"models":[{"id":"Qwen4-35B-A3B","context":32768,"capabilities":{"top_k":true,"min_p":true,"repetition_penalty":true,"seed":true,"reasoning":["default","instant","high"]}}],"engine_context":32768})).unwrap());
            if scene.starts_with("first") {
                app.provider = Some(serde_json::from_value(serde_json::json!({"online":false,"models":[],"detail":"Could not connect to the inference provider."})).unwrap());
                app.servers = Some(if matches!(scene, "first-none" | "first-file" | "first-starter") { vec![] } else {
                    serde_json::from_value(serde_json::json!([{"name":"Ollama","kind":"openai","base_url":"http://127.0.0.1:11434/v1","models":5,"tools":3},{"name":"LM Studio","kind":"openai","base_url":"http://127.0.0.1:1234/v1","models":1,"tools":0}])).unwrap()
                });
            }
            app.sidebar_override = Some(w >= 880);
            if scene == "think" || scene == "light" {
                app.settings.as_mut().unwrap().reasoning = Effort::High;
            }
            app.sidebar_motion = Animation::new(w >= 880);
            app.inspector_open = matches!(
                scene,
                "settings" | "personal" | "appearance" | "privacy" | "models" | "web-settings" | "limits-light"
            );
            app.settings_section = if scene == "limits-light" {
                "Advanced"
            } else if scene == "privacy" {
                app.network = [("socket.connect", true, 5), ("socket.getaddrinfo", false, 700)]
                    .map(|(event, ok, before)| serde_json::json!({"at":std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).unwrap().as_secs() - before,"event":event,"allowed":ok,"local":ok,"port":if ok {Some(8080)} else {None}}))
                    .into();
                "Privacy"
            } else if scene == "models" {
                "Models"
            } else if scene == "personal" {
                "Personal"
            } else if scene == "web-settings" {
                "Agents & tools"
            } else {
                "Appearance"
            };
            if scene.starts_with("models-") {
                app.inspector_open = true;
                app.settings_section = "Models";
            }
            if scene == "first-file" || scene.starts_with("models-") {
                let ready = scene.starts_with("models-file");
                app.model_file = Some(crate::model_file::ModelFile { active: ready, model: r"D:\Models\Example-35B-Q4_K_M.gguf".into(), size: 21_166_323_776, images: true,
                    program: if ready { r"C:\llama.cpp\llama-server.exe".into() } else { String::new() }, ..Default::default() });
            }
            if scene == "first-starter" || scene.starts_with("models") {
                let service = |id: &str, name: &str, saved| crate::cloud::Service { id: id.into(), name: name.into(), base_url: format!("https://{id}/v1"), keys: "https://x".into(), saved };
                app.desk.cloud = Some(crate::cloud::Cloud { services: vec![service("openai", "OpenAI", false), service("anthropic", "Anthropic (Claude)", true)], ..Default::default() });
                app.desk.starter = Some(crate::cloud::Starter { graphics: 12., memory: 32., offers: vec![crate::cloud::Offer { tag: "gemma4:12b".into(), name: "Gemma 4 12B".into(), size: 8. }], ..Default::default() });
            }
            if scene == "models-cloud" {
                app.inference = Some(crate::domain::Endpoint { kind: "chatgpt".into(), base_url: "https://api.openai.com/v1".into() });
                let plan = &mut app.desk.cloud.as_mut().unwrap().chatgpt;
                (plan.state, plan.account) = ("ready".into(), "alex@example.com".into());
                app.desk.picked = Some(app.desk.cloud.as_ref().unwrap().services[0].clone());
            }
            if matches!(scene, "studio" | "voice-own") {
                app.inspector_open = true;
                app.settings_section = if scene == "studio" { "Images & video" } else { "Voice" };
                let maker = |id: &str, kind: &str| crate::studio::Maker { id: id.into(), name: id.into(), kind: kind.into(), remote: false };
                app.studio.makers = Some(crate::studio::Makers { makers: vec![maker("Z-Image", "image"), maker("Wan 2.2", "video")], image: "Z-Image".into(), video: "Wan 2.2".into(), workflows: vec!["Flux portrait".into()] });
                app.studio.voice = Some(crate::studio::Voice { voices: vec![crate::studio::Tongue { id: "z".into(), name: "Zira - English (United States)".into() }], voice: "z".into(), rate: 1, ..Default::default() });
            }
            if scene == "voice-own" {
                app.speech.status = Some(crate::domain::SpeechStatus { state: "ready".into(), done: 0, total: 0, detail: String::new() });
            }
            if scene == "making" {
                app.studio.making = Some(crate::studio::Making::Image);
            }
            if scene.starts_with("talk") {
                let listening = scene == "talk";
                app.studio.talk = Some(if listening { crate::studio::Talk::Listening } else { crate::studio::Talk::Answering });
                if listening {
                    let (_, handle) = Task::<Message>::none().abortable();
                    app.speech.session = Some(crate::assist::Session { phase: crate::assist::Phase::Listening, epoch: 1, settled: String::new(), partial: "What should I cook tonight".into(), level: 0.7, handle });
                }
            }
            if scene.starts_with("extras") {
                app.inspector_open = true;
                app.settings_section = "Connectors & plugins";
                let item = |name: &str, state: &str, detail: &str, tools: &[&str]| crate::extras::Connector { id: name.into(), name: name.into(), enabled: state != "off", state: state.into(), detail: detail.into(),
                    place: "https://example.com/mcp".into(), remote: true, tools: tools.iter().map(|t| t.to_string()).collect(), ..Default::default() };
                app.extras.connectors = Some(vec![item("GitHub", "ready", "", &["search_issues", "get_file", "create_issue"]), item("Linear", "sign_in", "", &[]),
                    item("Files", "failed", "The program “npx” was not found. Install Node.js first.", &[]), item("Notion", "off", "", &[])]);
                let skill = |name: &str, about: &str| crate::extras::Skill { name: name.into(), about: about.into(), path: "skills/a/SKILL.md".into() };
                app.extras.plugins = vec![crate::extras::Plugin { id: "release".into(), name: "Release helper".into(), about: "Writes release notes.".into(), enabled: true, skills: vec![skill("release-notes", "")], connectors: vec!["Tracker".into()], ..Default::default() },
                    crate::extras::Plugin { id: "my-skills".into(), enabled: true, skills: vec![skill("Weekly report", "When I ask for my weekly report")], ..Default::default() }];
                app.extras.source = "npx -y some-server".into();
                app.extras.writing = scene == "extras-light";
            }
            if scene.starts_with("about") {
                app.inspector_open = true;
                app.settings_section = "About";
            }
            app.project_form = matches!(scene, "project" | "light-project");
            if app.project_form {
                app.project_name = "Study".into();
                app.denied.push("mcp".into());
            }
            app.sources.clear();
            app.inspector_settings = app.inspector_open;
            app.panel_motion = Animation::new(app.inspector_open);
            app.lab_open = scene == "lab";
            app.challenge_confirm = app.lab_open;
            app.source_panel = scene == "sources";
            if matches!(scene, "sources" | "reader" | "attached") {
                app.sources = vec![Source {
pages: None,
note: String::new(),
size: 0,
                    id: Uuid::nil(),
                    shared: false,
                    name: "Planning notes.docx".into(),
                    kind: "file".into(),
                    body: "Workshop planning\n\nThe first session will cover the new interface. Give each participant a few minutes to try the editor and write a short draft.\n\nOpen questions\n\nWhich shortcuts are easiest to discover? Can everyone find their saved work after changing projects?\n\n".repeat(26),
                }];
            }
            if scene == "reader" {
                app.preview_source = Some(Uuid::nil());
                let _ = app.update(Message::SourceQuery("shortcuts".into()));
            }
            if matches!(
                scene,
                "search"
                    | "chat"
                    | "verified"
                    | "approval"
                    | "stream"
                    | "drafting"
                    | "payload"
                    | "light-chat"
                    | "bubbles"
                    | "light-bubbles"
                    | "bubble-list"
                    | "made" | "pictures"
                    | "light-pictures"
                    | "picture-need"
                    | "picture-fetch"
                    | "picture-drop"
                    | "picture-open"
                    | "archived-chat"
                    | "web-run"
                    | "web-answer"
                    | "web-approve"
            ) || scene.starts_with("assist")
                || scene.starts_with("skim")
            {
                let mut chat = history();
                chat.messages[0].content = "How do I count the unique values in a list?".into();
                chat.messages[1].content="Use a set to keep one copy of each value.\n\n```python\nvalues = [2, 2, 4]\nprint(len(set(values)))\n```\n\nThis prints **2**.".into();
                chat.messages[1].reasoning.clear();
                if scene.contains("bubble") {
                    chat.messages[0].content = "What is the latest news?".into();
                    chat.messages[1].content = "## Today\n\nMarkets rose after the announcement ([apnews.com](https://apnews.com/a)). Analysts expect the change to hold through the spring, although several warned that supply could tighten again ([cbsnews.com](https://www.cbsnews.com/b)).\n\n- **Energy:** prices fell for a third week ([reuters.com](https://www.reuters.com/c))\n- **Travel:** airports reported short delays after the storm, with most routes back to normal by the evening ([apnews.com](https://apnews.com/d))\n\n| City | Change |\n|---|---|\n| Oslo | 4% ([nrk.no](https://nrk.no/e)) |\n\nA short line. ([cbsnews.com](https://www.cbsnews.com/b))".into();
                }
                if scene.contains("picture") {
                    let refs: Vec<ImageRef> = (10..13)
                        .map(|n| ImageRef {
                            clip: None,
                            id: Uuid::from_u128(n),
                            name: format!("photo-{n}.png"),
                        })
                        .collect();
                    for (n, image) in refs.iter().enumerate() {
                        let (w, h) = [(320u32, 200u32), (160, 240), (240, 240)][n];
                        app.thumbs.insert(
                            image.id,
                            crate::pictures::Thumb::sample(w, h, 120 + 40 * n as u8),
                        );
                    }
                    chat.messages[0].content = "What is in this picture?".into();
                    chat.messages[0].images = refs[..1].to_vec();
                    chat.messages[1].content = "A smooth colour gradient.".into();
                    if scene == "light-pictures" {
                        chat.messages[0].images = refs;
                    }
                }
                if scene == "made" {
                    let id = Uuid::from_u128(20);
                    app.thumbs.insert(id, crate::pictures::Thumb::sample(480, 270, 170));
                    chat.messages[0].content = "Waves at night, slow camera".into();
                    chat.messages[1].content = String::new();
                    chat.messages[1].images = vec![ImageRef { id, name: "Waves".into(), clip: Some("a.mp4".into()) }];
                }
                if scene.starts_with("skim") {
                    chat.messages[0].content = "Does the regression line fit, and what does it predict for 2014?".into();
                    let t = &mut chat.messages[1];
                    t.content = if scene == "skim-short" {
                        "Yes. The slope is positive, so sales grew each year.".into()
                    } else {
                        "Sales grew every year. The line predicts about **187 thousand** units for 2014.\n\n## Sales by year\n\n```text\n2008   ███████████████ 155\n2010   ████████████████ 166\n2012   █████████████████ 175\n2014   ██████████████████ 187  predicted\n```\n\n## How close the line is\n\n| Year | Actual | Predicted |\n|---|---|---|\n| 2010 | 166 | 165.9 |\n| 2012 | 175 | 176.5 |\n\n## On your calculator\n\n```text\nSTAT → Edit → L1 = years, L2 = sales\n                │\n                ▼\nSTAT → CALC → LinReg → store in Y1\n```\n\n2014 lies outside the data, so treat it as an estimate.".into()
                    };
                    t.reasoning = "The slope is 5.3.".into();
                    t.checks = serde_json::from_value(serde_json::json!([
                        {"kind":"arithmetic","status":"open","count":3,"detail":"The calculation gives 187.1."}])).unwrap();
                    t.tool_runs = vec![serde_json::from_value(serde_json::json!({"name":"calculate","display_name":"Calculator","ok":true,"status":"succeeded","output":"{\"result\":\"187.1\"}","duration_ms":2,"inputs":{"expression":"112.9+5.3*14"}})).unwrap()];
                }
                if scene == "web-answer" {
                    chat.messages[0].content = "How much does an RX 9070 XT cost right now?".into();
                    let t = &mut chat.messages[1];
                    t.content = "The RX 9070 XT costs about **$980 to $1,050** new in the US right now, well above its $599 launch price.\n\n- The lowest new price is around $990 ([gpuprix.com](https://gpuprix.com/us/gpus/radeon-rx-9070-xt))\n- Amazon and Newegg list it at $1,045 ([gpudojo.com](https://gpudojo.com/rx-9070-xt))".into();
                    t.tool_runs = vec![
                        serde_json::from_value(serde_json::json!({"name":"web_search","display_name":"Web search","ok":true,"status":"succeeded","output":"{\"sources\":[{\"id\":1,\"url\":\"https://gpuprix.com/x\",\"title\":\"RX 9070 XT price history\",\"text\":\"\"}]}","duration_ms":740,"inputs":{"query":"RX 9070 XT price"}})).unwrap(),
                        serde_json::from_value(serde_json::json!({"name":"read_page","display_name":"Read page","ok":true,"status":"succeeded","output":"","duration_ms":390,"inputs":{"pages":["https://gpuprix.com/x","https://gpudojo.com/y"]}})).unwrap(),
                    ];
                }
                if scene.starts_with("assist") {
                    chat.messages[0].content = "What changed between the two reports?".into();
                    chat.messages[0].files = serde_json::from_value(serde_json::json!([
                        {"id":Uuid::nil(),"name":"Annual report 2026.pdf","pages":84},
                        {"id":Uuid::from_u128(9),"name":"Regional sales.xlsx"}]))
                    .unwrap();
                    let t = &mut chat.messages[1];
                    t.content = "Revenue rose 12% to **$4.1 million** (Annual report 2026.pdf, page 12). The north region grew most.".into();
                    t.updates = serde_json::from_value(serde_json::json!([{"text":"Let me compare the totals in both files first."}])).unwrap();
                    t.readings = serde_json::from_value(serde_json::json!([
                        {"name":"Annual report 2026.pdf","whole":false,"detail":"5 of 84 pages read"},
                        {"name":"Regional sales.xlsx","whole":true,"detail":"2 sheets"}])).unwrap();
                    t.checks = serde_json::from_value(serde_json::json!([
                        {"kind":"arithmetic","status":"passed","count":3},
                        {"kind":"conclusions","status":"corrected","count":1}]))
                    .unwrap();
                }
                if scene == "verified" {
                    chat.messages[0].content =
                        "Write a Python function to count unique values and check my examples."
                            .into();
                    let t = &mut chat.messages[1];
                    t.content = "Here’s the checked function.".into();
                    t.has_artifact = true;
                    t.verification_report=Some(serde_json::from_value(serde_json::json!({"status":"verified","method":"python_tests","detail":"3 tests passed.","provenance":"user","attempt":2,"candidate":"def unique_count(items): return len(set(items))"})).unwrap());
                    t.tool_runs=vec![serde_json::from_value(serde_json::json!({"name":"python","ok":true,"status":"succeeded","output":"3 tests passed.","duration_ms":1640})).unwrap()];
                    app.tool_details.insert(t.id);
                }
                if matches!(
                    scene,
                    "stream" | "drafting" | "approval" | "payload" | "web-run" | "web-approve"
                ) {
                    let (_, handle) = Task::<Message>::none().abortable();
                    app.active = Some(Active {
                        epoch: 1,
                        id: Some(chat.messages[1].id),
                        handle,
                        stopping: false,
                        consumes_draft: false,
                        chat: None,
                    });
                    chat.messages[1].status = crate::domain::Status::Running;
                    if scene.starts_with("web") {
                        chat.messages[0].content =
                            "How much does an RX 9070 XT cost right now?".into();
                        let t = &mut chat.messages[1];
                        t.content.clear();
                        t.tool_runs = vec![serde_json::from_value(if scene == "web-run" {
                            serde_json::json!({"name":"web_search","status":"running","ok":false,"output":"","inputs":{"query":"RX 9070 XT price"}})
                        } else {
                            serde_json::json!({"name":"web_search","display_name":"Web search","approval":Uuid::nil(),"status":"running","ok":false,"output":"","inputs":{"query":"RX 9070 XT price"}})
                        }).unwrap()];
                    } else if matches!(scene, "approval" | "payload") {
                        if scene == "payload" {
                            app.review_key = Some(Uuid::nil());
                        }
                        chat.messages[0].content = "Look up today's workshop schedule.".into();
                        let t = &mut chat.messages[1];
                        t.content.clear();
                        t.tool_runs=vec![serde_json::from_value(serde_json::json!({"name":"mcp_query","display_name":"Workshop calendar · https://example.invalid","approval":Uuid::nil(),"status":"running","ok":false,"output":"","inputs":{"query":"Workshop schedule today"}})).unwrap()];
                    } else {
                        chat.messages[1].content =
                            "Use a set to keep one copy of each value. Here’s how".into();
                    }
                }
                app.apply_history(chat);
                if scene.starts_with("assist") {
                    app.sources = serde_json::from_value(serde_json::json!([
                        {"id":Uuid::nil(),"name":"Annual report 2026.pdf","body":"Revenue","kind":"file","pages":84,"size":260000}])).unwrap();
                    if scene.contains("listen") {
                        app.composer = text_editor::Content::with_text("Then write a summary.");
                        app.speech.begin(1);
                        let session = app.speech.session.as_mut().unwrap();
                        session.phase = crate::assist::Phase::Listening;
                        session.level = 0.7;
                        session.settled =
                            "Compare the prefill speed of llama.cpp and PolyStrata.".into();
                        session.partial = "Then show it".into();
                    }
                    if matches!(scene, "assist-offer" | "assist-fetch") {
                        app.speech.offered = true;
                        app.speech.status = Some(serde_json::from_value(serde_json::json!({"state":if scene == "assist-offer" {"missing"} else {"downloading"},"done":210_000_000,"total":515_494_994})).unwrap());
                    }
                    if scene == "assist-read" {
                        app.reading = vec![
                            "Annual report 2026.pdf".into(),
                            "b.csv".into(),
                            "c.csv".into(),
                        ];
                    }
                }
                if scene.contains("picture") {
                    app.pictures = app.transcript[0].turn.images.clone();
                    app.send_motion = Animation::new(true);
                    app.dropping = scene == "picture-drop";
                    app.viewing = (scene == "picture-open").then(|| (Uuid::from_u128(10), None));
                    let need = matches!(scene, "picture-need" | "picture-fetch");
                    if let Some(provider) = &mut app.provider {
                        for model in &mut provider.models {
                            model.capabilities.images = !need;
                        }
                    }
                    app.vision = need.then(|| Vision {
                        state: if scene == "picture-need" {
                            "missing"
                        } else {
                            "downloading"
                        }
                        .into(),
                        done: 390_000_000,
                        total: 902_822_048,
                        detail: String::new(),
                    });
                }
                if scene == "bubble-list" {
                    let _ = app.update(Message::OpenLink(
                        "core-sources:https://apnews.com/a^https://www.cbsnews.com/b".into(),
                    ));
                }
                if scene == "drafting" {
                    app.composer =
                        text_editor::Content::with_text("And how would I keep the original order?");
                    app.send_motion = Animation::new(true);
                }
                if scene == "archived-chat" {
                    app.conversations.push(Conversation {
                        id: app.selected.unwrap(),
                        title: "Test chat".into(),
                        project_id: None,
                        updated_at: String::new(),
                        archived: true,
                        kind: Space::Thread,
                        folder: None,
                        access: Access::Edit,
                    });
                }
                if scene == "search" {
                    app.history_query = "unique".into();
                    app.hits.insert(
                        app.selected.unwrap(),
                        crate::domain::SearchHit {
                            snippet: "…count the unique values in a list".into(),
                            messages: vec![app.transcript[0].turn.id],
                        },
                    );
                    app.found = Some(0);
                } else {
                    app.clear_search();
                }
                if matches!(scene, "verified" | "skim-details") {
                    app.tool_details.insert(Uuid::from_u128(2));
                }
            }
            match scene {
                "search" => app.search_open = true,
                "plus" => {
                    app.plus = Some(iced::Rectangle {
                        x: 390.,
                        y: 450.,
                        width: 33.,
                        height: 33.,
                    })
                }
                "options" => {
                    app.apply_history(history());
                    app.more = true;
                }
                "models" | "advanced" | "effort" => {
                    app.inspector_open = true;
                    app.inspector_settings = true;
                    app.settings_section = if matches!(scene, "models" | "effort") {
                        if scene == "effort" {
                            app.effort_menu = Some(1);
                            app.effort_focus = true;
                        }
                        "Models"
                    } else {
                        "Advanced"
                    };
                    if scene == "models" {
                        app.endpoint_edit = Some("http://127.0.0.1:8080/v1".into());
                    }
                }
                "lab" => {
                    app.challenge_confirm = false;
                    app.lab.rows=serde_json::from_value(serde_json::json!([{"id":"1","created":"2026-12-19T16:00:00Z","suite":"direct","elapsed_ms":532.0,"success":false,"model":"Local model","reasoning":"default","failure":"Output reached the token limit."}])).unwrap();
                }
                _ => {}
            }
            if ["home", "projects", "menu", "archive", "usage", "project-pick"].iter().any(|s| scene.starts_with(s)) {
                a_full_sidebar(&mut app);
                app.projects_open = scene.starts_with("projects");
                if scene.starts_with("project") {
                    app.project = app.projects.first().cloned();
                }
                app.menu = match scene {
                    "menu-file" => Some(0),
                    "menu-edit-light" => Some(1),
                    "menu-view" => Some(2),
                    _ => None,
                };
                app.menu_index = app.menu;
                if scene.starts_with("archive") || scene.starts_with("usage") {
                    app.inspector_open = true;
                    app.inspector_settings = true;
                    app.panel_motion = Animation::new(true);
                    app.settings_section = if scene.starts_with("usage") { "Usage" } else { "Archived chats" };
                    app.forgetting = app.conversations.iter().filter(|c| c.archived).nth(1).map(|c| Forget::One(c.id));
                }
            }
            if scene.starts_with("pilot") {
                app.pilot.open = true;
                let step = |text: &str, state: &str, detail: &str| serde_json::json!({"text":text,"state":state,"detail":detail});
                let steps = [
                    step("Open Notepad", "done", ""),
                    step("Click Bold", "failed", "There is no control 12 on the screen now."),
                    step("Add coffee and make the title bigger", "said", ""),
                    step("Type “Milk, eggs, flour, coffee” in Text editor", "done", ""),
                    step("Click Save", "doing", ""),
                ];
                let (state, ask) = match scene {
                    "pilot-ask" => ("asking", serde_json::json!({"key":"k","title":"Click “Replace existing file” in Notepad?","answer":false})),
                    "pilot-done" | "pilot-done-light" => ("done", serde_json::Value::Null),
                    _ => ("working", serde_json::Value::Null),
                };
                if !matches!(scene, "pilot" | "pilot-light") {
                    app.pilot.now = serde_json::from_value(serde_json::json!({"state":state,"task":"Write a shopping list","steps":steps,
                        "answer":if state == "done" { "The list is saved on your desktop as shopping.txt. It has four things on it, and coffee is the last one." } else { "" },
                        "note":"","ask":ask,"app":"Notepad","fps":40,"seconds":21,"version":3})).unwrap();
                }
                if scene.starts_with("pilot-voice") {
                    app.pilot.pretend_voice(0.5, "no wait, put the coffee at the top of the");
                }
                app.pilot.unfolded = scene == "pilot-steps";
                app.pilot.size = app.pilot.wanted();
                assert_eq!((app.pilot.size.0 as u32, app.pilot.size.1 as u32), (app.width as u32, app.height as u32), "{scene}");
            }
            if scene == "details" {
                let mut chat = history();
                chat.messages[1].metrics = serde_json::from_value(serde_json::json!({
                    "decode_tokens_per_second":{"value":61.4,"source":"backend"},"prefill_tokens_per_second":{"value":842.0,"source":"backend"},
                    "input_tokens":{"value":11840.0,"source":"backend"},"output_tokens":{"value":412.0,"source":"backend"},
                    "completion_ms":{"value":21400.0,"source":"app"},"inference_ms":{"value":20100.0,"source":"app"}})).unwrap();
                app.apply_history(chat);
                let _ = app.update(Message::ToggleMore);
                let _ = app.update(Message::ToggleInspector);
                app.panel_motion = Animation::new(true);
            }
            if matches!(scene, "context" | "small" | "think" | "project-pick" | "full" | "core-context") {
                if scene != "core-context" {
                    app.apply_history(history());
                }
                if scene == "full" {
                    app.composer = text_editor::Content::with_text(&"A long draft. ".repeat(8600));
                }
                if scene.starts_with("project") {
                    app.project = app.projects.first().cloned();
                }
                app.pop = match scene {
                    "think" => Pop::Effort,
                    "project-pick" => Pop::Project,
                    _ => Pop::Context,
                };
                app.plus = Some(iced::Rectangle {
                    x: if scene == "project-pick" { 400. } else { w as f32 - 290. },
                    y: h as f32 - 88.,
                    width: 36.,
                    height: 36.,
                });
            }
            if scene.starts_with("core") || scene.starts_with("away-") || scene.starts_with("search-") {
                core_scene(&mut app, scene);
            }
            if scene == "options" {
                // Reuse exactly the widget cache that the window reuses between frames.
                use iced::advanced::widget::{
                    Id, Operation,
                    operation::{Scrollable, scrollable as scroll},
                };
                struct Offset(Option<f32>);
                impl Operation for Offset {
                    fn traverse(&mut self, visit: &mut dyn FnMut(&mut dyn Operation)) {
                        visit(self);
                    }
                    fn scrollable(
                        &mut self,
                        id: Option<&Id>,
                        _: iced::Rectangle,
                        _: iced::Rectangle,
                        t: iced::Vector,
                        _: &mut dyn Scrollable,
                    ) {
                        if id == Some(&Id::new(TRANSCRIPT)) {
                            self.0 = Some(t.y);
                        }
                    }
                }
                let mut chat = history();
                chat.messages[1].content = "A long conversation.\n\n".repeat(125);
                app.apply_history(chat);
                app.more = false;
                let size = Size::new(w as f32, h as f32);
                let mut cache = Cache::default();
                let mut last = None;
                for pass in 0..3 {
                    let mut ui =
                        UserInterface::build(crate::view::render(&app), size, cache, &mut renderer);
                    if pass == 0 {
                        ui.operate(
                            &renderer,
                            &mut scroll::snap_to(
                                Id::new(TRANSCRIPT),
                                scroll::RelativeOffset {
                                    x: None,
                                    y: Some(1.),
                                },
                            ),
                        );
                    }
                    let mut offset = Offset(None);
                    ui.operate(&renderer, &mut offset);
                    assert!(offset.0.unwrap().abs() > 400.);
                    if let Some(old) = last {
                        assert_eq!(old, offset.0.unwrap(), "Menu changed transcript offset");
                    }
                    last = offset.0;
                    cache = ui.into_cache();
                    let _ = app.update(Message::ToggleMore);
                }
                app.apply_history(history());
                app.more = true;
            }
            let mut ui = UserInterface::build(
                crate::view::render(&app),
                Size::new(w as f32, h as f32),
                Cache::default(),
                &mut renderer,
            );
            let _ = ui.update(
                &[iced::Event::Window(window::Event::RedrawRequested(
                    iced::time::Instant::now(),
                ))],
                mouse::Cursor::Unavailable,
                &mut renderer,
                &mut iced_runtime::core::clipboard::Null,
                &mut Vec::new(),
            );
            ui.draw(
                &mut renderer,
                &app.theme(),
                &Style {
                    text_color: app.theme().palette().text,
                },
                mouse::Cursor::Unavailable,
            );
            let size = Size::new((w as f32 * scale) as u32, (h as f32 * scale) as u32);
            let mut pixels = renderer.screenshot(size, scale, app.theme().palette().background);
            for p in pixels.chunks_exact_mut(4) {
                p.swap(0, 2)
            }
            std::fs::write(
                folder.join(format!("{scene}-{}-{}.bgra", size.width, size.height)),
                pixels,
            )
            .unwrap();
        }
    }

    #[test]
    fn pictures_travel_with_the_draft_and_the_message() {
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        app.checking = false;
        let picture = |n| {
            let handle = crate::pictures::Thumb::sample(1, 1, 0);
            (
                ImageRef {
                    clip: None,
                    id: Uuid::from_u128(n),
                    name: "a.png".into(),
                },
                handle,
            )
        };
        let epoch = app.draft_epoch;
        app.adding = 1;
        let _ = app.update(Message::PicturesReady(
            epoch,
            usize::MAX,
            Ok((0..9).map(picture).collect()),
        ));
        assert_eq!((app.pictures.len(), app.adding), (8, 0));
        assert!(app.has_message() && app.composer.text().trim().is_empty());
        let _ = app.update(Message::RemovePicture(Uuid::from_u128(3)));
        assert_eq!(app.pictures.len(), 7);
        // Leaving the chat keeps them with its draft, and a late picture does not follow.
        let home = app.selected;
        app.switch_chat(None);
        assert!(app.pictures.is_empty());
        let _ = app.update(Message::PicturesReady(
            epoch,
            usize::MAX,
            Ok(vec![picture(20)]),
        ));
        assert!(app.pictures.is_empty());
        app.switch_chat(home);
        assert_eq!(app.pictures.len(), 7);
        app.finish_composing();
        assert!(app.pictures.is_empty());
        // Editing a message brings its own pictures back, and cancelling restores the draft.
        app.pictures = vec![picture(30).0];
        app.transcript[0].turn.images = vec![picture(1).0, picture(2).0];
        let _ = app.update(Message::Edit(app.transcript[0].turn.id));
        assert_eq!(app.pictures.len(), 2);
        let _ = app.update(Message::CancelEdit);
        assert_eq!(app.pictures[0].id, Uuid::from_u128(30));
    }

    #[test]
    fn source_numbers_wait_and_bubbles_open_a_list() {
        let mut turn = history().messages.remove(1);
        turn.content.clear();
        let mut entry = Presented::new(turn);
        for part in ["It is 5 [", "1", "]", ". Done [2]"] {
            entry.grow(part, true);
        }
        assert_eq!(entry.turn.content, "It is 5 [1]. Done [2]");
        assert_eq!(&entry.turn.content[entry.shown..], " [2]");
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        let _ = app.update(Message::OpenLink(
            "core-sources:https://a.org/x^https://b.org/".into(),
        ));
        assert_eq!(
            app.source_list[1],
            ("b.org".into(), "https://b.org/".into())
        );
        let _ = app.update(Message::Escape);
        assert!(app.source_list.is_empty());
    }

    #[test]
    fn the_context_shortcut_closes_what_it_opened() {
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        app.checking = false;
        app.settings = Some(serde_json::from_value(serde_json::json!({"model":"local","temperature":0.7,"top_p":0.95,"max_tokens":2048,"system_prompt":"","reasoning":"default","prompt_policy":"default","context_policy":"keep","tool_permissions":[],"auto_verify":true})).unwrap());
        let _ = app.update(Message::ImageRead(Ok(Some("draft ".into()))));
        let _ = app.update(Message::Pasted(Some("text".into())));
        assert_eq!(app.composer.text(), "draft text");
        // Without a window there is no anchor to find. The answer arrives as this message.
        let _ = app.update(Message::Anchored(Pop::Context, iced::Rectangle::default()));
        assert!(app.plus.is_some() && app.pop == Pop::Context);
        let _ = app.update(Message::QuickSetup);
        assert!(app.plus.is_none());
    }

    fn at_work() -> CoreApp {
        let mut app = connected_for_test();
        let row = |id: u128, title: &str, kind: &str| serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(id),"title":title,"kind":kind,"folder":"C:\\\\work"})).unwrap();
        app.conversations = vec![row(1, "Fix the parser", "core"), row(2, "Holiday ideas", "thread"), row(3, "Old work", "core")];
        app.enter(Space::Core);
        app.selected = Some(Uuid::from_u128(1));
        let (_, handle) = Task::<Message>::none().abortable();
        app.active = Some(Active { epoch: 1, id: None, handle, stopping: false, consumes_draft: true, chat: None });
        app
    }

    fn opened(id: u128, text: &str) -> History {
        serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(id),"title":"Chat","kind":if id == 2 {"thread"} else {"core"},"folder":"C:\\\\work","messages":[
            {"id":Uuid::from_u128(id * 10),"role":"user","status":"complete","content":text}]})).unwrap()
    }

    fn begin(app: &mut CoreApp) {
        let messages = serde_json::from_value(serde_json::json!([{"id":Uuid::from_u128(100),"role":"user","status":"complete","content":"Fix it"},
            {"id":Uuid::from_u128(101),"role":"assistant","status":"running","content":""}])).unwrap();
        let _ = app.stream(Ok(Change::Started { id: Uuid::from_u128(101), messages }));
    }

    fn delta(text: &str) -> Change {
        Change::Delta { id: Uuid::from_u128(101), text: crate::bridge::Delta { answer: text.into(), reasoning: String::new() } }
    }

    #[test]
    fn other_chats_can_be_read_while_a_reply_goes_on() {
        let mut app = at_work();
        assert!(!app.can_browse(), "not before the service knows the chat");
        begin(&mut app);
        assert!(app.can_browse() && !app.settings_editable());
        let _ = app.stream(Ok(delta("One")));
        // The running chat stays as it is when it is chosen again.
        let _ = app.update(Message::Open(Uuid::from_u128(1)));
        assert!(!app.away() && app.transcript.len() == 2);
        let _ = app.update(Message::Opened(Ok(opened(3, "Old question"))));
        assert!(app.away() && app.busy() && app.selected == Some(Uuid::from_u128(3)));
        let _ = app.stream(Ok(delta(" two")));
        assert_eq!(app.transcript.len(), 1);
        assert_eq!(app.transcript[0].turn.content, "Old question");
        // A question from the running reply is announced, and nothing is sent to the wrong chat.
        let ask = serde_json::from_value(serde_json::json!([{"name":"run_command","ok":false,"status":"running","approval":Uuid::nil(),"duration_ms":0,"output":""}])).unwrap();
        let _ = app.stream(Ok(Change::Tools { id: Uuid::from_u128(101), runs: ask }));
        assert!(app.asks() && app.transcript[0].turn.tool_runs.is_empty());
        app.composer = text_editor::Content::with_text("for the old chat");
        let _ = app.update(Message::Send);
        assert!(app.composer.text().contains("for the old chat") && app.notice.is_some());
        let _ = app.update(Message::Escape);
        assert!(app.busy() && !app.stopping());
        // Other space, new chat, and back again.
        let _ = app.update(Message::Core(crate::space::Act::Go(Space::Thread)));
        assert!(!app.in_core() && app.away() && app.transcript.is_empty() && app.selected.is_none());
        let _ = app.update(Message::Create);
        assert!(app.away());
        let _ = app.update(Message::Open(Uuid::from_u128(1)));
        assert!(!app.away() && app.in_core() && app.busy() && app.selected == Some(Uuid::from_u128(1)));
        assert_eq!(app.transcript[1].turn.content, "One two");
        let _ = app.update(Message::Opened(Ok(opened(3, "Old question"))));
        assert!(app.composer.text().contains("for the old chat"), "each chat keeps its draft");
    }

    #[test]
    fn a_reply_that_ends_elsewhere_leaves_the_chat_on_screen_alone() {
        let done: Turn = serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(101),"role":"assistant","status":"complete","content":"Fixed"})).unwrap();
        for ending in 0..2 {
            let mut app = at_work();
            begin(&mut app);
            let _ = app.update(Message::Opened(Ok(opened(3, "Old question"))));
            let _ = app.stream(if ending == 0 { Ok(Change::Finished(Box::new(done.clone()))) } else { Err("The engine stopped".into()) });
            assert!(!app.busy() && !app.away() && app.selected == Some(Uuid::from_u128(3)));
            assert_eq!(app.transcript.len(), 1);
            assert_eq!(app.transcript[0].turn.content, "Old question");
            let note = crate::view::note_line(&app).unwrap();
            assert_eq!(note, if ending == 0 { "The reply in “Fix the parser” is ready." } else { "The reply in “Fix the parser” ended with an error: The engine stopped" });
            // Neither the empty composer nor the chat on screen says anything about it.
            assert!(app.notice.is_none() && app.error.is_none() && !app.busy_here());
        }
        // On screen it ends as before.
        let mut app = at_work();
        begin(&mut app);
        let _ = app.stream(Ok(Change::Finished(Box::new(done))));
        assert_eq!(app.transcript[1].turn.content, "Fixed");
    }

    #[test]
    fn a_stopped_reply_is_not_called_ready() {
        let mut app = at_work();
        app.conversations[0].title = UNNAMED.into();
        begin(&mut app);
        let _ = app.update(Message::Create);
        assert!(app.away() && !app.busy_here() && app.transcript.is_empty() && app.selected.is_none());
        // Without a name of its own the chat goes by its first message. The empty chat on screen is unnamed too.
        assert_eq!(crate::view::note_line(&app).unwrap(), "Core is working in “Fix it”.");
        app.composer = text_editor::Content::with_text("next idea");
        app.active.as_mut().unwrap().stopping = true;
        assert_eq!(crate::view::note_line(&app).unwrap(), "Stopping the reply in “Fix it”…");
        let part: Turn = serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(101),"role":"assistant","status":"cancelled","content":"Half"})).unwrap();
        let _ = app.stream(Ok(Change::Finished(Box::new(part))));
        assert_eq!(crate::view::note_line(&app).unwrap(), "The reply in “Fix it” was stopped.");
        assert!(app.notice.is_none() && app.error.is_none() && app.transcript.is_empty() && app.composer.text().contains("next idea"));
        // The note stays while other chats are read, takes the name the chat gets, and goes once it is opened.
        let _ = app.update(Message::Opened(Ok(opened(3, "Old question"))));
        app.conversations[0].title = "Parser repair".into();
        assert_eq!(crate::view::note_line(&app).unwrap(), "The reply in “Parser repair” was stopped.");
        let _ = app.update(Message::Opened(Ok(opened(1, "Fix it"))));
        assert!(crate::view::note_line(&app).is_none());
        let _ = app.update(Message::Create);
        assert!(app.composer.text().contains("next idea"), "the draft waits in the new chat");
    }

    #[test]
    fn a_reply_that_fails_or_cannot_be_stopped_elsewhere_says_so_with_its_name() {
        for (turn, text) in [
            (serde_json::json!({"id":Uuid::from_u128(101),"role":"assistant","status":"error","error":"Out of memory","content":""}), "The reply in “Fix the parser” ended with an error: Out of memory"),
            (serde_json::json!({"id":Uuid::from_u128(101),"role":"assistant","status":"error","content":""}), "The reply in “Fix the parser” ended with an error."),
        ] {
            let mut app = at_work();
            begin(&mut app);
            let _ = app.update(Message::Create);
            let _ = app.stream(Ok(Change::Finished(Box::new(serde_json::from_value(turn).unwrap()))));
            assert_eq!(crate::view::note_line(&app).unwrap(), text);
            let _ = app.update(Message::DismissEnded);
            assert!(crate::view::note_line(&app).is_none());
        }
        let mut app = at_work();
        begin(&mut app);
        let _ = app.update(Message::Create);
        let _ = app.update(Message::StopResult(1, Err("No answer".into())));
        assert!(app.error.is_none() && crate::view::note_line(&app).unwrap().ends_with("No answer"));
        // In its own chat an ending needs no note.
        let mut app = at_work();
        begin(&mut app);
        assert!(app.busy_here());
        app.abort_stream(None);
        assert!(app.ended.is_none() && app.transcript[1].turn.status == Status::Cancelled);
    }

    /// Two modes, an archive and a project, as in the independent test.
    fn library() -> CoreApp {
        let mut app = connected_for_test();
        let row = |id: u128, title: &str, kind: &str, archived: bool, project: Option<u128>| {
            serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(id),"title":title,"kind":kind,"archived":archived,"project_id":project.map(Uuid::from_u128)})).unwrap()
        };
        app.conversations = vec![
            row(1, "Python Bounded Output Test", "core", false, None), row(2, "Calculating Future Date Within Story", "thread", false, None),
            row(3, "Old dates", "thread", true, None), row(4, "Old probe", "core", true, None), row(5, "Budget", "thread", false, Some(9)),
        ];
        app
    }

    fn look(app: &mut CoreApp, text: &str, hits: &[u128]) -> (String, Vec<u128>, usize) {
        let _ = app.update(Message::FilterHistory(text.into()));
        let found = hits.iter().map(|id| (Uuid::from_u128(*id), crate::domain::SearchHit { snippet: text.into(), messages: vec![Uuid::from_u128(id * 10)] })).collect();
        let _ = app.update(Message::Found(app.query_epoch, Ok(found)));
        (crate::view::found_line(app), app.matches().iter().map(|c| c.id.as_u128()).collect(), app.matches_elsewhere())
    }

    #[test]
    fn a_search_counts_what_it_lists_in_both_modes() {
        for space in [Space::Core, Space::Thread] {
            let mut app = library();
            app.enter(space);
            let _ = app.update(Message::SearchHistory);
            assert_eq!(look(&mut app, "February 15", &[2]), ("1 chat in Thread".into(), vec![2], 0));
            assert_eq!(app.search_result(), Some(Uuid::from_u128(2)));
            assert_eq!(look(&mut app, "ERR-one", &[1]), ("1 chat in Core".into(), vec![1], 0));
            assert_eq!(app.search_result(), Some(Uuid::from_u128(1)));
            // A title counts as much as a message, and the current mode comes first.
            let (line, ids, _) = look(&mut app, "at", &[1, 2]);
            assert_eq!(line, "2 chats: 1 in Thread, 1 in Core");
            assert_eq!(ids, if space == Space::Core { [1, 2] } else { [2, 1] });
            // Nothing here, but something in the archive. The words stay on the way there.
            assert_eq!(look(&mut app, "leap", &[3, 4]), ("No matches in active chats".into(), vec![], 2));
            assert_eq!(app.search_result(), None);
            let _ = app.update(Message::ArchivedList);
            assert_eq!((app.history_query.as_str(), crate::view::found_line(&app).as_str()), ("leap", "2 chats: 1 in Thread, 1 in Core"));
            assert_eq!(look(&mut app, "zzz", &[]), ("No matches in archived chats".into(), vec![], 0));
            // A chat that is only in a project, or that is gone, is neither counted nor promised.
            let _ = app.update(Message::ArchivedList);
            assert_eq!(look(&mut app, "budget", &[77]), ("No matches in active chats".into(), vec![], 0));
        }
    }

    #[test]
    fn a_match_from_the_other_mode_opens_there() {
        let mut app = library();
        app.enter(Space::Core);
        let _ = app.update(Message::SearchHistory);
        look(&mut app, "February 15", &[2]);
        let _ = app.update(Message::Opened(Ok(opened(2, "February 15"))));
        assert!(!app.in_core() && app.selected == Some(Uuid::from_u128(2)));
        let _ = app.update(Message::SearchHistory);
        look(&mut app, "ERR-one", &[1]);
        let _ = app.update(Message::Opened(Ok(opened(1, "ERR-one"))));
        assert!(app.in_core() && app.selected == Some(Uuid::from_u128(1)));
        let _ = app.update(Message::Found(app.query_epoch, Err("offline".into())));
        assert!(app.search_failed && app.error.is_none());
    }

    #[test]
    fn the_build_is_named() {
        let line = crate::update::build();
        assert!(line.starts_with(crate::update::KIND) && line.contains(crate::update::BUILD) && crate::update::BUILD.len() == 10, "{line}");
    }

    #[test]
    fn mono_navigation_and_busy_feedback() {
        let (mut app, _) = CoreApp::boot();
        let _ = app.update(Message::SettingsQuery("microphone".into()));
        let _ = app.update(Message::OpenMatch);
        assert!(
            app.match_open && app.settings_section == "Voice" && app.settings_query == "microphone"
        );
        let _ = app.update(Message::SettingsQuery("telemetry".into()));
        assert!(!app.match_open);
        let _ = app.update(Message::OpenMatch);
        assert_eq!(app.settings_section, "Privacy");
        let _ = app.update(Message::ProjectForm);
        assert!(app.project_form && app.denied.is_empty());
        let _ = app.update(Message::Restrict("mcp"));
        assert_eq!(app.denied, ["mcp"]);
        let _ = app.update(Message::Escape);
        assert!(!app.project_form);
        let (_, handle) = Task::<Message>::none().abortable();
        app.active = Some(Active {
            epoch: 1,
            id: None,
            handle,
            stopping: false,
            consumes_draft: false,
            chat: None,
        });
        let _ = app.update(Message::SearchHistory);
        assert!(app.search_open && app.busy());
        let _ = app.update(Message::Escape);
        app.inspector_open = true;
        app.settings_section = "Models";
        app.effort_menu = Some(0);
        let _ = app.update(Message::Escape);
        assert!(app.inspector_open && app.effort_menu.is_none() && app.effort_focus);
        let _ = app.update(Message::Escape);
        for m in [Message::AttachMenu, Message::Sources] {
            app.notice = None;
            let _ = app.update(m);
            assert!(
                app.notice.is_some()
                    && app.busy()
                    && !app.source_panel
                    && app.plus.is_none()
            );
        }
    }
    #[test]
    fn the_next_message_can_be_written_during_a_reply() {
        let typed = |c| Message::Compose(text_editor::Action::Edit(text_editor::Edit::Insert(c)));
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        let (_, handle) = Task::<Message>::none().abortable();
        app.composer = text_editor::Content::with_text("sent");
        app.active = Some(Active {
            epoch: 1,
            id: None,
            handle,
            stopping: false,
            consumes_draft: true,
            chat: None,
        });
        let _ = app.update(typed('x'));
        assert_eq!(app.composer.text(), "sent", "still being sent");
        let _ = app.stream(Ok(Change::Started {
            id: Uuid::nil(),
            messages: history().messages,
        }));
        assert_eq!(app.composer.text(), "");
        let _ = app.update(typed('h'));
        let _ = app.update(typed('i'));
        let _ = app.update(Message::Send);
        assert_eq!(app.composer.text(), "hi", "Enter waits and keeps the draft");
        assert!(app.busy() && app.notice.is_some());
        app.active = None;
        assert_eq!(app.composer.text(), "hi");
    }

    #[test]
    fn updates_need_consent_and_never_interrupt_work() {
        let (mut app, _) = CoreApp::boot();
        assert_eq!(app.updates(), None, "asked, never assumed");
        let _ = app.update(Message::CheckUpdate);
        assert!(
            matches!(app.update, update::State::Idle),
            "unpacked copies never check"
        );
        app.updatable = true;
        let _ = app.update(Message::CheckUpdate);
        assert!(matches!(app.update, update::State::Checking));
        let offer = update::Offer::sample();
        let _ = app.update(Message::UpdateChecked(Ok(Some(offer.clone()))));
        assert!(matches!(app.update, update::State::Downloading(_)));
        let _ = app.update(Message::UpdateReady(Ok(offer)));
        let _ = app.update(Message::CheckUpdate);
        assert!(
            matches!(app.update, update::State::Ready(_)),
            "a timer keeps the finished download"
        );
        assert!(app.can_restart());
        app.lab.state = "running".into();
        assert!(!app.can_restart());
        let _ = app.update(Message::InstallUpdate);
        assert!(matches!(app.update, update::State::Ready(_)));
        let _ = app.update(Message::UpdateReady(Err("No".into())));
        assert!(matches!(app.update, update::State::Failed(_)));
    }

    #[test]
    fn keyboard_layers_keep_the_draft() {
        let (mut app, _) = CoreApp::boot();
        app.composer = text_editor::Content::with_text("keep me");
        app.inspector_open = true;
        app.settings_section = "Models";
        app.effort_menu = Some(0);
        app.review_key = Some(Uuid::nil());
        let _ = app.update(Message::Escape);
        assert!(app.review_key.is_none() && app.effort_menu.is_some());
        let _ = app.update(Message::Escape);
        assert!(app.inspector_open && app.effort_focus);
        let _ = app.update(Message::Traverse(false));
        assert!(!app.effort_focus);
        assert_eq!(app.composer.text(), "keep me");
    }
    /// A made-up job with every kind of step.
    /// Chats from many days, two projects, an archive and a month of use.
    fn a_full_sidebar(app: &mut CoreApp) {
        let days = crate::day::last_days(200);
        let row = |i: usize, back: usize, title: &str| serde_json::json!({"id":Uuid::from_u128(100 + i as u128),"title":title,"updated_at":format!("{}T12:00:00Z", days[199 - back]),"archived":back > 90});
        let rows: Vec<_> = [
            (0, "RX 9070 XT power limits"), (0, "Names for a study group"), (1, "Sourdough that does not rise"), (4, "Trip plan for Oslo in March"), (5, "Why is the sky dark at night"),
            (12, "Résumé wording"), (20, "Compare two laptops"), (45, "Spanish verbs"), (46, "Fix a leaking tap"), (75, "Birthday ideas"), (76, "Chess openings for beginners"),
            (100, "Old notes about routers"), (120, "Garden layout"), (150, "Which bike to buy, with a long title that has to be cut off somewhere near the end"),
        ]
        .iter()
        .enumerate()
        .map(|(i, (back, title))| row(i, *back, title))
        .collect();
        app.conversations = serde_json::from_value(rows.into()).unwrap();
        app.preferences.pins = HashSet::from([Uuid::from_u128(103)]);
        app.projects = serde_json::from_value(serde_json::json!([{"id":Uuid::from_u128(50),"name":"Study","instructions":""},{"id":Uuid::from_u128(51),"name":"PolyStrata notes","instructions":""}])).unwrap();
        app.usage = Some(Ok([(Some(1), 3, 9_200, 1_900), (Some(7), 41, 512_000, 38_400), (Some(30), 160, 2_310_000, 171_000), (None, 420, 6_900_000, 480_000)]
            .map(|(days, replies, input, output)| crate::domain::UsageWindow { days, replies, measured: replies - 1, input_tokens: Some(input), output_tokens: Some(output) })
            .into()));
        app.daily = days[170..]
            .iter()
            .enumerate()
            .filter(|(i, _)| i % 6 != 2)
            .map(|(i, day)| crate::domain::UsageDay { day: day.clone(), input: (i as u64 * 7919 % 90 + 5) * 1000, output: (i as u64 * 104_729 % 20 + 1) * 900, replies: i as u64 % 9 + 1 })
            .collect();
        let _ = app.update(Message::Menu(9));
        let _ = app.update(Message::Menu(9));
    }

    fn core_scene(app: &mut CoreApp, scene: &str) {
        let folder = "C:\\Users\\Alex\\Projects\\shop-api";
        app.preferences.core_folder = (scene != "core-start").then(|| folder.into());
        app.preferences.core_recent = vec![folder.into(), "C:\\Users\\Alex\\Projects\\website".into()];
        app.enter(Space::Core);
        for model in &mut app.provider.as_mut().unwrap().models {
            model.capabilities.native_tools = true;
        }
        app.conversations = serde_json::from_value(serde_json::json!([
            {"id":Uuid::nil(),"title":"Totals are wrong with a discount","kind":"core","folder":folder,"access":"edit"},
            {"id":Uuid::from_u128(5),"title":"Add a health check","kind":"core","folder":folder},
            {"id":Uuid::from_u128(6),"title":"Fix the menu on phones","kind":"core","folder":"C:\\Users\\Alex\\Projects\\website"},
            {"id":Uuid::from_u128(7),"title":"A Thread chat","kind":"thread"}])).unwrap();
        app.core.folders = scene == "core-folders";
        if matches!(scene, "core-home" | "core-start" | "core-folders") {
            return;
        }
        if scene.starts_with("core-settings") {
            app.inspector_open = true;
            app.inspector_settings = true;
            app.settings_section = "Agents & tools";
            app.panel_motion = Animation::new(true);
        }
        let file = format!("{folder}\\shop\\cart.py");
        let ok = |name: &str, ms: u32, inputs: serde_json::Value, output: serde_json::Value| serde_json::json!({"name":name,"ok":true,"status":"succeeded","duration_ms":ms,"inputs":inputs,"output":output.to_string()});
        let mut runs = vec![
            ok("update_plan", 1, serde_json::json!({}), serde_json::json!({"steps":[
                {"text":"Find where totals are calculated","status":"done"},
                {"text":"Fix the discount","status":if scene.starts_with("core-run") {"doing"} else {"done"}},
                {"text":"Run the tests","status":if scene.starts_with("core-run") {"todo"} else {"done"}}]})),
            ok("search_text", 40, serde_json::json!({"text":"discount","path":folder}), serde_json::json!({"text":"shop/cart.py:12: discount","count":4})),
            ok("read_file", 4, serde_json::json!({"path":file}), serde_json::json!({"path":file,"text":"def total(items):","start":1,"end":60,"total":60})),
            ok("read_file", 4, serde_json::json!({"path":format!("{folder}\\tests\\test_cart.py")}), serde_json::json!({"path":"","text":"","start":1,"end":60,"total":60})),
            serde_json::json!({"name":"run_command","ok":false,"status":"failed","error_code":"unsuccessful_result","duration_ms":2900,"inputs":{"command":"python -m pytest -q","folder":folder},"output":"{\"exit_code\":1,\"output\":\"F..                                      [100%]\\nE   assert 92.0 == 90.0\\n1 failed, 2 passed in 0.31s\",\"errors\":\"cart.py:9: DeprecationWarning: use total()\",\"timed_out\":false}"}),
            ok("edit_file", 6, serde_json::json!({"path":file}), serde_json::json!({"path":file,"added":2,"removed":1,"created":false,"diff":"@@ -10,5 +10,6 @@\n def total(items, discount=0):\n     subtotal = sum(i.price * i.count for i in items)\n-    return subtotal * (1 - discount) + shipping(items)\n+    # Shipping is part of the discount since version 2.\n+    return (subtotal + shipping(items)) * (1 - discount)\n"})),
        ];
        if scene.ends_with("-light") {
            // The same file in two parts, and a script handed over in quotes.
            runs.insert(3, ok("read_file", 4, serde_json::json!({"path":file}), serde_json::json!({"path":file,"text":"","start":61,"end":90,"total":90})));
            runs.push(ok("run_command", 400, serde_json::json!({"command":"@'\nfrom shop.cart import total\nprint(total([], 0.1))\n'@ | python -","folder":folder}), serde_json::json!({"exit_code":0,"output":"0.0"})));
        }
        let mut turn = serde_json::json!({"id":Uuid::from_u128(2),"role":"assistant","status":"running","content":"","reasoning":"x",
            "updates":[{"text":"I’ll look at how totals are calculated first.","tools":1},{"text":"Only orders above 50 € have this problem.","tools":3,"user":scene.starts_with("core-run-said")},{"text":"The discount leaves out shipping. A test shows it, so I’m fixing that line.","tools":5}],
            "metrics":{"core_context_tokens":{"value":11840,"source":"estimate"},"core_context_budget":{"value":22937,"source":"app"},"total_ms":{"value":74000,"source":"app"}}});
        match scene {
            "core-check" => {
                turn["updates"].as_array_mut().unwrap().push(serde_json::json!({"text":"The work is ready. Now a second reading, by someone who only knows your request and the result.","tools":6}));
                turn["work"] = serde_json::json!({"stage":"checking","verification":"own_tests","tests":{"command":"pytest","passed":3,"failed":0,"ok":true}});
            }
            "core-run" | "core-run-said" | "core-run-small" | "core-run-light" | "core-away-light" | "core-away-small" | "away-new" | "away-new-light" | "away-stopped" | "away-stopped-small" => runs.push(serde_json::json!({"name":"run_command","ok":false,"status":"running","duration_ms":0,"inputs":{"command":"python -m pytest -q","folder":folder},"output":"{\"output\":\"collected 3 items\\n..\"}"})),
            "core-ask" => runs.push(serde_json::json!({"name":"run_command","ok":false,"status":"running","approval":Uuid::nil(),"duration_ms":0,"inputs":{"command":"python -m pytest -q","folder":folder,"seconds":120},"output":""})),
            "core-ask-edit" => runs.push(serde_json::json!({"name":"edit_file","ok":false,"status":"running","approval":Uuid::nil(),"duration_ms":0,"inputs":{"path":file,"old":"def shipping(items):\n    return 5","new":"def shipping(items):\n    return 0 if len(items) > 3 else 5","all":false},"output":""})),
            _ => {
                runs.push(ok("run_command", 3100, serde_json::json!({"command":"python -m pytest -q","folder":folder}), serde_json::json!({"exit_code":0,"output":"3 passed in 0.28s","timed_out":false,"files":[
                    {"path":format!("{folder}\\shop\\old_cart.py"),"state":"deleted","added":0,"removed":48,"kept":true},
                    {"path":format!("{folder}\\prices.db"),"state":"changed","added":0,"removed":0,"kept":false}]})));
                runs.push(ok("compact", 5200, serde_json::json!({}), serde_json::json!({"kind":"summarized","before":23100,"after":6400,"notes":"Goal: correct totals"})));
                turn["status"] = "complete".into();
                turn["has_changes"] = true.into();
                turn["work"] = serde_json::json!({"stage":"done","verification":"own_tests","detail":"A second reading raised 1 point","tests":{"command":"pytest","passed":3,"failed":0,"ok":true},
                    "points":["A discount of 100 % makes the total negative."],"limits":[]});
                turn["content"] = "Totals now apply the discount to shipping too, and all 3 tests pass.\n\n## What changed\n\n- `total()` in **shop/cart.py** adds shipping before the discount\n- Orders without a discount cost the same as before\n\n> **Watch out:** Saved invoices keep their old totals.".into();
            }
        }
        turn["tool_runs"] = runs.into();
        if turn["status"] == "running" {
            let (_, handle) = Task::<Message>::none().abortable();
            app.active = Some(Active { epoch: 1, id: Some(Uuid::from_u128(2)), handle, stopping: false, consumes_draft: false, chat: None });
            app.core.since = app.now.checked_sub(Duration::from_secs(41));
        }
        app.apply_history(serde_json::from_value(serde_json::json!({"id":Uuid::nil(),"title":"Totals are wrong with a discount","kind":"core","folder":folder,"access":"edit","messages":[
            {"id":Uuid::from_u128(1),"role":"user","status":"complete","content":"The total is too high when I use a discount code. Find out why and fix it."}, turn]})).unwrap());
        if scene == "core-run-said" {
            app.composer = text_editor::Content::with_text("And keep the old rounding.");
            app.desk_work.programs = serde_json::from_value(serde_json::json!([{"number":1,"command":"python -m uvicorn shop.main:app --port 8010","running":true,"seconds":83,
                "output":"INFO:     Started server process\nINFO:     Uvicorn running on http://127.0.0.1:8010\nINFO:     GET /cart 200 OK"}])).unwrap();
            app.desk_work.open = true;
        }
        if scene.starts_with("core-changes") || scene.starts_with("core-done") {
            let _ = app.work_act(crate::work::Act::Git(Uuid::nil(), Ok(serde_json::from_value(serde_json::json!({"repository":true,"branch":"fix-discount","ahead":2,"branches":["fix-discount","main"],"files":[
                {"path":"shop/cart.py","state":"changed","added":2,"removed":1},{"path":"shop/old_cart.py","state":"deleted","removed":48},
                {"path":"tests/test_cart.py","state":"new","added":31},{"path":".env","state":"new","added":3,"private":true}]})).unwrap())));
            app.desk_work.page = scene.starts_with("core-changes");
            app.desk_work.words = text_editor::Content::with_text("Apply the discount to shipping too");
            let _ = app.work_act(crate::work::Act::Shown(Uuid::nil(), Ok(serde_json::from_value(serde_json::json!({"path":"shop/cart.py",
                "diff":"--- a\n+++ b\n@@ -10,4 +10,5 @@\n def total(items, discount=0):\n-    return subtotal * (1 - discount) + shipping(items)\n+    # Shipping is part of the discount since version 2.\n+    return (subtotal + shipping(items)) * (1 - discount)"})).unwrap())));
        }
        if scene == "core-open-light" {
            app.core.toggled.insert((Uuid::from_u128(2), 7));
        }
        if scene.starts_with("core-open") {
            app.core.opened.insert(Uuid::from_u128(2));
        }
        if scene.starts_with("search-") {
            let row = |id: u128, title: &str, kind: &str, archived: bool| {
                serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(id),"title":title,"kind":kind,"archived":archived})).unwrap()
            };
            app.conversations = vec![
                row(31, "Python bounded output test", "core", false), row(32, "Calculating a future date within a story", "thread", false),
                row(33, "Version comparison probe", "core", false), row(34, "Older probe", "core", true),
            ];
            let _ = app.update(Message::SearchHistory);
            let _ = app.update(Message::FilterHistory("probe".into()));
            let ids: &[u128] = if scene == "search-archive" { &[34] } else { &[31, 32, 33, 34] };
            let hits = ids.iter().map(|id| (Uuid::from_u128(*id), crate::domain::SearchHit { snippet: "…a small probe that prints".into(), messages: vec![Uuid::nil()] })).collect();
            let _ = app.update(Message::Found(app.query_epoch, Ok(hits)));
            if scene == "search-archive" {
                app.history_query = "small".into();
            }
        }
        if scene.starts_with("away-") {
            if let Some(job) = app.active.as_mut() {
                job.chat = Some(Uuid::nil());
            }
            let _ = app.update(Message::Create);
            if scene.starts_with("away-stopped") {
                app.abort_stream(None);
            }
        }
        if scene.starts_with("core-away") {
            if let Some(job) = app.active.as_mut() {
                job.chat = Some(Uuid::nil());
            }
            app.park();
            app.apply_history(serde_json::from_value(serde_json::json!({"id":Uuid::from_u128(5),"title":"Add a health check","kind":"core","folder":folder,"access":"edit","messages":[
                {"id":Uuid::from_u128(11),"role":"user","status":"complete","content":"Add a health check to the service."},
                {"id":Uuid::from_u128(12),"role":"assistant","status":"complete","content":"`GET /health` now answers with the version and how long the service has been running."}]})).unwrap());
        }
    }
    pub(super) fn ready() -> CoreApp {
        let (mut app, _) = CoreApp::boot();
        app.checking = false;
        app.preferences = Preferences::default();
        app.settings = Some(serde_json::from_value(serde_json::json!({"model":"m","temperature":0.7,"top_p":0.95,"max_tokens":2048,"system_prompt":"","reasoning":"default","prompt_policy":"default"})).unwrap());
        app.provider = Some(serde_json::from_value(serde_json::json!({"online":true,"models":[{"id":"m","context":32768,"capabilities":{"top_k":true,"min_p":true,"repetition_penalty":true,"seed":true,"reasoning":["default"],"native_tools":true}}]})).unwrap());
        app
    }
    fn history() -> History {
        serde_json::from_value(serde_json::json!({
            "id":Uuid::nil(),"title":"Test chat","messages":[
                {"id":Uuid::from_u128(1),"role":"user","status":"complete","content":"Question"},
                {"id":Uuid::from_u128(2),"role":"assistant","status":"complete","content":"Answer","reasoning":"internal"}
            ]
        })).unwrap()
    }

    #[test]
    fn the_model_list_leads_to_every_place_with_models() {
        let mut app = ready();
        assert!(app.places().is_empty());
        let mut cloud = crate::cloud::Cloud::default();
        cloud.chatgpt.state = "ready".into();
        app.desk.cloud = Some(cloud);
        let shown = |app: &CoreApp| app.places().iter().map(ToString::to_string).collect::<Vec<_>>();
        assert_eq!(shown(&app), ["ChatGPT plan · online"]);
        app.inference = Some(crate::domain::Endpoint { kind: "chatgpt".into(), base_url: "https://api.openai.com/v1".into() });
        assert_eq!(shown(&app), ["Qwen 4 · on this PC"]);
        // Also when the service does not answer and has no models to show.
        app.provider = None;
        assert!(matches!(app.places().remove(0).message(), Message::UseServer(kind, url) if kind == "polystrata" && url == "http://127.0.0.1:8080/v1"));
        app.desk.cloud.as_mut().unwrap().local = Some(crate::domain::Endpoint { kind: "openai".into(), base_url: "http://127.0.0.1:11434/v1".into() });
        assert_eq!(shown(&app), ["Local models · on this PC"]);
    }

    #[test]
    fn someone_without_a_model_is_shown_the_servers_on_the_pc() {
        let mut app = ready();
        app.engine_state = "external".into();
        assert!(!app.modelless());
        app.provider = Some(serde_json::from_value(serde_json::json!({"online":false,"models":[],"detail":"No."})).unwrap());
        assert!(app.modelless());
        let found: Vec<crate::domain::Found> = serde_json::from_value(serde_json::json!([{"name":"Ollama","kind":"openai","base_url":"http://127.0.0.1:11434/v1","models":5,"tools":3}])).unwrap();
        assert_eq!(found[0].about(), "5 models, 3 can use tools");
        let _ = app.update(Message::ServersFound(found));
        assert_eq!(app.servers.as_ref().map(Vec::len), Some(1));
        app.engine_state = "loading".into();
        assert!(!app.modelless());
    }

    #[test]
    fn reading_sources_preserves_drafts_and_ignores_stale_files() {
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        app.composer = text_editor::Content::with_text("unsent work");
        let epoch = app.source_epoch;
        let files = vec![Source {
            pages: None,
            note: String::new(),
            size: 0,
            id: Uuid::nil(),
            shared: false,
            name: "example.md".into(),
            kind: "file".into(),
            body: "alpha BETA beta".into(),
        }];
        let _ = app.update(Message::SourceSync(epoch, Uuid::nil(), files.clone()));
        let _ = app.update(Message::PreviewSource(Uuid::nil()));
        let _ = app.update(Message::SourceQuery("beta".into()));
        assert_eq!(app.source_matches.len(), 2);
        let _ = app.update(Message::Escape);
        assert!(app.preview_source.is_none());
        assert_eq!(app.composer.text(), "unsent work");
        app.switch_chat(None);
        let _ = app.update(Message::SourceSync(epoch, Uuid::nil(), files));
        assert!(app.sources.is_empty());
    }

    #[test]
    fn document_search_preserves_original_boundaries() {
        let body = format!("{}İstanbul 🌿 café CAFÉ", "a".repeat(3598));
        for (query, expected) in [
            ("İstan", vec!["İstan"]),
            ("i", vec!["İ"]),
            ("café", vec!["café", "CAFÉ"]),
            ("🌿", vec!["🌿"]),
        ] {
            let found = source_matches(&body, query);
            assert_eq!(
                found
                    .into_iter()
                    .map(|(a, b)| &body[a..b])
                    .collect::<Vec<_>>(),
                expected
            );
        }
    }

    #[test]
    fn popups_and_profile_preserve_draft_and_selection() {
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        app.composer = text_editor::Content::with_text("unsent");
        let id = app.selected;
        let _ = app.update(Message::SearchHistory);
        assert!(app.search_open && !app.archived);
        let _ = app.update(Message::ArchivedList);
        assert!(app.archived && app.search_result().is_none());
        let _ = app.update(Message::Escape);
        assert!(!app.search_open && !app.archived);
        let _ = app.update(Message::Anchored(Pop::Attach, iced::Rectangle::default()));
        let _ = app.update(Message::Step(-1));
        assert_eq!(app.menu_index, Some(8));
        let _ = app.update(Message::Step(-1));
        assert_eq!(app.menu_index, Some(6), "the dividing line is passed over");
        let _ = app.update(Message::Escape);
        let _ = app.update(Message::ToggleMore);
        let _ = app.update(Message::Step(-1));
        let _ = app.update(Message::MenuEnter);
        assert!(app.more && app.confirming_delete);
        let _ = app.update(Message::Escape);
        let _ = app.update(Message::Preferences("Personal"));
        assert!(app.inspector_settings && app.inspector_open);
        assert_eq!(app.selected, id);
        assert_eq!(app.composer.text(), "unsent");
    }

    #[test]
    fn stale_search_cannot_repopulate_the_sidebar() {
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        let _ = app.update(Message::FilterHistory("Question".into()));
        let epoch = app.query_epoch;
        let hits = HashMap::from([(
            Uuid::nil(),
            crate::domain::SearchHit {
                snippet: "Question".into(),
                messages: vec![Uuid::from_u128(1)],
            },
        )]);
        let _ = app.update(Message::Found(epoch, Ok(hits.clone())));
        let _ = app.update(Message::MatchAt(0));
        assert_eq!(app.found, Some(0));
        let _ = app.update(Message::FilterHistory("Other".into()));
        let _ = app.update(Message::Found(epoch, Ok(hits)));
        assert!(app.hits.is_empty() && app.found.is_none());
    }

    #[test]
    fn drafts_follow_their_chat() {
        let (mut app, _) = CoreApp::boot();
        app.checking = false;
        app.composer = text_editor::Content::with_text("Give me ideas for ");
        app.composer.perform(text_editor::Action::Move(text_editor::Motion::DocumentEnd));
        let _ = app.update(Message::Compose(text_editor::Action::Edit(
            text_editor::Edit::Insert('X'),
        )));
        assert_eq!(app.composer.text(), "Give me ideas for X");
        app.apply_history(history());
        assert_eq!(app.composer.text(), "");
        app.composer = text_editor::Content::with_text("next question");
        app.verification_tests = text_editor::Content::with_text("assert True");
        app.switch_chat(None);
        assert!(app.has_draft(Uuid::nil()));
        assert_eq!(app.composer.text(), "Give me ideas for X");
        assert_eq!(app.verification_tests.text(), "");
        app.apply_history(history());
        assert_eq!(app.composer.text(), "next question");
        assert_eq!(app.verification_tests.text(), "assert True");
    }

    #[test]
    fn cancel_edit_restores_pending_draft_and_chat_copy_omits_reasoning() {
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        app.composer = text_editor::Content::with_text("pending");
        let _ = app.update(Message::Edit(Uuid::from_u128(1)));
        assert_eq!(app.composer.text(), "Question");
        let _ = app.update(Message::CancelEdit);
        assert_eq!(app.composer.text(), "pending");
        assert_eq!(
            app.chat_markdown(),
            "# Test chat\n\n## You\n\nQuestion\n\n## Core\n\nAnswer\n"
        );
    }

    #[test]
    fn opening_a_new_thread_does_not_duplicate_an_unsent_prompt() {
        let (mut app, _) = CoreApp::boot();
        app.composer = text_editor::Content::with_text("pending");
        let _ = app.stream(Ok(Change::Opened(history())));
        assert_eq!(app.composer.text(), "pending");
        assert!(app.drafts.is_empty());
        app.finish_composing();
        app.switch_chat(None);
        assert_eq!(app.composer.text(), "");
    }

    #[test]
    fn deleting_requires_confirmation_and_escape_cancels_it() {
        let (mut app, _) = CoreApp::boot();
        app.apply_history(history());
        let _ = app.update(Message::ToggleMore);
        let _ = app.update(Message::ConfirmDelete(true));
        assert!(app.confirming_delete);
        let _ = app.update(Message::Escape);
        assert!(!app.confirming_delete && !app.more);
        assert_eq!(app.selected, Some(Uuid::nil()));
    }

    #[test]
    fn title_menus_follow_the_keys_and_close() {
        let mut app = ready();
        let _ = app.update(Message::Menu(0));
        assert_eq!(app.menu, Some(0));
        // Every line does something or is a divider, and none is offered twice.
        for menu in 0..MENUS.len() {
            app.menu = Some(menu);
            let list = app.menu_actions();
            let names: HashSet<_> = list.iter().filter(|e| !e.1.is_empty()).map(|e| e.1.clone()).collect();
            assert_eq!(names.len(), list.iter().filter(|e| !e.1.is_empty()).count());
            assert!(!list.first().unwrap().1.is_empty() && !list.last().unwrap().1.is_empty());
        }
        app.menu = Some(0);
        let _ = app.update(Message::Nudge(-1));
        assert_eq!(app.menu, Some(3));
        let _ = app.update(Message::MenuOver(2));
        assert_eq!(app.menu, Some(2));
        let _ = app.update(Message::Step(1));
        let open = app.sidebar_open();
        let _ = app.update(Message::MenuEnter);
        assert!(app.menu.is_none() && app.sidebar_open() != open);
        let _ = app.update(Message::MenuOver(1));
        assert!(app.menu.is_none(), "the mouse alone opens nothing");
        let _ = app.update(Message::Menu(1));
        let _ = app.update(Message::Escape);
        assert!(app.menu.is_none());
        app.composer = text_editor::Content::with_text("one two");
        let _ = app.update(Message::SelectAll);
        assert_eq!(app.composer.selection().as_deref(), Some("one two"));
        let _ = app.update(Message::CutDraft);
        assert_eq!(app.composer.text().trim(), "");
    }

    #[tokio::test]
    async fn popups_find_the_button_they_belong_to() {
        use iced::advanced::{renderer::Headless, widget::operation::Outcome, widget::Operation};
        use iced_runtime::user_interface::{Cache, UserInterface};
        let mut renderer = <iced::Renderer as Headless>::new(iced::Font::with_name("Segoe UI"), iced::Pixels(16.), Some("tiny-skia")).await.unwrap();
        let mut app = ready();
        app.provider = Some(serde_json::from_value(serde_json::json!({"online":true,"models":[{"id":"local","context":32768,"capabilities":{"top_k":false,"min_p":false,"repetition_penalty":false,"seed":false,"reasoning":["default","high"]}}]})).unwrap());
        app.settings.as_mut().unwrap().model = "local".into();
        app.projects = serde_json::from_value(serde_json::json!([{"id":Uuid::from_u128(50),"name":"Study","instructions":""}])).unwrap();
        for (width, height) in [(1200., 800.), (640., 560.)] {
            (app.width, app.height) = (width, height);
            for (core, pop) in [(false, Pop::Attach), (false, Pop::Project), (false, Pop::Effort), (false, Pop::Context), (true, Pop::Access), (true, Pop::Context)] {
                app.enter(if core { Space::Core } else { Space::Thread });
                app.plus = None;
                let mut find = Anchor(pop, None);
                let mut ui = UserInterface::build(crate::view::render(&app), iced::Size::new(width, height), Cache::default(), &mut renderer);
                ui.operate(&renderer, &mut iced::advanced::widget::operation::black_box(&mut find));
                drop(ui);
                let Outcome::Some(bounds) = find.finish() else { panic!("{pop:?} at {width}") };
                assert!(bounds.x > 0. && bounds.x + bounds.width < width && bounds.y + bounds.height < height && bounds.width < 200., "{pop:?} {bounds:?}");
                let _ = app.update(Message::Anchored(pop, bounds));
                assert_eq!(app.menu_actions().is_empty(), pop == Pop::Context);
                let _ = UserInterface::build(crate::view::render(&app), iced::Size::new(width, height), Cache::default(), &mut renderer);
            }
        }
    }

    #[test]
    fn back_and_forward_retrace_chats_and_settings() {
        let mut app = ready();
        app.conversations = serde_json::from_value(serde_json::json!([
            {"id":Uuid::from_u128(1),"title":"One"},{"id":Uuid::from_u128(2),"title":"Two"},{"id":Uuid::from_u128(3),"title":"Three"}])).unwrap();
        let _ = app.update(Message::Create);
        assert!(!app.can_travel(-1) && !app.can_travel(1));
        for id in 1..=3 {
            let _ = app.update(Message::Opened(Ok(opened(id, "Hello"))));
        }
        let _ = app.update(Message::OpenSettings);
        assert!(app.inspector_open);
        let _ = app.update(Message::Travel(-1));
        assert!(!app.inspector_open && app.selected == Some(Uuid::from_u128(3)));
        let _ = app.update(Message::Travel(1));
        assert!(app.inspector_open && app.inspector_settings);
        let _ = app.update(Message::Travel(-1));
        // A deleted chat is passed over.
        app.forget(Uuid::from_u128(2));
        let _ = app.update(Message::Travel(-1));
        assert_eq!(app.trail[app.trail_at].chat, Some(Uuid::from_u128(1)));
        let _ = app.update(Message::Opened(Ok(opened(1, "Hello"))));
        assert!(app.can_travel(1));
        // A new page ends the way forward.
        let _ = app.update(Message::Create);
        assert!(!app.can_travel(1) && app.can_travel(-1));
    }

    #[test]
    fn archived_chats_are_deleted_after_a_second_click_only() {
        let mut app = ready();
        app.conversations = serde_json::from_value(serde_json::json!([
            {"id":Uuid::from_u128(1),"title":"One","archived":true},{"id":Uuid::from_u128(2),"title":"Two"}])).unwrap();
        app.selected = Some(Uuid::from_u128(2));
        let _ = app.update(Message::Preferences("Archived chats"));
        let _ = app.update(Message::ForgetNow);
        assert!(!app.saving, "nothing was chosen");
        let _ = app.update(Message::Forget(Some(Forget::All)));
        let _ = app.update(Message::Section("Usage"));
        assert!(app.forgetting.is_none(), "leaving the page takes the question back");
        let _ = app.update(Message::Forget(Some(Forget::One(Uuid::from_u128(1)))));
        let _ = app.update(Message::Forgotten(vec![Uuid::from_u128(1)], None));
        assert_eq!(app.conversations.len(), 1);
        assert_eq!(app.selected, Some(Uuid::from_u128(2)), "the open chat stays");
        // One that failed stays, with the reason.
        let _ = app.update(Message::Forgotten(vec![], Some("busy".into())));
        assert!(app.conversations.len() == 1 && app.error.as_deref() == Some("busy"));
    }

    #[test]
    fn command_filter_and_voice_cancellation() {
        let (mut app, _) = CoreApp::boot();
        let _ = app.update(Message::Palette);
        let _ = app.update(Message::Query("your name".into()));
        assert_eq!(app.commands().len(), 1);
        let _ = app.update(Message::Choose(0));
        assert!(app.inspector_open && app.settings_section == "Personal");
    }

    #[test]
    fn dictation_joins_the_draft_and_late_events_do_not() {
        use crate::{assist::Dictation, domain::SpeechEvent};
        let (mut app, _) = CoreApp::boot();
        app.composer = text_editor::Content::with_text("Please");
        app.speech.begin(4);
        for event in [
            SpeechEvent::Listening { device: String::new() },
            SpeechEvent::Partial {
                text: "run the".into(),
                settled: false,
            },
            SpeechEvent::Phrase {
                text: "run the tests".into(),
            },
        ] {
            let _ = app.update(Message::Dictation(Dictation::Event(4, Ok(event))));
        }
        assert_eq!(
            app.composer.text(),
            "Please",
            "nothing changes before the end"
        );
        let last = |text: &str| SpeechEvent::Final {
            text: text.into(),
            changes: vec![("rock m".into(), "ROCm".into())],
            note: String::new(),
        };
        let _ = app.update(Message::Dictation(Dictation::Event(3, Ok(last("old")))));
        assert!(app.listening());
        let _ = app.update(Message::Dictation(Dictation::Event(
            4,
            Ok(last("run the tests on ROCm.")),
        )));
        assert_eq!(app.composer.text(), "Please run the tests on ROCm.");
        assert!(!app.listening() && app.notice.as_deref().unwrap().contains("ROCm"));
        app.speech.begin(5);
        let _ = app.update(Message::Escape);
        assert!(!app.listening());
        let _ = app.update(Message::Dictation(Dictation::Event(5, Ok(last("late")))));
        assert_eq!(app.composer.text(), "Please run the tests on ROCm.");
        app.speech.begin(6);
        for event in [
            SpeechEvent::Phrase {
                text: "And stop.".into(),
            },
            SpeechEvent::Error {
                text: "The microphone stopped.".into(),
            },
        ] {
            let _ = app.update(Message::Dictation(Dictation::Event(6, Ok(event))));
        }
        assert!(app.composer.text().ends_with("ROCm. And stop.") && app.error.is_some());
    }

    #[test]
    fn selecting_a_model_clears_unsupported_controls() {
        let mut settings: Settings = serde_json::from_value(serde_json::json!({
            "model": "qwen4", "temperature": 0.6, "top_p": 0.95, "top_k": 12, "min_p": 0.1,
            "repetition_penalty": 1.1, "seed": 19, "max_tokens": 1200, "context_window": 8192,
            "system_prompt": "Use plain language", "reasoning": "high", "prompt_policy": "efficient"
        }))
        .unwrap();
        let model: Model = serde_json::from_value(serde_json::json!({
            "id": "generic", "context": 4096, "capabilities": {
                "top_k": false, "min_p": false, "repetition_penalty": false, "seed": false, "reasoning": ["default"]
            }
        })).unwrap();
        settings.select_model(&model);
        assert_eq!(settings.model, "generic");
        assert_eq!(settings.reasoning, Effort::Default);
        assert_eq!(settings.context_window, None);
        assert_eq!(settings.top_k, None);
        assert_eq!(settings.seed, None);
        assert_eq!(
            settings.prompt_policy,
            crate::domain::PromptPolicy::Efficient
        );
        assert_eq!(settings.system_prompt, "Use plain language");
    }
}
