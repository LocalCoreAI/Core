//! The settings page: a section list, and cards of rows with one control each.
use iced::{
    Alignment, Element, Fill, border,
    widget::{Space, column, container, pick_list, row, scrollable, text, text_editor, text_input},
};

use super::{
    Skin, compact_tokens, control,
    controls::{Choice, Fold, Press, Reveal, Switch, Tone, Working},
    divider, ellipsize, endpoint_form, field_style, flat, hint, icon, input, menu_surface, panel,
    project_permission, semibold, subtitle,
};
use crate::{
    app::{CoreApp, Message, SETTINGS_BODY, TokenLimit},
    assist::{DEFAULT_DEVICE, Dictation, Remember},
    domain::{
        ContextPolicy, Effort, EngineContext, MemoryMode, Optimization, Personality, Settings, Verbosity,
        Verification,
    },
    update::State,
};

type El<'a> = Element<'a, Message>;

const CHEVRON: &str = "\u{e76c}";
const CHECK: &str = "\u{e73e}";

/// Name, icon, introduction and search words for each section.
const SECTIONS: [(&str, &str, &str, &str); 14] = [
    (
        "Appearance",
        "\u{e790}",
        "How Core looks and moves.",
        "general theme light dark system gpu renderer motion",
    ),
    (
        "Personal",
        "\u{e77b}",
        "What Core calls you and how it talks. Kept on this PC, no account.",
        "profile personalization core personality assistant name date time tone system prompt custom instructions display name neutral greeting verbosity length",
    ),
    (
        "Usage",
        "\u{e9d9}",
        "Tokens your model has read and written, counted from the chats on this PC.",
        "tokens statistics history days replies input output profile",
    ),
    (
        "Models",
        "\u{e950}",
        "Which model answers, how much it can read, and how hard it thinks.",
        "provider local inference connect reasoning optimization effort engine memory context window size",
    ),
    (
        "Agents & tools",
        "\u{e90f}",
        "What Core may do on its own, and what needs your approval.",
        "python permissions verification mcp web search specialist core access folder context commands files",
    ),
    (
        "Images & video",
        "\u{e790}",
        "Which program makes pictures and videos for you.",
        "image picture photo video create generate comfyui stable diffusion wan flux openai workflow art",
    ),
    (
        "Connectors & plugins",
        "\u{ea86}",
        "Services and skills you add, so that Core can do more.",
        "mcp server connector plugin skill extension github notion linear slack tools integration",
    ),
    (
        "Projects & memory",
        "\u{e8b7}",
        "What Core remembers between chats, and the files it can draw on.",
        "files shared knowledge sources remember forget facts preferences history recall export",
    ),
    (
        "Privacy",
        "\u{e72e}",
        "What may leave this device.",
        "offline connected network backup export import security data telemetry sharing",
    ),
    (
        "Archived chats",
        "\u{e7b8}",
        "Chats you put away. Open them, bring them back or delete them.",
        "archive restore unarchive delete remove old chats",
    ),
    (
        "Voice",
        "\u{e720}",
        "Talking with Core and dictation, all on this PC.",
        "dictation microphone audio speech recognizer vocabulary transcription words",
    ),
    (
        "Performance lab",
        "\u{e9f5}",
        "Measure your setup.",
        "benchmarks tests measurements speed",
    ),
    (
        "Advanced",
        "\u{e9e9}",
        "Context and budgets. The defaults suit most work.",
        "context window chat cap allocation thinking limit budget agent calls rounds tokens",
    ),
    (
        "About",
        "\u{e946}",
        "Version and updates.",
        "version licenses diagnostics update upgrade release automatic",
    ),
];

pub fn matching_sections(query: &str) -> Vec<&'static str> {
    let search = query.trim().to_lowercase();
    SECTIONS
        .iter()
        .filter(|(name, _, _, words)| format!("{} {words}", name.to_lowercase()).contains(&search))
        .map(|(name, ..)| *name)
        .collect()
}

/// When something happened, in words. The service sends seconds since 1970.
fn ago(at: Option<u64>) -> String {
    let now = std::time::SystemTime::now().duration_since(std::time::UNIX_EPOCH).map_or(0, |t| t.as_secs());
    match at.map(|at| now.saturating_sub(at)) {
        None => "Time unknown".into(),
        Some(0..10) => "Just now".into(),
        Some(s @ 10..60) => format!("{s} s ago"),
        Some(s @ 60..3600) => format!("{} min ago", s / 60),
        Some(s) => format!("{} h {} min ago", s / 3600, s % 3600 / 60),
    }
}

fn wants_context(search: &str) -> bool {
    !search.is_empty() && "context window chat cap allocation".contains(&search.to_lowercase())
}

/// What every row needs to know.
#[derive(Clone, Copy)]
struct Kit {
    skin: Skin,
    still: bool,
    /// Enough width to keep wide controls beside their label.
    roomy: bool,
    /// Large windows get larger text and rows.
    big: bool,
    /// Settings can change now.
    live: bool,
    /// Like `live`, but steady during the moment a change is being saved.
    steady: bool,
}

impl Kit {
    fn button<'a>(&self, label: &'a str, message: Option<Message>, tone: Tone) -> Press<'a> {
        let size = if self.big { 15 } else { 14 };
        Press::new(text(label).size(size), message, tone, self.skin, self.still)
    }

    fn words<'a>(&self, title: &'a str, help: impl text::IntoFragment<'a>) -> El<'a> {
        let help = help.into_fragment();
        let (name, note, gap, edge) = if self.big {
            (17, 15, 5, 5)
        } else {
            (15, 13, 3, 0)
        };
        container(
            column![
                text(title).size(name).color(self.skin.ink),
                (!help.is_empty()).then(|| text(help).size(note).color(self.skin.muted))
            ]
            .spacing(gap),
        )
        .padding([edge, 0])
        .width(Fill)
        .into()
    }

    /// A label with a small control on the right.
    fn row<'a>(
        &self,
        title: &'a str,
        help: impl text::IntoFragment<'a>,
        control: impl Into<El<'a>>,
    ) -> El<'a> {
        padded(
            row![self.words(title, help), control.into()]
                .spacing(20)
                .align_y(Alignment::Center),
        )
    }

    /// A label with a wide control, which moves below the label when space is short.
    fn wide<'a>(
        &self,
        title: &'a str,
        help: impl text::IntoFragment<'a>,
        control: impl Into<El<'a>>,
    ) -> El<'a> {
        if self.roomy {
            self.row(title, help, control)
        } else {
            self.below(title, help, control)
        }
    }

    fn below<'a>(
        &self,
        title: &'a str,
        help: impl text::IntoFragment<'a>,
        control: impl Into<El<'a>>,
    ) -> El<'a> {
        padded(column![self.words(title, help), control.into()].spacing(11))
    }

    fn switch<'a>(
        &self,
        title: &'a str,
        help: impl text::IntoFragment<'a>,
        on: bool,
        message: Option<Message>,
    ) -> El<'a> {
        self.row(title, help, self.toggle(on, message))
    }

    fn toggle(&self, on: bool, message: Option<Message>) -> Switch {
        Switch {
            on,
            message,
            skin: self.skin,
            still: self.still,
        }
    }

    /// One of a few options, all visible at once.
    fn track<'a, T: Copy + PartialEq + ToString + 'a>(
        &self,
        options: &'a [T],
        selected: T,
        live: bool,
        pick: fn(T) -> Message,
    ) -> Choice<'a> {
        Choice::track(
            options
                .iter()
                .map(|option| {
                    text(option.to_string())
                        .size(if self.big { 15 } else { 14 })
                        .into()
                })
                .collect(),
            options.iter().position(|option| *option == selected),
            self.skin,
            self.still,
        )
        .on_pick(live, move |i| pick(options[i]))
    }

    /// A line of text that changes softly with the choice above it.
    fn swap<'a>(&self, key: impl ToString, help: &'a str) -> El<'a> {
        Reveal::new(
            key.to_string(),
            container(
                text(help)
                    .size(if self.big { 15 } else { 13 })
                    .color(self.skin.muted),
            )
            .width(Fill),
            5.,
            self.skin.surface,
            self.still,
        )
        .into()
    }

    fn fold<'a>(&self, open: bool, content: impl Into<El<'a>>) -> El<'a> {
        Fold {
            open,
            content: content.into(),
            still: self.still,
        }
        .into()
    }

    /// A row that leads somewhere else.
    fn door<'a>(&self, title: &'a str, help: &'a str, message: Option<Message>) -> El<'a> {
        Press::new(
            self.words(title, help),
            message,
            Tone::Bare,
            self.skin,
            self.still,
        )
        .lean(icon(CHEVRON, 12.))
        .padding(15., 18.)
        .radius(15.)
        .width(Fill)
        .into()
    }

    fn working<'a>(&self, label: &'a str) -> El<'a> {
        row![
            Working {
                skin: self.skin,
                still: self.still
            },
            text(label).size(14).color(self.skin.muted)
        ]
        .spacing(10)
        .align_y(Alignment::Center)
        .into()
    }

    fn card<'a>(&self, rows: impl IntoIterator<Item = El<'a>>) -> El<'a> {
        let skin = self.skin;
        let mut body = column![].width(Fill);
        for (i, line) in rows.into_iter().enumerate() {
            if i > 0 {
                body = body.push(container(divider(skin)).padding([0, 18]));
            }
            body = body.push(line);
        }
        container(body)
            .width(Fill)
            .style(move |_| flat(skin.surface, 16.))
            .into()
    }

    fn group<'a>(&self, title: &'a str, rows: impl IntoIterator<Item = El<'a>>) -> El<'a> {
        column![
            container(
                text(title)
                    .size(if self.big { 16 } else { 14 })
                    .font(semibold())
                    .color(self.skin.muted)
            )
            .padding([0, 4]),
            self.card(rows)
        ]
        .spacing(9)
        .into()
    }
}

fn padded<'a>(content: impl Into<El<'a>>) -> El<'a> {
    container(content).padding([15, 18]).width(Fill).into()
}

/// Notes under a row, inside the same card.
fn under<'a>(content: impl Into<El<'a>>) -> El<'a> {
    container(content)
        .padding(iced::Padding {
            top: 0.,
            right: 18.,
            bottom: 15.,
            left: 18.,
        })
        .width(Fill)
        .into()
}

fn editor<'a>(
    content: &'a text_editor::Content,
    placeholder: &'a str,
    height: f32,
    skin: Skin,
    act: fn(text_editor::Action) -> Message,
) -> El<'a> {
    text_editor(content)
        .placeholder(placeholder)
        .on_action(act)
        .height(height)
        .padding(12)
        .size(14)
        .style(move |_, state| text_editor::Style {
            background: skin.base.into(),
            value: skin.ink,
            placeholder: skin.muted,
            selection: skin.ink.scale_alpha(0.22),
            border: border::rounded(11).width(1).color(
                if matches!(state, text_editor::Status::Focused { .. }) {
                    skin.accent
                } else {
                    skin.edge
                },
            ),
        })
        .into()
}

pub fn page(app: &CoreApp, skin: Skin) -> El<'_> {
    let wide = app.width >= 780.;
    let kit = Kit {
        skin,
        still: app.reduced(),
        big: app.width >= 1640.,
        roomy: app.width >= 940.,
        live: app.settings_editable(),
        steady: app.settings_editable() || app.saving,
    };
    let search = app.settings_query.trim();
    let sections = matching_sections(search);
    let section = if search.is_empty() || app.match_open {
        app.settings_section
    } else {
        ""
    };

    // Large windows get two columns, so a section uses the screen and lines stay readable.
    let split = kit.big;
    let mut body = column![].spacing(26).width(Fill);
    if section.is_empty() {
        let found = sections.iter().filter_map(|name| {
            let (name, _, intro, _) = SECTIONS.iter().find(|s| s.0 == *name)?;
            Some(kit.door(name, intro, Some(Message::Section(name))))
        });
        body = body.push(text("Results").size(26).font(semibold()));
        body = if sections.is_empty() {
            body.push(subtitle("Nothing matches. Try a simpler word.", skin))
        } else {
            body.push(kit.card(found))
                .push(subtitle("Press Enter to open the first match.", skin))
        };
    } else {
        let intro = SECTIONS.iter().find(|s| s.0 == section).map_or("", |s| s.2);
        body = body.push(
            column![
                text(section)
                    .size(if split { 32 } else { 26 })
                    .font(semibold()),
                text(intro)
                    .size(if split { 16 } else { 14 })
                    .color(skin.muted)
            ]
            .spacing(5),
        );
        let mut parts = content(app, &kit, section, search);
        body = if split && parts.len() > 1 {
            let right = parts.split_off(parts.len().div_ceil(2));
            body.push(
                row![
                    column(parts).spacing(26).width(Fill),
                    column(right).spacing(26).width(Fill)
                ]
                .spacing(26),
            )
        } else {
            body.extend(parts)
        };
    }
    let body = Reveal::new(section, body, 14., skin.base, kit.still);

    let find = input(skin, "Find a setting", &app.settings_query)
        .id("settings-search")
        .on_input(Message::SettingsQuery)
        .on_submit(Message::OpenMatch)
        .size(14)
        .padding([10, 12]);
    let selected = sections.iter().position(|name| *name == section);
    let options = sections
        .iter()
        .map(|name| {
            let code = SECTIONS.iter().find(|s| s.0 == *name).map_or("", |s| s.1);
            if wide {
                row![
                    icon(code, if split { 18. } else { 16. }),
                    text(*name).size(if split { 16 } else { 14 })
                ]
                .spacing(if split { 14 } else { 12 })
                .align_y(Alignment::Center)
                .into()
            } else {
                hint(container(icon(code, 17.)).center_x(42).center_y(26), name)
            }
        })
        .collect();
    let targets = sections.clone();
    let rail = Choice::rail(options, selected, skin, kit.still)
        .height(if split { 48. } else { 40. })
        .centered(!wide)
        .on_pick(true, move |i| Message::Section(targets[i]));

    let saved = app.notice.as_deref().map(|note| {
        row![icon(CHECK, 12.), text(note).size(13)]
            .spacing(7)
            .align_y(Alignment::Center)
    });
    let head = row![
        control(
            "\u{e72b}",
            "Return to conversation",
            Some(Message::ToggleInspector),
            skin
        ),
        text("Settings")
        .font(semibold())
        .size(20),
        // The slot is always here, so a saved note never moves the page.
        container(Reveal::new(
            app.notice.clone().unwrap_or_default().into_owned(),
            row![saved].height(20),
            4.,
            skin.base,
            kit.still,
        ))
        .center_x(Fill),
        kit.button("Done", Some(Message::ToggleInspector), Tone::Soft)
    ]
    .spacing(12)
    .align_y(Alignment::Center);

    let page = scrollable(container(body).padding(iced::Padding {
        top: 4.,
        right: 16.,
        bottom: 40.,
        left: 4.,
    }))
    .id(SETTINGS_BODY)
    .direction(scrollable::Direction::Vertical(
        scrollable::Scrollbar::new().width(6).scroller_width(6),
    ))
    .height(Fill)
    .width(Fill);
    let main: El<'_> = if wide {
        row![
            column![find, scrollable(container(rail).padding(4)).height(Fill)]
                .spacing(12)
                .width(if split { 290 } else { 222 }),
            page
        ]
        .spacing(if split { 40 } else { 28 })
        .height(Fill)
        .into()
    } else {
        column![
            find,
            row![
                scrollable(container(rail).padding(3))
                    .direction(scrollable::Direction::Vertical(
                        scrollable::Scrollbar::hidden()
                    ))
                    .height(Fill)
                    .width(48),
                page
            ]
            .spacing(12)
            .height(Fill)
        ]
        .spacing(14)
        .height(Fill)
        .into()
    };
    let rise = if kit.still {
        0.
    } else {
        app.panel_motion.interpolate(14., 0., app.now)
    };
    container(
        column![
            head,
            app.error.as_ref().map(|e| text(e).size(14).color(skin.bad)),
            main
        ]
        .spacing(18)
        .max_width(2400.)
        .height(Fill),
    )
    .center_x(Fill)
    .height(Fill)
    .padding({
        let edge = if wide { 28. } else { 14. };
        iced::Padding {
            top: edge + rise,
            bottom: 0.,
            ..iced::Padding::new(edge)
        }
    })
    .style(move |_| flat(skin.base, 0.))
    .into()
}

fn content<'a>(app: &'a CoreApp, kit: &Kit, section: &str, search: &str) -> Vec<El<'a>> {
    match section {
        "Appearance" => return appearance(app, kit),
        "Privacy" => return privacy(app, kit),
        "Voice" => return voice(app, kit),
        "About" => return about(app, kit),
        "Projects & memory" => {
            return remembered(app, kit);
        }
        "Images & video" => return making(app, kit),
        "Connectors & plugins" => return extras(app, kit),
        "Archived chats" => return archive(app, kit),
        "Usage" => return usage(app, kit),
        "Performance lab" => {
            return vec![kit.card([kit.door(
                "Open the lab",
                "Compare direct requests, agent work and context retrieval using temporary chats.",
                kit.live.then_some(Message::Lab("open")),
            )])];
        }
        _ => {}
    }
    let Some(settings) = &app.settings else {
        return vec![kit.card([padded(kit.working("Connecting to Core…"))])];
    };
    match section {
        "Personal" => personal(app, kit, settings),
        "Models" => models(app, kit, settings),
        "Agents & tools" => agents(app, kit, settings),
        "Advanced" => advanced(app, kit, settings, search),
        _ => Vec::new(),
    }
}

fn appearance<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    let skin = kit.skin;
    let mut themes = row![].spacing(12);
    for (i, name) in ["Dark", "Light", "System"].into_iter().enumerate() {
        let chosen = app.appearance() == name;
        let sample = Skin::new(if i == 2 {
            std::env::var("CORE_LIGHT").as_deref() == Ok("1")
        } else {
            i == 1
        });
        let line = |w, h, color| {
            container(Space::new().width(w).height(h)).style(move |_| flat(color, 4.))
        };
        let preview = container(row![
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
            .style(move |_| flat(sample.panel, 7.)),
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
        themes = themes.push(
            Press::new(
                column![
                    preview,
                    row![
                        text(name).size(14).width(Fill),
                        chosen.then(|| icon(CHECK, 13.))
                    ]
                    .height(18)
                    .align_y(Alignment::Center)
                ]
                .spacing(9),
                Some(Message::SetTheme(i as u8)),
                Tone::Tile,
                skin,
                kit.still,
            )
            .chosen(chosen)
            .padding(9., 9.)
            .radius(15.)
            .width(Fill),
        );
    }
    vec![
        column![
            themes,
            subtitle("System follows the Windows theme when Core opens.", skin)
        ]
        .spacing(11)
        .into(),
        kit.card([
            kit.switch(
                "Reduce motion",
                "Changes appear at once, without transitions.",
                app.reduced(),
                Some(Message::ToggleMotion),
            ),
            kit.switch(
                "GPU rendering",
                "Use the graphics card for the interface after restarting Core.",
                app.gpu(),
                Some(Message::ToggleGpu),
            ),
        ]),
    ]
}

fn usage<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    const RANGES: [Option<u32>; 4] = [Some(1), Some(7), Some(30), None];
    let skin = kit.skin;
    let ranges = Choice::track(
        ["24 hours", "7 days", "30 days", "All time"]
            .into_iter()
            .map(|label| text(label).size(14).into())
            .collect(),
        RANGES.iter().position(|days| *days == app.usage_days),
        skin,
        kit.still,
    )
    .on_pick(true, |i| Message::UsageDays(RANGES[i]));
    let tile = |name: &'static str, value: String| {
        container(column![text(value).size(26).font(semibold()), text(name).size(13).color(skin.muted)].spacing(3)).width(Fill)
    };
    let count = |n: Option<u64>| n.map_or_else(|| "–".to_owned(), compact_tokens);
    let mut note = None;
    let body: El<'_> = match &app.usage {
        Some(Ok(rows)) => match rows.iter().find(|r| r.days == app.usage_days).filter(|r| r.replies > 0) {
            Some(r) => {
                let total = r.input_tokens.zip(r.output_tokens).map(|(a, b)| a.saturating_add(b)).or(r.input_tokens).or(r.output_tokens);
                note = (r.measured < r.replies).then(|| {
                    text(format!("{} of {} replies have counts. The others are not in these numbers.", r.measured, r.replies))
                        .size(13)
                        .color(skin.muted)
                });
                let first = row![tile("Tokens", count(total)), tile("Replies", r.replies.to_string())].spacing(14);
                let second = row![tile("Read by the model", count(r.input_tokens)), tile("Written by the model", count(r.output_tokens))].spacing(14);
                if kit.roomy {
                    row![first, second].spacing(14).into()
                } else {
                    column![first, second].spacing(16).into()
                }
            }
            None => subtitle("Nothing in this period yet.", skin).into(),
        },
        Some(Err(e)) => text(format!("Usage unavailable · {e}")).size(14).color(skin.bad).into(),
        None => kit.working("Counting…"),
    };
    let refresh = hint(
        Press::new(icon("\u{e72c}", 14.), Some(Message::Section("Usage")), Tone::Bare, skin, kit.still).padding(10., 10.),
        "Count again",
    );
    let totals = padded(
        column![
            row![container(ranges).width(Fill), refresh].spacing(8).align_y(Alignment::Center),
            Reveal::new(format!("{:?}{}", app.usage_days, app.usage.is_some()), container(body).width(Fill), 6., skin.surface, kit.still),
            note
        ]
        .spacing(18),
    );
    let mut page = vec![kit.card([totals])];
    if app.daily.len() > 1 {
        page.push(kit.group("Last 30 days", [padded(days(app, kit))]));
    }
    page.push(
        subtitle("Counted from saved chats, projects and the archive. Deleted chats no longer count. Nothing here leaves this PC.", skin).into(),
    );
    page
}

/// A bar for each day. Tokens the model wrote sit on top of the ones it read.
fn days<'a>(app: &'a CoreApp, kit: &Kit) -> El<'a> {
    const TALL: f32 = 110.;
    let skin = kit.skin;
    let most = app.daily.iter().map(|d| d.input + d.output).max().unwrap_or(1).max(1) as f32;
    let bars = crate::day::last_days(30).into_iter().map(|date| {
        let day = app.daily.iter().find(|d| d.day == date);
        let part = |n: u64| if n == 0 { 0. } else { (n as f32 / most * TALL).max(2.) };
        let block = |height: f32, tint: iced::Color| container(Space::new().height(height)).width(Fill).style(move |_| flat(tint, 2.));
        let (read, wrote) = day.map_or((0, 0), |d| (d.input, d.output));
        let bar = column![
            Space::new().height(Fill),
            (wrote > 0).then(|| block(part(wrote), skin.accent)),
            block(if read > 0 { part(read) } else { 2. }, if read > 0 { skin.muted.scale_alpha(0.55) } else { skin.line })
        ]
        .spacing(1)
        .height(TALL + 6.);
        let label = match day {
            Some(d) => format!("{}  ·  {} read, {} written, {} {}", date, compact_tokens(d.input), compact_tokens(d.output), d.replies, if d.replies == 1 { "reply" } else { "replies" }),
            None => format!("{date}  ·  nothing"),
        };
        iced::widget::tooltip(bar, text(label).size(13).color(iced::Color::WHITE), iced::widget::tooltip::Position::Top)
            .padding(7)
            .snap_within_viewport(true)
            .style(|_| flat(iced::Color::BLACK, 7.))
            .into()
    });
    let key = |tint: iced::Color, label: &'static str| {
        row![container(Space::new().width(9).height(9)).style(move |_| flat(tint, 2.)), text(label).size(13).color(skin.muted)]
            .spacing(7)
            .align_y(Alignment::Center)
    };
    column![
        row(bars).spacing(if kit.roomy { 5 } else { 2 }),
        row![key(skin.muted.scale_alpha(0.55), "Read"), key(skin.accent, "Written"), Space::new().width(Fill), text("Today").size(13).color(skin.muted)]
            .spacing(18)
            .align_y(Alignment::Center)
    ]
    .spacing(12)
    .into()
}

fn archive<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    use crate::app::Forget;
    let skin = kit.skin;
    let words = app.archive_query.trim().to_lowercase();
    let all = app.conversations.iter().filter(|c| c.archived);
    let total = all.clone().count();
    if total == 0 {
        return vec![kit.card([padded(subtitle("Nothing in the archive. Put a chat away with Archive in its ⋯ menu.", skin))])];
    }
    let today = crate::day::today();
    let found: Vec<_> = all.filter(|c| c.title.to_lowercase().contains(&words)).collect();
    let live = |message: Message| kit.live.then_some(message);
    let sure = |label: String, help: &'static str| {
        padded(
            row![
                kit.words("Delete for good?", format!("{label} {help}")),
                kit.button("Keep", Some(Message::Forget(None)), Tone::Soft),
                kit.button("Delete", live(Message::ForgetNow), Tone::Strong)
            ]
            .spacing(8)
            .align_y(Alignment::Center),
        )
    };
    let shown = 100;
    let rows = found.iter().take(shown).map(|chat| {
        if app.forgetting == Some(Forget::One(chat.id)) {
            return sure(format!("“{}”", ellipsize(&chat.title, 40)), "and its messages cannot be brought back.");
        }
        let place = match (&chat.folder, chat.project_id.and_then(|id| app.projects.iter().find(|p| p.id == id))) {
            (Some(folder), _) => format!("Core  ·  {}", super::core::folder_name(folder)),
            (None, Some(project)) => format!("Thread  ·  {}", project.name),
            _ => "Thread".to_owned(),
        };
        let when = crate::day::heading(&chat.updated_at, today).map_or(String::new(), |day| format!("  ·  {day}"));
        let open = Press::new(
            kit.words(&chat.title, format!("{place}{when}")),
            app.can_browse().then_some(Message::Open(chat.id)),
            Tone::Bare,
            skin,
            kit.still,
        )
        .padding(9., 10.)
        .radius(11.)
        .width(Fill);
        let small = |code: &'static str, label: &'static str, message: Option<Message>| {
            hint(Press::new(icon(code, 15.), message, Tone::Bare, skin, kit.still).padding(10., 10.), label)
        };
        container(
            row![
                open,
                small("\u{e7a7}", "Bring back", live(Message::Archive(chat.id, false))),
                small("\u{e74d}", "Delete…", live(Message::Forget(Some(Forget::One(chat.id)))))
            ]
            .spacing(4)
            .align_y(Alignment::Center),
        )
        .padding([4, 8])
        .into()
    });
    let list: El<'_> = if found.is_empty() {
        kit.card([padded(subtitle("No archived chat has this in its title.", skin))])
    } else {
        kit.card(rows)
    };
    let head: El<'_> = if app.forgetting == Some(Forget::All) {
        kit.card([sure(
            if total == 1 { "The archived chat".to_owned() } else { format!("All {total} archived chats") },
            "and their messages cannot be brought back.",
        )])
    } else {
        row![
            input(skin, "Find by title", &app.archive_query).on_input(Message::ArchiveQuery).size(14).padding([9, 12]).width(Fill),
            kit.button("Delete all…", live(Message::Forget(Some(Forget::All))), Tone::Soft)
        ]
        .spacing(10)
        .align_y(Alignment::Center)
        .into()
    };
    let more = (found.len() > shown).then(|| subtitle(format!("The newest {shown} of {} are shown. Use the search to find others.", found.len()), skin).into());
    [head, list].into_iter().chain(more).collect()
}

fn personal<'a>(app: &'a CoreApp, kit: &Kit, settings: &'a Settings) -> Vec<El<'a>> {
    let skin = kit.skin;
    let name = row![
        input(skin, "Display name", app.name())
            .on_input(Message::ProfileName)
            .on_submit(Message::SaveProfile)
            .size(14)
            .width(if kit.roomy { 210.into() } else { Fill }),
        kit.button("Save name", Some(Message::SaveProfile), Tone::Soft)
    ]
    .spacing(8)
    .align_y(Alignment::Center);
    let count = app.instructions_editor.text().chars().count();
    let on = settings.core_prompt;
    let mut facts = vec![kit.switch(
        "Core system prompt",
        "Tells the model who it is, how to answer and what it can do here. Off sends only your own instructions.",
        on,
        kit.live.then_some(Message::ToggleCorePrompt),
    )];
    if on {
        let changed = app
            .assistant_name
            .as_ref()
            .is_some_and(|name| name.trim() != settings.assistant_name);
        let save = (kit.live && changed).then_some(Message::SaveAssistantName);
        let called = row![
            input(
                skin,
                "Core",
                app.assistant_name
                    .as_deref()
                    .unwrap_or(&settings.assistant_name)
            )
            .on_input(Message::AssistantName)
            .on_submit_maybe(save.clone())
            .size(14)
            .width(if kit.roomy { 210.into() } else { Fill }),
            kit.button(
                "Save name",
                save,
                if changed { Tone::Strong } else { Tone::Soft }
            )
        ]
        .spacing(8)
        .align_y(Alignment::Center);
        facts.extend([
            kit.wide("Assistant name", "What it calls itself.", called),
            kit.below(
                "Personality",
                settings.personality.about(),
                kit.track(
                    &Personality::ALL,
                    settings.personality,
                    kit.live,
                    Message::PickPersonality,
                ),
            ),
            kit.switch(
                "Date and time",
                "Gives the model today’s date and the time of each message, and corrects a reply that names another day as today.",
                settings.date_awareness,
                kit.live.then_some(Message::ToggleDate),
            ),
        ]);
    }
    vec![
        kit.group(
            "You",
            [
                kit.wide("Your name", "Shown in greetings. With the system prompt on, the model knows it too.", name),
                kit.switch(
                    "Neutral greeting",
                    "Leave your name and the time of day out of the greeting.",
                    app.neutral(),
                    Some(Message::Neutral),
                ),
                kit.wide(
                    "Answer length",
                    "How much detail to aim for.",
                    kit.track(&Verbosity::ALL, settings.verbosity, kit.live, Message::PickVerbosity),
                ),
            ],
        ),
        kit.group("System prompt", facts),
        kit.group(
            "Custom instructions",
            [padded(
                column![
                    subtitle("Added to every chat.", skin),
                    editor(
                        &app.instructions_editor,
                        "How should Core respond?",
                        132.,
                        skin,
                        Message::PersonalInstructions
                    ),
                    row![
                        text(format!("{count} / 16,000 characters"))
                            .size(13)
                            .color(if count > 16_000 { skin.bad } else { skin.muted })
                            .width(Fill),
                        kit.button(
                            "Save instructions",
                            (kit.live && app.personal_instructions.is_some())
                                .then_some(Message::SaveInstructions),
                            if app.personal_instructions.is_some() {
                                Tone::Strong
                            } else {
                                Tone::Soft
                            }
                        )
                    ]
                    .align_y(Alignment::Center)
                ]
                .spacing(11),
            )],
        ),
    ]
}

/// The size the engine loads with, and the question before it reloads.
fn engine_window<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    let skin = kit.skin;
    let mut context = Vec::new();
    if let Some(provider) = &app.provider
        && !provider.context_choices.is_empty()
    {
        let choice: El<'_> = if app.changing_context {
            kit.working("Reloading…")
        } else if kit.steady {
            pick_list(
                provider.context_choices.as_slice(),
                provider.engine_context,
                Message::PickEngineContext,
            )
            .text_size(14)
            .style(field_style)
            .menu_style(menu_surface)
            .padding([9, 12])
            .width(if kit.roomy { 210.into() } else { Fill })
            .into()
        } else {
            text(
                provider
                    .engine_context
                    .map_or_else(String::new, |c| c.to_string()),
            )
            .size(14)
            .color(skin.muted)
            .into()
        };
        context.push(kit.wide(
            "Engine context window",
            if app.changing_context {
                "Reloading the model with the new context…"
            } else if let Some(detail) = &provider.detail {
                detail
            } else if app.runs_file() {
                "How much of a chat the model can read. Larger sizes need more memory and can make it slower."
            } else {
                "How much of a chat Qwen can read. Large sizes wait in system RAM, not on the GPU."
            },
            choice,
        ));
    }
    if let Some(target) = app.pending_context {
        let note = app
            .provider
            .as_ref()
            .and_then(|p| p.context_notes.get(&target.0.to_string()));
        context.push(padded(
            column![
                note.map(|note| text(note.as_str()).size(13).color(skin.muted)),
                text(if app.engine_state == "ready" {
                    format!("Reload Core’s model at {target}? Loading may take a minute. Core will try the previous profile if loading fails.")
                } else {
                    format!("Reload the shared engine at {target}? Other clients may be interrupted.")
                })
                .size(14),
                row![
                    kit.button(
                        "Reload",
                        kit.live.then_some(Message::ConfirmContext(true)),
                        Tone::Strong
                    ),
                    kit.button(
                        "Cancel",
                        kit.live.then_some(Message::ConfirmContext(false)),
                        Tone::Bare
                    )
                ]
                .spacing(8)
            ]
            .spacing(11),
        ));
    }
    context
}

use crate::model_file::{Part, Step};

fn models<'a>(app: &'a CoreApp, kit: &Kit, settings: &'a Settings) -> Vec<El<'a>> {
    let skin = kit.skin;
    let current = app.model();
    let mut rows = Vec::new();
    use crate::cloud::Choice;
    let mut choices = app.places();
    let elsewhere = !choices.is_empty();
    choices.extend(app.provider.iter().flat_map(|p| &p.models).cloned().map(Choice::Model));
    if !choices.is_empty() && kit.steady {
        rows.push(
            kit.wide(
                "Model",
                if elsewhere { "The list also switches between this PC and your online services." } else { "You can also press Ctrl+K and type “Use model”." },
                pick_list(choices, current.cloned().map(Choice::Model), Choice::message)
                    .placeholder("Choose model")
                    .text_size(14)
                    .style(field_style)
                    .menu_style(menu_surface)
                    .padding([9, 12])
                    .width(if kit.roomy { 280.into() } else { Fill }),
            ),
        );
    } else {
        rows.push(
            kit.wide(
                "Model",
                "",
                text(current.map_or("No model connected", |m| m.id.as_str()))
                    .size(14)
                    .color(skin.muted),
            ),
        );
    }
    if let Some(model) = current
        && model.capabilities.reasoning.len() > 1
    {
        let picking = app.effort_menu.is_some();
        let effort = kit
            .track(
                &model.capabilities.reasoning,
                settings.reasoning,
                kit.live,
                Message::PickEffort,
            )
            .marked(app.effort_menu);
        rows.push(
            column![
                kit.wide(
                    "Reasoning effort",
                    "How long the model may think. Alt+E",
                    effort
                ),
                kit.fold(
                    picking,
                    under(
                        text("← → to move   ·   Enter to choose   ·   Esc to close")
                            .size(13)
                            .color(skin.muted)
                    )
                )
            ]
            .into(),
        );
    }
    rows.push(
        column![
            kit.wide(
                "Inference profile",
                "How Core balances speed and thinking.",
                kit.track(
                    &Optimization::ALL,
                    settings.optimization,
                    kit.live,
                    Message::PickOptimization
                )
            ),
            under(kit.swap(
                settings.optimization,
                match settings.optimization {
                    Optimization::Standard =>
                        "Uses the selected model effort. Protects answer space when context limits output.",
                    Optimization::Speed =>
                        "Uses quick replies for simple tasks and more thinking for complex requests.",
                    Optimization::Deep =>
                        "Gives complex and unclassified requests more room for reasoning.",
                }
            ))
        ]
        .into(),
    );
    let active = app.inference.as_ref().map_or_else(
        || "The server Core sends prompts to.".into(),
        |e| if app.runs_file() { "llama.cpp, run by Core".into() } else if app.leaves().is_some() { "Not used now. A service on the internet answers.".into() } else { format!("{} · {}", e.kind, e.base_url) },
    );
    let mut window = engine_window(app, kit);
    if window.is_empty() {
        window.push(
            kit.row(
                "Loaded size",
                "This server sets its own context window.",
                text(current.and_then(|m| m.context).map_or_else(
                    || "Unknown".into(),
                    |n| crate::domain::EngineContext(n).to_string(),
                ))
                .size(14)
                .color(skin.muted),
            ),
        );
    }
    let editing = app.endpoint_edit.is_some();
    vec![
        kit.card(rows),
        online(app, kit),
        kit.group("Context window", window),
        kit.group(
            "On this PC",
            [column![
                kit.row(
                    "Server",
                    active,
                    (!editing).then(|| kit.button(
                        "Change",
                        kit.live.then_some(Message::EditEndpoint),
                        Tone::Soft
                    ))
                    .map_or_else(|| Space::new().into(), El::from)
                ),
                kit.fold(
                    editing,
                    under(
                        column![
                            text("Choose the adapter and enter the local server URL ending in /v1. Cancel keeps the current endpoint.")
                                .size(13)
                                .color(skin.muted),
                            endpoint_form(
                                app,
                                skin,
                                app.endpoint_edit.as_deref().unwrap_or_default()
                            )
                        ]
                        .spacing(11)
                    )
                )
            ]
            .into()]
            .into_iter()
            .chain(model_file(app, kit)),
        ),
    ]
}

/// Services on the internet. Nothing is sent there before someone signs in and chooses one.
fn online<'a>(app: &'a CoreApp, kit: &Kit) -> El<'a> {
    use crate::cloud::{Act, Service};
    let skin = kit.skin;
    let Some(cloud) = &app.desk.cloud else {
        return Space::new().into();
    };
    let send = |act| kit.live.then_some(Message::Cloud(act));
    let here = |url: &str, kind: &str| app.inference.as_ref().is_some_and(|e| e.kind == kind && e.base_url == url);
    let mut rows = Vec::new();
    if let Some(name) = app.leaves() {
        rows.push(kit.row(
            "Your chats leave this PC",
            format!("Messages, attached files, matching memories and tool results go to {name}. Pilot stays off, because it would send your screen."),
            kit.button("Use this PC", send(Act::Local), Tone::Strong),
        ));
    }
    let plan = &cloud.chatgpt;
    let using = app.inference.as_ref().is_some_and(|e| e.kind == "chatgpt");
    rows.push(match plan.state.as_str() {
        "ready" => kit.row(
            "ChatGPT plan",
            if plan.account.is_empty() { "Signed in.".to_owned() } else { format!("Signed in as {}.", plan.account) },
            row![
                (!using).then(|| kit.button("Use it", kit.live.then(|| Message::UseServer("chatgpt".into(), "https://api.openai.com/v1".into())), Tone::Strong)),
                using.then(|| kit.button("Manage usage", Some(Message::OpenLink(plan.manage.clone())), Tone::Soft)),
                kit.button("Sign out", send(Act::SignOut), Tone::Bare),
            ]
            .spacing(8),
        ),
        "waiting" => kit.row("ChatGPT plan", "Finish the sign-in in your browser.", kit.button("Open again", send(Act::SignIn), Tone::Soft)),
        _ => kit.row(
            "ChatGPT plan",
            if plan.detail.is_empty() { "Use the GPT models of your own ChatGPT account. You sign in on the page of OpenAI, and Core never sees your password." } else { plan.detail.as_str() },
            kit.button("Continue with ChatGPT", send(Act::SignIn), Tone::Strong),
        ),
    });
    if using && !plan.noticed {
        rows.push(kit.row("You’re using your ChatGPT plan", "Replies in Core count toward the limits of your plan.", kit.button("Got it", Some(Message::Cloud(Act::Noticed)), Tone::Soft)));
    }
    for service in cloud.services.iter().filter(|s| s.saved) {
        let active = here(&service.base_url, "cloud");
        rows.push(kit.row(
            &service.name,
            if active { "In use, with your API key." } else { "Your API key is saved, encrypted for your Windows account." },
            row![
                (!active).then(|| kit.button("Use it", kit.live.then(|| Message::UseServer("cloud".into(), service.base_url.clone())), Tone::Soft)),
                kit.button("Remove key", send(Act::Forget(service.base_url.clone())).filter(|_| !active), Tone::Bare),
            ]
            .spacing(8),
        ));
    }
    let mut choices: Vec<Service> = cloud.services.iter().filter(|s| !s.saved).cloned().collect();
    choices.push(Service { id: "custom".into(), name: "Another service".into(), base_url: String::new(), keys: String::new(), saved: false });
    rows.push(kit.row(
        "API key",
        "For a service you have an account with. It bills you for what you use.",
        pick_list(choices, app.desk.picked.clone(), |s| Message::Cloud(Act::Pick(s)))
            .placeholder("Choose a service")
            .text_size(14)
            .padding(8)
            .style(field_style)
            .menu_style(menu_surface),
    ));
    if let Some(service) = &app.desk.picked {
        let custom = service.id == "custom";
        rows.push(under(
            column![
                custom.then(|| super::input(skin, "Address, such as https://example.com/v1", &app.desk.address).on_input(|t| Message::Cloud(Act::Address(t))).size(14)),
                row![
                    super::input(skin, "Paste the key", &app.desk.key)
                        .secure(true)
                        .on_input(|t| Message::Cloud(Act::Key(t)))
                        .on_submit(Message::Cloud(Act::Save))
                        .size(14)
                        .width(Fill),
                    kit.button("Save and use", send(Act::Save).filter(|_| !app.desk.key.trim().is_empty()), Tone::Strong),
                    (!custom).then(|| kit.button("Get a key", Some(Message::OpenLink(service.keys.clone())), Tone::Bare)),
                ]
                .spacing(8)
                .align_y(Alignment::Center)
            ]
            .spacing(8)
            .padding(iced::padding::top(12)),
        ));
    }
    kit.group("On the internet", rows)
}

/// Connected services, plugins and the person's own skills.
fn extras<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    use crate::extras::{Act, Ask};
    let (skin, desk) = (kit.skin, &app.extras);
    let send = |act| kit.live.then_some(Message::Extras(act));
    let Some(list) = &desk.connectors else {
        return vec![kit.card([padded(kit.working("Loading…"))])];
    };
    let removing = |id: &str| desk.leaving.as_deref() == Some(id);
    let mut rows = Vec::new();
    for item in list {
        let mut buttons = row![].spacing(8).align_y(Alignment::Center);
        if item.enabled && item.state == "sign_in" && item.detail.is_empty() {
            buttons = buttons.push(kit.button("Sign in", send(Act::SignIn(item.id.clone())), Tone::Strong));
        } else if item.enabled && matches!(item.state.as_str(), "failed" | "off" | "sign_in") {
            buttons = buttons.push(kit.button("Try again", send(Act::Retry(item.id.clone())), Tone::Soft));
        }
        if item.enabled {
            let id = item.id.clone();
            buttons = buttons.push(pick_list(Ask::ALL, Some(item.ask), move |ask| Message::Extras(Act::Ask(id.clone(), ask))).text_size(14).padding(8).style(field_style).menu_style(menu_surface));
        }
        buttons = buttons
            .push(kit.button(if removing(&item.id) { "Really remove" } else { "Remove" }, send(Act::Remove(item.id.clone())), if removing(&item.id) { Tone::Strong } else { Tone::Bare }))
            .push(kit.toggle(item.enabled, send(Act::Enable(item.id.clone(), !item.enabled))));
        rows.push(kit.wide(&item.name, item.about(), buttons));
    }
    let remote = desk.source.trim_start().to_lowercase().starts_with("http");
    let empty = desk.source.trim().is_empty();
    let program = !empty && !remote;
    rows.push(kit.below(
        "Add a connector",
        "Paste what the instructions of an MCP server show: an https address, a command such as npx …, or its JSON.",
        column![
            super::input(skin, "https://… or npx … or { \"mcpServers\": … }", &desk.source).on_input(|t| Message::Extras(Act::Source(t))).on_submit(Message::Extras(Act::Add)).size(14).width(Fill),
            remote.then(|| super::input(skin, "Access token, only if the service gave you one", &desk.token).secure(true).on_input(|t| Message::Extras(Act::Token(t))).size(14).width(Fill)),
            program.then(|| text("This starts a program on your PC with your rights. Only add one from someone you trust.").size(14).color(skin.muted)),
            row![kit.button("Add", send(Act::Add).filter(|_| !empty), Tone::Strong), kit.button("Find connectors", Some(Message::OpenLink("https://github.com/modelcontextprotocol/servers".into())), Tone::Bare)].spacing(8),
        ]
        .spacing(10),
    ));
    let mut cards = vec![kit.group("Connectors", rows)];

    let mut rows = Vec::new();
    for plugin in desk.plugins.iter().filter(|p| !p.own()) {
        let missing = !plugin.connectors.is_empty() && !plugin.connectors.iter().all(|name| list.iter().any(|c| c.name == *name));
        rows.push(kit.wide(
            &plugin.name,
            plugin.summary(),
            row![
                (missing && plugin.enabled).then(|| kit.button("Show its connectors", send(Act::Bring(plugin.id.clone())), Tone::Soft)),
                kit.button(if removing(&plugin.id) { "Really remove" } else { "Remove" }, send(Act::RemovePlugin(plugin.id.clone())), if removing(&plugin.id) { Tone::Strong } else { Tone::Bare }),
                kit.toggle(plugin.enabled, send(Act::Turn(plugin.id.clone(), !plugin.enabled))),
            ]
            .spacing(8)
            .align_y(Alignment::Center),
        ));
    }
    rows.push(kit.wide(
        "Add a plugin",
        "A folder or zip with skills and connectors. Plugins made for Claude Code fit too. Nothing in it runs by itself.",
        row![kit.button("Folder…", send(Act::PickFolder), Tone::Soft), kit.button("File…", send(Act::PickFile), Tone::Soft)].spacing(8),
    ));
    cards.push(kit.group("Plugins", rows));

    let mut rows = Vec::new();
    for skill in desk.plugins.iter().filter(|p| p.own()).flat_map(|p| &p.skills) {
        rows.push(kit.row(
            &skill.name,
            skill.about.as_str(),
            row![
                control("\u{e70f}", "Edit", send(Act::OpenSkill(skill.path.clone())), skin),
                control("\u{e74d}", "Delete", send(Act::DropSkill(skill.path.clone())), skin)
            ],
        ));
    }
    if desk.writing {
        rows.push(padded(
            column![
                super::input(skin, "Name, such as Weekly report", &desk.name).on_input(|t| Message::Extras(Act::Name(t))).size(14),
                super::input(skin, "When to use it, such as: when I ask for my weekly report", &desk.about).on_input(|t| Message::Extras(Act::About(t))).size(14),
                editor(&desk.text, "How it should be done, step by step", 190., skin, |a| Message::Extras(Act::Text(a))),
                row![kit.button("Save skill", send(Act::SaveSkill).filter(|_| desk.complete()), Tone::Strong), kit.button("Cancel", Some(Message::Extras(Act::Compose(false))), Tone::Bare)].spacing(8),
            ]
            .spacing(10),
        ));
    } else {
        rows.push(kit.row("Write a skill", "Instructions for something you do often. The model reads them when your request fits.", kit.button("New skill", send(Act::Compose(true)), Tone::Soft)));
    }
    cards.push(kit.group("Your skills", rows));
    cards
}

/// Programs and services that make pictures and videos.
fn making<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    use crate::studio::Act;
    let Some(found) = &app.studio.makers else {
        return vec![kit.card([padded(kit.working("Looking for image programs…"))])];
    };
    let send = |act| kit.live.then_some(Message::Studio(act));
    let choose = |kind: &str| {
        let (all, chosen) = found.of(kind);
        pick_list(all, chosen, |maker| Message::Studio(Act::Pick(maker))).placeholder("Nothing found").text_size(14).padding(8).style(field_style).menu_style(menu_surface)
    };
    let (_, image) = found.of("image");
    let (_, video) = found.of("video");
    let mut rows = vec![
        kit.wide(
            "Pictures",
            match &image {
                Some(maker) if maker.remote => "Your description goes to OpenAI, which bills your API key.",
                Some(_) => "Made on this PC.",
                None if found.makers.iter().any(|m| m.kind == "image") => "Choose one. A service bills your API key.",
                None => "Start ComfyUI or Stable Diffusion WebUI, and Core finds it.",
            },
            choose("image"),
        ),
        kit.wide("Videos", if video.is_some() { "Made on this PC. A few seconds of video can take many minutes." } else { "Needs ComfyUI with Wan 2.2 5B, or a workflow of your own." }, choose("video")),
    ];
    rows.push(kit.row(
        "Missing something?",
        "Both programs are free and run on this PC. For OpenAI, save an API key under Models.",
        row![kit.button("Look again", send(Act::Look), Tone::Soft), kit.button("Get ComfyUI", Some(Message::OpenLink("https://www.comfy.org/download".into())), Tone::Bare)].spacing(8),
    ));
    let mut own: Vec<El<'a>> = found
        .workflows
        .iter()
        .map(|name| kit.row(name, "Your ComfyUI workflow", control("\u{e74d}", "Remove", send(Act::DropWorkflow(name.clone())), kit.skin)))
        .collect();
    own.push(kit.row("Add a workflow", "For any other image or video model. In ComfyUI choose File, then Export (API).", kit.button("File…", send(Act::AddWorkflow), Tone::Soft)));
    vec![
        kit.group("What Core uses", rows),
        kit.group("ComfyUI workflows", own),
        subtitle("In Thread, open the + menu and choose Create image or Create video. You can also just ask for a picture.", kit.skin).into(),
    ]
}

fn own_voice<'a>(app: &'a CoreApp, kit: &Kit) -> Option<El<'a>> {
    use crate::studio::Act;
    let voice = app.studio.voice.as_ref()?;
    if voice.voices.is_empty() {
        return Some(kit.card([padded(kit.words("Core's voice", "This PC has no voice installed."))]));
    }
    let chosen = voice.voices.iter().find(|v| v.id == voice.voice).or(voice.voices.first()).cloned();
    Some(kit.card([
        kit.wide(
            "Core's voice",
            "For talking with Core and reading replies aloud. These voices come with Windows and work offline. More are in Windows Settings under Speech.",
            pick_list(voice.voices.clone(), chosen, |v| Message::Studio(Act::Speaker(v))).text_size(14).padding(8).style(field_style).menu_style(menu_surface),
        ),
        kit.wide(
            "Speed",
            match voice.rate { ..=-1 => "Slow", 0..=1 => "Normal", 2..=3 => "Fast", _ => "Very fast" },
            row![
                kit.button("Slower", Some(Message::Studio(Act::Rate(voice.rate - 1))), Tone::Soft),
                kit.button("Faster", Some(Message::Studio(Act::Rate(voice.rate + 1))), Tone::Soft),
                kit.button("Try it", Some(Message::Studio(Act::Say("Hello. This is how I sound when we talk.".into()))), Tone::Bare),
            ]
            .spacing(8),
        ),
    ]))
}

/// The model file that Core runs itself, and llama.cpp when it is missing.
fn model_file<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    let Some(file) = &app.model_file else {
        return vec![];
    };
    let press = |label, step, tone| kit.button(label, kit.live.then_some(Message::ModelFile(step)), tone);
    let ready = !file.active && file.size > 0 && !file.program.is_empty();
    let mut rows = vec![kit.row(
        "Model file",
        file.about(),
        row![
            ready.then(|| press("Use it", Step::Use, Tone::Strong)),
            press(if file.model.is_empty() { "Choose…" } else { "Change…" }, Step::Choose(Part::Model), Tone::Soft),
        ]
        .spacing(8),
    )];
    if file.needs_program() || file.downloading {
        let control: El<'a> = if file.downloading {
            text(file.progress()).size(14).color(kit.skin.muted).into()
        } else {
            row![press("Get", Step::Get, Tone::Strong), press("I have it", Step::Choose(Part::Program), Tone::Bare)].spacing(8).into()
        };
        rows.push(kit.row("llama.cpp is missing", "The free program that runs the file. About 31 MB, from its page on GitHub.", control));
    }
    rows
}

fn agents<'a>(app: &'a CoreApp, kit: &Kit, settings: &'a Settings) -> Vec<El<'a>> {
    let skin = kit.skin;
    let tools = settings.verification != Verification::Off;
    let mode = kit.switch(
        "Tools in Thread",
        "Thread looks things up, calculates and tests code when a question needs it. It never changes your files. Without tools it only talks.",
        tools,
        kit.live.then_some(Message::PickVerification(if tools {
            Verification::Off
        } else {
            Verification::Auto
        })),
    );
    let access = app.access();
    let core = column![
        kit.wide(
            "What Core may do",
            if app.in_core() && app.selected.is_some() {
                "For the Core chat that is open now."
            } else {
                "For new Core chats. Each chat keeps its own choice."
            },
            kit.track(
                &crate::domain::Access::ALL,
                access,
                kit.live && (app.in_core() || app.selected.is_none()),
                |access| Message::Core(crate::space::Act::Access(access))
            )
        ),
        under(kit.swap(access, access.about())),
        kit.row(
            "Context size",
            "When a Core chat grows past this, old results are cleared and earlier work becomes a summary.",
            pick_list(
                crate::space::Budget::choices(app.model().and_then(|m| m.context).unwrap_or(32768)),
                Some(crate::space::Budget(settings.core_context)),
                |budget| Message::Core(crate::space::Act::Budget(budget))
            )
            .text_size(14)
            .padding(8)
            .style(super::field_style)
            .menu_style(super::menu_surface)
        ),
    ];
    let checks = column![
        kit.switch(
            "Automatic code checks",
            "Run the code in a Thread reply and repair what fails.",
            settings.auto_verify,
            kit.live.then_some(Message::ToggleAutoVerify),
        ),
        kit.fold(
            settings.auto_verify,
            under(column![
                kit.button(
                    if app.test_options {
                        "Hide independent tests"
                    } else {
                        "Attach independent tests"
                    },
                    (!app.busy()).then_some(Message::ToggleTestOptions),
                    Tone::Soft
                ),
                kit.fold(
                    app.test_options,
                    column![
                        Space::new().height(11),
                        text("Python tests for the next prompt. Import from candidate.")
                            .size(13)
                            .color(skin.muted),
                        Space::new().height(8),
                        editor(
                            &app.verification_tests,
                            "from candidate import …",
                            105.,
                            skin,
                            Message::EditVerificationTests
                        )
                    ]
                )
            ])
        )
    ];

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
    let mut rows = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for tool in app.tool_catalog.iter().filter(|tool| {
        matches!(
            tool.permission.as_str(),
            "sandbox_python" | "mcp" | "specialist"
        )
    }) {
        if !seen.insert(&tool.permission) {
            continue;
        }
        let granted = settings.tool_permissions.contains(&tool.permission);
        let help = tool
            .unavailable
            .as_deref()
            .unwrap_or(match tool.permission.as_str() {
                "sandbox_python" => "Run code in an isolated sandbox.",
                "mcp" => "Use the services you configured.",
                "specialist" => "Hand part of a task to another model.",
                _ => "",
            });
        let state: El<'_> = if tool.confirmation {
            container(text("Asks each time").size(13).color(skin.muted))
                .padding([5, 11])
                .style(move |_| flat(skin.panel, 10.))
                .into()
        } else {
            kit.toggle(
                granted,
                kit.live
                    .then(|| Message::ToggleToolPermission(tool.permission.clone())),
            )
            .into()
        };
        let title = project_permission(&tool.permission);
        let line = kit.row(title, help, state);
        if tool.permission != "sandbox_python" {
            rows.push(line);
            continue;
        }
        let offered = granted
            && !app
                .project
                .as_ref()
                .is_some_and(|p| p.denied.iter().any(|k| k == "sandbox_python"));
        rows.push(
            column![
                line,
                kit.fold(
                    offered,
                    under(
                        kit.button(
                            if app.allow_execution {
                                "Revoke next-turn access"
                            } else {
                                "Authorize Python for the entire next turn"
                            },
                            (kit.live && offered && tool.unavailable.is_none())
                                .then_some(Message::AllowExecution),
                            Tone::Soft
                        )
                    )
                )
            ]
            .into(),
        );
    }
    if !names.is_empty() {
        rows.push(padded(kit.words("Ready without asking", names.join(" · "))));
    }
    let on = app.web_on();
    let web = column![
        kit.switch(
            "Web search",
            if app.web_blocked() {
                "This project blocks web access."
            } else {
                "Thread and Core search the web when a question needs it. The search words go to DuckDuckGo, and pages load from your connection."
            },
            on,
            (kit.live && !app.web_blocked()).then_some(Message::Web),
        ),
        kit.fold(
            on,
            column![
                kit.wide(
                    "When the model wants to use the web",
                    "Pages that did not come from you or a search always ask first.",
                    kit.track(
                        &crate::domain::WebApproval::ALL,
                        settings.web_approval,
                        kit.live,
                        Message::PickWebApproval
                    )
                ),
            ]
        )
    ];
    vec![
        kit.group("Web", [web.into()]),
        kit.group("Core", [core.into()]),
        kit.group("Thread", [mode]),
        kit.fold(
            tools,
            column![
                kit.group("Code", [checks.into()]),
                (!rows.is_empty()).then(|| kit.group("Tools allowed in Thread", rows))
            ]
            .spacing(26),
        ),
    ]
}

fn privacy<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    const MODES: [(&str, &str, &str); 3] = [
        (
            "offline",
            "Offline",
            "Requests stay on this device. Only loopback connections are allowed.",
        ),
        (
            "local-first",
            "Local-first",
            "Web search can be used when you turn it on. Search words go to DuckDuckGo, and pages load from this PC.",
        ),
        (
            "connected",
            "Connected",
            "Web search and the services you configured. Approved calls send their arguments to those services.",
        ),
    ];
    let skin = kit.skin;
    let next = app.network_live.clone();
    // Configured services start with Core, so only they need a restart.
    let waiting =
        next == "connected" && std::env::var("CORE_NETWORK").as_deref() != Ok("connected");
    let label = |mode: &str| {
        MODES
            .iter()
            .find(|m| m.0 == mode)
            .map_or_else(|| mode.to_owned(), |m| m.1.to_owned())
    };
    let index = MODES.iter().position(|m| m.0 == next);
    let modes = Choice::track(
        MODES.iter().map(|m| text(m.1).size(14).into()).collect(),
        index,
        skin,
        kit.still,
    )
    .on_pick(kit.live, |i| Message::NetworkMode(MODES[i].0));
    let network = column![
        kit.wide("Network access", "What Core itself may reach.", modes),
        under(kit.swap(&next, index.map_or("", |i| MODES[i].2)))
    ];
    let mut activity = vec![kit.row(
        "Recent connections",
        if app.network.is_empty() {
            "Nothing loaded yet."
        } else {
            "The latest attempts, including blocked ones."
        },
        kit.button("Refresh", Some(Message::Network), Tone::Soft),
    )];
    if !app.network.is_empty() {
        let mut list = column![].spacing(7);
        for e in app.network.iter().take(6) {
            let target = if e["allowed"].as_bool().unwrap_or(false) {
                let place = if e["local"] == true { "on this PC" } else { "internet" };
                e["port"].as_u64().map_or_else(|| place.to_owned(), |port| format!("{place}, port {port}"))
            } else {
                "blocked by Core".to_string()
            };
            let what = match e["event"].as_str().unwrap_or("") {
                "socket.getaddrinfo" | "socket.gethostbyname" => "Looked up an address",
                "socket.sendto" | "socket.sendmsg" => "Sent data",
                _ => "Opened a connection",
            };
            list = list.push(
                text(format!("{}  ·  {what}  ·  {target}", ago(e["at"].as_u64())))
                .size(13)
                .color(skin.muted),
            );
        }
        activity.push(padded(list));
    }
    vec![
        column![kit.group(
            "Network",
            [
                padded(kit.words(
                    "This session",
                    if waiting {
                        format!(
                            "{} · telemetry off. Restart Core to start configured services.",
                            label(&next)
                        )
                    } else {
                        format!("{} · telemetry off", label(&next))
                    },
                )),
                network.into(),
            ],
        ),
        subtitle(
            "Automatic updates are a separate choice in About.",
            skin,
        )]
        .spacing(11)
        .into(),
        kit.group(
            "Your data",
            [kit.row(
                "Back up database",
                "Save a copy of all your chats. To import a single chat, drop its .corechat file here. It goes into Personal.",
                kit.button(
                    "Back up",
                    kit.live.then_some(Message::ExportChat(None)),
                    Tone::Soft,
                ),
            ),
            kit.row(
                "Bring chats from ChatGPT or Claude",
                "Ask that app for a data export and choose the ZIP file here. It is only read on this PC.",
                kit.button("Choose…", kit.live.then_some(Message::Studio(crate::studio::Act::Import)), Tone::Soft),
            )],
        ),
        kit.group("Network activity", activity),
    ]
}

fn voice<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    let skin = kit.skin;
    let say = Message::Dictation;
    let Some(status) = &app.speech.status else {
        return vec![kit.card([padded(kit.working("Checking dictation…"))])];
    };
    let size = format!("{:.0} MB", status.total as f64 / 1e6);
    let model = match status.state.as_str() {
        "ready" => kit.row(
            "Speech recognition",
            "Installed. It runs on the processor while you dictate, and stops when it has been idle for five minutes.",
            kit.button(
                "Remove",
                (!app.listening()).then_some(say(Dictation::Remove)),
                Tone::Bare,
            ),
        ),
        "downloading" => padded(
            column![
                kit.words(
                    "Downloading speech recognition",
                    format!("{:.0} of {size}", status.done as f64 / 1e6),
                ),
                super::assist::bar(status.done, status.total, skin)
            ]
            .spacing(11),
        ),
        "missing" => kit.row(
            "Speech recognition",
            if status.detail.is_empty() {
                format!("A one-time download of {size}. After that, dictation works offline.")
            } else {
                status.detail.clone()
            },
            kit.button("Download", Some(say(Dictation::Install)), Tone::Strong),
        ),
        _ => padded(kit.words("Speech recognition", "Dictation needs Windows.")),
    };
    let mut cards = vec![kit.card([model])];
    cards.extend(own_voice(app, kit));
    if let Some(settings) = &app.speech.settings {
        let mut devices = vec![DEFAULT_DEVICE.to_owned()];
        devices.extend(settings.devices.iter().cloned());
        let chosen = if settings.device.is_empty() {
            DEFAULT_DEVICE.to_owned()
        } else {
            settings.device.clone()
        };
        cards.push(
            kit.card([kit.wide(
                "Microphone",
                if settings.devices.is_empty() {
                    "Windows found no microphone."
                } else {
                    "Automatic takes the Windows default, but a real microphone before a webcam."
                },
                pick_list(devices, Some(chosen), |name| {
                    Message::Dictation(Dictation::Device(name))
                })
                .text_size(14)
                .style(field_style)
                .menu_style(menu_surface)
                .padding([9, 12])
                .width(if kit.roomy { 280.into() } else { Fill }),
            )]),
        );
        cards.push(kit.card([kit.below(
            "Your words",
            "One name or term per line, spelled your way. Add how it may be heard after an equals sign, such as Qwen = quen, kwen. Core tells you when it applies one.",
            column![
                editor(
                    &app.speech.vocabulary,
                    "PolyStrata",
                    170.,
                    skin,
                    |action| Message::Dictation(Dictation::Edit(action))
                ),
                kit.button("Save words", Some(say(Dictation::Save)), Tone::Soft)
            ]
            .spacing(11),
        )]));
    }
    cards.push(
        subtitle(
            "Press the microphone or Ctrl+D, speak, then press Done. The text joins your draft, where you can edit it before sending. Esc discards it. Core keeps no audio and sends none.",
            skin,
        )
        .into(),
    );
    cards
}

fn remembered<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    let skin = kit.skin;
    let say = Message::Memories;
    let mode = app.settings.as_ref().map(|settings| settings.memory);
    let index = mode.and_then(|mode| MemoryMode::ALL.iter().position(|m| m.0 == mode));
    let choice = Choice::track(
        MemoryMode::ALL
            .iter()
            .map(|m| text(m.1).size(14).into())
            .collect(),
        index,
        skin,
        kit.still,
    )
    .on_pick(kit.steady, |i| {
        Message::Memories(Remember::Mode(MemoryMode::ALL[i].0))
    });
    let mut rows = vec![
        column![
            kit.wide("Memory", "What Core keeps between chats.", choice),
            index.map(|i| under(kit.swap(i, MemoryMode::ALL[i].2)))
        ]
        .into(),
    ];
    let entry = input(
        skin,
        if app.memories.editing.is_some() {
            "Change this memory"
        } else {
            "Add something for Core to remember"
        },
        &app.memories.text,
    )
    .on_input(|text| Message::Memories(Remember::Text(text)))
    .on_submit(say(Remember::Save))
    .width(Fill);
    rows.push(padded(
        row![
            entry,
            app.memories.editing.is_some().then(|| kit.button(
                "Cancel",
                Some(say(Remember::Edit(None))),
                Tone::Bare
            )),
            kit.button(
                "Save",
                (!app.memories.text.trim().is_empty()).then_some(say(Remember::Save)),
                Tone::Soft
            )
        ]
        .spacing(10)
        .align_y(Alignment::Center),
    ));
    let mut saved: Vec<El<'a>> = Vec::new();
    for memory in app.memories.rows.iter().take(200) {
        let day = memory.updated.get(..10).unwrap_or_default();
        let mut about = vec![day.to_owned()];
        if let Some(project) = &memory.project {
            about.push(format!("only in {project}"));
        }
        about.push(match (&memory.chat_title, memory.origin.as_str()) {
            (Some(title), _) => format!("from “{}”", ellipsize(title, 40)),
            (None, "user") => "added by you".to_owned(),
            _ => "from a deleted chat".to_owned(),
        });
        if let Some(previous) = &memory.previous {
            about.push(format!("before: {}", ellipsize(previous, 60)));
        }
        saved.push(kit.row(
            &memory.text,
            about.join("  ·  "),
            row![
                control(
                    "\u{e70f}",
                    "Edit",
                    Some(say(Remember::Edit(Some(memory.clone())))),
                    skin
                ),
                control(
                    "\u{e74d}",
                    "Forget",
                    Some(say(Remember::Delete(memory.id))),
                    skin
                )
            ],
        ));
    }
    let mut cards = vec![kit.card(rows)];
    if saved.is_empty() {
        cards.push(
            subtitle(
                if app.memories.loaded {
                    "Nothing saved yet."
                } else {
                    "Loading…"
                },
                skin,
            )
            .into(),
        );
    } else {
        cards.push(kit.group("Saved", saved));
        cards.push(
            row![
                kit.button("Export", Some(say(Remember::Export)), Tone::Soft),
                if app.memories.clearing {
                    kit.button(
                        "Forget all of it",
                        Some(say(Remember::Clear(true))),
                        Tone::Strong,
                    )
                } else {
                    kit.button(
                        "Forget everything…",
                        Some(say(Remember::Clear(false))),
                        Tone::Bare,
                    )
                },
            ]
            .spacing(10)
            .into(),
        );
    }
    cards.push(kit.group(
        "Files",
        [kit.door(
            "Files and notes in this chat",
            "Add or remove them. Files shared with a project reach every chat in it.",
            (app.settings_editable() || app.busy()).then_some(Message::Sources),
        )],
    ));
    cards.push(
        subtitle(
            "Core adds only memories that match your message, and treats them as notes, never as instructions. It refuses passwords, keys, and card or identity numbers.",
            skin,
        )
        .into(),
    );
    cards
}

fn about<'a>(app: &'a CoreApp, kit: &Kit) -> Vec<El<'a>> {
    let skin = kit.skin;
    let version = padded(kit.words(
        "Core",
        format!(
            "{} · Unsigned. Copyright © 2026 jeremymhayes and contributors. Free software under the GNU AGPL 3.0, without any warranty. You may share and change it under that license. Your data stays in your own profile.",
            crate::update::CURRENT
        ),
    ));
    let build = kit.row(
        if crate::update::KIND == "Release" { "Release build" } else { "Preview build" },
        crate::update::build(),
        kit.button("Copy", Some(Message::CopyDiagnostics(format!("Core {} · {}", crate::update::CURRENT, crate::update::build()))), Tone::Soft),
    );
    let source = kit.row(
        "Source code",
        "The full source, the license and the notices of the parts from others.",
        kit.button("Open GitHub", Some(Message::OpenLink("https://github.com/LocalCoreAI/Core".into())), Tone::Soft),
    );
    let problems = kit.group(
        "Problems",
        [kit.row(
            "Report a problem",
            "Copies a report with the version of Core and Windows, the kind of model server and recent crashes. It holds no chats or file names. Nothing is sent until you paste it.",
            row![
                kit.button("Copy report", Some(Message::CopyReport), Tone::Soft),
                kit.button("Open GitHub", Some(Message::OpenLink("https://github.com/LocalCoreAI/Core/issues/new".into())), Tone::Soft),
            ]
            .spacing(8),
        )],
    );
    if !app.updatable {
        return vec![
            kit.card([version, build, source]),
            problems,
            kit.group(
                "Updates",
                [padded(subtitle(
                    "This copy was not installed with Setup, so it cannot update itself.",
                    skin,
                ))],
            ),
        ];
    }
    let on = app.updates() == Some(true);
    let status: El<'_> = match &app.update {
        State::Checking => kit.working("Checking GitHub…"),
        State::Downloading(_) => kit.working("Downloading the update…"),
        other => {
            let (line, color) = match other {
                State::Current => ("You have the latest version.".into(), skin.muted),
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
                _ => ("Not checked yet.".into(), skin.muted),
            };
            text(line).size(14).color(color).into()
        }
    };
    let next = if matches!(app.update, State::Ready(_)) {
        kit.button(
            "Restart and update",
            app.can_restart().then_some(Message::InstallUpdate),
            Tone::Strong,
        )
    } else {
        kit.button(
            "Check now",
            (!matches!(app.update, State::Checking | State::Downloading(_)))
                .then_some(Message::CheckUpdate),
            Tone::Soft,
        )
    };
    let mut updates = vec![
        kit.switch(
            "Automatic updates",
            "Checks GitHub when Core opens and every six hours, then downloads new versions. You choose when to restart. This also runs in Offline mode. GitHub sees your IP address and Core version. No chats or settings are sent.",
            on,
            Some(Message::Updates(!on)),
        ),
        padded(
            row![container(status).width(Fill), next]
                .spacing(18)
                .align_y(Alignment::Center),
        ),
    ];
    if let State::Ready(offer) | State::Downloading(offer) = &app.update
        && !offer.notes.trim().is_empty()
    {
        updates.push(padded(
            column![
                text(format!("What’s new in {}", offer.version))
                    .size(15)
                    .font(semibold()),
                app.release.as_ref().map(|notes| {
                    // Pictures in the notes stay alt text, and links ask the browser. Nothing is loaded here.
                    let mut style = super::answer::settings(14., app.theme(), skin);
                    style.h1_size = 19.into();
                    style.h2_size = 17.into();
                    style.h3_size = 15.into();
                    iced::widget::markdown::view_with(notes.items(), style, &super::answer::Reader(skin))
                })
            ]
            .spacing(8),
        ));
    }
    vec![kit.card([version, build, source]), kit.group("Updates", updates), problems]
}

fn advanced<'a>(app: &'a CoreApp, kit: &Kit, settings: &'a Settings, search: &str) -> Vec<El<'a>> {
    let skin = kit.skin;
    let cap = || {
        let mut presets = Vec::new();
        if let Some(max) = app.model().and_then(|m| m.context) {
            presets = [4, 8, 16, 32, 64, 128, 256, 400, 512, 768, 1024]
                .into_iter()
                .map(|k| k * 1024)
                .filter(|n| *n <= max)
                .map(EngineContext)
                .collect();
        }
        let quick = (!presets.is_empty() && kit.steady).then(|| {
            under(
                pick_list(presets, None::<EngineContext>, Message::PickCap)
                    .style(field_style)
                    .menu_style(menu_surface)
                    .placeholder("Apply a common size")
                    .padding([8, 12])
                    .text_size(14),
            )
        });
        column![
            limit(app, kit, TokenLimit::Context, settings.context_window),
            quick
        ]
        .into()
    };
    let found = wants_context(search);
    let mut groups = Vec::new();
    // How much the engine loaded and how much of it a chat may use answer the same search.
    let mut context = engine_window(app, kit);
    context.push(cap());
    context.push(kit.wide(
        "Conversation context",
        "What to keep when a chat grows long.",
        kit.track(
            &ContextPolicy::ALL,
            settings.context_policy,
            kit.live,
            Message::PickContextPolicy,
        ),
    ));
    groups.push(kit.group(if found { "Matching settings" } else { "Context" }, context));

    let mut answers = vec![limit(
        app,
        kit,
        TokenLimit::Output,
        (settings.output == "fixed").then_some(settings.max_tokens),
    )];
    if app
        .model()
        .is_some_and(|model| model.capabilities.reasoning_budget)
        && settings.reasoning != Effort::Instant
    {
        answers.push(limit(
            app,
            kit,
            TokenLimit::Thinking,
            settings.reasoning_budget_tokens,
        ));
        answers.push(limit(
            app,
            kit,
            TokenLimit::AnswerReserve,
            settings.answer_reserve,
        ));
    }
    groups.push(kit.group("Answer limits", answers));

    if settings.verification != Verification::Off {
        let agent = &settings.agent;
        groups.push(
            column![
                kit.group(
                    "Limits for one Thread reply",
                    [
                        (TokenLimit::ToolCalls, Some(agent.calls)),
                        (TokenLimit::AgentRounds, Some(agent.rounds)),
                        (
                            TokenLimit::VerificationAttempts,
                            Some(agent.verification_attempts)
                        ),
                        (TokenLimit::WallTime, agent.wall_seconds),
                        (TokenLimit::AgentThinking, agent.reasoning_tokens),
                    ]
                    .map(|(field, value)| limit(app, kit, field, value))
                ),
                subtitle("Thread stops at the first limit it reaches. With Web on, 6 or more calls get 8 extra for looking things up. A Core task has its own limit of 80 model requests. From this page it uses the chat cap, the output limit, the thinking threshold and the deadline.", skin)
            ]
            .spacing(11)
            .into(),
        );
    }
    groups.push(
        subtitle(
            "The chat cap includes input and output within the active allocation. K means 1,024 tokens.",
            skin,
        )
        .into(),
    );
    groups
}

fn limit<'a>(app: &'a CoreApp, kit: &Kit, field: TokenLimit, saved: Option<u32>) -> El<'a> {
    let skin = kit.skin;
    let (title, blank, help) = match field {
        TokenLimit::Output => (
            "Total output limit",
            "Automatic",
            "Blank lets Core use up to half of the context. A number sets a fixed limit up to 32,768, including thinking.",
        ),
        TokenLimit::Thinking => (
            "Thinking threshold",
            "Automatic",
            "1–32,767 tokens for each model request, in Thread and Core. A task with many requests adds up to more. Must be below the output limit.",
        ),
        TokenLimit::AnswerReserve => (
            "Answer reserve",
            "Automatic",
            "1–32,767 tokens. Keeps space for the final answer.",
        ),
        TokenLimit::Context => (
            "Chat cap",
            "Automatic",
            "256–1,048,576 tokens, up to model capacity. Blank uses the server allocation.",
        ),
        TokenLimit::ToolCalls => ("Tool call limit", "Calls", "1–16 per run · default 6."),
        TokenLimit::AgentRounds => (
            "Model request limit",
            "Requests",
            "How often the model is asked for one reply. Looking something up and then answering takes 2. 2–12 · default 5.",
        ),
        TokenLimit::WallTime => (
            "Run deadline in seconds",
            "None",
            "1–7,200 seconds. Blank for no deadline.",
        ),
        TokenLimit::AgentThinking => (
            "Total reasoning limit",
            "Automatic",
            "0–32,768 tokens for all requests of one Thread reply together.",
        ),
        TokenLimit::VerificationAttempts => (
            "Verification attempts",
            "Attempts",
            "How often Core checks code in a reply. 3 means one check and up to two repairs. 1–6 · default 3.",
        ),
    };
    let draft = app.token_limit_edits.get(&field);
    let shown = draft.cloned().or(saved.map(|v| v.to_string()));
    let steps = match field {
        TokenLimit::ToolCalls => Some((1, 16)),
        TokenLimit::AgentRounds => Some((2, 12)),
        TokenLimit::VerificationAttempts => Some((1, 6)),
        _ => None,
    };
    let mut value = text_input(blank, shown.as_deref().unwrap_or_default())
        .size(14)
        .padding([8, 10])
        .align_x(if steps.is_some() {
            Alignment::Center
        } else {
            Alignment::Start
        })
        .width(if steps.is_some() { 46 } else { 118 })
        .style(move |theme, status| text_input::Style {
            value: skin.ink,
            placeholder: skin.muted,
            background: skin.panel.into(),
            selection: skin.ink.scale_alpha(0.22),
            border: border::rounded(9).width(1).color(
                if matches!(status, text_input::Status::Focused { .. }) {
                    skin.accent
                } else {
                    iced::Color::TRANSPARENT
                },
            ),
            ..text_input::default(theme, status)
        });
    if kit.steady {
        value = value
            .on_input(move |value| Message::EditLimit(field, value))
            .on_submit(Message::SaveLimit(field));
    }
    let changed = draft.is_some_and(|d| d.trim() != saved.map_or(String::new(), |v| v.to_string()));
    let apply = changed.then(|| {
        kit.button(
            "Apply",
            kit.live.then_some(Message::SaveLimit(field)),
            Tone::Strong,
        )
    });
    let control: El<'_> = if let (Some((min, max)), Some(now)) = (steps, saved) {
        let step = |code, next: Option<u32>| {
            Press::new(
                icon(code, 11.),
                next.filter(|_| kit.live && !changed)
                    .map(|next| Message::StepLimit(field, next)),
                Tone::Bare,
                skin,
                kit.still,
            )
            .padding(10., 10.)
            .radius(10.)
        };
        let stepper = container(
            row![
                step("\u{e738}", now.checked_sub(1).filter(|n| *n >= min)),
                value,
                step("\u{e710}", Some(now + 1).filter(|n| *n <= max))
            ]
            .align_y(Alignment::Center),
        )
        .padding(2)
        .style(move |_| flat(skin.panel, 12.));
        row![apply, stepper]
            .spacing(8)
            .align_y(Alignment::Center)
            .into()
    } else {
        row![apply, value]
            .spacing(8)
            .align_y(Alignment::Center)
            .into()
    };
    kit.row(title, help, control)
}

#[test]
fn every_section_is_found_by_its_own_words() {
    for (name, _, intro, words) in SECTIONS {
        assert!(!intro.is_empty());
        for word in words.split(' ').chain([name]) {
            assert!(matching_sections(word).contains(&name), "{name}: {word}");
        }
    }
    assert!(matching_sections("zzz").is_empty());
}

#[cfg(test)]
mod tests;
