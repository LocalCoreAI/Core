use std::borrow::Cow;

use iced::{
    Alignment, Color, Element, Fill, Font, Length, Theme, border,
    keyboard::{Key, key::Named},
    widget::{
        Space, button, column, container, markdown, pick_list, pin, rich_text, row, scrollable,
        text, text_editor, text_input, tooltip,
    },
};

mod answer;
mod assist;
mod controls;
mod core;
mod details;
mod pictures;
mod settings;
use crate::update::State;
pub use controls::show_focused;
use controls::{Choice, Press, Switch, Tone};
pub use settings::matching_sections;

use crate::{
    app::{
        COMPOSER, CoreApp, Message, Presented, SEARCH_HISTORY, SELECT_TEXT, SetupTab, TRANSCRIPT,
    },
    domain::{Metric, Role, Status, ToolMode, Verification},
    sources::site,
};

const CHAT_WIDTH: f32 = 850.;
const INSPECTOR_DOCK_WIDTH: f32 = 1130.0;
const BODY: f32 = 17.;
const LABEL: f32 = 14.;
const GUTTER: u16 = 16;
const RADIUS: f32 = 16.;
const PROMPTS: [[(&str, &str, &str); 4]; 3] = [
    [
        (
            "\u{e8a5}",
            "Write",
            "Help me write a clear, friendly message about ",
        ),
        (
            "\u{e943}",
            "Code",
            "Help me debug this code. Explain the cause and suggest a minimal fix:\n\n",
        ),
        (
            "\u{ea80}",
            "Brainstorm",
            "Give me five different ideas for ",
        ),
        (
            "\u{e8f1}",
            "Summarize",
            "Summarize the key points and action items in this text:\n\n",
        ),
    ],
    [
        ("\u{e787}", "Plan", "Make me a step-by-step plan for "),
        (
            "\u{e9d9}",
            "Analyze",
            "Analyze the patterns and outliers in this data:\n\n",
        ),
        ("\u{e736}", "Calculate", "What is the monthly cost if "),
        (
            "\u{e82d}",
            "Learn",
            "Teach me the basics of this topic, then quiz me one question at a time:\n\n",
        ),
    ],
    [
        (
            "\u{e8ab}",
            "Rewrite",
            "Rewrite the following to sound more natural and concise:\n\n",
        ),
        (
            "\u{e8fd}",
            "Compare",
            "Compare these options and explain the main trade-offs:\n\n",
        ),
        (
            "\u{e946}",
            "Explain",
            "Explain this with a practical example:\n\n",
        ),
        (
            "\u{e890}",
            "Practice",
            "Simulate an interview with one question at a time for the role of ",
        ),
    ],
];

#[derive(Clone, Copy)]
pub struct Skin {
    base: Color,
    panel: Color,
    surface: Color,
    hover: Color,
    line: Color,
    /// The outline of something to type in or pick from. Clear enough to find in the light theme.
    edge: Color,
    ink: Color,
    muted: Color,
    accent: Color,
    accent_ink: Color,
    accent_bg: Color,
    good: Color,
    bad: Color,
}

impl Skin {
    fn new(light: bool) -> Self {
        let rgb = Color::from_rgb8;
        if light {
            return Self {
                base: rgb(247, 247, 245),
                panel: rgb(238, 238, 235),
                surface: Color::WHITE,
                hover: rgb(230, 230, 226),
                line: rgb(188, 188, 182),
                edge: rgb(126, 126, 121),
                ink: rgb(23, 23, 22),
                muted: rgb(68, 68, 65),
                accent: rgb(23, 23, 22),
                accent_ink: Color::WHITE,
                accent_bg: rgb(214, 214, 209),
                good: rgb(18, 95, 52),
                bad: rgb(158, 38, 31),
            };
        }
        Self {
            base: rgb(20, 20, 21),
            panel: rgb(13, 13, 14),
            surface: rgb(33, 33, 35),
            hover: rgb(44, 44, 46),
            line: rgb(60, 60, 63),
            edge: rgb(122, 122, 126),
            ink: rgb(243, 243, 241),
            muted: rgb(178, 178, 174),
            accent: rgb(243, 243, 241),
            accent_ink: rgb(13, 13, 14),
            accent_bg: rgb(62, 62, 65),
            good: rgb(134, 207, 158),
            bad: rgb(245, 152, 144),
        }
    }
}

pub fn theme(light: bool) -> Theme {
    let skin = Skin::new(light);
    Theme::custom(
        if light { "Core Light" } else { "Core Dark" },
        iced::theme::Palette {
            // Iced derives scrollbars from this and exaggerates any tint, so keep it grey.
            background: Color::from_rgb(skin.base.g, skin.base.g, skin.base.g),
            text: skin.ink,
            primary: skin.accent,
            success: skin.good,
            warning: skin.ink,
            danger: skin.bad,
        },
    )
}

#[derive(Clone, Copy)]
enum ButtonLook {
    Quiet,
    Line,
    Selected,
    Primary,
}

fn styled(skin: Skin, look: ButtonLook, state: button::Status) -> button::Style {
    let (mut background, mut foreground, border_color) = match look {
        ButtonLook::Quiet => (None, skin.muted, Color::TRANSPARENT),
        ButtonLook::Line => (Some(skin.hover), skin.ink, Color::TRANSPARENT),
        ButtonLook::Selected => (Some(skin.accent_bg), skin.accent, Color::TRANSPARENT),
        ButtonLook::Primary => (Some(skin.accent), skin.accent_ink, Color::TRANSPARENT),
    };
    if matches!(state, button::Status::Hovered | button::Status::Pressed) {
        match look {
            ButtonLook::Primary => background = Some(skin.accent.scale_alpha(0.86)),
            ButtonLook::Selected => background = Some(skin.hover),
            ButtonLook::Line => background = Some(skin.line),
            _ => {
                background = Some(skin.hover);
                foreground = skin.ink;
            }
        }
    }
    if state == button::Status::Disabled {
        foreground = skin.muted;
        background = if matches!(look, ButtonLook::Primary) {
            Some(skin.surface)
        } else {
            background.map(|value| value.scale_alpha(0.55))
        };
    }
    button::Style {
        background: background.map(Into::into),
        text_color: foreground,
        border: border::rounded(if matches!(look, ButtonLook::Primary) {
            14
        } else {
            10
        })
        .width(1)
        .color(border_color),
        ..button::Style::default()
    }
}

fn input<'a>(skin: Skin, placeholder: &str, value: &str) -> iced::widget::TextInput<'a, Message> {
    text_input(placeholder, value)
        .padding([7, 10])
        .style(move |theme, status| text_input::Style {
            value: skin.ink,
            placeholder: skin.muted,
            background: skin.surface.into(),
            selection: skin.ink.scale_alpha(0.22),
            border: border::rounded(8).width(1.).color(
                if matches!(status, text_input::Status::Focused { .. }) {
                    skin.accent
                } else {
                    skin.edge
                },
            ),
            ..text_input::default(theme, status)
        })
}

fn action<'a>(
    label: impl Into<Cow<'a, str>>,
    message: Option<Message>,
    skin: Skin,
    look: ButtonLook,
) -> iced::widget::Button<'a, Message> {
    let label: Cow<'a, str> = label.into();
    button(
        text(label)
            .size(LABEL)
            .line_height(iced::widget::text::LineHeight::Absolute(iced::Pixels(19.))),
    )
    .padding([7, 11])
    .on_press_maybe(message)
    .style(move |_, state| styled(skin, look, state))
}

fn panel(skin: Skin, color: Color, radius: f32) -> container::Style {
    container::Style {
        background: Some(color.into()),
        border: border::rounded(radius)
            .width(1)
            .color(skin.line.scale_alpha(0.7)),
        ..container::Style::default()
    }
}

fn subtitle<'a>(label: impl Into<Cow<'a, str>>, skin: Skin) -> iced::widget::Text<'a> {
    let label: Cow<'a, str> = label.into();
    text(label).size(LABEL).color(skin.muted)
}

fn semibold() -> Font {
    Font {
        weight: iced::font::Weight::Semibold,
        ..if cfg!(windows) {
            Font::with_name("Segoe UI")
        } else {
            Font::DEFAULT
        }
    }
}

fn icon<'a>(code: &'static str, size: f32) -> iced::widget::Text<'a> {
    text(code)
        .font(Font::with_name("Segoe Fluent Icons"))
        .size(size)
        .line_height(iced::widget::text::LineHeight::Relative(1.0))
}

fn hint<'a>(widget: impl Into<Element<'a, Message>>, label: &'a str) -> Element<'a, Message> {
    tooltip(
        widget,
        text(label).size(13).color(Color::WHITE),
        tooltip::Position::Bottom,
    )
    .delay(std::time::Duration::from_millis(400))
    .gap(5)
    .padding(7)
    .snap_within_viewport(true)
    .style(|_| container::Style {
        background: Some(Color::BLACK.into()),
        border: border::rounded(7),
        ..Default::default()
    })
    .into()
}

fn control(
    code: &'static str,
    label: &'static str,
    msg: Option<Message>,
    skin: Skin,
) -> Element<'static, Message> {
    hint(
        button(container(icon(code, 16.0)).center_x(33).center_y(33))
            .padding(0)
            .on_press_maybe(msg)
            .style(move |_, state| button::Style {
                border: border::rounded(17),
                ..styled(skin, ButtonLook::Quiet, state)
            }),
        label,
    )
}

fn flat(color: Color, radius: f32) -> container::Style {
    container::Style {
        background: Some(color.into()),
        border: border::rounded(radius),
        ..Default::default()
    }
}

fn rise(app: &CoreApp) -> f32 {
    if app.reduced() {
        0.0
    } else {
        app.entrance.interpolate(12.0, 0.0, app.now)
    }
}

fn dots(app: &CoreApp, skin: Skin) -> Element<'static, Message> {
    let mut parts = row![].spacing(4).align_y(Alignment::Center);
    for i in 0..3 {
        let phase = if app.reduced() {
            1.0
        } else {
            0.62 + 0.38 * (app.pulse - i as f32 * 0.95).sin()
        };
        parts = parts.push(
            container(Space::new().width(6).height(6))
                .style(move |_| flat(skin.ink.scale_alpha(phase), 3.0)),
        );
    }
    parts.into()
}

fn divider(skin: Skin) -> Element<'static, Message> {
    container(Space::new().height(1))
        .width(Fill)
        .style(move |_| container::Style {
            background: Some(skin.line.scale_alpha(0.7).into()),
            ..Default::default()
        })
        .into()
}

pub fn render(app: &CoreApp) -> Element<'_, Message> {
    let mut body = popups(app, Skin::new(app.light()), workspace_view(app));
    if let Some(q) = &app.palette {
        let skin = Skin::new(app.light());
        let items = app.commands();
        let n = items.len();
        let count = ((app.height - 260.) / 42.).clamp(4., 9.) as usize;
        let start = app.command_index.saturating_sub(count - 1);
        let mut menu = column![
            row![
                action(
                    "Chats",
                    Some(Message::SearchHistory),
                    skin,
                    ButtonLook::Quiet
                ),
                input(skin, "Find a command…", q)
                    .on_input(Message::Query)
                    .on_submit(Message::Choose(app.command_index))
                    .id("command")
                    .padding(12),
                control("", "Close", Some(Message::Palette), skin)
            ]
            .spacing(10)
            .align_y(Alignment::Center),
            divider(skin)
        ]
        .spacing(3);
        for (i, (name, _)) in items.into_iter().enumerate().skip(start).take(count) {
            menu = menu.push(
                action(
                    name,
                    Some(Message::Choose(i)),
                    skin,
                    if i == app.command_index {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                )
                .width(Fill)
                .padding([8, 12]),
            );
        }
        menu = menu.push(subtitle(
            if n == 0 {
                "No matching commands".into()
            } else {
                format!(
                    "{} of {n}     ↑ ↓  Navigate       Enter  Select       Esc  Close",
                    app.command_index + 1
                )
            },
            skin,
        ));
        let overlay = container(
            container(menu)
                .padding(16)
                .max_width(560)
                .style(move |_| panel(skin, skin.surface, RADIUS)),
        )
        .padding(20)
        .center(Fill)
        .style(|_| flat(Color::BLACK.scale_alpha(0.53), 0.));
        body = iced::widget::stack![body, iced::widget::opaque(overlay)].into();
    }
    let skin = Skin::new(app.light());
    if let Some(key) = app.review_key
        && let Some(answer) = app.transcript.last().map(|t| &t.turn)
        && let Some(run) = answer.tool_runs.iter().find(|r| r.approval == Some(key))
    {
        body = container(
            column![
                row![
                    text("Review operation")
                        .size(26)
                        .font(semibold())
                        .width(Fill),
                    action(
                        "Back",
                        Some(Message::ReviewPayload(None)),
                        skin,
                        ButtonLook::Quiet
                    )
                ]
                .align_y(Alignment::Center),
                text(run.display_name.as_deref().unwrap_or(&run.name)).font(semibold()),
                subtitle(approval_scope(app, run), skin),
                scrollable(
                    container(
                        text(
                            run.inputs
                                .as_ref()
                                .map(|v| format!(
                                    "{}\n\nRequest and execution context\n{}",
                                    tool_fields(v),
                                    serde_json::to_string_pretty(v).unwrap_or_default()
                                ))
                                .unwrap_or_default()
                        )
                        .font(iced::Font::MONOSPACE)
                        .size(15)
                        .wrapping(text::Wrapping::WordOrGlyph)
                    )
                    .padding(16)
                    .width(Fill)
                    .style(move |_| flat(skin.surface, 14.))
                )
                .height(Fill),
                row![
                    action(
                        "Deny",
                        Some(Message::Approve(answer.id, key, false)),
                        skin,
                        ButtonLook::Line
                    ),
                    action(
                        "Allow once",
                        Some(Message::Approve(answer.id, key, true)),
                        skin,
                        ButtonLook::Primary
                    )
                ]
                .spacing(12)
            ]
            .spacing(15)
            .max_width(1040),
        )
        .center_x(Fill)
        .height(Fill)
        .padding(24)
        .into();
    }
    if !app.chrome {
        return body;
    }
    let chrome_button = |symbol, label, action| {
        hint(
            button(
                container(icon(symbol, 12.))
                    .center_x(crate::chrome::BUTTON)
                    .center_y(crate::chrome::HEIGHT),
            )
            .padding(0)
            .on_press(action)
            .style(move |_, state| styled(skin, ButtonLook::Quiet, state)),
            label,
        )
    };
    let bar = row![
        Space::new().width(17),
        core_mark(skin, 0.56, 1.),
        Space::new().width(9),
        text("Core").font(semibold()).size(16).color(skin.ink),
        Space::new().width(14),
        subtitle(
            if app.lab_open {
                "Performance lab"
            } else if app.task_open {
                "Local tasks"
            } else if app.selected.is_some() {
                app.title()
            } else {
                if app.network_live == "offline" {
                    "Offline"
                } else {
                    if app.in_core() { "Core" } else { "Thread" }
                }
            },
            skin
        )
        .wrapping(text::Wrapping::None)
        .width(Fill),
        chrome_button("\u{e921}", "Minimize", Message::Minimize),
        chrome_button(
            if app.maximized {
                "\u{e923}"
            } else {
                "\u{e922}"
            },
            "Maximize or restore",
            Message::Maximize
        ),
        chrome_button("\u{e8bb}", "Close", Message::Quit)
    ]
    .height(crate::chrome::HEIGHT)
    .align_y(Alignment::Center);
    column![container(bar).style(move |_| flat(skin.panel, 0.0)), body]
        .width(Fill)
        .height(Fill)
        .into()
}

fn workspace_view(app: &CoreApp) -> Element<'_, Message> {
    let skin = Skin::new(app.light());
    if app.project_form {
        return project_editor(app, skin);
    }
    if let Some(doc) = app
        .sources
        .iter()
        .find(|s| Some(s.id) == app.preview_source)
    {
        return source_reader(app, doc, skin);
    }
    if app.source_panel {
        return source_manager(app, skin);
    }
    if let Some((run, data)) = &app.workspace {
        return task_workspace(app, *run, data, skin);
    }
    if app.task_open {
        return tasks_view(app, skin);
    }
    if app.lab_open {
        return lab_view(app, skin);
    }
    if app.inspector_open && app.inspector_settings {
        return settings::page(app, skin);
    }
    if app.width < 740.0 && app.sidebar_open() {
        return container(sidebar(app, skin))
            .width(Fill)
            .height(Fill)
            .style(move |_| flat(skin.panel, 0.0))
            .into();
    }
    let side_size = app.sidebar_size();
    let width = if app.reduced() {
        if app.sidebar_open() { side_size } else { 0.0 }
    } else {
        app.sidebar_motion.interpolate(0.0, side_size, app.now)
    };
    // Keep the widget tree stable while sliding so editor selection and focus survive.
    let side = pin(sidebar(app, skin)).width(width).x(width - side_size);
    let resize = iced::widget::mouse_area(
        container(Space::new().height(Fill))
            .width(if width > 0. { 6. } else { 0. })
            .style(move |_| {
                flat(
                    if app.resizing_side {
                        skin.accent
                    } else {
                        skin.panel
                    },
                    0.,
                )
            }),
    )
    .interaction(iced::mouse::Interaction::ResizingHorizontally)
    .on_press(Message::DragSide);
    let mut layout = row![side, resize, main_pane(app, skin)]
        .width(Fill)
        .height(Fill);
    if app.inspector_open && app.width >= INSPECTOR_DOCK_WIDTH {
        layout = layout.push(inspector(app, skin));
    }
    container(layout)
        .width(Fill)
        .height(Fill)
        .style(move |_| container::Style {
            text_color: Some(skin.ink),
            ..flat(skin.base, 0.0)
        })
        .into()
}

fn project_editor(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let editing = app.editing_project.is_some();
    let editable = app.settings_editable();
    let mut fields=column![
        subtitle("Project name",skin),
        input(skin,"Name",&app.project_name).id("project-name").on_input(Message::ProjectName).on_submit(Message::SaveProject),
        subtitle("Instructions for every chat in this project (optional)",skin),
text_editor(&app.instructions).placeholder("Add conventions, constraints or goals…").height(105).padding(12).on_action(Message::Instructions).style(move |_,status|text_editor::Style{background:skin.surface.into(),border:border::rounded(10).width(1).color(if matches!(status,text_editor::Status::Focused{..}){skin.accent}else{skin.edge}),placeholder:skin.muted,value:skin.ink,selection:skin.accent_bg}),
        divider(skin),text("Project access").font(semibold()),
subtitle("Inherit follows global permissions, including any approval prompts. It grants nothing new. Block always denies access here. Alt+1–6 toggles each row.",skin)
    ].spacing(10).padding(iced::Padding::ZERO.right(16));
    for k in crate::app::PROJECT_ACCESS {
        let blocked = app.denied.iter().any(|x| x == k);
        fields = fields.push(
            row![
                text(project_permission(k)).width(Fill),
                subtitle(
                    if blocked {
                        "Denied here"
                    } else if k == "documents" {
                        "Source controls"
                    } else if app
                        .settings
                        .as_ref()
                        .is_some_and(|s| s.tool_permissions.iter().any(|x| x == k))
                    {
                        "Global access"
                    } else {
                        "No global grant"
                    },
                    skin
                ),
                Space::new().width(12),
                action(
                    if blocked { "Blocked" } else { "Inherit" },
                    editable.then_some(Message::Restrict(k)),
                    skin,
                    if blocked {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Line
                    }
                )
                .width(135)
            ]
            .align_y(Alignment::Center),
        );
    }
    container(
        column![
            text(if editing {
                "Edit project"
            } else {
                "New project"
            })
            .font(semibold())
            .size(24),
            scrollable(fields).width(Fill).height(Fill),
            app.error.as_ref().map(|e| text(e).size(14).color(skin.bad)),
            row![
                Space::new().width(Fill),
                action("Cancel", Some(Message::Escape), skin, ButtonLook::Quiet),
                action(
                    if editing {
                        "Save changes"
                    } else {
                        "Create project"
                    },
                    (editable && !app.project_name.trim().is_empty())
                        .then_some(Message::SaveProject),
                    skin,
                    ButtonLook::Primary
                )
            ]
            .spacing(8)
            .padding(iced::Padding::ZERO.right(16))
            .align_y(Alignment::Center)
        ]
        .spacing(12)
        .max_width(640)
        .height(Fill),
    )
    .center_x(Fill)
    .height(Fill)
    .padding(20)
    .style(move |_| flat(skin.base, 0.))
    .into()
}
fn project_permission(k: &str) -> &str {
    match k {
        "documents" => "Sources",
        "sandbox_python" => "Python",
        "specialist" => "Specialist",
        "mcp" => "MCP",
        "web_search" => "Search",
        "web_read" => "Read pages",
        _ => k,
    }
}

fn space_chats(space: crate::domain::Space) -> &'static str {
    match space {
        crate::domain::Space::Thread => "Thread chats",
        crate::domain::Space::Core => "Core chats",
    }
}

fn chats(count: usize) -> String {
    format!("{count} {}", if count == 1 { "chat" } else { "chats" })
}

/// What a search found, in numbers that agree with the list below it.
fn search_line(app: &CoreApp, found: &[&crate::domain::Conversation]) -> String {
    let place = if app.archived { "archived chats" } else { "active chats" };
    let core = found.iter().filter(|c| c.kind == crate::domain::Space::Core).count();
    let more = if found.iter().filter(|c| app.hits.contains_key(&c.id)).count() >= 100 { "+" } else { "" };
    match (found.len(), core) {
        (0, _) => format!("No matches in {place}"),
        (n, 0) => format!("{}{more} in Thread", chats(n)),
        (n, core) if n == core => format!("{}{more} in Core", chats(n)),
        (n, core) => format!("{}{more}: {} in Thread, {core} in Core", chats(n), n - core),
    }
}

fn search_summary<'a>(app: &'a CoreApp, found: &[&crate::domain::Conversation], skin: Skin) -> Element<'a, Message> {
    let other = app.matches_elsewhere();
    let short = app.history_query.trim().chars().count() < 2;
    container(
        column![
            subtitle(if app.searching { "Searching messages…".to_owned() } else { search_line(app, found) }, skin),
            (app.search_failed && !app.searching).then(|| subtitle("Messages could not be searched. Only titles are compared.", skin)),
            short.then(|| subtitle("Titles only. Type two characters to search messages too.", skin)),
            (other > 0 && !app.searching).then(|| action(
                if app.archived { format!("Show {} not in the archive", chats(other)) } else { format!("Show {} in the archive", chats(other)) },
                Some(Message::ArchivedList),
                skin,
                ButtonLook::Line
            )),
        ]
        .spacing(6),
    )
    .padding([4, 12])
    .into()
}

fn history_list(app: &CoreApp, skin: Skin, dialog: bool) -> iced::widget::Column<'_, Message> {
    let mut history = column![].spacing(1).width(Fill);
    let query = if dialog {
        app.history_query.trim().to_lowercase()
    } else {
        String::new()
    };
    let looking = !query.is_empty();
    let found = if looking { app.matches() } else { vec![] };
    if looking {
        history = history.push(search_summary(app, &found, skin));
    }
    let first = if dialog {
        app.search_result()
    } else {
        app.selected
    };
    let mut any = false;
    let today = crate::day::today();
    // Core lists chats by folder, because that is where the work is.
    let mut folders: Vec<&str> = Vec::new();
    for chat in app.conversations.iter().filter(|c| app.in_core() && app.listed(c)) {
        let folder = chat.folder.as_deref().unwrap_or_default();
        if !folders.contains(&folder) {
            folders.push(folder);
        }
    }
    for pinned in [true, false] {
        let mut group = String::new();
        // A search shows exactly what it counted.
        let mut rows: Vec<_> = if looking {
            if pinned { vec![] } else { found.clone() }
        } else {
            app.conversations
                .iter()
                .filter(|c| c.archived == (dialog && app.archived) && app.listed(c) && app.is_favorite(c.id) == pinned)
                .collect()
        };
        if app.in_core() && !pinned && !looking {
            rows.sort_by_key(|c| folders.iter().position(|f| *f == c.folder.as_deref().unwrap_or_default()));
        }
        for item in rows {
            let date = if looking {
                space_chats(item.kind).to_owned()
            } else if pinned {
                "Pinned".into()
            } else if app.in_core() {
                item.folder.as_deref().map_or("No folder", core::folder_name).to_owned()
            } else {
                crate::day::heading(&item.updated_at, today).unwrap_or_else(|| "Recents".into())
            };
            if date != group {
                history = history.push(
                    container(
                        text(date.clone())
                            .size(13)
                            .font(semibold())
                            .color(skin.muted),
                    )
                    .padding([11, 12]),
                );
                group = date;
                any = true;
            }
            let selected = first == Some(item.id);
            let hit = if dialog { app.hits.get(&item.id) } else { None };
            let chat_button = button(column![
                container(
                    text(if app.working_chat() == Some(item.id) {
                        Cow::Owned(format!("{} · {}", if app.asks() { "Waiting" } else { "Working" }, ellipsize(&item.title, 16)))
                    } else if app.has_draft(item.id) {
                        Cow::Owned(format!("Draft · {}", ellipsize(&item.title, 18)))
                    } else {
                        ellipsize(&item.title, if dialog { 62 } else { 25 })
                    })
                    .wrapping(text::Wrapping::None)
                    .size(15.5),
                )
                .width(Fill)
                .height(23)
                .clip(true),
                hit.map(|h| container(
                    text(ellipsize(&h.snippet, 28))
                        .size(13)
                        .color(skin.muted)
                        .wrapping(text::Wrapping::None)
                )
                .height(19)
                .width(Fill)
                .clip(true))
            ])
            .width(Fill)
            .padding([9, 12])
            .on_press_maybe(app.can_browse().then_some(Message::Open(item.id)))
            .style(move |_, status| button::Style {
                text_color: skin.ink,
                ..styled(
                    skin,
                    if selected {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                    status,
                )
            });
            history = history.push(hint(chat_button, item.title.as_str()));
        }
    }
    if !any && !looking {
        history = history.push(
            container(subtitle(
                if app.checking {
                    "Loading chats…"
                } else {
                    if app.connected() {
                        if dialog && app.archived {
                            "No archived chats"
                        } else if app.in_core() {
                            "No Core chats yet"
                        } else {
                            "No chats yet"
                        }
                    } else {
                        "History temporarily unavailable"
                    }
                },
                skin,
            ))
            .padding(12),
        );
    }

    history
}

fn nav<'a>(
    skin: Skin,
    glyph: &'static str,
    name: impl Into<Cow<'a, str>>,
    shortcut: &'static str,
    msg: Option<Message>,
    selected: bool,
) -> Element<'a, Message> {
    let title: Cow<'a, str> = name.into();
    button(
        row![
            icon(glyph, 17.),
            text(title).size(15).width(Fill),
            text(shortcut).size(13)
        ]
        .align_y(Alignment::Center)
        .spacing(12),
    )
    .width(Fill)
    .padding([9, 12])
    .on_press_maybe(msg)
    .style(move |_, s| {
        let mut style = styled(
            skin,
            if selected {
                ButtonLook::Selected
            } else {
                ButtonLook::Quiet
            },
            s,
        );
        if s != button::Status::Disabled {
            style.text_color = skin.ink;
        }
        style.border = border::rounded(11);
        style
    })
    .into()
}

fn menu_items(app: &CoreApp, skin: Skin) -> iced::widget::Column<'static, Message> {
    let actions = app.menu_actions();
    let mut items = column![].spacing(3);
    for (index, (glyph, title, shortcut, msg)) in actions.iter().enumerate() {
        if index + 1 == actions.len() || (app.plus.is_some() && index == 2) {
            items = items.push(divider(skin));
        }
        items = items.push(nav(
            skin,
            glyph,
            *title,
            shortcut,
            msg.clone(),
            app.menu_index == Some(index),
        ));
    }
    items
}

fn popups<'a>(app: &'a CoreApp, skin: Skin, body: Element<'a, Message>) -> Element<'a, Message> {
    let menu: Element<Message> = if app.dropping {
        pictures::drop_target(skin)
    } else if let Some(viewer) = pictures::viewer(app, skin) {
        viewer
    } else if !app.source_list.is_empty() {
        pictures::source_list(app, skin)
    } else if app.search_open {
        // A search covers both modes. Without one this is the list of the current mode.
        let scope = match &app.project {
            Some(p) => format!("Chats in {}", ellipsize(&p.name, 30)),
            None if app.history_query.trim().is_empty() => space_chats(app.core.space).to_owned(),
            None if app.projects.is_empty() => "Thread and Core chats".to_owned(),
            None => "Thread and Core chats outside projects".to_owned(),
        };
        let heading = if app.archived {
            "Archived chats"
        } else {
            "Search chats"
        };
        let dialog = container(
            column![
                row![
                    text(heading).size(22).font(semibold()).width(Fill),
                    action("Commands", Some(Message::Palette), skin, ButtonLook::Quiet),
                    control("", "Close search · Esc", Some(Message::ClosePopup), skin)
                ]
                .align_y(Alignment::Center),
                row![
                    subtitle(scope, skin).width(Fill),
                    action(
                        if app.archived {
                            "Active chats"
                        } else {
                            "Archived chats"
                        },
                        Some(Message::ArchivedList),
                        skin,
                        ButtonLook::Line
                    )
                ]
                .align_y(Alignment::Center),
                input(skin, "Search titles and messages…", &app.history_query)
                    .id(SEARCH_HISTORY)
                    .padding(13)
                    .on_input(Message::FilterHistory)
                    .on_submit_maybe(app.search_result().map(Message::Open)),
                scrollable(history_list(app, skin, true)).height(Fill),
            ]
            .spacing(10),
        )
        .max_width(580)
        .height((app.height - 110.).clamp(300., 540.))
        .padding(20)
        .style(move |_| panel(skin, skin.base, 24.));
        container(iced::widget::opaque(dialog))
            .padding(18)
            .center(Fill)
            .into()
    } else if let Some(rect) = app.plus {
        let scope = app.project.as_ref().map_or_else(
            || "Personal chat".to_owned(),
            |p| format!("Project · {}", ellipsize(&p.name, 22)),
        );
        let items = menu_items(app, skin).push(container(subtitle(scope, skin)).padding([2, 12]));
        let x = rect.x.clamp(8., (app.width - 272.).max(8.));
        let y = (rect.y
            - if app.chrome {
                crate::chrome::HEIGHT
            } else {
                0.
            }
            - 254.)
            .max(6.);
        pin(iced::widget::opaque(
            container(items)
                .padding(8)
                .width(260)
                .style(move |_| panel(skin, skin.surface, 20.)),
        ))
        .x(x)
        .y(y)
        .width(Fill)
        .height(Fill)
        .into()
    } else if app.more && app.selected.is_some() {
        let items = if app.confirming_delete {
            column![
                text("Permanently delete this chat?")
                    .size(16)
                    .font(semibold()),
                subtitle("This also removes the chat’s saved messages.", skin),
                row![
                    action("Cancel", Some(Message::ToggleMore), skin, ButtonLook::Line),
                    action("Delete", Some(Message::Delete), skin, ButtonLook::Primary)
                ]
                .spacing(10)
            ]
            .spacing(14)
            .padding(10)
        } else {
            menu_items(app, skin)
        };
        container(iced::widget::opaque(
            container(items)
                .padding(9)
                .width(252)
                .style(move |_| panel(skin, skin.surface, 20.)),
        ))
        .align_right(Fill)
        .padding(iced::Padding {
            top: 51.,
            right: 76.,
            ..iced::Padding::ZERO
        })
        .into()
    } else {
        // Retain child zero across menu transitions so Iced preserves scroll and editor state.
        return iced::widget::stack![body].into();
    };
    let alpha = if app.viewing.is_some() && !app.dropping {
        0.86
    } else if app.search_open || app.dropping {
        0.6
    } else if !app.source_list.is_empty() {
        0.35
    } else {
        0.08
    };
    let dismiss = iced::widget::mouse_area(
        container(Space::new())
            .width(Fill)
            .height(Fill)
            .style(move |_| flat(Color::BLACK.scale_alpha(alpha), 0.)),
    )
    .on_press(Message::ClosePopup);
    iced::widget::stack![body, iced::widget::opaque(dismiss), menu].into()
}
/// What a reply in another chat came to.
fn ended_line(app: &CoreApp, ended: &crate::app::Ended) -> String {
    use crate::app::Ending;
    let title = app.ended_title(ended);
    let title = ellipsize(&title, 30);
    match &ended.how {
        Ending::Done => format!("The reply in “{title}” is ready."),
        Ending::Stopped => format!("The reply in “{title}” was stopped."),
        Ending::Failed(error) if error.trim().is_empty() => format!("The reply in “{title}” ended with an error."),
        Ending::Failed(error) => format!("The reply in “{title}” ended with an error: {}", ellipsize(error.trim(), 120)),
    }
}

/// What is running, where, and the way to it.
fn working_line(app: &CoreApp) -> String {
    let title = app.chat_title(app.working_chat());
    let title = ellipsize(&title, 30);
    if app.stopping() && app.away() {
        format!("Stopping the reply in “{title}”…")
    } else if app.stopping() {
        "Stopping…".to_owned()
    } else if app.asks() && app.away() {
        format!("“{title}” waits for your answer.")
    } else if app.asks() {
        "Core waits for your answer.".to_owned()
    } else if app.away() {
        format!("Core is working in “{title}”.")
    } else {
        "Core is working. You can read other chats meanwhile. New messages wait until it is done.".to_owned()
    }
}

/// The note about a reply that runs, or that ended out of sight.
fn working_note(app: &CoreApp, skin: Skin) -> Option<Element<'_, Message>> {
    let go = |chat: Option<uuid::Uuid>| action("Go there", chat.filter(|_| app.can_browse()).map(Message::Open), skin, ButtonLook::Primary);
    let (line, buttons) = if app.busy() {
        (
            working_line(app),
            row![
                app.away().then(|| go(app.working_chat())),
                (!app.stopping()).then(|| action("Stop", Some(Message::Stop), skin, ButtonLook::Line)),
            ],
        )
    } else {
        let ended = app.ended.as_ref()?;
        (ended_line(app, ended), row![go(ended.chat), action("Close", Some(Message::DismissEnded), skin, ButtonLook::Line)])
    };
    Some(
        container(column![text(line).size(14).color(skin.ink).width(Fill), buttons.spacing(8)].spacing(8))
            .padding([10, 12])
            .width(Fill)
            .style(move |_| flat(skin.accent_bg, 12.))
            .into(),
    )
}
fn sidebar(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let available = app.connected() && !app.busy() && !app.switching();
    let history = history_list(app, skin, false);
    let top = row![
        container(
            Choice::track(
                crate::domain::Space::ALL
                    .iter()
                    .map(|space| {
                        let (code, about) = match space {
                            crate::domain::Space::Thread => ("\u{e8bd}", "Talk, ask and search the web  ·  Ctrl+1"),
                            crate::domain::Space::Core => ("\u{e756}", "Work on files and run commands  ·  Ctrl+2"),
                        };
                        hint(
                            row![icon(code, 14.), text(space.to_string()).size(14.5)]
                                .spacing(8)
                                .align_y(Alignment::Center),
                            about,
                        )
                    })
                    .collect(),
                Some(app.in_core().into()),
                skin,
                app.reduced(),
            )
            .height(34.)
            .on_pick(app.can_browse(), |i| {
                Message::Core(crate::space::Act::Go(crate::domain::Space::ALL[i]))
            })
        )
        .width(Fill),
        control(
            "\u{e700}",
            "Close sidebar  ·  Ctrl+B",
            Some(Message::ToggleSidebar),
            skin
        ),
    ]
    .align_y(Alignment::Center);

    let mut projects = column![].spacing(2);
    if app.projects_open {
        projects = projects.push(nav(
            skin,
            "",
            "Personal chats",
            "",
            available.then_some(Message::PickProject(None)),
            app.project.is_none(),
        ));
        for p in &app.projects {
            projects = projects.push(nav(
                skin,
                "",
                ellipsize(&p.name, 21),
                "",
                available.then(|| Message::PickProject(Some(p.clone()))),
                Some(p) == app.project.as_ref(),
            ));
        }
        projects = projects.push(nav(
            skin,
            "",
            "New project",
            "",
            available.then_some(Message::ProjectForm),
            false,
        ));
        if app.project.is_some() {
            projects = projects.push(nav(
                skin,
                "",
                "Edit instructions",
                "",
                available.then_some(Message::EditProject),
                false,
            ));
        }
        projects = projects.push(nav(
            skin,
            "",
            "Sources & memory",
            "",
            available.then_some(Message::Sources),
            false,
        ));
    }
    let links = column![
        nav(
            skin,
            "",
            "New chat",
            "Ctrl+N",
            app.can_browse().then_some(Message::Create),
            false
        ),
        nav(
            skin,
            "",
            "Search chats",
            "Ctrl+F",
            Some(Message::SearchHistory),
            false
        ),
        nav(
            skin,
            "",
            "Commands",
            "Ctrl+K",
            Some(Message::Palette),
            false
        ),
    ]
    .spacing(3);
    let thread = column![
        container(subtitle("Workspace", skin).font(semibold())).padding([8, 12]),
        nav(
            skin,
            "",
            "Local tasks",
            "",
            (available || app.busy()).then_some(Message::Tasks("open", None)),
            false
        ),
        nav(
            skin,
            "",
            "Performance lab",
            "",
            available.then_some(Message::Lab("open")),
            false
        ),
        divider(skin),
        nav(
            skin,
            "",
            app.project
                .as_ref()
                .map_or(Cow::Borrowed("Projects"), |p| ellipsize(&p.name, 20)),
            if app.projects_open { "−" } else { "+" },
            Some(Message::ProjectsMenu),
            app.projects_open
        ),
        projects,
    ]
    .spacing(3);
    let links = links
        .push((!app.in_core()).then_some(thread))
        .push(Space::new().height(5))
        .push(history);
    container(
        column![
            top,
            // Said here, next to the entries that cannot be used, and for as long as that is so.
            working_note(app, skin),
            scrollable(links)
                .height(Fill)
                .direction(scrollable::Direction::Vertical(
                    scrollable::Scrollbar::new()
                        .width(4)
                        .scroller_width(4)
                        .spacing(3)
                )),
            divider(skin),
            nav(
                skin,
                "",
                "Archived chats",
                "",
                available.then_some(Message::ArchivedList),
                false
            ),
            button(
                row![
                    container(icon("\u{e77b}", 15.))
                        .center_x(30)
                        .center_y(30)
                        .style(move |_| flat(skin.hover, 15.)),
                    text(if app.name().trim().is_empty() {
                        "Local profile"
                    } else {
                        app.name()
                    })
                    .size(15)
                    .width(Fill),
                    icon("\u{e713}", 16.)
                ]
                .spacing(12)
                .align_y(Alignment::Center)
            )
            .padding([11, 12])
            .width(Fill)
            .on_press(Message::ProfilePage)
            .style(move |_, s| styled(skin, ButtonLook::Quiet, s))
        ]
        .spacing(5),
    )
    .height(Fill)
    .width(if app.width < 740.0 {
        Fill
    } else {
        Length::Fixed(app.sidebar_size())
    })
    .padding([GUTTER, 12])
    .style(move |_| flat(skin.panel, 0.0))
    .into()
}

fn tasks_view(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let ready = !app.task_wait;
    let valid = app.task_delay <= 43200;
    let mut list=column![
        row![text("Local tasks").size(26).font(semibold()).width(Fill),action("Back to chat",Some(Message::Tasks("close",None)),skin,ButtonLook::Quiet)],
app.busy().then(||text("Chat is active. Return to chat for approvals or to stop the reply.").color(skin.accent)),
container(column![
            text("Schedule a request").font(semibold()).size(19),
            subtitle("One local run · 2 minute limit · no tools, memory or chat history",skin),
            input(skin,"What should Core do?",&app.task_input).on_input(Message::TaskInput).padding(13),
            row![text("Delay").size(15),input(skin,"0",&app.delay_text).width(82).on_input(Message::DelayText),
            subtitle("minutes",skin),pick_list([0,1,5,15,30,60,180,720,1440],None::<u32>,Message::TaskDelay).placeholder("Presets").style(field_style).menu_style(menu_surface),
            text("Output limit").size(15),pick_list([128,256,512,1024,2048],Some(app.task_budget),Message::TaskBudget).style(field_style).menu_style(menu_surface),subtitle("tokens",skin)].spacing(10).align_y(Alignment::Center).wrap(),
            text(if !valid{"Enter a whole number from 0 to 43,200 minutes."}else if app.task_delay==0{"Runs as soon as Core is available."}else{"Delay starts when you queue or resume. Maximum 30 days."}).size(14).color(if valid{skin.muted}else{skin.bad}),
            row![action(if app.task_edit.is_some(){"Save and queue"}else{"Queue task"},(valid&&ready&&!app.task_input.trim().is_empty()).then_some(Message::Tasks(if app.task_edit.is_some(){"edit"}else{"create"},app.task_edit)),skin,ButtonLook::Primary),
        app.task_edit.map(|_|action("Discard edit",Some(Message::Tasks("load",None)),skin,ButtonLook::Quiet))].align_y(Alignment::Center).spacing(10).wrap(),
        ].spacing(14)).padding(22).width(Fill).style(move |_|flat(skin.surface,22.)),
        subtitle("Keep Core open. Chat has priority. Overdue at startup or over a minute late means missed. Paused, stopped and missed tasks wait for you to choose Run again. This starts a fresh attempt.",skin),
        app.error.as_ref().map(|e|text(e).color(skin.bad)),divider(skin),
        row![text("Activity").size(18).width(Fill),action("Refresh",ready.then_some(Message::Tasks("refresh",None)),skin,ButtonLook::Quiet)]
    ].spacing(18).width(Fill).max_width(1120);
    if app.task_rows.is_empty() {
        list = list.push(subtitle(
            if app.task_wait {
                "Loading tasks…"
            } else {
                "No local tasks scheduled."
            },
            skin,
        ));
    }
    let now = std::time::SystemTime::now()
        .duration_since(std::time::UNIX_EPOCH)
        .unwrap_or_default()
        .as_secs_f64();
    for row in &app.task_rows {
        let active = matches!(row.state.as_str(), "queued" | "running");
        let status = if row.state == "queued" {
            format!(
                "Queued  ·  Next run {}  ·  {} min remaining",
                row.due_local.as_deref().unwrap_or("pending"),
                ((row.due - now).max(0.) / 60.).ceil()
            )
        } else {
            row.state.clone()
        };
        let cmd = |label: &'static str, op: &'static str| {
            action(
                label,
                ready.then_some(Message::Tasks(op, Some(row.id))),
                skin,
                ButtonLook::Line,
            )
        };
        list = list.push(
            column![
                subtitle(
                    format!(
                        "{} · {} attempts · {} tokens max",
                        status, row.attempts, row.budget
                    ),
                    skin
                ),
                text(&row.prompt)
                    .size(16)
                    .wrapping(text::Wrapping::WordOrGlyph),
                (!row.result.is_empty()).then(|| text(&row.result)
                    .size(15)
                    .wrapping(text::Wrapping::WordOrGlyph)),
                row![
                    active.then(|| cmd("Pause", "pause")),
                    active.then(|| cmd("Cancel", "cancel")),
                    (!active).then(|| cmd("Run again", "resume")),
                    (row.state != "running").then(|| cmd("Edit", "load")),
                    if app.task_delete == Some(row.id) {
                        cmd("Confirm delete", "delete")
                    } else {
                        cmd("Delete", "confirm")
                    }
                ]
                .spacing(7)
                .wrap(),
                divider(skin)
            ]
            .spacing(9),
        );
    }
    scrollable(container(list).padding(28).center_x(Fill))
        .height(Fill)
        .into()
}

fn lab_view(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let active = app.lab.state == "running";
    let ready = !active && !app.lab_wait;
    let mut content=column![
        row![text("Performance lab").size(26).font(semibold()).width(Fill),action(if app.inspector_open{"Back to settings"}else{"Back to chat"},Some(Message::Lab("close")),skin,ButtonLook::Quiet)],
        subtitle("Temporary conversations · results stay in local history. Compare trials with the same model and limits.",skin),
container(column![text("Choose a workload").font(semibold()).size(17),subtitle("Provider measures a direct model call. Direct adds chat handling. Agent requires two tool calls. Retrieval checks a key buried in context.",skin),subtitle("Time includes the full trial. Decode speed measures generated tokens per second. Evidence shows the stored response and available checks.",skin)].spacing(6)).padding(15).width(Fill).style(move |_|flat(skin.surface,14.)),
        row![text("Trials").size(14),pick_list([1,2,3,5,10],Some(app.repeats),Message::Repeats).style(field_style).menu_style(menu_surface),
             text("Retrieval target (tokens)").size(14),pick_list([1024,4096,8192,16384,24576,32768,49152,65536,98304,131072,196608,262144],Some(app.lab_tokens),Message::LabTokens).style(field_style).menu_style(menu_surface)
        ].spacing(9).align_y(Alignment::Center).wrap(),
        row![
            action("Provider",ready.then_some(Message::Lab("provider")),skin,ButtonLook::Line),
            action("Direct",ready.then_some(Message::Lab("direct")),skin,ButtonLook::Line),
            action("Agent",ready.then_some(Message::Lab("agent")),skin,ButtonLook::Line),
            action("Needle",ready.then_some(Message::Lab("needle")),skin,ButtonLook::Line),
            action("Two-turn records",ready.then_some(Message::Lab("records")),skin,ButtonLook::Line),
            action("Sweep to target",ready.then_some(Message::Lab("sweep")),skin,ButtonLook::Line),
            action("Stock vs Core",ready.then_some(Message::Lab("confirm")),skin,ButtonLook::Line),
            action("Compare effort",ready.then_some(Message::Lab("effort")),skin,ButtonLook::Line),
            active.then(||action("Stop",Some(Message::Lab("stop")),skin,ButtonLook::Primary))
        ].spacing(8).wrap(),
        app.challenge_confirm.then(||column![
            text(format!("Run {} trials on the current model?",app.repeats as usize*12)).size(17),
            subtitle("This comparison executes model-generated Python inside the isolated worker. It also checks math, exact formatting, retrieval and tool use. Code and results stay on this device. Each trial can take up to four minutes. Stop at any time.",skin),
            row![action("Cancel",Some(Message::Lab("dismiss")),skin,ButtonLook::Quiet),action("Allow Python for this suite",ready.then_some(Message::Lab("challenge")),skin,ButtonLook::Primary)].spacing(8).wrap()
        ].spacing(7)),
        row![input(skin, "Custom prompt",&app.lab_input).on_input(Message::LabInput),
        input(skin, "Exact expected answer",&app.lab_answer).on_input(Message::LabAnswer),
        action("Run custom",ready.then_some(Message::Lab("custom")),skin,ButtonLook::Line)].spacing(8),
        (!app.lab.progress.is_empty()||active).then(||subtitle(format!("{}  {}",app.lab.state,app.lab.progress),skin)),
        app.error.as_ref().map(|e|text(e).color(skin.bad)),
        divider(skin),
        row![text("Local history").size(19).width(Fill),
        action("Export JSON, CSV and Markdown", (ready&&!app.lab.rows.is_empty()).then_some(Message::Lab("export")),skin,ButtonLook::Line)],
        subtitle("Local exports include inputs and answers. Synthetic metrics are saved separately. Nothing is uploaded.",skin),
        (!app.export_path.is_empty()).then(||subtitle(&app.export_path[..],skin)),
        (!app.payload.is_empty()).then(||action(if app.preview_open{"Hide synthetic.json"}else{"Preview synthetic.json"},Some(Message::Lab("preview")),skin,ButtonLook::Line)),
        app.preview_open.then(||column![
            subtitle("Exact contents of the last local metrics export. Sharing is manual. An external recipient could see your IP address. Keep local.json private.",skin),
            scrollable(text(&app.payload).font(iced::Font::MONOSPACE).size(14)).height(225)
        ].spacing(8))
    ].spacing(16).width(Fill).max_width(1120);
    let max = app
        .lab
        .rows
        .iter()
        .map(|r| r.elapsed_ms)
        .fold(1.0, f64::max);
    let value = |n: Option<f64>| n.map_or_else(|| "—".to_string(), |x| format!("{x:.0}"));

    let mut filters = row![].spacing(6);
    for f in ["All", "Passed", "Failed", "Selected", "Summary"] {
        filters = filters.push(action(
            f,
            Some(Message::LabFilter(f)),
            skin,
            if app.lab_filter == f {
                ButtonLook::Selected
            } else {
                ButtonLook::Quiet
            },
        ));
    }
    content = content.push(filters.wrap());
    if app.lab_filter == "Summary" {
        if app.lab.comparisons.is_empty() {
            content = content.push(subtitle("No configuration summaries yet.", skin));
        }
        for group in &app.lab.comparisons {
            let wall = &group["elapsed_ms"];
            content = content.push(
                container(
                    column![
                        text(format!(
                            "{} · {} · {}",
                            group["suite"].as_str().unwrap_or("—"),
                            group["reasoning"].as_str().unwrap_or("—"),
                            group["target"]
                                .as_u64()
                                .map_or_else(|| "Short prompt".into(), |n| format!("{n} target"))
                        ))
                        .font(semibold()),
                        subtitle(
                            format!(
                                "{}/{} passed · median {} ms · range {}–{} ms",
                                group["successes"],
                                group["attempts"],
                                value(wall["median"].as_f64()),
                                value(wall["minimum"].as_f64()),
                                value(wall["maximum"].as_f64())
                            ),
                            skin
                        )
                    ]
                    .spacing(6),
                )
                .width(Fill)
                .padding(14)
                .style(move |_| flat(skin.surface, 16.)),
            );
        }
        return scrollable(container(content).padding(28).center_x(Fill))
            .height(Fill)
            .into();
    }
    if !app.lab.comparisons.is_empty() {
        content = content.push(subtitle(
            format!(
                "{} configuration groups · Select two runs to compare timings and settings.",
                app.lab.comparisons.len()
            ),
            skin,
        ));
    }
    let mut compare = row![].spacing(10);
    for key in &app.compare {
        if let Some(r) = app.lab.rows.iter().find(|r| &r.id == key) {
            compare = compare.push(
                container(
                    column![
                        text(format!(
                            "{} · {}",
                            r.suite,
                            if r.success { "Passed" } else { "Failed" }
                        ))
                        .font(semibold()),
                        subtitle(
                            format!(
                                "{} · {} · target {}",
                                r.model,
                                r.reasoning.as_deref().unwrap_or("—"),
                                r.target.map_or_else(|| "—".into(), |n| n.to_string())
                            ),
                            skin
                        ),
                        text(format!(
                            "{:.2} s  ·  {} tok/s",
                            r.elapsed_ms / 1000.,
                            value(r.decode_tokens_per_second)
                        ))
                        .size(18),
                        subtitle(
                            format!(
                                "{} ms to answer · {} in / {} out",
                                value(r.first_answer_ms),
                                value(r.input_tokens),
                                value(r.output_tokens)
                            ),
                            skin
                        ),
                        action(
                            "Remove",
                            Some(Message::Compare(key.clone())),
                            skin,
                            ButtonLook::Quiet
                        )
                    ]
                    .spacing(6),
                )
                .width(Fill)
                .padding(14)
                .style(move |_| flat(skin.surface, 18.)),
            );
        }
    }
    if !app.compare.is_empty() {
        content = content.push(compare);
    }
    let mut count = 0;
    for r in &app.lab.rows {
        let selected = app.compare.contains(&r.id);
        if !match app.lab_filter {
            "Passed" => r.success,
            "Failed" => !r.success,
            "Selected" => selected,
            _ => true,
        } {
            continue;
        }
        count += 1;
        let date = r
            .created
            .as_deref()
            .and_then(|v| v.get(..19))
            .map(|s| format!("{} UTC", s.replace('T', " ")))
            .unwrap_or_else(|| "Time unavailable".into());
        content = content.push(
            container(
                column![
                    row![
                        text(&r.suite).font(semibold()).size(17),
                        text(if r.success { "Passed" } else { "Failed" })
                            .color(if r.success { skin.good } else { skin.bad })
                            .size(15),
                        subtitle(date, skin).width(Fill),
                        action(
                            if app.trial_detail.as_ref().is_some_and(|(k, _)| k == &r.id) {
                                "Hide"
                            } else {
                                "Evidence"
                            },
                            Some(Message::TrialDetail(r.id.clone())),
                            skin,
                            ButtonLook::Quiet
                        ),
                        action(
                            if selected { "Selected ✓" } else { "Compare" },
                            Some(Message::Compare(r.id.clone())),
                            skin,
                            if selected {
                                ButtonLook::Selected
                            } else {
                                ButtonLook::Line
                            }
                        )
                    ]
                    .spacing(10)
                    .align_y(Alignment::Center),
                    app.trial_detail
                        .as_ref()
                        .filter(|(k, _)| k == &r.id)
                        .map(|(_, s)| container(
                            text(s.as_str())
                                .font(iced::Font::MONOSPACE)
                                .size(14)
                                .wrapping(text::Wrapping::WordOrGlyph)
                        )
                        .padding(14)
                        .width(Fill)
                        .style(move |_| flat(skin.panel, 12.))),
                    (!r.success).then(|| text(
                        r.failure
                            .as_deref()
                            .unwrap_or("No failure detail was recorded.")
                    )
                    .size(15)
                    .color(skin.bad)),
                    subtitle(
                        format!(
                            "{} · {} effort · {} rounds · capacity {} · target {}",
                            r.model,
                            r.reasoning.as_deref().unwrap_or("—"),
                            r.rounds.map_or_else(|| "—".into(), |n| n.to_string()),
                            r.capacity.map_or_else(|| "—".into(), |n| n.to_string()),
                            r.target.map_or_else(|| "—".into(), |n| n.to_string())
                        ),
                        skin
                    ),
                    text(format!(
                        "{:.2} s    ·    {} ms to answer    ·    {} tok/s    ·    {} in / {} out",
                        r.elapsed_ms / 1000.,
                        value(r.first_answer_ms),
                        value(r.decode_tokens_per_second),
                        value(r.input_tokens),
                        value(r.output_tokens)
                    ))
                    .size(15),
                    meter((r.elapsed_ms / max) as f32, skin.muted, skin)
                ]
                .spacing(9),
            )
            .width(Fill)
            .padding(16)
            .style(move |_| panel(skin, skin.surface, 18.)),
        );
    }
    if count == 0 {
        content = content.push(subtitle(
            if app.lab_wait {
                "Loading history…"
            } else {
                if app.lab.rows.is_empty() {
                    "No saved trials. Run a check above to start a history."
                } else {
                    "No matching trials. Choose All to see the full history."
                }
            },
            skin,
        ));
    }
    scrollable(container(content).padding(28).center_x(Fill))
        .height(Fill)
        .into()
}

fn main_pane(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let controls_enabled = app.settings_editable();
    let mut header = row![].align_y(Alignment::Center).spacing(4);
    if !app.sidebar_open() {
        header = header
            .push(control(
                "\u{e700}",
                "Open sidebar  ·  Ctrl+B",
                Some(Message::ToggleSidebar),
                skin,
            ))
            .push(control(
                "\u{e70f}",
                "New chat  ·  Ctrl+N",
                controls_enabled.then_some(Message::Create),
                skin,
            ));
    }
    if let Some(title) = &app.rename {
        header = header
            .push(
                input(skin, "Conversation name", title)
                    .id("rename-chat")
                    .on_input(Message::RenameInput)
                    .on_submit(Message::SaveTitle)
                    .width(Fill)
                    .size(14),
            )
            .push(action(
                "Save",
                Some(Message::SaveTitle),
                skin,
                ButtonLook::Line,
            ))
            .push(action(
                "Cancel",
                Some(Message::CancelRename),
                skin,
                ButtonLook::Quiet,
            ));
    } else {
        let model = app.model().map(|m| {
            if m.id.to_lowercase().starts_with("qwen4-35b") {
                m.context.map_or_else(
                    || "Qwen 4".to_owned(),
                    |n| format!("Qwen 4 · {}", crate::domain::EngineContext(n).short()),
                )
            } else {
                ellipsize(&m.id, 20).into_owned()
            }
        });
        let ready = !app.checking
            && !matches!(app.engine_state.as_str(), "loading" | "restarting")
            && app.provider.as_ref().is_some_and(|p| p.online)
            && app.model().is_some();
        let mut name = row![icon("\u{e950}", 16.).color(if ready { skin.ink } else { skin.muted })]
            .spacing(8)
            .align_y(Alignment::Center);
        if app.width >= 740.0 {
            name = name.push(
                text(model.unwrap_or_else(|| "Choose model".into()))
                    .size(16)
                    .font(semibold())
                    .color(skin.ink),
            );
        }
        name = name.push(icon("\u{e70d}", 10.0).color(skin.muted));
        header = header
            .push(
                tooltip(
                    button(name)
                        .padding([6, 9])
                        .on_press(Message::Preferences("Models"))
                        .style(move |_, status| button::Style {
                            text_color: skin.ink,
                            ..styled(skin, ButtonLook::Quiet, status)
                        }),
                    column![
                        text(if ready {
                            "Model ready"
                        } else if app.checking {
                            "Checking connection…"
                        } else {
                            "Model not ready"
                        })
                        .font(semibold())
                        .size(14),
                        subtitle(
                            app.inference.as_ref().map_or_else(
                                || "Connection details unavailable".to_owned(),
                                |e| format!("{} · {}", e.kind, e.base_url)
                            ),
                            skin
                        ),
                        subtitle(
                            app.model().map_or("Choose a model", |m| m.id.as_str()),
                            skin
                        ),
                        subtitle("Click to open Models", skin)
                    ]
                    .spacing(5),
                    tooltip::Position::Bottom,
                )
                .padding(14)
                .gap(6)
                .snap_within_viewport(true)
                .style(move |_| panel(skin, skin.surface, 14.)),
            )
            .push((app.width > 930.).then(|| {
                subtitle(
                    if app.checking {
                        "Connecting…"
                    } else if matches!(app.engine_state.as_str(), "loading" | "restarting") {
                        "Loading model…"
                    } else if app.provider.as_ref().is_some_and(|p| p.online)
                        && app.model().is_some()
                    {
                        "Ready"
                    } else {
                        "Model unavailable"
                    },
                    skin,
                )
            }))
            .push(Space::new().width(Fill));
        if app.inspector_open {
            header = header.push(control(
                "\u{e711}",
                "Close panel  ·  Esc",
                Some(Message::ToggleInspector),
                skin,
            ));
        } else {
            if app.selected.is_some() {
                header = header.push(control(
                    "\u{e712}",
                    "Chat options · Arrow keys and Enter",
                    controls_enabled.then_some(Message::ToggleMore),
                    skin,
                ));
            }
            header = header
                .push(control(
                    "\u{e756}",
                    "Commands · Ctrl+K",
                    Some(Message::Palette),
                    skin,
                ))
                .push(control(
                    "\u{e713}",
                    "Settings  ·  Ctrl+,",
                    Some(Message::OpenSettings),
                    skin,
                ));
        }
    }
    let mut body = column![container(header).width(Fill).padding([11, 15])]
        .width(Fill)
        .height(Fill);
    if app.import.is_some() {
        body = body.push(
            row![
                text("Import this file as an untrusted personal chat?").width(Fill),
                action(
                    "Cancel",
                    Some(Message::Import(false)),
                    skin,
                    ButtonLook::Quiet
                ),
                action(
                    "Import",
                    controls_enabled.then_some(Message::Import(true)),
                    skin,
                    ButtonLook::Line
                )
            ]
            .padding(12)
            .spacing(8),
        );
    }
    if !app.transfer_path.is_empty() {
        body = body.push(
            row![
                text(format!("Saved to {}", app.transfer_path))
                    .size(13)
                    .width(Fill)
                    .wrapping(text::Wrapping::WordOrGlyph),
                action(
                    "Dismiss",
                    Some(Message::HideTransfer),
                    skin,
                    ButtonLook::Quiet
                )
            ]
            .padding(10),
        );
    }
    if let Some(endpoint) = &app.endpoint_edit {
        body = body.push(container(endpoint_form(app, skin, endpoint)).padding(12));
    }
    let issue = app
        .error
        .as_deref()
        .or_else(|| app.provider.as_ref()?.detail.as_deref());
    if let Some(issue) = issue {
        let inactive = std::env::var("CORE_MANAGED").as_deref() == Ok("0")
            && app.error.is_none()
            && app.provider.as_ref().is_some_and(|p| !p.online);
        let issue = if inactive {
            "Model startup is off. You can browse chats, manage files and edit drafts."
        } else {
            issue
        };
        let mut controls = row![
            text(issue)
                .size(14)
                .color(if inactive { skin.muted } else { skin.bad })
                .width(Fill)
        ]
        .spacing(7)
        .align_y(Alignment::Center);
        if app.error.is_some() {
            controls = controls.push(action(
                "Dismiss",
                Some(Message::Dismiss),
                skin,
                ButtonLook::Quiet,
            ));
        }
        if !app.connected()
            || (app.provider.as_ref().is_some_and(|p| !p.online)
                && !matches!(app.engine_state.as_str(), "loading" | "restarting"))
        {
            controls = controls.push(action(
                "Reconnect",
                controls_enabled.then_some(Message::Reconnect),
                skin,
                ButtonLook::Line,
            ));
        }
        body = body.push(
            container(
                container(controls)
                    .width(Fill)
                    .padding([7, 10])
                    .style(move |_| panel(skin, skin.surface, 8.0)),
            )
            .padding([9, 16])
            .width(Fill),
        );
    }
    if let Some(banner) = update_banner(app, skin) {
        body = body.push(banner);
    }
    if let Some(id) = app.selected
        && app.conversations.iter().any(|c| c.id == id && c.archived)
    {
        body = body.push(
            container(
                row![
                    text("Archived chat").font(semibold()).width(Fill),
                    action(
                        "Unarchive",
                        controls_enabled.then_some(Message::Archive(id, false)),
                        skin,
                        ButtonLook::Primary
                    )
                ]
                .align_y(Alignment::Center),
            )
            .padding([10, 20])
            .style(move |_| flat(skin.accent_bg, 0.)),
        );
    }
    if app.inspector_open && app.width < INSPECTOR_DOCK_WIDTH {
        body.push(inspector(app, skin)).into()
    } else if app.transcript.is_empty() {
        body.push(welcome(app, skin)).into()
    } else {
        body.push(transcript(app, skin))
            .push(composer(app, skin, true))
            .into()
    }
}

/// Asks once on Home, then only speaks up when a verified update is waiting.
fn update_banner(app: &CoreApp, skin: Skin) -> Option<Element<'_, Message>> {
    let (label, no, yes) = if !app.updatable || app.update_later {
        return None;
    } else if let State::Ready(offer) = &app.update {
        (
            format!("Core {} is ready to install.", offer.version),
            action("Later", Some(Message::UpdateLater), skin, ButtonLook::Quiet),
            action(
                "Restart and update",
                app.can_restart().then_some(Message::InstallUpdate),
                skin,
                ButtonLook::Line,
            ),
        )
    } else if app.updates().is_none() && app.transcript.is_empty() {
        (
            "Let Core check GitHub for updates and download them?".into(),
            action("No", Some(Message::Updates(false)), skin, ButtonLook::Quiet),
            action(
                "Turn on",
                Some(Message::Updates(true)),
                skin,
                ButtonLook::Line,
            ),
        )
    } else {
        return None;
    };
    Some(
        container(
            container(
                row![text(label).size(14).width(Fill), no, yes]
                    .spacing(7)
                    .align_y(Alignment::Center),
            )
            .width(Fill)
            .padding([7, 10])
            .style(move |_| panel(skin, skin.surface, 8.0)),
        )
        .padding([9, 16])
        .width(Fill)
        .into(),
    )
}

fn core_mark(skin: Skin, scale: f32, progress: f32) -> Element<'static, Message> {
    let mut bars = row![].spacing(scale * 3.).align_y(Alignment::Center);
    for (i, h) in [10., 21., 30., 18., 11.].into_iter().enumerate() {
        let reveal = (progress * 1.6 - i as f32 * 0.15).clamp(0., 1.);
        let h = 5. + (h - 5.) * (1. - (1. - reveal).powi(3));
        let tint = skin.accent.scale_alpha([0.62, 0.86, 1., 0.86, 0.62][i]);
        bars = bars.push(
            container(Space::new().width(4. * scale).height(h * scale))
                .style(move |_| flat(tint, 3. * scale)),
        );
    }
    bars.into()
}

fn welcome(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let has_file = app.include_sources && app.sources.iter().any(|d| d.kind == "file");
    let intro = text(if app.busy_here() {
        "Preparing your request…".to_string()
    } else if has_file {
        "What would you like to find?".to_owned()
    } else if app.neutral() {
        "How can I help?".to_owned()
    } else if let Some(project) = &app.project {
        format!("Working in {}", project.name)
    } else if !app.name().trim().is_empty() {
        let greeting = match std::env::var("CORE_HOUR")
            .ok()
            .and_then(|h| h.parse::<u8>().ok())
        {
            Some(5..=11) => "Good morning",
            Some(12..=17) => "Good afternoon",
            Some(_) => "Good evening",
            None => "Hello",
        };
        format!("{greeting}, {}", ellipsize(app.name().trim(), 24))
    } else {
        match std::env::var("CORE_HOUR")
            .ok()
            .and_then(|s| s.parse::<u8>().ok())
        {
            Some(5..=11) => "What’s on your mind this morning?",
            Some(12..=17) => "What are we working on?",
            Some(_) => "What’s on your mind tonight?",
            None => "How can I help?",
        }
        .to_string()
    })
    .size(if app.width < 740.0 { 26 } else { 34 })
    .font(semibold())
    .width(Fill)
    .align_x(Alignment::Center);
    let mut suggestions = row![].spacing(8).align_y(Alignment::Center);
    let prompts = if has_file && app.suggestions == 0 {
        [
            (
                "\u{e8a5}",
                "Summarize",
                "Summarize the attached files and cite the relevant sections.",
            ),
            (
                "\u{e721}",
                "Find",
                "Find supporting evidence in the attached files for ",
            ),
            (
                "\u{e73e}",
                "Actions",
                "List open actions, owners and deadlines from the attached files. Flag missing details.",
            ),
            (
                "\u{e8fd}",
                "Compare",
                "Compare the attached files and highlight differences in ",
            ),
        ]
    } else {
        PROMPTS[app.suggestions]
    };
    for (symbol, label, prompt) in prompts {
        suggestions = suggestions.push(
            button(
                row![
                    icon(symbol, 16.0).color(skin.muted),
                    text(label).size(14).color(skin.ink)
                ]
                .spacing(8)
                .align_y(Alignment::Center),
            )
            .padding([12, if app.width < 600. { 9 } else { 21 }])
            .on_press_maybe((!app.busy_here() && !app.switching()).then_some(Message::UsePrompt(prompt)))
            .style(move |_, status| button::Style {
                border: border::rounded(12)
                    .width(1)
                    .color(skin.line.scale_alpha(0.7)),
                ..styled(skin, ButtonLook::Quiet, status)
            }),
        );
    }
    suggestions = suggestions.push(control(
        "\u{e72c}",
        "More suggestions",
        Some(Message::Shuffle),
        skin,
    ));
    let expanded = app.source_panel || app.quick_setup;
    let compact = app.height < 600. || expanded;
    let empty = app.composer.text().is_empty() && !app.busy_here() && !app.listening();

    let progress = if app.reduced() {
        1.
    } else {
        app.entrance.interpolate(0., 1., app.now)
    };
    let agent = app.in_core() && !app.busy_here();
    let stage = column![
        (!compact && !agent).then(|| container(core_mark(skin, 1.12, progress))
            .center_x(Fill)
            .center_y(42)),
        (!expanded).then(|| if agent {
            container(core::welcome(app, compact, progress, skin)).padding([0, 20])
        } else {
            container(intro).padding([0, 20])
        }),
        composer(app, skin, false),
        (!compact).then(|| {
            if agent && (empty || app.folder().is_none()) {
                container(core::ideas(app, skin))
            } else if empty {
                container(suggestions.wrap())
                    .center_x(Fill)
                    .padding([0, 12])
            } else {
                container(Space::new().height(38)).center_x(Fill)
            }
        }),
    ]
    .width(Fill)
    .max_width(if app.reduced() {
        if expanded { CHAT_WIDTH + 36. } else { 815. }
    } else {
        815. + 72. * app.source_motion.interpolate(0., 1., app.now)
    })
    .spacing(if compact { 8 } else { 16 });
    column![
        Space::new().height(Length::FillPortion(4)),
        Space::new().height(rise(app)),
        container(stage).center_x(Fill),
        Space::new().height(Length::FillPortion(6)),
    ]
    .height(Fill)
    .into()
}

fn transcript(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let mut timeline = column![]
        .spacing(18)
        .padding([22.0 + rise(app), 0.0])
        .width(Fill)
        .max_width(CHAT_WIDTH);
    let latest_prompt = app.latest_prompt().map(|prompt| prompt.id);
    let found = app.found.and_then(|i| {
        let hit = app.hits.get(&app.selected?)?;
        let id = hit.messages.get(i)?;
        let index = app.transcript.iter().position(|t| t.turn.id == *id)?;
        Some((index, i, hit.messages.len()))
    });
    let start = found.map_or_else(
        || app.transcript.len().saturating_sub(app.visible_turns),
        |f| f.0,
    );
    if let Some((_, i, n)) = found {
        timeline = timeline.push(
            row![
                text(format!(
                    "Match {} of {}{}   ·   {}",
                    i + 1,
                    n,
                    if n == 100 { "+" } else { "" },
                    ellipsize(app.history_query.trim(), 28)
                ))
                .size(14)
                .color(skin.accent),
                (n > 1).then(|| action(
                    "Older",
                    (i + 1 < n).then_some(Message::MatchAt(i + 1)),
                    skin,
                    ButtonLook::Line
                )),
                (n > 1).then(|| action(
                    "Newer",
                    i.checked_sub(1).map(Message::MatchAt),
                    skin,
                    ButtonLook::Line
                )),
                action("Latest", Some(Message::Bottom), skin, ButtonLook::Selected)
            ]
            .spacing(6)
            .align_y(Alignment::Center)
            .wrap(),
        );
    } else if start > 0 {
        timeline = timeline.push(action(
            format!("Show earlier messages · {start} hidden"),
            Some(Message::Earlier),
            skin,
            ButtonLook::Line,
        ));
    }
    for (index, entry) in app
        .transcript
        .iter()
        .enumerate()
        .skip(start)
        .take(if found.is_some() { 12 } else { usize::MAX })
    {
        let draw = if app.in_core() { core::turn } else { turn };
        timeline = timeline.push(draw(
            app,
            entry,
            index + 1 == app.transcript.len(),
            latest_prompt == Some(entry.turn.id),
            skin,
        ));
    }
    if found.is_some() && start + 12 < app.transcript.len() {
        timeline = timeline.push(action(
            "Return to latest messages",
            Some(Message::Bottom),
            skin,
            ButtonLook::Line,
        ));
    }
    let scroller = scrollable(container(timeline).center_x(Fill).padding([0, 17]))
        .height(Fill)
        .width(Fill)
        .id(TRANSCRIPT)
        .on_scroll(Message::Scrolled);
    column![
        scroller,
        (!app.pinned && found.is_none()).then(|| container(action(
            "Jump to latest",
            Some(Message::Bottom),
            skin,
            ButtonLook::Line
        ))
        .center_x(Fill)
        .padding([3, 7])),
    ]
    .height(Fill)
    .into()
}

fn turn<'a>(
    app: &'a CoreApp,
    entry: &'a Presented,
    latest: bool,
    latest_prompt: bool,
    skin: Skin,
) -> Element<'a, Message> {
    let answer = &entry.turn;
    if answer.role == Role::User {
        let bubble = container(render_text(app, entry, false, skin))
            .max_width(550)
            .padding([12, 18])
            .style(move |_| flat(skin.surface, 21.0));
        let actions = row![
            control(
                "\u{e8c8}",
                "Copy",
                Some(Message::Copy(answer.id, false)),
                skin
            ),
            control(
                "\u{e8b3}",
                "Select text",
                Some(Message::Select(answer.id, false)),
                skin
            ),
            latest_prompt.then(|| control(
                "\u{e70f}",
                "Edit message",
                (!app.busy()).then_some(Message::Edit(answer.id)),
                skin
            ))
        ];
        return iced::widget::hover(
            column![
                pictures::sent(app, answer, skin).map(|p| container(p)
                    .align_right(Fill)
                    .padding(iced::Padding::ZERO.bottom(8))),
                assist::sent(app, answer, skin).map(|files| container(files)
                    .align_right(Fill)
                    .padding(iced::Padding::ZERO.bottom(8))),
                container(bubble).align_right(Fill),
                Space::new().height(35)
            ]
            .width(Fill),
            container(actions).align_right(Fill).align_bottom(Fill),
        );
    }
    let running = answer.status == Status::Running;
    let looked_up = answer.tool_runs.iter().any(web_run);
    let mut content = column![].spacing(12).width(Fill);
    if running {
        content = content.push(working(app, answer, skin));
        if answer.content.is_empty()
            && let Some(notes) = assist::updates(answer, skin)
        {
            content = content.push(notes);
        }
    }
    if !answer.content.is_empty() {
        content = content.push(render_text(app, entry, false, skin));
    } else if answer.status == Status::Complete && answer.finish_reason.as_deref() != Some("length")
    {
        content = content.push(subtitle("The model returned no visible answer.", skin));
    }
    if !running {
        content = content.push(sources_row(app, answer, looked_up, skin));
        // Only a file that was cut short changes how far the answer can be trusted.
        for note in answer.readings.iter().filter(|note| !note.whole).take(4) {
            content = content.push(subtitle(
                format!("{}  ·  {}", ellipsize(&note.name, 40), note.detail),
                skin,
            ));
        }
    }
    content = ending(app, answer, latest, skin, content);
    if !running && answer.has_artifact {
        content = content.push(
            row![
                action(
                    "View task files",
                    app.settings_editable()
                        .then_some(Message::InspectTask(answer.id)),
                    skin,
                    ButtonLook::Line
                ),
                action(
                    "Export as ZIP",
                    app.settings_editable()
                        .then_some(Message::ExportArtifact(answer.id)),
                    skin,
                    ButtonLook::Line,
                )
            ]
            .spacing(8)
            .wrap(),
        );
    }
    if running {
        content = content.push(approval_card(app, answer, skin));
        return content.into();
    }
    if let Some(body) = details::body(app, entry, skin) {
        content = content.push(body);
    }
    let mut actions = row![].spacing(4).align_y(Alignment::Center);
    if !answer.content.is_empty() {
        actions = actions
            .push(control(
                "\u{e8c8}",
                "Copy answer",
                Some(Message::Copy(answer.id, false)),
                skin,
            ))
            .push(control(
                "\u{e8b3}",
                "Select text",
                Some(Message::Select(answer.id, false)),
                skin,
            ));
    }
    if latest {
        actions = actions.push(control(
            "\u{e72c}",
            "Regenerate",
            app.may_generate().then_some(Message::Regenerate),
            skin,
        ));
    }
    actions = actions.push(details::toggle(app, answer, skin));
    content.push(actions).into()
}

/// The line that says what is happening right now.
fn working<'a>(
    app: &'a CoreApp,
    answer: &'a crate::domain::Turn,
    skin: Skin,
) -> Element<'a, Message> {
    let active = answer.tool_runs.last().filter(|run| {
        run.status.as_deref() == Some("running")
            || run.activity.as_deref() == Some("Correcting the implementation")
    });
    let label = if answer.tool_runs.iter().any(|t| t.approval.is_some()) {
        "Waiting for your approval".to_owned()
    } else if let Some(doing) = web_status(&answer.tool_runs) {
        doing
    } else if let Some(run) = active {
        run.activity
            .as_deref()
            .or(run.display_name.as_deref())
            .unwrap_or(&run.name)
            .to_owned()
    } else if !answer.content.is_empty() {
        "Responding".to_owned()
    } else if answer.reasoning.is_empty()
        && app.latest_prompt().is_some_and(|p| !p.images.is_empty())
    {
        "Looking at the image".to_owned()
    } else if answer.reasoning.is_empty() {
        "Starting".to_owned()
    } else {
        "Thinking".to_owned()
    };
    row![dots(app, skin), subtitle(label, skin)]
        .spacing(9)
        .align_y(Alignment::Center)
        .into()
}

fn sources_row<'a>(
    app: &'a CoreApp,
    answer: &'a crate::domain::Turn,
    looked_up: bool,
    skin: Skin,
) -> Option<Element<'a, Message>> {
    if looked_up {
        let links = cited(&answer.content);
        if links.is_empty() {
            return None;
        }
        let mut chips = row![subtitle("Sources", skin)]
            .spacing(8)
            .align_y(Alignment::Center);
        for link in links {
            chips = chips.push(hint(
                Press::new(
                    text(site(link)).size(14),
                    Some(Message::OpenLink(link.to_owned())),
                    Tone::Soft,
                    skin,
                    app.reduced(),
                )
                .padding(5., 10.),
                link,
            ));
        }
        return Some(chips.wrap().into());
    }
    let refs = answer
        .context
        .as_ref()
        .filter(|_| answer.readings.is_empty())?
        .budget_notes
        .iter()
        .find_map(|note| note.strip_prefix("Reference excerpts: "))?;
    Some(subtitle(format!("Sources  ·  {refs}"), skin).into())
}

/// Why a reply ended early, when it did.
fn ending<'a>(
    app: &'a CoreApp,
    answer: &'a crate::domain::Turn,
    latest: bool,
    skin: Skin,
    mut content: iced::widget::Column<'a, Message>,
) -> iced::widget::Column<'a, Message> {
    if let Some(error) = &answer.error {
        content = content.push(text(error.as_str()).size(14).color(skin.bad));
    }
    if answer.status == Status::Cancelled {
        content = content.push(subtitle("Stopped.", skin));
    }
    if answer.finish_reason.as_deref() == Some("length") {
        let reason = if answer.content.is_empty() && !answer.reasoning.is_empty() {
            "The output limit was reached while thinking."
        } else if answer.content.is_empty() {
            "The output limit was reached before a visible answer."
        } else {
            "The output limit was reached. The reply may be incomplete."
        };
        content = content.push(text(reason).size(14).color(skin.accent));
        if latest {
            content = content.push(action(
                "Continue answer",
                app.may_generate().then_some(Message::Continue),
                skin,
                ButtonLook::Line,
            ));
        }
    }
    let last = answer.tool_runs.last();
    if answer.status != Status::Running
        && !app.in_core()
        && let Some(advice) = match last.and_then(|run| run.error_code.as_deref()) {
            Some("denied") => Some("You declined this step, so nothing ran."),
            Some("approval_timeout") => Some("The approval expired, so nothing ran. Send the message again to review it."),
            _ => None,
        }
    {
        content = content.push(subtitle(advice, skin));
    }
    content
}

/// A step that waits for the person.
fn approval_card<'a>(
    app: &'a CoreApp,
    answer: &'a crate::domain::Turn,
    skin: Skin,
) -> Option<Element<'a, Message>> {
    let run = answer.tool_runs.iter().find(|r| r.approval.is_some())?;
    let key = run.approval?;
    Some(
        container(
            column![
                text(match run.name.as_str() {
                    "web_search" => "Search the web for this?",
                    "read_page" => "Open this page?",
                    _ => "Approve this operation once?",
                })
                .size(16)
                .font(semibold()),
                subtitle(run.display_name.as_deref().unwrap_or("MCP"), skin),
                subtitle(approval_scope(app, run), skin),
                action(
                    "Review full request",
                    Some(Message::ReviewPayload(Some(key))),
                    skin,
                    ButtonLook::Line
                ),
                container(scrollable(
                    text(run.inputs.as_ref().map(tool_fields).unwrap_or_default())
                        .size(14)
                        .font(iced::Font::MONOSPACE)
                        .wrapping(text::Wrapping::WordOrGlyph)
                ))
                .max_height((app.height * 0.32).clamp(120., 380.))
                .width(Fill),
                row![
                    action(
                        "Deny",
                        Some(Message::Approve(answer.id, key, false)),
                        skin,
                        ButtonLook::Line
                    ),
                    action(
                        "Allow once",
                        Some(Message::Approve(answer.id, key, true)),
                        skin,
                        ButtonLook::Primary
                    )
                ]
                .spacing(10)
            ]
            .spacing(8),
        )
        .padding(14)
        .style(move |_| panel(skin, skin.surface, 12.0))
        .into(),
    )
}

fn render_text<'a>(
    app: &'a CoreApp,
    entry: &'a Presented,
    reasoning: bool,
    skin: Skin,
) -> Element<'a, Message> {
    if let Some(selection) = &app.selection
        && selection.id == entry.turn.id
        && selection.reasoning == reasoning
    {
        return text_editor(&selection.content)
            .id(SELECT_TEXT)
            .height(116)
            .wrapping(text::Wrapping::WordOrGlyph)
            .padding(9)
            .size(14)
            .on_action(Message::SelectAction)
            .into();
    }
    let (plain, items) = if reasoning {
        (&entry.turn.reasoning, &entry.reasoning)
    } else {
        (&entry.turn.content, &entry.answer)
    };
    if items.items().is_empty() || (!reasoning && plain_rows(plain)) {
        text(plain.as_str())
            .line_height(text::LineHeight::Relative(1.48))
            .wrapping(text::Wrapping::WordOrGlyph)
            .shaping(text::Shaping::Advanced)
            .size(if reasoning { 14 } else { 16 })
            .color(if reasoning { skin.muted } else { skin.ink })
            .into()
    } else {
        markdown::view_with(
            items.items(),
            answer::settings(if reasoning { 14. } else { 16. }, app.theme(), skin),
            &answer::Reader(skin),
        )
    }
}

// A soft Markdown break must not merge line-oriented results such as IDs,
// palettes or CSV. Keep rich Markdown and fenced source on their own renderer.
fn plain_rows(body: &str) -> bool {
    body.contains('\n')
        && body.lines().all(|line| {
            let s = line.trim();
            !s.is_empty()
                && s.len() <= 180
                && !["# ", "- ", "+ ", "> "].iter().any(|p| s.starts_with(*p))
                && !s.contains(['\u{60}', '*', '|', '$', '\\', '[', '~'])
                && !s
                    .trim_start_matches(|c: char| c.is_ascii_digit())
                    .starts_with(". ")
        })
}

#[test]
fn preserves_result_rows_without_flattening_rich_answers() {
    assert!(plain_rows("#15DEDA\n#FFFFFF"));
    assert!(plain_rows("XZ-904\nQX-472"));
    assert!(!plain_rows("a\n\nb"));
    assert!(!plain_rows("**title**\n- item"));
    assert!(!plain_rows("# Title\nhello"));
    assert!(!plain_rows("1. One\n2. Two"));
}

fn context_estimate(chars: usize, limit: usize) -> (usize, f32) {
    let estimate = chars.div_ceil(4);
    (
        estimate,
        (estimate as f32 / limit.max(1) as f32).clamp(0., 1.),
    )
}
#[test]
fn empty_context_and_overflow() {
    assert_eq!(context_estimate(0, 32768), (0, 0.));
    assert_eq!(context_estimate(16, 8), (4, 0.5));
    assert_eq!(context_estimate(33, 8), (9, 1.));
}
#[test]
fn streams_and_verdict_are_separate() {
    let s = tool_fields(
        &serde_json::json!({"stderr":"Ran 3 tests OK","stdout":"debug","exit_code":0,"verification":{"detail":"3 tests passed."}}),
    );
    assert!(
        s.contains("stderr")
            && s.contains("stdout")
            && s.contains("Exit code\n0")
            && !s.contains("Errors")
            && !s.contains("3 tests passed.")
    );
}
fn meter<'a>(ratio: f32, tint: Color, skin: Skin) -> Element<'a, Message> {
    let filled = (ratio.clamp(0., 1.) * 1000.).round() as u16;
    let segment = |weight, color| {
        container(Space::new().height(6))
            .width(Length::FillPortion(weight))
            .style(move |_| flat(color, 3.))
    };
    row![
        (filled > 0).then(|| segment(filled, tint)),
        (filled < 1000).then(|| segment(1000 - filled, skin.line))
    ]
    .spacing(2)
    .width(Fill)
    .into()
}

fn source_manager(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let editable = app.settings_editable();
    let blocked = |name: &str| {
        app.project
            .as_ref()
            .is_some_and(|p| p.denied.iter().any(|d| d == name))
    };
    let mut sources = column![subtitle(
        "Drop UTF-8 text up to 250 KB or DOCX up to 1.9 MB · body text only",
        skin
    )]
    .spacing(4);
    if let Some(p) = app.project.as_ref().filter(|p| !p.denied.is_empty()) {
        sources = sources.push(subtitle(
            format!(
                "Blocked by project · {}",
                p.denied.join(", ").replace('_', " ")
            ),
            skin,
        ));
    }
    sources = sources.push(action(
        "Choose a local file…",
        editable.then_some(Message::Browse),
        skin,
        ButtonLook::Line,
    ));
    if app.selected.is_none() && !app.sources.is_empty() {
        sources = sources.push(subtitle(
            "Open a project chat to edit or remove shared sources.",
            skin,
        ));
    }
    for doc in &app.sources {
        sources = sources.push(
            row![
                subtitle(
                    format!(
                        "{} · {} · {}",
                        if doc.shared { "Project" } else { "Chat" },
                        doc.name,
                        doc.body
                            .chars()
                            .take(52)
                            .collect::<String>()
                            .replace('\n', " ")
                    ),
                    skin
                )
                .width(Fill),
                action(
                    "Preview",
                    Some(Message::PreviewSource(doc.id)),
                    skin,
                    ButtonLook::Quiet
                ),
                (doc.kind == "memory").then(|| action(
                    "Edit",
                    (editable && app.selected.is_some())
                        .then_some(Message::EditMemory(Some(doc.id))),
                    skin,
                    ButtonLook::Quiet
                )),
                action(
                    "Remove",
                    (editable && app.selected.is_some()).then_some(Message::RemoveSource(doc.id)),
                    skin,
                    ButtonLook::Quiet
                )
            ]
            .align_y(Alignment::Center),
        );
    }
    if app.editing_memory.is_some() {
        sources = sources.push(action(
            "Cancel preference edit",
            Some(Message::EditMemory(None)),
            skin,
            ButtonLook::Quiet,
        ));
    }
    sources = sources.push(row![
        input(skin, "Remember a preference", &app.memory)
            .on_input(Message::Memory)
            .size(14),
        action(
            if app.editing_memory.is_some() {
                "Update"
            } else {
                "Save"
            },
            editable.then_some(Message::Remember),
            skin,
            ButtonLook::Quiet
        )
    ]);
    sources = sources.push(
        row![
            action(
                if blocked("documents") {
                    "Sources blocked"
                } else if app.include_sources {
                    "Disable sources"
                } else {
                    "Enable sources"
                },
                (editable && !blocked("documents")).then_some(Message::IncludeSources),
                skin,
                ButtonLook::Quiet
            ),
            app.project.as_ref().map(|_| action(
                if app.share {
                    "New sources · Project"
                } else {
                    "New sources · Chat"
                },
                editable.then_some(Message::Share),
                skin,
                ButtonLook::Quiet
            )),
        ]
        .wrap(),
    );

    let scope = app
        .project
        .as_ref()
        .map_or("Personal chats", |p| p.name.as_str());
    container(column![
        row![text("Sources & memory").font(semibold()).size(26).width(Fill),action(if app.inspector_open{"Back to settings"}else{"Back to chat"},Some(Message::Escape),skin,ButtonLook::Line)].align_y(Alignment::Center),
        subtitle(format!("{}  ·  {}",scope,app.title()),skin),
        subtitle("Chat sources stay in this conversation. Project sources are shared with every chat in the project. Removing one affects all of them.",skin),
        app.error.as_ref().map(|e|text(e).color(skin.bad)),
        divider(skin),
        (app.sources.is_empty()).then(||subtitle(if app.saving{"Loading sources…"}else{"No sources attached to this chat."},skin)),
        scrollable(sources.spacing(14)).height(Fill)
    ].spacing(14).max_width(900)).padding(26).center_x(Fill).height(Fill).into()
}

fn composer(app: &CoreApp, skin: Skin, show_hint: bool) -> Element<'_, Message> {
    let mut content = column![].spacing(6).width(Fill);
    if app.busy_here()
        && let Some(last) = app.transcript.last()
    {
        if !app.stopping()
            && app.in_core()
            && let Some(run) = last.turn.tool_runs.iter().find(|r| r.approval.is_some())
            && let Some(card) = core::approval(app, &last.turn, run, skin)
        {
            return card;
        }
        if !app.stopping()
            && let Some(key) = last.turn.tool_runs.iter().find_map(|r| r.approval)
        {
            return container(
                container(
                    row![
                        text("Approval needed").font(semibold()).width(Fill),
                        action("Stop", Some(Message::Stop), skin, ButtonLook::Quiet),
                        action(
                            "Deny",
                            Some(Message::Approve(last.turn.id, key, false)),
                            skin,
                            ButtonLook::Line
                        ),
                        action(
                            "Review",
                            Some(Message::ReviewPayload(Some(key))),
                            skin,
                            ButtonLook::Primary
                        )
                    ]
                    .spacing(7)
                    .align_y(Alignment::Center),
                )
                .style(move |_| panel(skin, skin.surface, 18.))
                .padding(14)
                .max_width(CHAT_WIDTH),
            )
            .center_x(Fill)
            .padding([12, 18])
            .into();
        }
    }
    if let Some(folders) = core::folder_list(app, skin).filter(|_| app.in_core()) {
        content = content.push(folders).push(divider(skin));
    }
    if app.edit.is_some() {
        content = content.push(
            row![
                subtitle("Resending keeps the original in a separate chat.", skin).width(Fill),
                action(
                    "Cancel edit",
                    Some(Message::CancelEdit),
                    skin,
                    ButtonLook::Quiet
                ),
            ]
            .spacing(6)
            .align_y(Alignment::Center),
        );
    }
    let editable = app.settings_editable();
    let still = app.reduced();
    let room = app.width
        - if app.sidebar_open() {
            app.sidebar_size()
        } else {
            0.
        }
        - if app.inspector_open && app.width >= 1130. {
            360.
        } else {
            0.
        };
    if app.quick_setup
        && let (Some(s), Some(provider)) = (&app.settings, &app.provider)
    {
        let mut tabs = row![].spacing(4).align_y(Alignment::Center);
        for (name, tab) in [
            ("Context", SetupTab::Context),
            ("Thinking", SetupTab::Mode),
            ("Task", SetupTab::Task),
            ("Project", SetupTab::Project),
        ]
        .into_iter()
        .filter(|(_, tab)| !app.in_core() || matches!(tab, SetupTab::Context | SetupTab::Mode))
        {
            tabs = tabs.push(
                action(
                    name,
                    editable.then_some(Message::SetupTab(tab)),
                    skin,
                    if tab == app.setup_tab {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                )
                .padding([6, 10]),
            );
        }
        let mut controls = column![].spacing(10);
        match app.setup_tab {
            SetupTab::Mode => {
                if editable {
                    controls = controls.push(
                        row![
                            subtitle("Thinking", skin),
                            pick_list(
                                provider
                                    .models
                                    .iter()
                                    .find(|m| m.id == s.model)
                                    .map(|m| m.capabilities.reasoning.clone())
                                    .unwrap_or_default(),
                                Some(s.reasoning),
                                Message::PickEffort
                            )
                            .width(146)
                            .style(field_style)
                            .menu_style(menu_surface)
                        ]
                        .spacing(8)
                        .align_y(Alignment::Center)
                        .wrap(),
                    );
                }
                if !provider.models.is_empty() && editable {
                    controls = controls.push(
                        pick_list(provider.models.as_slice(), app.model(), Message::PickModel)
                            .width(Fill)
                            .text_size(14)
                            .style(field_style)
                            .menu_style(menu_surface)
                            .padding(8),
                    );
                }
            }
            _ if app.in_core() => controls = controls.push(core::context(app, skin)),
            SetupTab::Context => {
                if let Some(max) = app.model().and_then(|m| m.context) {
                    let cap = s.context_window.unwrap_or(max).min(max);
                    let presets = [4, 8, 16, 32, 64, 128, 256, 400, 512, 768, 1024]
                        .into_iter()
                        .map(|k| k * 1024)
                        .filter(|n| *n <= max)
                        .map(crate::domain::EngineContext)
                        .collect::<Vec<_>>();
                    let chars = app
                        .transcript
                        .iter()
                        .map(|t| t.turn.content.chars().count())
                        .sum::<usize>()
                        + app.composer.text().chars().count();
                    let (used, ratio) = context_estimate(chars, cap as usize);
                    controls=controls.push(row![
text(format!("~{used} in chat")).size(19).font(semibold()).width(Fill),
subtitle(format!("{cap} chat limit  ·  {max} loaded"),skin)
            ].align_y(Alignment::Center))
            .push((used>0).then(||meter(ratio,skin.accent,skin)))
.push(subtitle(format!("Rough estimate at 4 characters per token, including draft. Excludes system, tools and sources. Output limit {}.",if s.output=="auto"{"automatic".to_owned()}else{format!("{} tokens",s.max_tokens)}),skin));
                    if !presets.is_empty() && editable {
                        controls = controls.push(
                            row![
                                subtitle("Chat cap", skin),
                                pick_list(
                                    presets,
                                    Some(crate::domain::EngineContext(cap)),
                                    Message::PickCap
                                )
                                .text_size(14)
                                .style(field_style)
                                .menu_style(menu_surface)
                                .padding(7),
                                action(
                                    "Allocation and limits",
                                    Some(Message::OpenAdvanced),
                                    skin,
                                    ButtonLook::Line
                                )
                            ]
                            .align_y(Alignment::Center)
                            .spacing(10)
                            .wrap(),
                        );
                    }
                } else {
                    controls = controls.push(subtitle(
                        "Connect a model to see its available context.",
                        skin,
                    ));
                }
                if let Some(turn) = app
                    .transcript
                    .iter()
                    .rev()
                    .find(|t| t.turn.role == Role::Assistant)
                    .map(|t| &t.turn)
                {
                    let metric = |k: &str| {
                        turn.metrics
                            .get(k)
                            .map_or_else(|| "—".to_string(), |m| format!("{:.0}", m.value))
                    };
                    if let Some(ctx) = &turn.context {
                        for note in &ctx.budget_notes {
                            if note.starts_with("Approx. tokens")
                                || note.starts_with("Earlier user notes")
                            {
                                controls = controls.push(subtitle(note.as_str(), skin));
                            }
                        }
                    }
                    if let Some(usage) = turn.metrics.get("context_utilization") {
                        controls = controls.push(
                            text(format!(
                                "Last request used {:.1}% of its context",
                                usage.value
                            ))
                            .size(14)
                            .color(if usage.value >= 90. {
                                skin.bad
                            } else {
                                skin.muted
                            }),
                        );
                    }
                    if let Some(context) = turn
                        .context
                        .as_ref()
                        .filter(|c| !c.omitted_message_ids.is_empty())
                    {
                        controls = controls.push(subtitle(
                            format!(
                                "{} older messages omitted from the last request",
                                context.omitted_message_ids.len()
                            ),
                            skin,
                        ));
                    }
                    controls = controls.push(subtitle(
                        format!(
                            "Last reply · {} input · {} output · {} tokens/s",
                            metric("input_tokens"),
                            metric("output_tokens"),
                            metric("decode_tokens_per_second")
                        ),
                        skin,
                    ));
                }
            }
            SetupTab::Task => {
                if s.auto_verify && s.verification != Verification::Off {
                    controls = controls.push(action(
                        if app.test_options {
                            "Hide acceptance tests"
                        } else {
                            "Add or edit acceptance tests"
                        },
                        Some(Message::ToggleTestOptions),
                        skin,
                        ButtonLook::Line,
                    ));
                    if app.test_options {
                        controls = controls
                    .push(subtitle(
                        "Use test_* functions. Approve each check or allow Python for one turn under +.",
                        skin,
                    ))
                    .push(
                        text_editor(&app.verification_tests)
                            .placeholder("from candidate import …")
                            .height(96)
                            .size(14)
                            .on_action(Message::EditVerificationTests),
                    );
                    }
                }
                if !s.auto_verify && s.verification != Verification::Off {
                    controls = controls.push(subtitle(
                        "Enable automatic verification in Agents & tools to attach tests.",
                        skin,
                    ));
                }
            }
            SetupTab::Project => {
                if app.projects.is_empty() {
                    controls=controls.push(subtitle("Personal chats are separate from projects. Create a project from the sidebar to share instructions and sources.",skin));
                }
                if !app.projects.is_empty() && editable {
                    controls = controls
                        .push(subtitle(
                            "Start a new chat in another project. This draft stays here.",
                            skin,
                        ))
                        .push(
                            row![
                                pick_list(app.projects.as_slice(), app.project.clone(), |p| {
                                    Message::PickProject(Some(p))
                                })
                                .placeholder("Choose project")
                                .width(Fill)
                                .text_size(14)
                                .padding(8),
                                app.project.as_ref().map(|_| action(
                                    "Personal",
                                    Some(Message::PickProject(None)),
                                    skin,
                                    ButtonLook::Line
                                ))
                            ]
                            .spacing(6),
                        );
                }
            }
        }
        let extra =
            if app.error.is_some() || app.provider.as_ref().is_some_and(|p| p.detail.is_some()) {
                78.
            } else {
                0.
            } + if app.edit.is_some() {
                42.
            } else {
                0.
            } + if app.allow_execution { 26. } else { 0. };
        let preferred = 196.;

        let extent =
            (app.height - if show_hint { 402. } else { 354. } - extra).clamp(46., preferred);
        let open = if app.reduced() {
            1.
        } else {
            app.source_motion.interpolate(0., 1., app.now)
        };
        let sheet = column![
            tabs.wrap(),
            divider(skin),
            scrollable(container(controls).padding([0, 14]).width(Fill))
                .id("setup-scroll")
                .height(Fill)
        ]
        .spacing(9);
        content = content
            .push(container(sheet).height((extent + 52.) * open).clip(true))
            .push(divider(skin));
    }
    if app.allow_execution {
        content = content.push(subtitle("Sandbox Python authorized for this turn", skin));
    }
    if !app.source_panel && !app.quick_setup && !app.sources.is_empty() && app.height > 565. {
        let shown = if room < 600. { 1 } else { 2 };
        let mut chips = row![].spacing(7).align_y(Alignment::Center);
        for source in app.sources.iter().take(shown) {
            let name = if source.kind == "memory" {
                "Saved preference".to_owned()
            } else {
                ellipsize(&source.name, if room < 600. { 16 } else { 24 }).into_owned()
            };
            // Shared and saved items belong to more than this draft, so they are managed in Sources.
            let own = source.kind == "file" && !source.shared && app.selected.is_some();
            chips = chips.push(
                container(
                    row![
                        Press::new(
                            row![icon("\u{e8a5}", 14.), text(name).size(14)]
                                .spacing(8)
                                .align_y(Alignment::Center),
                            editable.then_some(Message::PreviewSource(source.id)),
                            Tone::Bare,
                            skin,
                            still,
                        )
                        .padding(7., 11.),
                        own.then(|| hint(
                            Press::new(
                                icon("\u{e711}", 10.),
                                editable.then_some(Message::RemoveSource(source.id)),
                                Tone::Bare,
                                skin,
                                still,
                            )
                            .padding(11., 10.),
                            "Remove from this chat"
                        ))
                    ]
                    .align_y(Alignment::Center),
                )
                .style(move |_| flat(skin.panel, 11.)),
            );
        }
        if app.sources.len() > shown {
            chips = chips.push(
                Press::new(
                    text(format!("+{} more", app.sources.len() - shown)).size(14),
                    editable.then_some(Message::Sources),
                    Tone::Bare,
                    skin,
                    still,
                )
                .padding(7., 10.),
            );
        }
        chips = chips
            .push(Space::new().width(Fill))
            .push((room > 460.).then(|| subtitle("Use sources", skin)))
            .push(hint(
                Switch {
                    on: app.include_sources,
                    message: editable.then_some(Message::IncludeSources),
                    skin,
                    still,
                },
                "Let Core read these for the next reply",
            ));
        content = content.push(container(chips).padding(iced::Padding::ZERO.bottom(4)));
    }
    if let Some(waiting) = pictures::waiting(app, skin) {
        content = content.push(waiting);
    }
    let ready = app.has_message();
    let sheet = app.source_panel || app.quick_setup;
    let editor = text_editor(&app.composer)
        .id(COMPOSER)
        .height(Length::Shrink)
        // One line at rest. It grows with the draft, then scrolls.
        .min_height(if show_hint || sheet || app.height < 620. {
            42.
        } else {
            60.
        })
        .max_height(if sheet && app.height < 630. {
            52.
        } else {
            (app.height * 0.38).clamp(112., 320.)
        })
        .wrapping(text::Wrapping::WordOrGlyph)
        .padding([10, 8])
        .size(BODY)
        .style(move |_, _| text_editor::Style {
            background: Color::TRANSPARENT.into(),
            border: Default::default(),
            placeholder: skin.muted,
            value: skin.ink,
            selection: skin.ink.scale_alpha(0.23),
        })
        .placeholder(if app.edit.is_some() {
            "Edit your message…"
        } else {
            if app.in_core() {
                if show_hint {
                    "Ask for a follow-up"
                } else {
                    "Describe a task. Core does the work in this folder."
                }
            } else {
                if show_hint {
                    "Reply"
                } else {
                    "Ask anything"
                }
            }
        })
        .key_binding(move |key| {
            if app.more || app.plus.is_some() || app.search_open || app.palette.is_some() {
                return None;
            }
            if key.key == Key::Named(Named::Tab) {
                return None;
            }
            if key.key == Key::Named(Named::Enter) && !key.modifiers.shift() && !key.modifiers.alt()
            {
                Some(text_editor::Binding::Custom(Message::Send))
            } else {
                text_editor::Binding::from_key_press(key)
            }
        })
        .on_action(Message::Compose);
    if let Some(line) = assist::reading(app, skin) {
        content = content.push(line);
    }
    if let Some(line) = assist::dictating(app, skin) {
        content = content.push(line);
    }
    content = content.push(editor);

    let round = |code: &'static str, label: &'static str, message: Option<Message>| {
        hint(
            Press::new(
                container(icon(code, 16.)).center_x(36).center_y(36),
                message,
                Tone::Bare,
                skin,
                still,
            )
            .padding(0., 0.)
            .radius(18.),
            label,
        )
    };
    let quiet = |label: String, message: Option<Message>| {
        Press::new(text(label).size(14), message, Tone::Bare, skin, still).padding(8., 11.)
    };
    let mut bar = row![]
        .width(Fill)
        .align_y(Alignment::Center)
        .spacing(if room < 530. { 2 } else { 5 });
    bar = bar.push(
        container(round(
            "\u{e710}",
            "Add image, files or text",
            (editable || app.busy()).then_some(Message::AttachMenu),
        ))
        .id("attach-anchor"),
    );
    if let Some(s) = &app.settings {
        if app.in_core() {
            bar = bar.push(core::folder_chip(app, room, skin));
            bar = bar.push((room > 470.).then(|| core::access_pick(app, skin)));
        }
        if !app.in_core() && s.verification == Verification::Off && room > 640. {
            bar = bar.push(subtitle("Direct", skin));
        }
        if app.quick_setup {
            bar = bar.push(quiet(
                "Done".into(),
                editable.then_some(Message::QuickSetup),
            ));
        } else {
            // Quiet until it matters: a smaller cap, or a chat that is filling up.
            let note = app.model().and_then(|m| m.context).and_then(|loaded| {
                let cap = s.context_window.unwrap_or(loaded).min(loaded);
                let size: usize = app.transcript.iter().map(|t| t.turn.content.len()).sum();
                let (_, ratio) = context_estimate(size, cap as usize);
                if ratio >= 0.6 {
                    Some(format!("{:.0}% full", ratio * 100.))
                } else if cap < loaded && cap % 1024 == 0 {
                    Some(format!("{} cap", crate::domain::EngineContext(cap).short()))
                } else {
                    None
                }
            });
            let note = if app.in_core() { core::context_note(app) } else { note };
            let open = editable.then_some(Message::QuickSetup);
            let about = if app.in_core() {
                "Context in use and where it is tidied up  ·  Ctrl+."
            } else {
                "Context, thinking, task and project  ·  Ctrl+."
            };
            bar = bar.push(match note.filter(|_| room > 480.) {
                Some(note) => hint(quiet(note, open), about),
                None => round("\u{e9e9}", about, open),
            });
        }
    }
    bar = bar.push(Space::new().width(Fill));
    if let Some(p) = &app.project
        && room >= 780.
        && !app.quick_setup
    {
        bar = bar.push(hint(
            quiet(
                ellipsize(&p.name, 11).into_owned(),
                editable.then_some(Message::SetupTab(SetupTab::Project)),
            ),
            "Project scope",
        ));
    }
    if let (Some(model), Some(settings)) = (app.model(), &app.settings) {
        if room > 960.
            && app.project.is_none()
            && !app.in_core()
            && settings.verification != Verification::Off
            && settings.auto_verify
            && !app.verification_tests.text().trim().is_empty()
        {
            bar = bar.push(subtitle("Tests attached", skin));
        }
        if room > 600.
            && !(app.in_core() && room < 760.)
            && !app.quick_setup
            && model.capabilities.reasoning.len() > 1
        {
            // The list stays in place while a reply runs, so the bar never jumps.
            if editable {
                bar = bar.push(hint(
                    pick_list(
                        model.capabilities.reasoning.as_slice(),
                        Some(settings.reasoning),
                        Message::PickEffort,
                    )
                    .width(136)
                    .text_size(14)
                    .menu_style(menu_surface)
                    .padding([8, 11])
                    .style(move |_, status| pick_list::Style {
                        text_color: if matches!(status, pick_list::Status::Active) {
                            skin.muted
                        } else {
                            skin.ink
                        },
                        placeholder_color: skin.muted,
                        handle_color: skin.muted,
                        background: if matches!(status, pick_list::Status::Active) {
                            Color::TRANSPARENT
                        } else {
                            skin.hover
                        }
                        .into(),
                        border: border::rounded(11),
                    }),
                    "Reasoning effort",
                ));
            } else {
                bar = bar.push(
                    container(subtitle(settings.reasoning.to_string(), skin))
                        .padding([8, 11])
                        .width(136),
                );
            }
        }
    }
    if !app.busy() {
        bar = bar.push(if app.listening() {
            round("\u{e73e}", "Finish dictation", Some(Message::Dictate))
        } else {
            round(
                "\u{e720}",
                "Dictate  ·  Ctrl+D",
                app.can_dictate().then_some(Message::Dictate),
            )
        });
    }
    // Stop belongs to the reply on screen. For another chat it is in the note about that chat.
    let (glyph, label, message): (Element<Message>, _, _) = if app.busy() && !app.away() {
        let tint = if app.stopping() {
            skin.muted
        } else {
            skin.accent_ink
        };
        (
            container(Space::new().width(12).height(12))
                .style(move |_| flat(tint, 3.))
                .into(),
            "Stop  ·  Esc",
            (!app.stopping()).then_some(Message::Stop),
        )
    } else {
        (
            icon("\u{e74a}", 16.).into(),
            if app.away() {
                "You can send this when the other reply is done"
            } else if app.edit.is_some() {
                "Resend  ·  Enter"
            } else {
                "Send  ·  Enter"
            },
            (ready && app.may_generate()).then_some(Message::Send),
        )
    };
    let submit = Press::new(
        container(glyph).center_x(36).center_y(36),
        message,
        Tone::Send,
        skin,
        still,
    )
    .padding(0., 0.)
    .radius(18.);
    let form = container(content.push(bar.push(hint(submit, label))))
        .width(Fill)
        .clip(true)
        .padding([12, 12])
        // No shadow: the software renderer repaints it unclipped on every partial frame.
        .style(move |_| flat(skin.surface, 26.));
    // Anywhere in the box starts typing, as people expect.
    let form = controls::Halo {
        content: iced::widget::mouse_area(form)
            .on_press(Message::FocusComposer)
            .interaction(iced::mouse::Interaction::Text)
            .into(),
        field: COMPOSER,
        radius: 26.,
        skin,
        still,
    };
    let (line, tint) = if let Some(notice) = app.notice.as_deref() {
        (notice, skin.ink)
    } else if app.stopping() && !app.away() {
        ("Stopping…", skin.muted)
    } else if app.busy() && ready {
        (if app.away() { "You can send this when the reply in the other chat is done." } else { "You can send this when the reply finishes." }, skin.muted)
    } else {
        let seen = if still {
            f32::from(ready)
        } else {
            app.send_motion.interpolate(0., 1., app.now)
        };
        (
            "Enter to send   ·   Shift+Enter for a new line",
            skin.muted.scale_alpha(seen),
        )
    };
    container(
        column![
            (!app.busy_here() && !app.sidebar_open()).then(|| working_note(app, skin)).flatten(),
            form,
            (app.notice.is_some() || (show_hint && app.height > 610.))
                .then(|| container(text(line).size(13).color(tint)).center_x(Fill))
        ]
        .spacing(9)
        .width(Fill)
        .max_width(if show_hint || sheet { CHAT_WIDTH } else { 760. }),
    )
    .center_x(Fill)
    .padding([8, 18])
    .into()
}

fn menu_surface(theme: &Theme) -> iced::widget::overlay::menu::Style {
    let skin = Skin::new(theme.palette().background.r > 0.5);
    iced::widget::overlay::menu::Style {
        background: skin.surface.into(),
        border: border::rounded(12).width(1).color(skin.line),
        text_color: skin.ink,
        selected_text_color: skin.accent,
        selected_background: skin.hover.into(),
        shadow: Default::default(),
    }
}

fn field_style(theme: &Theme, status: pick_list::Status) -> pick_list::Style {
    let skin = Skin::new(theme.palette().background.r > 0.5);
    pick_list::Style {
        text_color: skin.ink,
        placeholder_color: skin.muted,
        handle_color: skin.muted,
        background: if matches!(status, pick_list::Status::Active) {
            skin.surface
        } else {
            skin.hover
        }
        .into(),
        border: border::rounded(10).width(1).color(skin.edge),
    }
}

fn endpoint_form<'a>(app: &'a CoreApp, skin: Skin, endpoint: &str) -> Element<'a, Message> {
    let connection = row![
        app.inference.as_ref().map(|_| action(
            match app.adapter {
                "openai" => "OpenAI local",
                "anthropic" => "Messages local",
                _ => "PolyStrata",
            },
            Some(Message::ToggleAdapter),
            skin,
            ButtonLook::Line
        )),
        input(skin, "Local inference URL ending in /v1", endpoint)
            .on_input(Message::EndpointInput)
            .on_submit(Message::SaveEndpoint)
            .width(Fill)
            .size(14),
        action(
            "Connect",
            Some(Message::SaveEndpoint),
            skin,
            ButtonLook::Line
        ),
        action(
            "Cancel",
            Some(Message::CancelEndpoint),
            skin,
            ButtonLook::Quiet
        ),
    ]
    .spacing(6)
    .align_y(Alignment::Center);

    connection.into()
}
/// Every small text and control on every surface it is drawn on, at its weakest. Set CORE_CONTRAST to a file for the numbers.
#[test]
fn light_text_and_controls_can_be_read() {
    fn luminance(c: Color) -> f32 {
        let [r, g, b, _] = c.into_linear();
        0.2126 * r + 0.7152 * g + 0.0722 * b
    }
    fn over(front: Color, back: Color) -> Color {
        let mix = |a: f32, b: f32| a * front.a + b * (1. - front.a);
        Color::from_rgb(mix(front.r, back.r), mix(front.g, back.g), mix(front.b, back.b))
    }
    let ratio = |a: Color, b: Color| {
        let (a, b) = (luminance(a), luminance(b));
        (a.max(b) + 0.05) / (a.min(b) + 0.05)
    };
    let mut report = String::new();
    for light in [true, false] {
        let s = Skin::new(light);
        let surfaces = [("page", s.base), ("panel", s.panel), ("card", s.surface), ("hover", s.hover), ("selected", s.accent_bg)];
        let tinted = |c: Color, by: f32| surfaces.iter().map(|(name, back)| (*name, over(c.scale_alpha(by), *back))).collect::<Vec<_>>();
        let mut rows = vec![
            ("secondary text, hints, placeholders", s.muted, surfaces.to_vec(), 4.5),
            ("text", s.ink, surfaces.to_vec(), 4.5),
            ("inline code", s.ink.scale_alpha(0.8), surfaces.to_vec(), 4.5),
            ("added lines", s.good, tinted(s.good, 0.13)[..3].to_vec(), 4.5),
            ("removed lines", s.bad, tinted(s.bad, 0.13)[..3].to_vec(), 4.5),
            ("icons in a step badge", s.muted, tinted(s.muted, 0.15), 3.0),
            ("disabled choice", s.muted.scale_alpha(controls::OPTION_DIM), surfaces[..3].to_vec(), 4.5),
            ("disabled button label", s.ink.scale_alpha(controls::LABEL_DIM), surfaces.to_vec(), 4.5),
            ("disabled switch knob on its track", s.muted.scale_alpha(controls::SWITCH_DIM), tinted(s.accent_bg, controls::SWITCH_DIM), 3.0),
        ];
        rows.push(("outline of fields and lists", s.edge, surfaces[..4].to_vec(), 3.0));
        for (what, front, backs, least) in rows {
            let (place, worst) = backs
                .into_iter()
                .map(|(place, back)| (place, ratio(over(front, back), back)))
                .min_by(|a, b| a.1.total_cmp(&b.1))
                .unwrap();
            report += &format!("{} | {what} | {worst:.1} | {place} | {least}\n", if light { "light" } else { "dark" });
            assert!(worst >= least, "{what} on {place}: {worst:.2}");
        }
    }
    if let Some(path) = std::env::var_os("CORE_CONTRAST") {
        std::fs::write(path, report).unwrap();
    }
}
#[cfg(test)]
pub(crate) fn note_line(app: &CoreApp) -> Option<String> {
    if app.busy() { Some(working_line(app)) } else { app.ended.as_ref().map(|ended| ended_line(app, ended)) }
}

#[cfg(test)]
pub(crate) fn found_line(app: &CoreApp) -> String {
    search_line(app, &app.matches())
}

#[test]
fn mono_theme_contrast() {
    fn luminance(c: Color) -> f32 {
        let [r, g, b, _] = c.into_linear();
        0.2126 * r + 0.7152 * g + 0.0722 * b
    }
    for light in [true, false] {
        let s = Skin::new(light);
        for fg in [s.muted, s.ink, s.good, s.bad, s.accent] {
            for bg in [s.panel, s.surface, s.base, s.hover, s.accent_bg] {
                let (a, b) = (luminance(fg), luminance(bg));
                assert!((a.max(b) + 0.05) / (a.min(b) + 0.05) >= 4.5);
            }
        }
        // WCAG 1.4.11 covers what identifies a control or its state. Labelled controls
        // do not need an outline, so quiet edges are allowed and focus is held to 3:1.
        for bg in [s.base, s.surface, s.panel, s.hover, s.line] {
            for focus in [s.accent, s.muted] {
                let (a, b) = (luminance(focus), luminance(bg));
                assert!((a.max(b) + 0.05) / (a.min(b) + 0.05) >= 3.0);
            }
        }
        // Green is reserved for passed checks, so nothing else may share it.
        assert!(s.accent != s.good && s.accent_bg != s.good);
        let fill = |look, state| styled(s, look, state).background;
        for look in [ButtonLook::Line, ButtonLook::Selected, ButtonLook::Primary] {
            assert_ne!(
                fill(look, button::Status::Active),
                fill(look, button::Status::Hovered)
            );
        }
        assert_ne!(
            fill(ButtonLook::Line, button::Status::Active),
            fill(ButtonLook::Selected, button::Status::Active)
        );
        for (a, b) in [
            (s.accent_ink, s.accent),
            (s.accent, s.accent_bg),
            (s.muted, s.hover),
            (s.ink, s.surface),
        ] {
            let (a, b) = (luminance(a), luminance(b));
            assert!((a.max(b) + 0.05) / (a.min(b) + 0.05) >= 4.5);
        }
        let t = theme(light);
        let selected = styled(s, ButtonLook::Selected, button::Status::Hovered);
        assert_eq!(selected.background, Some(s.hover.into()));
        assert_eq!(field_style(&t, pick_list::Status::Active).text_color, s.ink);
        assert_eq!(menu_surface(&t).text_color, s.ink);
    }
}
fn compact_tokens(value: u64) -> String {
    for (scale, unit) in [
        (1_000_000_000_000, "T"),
        (1_000_000_000, "B"),
        (1_000_000, "M"),
        (1000, "K"),
    ] {
        if value >= scale - scale / 2000 {
            let n = value as f64 / scale as f64;
            let rounded = if n >= 10. {
                format!("{n:.0}")
            } else {
                format!("{n:.1}")
            };
            return format!("{}{unit}", rounded.trim_end_matches(".0"));
        }
    }
    value.to_string()
}

#[test]
fn rounded_usage() {
    for (n, label) in [
        (0, "0"),
        (999, "999"),
        (51_249, "51K"),
        (999_999, "1M"),
        (6_700_000_000, "6.7B"),
    ] {
        assert_eq!(compact_tokens(n), label);
    }
}

fn inspector(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let turn = app
        .transcript
        .iter()
        .rev()
        .find(|entry| entry.turn.role == Role::Assistant)
        .map(|entry| &entry.turn);
    let label = turn.map_or(
        "No reply in this chat yet. Send a message to see timing and token counts.",
        |entry| match entry.status {
            Status::Running => "In progress",
            Status::Cancelled => "Stopped",
            Status::Error => "Failed",
            Status::Complete if entry.finish_reason.as_deref() == Some("length") => "Token limit",
            Status::Complete => "Complete",
        },
    );
    let mut metrics = column![
        row![
            action(
                "Reply details",
                Some(Message::InspectorSettings(false)),
                skin,
                ButtonLook::Line
            ),
            action(
                "Settings",
                Some(Message::InspectorSettings(true)),
                skin,
                ButtonLook::Quiet
            ),
        ]
        .spacing(6)
    ]
    .spacing(9);
    if let Some(t) = turn {
        let mut payload = serde_json::Map::new();
        for key in [
            "preparation_ms",
            "primary_ms",
            "specialist_ms",
            "first_answer_ms",
            "completion_ms",
            "finalization_ms",
            "tool_ms",
            "approval_ms",
            "verification_ms",
            "input_tokens",
            "output_tokens",
            "reasoning_tokens",
            "cached_tokens",
            "uncached_tokens",
            "verification_tokens",
            "commands_nonzero",
            "commands_expected_nonzero",
            "inference_ms",
            "inference_rounds",
            "tools_failed",
            "tools_succeeded",
        ] {
            if let Some(metric) = t.metrics.get(key).filter(|v| v.value.is_finite()) {
                payload.insert(key.to_string(), serde_json::json!(metric.value));
            }
        }
        let json = serde_json::to_string_pretty(&payload).unwrap_or_default();
        metrics = metrics
            .push(action(
                "Copy timing and usage JSON",
                Some(Message::CopyDiagnostics(json)),
                skin,
                ButtonLook::Line,
            ))
            .push(subtitle("Only numbers and metric names are copied.", skin));
    }
    let local_only = turn
        .and_then(|t| t.metrics.get("inference_rounds"))
        .is_some_and(|m| m.value == 0.0);
    metrics = metrics.extend([
        text(if local_only {
            "Local tool · no inference"
        } else {
            "Inference run"
        })
        .font(semibold())
        .size(16)
        .into(),
        subtitle(label, skin).into(),
        divider(skin),
    ]);
    if let Some(turn) = turn {
        if turn.metrics.contains_key("completion_ms") {
            let seconds = |k: &str| {
                turn.metrics
                    .get(k)
                    .map_or_else(|| "—".into(), |m| format!("{:.2}s", m.value / 1000.))
            };
            metrics=metrics.push(container(column![text(format!("{} total",seconds("completion_ms"))).font(semibold()).size(21),subtitle(format!("{} model    {} decisions    {} checks",seconds("inference_ms"),seconds("approval_ms"),seconds("verification_ms")),skin),subtitle("First events start after preparation. An early draft can precede the final response. Tool durations can overlap. A dash means no measurement.",skin)].spacing(8)).padding(16).width(Fill).style(move |_|flat(skin.accent_bg,14.)));
        }
        if let Some(reason) = &turn.finish_reason {
            metrics = metrics.push(subtitle(format!("Stop reason  {reason}"), skin));
        }
        if let Some(settings) = turn.settings.as_ref().filter(|_| !local_only) {
            let effort = turn
                .context
                .as_ref()
                .and_then(|context| context.effective_reasoning)
                .unwrap_or(settings.reasoning);
            metrics = metrics.push(subtitle(
                format!("{effort} effort · {} verbosity", settings.verbosity),
                skin,
            ));
        }
    }
    for (key, name, unit) in [
        ("input_tokens", "Input tokens, all requests added up", ""),
        ("cached_tokens", "Cached input", ""),
        ("uncached_tokens", "Uncached input", ""),
        ("output_tokens", "Output tokens, all requests added up", ""),
        ("reasoning_tokens", "Reasoning tokens, all requests added up", ""),
        ("answer_tokens", "Final-answer tokens", ""),
        ("draft_tokens", "Speculative draft tokens", ""),
        ("accepted_draft_tokens", "Accepted draft tokens", ""),
        ("draft_acceptance_percent", "Draft acceptance", "%"),
        ("first_generated_ms", "First generated", "ms"),
        ("preparation_ms", "Request preparation", "ms"),
        ("first_answer_ms", "First answer event", "ms"),
        ("first_meaningful_ms", "Retained answer or fallback", "ms"),
        ("inference_ms", "Model inference time", "ms"),
        ("completion_ms", "End to end", "ms"),
        ("total_ms", "Generation and tools", "ms"),
        ("prefill_tokens_per_second", "Prefill", "t/s"),
        ("decode_tokens_per_second", "Decode", "t/s"),
        ("context_utilization", "Context used by the last request", "%"),
    ] {
        if local_only && turn.is_some_and(|t| !t.metrics.contains_key(key)) {
            continue;
        }
        metrics = metrics.push(metric_row(
            name,
            turn.and_then(|entry| entry.metrics.get(key)),
            unit,
            skin,
        ));
    }
    for (key, name, unit) in [
        ("inference_rounds", "Inference requests", ""),
        ("metered_rounds", "Metered requests", ""),
        ("tool_calls", "Local tool calls", ""),
        ("first_tool_request_ms", "First tool request", "ms"),
        ("first_tool_result_ms", "First tool result", "ms"),
        ("primary_ms", "Primary inference", "ms"),
        ("specialist_ms", "Specialist inference", "ms"),
        ("finalization_ms", "Finalization", "ms"),
        ("approval_ms", "Waiting for decisions", "ms"),
        (
            "tool_ms",
            if turn.is_some_and(|t| t.metrics.contains_key("approval_ms")) {
                "Tool work excluding checks and approval"
            } else {
                "Tool calls incl. approval"
            },
            "ms",
        ),
        ("verification_ms", "Verification, with its own model time", "ms"),
        ("tools_succeeded", "Successful tool executions", ""),
        ("verification_tokens", "Tokens written for verification", ""),
        ("commands_nonzero", "Commands that ended with another code than 0", ""),
        ("commands_expected_nonzero", "Other exit codes that were expected", ""),
        ("tools_failed", "Failed calls", ""),
        ("tool_call_tokens", "Tool-call tokens", ""),
    ] {
        if let Some(metric) = turn.and_then(|entry| entry.metrics.get(key)) {
            metrics = metrics.push(metric_row(name, Some(metric), unit, skin));
        }
    }
    if let Some(context) = turn.and_then(|entry| entry.context.as_ref()) {
        if let Some(policy) = &context.policy {
            for (name, state) in &policy.tool_states {
                metrics = metrics.push(subtitle(format!("{name} · {state}"), skin));
            }
            for (name, reason) in &policy.unavailable_tools {
                metrics = metrics.push(subtitle(format!("{name} · {reason}"), skin));
            }
            let tool = policy.local_tool.as_deref().unwrap_or("Tool");
            let tools = match policy.tool_mode {
                Some(ToolMode::Direct) => format!("{tool} · no model request"),
                Some(ToolMode::BeforeInference) => format!("{tool} · ran before inference"),
                _ if policy.local_tool.is_some() && policy.offered_tools.is_empty() => {
                    format!("{tool} · checks the generated code")
                }
                _ if policy.offered_tools.is_empty() => "No tools offered".into(),
                _ => format!(
                    "Offered  {}",
                    policy
                        .offered_tools
                        .iter()
                        .map(String::as_str)
                        .collect::<Vec<_>>()
                        .join(", ")
                ),
            };
            metrics = metrics
                .push(subtitle(
                    if turn.is_some_and(|t| t.work.is_some()) { "Core".to_owned() } else { policy.verification.to_string() },
                    skin,
                ))
                .push(subtitle(tools, skin));
            if !policy.speed_components.is_empty() {
                metrics = metrics.push(subtitle(
                    format!(
                        "Speed  {}",
                        policy.speed_components.join(", ").replace('_', " ")
                    ),
                    skin,
                ));
            }
        }
        if let Some(route) = &context.optimization_route {
            let label = match route.as_str() {
                "greeting" => "Greeting",
                "exact_output" => "Exact output",
                "short_reply" => "Short reply",
                "simple_code" => "Simple code",
                "structured_reasoning" => "Structured reasoning",
                "constrained_optimization" => "Constrained optimization",
                "complex_code" => "Complex coding or debugging",
                "research" => "Research and verification",
                "creative" => "Creative",
                _ => "Model defaults",
            };
            metrics = metrics.push(subtitle(format!("Adaptive route  {label}"), skin));
        }
        if let Some(rationale) = &context.optimization_rationale {
            metrics = metrics.push(subtitle(rationale.as_str(), skin));
        }
        if context.effective_max_tokens > 0 {
            metrics = metrics
                .push(divider(skin))
                .push(subtitle(
                    format!(
                        "Context window  {}",
                        context.context_window.map_or("–".into(), |n| n.to_string())
                    ),
                    skin,
                ))
                .push(subtitle(
                    format!(
                        "Output budget  {} of {} requested",
                        context.effective_max_tokens, context.requested_max_tokens,
                    ),
                    skin,
                ));
            for (label, value) in [
                ("Provider allocation", context.provider_context_window),
                ("Available output", context.available_generation_tokens),
                ("Requested thinking", context.requested_reasoning_budget),
                (
                    "Sent thinking threshold",
                    context.effective_reasoning_budget,
                ),
                ("Planned answer reserve", context.answer_reserve_tokens),
            ] {
                if let Some(value) = value {
                    metrics = metrics.push(subtitle(format!("{label}  {value}"), skin));
                }
            }
            if let Some(prompt) = &context.prompt_tokens {
                metrics = metrics.push(subtitle(
                    format!(
                        "Prompt preflight  {:.0} · {}",
                        prompt.value,
                        prompt.source.label()
                    ),
                    skin,
                ));
            }
            if !context.omitted_message_ids.is_empty() {
                metrics = metrics.push(subtitle(
                    format!(
                        "{} older messages skipped · ≈{} tokens saved",
                        context.omitted_message_ids.len(),
                        context.estimated_tokens_saved
                    ),
                    skin,
                ));
            }
            for note in &context.budget_notes {
                metrics = metrics.push(subtitle(note.as_str(), skin));
            }
        }
        if !context.provider_parameters.is_empty() {
            metrics = metrics.push(subtitle("Sent to provider", skin));
            for (key, value) in &context.provider_parameters {
                metrics = metrics.push(text(format!("{key}  {value}")).size(13));
            }
        }
    } else if let Some(limit) = app.model().and_then(|model| model.context) {
        metrics = metrics.push(subtitle(format!("Context window  {limit}"), skin));
    }
    let padded = container(metrics).width(Fill).padding(iced::Padding {
        top: if app.reduced() {
            0.0
        } else {
            app.panel_motion.interpolate(18.0, 0.0, app.now)
        },
        right: 13.0,
        ..iced::Padding::ZERO
    });
    container(scrollable(padded).height(Fill))
        .height(Fill)
        .width(if app.width >= INSPECTOR_DOCK_WIDTH {
            Length::Fixed(362.0)
        } else {
            Fill
        })
        .padding(16)
        .style(move |_| flat(skin.panel, 0.0))
        .into()
}

pub fn web_run(run: &crate::domain::ToolRun) -> bool {
    matches!(run.name.as_str(), "web_search" | "read_page")
}

fn pages(run: &crate::domain::ToolRun) -> impl Iterator<Item = &str> {
    run.inputs
        .as_ref()
        .and_then(|v| v.get("pages")?.as_array())
        .into_iter()
        .flatten()
        .filter_map(|v| v.as_str())
}

/// What a web tool is doing at this moment.
fn web_status(runs: &[crate::domain::ToolRun]) -> Option<String> {
    let run = runs
        .iter()
        .rev()
        .find(|r| web_run(r) && r.status.as_deref() == Some("running"))?;
    if run.name == "read_page" {
        let mut sites: Vec<_> = pages(run).map(site).collect();
        sites.dedup();
        return Some(format!("Reading {}", sites.join(", ")));
    }
    let query = run.inputs.as_ref()?.get("query")?.as_str()?;
    Some(format!("Searching the web  ·  {}", ellipsize(query, 60)))
}

fn web_summary(runs: &[crate::domain::ToolRun]) -> String {
    let searched = runs.iter().any(|r| r.name == "web_search" && r.ok);
    let mut read: Vec<_> = runs.iter().filter(|r| r.ok).flat_map(pages).collect();
    read.sort_unstable();
    read.dedup();
    let read = match read.len() {
        0 => None,
        1 => Some("1 page".to_owned()),
        n => Some(format!("{n} pages")),
    };
    match (searched, read) {
        (true, Some(read)) => format!("Searched the web and opened {read}"),
        (true, None) => "Searched the web".into(),
        (false, Some(read)) => format!("Opened {read}"),
        (false, None) => "Web access did not work".into(),
    }
}

/// Results as a short list. The full text stays under the raw output.
pub fn web_results(value: &serde_json::Value) -> String {
    let mut lines: Vec<String> = value["note"]
        .as_str()
        .map(str::to_owned)
        .into_iter()
        .collect();
    for source in value["sources"].as_array().into_iter().flatten() {
        let field = |name: &str| source[name].as_str().unwrap_or_default();
        let title = if field("title").is_empty() {
            site(field("url"))
        } else {
            field("title")
        };
        lines.push(format!(
            "{}. {title}  ·  {}",
            source["id"],
            if field("error").is_empty() {
                site(field("url"))
            } else {
                field("error")
            }
        ));
    }
    lines.join("\n")
}

/// Web addresses linked in a reply, once per page, in order.
fn cited(content: &str) -> Vec<&str> {
    let mut links = Vec::new();
    for rest in content.split("](").skip(1) {
        if let Some((link, _)) = rest.split_once(')')
            && link.starts_with("https://")
            && !links.contains(&link)
            && links.len() < 8
        {
            links.push(link);
        }
    }
    links
}

#[test]
fn web_activity_reads_naturally_and_links_are_safe() {
    let run = |name: &str, status: &str, inputs| -> crate::domain::ToolRun {
        serde_json::from_value(serde_json::json!({"name":name,"ok":status=="succeeded","status":status,"output":"","inputs":inputs})).unwrap()
    };
    let search = |s: &str| run("web_search", s, serde_json::json!({"query":"rust release"}));
    let read = |s: &str| {
        run(
            "read_page",
            s,
            serde_json::json!({"pages":["https://www.a.com/x","https://b.org"]}),
        )
    };
    assert_eq!(
        web_status(&[search("running")]).unwrap(),
        "Searching the web  ·  rust release"
    );
    assert_eq!(
        web_status(&[search("succeeded"), read("running")]).unwrap(),
        "Reading a.com, b.org"
    );
    assert!(web_status(&[search("succeeded")]).is_none());
    assert_eq!(
        web_summary(&[search("succeeded"), read("succeeded")]),
        "Searched the web and opened 2 pages"
    );
    assert_eq!(web_summary(&[search("failed")]), "Web access did not work");
    assert_eq!(
        cited(
            "A [a.com](https://www.a.com/x). B [a.com](https://www.a.com/x) [f](file:///c:/) [b](https://b.org/q)"
        ),
        ["https://www.a.com/x", "https://b.org/q"]
    );
    use crate::app::browsable;
    assert_eq!(
        browsable("https://a.com/x y").as_deref(),
        Some("https://a.com/x%20y")
    );
    for bad in [
        "file:///c:/windows/system32/calc.exe",
        "javascript:alert(1)",
        "ms-settings:",
        "C:\\x.exe",
        "",
    ] {
        assert!(browsable(bad).is_none(), "{bad}");
    }
}

fn approval_scope(app: &CoreApp, run: &crate::domain::ToolRun) -> String {
    let scope = match run.name.as_str() {
        "workspace" => "Use stored virtual files in this chat. Code runs inside local WASI",
        "python" => {
            "Run code and applicable tests in local WASI with virtual files, no network and 128 MiB guest memory"
        }
        "run_command" => "Run this PowerShell command on this PC with your rights",
        "write_file" | "edit_file" => "Change this file. Core keeps the original so you can undo it",
        "read_file" | "list_files" | "find_files" | "search_text" => "Read this place. It can hold passwords or keys",
        "web_search" => "Send these words to the search engine",
        "read_page" => "Load the shown address from this PC",
        _ => "Send the shown arguments to the named service",
    };
    format!(
        "{scope}. One request only. Approval expires after {}.{}",
        if app.in_core() { "15 minutes" } else { "90 seconds" },
        run.timeout_seconds
            .map(|s| format!(" Tool limit {s} s."))
            .unwrap_or_default()
    )
}
fn tool_fields(value: &serde_json::Value) -> String {
    use serde_json::Value;
    let Some(fields) = value.as_object() else {
        return value
            .as_str()
            .map(str::to_owned)
            .unwrap_or_else(|| value.to_string());
    };
    fields
        .iter()
        .filter_map(|(key, item)| {
            let value = match item {
                Value::Null => return None,
                Value::Bool(false) if key == "truncated" => return None,
                Value::String(value) if value.is_empty() => return None,
                Value::Array(values) if values.is_empty() => return None,
                Value::Object(values) if values.is_empty() => return None,
                Value::String(value) => value.trim_end().to_owned(),
                Value::Object(_) if key == "verification" => return None,
                value => serde_json::to_string_pretty(value).unwrap_or_default(),
            };
            let label = match key.as_str() {
                "code" => "Code".into(),
                "stdout" => "Standard output (stdout)".into(),
                "stderr" => "Standard error stream (stderr)".into(),
                "exit_code" => "Exit code".into(),
                key => key.replace('_', " "),
            };
            Some(format!("{label}\n{value}"))
        })
        .collect::<Vec<_>>()
        .join("\n\n")
}

fn metric_row<'a>(
    label: &'a str,
    metric: Option<&Metric>,
    unit: &str,
    skin: Skin,
) -> Element<'a, Message> {
    let value = metric.map_or_else(
        || "–".into(),
        |metric| match unit {
            "ms" if metric.value >= 1000.0 => format!("{:.2} s", metric.value / 1000.0),
            "ms" => format!("{:.0} ms", metric.value),
            "t/s" | "%" => format!("{:.1} {unit}", metric.value),
            _ => format!("{:.0}", metric.value),
        },
    );
    column![
        row![subtitle(label, skin).width(Fill), text(value).size(13)].align_y(Alignment::Center),
        metric.map(|metric| text(metric.source.label()).size(12).color(skin.muted)),
    ]
    .spacing(2)
    .width(Fill)
    .into()
}

fn ellipsize(value: &str, limit: usize) -> Cow<'_, str> {
    value.char_indices().nth(limit).map_or_else(
        || Cow::Borrowed(value),
        |(index, _)| Cow::Owned(format!("{}…", &value[..index])),
    )
}

fn task_workspace<'a>(
    app: &'a CoreApp,
    run: uuid::Uuid,
    data: &'a crate::domain::Artifact,
    skin: Skin,
) -> Element<'a, Message> {
    let ready = app.settings_editable();
    let tab = app.workspace_tab;
    let quantity = |n: usize, unit: &str| format!("{n} {unit}{}", if n == 1 { "" } else { "s" });
    let short = |id: &str| id.chars().take(8).collect::<String>();
    let current = data.events.iter().rev().find(|e| e.sha256 == data.revision);
    let status = match current.map(|e| e.status.as_str()) {
        Some("verified") => "Supplied tests passed",
        Some("failed") => "Check failed",
        Some("syntax_checked") => "Syntax only",
        Some("executed") => "Executed",
        Some("partially_verified") => "Partial check",
        _ => "Unchecked",
    };
    let header = row![
        column![
            text("Task workspace").font(semibold()).size(24),
            subtitle(
                format!(
                    "Revision {}   ·   {}   ·   {}",
                    short(&data.revision),
                    status,
                    quantity(data.files.len(), "file")
                ),
                skin
            )
        ]
        .spacing(4)
        .width(Fill),
        action(
            "Back to chat",
            Some(Message::Escape),
            skin,
            ButtonLook::Line
        )
    ]
    .align_y(Alignment::Center);
    let mut tabs = row![].spacing(6);
    for name in ["Files", "Changes", "Passing", "Checks", "Requirements"] {
        if matches!(name, "Changes" | "Passing") && data.passing.is_none() {
            continue;
        }
        let label = match name {
            "Changes" => format!("Changes ({})", data.changes.len()),
            "Checks" => format!("Checks ({})", data.events.len()),
            "Requirements" => format!(
                "Requirements ({}/{})",
                data.reviewed.len(),
                data.criteria.len()
            ),
            _ => name.to_string(),
        };
        tabs = tabs.push(action(
            label,
            Some(Message::TaskTab(name, 0)),
            skin,
            if tab == name {
                ButtonLook::Selected
            } else {
                ButtonLook::Quiet
            },
        ));
    }
    let code = |source: &'a String| {
        container(
            text(source)
                .font(Font::MONOSPACE)
                .size(14)
                .wrapping(text::Wrapping::WordOrGlyph),
        )
        .padding(16)
        .width(Fill)
        .style(move |_| panel(skin, skin.panel, 12.))
    };
    let mut body = column![text(&data.remaining).size(16)].spacing(14);
    match tab {
        "Checks" => {
            if data.events.is_empty() {
                body = body.push(subtitle("No checks recorded for this run.", skin));
            }
            for e in data.events.iter().rev() {
                let same = e.sha256 == data.revision;
                let color = if !same {
                    skin.muted
                } else if e.status == "failed" {
                    skin.bad
                } else if e.status == "verified" {
                    skin.good
                } else {
                    skin.ink
                };
                body = body.push(
                    column![
                        text(format!(
                            "#{}   {}   ·   {} {}",
                            e.attempt,
                            e.status,
                            if same { "Current" } else { "Earlier" },
                            short(&e.sha256)
                        ))
                        .color(color)
                        .size(16)
                        .font(semibold()),
                        subtitle(
                            format!("{}   ·   {:.0} ms", e.provenance, e.duration_ms),
                            skin
                        ),
                        code(&e.detail)
                    ]
                    .spacing(6),
                );
            }
            if let Some(tests) = &data.tests {
                body = body
                    .push(row![
                        text("Attached tests").size(18).width(Fill),
                        action(
                            "Copy tests",
                            Some(Message::CopyCode(tests.clone())),
                            skin,
                            ButtonLook::Line
                        )
                    ])
                    .push(code(tests));
            }
        }
        "Requirements" => {
            body=body.push(subtitle("Review marks belong to this revision. To associate a supplied test with an item, add a separate comment such as # R1 in the attached tests. Suite results do not prove individual coverage.",skin));
            for (i, item) in data.criteria.iter().enumerate() {
                let done = data.reviewed.contains(&i);
                let tag = format!("# R{}", i + 1);
                let linked = data
                    .tests
                    .as_deref()
                    .is_some_and(|tests| tests.lines().any(|l| l.trim() == tag));
                let evidence = match current {
                    Some(e) if linked && e.provenance == "user" => format!(
                        "Linked to supplied suite · check {} · {} · {}",
                        e.attempt,
                        status,
                        short(&e.sha256)
                    ),
                    Some(e) if e.provenance == "model" => {
                        format!("Model check {} · independent coverage unknown", e.attempt)
                    }
                    _ if linked => "Linked · no current supplied check".to_owned(),
                    _ => "No linked independent evidence".to_owned(),
                };
                body = body.push(subtitle(format!("R{}   ·   {evidence}", i + 1), skin));
                body = body.push(divider(skin)).push(
                    row![
                        text(item)
                            .size(16)
                            .width(Fill)
                            .wrapping(text::Wrapping::WordOrGlyph),
                        action(
                            if done { "Reviewed" } else { "Mark reviewed" },
                            ready.then_some(Message::ReviewItem(i, !done)),
                            skin,
                            if done {
                                ButtonLook::Selected
                            } else {
                                ButtonLook::Line
                            }
                        )
                    ]
                    .align_y(Alignment::Center)
                    .spacing(12),
                );
            }
        }
        _ => {
            let files = match tab {
                "Changes" => &data.changes,
                "Passing" => data.passing.as_ref().unwrap_or(&data.files),
                _ => &data.files,
            };
            if tab == "Changes" {
                body = body.push(subtitle(
                    if files.is_empty() {
                        "Identical to the last passing snapshot."
                    } else {
                        "Last passing snapshot → current files"
                    },
                    skin,
                ));
            }
            if tab == "Passing" {
                body=body.push(subtitle("The last version that passed the supplied checks.",skin));
            }
            if let Some((name, source)) = files.iter().nth(app.file_index) {
                if files.len() > 1 {
                    let mut buttons = row![].spacing(6);
                    for (i, label) in files.keys().enumerate() {
                        buttons = buttons.push(action(
                            label.as_str(),
                            Some(Message::TaskTab(tab, i)),
                            skin,
                            if i == app.file_index {
                                ButtonLook::Selected
                            } else {
                                ButtonLook::Line
                            },
                        ));
                    }
                    body = body.push(buttons.wrap());
                }
                body = body
                    .push(
                        row![
                            column![
                                text(name).font(semibold()).size(18),
                                subtitle(
                                    format!(
                                        "{}   ·   {}",
                                        quantity(source.lines().count(), "line"),
                                        quantity(source.len(), "byte")
                                    ),
                                    skin
                                )
                            ]
                            .spacing(3)
                            .width(Fill),
                            action(
                                if tab == "Changes" {
                                    "Copy diff"
                                } else {
                                    "Copy file"
                                },
                                Some(Message::CopyCode(source.clone())),
                                skin,
                                ButtonLook::Line
                            )
                        ]
                        .align_y(Alignment::Center),
                    )
                    .push(
                        if tab == "Changes" && source.lines().take(401).count() <= 400 {
                            let mut lines = column![].spacing(2);
                            for line in source.lines() {
                                let color = if line.starts_with("@@")
                                    || line.starts_with("--- ")
                                    || line.starts_with("+++ ")
                                    || line.starts_with("\\ ")
                                {
                                    skin.muted
                                } else if line.starts_with('+') {
                                    skin.good
                                } else if line.starts_with('-') {
                                    skin.bad
                                } else {
                                    skin.ink
                                };
                                lines = lines.push(
                                    text(line)
                                        .font(Font::MONOSPACE)
                                        .size(14)
                                        .color(color)
                                        .wrapping(text::Wrapping::WordOrGlyph),
                                );
                            }
                            container(lines)
                                .width(Fill)
                                .padding(16)
                                .style(move |_| panel(skin, skin.panel, 12.))
                        } else {
                            code(source)
                        },
                    );
            }
        }
    }
    let footer = row![
        action(
            "Export ZIP",
            ready.then_some(Message::ExportArtifact(run)),
            skin,
            ButtonLook::Line
        )
    ]
    .spacing(8)
    .wrap();
    let page = column![
        header,
        tabs.wrap(),
        divider(skin),
        scrollable(container(body).padding([6, 14]).width(Fill))
            .id("task-body")
            .height(Fill),
        app.error.as_ref().map(|e| text(e).color(skin.bad)),
        (!app.transfer_path.is_empty())
            .then(|| subtitle(format!("Saved to {}", app.transfer_path), skin)),
        app.notice.as_deref().map(|notice| subtitle(notice, skin)),
        divider(skin),
        footer
    ]
    .spacing(14)
    .padding(if app.width < 660. { 14 } else { 26 })
    .max_width(1020);
    container(page).center_x(Fill).height(Fill).into()
}

fn source_reader<'a>(
    app: &'a CoreApp,
    doc: &'a crate::domain::Source,
    skin: Skin,
) -> Element<'a, Message> {
    const PAGE: usize = 3600;
    let query = app.source_query.trim().to_lowercase();
    let total = doc.body.chars().count();
    let count = if query.is_empty() {
        total.div_ceil(PAGE)
    } else {
        app.source_matches.len()
    };
    let i = app.source_page.min(count.saturating_sub(1));
    let (start, end) = if query.is_empty() {
        let a = doc
            .body
            .char_indices()
            .nth(i * PAGE)
            .map_or(doc.body.len(), |v| v.0);
        (a, a)
    } else {
        app.source_matches.get(i).copied().unwrap_or((0, 0))
    };
    let offset = doc.body[..start].chars().count();
    let after = &doc.body[end..];
    let tail = after.char_indices().nth(PAGE).map_or(after.len(), |v| v.0);
    let before = &doc.body[..start];
    let prefix = before.char_indices().rev().nth(109).map_or(0, |v| v.0);
    let body: Element<'a, Message> = if count == 0 {
        subtitle("No matching text. Try a shorter phrase.", skin).into()
    } else if query.is_empty() {
        text(&after[..tail])
            .size(16)
            .line_height(1.55)
            .wrapping(text::Wrapping::WordOrGlyph)
            .into()
    } else {
        let parts: Vec<text::Span<'a, ()>> = vec![
            text::Span::new(&before[prefix..]).color(skin.muted),
            text::Span::new(&doc.body[start..end])
                .color(skin.accent_ink)
                .background(skin.accent),
            text::Span::new(&after[..tail]),
        ];
        rich_text(parts)
            .size(16)
            .line_height(1.55)
            .wrapping(text::Wrapping::WordOrGlyph)
            .into()
    };
    let kind = if doc.shared { "Project" } else { "Chat" };
    let title = if doc.kind == "memory" {
        "Saved preference"
    } else {
        "Source preview"
    };
    let content = column![
        row![
            text(title).size(22).font(semibold()).width(Fill),
            action(
                "Back to chat",
                Some(Message::Escape),
                skin,
                ButtonLook::Line
            )
        ]
        .align_y(Alignment::Center),
        text(&doc.name)
            .size(18)
            .wrapping(text::Wrapping::WordOrGlyph),
        subtitle(
            if doc.partial() {
                format!("{kind}   ·   Loading the rest of the text…")
            } else {
                format!(
                    "{kind}   ·   {}{total} characters   ·   Stored on this device",
                    doc.pages
                        .map(|n| format!("{n} pages   ·   "))
                        .unwrap_or_default()
                )
            },
            skin
        ),
        (!doc.note.is_empty()).then(|| subtitle(doc.note.as_str(), skin)),
        row![
            input(skin, "Find in text", &app.source_query)
                .id("source-query")
                .on_input(Message::SourceQuery)
                .width(Fill),
            (!query.is_empty()).then(|| action(
                "Clear",
                Some(Message::SourceQuery(String::new())),
                skin,
                ButtonLook::Quiet
            ))
        ]
        .spacing(6),
        divider(skin),
        scrollable(container(body).width(Fill).padding([6, 16]))
            .id("source-reader")
            .height(Fill),
        divider(skin),
        app.notice.as_deref().map(|n| subtitle(n, skin)),
        row![
            action(
                "Previous",
                i.checked_sub(1).map(Message::SourcePage),
                skin,
                ButtonLook::Line
            ),
            subtitle(
                if count == 0 {
                    "0 results".into()
                } else {
                    format!(
                        "{} {} of {}   ·   Offset {offset}",
                        if query.is_empty() { "Page" } else { "Match" },
                        i + 1,
                        count
                    )
                },
                skin
            ),
            action(
                "Next",
                (i + 1 < count).then_some(Message::SourcePage(i + 1)),
                skin,
                ButtonLook::Line
            ),
            action(
                "Copy all",
                Some(Message::CopySource(doc.id)),
                skin,
                ButtonLook::Selected
            )
        ]
        .spacing(10)
        .align_y(Alignment::Center)
        .wrap()
    ]
    .spacing(12)
    .max_width(880)
    .padding(if app.width < 620. { 16 } else { 28 });
    container(content).center_x(Fill).height(Fill).into()
}
