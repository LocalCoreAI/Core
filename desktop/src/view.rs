use std::borrow::Cow;

use iced::{
    Alignment, Color, Element, Fill, Font, Length, Theme, border,
    keyboard::{Key, key::Named},
    widget::{
        Space, button, column, container, markdown, pick_list, pin, rich_text, row, scrollable,
        text, text_editor, text_input, tooltip,
    },
};

use crate::update::State;
use crate::{
    app::{
        COMPOSER, CoreApp, Message, Presented, SEARCH_HISTORY, SELECT_TEXT, SetupTab, TRANSCRIPT,
        TokenLimit,
    },
    domain::{
        ContextPolicy, Effort, Metric, Optimization, Role, Status, ToolMode, Verbosity,
        Verification,
    },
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
struct Skin {
    base: Color,
    panel: Color,
    surface: Color,
    hover: Color,
    line: Color,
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
                line: rgb(208, 208, 203),
                ink: rgb(23, 23, 22),
                muted: rgb(82, 82, 79),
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
                    skin.line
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
        text(label).size(12).color(Color::WHITE),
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
                subtitle(approval_scope(run), skin),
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
                if std::env::var("CORE_NETWORK").as_deref() == Ok("offline") {
                    "Local workspace · Offline"
                } else {
                    "Local workspace"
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
    if app.inspector_open && app.inspector_settings && app.settings.is_some() {
        return inspector(app, skin);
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
text_editor(&app.instructions).placeholder("Add conventions, constraints or goals…").height(105).padding(12).on_action(Message::Instructions).style(move |_,status|text_editor::Style{background:skin.surface.into(),border:border::rounded(10).width(1).color(if matches!(status,text_editor::Status::Focused{..}){skin.accent}else{skin.line}),placeholder:skin.muted,value:skin.ink,selection:skin.accent_bg}),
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

fn history_list(app: &CoreApp, skin: Skin, dialog: bool) -> iced::widget::Column<'_, Message> {
    let available = app.connected() && !app.busy() && !app.switching();
    let mut history = column![].spacing(1).width(Fill);
    let query = if dialog {
        app.history_query.trim().to_lowercase()
    } else {
        String::new()
    };
    if dialog && (app.searching || !app.hits.is_empty()) {
        history = history.push(
            container(subtitle(
                if app.searching {
                    "Searching messages…".to_owned()
                } else if app.hits.len() == 1 {
                    "1 chat with matching text".to_owned()
                } else {
                    format!(
                        "{}{} chats with matching text",
                        app.hits.len(),
                        if app.hits.len() == 100 { "+" } else { "" }
                    )
                },
                skin,
            ))
            .padding([4, 12]),
        );
    }
    let first = if dialog {
        app.search_result()
    } else {
        app.selected
    };
    let mut any = false;
    let today = crate::day::today();
    for pinned in [true, false] {
        let mut group = String::new();
        for item in app.conversations.iter().filter(|c| {
            c.archived == (dialog && app.archived)
                && c.project_id == app.project.as_ref().map(|p| p.id)
                && app.is_favorite(c.id) == pinned
                && (query.is_empty()
                    || c.title.to_lowercase().contains(&query)
                    || app.hits.contains_key(&c.id))
        }) {
            let date = if pinned {
                "Pinned".into()
            } else {
                crate::day::heading(&item.updated_at, today).unwrap_or_else(|| "Recents".into())
            };
            if date != group {
                history = history.push(
                    container(text(date.clone()).size(13).font(semibold()).color(skin.muted))
                        .padding([11, 12]),
                );
                group = date;
                any = true;
            }
            let selected = first == Some(item.id);
            let hit = if dialog { app.hits.get(&item.id) } else { None };
            let chat_button = button(column![
                container(
                    text(if app.has_draft(item.id) {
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
            .on_press_maybe(available.then_some(Message::Open(item.id)))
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
    if !any && !(dialog && app.searching) {
        history = history.push(
            container(subtitle(
                if !query.is_empty() {
                    "No matches"
                } else if app.checking {
                    "Loading chats…"
                } else {
                    if app.connected() {
                        if dialog && app.archived {
                            "No archived chats"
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
            text(shortcut).size(12)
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
    let menu: Element<Message> = if app.search_open {
        let scope = app
            .project
            .as_ref()
            .map_or("Personal chats", |p| p.name.as_str());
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
                            "Search active chats"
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
            - 234.)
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
    let alpha = if app.search_open { 0.6 } else { 0.08 };
    let dismiss = iced::widget::mouse_area(
        container(Space::new())
            .width(Fill)
            .height(Fill)
            .style(move |_| flat(Color::BLACK.scale_alpha(alpha), 0.)),
    )
    .on_press(Message::ClosePopup);
    iced::widget::stack![body, iced::widget::opaque(dismiss), menu].into()
}
fn sidebar(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let available = app.connected() && !app.busy() && !app.switching();
    let history = history_list(app, skin, false);
    let top = row![
        container(text("Chats").size(18).font(semibold())).padding([0, 11]),
        Space::new().width(Fill),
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
            available.then_some(Message::Create),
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
        Space::new().height(5),
        history,
    ]
    .spacing(3);
    container(
        column![
            top,
            (app.busy() && app.width < 740.)
                .then(|| app.notice.map(|n| subtitle(n, skin)))
                .flatten(),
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
                    |n| format!("Qwen 4 · {}K", n / 1024),
                )
            } else {
                ellipsize(&m.id, 20).into_owned()
            }
        });
        let ready = !app.checking
            && !matches!(app.engine_state.as_str(), "loading" | "restarting")
            && app.provider.as_ref().is_some_and(|p| p.online)
            && app.model().is_some();
        let mut name =
            row![icon("\u{e950}", 16.).color(if ready { skin.ink } else { skin.muted })]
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

fn update_settings(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let mut body = column![text("Updates").size(19).font(semibold())].spacing(12);
    if !app.updatable {
        return body
            .push(subtitle(
                "This copy was not installed with Setup, so it cannot update itself.",
                skin,
            ))
            .into();
    }
    body = body.push(
        row![
            column![
                text("Automatic updates").size(16),
                subtitle(
                    "Checks GitHub when Core opens and every six hours, then downloads new versions. You choose when to restart. This also runs in Offline mode. GitHub sees your IP address and Core version. No chats or settings are sent.",
                    skin
                )
            ]
            .spacing(5)
            .width(Fill),
            iced::widget::toggler(app.updates() == Some(true))
                .on_toggle(Message::Updates)
                .size(21)
        ]
        .spacing(18)
        .align_y(Alignment::Center),
    );
    let ready = matches!(app.update, State::Ready(_));
    let (status, color) = match &app.update {
        State::Idle => ("Not checked yet.".into(), skin.muted),
        State::Checking => ("Checking GitHub…".into(), skin.muted),
        State::Current => ("You have the latest version.".into(), skin.muted),
        State::Downloading(offer) => (format!("Downloading Core {}…", offer.version), skin.muted),
        State::Ready(offer) if app.can_restart() => (
            format!("Core {} is downloaded and verified.", offer.version),
            skin.ink,
        ),
        State::Ready(offer) => (
            format!(
                "Core {} is ready. Finish or stop the current work first.",
                offer.version
            ),
            skin.ink,
        ),
        State::Failed(error) => (error.clone(), skin.bad),
    };
    let next = if ready {
        action(
            "Restart and update",
            app.can_restart().then_some(Message::InstallUpdate),
            skin,
            ButtonLook::Primary,
        )
    } else {
        action(
            "Check now",
            (!matches!(app.update, State::Checking | State::Downloading(_)))
                .then_some(Message::CheckUpdate),
            skin,
            ButtonLook::Line,
        )
    };
    body = body.push(
        row![text(status).size(14).color(color).width(Fill), next]
            .spacing(18)
            .align_y(Alignment::Center),
    );
    if let State::Ready(offer) | State::Downloading(offer) = &app.update
        && !offer.notes.trim().is_empty()
    {
        // Plain text: notes come from the network and need no links or images here.
        let notes = offer.notes.replace("**", "").replace('`', "");
        body = body.push(
            container(
                column![
                    text(format!("What’s new in {}", offer.version)).font(semibold()),
                    text(ellipsize(notes.trim(), 1500).to_string()).size(14)
                ]
                .spacing(8),
            )
            .padding(14)
            .width(Fill)
            .style(move |_| panel(skin, skin.surface, 10.)),
        );
    }
    body.into()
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
    let agent = app
        .settings
        .as_ref()
        .is_some_and(|s| s.verification == Verification::Local);
    let has_file = app.include_sources && app.sources.iter().any(|d| d.kind == "file");
    let intro = text(if app.busy() {
        "Preparing your request…".to_string()
    } else if has_file {
        "What would you like to find?".to_owned()
    } else if agent {
        "What should we build?".to_owned()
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
    } else if agent && app.suggestions == 0 {
        [
            ("", "Build", "Build a Python script that "),
            ("", "Test", "Run tests in the workspace for "),
            (
                "",
                "Review",
                "Review this design for risks and trade-offs:\n",
            ),
            ("", "Plan", "Make a step-by-step implementation plan for "),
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
            .on_press_maybe((!app.busy() && !app.switching()).then_some(Message::UsePrompt(prompt)))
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
    let empty = app.composer.text().is_empty() && !app.busy() && app.listening.is_none();

    let progress = if app.reduced() {
        1.
    } else {
        app.entrance.interpolate(0., 1., app.now)
    };
    let stage = column![
        (!compact).then(|| container(core_mark(skin, 1.12, progress))
            .center_x(Fill)
            .center_y(42)),
        (!expanded).then(|| container(intro).padding([0, 20])),
        composer(app, skin, false),
        (!compact).then(|| {
            if empty {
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
        if expanded || !empty {
            CHAT_WIDTH + 36.
        } else {
            815.
        }
    } else {
        815. + 72.
            * app
                .send_motion
                .interpolate(0., 1., app.now)
                .max(app.source_motion.interpolate(0., 1., app.now))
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
        timeline = timeline.push(turn(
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
            column![container(bubble).align_right(Fill), Space::new().height(35)].width(Fill),
            container(actions).align_right(Fill).align_bottom(Fill),
        );
    }
    let running = answer.status == Status::Running;
    let mut content = column![].spacing(10).width(Fill);
    if let Some(ctx) = answer.context.as_ref().filter(|ctx| !ctx.steps.is_empty()) {
        let open = app.plans.contains(&answer.id);
        let toggle = action(
            if open {
                "Hide plan".to_string()
            } else {
                format!("Task plan   ·   {} steps", ctx.steps.len())
            },
            Some(Message::Plan(answer.id)),
            skin,
            ButtonLook::Quiet,
        );
        let mut plan = column![toggle].spacing(6);
        if open {
            for (i, step) in ctx.steps.iter().enumerate() {
                let ran = |ops: &[&str]| {
                    answer.tool_runs.iter().any(|run| {
                        run.name == "workspace"
                            && run.ok
                            && run
                                .inputs
                                .as_ref()
                                .and_then(|v| v.get("operation")?.as_str())
                                .is_some_and(|op| ops.contains(&op))
                    })
                };
                let observed = match step.kind.as_str() {
                    "source" => "Included",
                    "inspect" if ran(&["read", "search"]) => "Read",
                    "edit" if ran(&["write", "patch"]) => "Changed",
                    "draft"
                        if answer.tool_runs.iter().any(|r| {
                            r.name == "python"
                                && r.inputs.as_ref().and_then(|v| v.get("code")).is_some()
                        }) =>
                    {
                        "Code proposed"
                    }
                    "draft"
                        if answer
                            .verification_report
                            .as_ref()
                            .is_some_and(|v| v.candidate.is_some()) =>
                    {
                        "Captured"
                    }
                    "check" => match answer.verification_report.as_ref() {
                        Some(v) if v.status == "verified" => "Tests passed",
                        Some(v) if v.status == "failed" => "Failed",
                        Some(v) if v.status == "partially_verified" => "Partial",
                        _ if answer.tool_runs.iter().any(|r| r.approval.is_some()) => {
                            "Awaiting approval"
                        }
                        _ if answer
                            .tool_runs
                            .last()
                            .is_some_and(|r| r.error_code.as_deref() == Some("denied")) =>
                        {
                            "Declined"
                        }
                        Some(v) if matches!(v.method.as_str(), "compile" | "lint") => "Syntax only",
                        _ if running => "Pending",
                        _ => "Unchecked",
                    },
                    "answer"
                        if answer.status == Status::Complete
                            && !answer.content.is_empty()
                            && answer.finish_reason.as_deref() != Some("length") =>
                    {
                        "Answered"
                    }
                    _ if running => "Pending",
                    _ => "Unconfirmed",
                };
                plan = plan.push(
                    row![
                        text(format!("{}.  {}", i + 1, step.label))
                            .size(14)
                            .width(Fill),
                        text(observed).size(14).color(match observed {
                            "Tests passed" => skin.good,
                            "Failed" => skin.bad,
                            _ => skin.muted,
                        })
                    ]
                    .spacing(10),
                );
            }
        }
        content = content.push(if open {
            container(plan)
                .width(Fill)
                .padding(12)
                .style(move |_| panel(skin, skin.panel, 10.))
        } else {
            container(plan)
        });
    }
    if running {
        content = content.push(
            row![
                dots(app, skin),
                subtitle(
                    if answer.tool_runs.iter().any(|t| t.approval.is_some()) {
                        "Waiting for your approval"
                    } else if !answer.content.is_empty() {
                        "Responding"
                    } else if answer.reasoning.is_empty() {
                        "Starting"
                    } else {
                        "Thinking"
                    },
                    skin
                )
            ]
            .spacing(9)
            .align_y(Alignment::Center),
        );
    }
    if !running && !answer.reasoning.is_empty() {
        let open = app.reasoning_open.contains(&answer.id);
        let toggle = action(
            if open {
                "Hide reasoning"
            } else {
                "Show reasoning"
            },
            Some(Message::ToggleReasoning(answer.id)),
            skin,
            ButtonLook::Line,
        )
        .padding([3, 8]);
        if open {
            let mut sections = column![toggle].spacing(4).width(Fill);
            let reason = render_text(app, entry, true, skin);
            sections = sections.push(container(reason).padding([2, 10]).width(Fill));
            if !running {
                sections = sections.push(
                    row![
                        action(
                            "Copy reasoning",
                            Some(Message::Copy(answer.id, true)),
                            skin,
                            ButtonLook::Quiet
                        ),
                        action(
                            "Select reasoning",
                            Some(Message::Select(answer.id, true)),
                            skin,
                            ButtonLook::Quiet
                        ),
                    ]
                    .spacing(3),
                );
            }
            content = content.push(
                container(sections)
                    .padding(5)
                    .width(Fill)
                    .style(move |_| panel(skin, skin.surface, 8.0)),
            );
        } else {
            content = content.push(toggle);
        }
    }
    if !answer.content.is_empty() {
        content = content.push(render_text(app, entry, false, skin));
    } else if running && answer.metrics.contains_key("tool_calls") {
        content = content.push(subtitle("Preparing the answer with the tool result…", skin));
    } else if answer.status == Status::Complete && answer.finish_reason.as_deref() != Some("length")
    {
        content = content.push(subtitle("The model returned no visible answer.", skin));
    }
    if let Some(ctx) = &answer.context {
        for note in &ctx.budget_notes {
            if let Some(refs) = note.strip_prefix("Reference excerpts: ") {
                content = content.push(subtitle(format!("Sources  ·  {refs}"), skin));
            }
        }
    }
    if let Some(error) = &answer.error {
        content = content.push(text(error.as_str()).size(13).color(skin.bad));
    }
    if answer.status == Status::Cancelled {
        content = content.push(subtitle("Generation stopped.", skin));
    }
    if answer.finish_reason.as_deref() == Some("length") {
        let reason = if answer.content.is_empty() && !answer.reasoning.is_empty() {
            "The output limit was reached during reasoning."
        } else if answer.content.is_empty() {
            "The output limit was reached before a visible answer."
        } else {
            "The output limit was reached. The reply may be incomplete."
        };
        content = content.push(text(reason).size(13).color(skin.accent));
        if latest {
            content = content.push(action(
                "Continue answer",
                app.may_generate().then_some(Message::Continue),
                skin,
                ButtonLook::Line,
            ));
        }
    }
    let verification = answer.verification_report.as_ref();
    if !running && answer.has_artifact {
        content = content.push(subtitle("Virtual files saved in this chat’s local database. Export makes a separate ZIP. Attaching switches to Core mode and loads a snapshot. Describe the change or add independent tests, then send.",skin)).push(
            row![
                action(
                    "View workspace",
                    app.settings_editable()
                        .then_some(Message::InspectTask(answer.id)),
                    skin,
                    ButtonLook::Primary
                ),
                action(
                    "Attach to Core draft",
                    (app.settings_editable() && app.edit.is_none())
                        .then_some(Message::Resume(Some(answer.id), false)),
                    skin,
                    ButtonLook::Selected
                ),
                action(
                    "Export code and checks (.zip)",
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
    let latest_run = answer.tool_runs.last();
    if latest_run.is_some() || verification.is_some() {
        let active = latest_run.filter(|run| {
            running
                && (run.status.as_deref() == Some("running")
                    || run.activity.as_deref() == Some("Correcting the implementation"))
        });
        let label = if let Some(run) = active {
            run.activity
                .as_deref()
                .or(run.display_name.as_deref())
                .unwrap_or(&run.name)
        } else {
            match verification.map(|report| report.status.as_str()) {
                Some("verified") => "Supplied suite passed · see checks for scope",
                Some("partially_verified")
                    if verification.is_some_and(|r| r.method == "window_simulation") =>
                {
                    "Ran in a simulated window · looks not checked"
                }
                Some("partially_verified")
                    if verification.and_then(|report| report.provenance.as_deref())
                        == Some("none") =>
                {
                    "Python ran · no independent tests"
                }
                Some("partially_verified")
                    if verification.and_then(|report| report.provenance.as_deref())
                        == Some("model") =>
                {
                    "Generated tests passed · partial check"
                }
                Some("partially_verified") => "Only the earlier version was checked",
                Some("failed") => "Verification failed",
                Some("untested") if verification.is_some_and(|r| r.method == "compile") => {
                    "Syntax checked only"
                }
                Some("untested") if verification.is_some_and(|r| r.method == "lint") => {
                    "Syntax and bare-except check only"
                }
                Some("untested") if verification.is_some_and(|r| r.method == "edit") => {
                    "Changed · checks needed"
                }
                Some("untested") if verification.is_some_and(|r| r.method == "unavailable") => {
                    "Not run here · try it on this PC"
                }
                Some("untested") => "Unverified",
                _ if latest_run.is_some_and(|run| run.name == "python" && run.ok) => {
                    "Python completed · no independent tests"
                }
                _ if latest_run.is_some_and(|run| run.name == "python" && !run.ok) => {
                    "Python tool failed"
                }
                _ if answer.tool_runs.len() == 1 => latest_run
                    .map(|run| run.display_name.as_deref().unwrap_or(&run.name))
                    .unwrap_or("Tool activity"),
                _ => "Tool activity",
            }
        };
        if !running
            && let Some(last) = latest_run
            && !last.ok
        {
            let advice = match last.error_code.as_deref() {
                Some("denied") => {
                    "Declined. No permission granted. Ask for a non-executing answer or submit a new request for review."
                }
                Some("approval_timeout") => {
                    "Approval expired. This operation did not run. Submit a new request to review it again."
                }
                Some("timeout") => {
                    "Tool timed out. Inspect the partial output and narrow the workload before trying again."
                }
                Some("cancelled") => "Cancelled. Review the last saved state before restarting.",
                _ => {
                    "Open tool details for the recorded output. Correct the failing input or attach a failing test before retrying."
                }
            };
            content = content.push(text(advice).size(14).color(skin.bad));
        }
        if running
            && let Some(run) = answer.tool_runs.iter().find(|r| r.approval.is_some())
            && let Some(key) = run.approval
        {
            content = content.push(
                container(
                    column![
                        text("Approve this operation once?")
                            .size(16)
                            .font(semibold()),
                        subtitle(run.display_name.as_deref().unwrap_or("MCP"), skin),
                        subtitle(approval_scope(run), skin),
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
                .style(move |_| panel(skin, skin.surface, 12.0)),
            );
        }
        let count = answer.tool_runs.len();
        content = content.push(action(
            format!(
                "{}  {label}{}",
                if app.tool_details.contains(&answer.id) {
                    "⌄"
                } else {
                    "›"
                },
                if count > 1 {
                    format!(" · {count} operations")
                } else {
                    String::new()
                }
            ),
            Some(Message::ToggleToolDetails(answer.id)),
            skin,
            if app.tool_details.contains(&answer.id) {
                ButtonLook::Selected
            } else {
                ButtonLook::Line
            },
        ));
        if !running
            && verification.is_none()
            && answer.tool_runs.iter().any(|r| r.name == "python" && r.ok)
            && answer
                .content
                .split(|c: char| !c.is_alphabetic())
                .any(|word| word.eq_ignore_ascii_case("verified"))
        {
            content=content.push(subtitle("The reply mentions verification. Core recorded Python execution only. No independent test result is available.",skin));
        }
        if app.tool_details.contains(&answer.id) {
            let raw = app.raw_tools.contains(&answer.id);
            if !running && !answer.tool_runs.is_empty() {
                content = content.push(action(
                    if raw {
                        "Formatted results"
                    } else {
                        "Raw recorded output"
                    },
                    Some(Message::ToggleRawTools(answer.id)),
                    skin,
                    ButtonLook::Quiet,
                ));
            }
            for run in &answer.tool_runs {
                let name = run.display_name.as_deref().unwrap_or(&run.name);
                let status =
                    run.status
                        .as_deref()
                        .unwrap_or(if run.ok { "succeeded" } else { "failed" });
                content = content.push(subtitle(
                    if status == "running" {
                        format!("{name} · {status}")
                    } else {
                        format!(
                            "{name} · {status} · {:.0} ms total{}{}",
                            run.duration_ms,
                            run.approval_ms
                                .map(|v| format!(" · {v:.0} ms waiting for approval"))
                                .unwrap_or_default(),
                            run.error_code
                                .as_ref()
                                .map(|e| format!(" · {e}"))
                                .unwrap_or_default()
                        )
                    },
                    skin,
                ));
                if let Some(inputs) = &run.inputs {
                    content = content.push(subtitle(tool_fields(inputs), skin));
                }
                if !run.output.is_empty() {
                    if raw {
                        content = content.push(
                            text(run.output.as_str())
                                .font(iced::Font::MONOSPACE)
                                .size(14)
                                .wrapping(text::Wrapping::WordOrGlyph),
                        );
                        continue;
                    }
                    let output = serde_json::from_str(&run.output)
                        .map(|value| tool_fields(&value))
                        .unwrap_or_else(|_| run.output.clone());
                    content = content.push(subtitle(output, skin));
                }
            }
            if let Some(report) = verification {
                content = content.push(subtitle(report.detail.as_str(), skin));
                if report.provenance.as_deref() == Some("user") {
                    let supplied = app
                        .transcript
                        .iter()
                        .take_while(|t| t.turn.id != answer.id)
                        .filter(|t| t.turn.role == Role::User)
                        .last()
                        .and_then(|t| t.turn.verification_tests.as_ref());
                    if let Some(tests) = supplied {
                        content = content
                            .push(
                                text("Attached checks · compare with the claims in the reply")
                                    .font(semibold())
                                    .size(14),
                            )
                            .push(
                                text(tests.as_str())
                                    .font(iced::Font::MONOSPACE)
                                    .size(14)
                                    .wrapping(text::Wrapping::WordOrGlyph),
                            );
                    }
                }
                if let Some(attempt) = report.attempt.filter(|count| *count > 0) {
                    let source = match report.provenance.as_deref() {
                        Some("user") => " · User-supplied tests",
                        Some("model") => " · Model-written tests",
                        _ => "",
                    };
                    content = content.push(subtitle(format!("Check {attempt}{source}"), skin));
                }
                if let Some(candidate) = &report.candidate {
                    content = content.push(action(
                        "Copy candidate code",
                        Some(Message::CopyCode(candidate.clone())),
                        skin,
                        ButtonLook::Line,
                    ));
                }
            }
        } else if let Some(report) =
            verification.filter(|report| matches!(report.status.as_str(), "untested" | "failed"))
        {
            content = content.push(subtitle(report.detail.as_str(), skin));
        }
    }
    if !running {
        let mut actions = row![].spacing(4);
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
        return iced::widget::hover(
            content.push(Space::new().height(33)),
            container(actions).align_bottom(Fill),
        );
    }
    content.into()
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
            markdown::Settings::with_text_size(if reasoning { 14 } else { 16 }, app.theme()),
            &MarkdownViewer(skin),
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

struct MarkdownViewer(Skin);

impl<'a> markdown::Viewer<'a, Message> for MarkdownViewer {
    fn on_link_click(url: markdown::Uri) -> Message {
        Message::CopyLink(url)
    }

    fn paragraph(
        &self,
        settings: markdown::Settings,
        body: &markdown::Text,
    ) -> Element<'a, Message> {
        rich_text(body.spans(settings.style))
            .wrapping(text::Wrapping::WordOrGlyph)
            .size(settings.text_size)
            .line_height(text::LineHeight::Relative(1.5))
            .on_link_click(Self::on_link_click)
            .into()
    }

    fn code_block(
        &self,
        settings: markdown::Settings,
        language: Option<&'a str>,
        code: &'a str,
        lines: &'a [markdown::Text],
    ) -> Element<'a, Message> {
        let skin = self.0;
        let mut settings = settings;
        settings.code_size = iced::Pixels(15.);
        container(
            column![
                row![
                    text(language.unwrap_or("Code"))
                        .size(14)
                        .font(semibold())
                        .color(skin.ink)
                        .width(Fill),
                    action(
                        "Copy code",
                        Some(Message::CopyCode(code.to_owned())),
                        self.0,
                        ButtonLook::Line
                    ),
                ]
                .padding([0, 10])
                .align_y(Alignment::Center),
                markdown::code_block(settings, lines, Self::on_link_click),
            ]
            .spacing(9),
        )
        .padding(12)
        .style(move |_| panel(skin, skin.panel, 18.))
        .width(Fill)
        .into()
    }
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
    if app.busy()
        && let Some(last) = app.transcript.last()
    {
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
        let run = last.turn.tool_runs.last();
        let label = if app.stopping() {
            "Stopping…"
        } else if run.is_some_and(|t| t.approval.is_some()) {
            "Permission needed · review the request above"
        } else if let Some(t) = run.filter(|t| t.status.as_deref() == Some("running")) {
            t.activity.as_deref().unwrap_or("Using tools…")
        } else if last.turn.content.is_empty() {
            "Thinking…"
        } else {
            "Writing…"
        };
        content = content.push(
            row![dots(app, skin), subtitle(label, skin)]
                .spacing(10)
                .align_y(Alignment::Center),
        );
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
        ] {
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
                            subtitle("Mode", skin),
                            pick_list(
                                Verification::ALL,
                                Some(s.verification),
                                Message::PickVerification
                            )
                            .style(field_style)
                            .menu_style(menu_surface),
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
                controls = controls.push(subtitle(
                    match s.verification {
                        Verification::Auto => "Thread selects relevant tools as you chat.",
                        Verification::Local => {
                            "Core plans work, uses tools and reports check results."
                        }
                        Verification::Off => "Direct answers without tools.",
                    },
                    skin,
                ));
            }
            SetupTab::Context => {
                if let Some(max) = app.model().and_then(|m| m.context) {
                    let cap = s.context_window.unwrap_or(max).min(max);
                    let presets = [4, 8, 16, 24, 32, 48, 64, 96, 128, 192, 256]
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
.push(subtitle(format!("Rough estimate at 4 characters per token, including draft. Excludes system, tools and sources. Output limit {} tokens.",s.max_tokens),skin));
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
                if s.verification == Verification::Local {
                    controls = controls
                        .push(subtitle("Add structure to the current draft", skin))
                        .push(action(
                            "Insert goal, constraints and acceptance criteria",
                            editable.then_some(Message::TaskTemplate),
                            skin,
                            ButtonLook::Line,
                        ));
                }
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
                if s.verification != Verification::Local {
                    controls = controls.push(action(
                        "Switch to Core for task planning",
                        editable.then_some(Message::PickVerification(Verification::Local)),
                        skin,
                        ButtonLook::Line,
                    ));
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
            } + if app.edit.is_some() || app.resume_run.is_some() {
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
    if let Some(id) = app.resume_run {
        content = content.push(
            row![
                subtitle(
                    format!(
                        "Attached {} · {} · describe the change, then send",
                        &id.to_string()[..8],
                        if app.resume_passing {
                            "passing snapshot"
                        } else {
                            "latest files"
                        }
                    ),
                    skin
                )
                .width(Fill),
                action(
                    "Detach",
                    Some(Message::Resume(None, false)),
                    skin,
                    ButtonLook::Quiet
                )
            ]
            .align_y(Alignment::Center),
        );
    }
    if app.allow_execution {
        content = content.push(subtitle("Sandbox Python authorized for this turn", skin));
    }
    if !app.source_panel
        && !app.quick_setup
        && !app.busy()
        && !app.sources.is_empty()
        && app.height > 565.
    {
        let count = app.sources.len();
        let first = &app.sources[0];
        let mut chips = row![].spacing(7).align_y(Alignment::Center);
        let name = if first.kind == "memory" {
            "Saved preference".to_owned()
        } else {
            ellipsize(&first.name, if room < 600. { 16 } else { 28 }).into_owned()
        };
        chips = chips.push(
            button(
                row![icon("\u{e8a5}", 15.), text(name).size(14)]
                    .spacing(7)
                    .align_y(Alignment::Center),
            )
            .padding([6, 10])
            .on_press_maybe(editable.then_some(Message::PreviewSource(first.id)))
            .style(move |_, state| styled(skin, ButtonLook::Line, state)),
        );
        if count > 1 {
            chips = chips.push(action(
                format!("+{} more", count - 1),
                editable.then_some(Message::Sources),
                skin,
                ButtonLook::Quiet,
            ));
        }
        chips = chips.push(Space::new().width(Fill)).push(action(
            if app.include_sources {
                "Sources on"
            } else {
                "Sources off"
            },
            editable.then_some(Message::IncludeSources),
            skin,
            if app.include_sources {
                ButtonLook::Selected
            } else {
                ButtonLook::Quiet
            },
        ));
        content = content.push(chips);
    }
    let ready = !app.composer.text().trim().is_empty();
    let active =
        app.source_panel || app.quick_setup || ready || app.busy() || app.listening.is_some();
    let strength = if app.reduced() {
        if active { 1. } else { 0. }
    } else {
        app.send_motion
            .interpolate(0., 1., app.now)
            .max(app.source_motion.interpolate(0., 1., app.now))
    };
    let focused = std::rc::Rc::new(std::cell::Cell::new(false));
    let editor_focus = focused.clone();
    let editor = text_editor(&app.composer)
        .id(COMPOSER)
        .height(Length::Shrink)
        .min_height(if app.source_panel || app.quick_setup {
            42.
        } else {
            if app.height >= 620. {
                64. + strength * 8.
            } else {
                48.
            }
        })
        .max_height(
            if app.height < 630. && (app.source_panel || app.quick_setup) {
                52
            } else if show_hint {
                142
            } else {
                128
            },
        )
        .wrapping(text::Wrapping::WordOrGlyph)
        .padding([12, 8])
        .size(BODY)
        .style(move |_, status| {
            editor_focus.set(matches!(status, text_editor::Status::Focused { .. }));
            text_editor::Style {
                background: Color::TRANSPARENT.into(),
                border: Default::default(),
                placeholder: skin.muted,
                value: skin.ink,
                selection: skin.ink.scale_alpha(0.23),
            }
        })
        .placeholder(if app.edit.is_some() {
            "Edit your message…"
        } else {
            if app
                .settings
                .as_ref()
                .is_some_and(|s| s.verification == Verification::Local)
            {
                "Describe the task and what success looks like…"
            } else {
                "Ask anything"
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
    if app.listening.is_some() {
        content = content.push(
            row![
                icon("\u{e720}", 18.).color(skin.accent),
                text("Listening locally…  Esc to cancel").size(15)
            ]
            .spacing(10),
        );
    }
    content = content.push(editor);

    let mut bar = row![]
        .width(Fill)
        .align_y(Alignment::Center)
        .spacing(if room < 530. { 3 } else { 7 });
    bar = bar.push(
        container(control(
            "",
            "Add image, files or text",
            (editable || app.busy()).then_some(Message::AttachMenu),
            skin,
        ))
        .id("attach-anchor"),
    );
    if let Some(s) = &app.settings {
        let mut modes = row![].spacing(2).align_y(Alignment::Center);
        for (mode, label, desc) in [
            (
                Verification::Auto,
                "Thread",
                "Conversation with relevant tools",
            ),
            (
                Verification::Local,
                "Core",
                "Plan tasks and report available checks",
            ),
        ] {
            modes = modes.push(hint(
                action(
                    label,
                    editable.then_some(Message::PickVerification(mode)),
                    skin,
                    if mode == s.verification {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                )
                .padding([6, if room < 530. { 7 } else { 10 }]),
                desc,
            ));
        }
        bar = bar.push(
            container(modes)
                .padding(3)
                .style(move |_| flat(skin.base, 20.)),
        );
        if s.verification == Verification::Off && room > 540. {
            bar = bar.push(subtitle("Direct", skin));
        }
    }
    if let Some(s) = &app.settings {
        if s.verification == Verification::Local && room > 740. && !app.quick_setup {
            bar = bar.push(action(
                "Tests",
                editable.then_some(Message::SetupTab(SetupTab::Task)),
                skin,
                ButtonLook::Quiet,
            ));
        }
        bar = bar.push(hint(
            action(
                if app.quick_setup {
                    "Done".to_owned()
                } else if room > 480. {
                    app.model()
                        .and_then(|m| m.context)
                        .map(|n| {
                            let cap = app
                                .settings
                                .as_ref()
                                .and_then(|s| s.context_window)
                                .unwrap_or(n)
                                .min(n);
                            if cap % 1024 == 0 {
                                format!("{}K", cap / 1024)
                            } else {
                                cap.to_string()
                            }
                        })
                        .unwrap_or_else(|| "Setup".to_string())
                } else {
                    "Context".to_string()
                },
                editable.then_some(Message::QuickSetup),
                skin,
                if app.quick_setup {
                    ButtonLook::Selected
                } else {
                    ButtonLook::Quiet
                },
            ),
            "Context and token usage  ·  Ctrl+.",
        ));
    }
    bar = bar.push(Space::new().width(Fill));
    if let Some(p) = &app.project
        && room >= 780.
        && !app.quick_setup
    {
        bar = bar.push(hint(
            action(
                ellipsize(&p.name, 11),
                editable.then_some(Message::SetupTab(SetupTab::Project)),
                skin,
                ButtonLook::Quiet,
            ),
            "Project scope",
        ));
    }
    if let (Some(model), Some(settings)) = (app.model(), &app.settings) {
        if room > 685.
            && !(app.project.is_some() && settings.verification == Verification::Local)
            && !app.quick_setup
            && model.capabilities.reasoning.len() > 1
        {
            if room > 715. {
                bar = bar.push(container(icon("\u{ea80}", 16.0).color(skin.muted)).padding([0, 4]));
            }
            if app.settings_editable() {
                bar = bar.push(hint(
                    pick_list(
                        model.capabilities.reasoning.as_slice(),
                        Some(settings.reasoning),
                        Message::PickEffort,
                    )
                    .width(140)
                    .text_size(14)
                    .menu_style(menu_surface)
                    .padding([6, 7])
                    .style(move |_, status| pick_list::Style {
                        text_color: skin.ink,
                        placeholder_color: skin.muted,
                        handle_color: skin.muted,
                        background: if matches!(status, pick_list::Status::Active) {
                            Color::TRANSPARENT
                        } else {
                            skin.hover
                        }
                        .into(),
                        border: border::rounded(16),
                    }),
                    "Reasoning effort",
                ));
            } else {
                bar = bar.push(subtitle(settings.reasoning.to_string(), skin));
            }
        }
        if room > 960.
            && app.project.is_none()
            && settings.verification != Verification::Local
            && settings.verification != Verification::Off
            && settings.auto_verify
            && !app.verification_tests.text().trim().is_empty()
        {
            bar = bar.push(subtitle("Tests attached", skin));
        }
    }
    if !app.busy() {
        bar = bar.push(control(
            if app.listening.is_some() {
                "\u{e711}"
            } else {
                "\u{e720}"
            },
            "Dictate one phrase on this PC",
            (editable || app.listening.is_some()).then_some(Message::Dictate),
            skin,
        ));
    }
    let (glyph, label, message) = if app.busy() {
        (
            "\u{e71a}",
            "Stop  ·  Esc",
            (!app.stopping()).then_some(Message::Stop),
        )
    } else {
        (
            "\u{e74a}",
            if app.edit.is_some() {
                "Resend"
            } else {
                "Send  ·  Enter"
            },
            (ready && app.may_generate()).then_some(Message::Send),
        )
    };
    let send_size = if app.busy() { 40. } else { 36. + 6. * strength };
    let submit = button(
        container(icon(glyph, if app.busy() { 14.0 } else { 18.0 }))
            .center_x(send_size)
            .center_y(send_size),
    )
    .padding(0)
    .on_press_maybe(message)
    .style(move |_, status| {
        let tint = if app.busy() { skin.bad } else { skin.accent };
        let fill = if status == button::Status::Disabled {
            skin.hover
        } else if status == button::Status::Hovered {
            tint.scale_alpha(0.87)
        } else {
            tint
        };
        button::Style {
            background: Some(fill.into()),
            text_color: if status == button::Status::Disabled {
                skin.muted
            } else {
                skin.accent_ink
            },
            border: border::rounded(21),
            ..Default::default()
        }
    });
    let form =
        container(content.push(bar.push(container(hint(submit, label)).center_x(42).center_y(42))))
            .width(Fill)
            .clip(true)
            .padding([16., GUTTER as f32])
            // No shadow: the software renderer repaints it unclipped on every partial frame.
            .style(move |_| flat(skin.surface, 28.));
    // Draw one outline after the editor has resolved keyboard focus for this frame.
    let outline = container(Space::new())
        .width(Fill)
        .height(Fill)
        .style(move |_| container::Style {
            border: border::rounded(28)
                .width(1)
                .color(if focused.get() {
                    skin.muted
                } else {
                    skin.line
                }),
            ..Default::default()
        });
    let form = iced::widget::stack![form, outline];
    container(
        column![
            form,
            (app.notice.is_some() || (show_hint && app.height > 610.)).then(|| container(
                text(
                    app.notice
                        .unwrap_or("Enter to send   ·   Shift+Enter for a new line")
                )
                .size(12)
                .color(if app.notice.is_some() {
                    skin.ink
                } else {
                    skin.muted
                })
            )
            .center_x(Fill))
        ]
        .spacing(9)
        .width(Fill)
        .max_width(
            CHAT_WIDTH
                - if show_hint {
                    0.
                } else {
                    112. * (1. - strength)
                },
        ),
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
        border: border::rounded(10).width(1).color(skin.line),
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
            assert_ne!(fill(look, button::Status::Active), fill(look, button::Status::Hovered));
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

pub fn matching_sections(query: &str) -> Vec<&'static str> {
    let search = query.trim().to_lowercase();
    [
        (
            "Appearance",
            "general theme light dark system gpu renderer motion",
        ),
        (
            "Profile",
            "personalization custom instructions display name neutral greeting verbosity length",
        ),
        (
            "Models",
            "provider local inference connect reasoning optimization effort",
        ),
        (
            "Agents & tools",
            "python permissions verification mcp web search specialist",
        ),
        ("Projects & memory", "files shared knowledge sources"),
        (
            "Privacy",
            "offline connected network backup export import security data telemetry sharing",
        ),
        (
            "Voice",
            "dictation microphone audio speech recognizer diagnostics",
        ),
        ("Benchmarks", "performance lab tests measurements"),
        (
            "Advanced",
            "context window chat cap allocation thinking limit budget agent calls rounds tokens",
        ),
        ("About", "version licenses diagnostics update upgrade release automatic"),
    ]
    .into_iter()
    .filter(|(name, keywords)| format!("{} {}", name.to_lowercase(), keywords).contains(&search))
    .map(|(name, _)| name)
    .collect()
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
    let mut navigation = column![].spacing(5).width(214);
    let full = app.inspector_settings && app.settings.is_some();
    let wide = full && app.width >= 780.;
    let mut metrics = column![
        row![
            action(
                "Reply details",
                Some(Message::InspectorSettings(false)),
                skin,
                if app.inspector_settings {
                    ButtonLook::Quiet
                } else {
                    ButtonLook::Line
                }
            ),
            action(
                "Settings",
                Some(Message::InspectorSettings(true)),
                skin,
                if app.inspector_settings {
                    ButtonLook::Line
                } else {
                    ButtonLook::Quiet
                }
            ),
        ]
        .spacing(6)
    ]
    .spacing(9);
    if full {
        metrics = column![].spacing(16);
    }
    if app.inspector_settings
        && let Some(settings) = &app.settings
    {
        let search = app.settings_query.trim();
        let sections = matching_sections(search);
        navigation = navigation
            .push(
                input(skin, "Find a setting", &app.settings_query)
                    .id("settings-search")
                    .on_input(Message::SettingsQuery)
                    .on_submit(Message::OpenMatch)
                    .size(15)
                    .padding(11),
            )
            .push(Space::new().height(10));
        let mut nav = row![].spacing(4);
        let matches = sections.len();
        for name in sections {
            let result = if !search.is_empty()
                && name == "Advanced"
                && "context window chat cap allocation".contains(&search.to_lowercase())
            {
                "Advanced · Context cap"
            } else {
                name
            };
            navigation = navigation.push(
                action(
                    result,
                    Some(Message::Section(name)),
                    skin,
                    if app.settings_section == name {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                )
                .padding([10, 12])
                .width(Fill),
            );
            nav = nav.push(
                action(
                    result,
                    Some(Message::Section(name)),
                    skin,
                    if app.settings_section == name {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                )
                .padding([6, 8]),
            );
        }
        if !wide && !app.profile_page {
            metrics = metrics
                .push(
                    input(skin, "Find a setting", &app.settings_query)
                        .id("settings-search")
                        .on_input(Message::SettingsQuery)
                        .on_submit(Message::OpenMatch)
                        .padding(10)
                        .size(15),
                )
                .push(nav.wrap())
                .push(divider(skin));
        }
        let section = if search.is_empty() || app.match_open {
            app.settings_section
        } else {
            ""
        };
        if section.is_empty() {
            metrics = metrics.push(subtitle(
                if matches == 0 {
                    "No matching categories"
                } else {
                    "Choose a category or press Enter for the first match."
                },
                skin,
            ));
        } else {
            metrics = metrics
                .push(
                    text(if app.profile_page {
                        if app.name().is_empty() {
                            "Local profile"
                        } else {
                            app.name()
                        }
                    } else {
                        section
                    })
                    .size(26)
                    .font(semibold()),
                )
                .push(divider(skin));
        }
        if section == "Projects & memory" {
            metrics=metrics.push(subtitle("Choose a project in the sidebar. Saved preferences and text are limited to this conversation unless you share them with its project. Removing a shared source affects all its chats.",skin))
            .push(action("Manage sources",(app.settings_editable() || app.busy()).then_some(Message::Sources),skin,ButtonLook::Line));
        }
        if section == "Voice" {
            metrics=metrics.push(text("Windows speech input").font(semibold()).size(19)).push(subtitle("This check opens the default microphone without starting recognition. It does not test audio levels.",skin)).push(action("Check recognizer and microphone",(app.listening.is_none()&&app.voice_probe.as_deref()!=Some("Checking…")).then_some(Message::ProbeVoice),skin,ButtonLook::Line));
            if let Some(status) = &app.voice_probe {
                metrics = metrics.push(text(status.as_str()).color(skin.ink));
            }
            metrics=metrics.push(subtitle("Dictation requires a default microphone and a Windows desktop speech language. Install Speech under Windows language options and allow desktop microphone access. Use the composer microphone to check the installed recognizer and default input. Errors identify missing Speech support or a blocked microphone. The first installed recognizer listens locally for one phrase. Press Esc to cancel. Review the draft before sending. Core saves no audio.",skin));
        }
        if section == "Benchmarks" {
            metrics=metrics.push(subtitle("Compare direct requests, agent work and context retrieval using temporary chats.",skin))
            .push(action("Open performance lab",app.settings_editable().then_some(Message::Lab("open")),skin,ButtonLook::Line));
        }
        if section == "About" {
            metrics=metrics.push(subtitle(format!("Core {}  ·  Windows x64",crate::update::CURRENT),skin)).push(subtitle("Unsigned development build. Local data is stored in your Windows profile. Third-party notices are in the application folder.",skin)).push(divider(skin)).push(update_settings(app,skin));
        }
        if section == "Appearance" {
            let mut choices = row![].spacing(12);
            for (i, name) in ["Dark", "Light", "System"].into_iter().enumerate() {
                let selected = app.appearance() == name;
                let sample = Skin::new(if i == 2 {
                    std::env::var("CORE_LIGHT").as_deref() == Ok("1")
                } else {
                    i == 1
                });
                let line = |w, h, color| {
                    container(Space::new().width(w).height(h)).style(move |_| flat(color, 4.))
                };
                let canvas = container(row![
                    container(
                        column![
                            line(20., 5., sample.accent),
                            line(14., 4., sample.line),
                            line(19., 4., sample.line)
                        ]
                        .spacing(6)
                    )
                    .padding(8)
                    .height(Fill)
                    .style(move |_| flat(sample.panel, 5.)),
                    container(
                        column![
                            row![Space::new().width(Fill), line(36., 10., sample.accent_bg)],
                            line(46., 4., sample.muted),
                            line(26., 4., sample.muted),
                            Space::new().height(Fill),
                            container(Space::new().height(16))
                                .width(Fill)
                                .style(move |_| panel(sample, sample.surface, 8.))
                        ]
                        .spacing(5)
                    )
                    .padding(9)
                    .width(Fill)
                ])
                .width(Fill)
                .height(82)
                .style(move |_| panel(sample, sample.base, 8.));
                choices = choices.push(
                    button(
                        column![
                            canvas,
                            row![
                                text(name).size(14).width(Fill),
                                selected.then(|| icon("\u{e73e}", 15.))
                            ]
                            .align_y(Alignment::Center)
                        ]
                        .spacing(9),
                    )
                    .padding(8)
                    .width(Fill)
                    .on_press(Message::SetTheme(i as u8))
                    .style(move |_, state| button::Style {
                        border: border::rounded(12).width(1).color(if selected {
                            skin.accent
                        } else {
                            skin.line
                        }),
                        ..styled(
                            skin,
                            if selected {
                                ButtonLook::Selected
                            } else {
                                ButtonLook::Quiet
                            },
                            state,
                        )
                    }),
                );
            }
            metrics = metrics
                .push(text("Color theme").size(16).font(semibold()))
                .push(choices)
                .push(subtitle(
                    "System follows the Windows theme when Core opens.",
                    skin,
                ))
                .push(divider(skin));
            for (name, detail, value, msg) in [
                (
                    "Reduce motion",
                    "Skip transitions when opening panels or expanding the composer.",
                    app.reduced(),
                    Message::ToggleMotion,
                ),
                (
                    "GPU rendering",
                    "Use the graphics card for the interface after restarting Core.",
                    app.gpu(),
                    Message::ToggleGpu,
                ),
            ] {
                metrics = metrics.push(
                    row![
                        column![text(name).size(16), subtitle(detail, skin)]
                            .spacing(5)
                            .width(Fill),
                        iced::widget::toggler(value)
                            .on_toggle(move |_| msg.clone())
                            .size(21)
                    ]
                    .spacing(18)
                    .align_y(Alignment::Center)
                    .padding([8, 0]),
                );
            }
        }
        if section == "Profile" {
            let mut ranges = row![].spacing(5);
            for (label, days) in [
                ("24 hours", Some(1)),
                ("7 days", Some(7)),
                ("30 days", Some(30)),
                ("All time", None),
            ] {
                ranges = ranges.push(action(
                    label,
                    Some(Message::UsageDays(days)),
                    skin,
                    if app.usage_days == days {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                ));
            }
            metrics = metrics
                .push(
                    row![
                        text("Profile usage").size(19).font(semibold()).width(Fill),
                        action(
                            "Refresh",
                            Some(Message::Section("Profile")),
                            skin,
                            ButtonLook::Line
                        )
                    ]
                    .align_y(Alignment::Center),
                )
                .push(ranges.wrap());
            match &app.usage {
                Some(Ok(rows)) => {
                    if let Some(r) = rows.iter().find(|r| r.days == app.usage_days) {
                        let (caption, total) = match (r.input_tokens, r.output_tokens) {
                            (Some(a), Some(b)) => {
                                ("Tokens used", compact_tokens(a.saturating_add(b)))
                            }
                            (Some(n), None) => ("Input tokens only", compact_tokens(n)),
                            (None, Some(n)) => ("Output tokens only", compact_tokens(n)),
                            (None, None) => ("Tokens used", "No counts available".into()),
                        };
                        let usage = column![
                            subtitle(caption, skin),
                            text(total)
                                .size(if r.input_tokens.is_none() && r.output_tokens.is_none() {
                                    20
                                } else {
                                    36
                                })
                                .font(semibold())
                        ]
                        .spacing(4);
                        let coverage = format!(
                            "{} of {} saved replies have both counts. Includes available counts across chats, projects and archives. Excludes deleted or replaced replies, tasks and lab runs.",
                            r.measured, r.replies
                        );
                        metrics = metrics
                            .push(
                                container(usage)
                                    .padding(18)
                                    .width(Fill)
                                    .style(move |_| flat(skin.surface, 18.)),
                            )
                            .push(subtitle(coverage, skin));
                    } else {
                        metrics = metrics.push(subtitle(
                            "No usage for this period. Choose another time range.",
                            skin,
                        ));
                    }
                }
                Some(Err(e)) => {
                    metrics = metrics.push(text(format!("Usage unavailable · {e}")).color(skin.bad))
                }
                None => metrics = metrics.push(subtitle("Loading profile usage…", skin)),
            }
            metrics = metrics
                .push(divider(skin))
                .push(text("Personalization").font(semibold()).size(19));
            metrics = metrics
                .push(row![
                    input(skin, "Display name", app.name())
                        .on_input(Message::ProfileName)
                        .size(14),
                    action(
                        "Save name",
                        Some(Message::SaveProfile),
                        skin,
                        ButtonLook::Line
                    )
                ])
                .push(row![
                    text("Neutral greeting").size(14).width(Fill),
                    iced::widget::toggler(app.neutral())
                        .on_toggle(|_| Message::Neutral)
                        .size(19)
                ]);
            metrics = metrics
                .push(subtitle("Custom instructions for all chats", skin))
                .push(
                    text_editor(&app.instructions_editor)
                        .placeholder("How should Core respond?")
                        .on_action(Message::PersonalInstructions)
                        .height(124)
                        .padding(12)
                        .size(15)
                        .style(move |_, state| text_editor::Style {
                            background: skin.surface.into(),
                            value: skin.ink,
                            placeholder: skin.muted,
                            selection: skin.ink.scale_alpha(0.22),
                            border: border::rounded(15).width(1).color(
                                if matches!(state, text_editor::Status::Focused { .. }) {
                                    skin.ink
                                } else {
                                    skin.line
                                },
                            ),
                        }),
                )
                .push(
                    row![
                        subtitle(
                            format!(
                                "{} / 16,000 characters",
                                app.instructions_editor.text().chars().count()
                            ),
                            skin
                        )
                        .width(Fill),
                        action(
                            "Save instructions",
                            (app.settings_editable() && app.personal_instructions.is_some())
                                .then_some(Message::SaveInstructions),
                            skin,
                            ButtonLook::Line
                        )
                    ]
                    .align_y(Alignment::Center),
                );
            metrics = metrics.push(subtitle("Answer length", skin));
            metrics = if app.settings_editable() {
                metrics.push(
                    pick_list(
                        Verbosity::ALL,
                        Some(settings.verbosity),
                        Message::PickVerbosity,
                    )
                    .text_size(14)
                    .style(field_style)
                    .menu_style(menu_surface)
                    .padding([9, 12])
                    .width(Fill),
                )
            } else {
                metrics.push(subtitle(settings.verbosity.to_string(), skin))
            };
        }
        if section == "Models" {
            let current = app.model();
            if let Some(provider) = &app.provider
                && !provider.models.is_empty()
                && app.settings_editable()
            {
                metrics = metrics
                    .push(subtitle(
                        "Choose a model here or press Ctrl+K and type “Use model”.",
                        skin,
                    ))
                    .push(
                        pick_list(provider.models.as_slice(), current, Message::PickModel)
                            .placeholder("Choose model")
                            .text_size(14)
                            .style(field_style)
                            .menu_style(menu_surface)
                            .padding([9, 12])
                            .width(Fill),
                    );
            } else if let Some(model) = current {
                metrics = metrics.push(subtitle(&model.id, skin));
            }
            if let Some(model) = current
                && model.capabilities.reasoning.len() > 1
            {
                metrics = metrics.push(subtitle("Reasoning effort   ·   Alt+E", skin));
                metrics = if app.settings_editable() {
                    let mut choices = column![
                        action(
                            format!(
                                "{}    {}",
                                settings.reasoning,
                                if app.effort_menu.is_some() {
                                    "−"
                                } else {
                                    "+"
                                }
                            ),
                            Some(Message::EffortMenu),
                            skin,
                            if app.effort_focus {
                                ButtonLook::Selected
                            } else {
                                ButtonLook::Line
                            }
                        )
                        .width(Fill)
                    ]
                    .spacing(5);
                    if let Some(index) = app.effort_menu {
                        for (i, e) in model.capabilities.reasoning.iter().enumerate() {
                            choices = choices.push(
                                action(
                                    e.to_string(),
                                    Some(Message::PickEffort(*e)),
                                    skin,
                                    if i == index {
                                        ButtonLook::Selected
                                    } else {
                                        ButtonLook::Quiet
                                    },
                                )
                                .width(Fill),
                            );
                        }
                        choices = choices.push(subtitle(
                            "↑ ↓ to move   ·   Enter to choose   ·   Esc to close",
                            skin,
                        ));
                    }
                    metrics.push(choices)
                } else {
                    metrics.push(subtitle(settings.reasoning.to_string(), skin))
                };
            }
            metrics = metrics.push(subtitle("Inference profile", skin));
            metrics = if app.settings_editable() {
                metrics.push(
                    pick_list(
                        Optimization::ALL,
                        Some(settings.optimization),
                        Message::PickOptimization,
                    )
                    .text_size(14)
                    .style(field_style)
                    .menu_style(menu_surface)
                    .padding([9, 12])
                    .width(Fill),
                )
            } else {
                metrics.push(subtitle(settings.optimization.to_string(), skin))
            };
            let profile_help = match settings.optimization {
                Optimization::Standard => {
                    "Uses the selected model effort. Protects answer space when context limits output."
                }
                Optimization::Speed => {
                    "Uses quick replies for simple tasks and more thinking for complex requests."
                }
                Optimization::Deep => {
                    "Gives complex and unclassified requests more room for reasoning."
                }
            };
            metrics = metrics.push(subtitle(profile_help, skin));
        }
        if section == "Agents & tools" {
            metrics = metrics.push(subtitle("Tool selection", skin));
            metrics = if app.settings_editable() {
                metrics.push(
                    pick_list(
                        Verification::ALL,
                        Some(settings.verification),
                        Message::PickVerification,
                    )
                    .text_size(14)
                    .style(field_style)
                    .menu_style(menu_surface)
                    .padding([9, 12])
                    .width(Fill),
                )
            } else {
                metrics.push(subtitle(settings.verification.to_string(), skin))
            };
            if settings.verification != Verification::Off {
                metrics = metrics.push(action(
                    if settings.auto_verify {
                        "Automatic code checks on"
                    } else {
                        "Automatic code checks off"
                    },
                    app.settings_editable().then_some(Message::ToggleAutoVerify),
                    skin,
                    ButtonLook::Line,
                ));
                if settings.auto_verify {
                    metrics = metrics.push(action(
                        if app.test_options {
                            "Hide independent tests"
                        } else {
                            "Attach independent tests"
                        },
                        (!app.busy()).then_some(Message::ToggleTestOptions),
                        skin,
                        ButtonLook::Quiet,
                    ));
                    if app.test_options {
                        metrics = metrics
                            .push(subtitle(
                                "Python tests for the next prompt. Import from candidate.",
                                skin,
                            ))
                            .push(
                                text_editor(&app.verification_tests)
                                    .placeholder("from candidate import …")
                                    .height(105)
                                    .size(13)
                                    .on_action(Message::EditVerificationTests),
                            );
                    }
                }
                let names = app
                    .tool_catalog
                    .iter()
                    .filter(|t| {
                        t.unavailable.is_none()
                            && !t.confirmation
                            && (t.permission == "local_compute"
                                || settings.tool_permissions.contains(&t.permission))
                    })
                    .map(|t| t.display_name.as_str())
                    .collect::<Vec<_>>();
                if !names.is_empty() {
                    metrics = metrics.push(subtitle(
                        format!("Available without confirmation · {}", names.join(" · ")),
                        skin,
                    ));
                }
                let mut permissions = std::collections::HashSet::new();
                for tool in app.tool_catalog.iter().filter(|tool| {
                    matches!(
                        tool.permission.as_str(),
                        "sandbox_python" | "mcp" | "specialist" | "web_read" | "web_search"
                    )
                }) {
                    if !permissions.insert(&tool.permission) {
                        continue;
                    }
                    let granted = settings.tool_permissions.contains(&tool.permission);
                    let toggle = app.settings_editable() && !tool.confirmation;
                    metrics = metrics.push(
                        row![
                            text(project_permission(&tool.permission)).width(Fill),
                            subtitle(
                                if tool.confirmation {
                                    "Ask each time"
                                } else if granted {
                                    "Allowed"
                                } else {
                                    "Off"
                                },
                                skin
                            ),
                            toggle.then(|| action(
                                if granted { "Disable" } else { "Enable" },
                                Some(Message::ToggleToolPermission(tool.permission.clone())),
                                skin,
                                ButtonLook::Line
                            ))
                        ]
                        .spacing(12)
                        .align_y(Alignment::Center),
                    );
                    if tool.permission == "sandbox_python"
                        && granted
                        && settings.verification != Verification::Off
                        && !app
                            .project
                            .as_ref()
                            .is_some_and(|p| p.denied.iter().any(|k| k == "sandbox_python"))
                    {
                        metrics = metrics.push(action(
                            if app.allow_execution {
                                "Revoke next-turn access"
                            } else {
                                "Authorize Python for the entire next turn"
                            },
                            (app.settings_editable() && tool.unavailable.is_none())
                                .then_some(Message::AllowExecution),
                            skin,
                            ButtonLook::Line,
                        ));
                    }
                    if let Some(reason) = &tool.unavailable {
                        metrics = metrics.push(subtitle(reason.as_str(), skin));
                    }
                }
            }
        }
        if section == "Advanced" {
            let context_match = !search.is_empty()
                && "context window chat cap allocation".contains(&search.to_lowercase());
            metrics = metrics.push(
                text("Context & allocation")
                    .font(semibold())
                    .size(19),
            );
            if context_match {
                metrics=metrics.push(subtitle("Matching setting  ·  Chat cap limits this conversation within the loaded engine window.",skin)).push(limit_control(app,skin,TokenLimit::Context,settings.context_window));
            }
            if let Some(provider) = &app.provider
                && !provider.context_choices.is_empty()
            {
                metrics = metrics.push(subtitle("Engine context window", skin));
                metrics = if app.settings_editable() {
                    metrics.push(
                        pick_list(
                            provider.context_choices.as_slice(),
                            provider.engine_context,
                            Message::PickEngineContext,
                        )
                        .text_size(14)
                        .style(field_style)
                        .menu_style(menu_surface)
                        .padding([9, 12])
                        .width(Fill),
                    )
                } else {
                    metrics.push(subtitle(
                        provider
                            .engine_context
                            .map_or_else(String::new, |context| context.to_string()),
                        skin,
                    ))
                };
                metrics = metrics
                    .push(subtitle(
                        if app.changing_context {
                            "Reloading Qwen 4 with the new context…"
                        } else {
                            "Changing the context window reloads Qwen 4."
                        },
                        skin,
                    ))
                    .push(divider(skin));
            }
            if let Some(target) = app.pending_context {
                if let Some(note) = app
                    .provider
                    .as_ref()
                    .and_then(|p| p.context_notes.get(&target.0.to_string()))
                {
                    metrics = metrics.push(subtitle(note.as_str(), skin));
                }
                metrics=metrics.push(subtitle(if app.engine_state=="ready" {format!("Reload Core’s model at {target}? Loading may take a minute. Core will try the previous profile if loading fails.")}else{format!("Reload the shared engine at {target}? Other clients may be interrupted.")},skin))
                    .push(row![action("Reload",Some(Message::ConfirmContext(true)),skin,ButtonLook::Quiet),action("Cancel",Some(Message::ConfirmContext(false)),skin,ButtonLook::Quiet)]);
            }
            metrics = metrics.push(subtitle("Conversation context", skin));
            metrics = if app.settings_editable() {
                metrics.push(
                    pick_list(
                        ContextPolicy::ALL,
                        Some(settings.context_policy),
                        Message::PickContextPolicy,
                    )
                    .text_size(14)
                    .style(field_style)
                    .menu_style(menu_surface)
                    .padding([9, 12])
                    .width(Fill),
                )
            } else {
                metrics.push(subtitle(settings.context_policy.to_string(), skin))
            };
            metrics = metrics
                .push(text("Generation limits").font(semibold()).size(19))
                .push(limit_control(
                    app,
                    skin,
                    TokenLimit::Output,
                    Some(settings.max_tokens),
                ));
            if !context_match {
                metrics = metrics.push(limit_control(
                    app,
                    skin,
                    TokenLimit::Context,
                    settings.context_window,
                ));
            }
            if let Some(max) = app.model().and_then(|m| m.context) {
                let presets = [4, 8, 16, 24, 32, 48, 64, 96, 128, 192, 256]
                    .into_iter()
                    .map(|k| k * 1024)
                    .filter(|n| *n <= max)
                    .map(crate::domain::EngineContext)
                    .collect::<Vec<_>>();
                metrics = metrics.push(subtitle(
                    "Chat caps · K = 1024 · limited by allocation",
                    skin,
                ));
                if !presets.is_empty() {
                    metrics = metrics.push(
                        pick_list(
                            presets,
                            None::<crate::domain::EngineContext>,
                            Message::PickCap,
                        )
                        .style(field_style)
                        .menu_style(menu_surface)
                        .placeholder("Apply a chat cap")
                        .text_size(14),
                    );
                }
            }
            if app
                .model()
                .is_some_and(|model| model.capabilities.reasoning_budget)
                && settings.reasoning != Effort::Instant
            {
                metrics = metrics.push(limit_control(
                    app,
                    skin,
                    TokenLimit::Thinking,
                    settings.reasoning_budget_tokens,
                ));
                metrics = metrics.push(limit_control(
                    app,
                    skin,
                    TokenLimit::AnswerReserve,
                    settings.answer_reserve,
                ));
            }
            if settings.verification != Verification::Off {
                metrics = metrics
                    .push(text("Agent budget").font(semibold()).size(19))
                    .push(subtitle(
                        "Stop at the first applicable limit. Each change applies separately.",
                        skin,
                    ));
                for (field, value) in [
                    (TokenLimit::ToolCalls, Some(settings.agent.calls)),
                    (TokenLimit::AgentRounds, Some(settings.agent.rounds)),
                    (TokenLimit::WallTime, settings.agent.wall_seconds),
                    (TokenLimit::AgentThinking, settings.agent.reasoning_tokens),
                    (
                        TokenLimit::VerificationAttempts,
                        Some(settings.agent.verification_attempts),
                    ),
                ] {
                    metrics = metrics.push(limit_control(app, skin, field, value));
                }
            }
            metrics = metrics.push(subtitle(
                "The chat cap includes input and output within the active allocation. K means 1,024 tokens.",
                skin,
            ));
        }
    }
    if app.inspector_settings
        && app.settings_section == "Models"
        && (app.settings_query.trim().is_empty() || app.match_open)
    {
        metrics = metrics
            .push(divider(skin))
            .push(text("Local inference").font(semibold()).size(19));
        if let Some(e) = &app.inference {
            metrics = metrics.push(subtitle(
                format!("Active endpoint  ·  {}  ·  {}", e.kind, e.base_url),
                skin,
            ));
        }
        metrics = if let Some(endpoint) = &app.endpoint_edit {
            metrics.push(subtitle("Choose the adapter and enter the local server URL ending in /v1. Cancel keeps the current endpoint.",skin)).push(endpoint_form(app,skin,endpoint))
        } else {
            metrics.push(action(
                "Configure local inference",
                app.settings_editable().then_some(Message::EditEndpoint),
                skin,
                ButtonLook::Line,
            ))
        };
    }
    if app.inspector_settings
        && app.settings_section == "Privacy"
        && (app.settings_query.trim().is_empty() || app.match_open)
    {
        metrics = metrics
            .push(subtitle(
                format!("Current session  ·  {}  ·  telemetry off",std::env::var("CORE_NETWORK").unwrap_or_else(|_|"offline".into())),
                skin,
            ))
            .push(subtitle("Next launch only. Offline keeps requests on this device. Approved web requests share queries or URLs with websites. Approved MCP calls send arguments to configured services. Changing this choice does not affect the current session. Automatic updates are a separate choice in About.",skin));
        for (mode, label) in [
            ("offline", "Offline · loopback only"),
            ("local-first", "Local-first · web by approval"),
            ("connected", "Connected · web and configured MCP"),
        ] {
            metrics = metrics.push(action(
                if app.next_network() == mode {
                    format!("Selected · {label}")
                } else {
                    label.to_owned()
                },
                app.settings_editable()
                    .then_some(Message::NetworkMode(mode)),
                skin,
                if app.next_network() == mode {
                    ButtonLook::Selected
                } else {
                    ButtonLook::Line
                },
            ));
        }
        metrics = metrics
            .push(action(
                "Back up database",
                app.settings_editable().then_some(Message::ExportChat(None)),
                skin,
                ButtonLook::Line,
            ))
            .push(subtitle(
                "Drop a .corechat export to import it into Personal.",
                skin,
            ))
            .push(action(
                "Refresh network activity",
                Some(Message::Network),
                skin,
                ButtonLook::Quiet,
            ));
        for e in app.network.iter().take(6) {
            let target = if e["allowed"].as_bool().unwrap_or(false) {
                format!(
                    "{} {}",
                    if e["local"] == true {
                        "loopback"
                    } else {
                        "external"
                    },
                    e["port"]
                        .as_u64()
                        .map(|p| p.to_string())
                        .unwrap_or_default()
                )
            } else {
                "blocked".to_string()
            };
            metrics = metrics.push(subtitle(
                format!(
                    "{}  {}  {}",
                    e["at"],
                    e["event"].as_str().unwrap_or(""),
                    target
                ),
                skin,
            ));
        }
    }
    if !app.inspector_settings {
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
            ("input_tokens", "Input tokens", ""),
            ("cached_tokens", "Cached input", ""),
            ("output_tokens", "Output tokens", ""),
            ("reasoning_tokens", "Reasoning tokens", ""),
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
            ("context_utilization", "Context used", "%"),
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
            ("verification_ms", "Verification time", "ms"),
            ("tools_succeeded", "Successful tool executions", ""),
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
                    .push(subtitle(policy.verification.to_string(), skin))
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
                    metrics = metrics.push(text(format!("{key}  {value}")).size(12));
                }
            }
        } else if let Some(limit) = app.model().and_then(|model| model.context) {
            metrics = metrics.push(subtitle(format!("Context window  {limit}"), skin));
        }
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
    if full {
        let head = row![
            control(
                "\u{e72b}",
                "Return to conversation",
                Some(Message::ToggleInspector),
                skin
            ),
            text(if app.profile_page {
                "My profile"
            } else {
                "Settings"
            })
            .font(semibold())
            .size(20),
            Space::new().width(Fill),
            action(
                if app.profile_page {
                    "Settings"
                } else {
                    "Last reply details"
                },
                Some(if app.profile_page {
                    Message::OpenSettings
                } else {
                    Message::InspectorSettings(false)
                }),
                skin,
                ButtonLook::Quiet
            ),
            action(
                "Done",
                Some(Message::ToggleInspector),
                skin,
                ButtonLook::Selected
            )
        ]
        .spacing(12)
        .align_y(Alignment::Center);
        let body = row![
            (wide && !app.profile_page).then(|| container(scrollable(navigation).height(Fill))
                .padding(12)
                .style(move |_| flat(skin.panel, 14.))),
            container(scrollable(padded).height(Fill))
                .padding(14)
                .width(Fill)
        ]
        .spacing(24)
        .height(Fill);
        return container(
            column![
                head,
                divider(skin),
                app.error.as_ref().map(|e| text(e).color(skin.bad)),
                app.notice.map(|s| text(s).size(14).color(skin.ink)),
                body
            ]
            .spacing(16)
            .max_width(if app.profile_page { 780 } else { 1060 })
            .height(Fill),
        )
        .center_x(Fill)
        .height(Fill)
        .padding(if wide { 30 } else { 14 })
        .style(move |_| flat(skin.base, 0.))
        .into();
    }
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

fn approval_scope(run: &crate::domain::ToolRun) -> String {
    let scope = match run.name.as_str() {
        "workspace" => "Use stored virtual files in this chat. Code runs inside local WASI",
        "python" => {
            "Run code and applicable tests in local WASI with virtual files, no network and 128 MiB guest memory"
        }
        _ => "Send the shown arguments to the named service",
    };
    format!(
        "{scope}. One request only. Approval expires after 90 seconds.{}",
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

fn limit_control(
    app: &CoreApp,
    skin: Skin,
    field: TokenLimit,
    saved: Option<u32>,
) -> Element<'_, Message> {
    let (label, placeholder) = match field {
        TokenLimit::Output => ("Total output limit", "Output tokens"),
        TokenLimit::Thinking => ("Thinking threshold", "Automatic"),
        TokenLimit::AnswerReserve => ("Answer reserve", "Automatic"),
        TokenLimit::Context => ("Context cap", "Server allocation"),
        TokenLimit::ToolCalls => ("Tool call limit", "Calls"),
        TokenLimit::AgentRounds => ("Inference round limit", "Rounds"),
        TokenLimit::WallTime => ("Run deadline in seconds", "No deadline"),
        TokenLimit::AgentThinking => ("Total reasoning limit", "Automatic"),
        TokenLimit::VerificationAttempts => ("Verification attempts", "Attempts"),
    };
    let draft = app.token_limit_edits.get(&field);
    let saved = saved.map(|value| value.to_string()).unwrap_or_default();
    let mut editor = input(
        skin,
        placeholder,
        draft.map_or(saved.as_str(), String::as_str),
    )
    .size(13)
    .width(Fill);
    let editable = app.settings_editable();
    if editable {
        editor = editor
            .on_input(move |value| Message::EditLimit(field, value))
            .on_submit(Message::SaveLimit(field));
    }
    column![
        text(label).size(15).font(semibold()),
        subtitle(match field{
            TokenLimit::Output=>"1–32,768 tokens · default 2,048. Includes reasoning and answer. Must exceed the thinking threshold.",
            TokenLimit::Thinking=>"1–32,767 tokens · blank for automatic. Must be below the output limit.",
            TokenLimit::AnswerReserve=>"1–32,767 tokens · blank for automatic. Keeps space for the final answer.",
            TokenLimit::Context=>"256–1,048,576 tokens, up to model capacity. Blank uses the server allocation.",
            TokenLimit::ToolCalls=>"1–16 calls · default 6. Caps tool use per run.",
            TokenLimit::AgentRounds=>"2–12 rounds · default 5. Caps model requests in one run.",
            TokenLimit::WallTime=>"1–7,200 seconds · blank for no deadline. Stops work when time runs out.",
            TokenLimit::AgentThinking=>"0–32,768 tokens · blank for automatic. Limits reasoning across all rounds.",
            TokenLimit::VerificationAttempts=>"1–6 attempts · default 3. Caps retries for verification.",
        },skin),
        row![
            editor,
            draft.map(|_|action(
                "Apply",
                (editable && draft.is_some()).then_some(Message::SaveLimit(field)),
                skin,
                ButtonLook::Line,
            )),
        ]
        .spacing(6),
    ]
    .spacing(4)
    .into()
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
        metric.map(|metric| text(metric.source.label()).size(10).color(skin.muted)),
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
    let resume = ready && app.edit.is_none();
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
                body=body.push(subtitle("Last snapshot that passed supplied checks. Resume it in a new turn to run fresh checks.",skin));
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
            "Attach latest to Core draft",
            resume.then_some(Message::Resume(Some(run), false)),
            skin,
            ButtonLook::Primary
        ),
        (!data.changes.is_empty()).then(|| action(
            "Attach passing to Core draft",
            resume.then_some(Message::Resume(Some(run), true)),
            skin,
            ButtonLook::Line
        )),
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
        app.notice.map(|notice| subtitle(notice, skin)),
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
            format!(
                "{kind}   ·   {} characters   ·   Stored on this device",
                doc.body.chars().count()
            ),
            skin
        ),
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
        app.notice.map(|n| subtitle(n, skin)),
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
