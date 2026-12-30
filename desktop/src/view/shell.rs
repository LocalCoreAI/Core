//! The frame around a chat: the title bar with its menus, and the sidebar.
use super::*;
use iced::widget::column;
use crate::{app::MENUS, chrome, domain::Space as Mode, space::Act};

fn tool(code: &'static str, label: &'static str, message: Option<Message>, skin: Skin) -> Element<'static, Message> {
    hint(
        button(container(icon(code, 14.)).center_x(chrome::TOOL).center_y(30))
            .padding(0)
            .on_press_maybe(message)
            .style(move |_, state| {
                let mut style = styled(skin, ButtonLook::Quiet, state);
                if state == button::Status::Disabled {
                    style.text_color = skin.muted.scale_alpha(0.4);
                }
                style
            }),
        label,
    )
}

/// Minimize, maximize and close fill their whole corner when the mouse is on them, as Windows does it.
fn caption(code: &'static str, label: &'static str, message: Message, skin: Skin) -> Element<'static, Message> {
    let close = matches!(message, Message::Quit);
    hint(
        button(container(icon(code, 11.)).center_x(chrome::BUTTON).center_y(chrome::HEIGHT))
            .padding(0)
            .on_press(message)
            .style(move |_, state| {
                let on = matches!(state, button::Status::Hovered | button::Status::Pressed);
                button::Style {
                    background: on.then(|| if close { Color::from_rgb8(196, 43, 28) } else { skin.line }.into()),
                    text_color: if on && close { Color::WHITE } else { skin.ink },
                    ..button::Style::default()
                }
            }),
        label,
    )
}

pub fn title_bar(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let open = app.sidebar_open();
    let mut bar = row![
        Space::new().width(chrome::EDGE),
        tool("\u{e700}", if open { "Close sidebar  ·  Ctrl+B" } else { "Open sidebar  ·  Ctrl+B" }, Some(Message::ToggleSidebar), skin),
        tool("\u{e72b}", "Back  ·  Alt+Left", app.can_travel(-1).then_some(Message::Travel(-1)), skin),
        tool("\u{e72a}", "Forward  ·  Alt+Right", app.can_travel(1).then_some(Message::Travel(1)), skin),
    ]
    .height(chrome::HEIGHT)
    .align_y(Alignment::Center);
    for (i, name) in MENUS.into_iter().enumerate() {
        let here = app.menu == Some(i);
        let entry = button(container(text(name).size(14)).center_x(chrome::MENU).center_y(30))
            .padding(0)
            .on_press(Message::Menu(i))
            .style(move |_, state| styled(skin, if here { ButtonLook::Selected } else { ButtonLook::Quiet }, state));
        // Only an open menu follows the mouse.
        bar = bar.push(if app.menu.is_some() {
            Element::from(iced::widget::mouse_area(entry).on_enter(Message::MenuOver(i)))
        } else {
            entry.into()
        });
    }
    let place = if app.lab_open {
        "Performance lab"
    } else if !open && app.selected.is_some() && app.width >= 760. {
        app.title()
    } else {
        ""
    };
    bar = bar.push(
        container(subtitle(ellipsize(place, 70), skin).wrapping(text::Wrapping::None))
            .center_x(Fill)
            .clip(true),
    );
    if app.chrome {
        let (code, label) = if app.maximized { ("\u{e923}", "Restore") } else { ("\u{e922}", "Maximize") };
        bar = bar
            .push(caption("\u{e921}", "Minimize", Message::Minimize, skin))
            .push(caption(code, label, Message::Maximize, skin))
            .push(caption("\u{e8bb}", "Close", Message::Quit, skin));
    }
    container(bar).width(Fill).style(move |_| flat(skin.panel, 0.)).into()
}

/// A date, a folder or "Pinned". The line and the room above keep it apart from the chats.
fn heading(code: Option<&'static str>, label: String, first: bool, skin: Skin) -> Element<'static, Message> {
    container(
        row![
            code.map(|code| icon(code, 12.).color(skin.ink)),
            text(label).size(13).font(semibold()).color(skin.ink).wrapping(text::Wrapping::None),
            container(Space::new().height(1)).width(Fill).style(move |_| flat(skin.line, 0.)),
        ]
        .spacing(9)
        .align_y(Alignment::Center),
    )
    .padding(iced::Padding { top: if first { 8. } else { 22. }, right: 10., bottom: 7., left: 10. })
    .into()
}

pub fn history_list(app: &CoreApp, skin: Skin, dialog: bool) -> iced::widget::Column<'_, Message> {
    let mut history = column![].spacing(1).width(Fill);
    let looking = dialog && !app.history_query.trim().is_empty();
    let found = if looking { app.matches() } else { vec![] };
    if looking {
        history = history.push(search_summary(app, &found, skin));
    }
    let first = if dialog { app.search_result() } else { app.selected };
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
            let (code, label) = if looking {
                (None, space_chats(item.kind).to_owned())
            } else if pinned {
                (Some("\u{e718}"), "Pinned".into())
            } else if app.in_core() {
                (Some("\u{e8b7}"), item.folder.as_deref().map_or("No folder", core::folder_name).to_owned())
            } else {
                (None, crate::day::heading(&item.updated_at, today).unwrap_or_else(|| "Recent".into()))
            };
            if label != group {
                history = history.push(heading(code, ellipsize(&label, 26).into_owned(), !any, skin));
                group = label;
                any = true;
            }
            let selected = first == Some(item.id);
            let hit = if dialog { app.hits.get(&item.id) } else { None };
            let chat = button(column![
                container(
                    text(if app.working_chat() == Some(item.id) {
                        Cow::Owned(format!("{} · {}", if app.asks() { "Waiting" } else { "Working" }, ellipsize(&item.title, 16)))
                    } else if app.has_draft(item.id) {
                        Cow::Owned(format!("Draft · {}", ellipsize(&item.title, 18)))
                    } else {
                        ellipsize(&item.title, if dialog { 62 } else { 40 })
                    })
                    .wrapping(text::Wrapping::None)
                    .size(14.5),
                )
                .width(Fill)
                .height(21)
                .clip(true),
                hit.map(|h| container(text(ellipsize(&h.snippet, 28)).size(13).color(skin.muted).wrapping(text::Wrapping::None))
                    .height(19)
                    .width(Fill)
                    .clip(true))
            ])
            .width(Fill)
            .padding([7, 10])
            .on_press_maybe(app.can_browse().then_some(Message::Open(item.id)))
            .style(move |_, status| button::Style {
                text_color: if selected { skin.ink } else { mix(skin.muted, skin.ink, 0.55) },
                ..styled(skin, if selected { ButtonLook::Selected } else { ButtonLook::Quiet }, status)
            });
            history = history.push(hint(chat, item.title.as_str()));
        }
    }
    if !any && !looking {
        let line = if app.checking {
            "Loading chats…"
        } else if !app.connected() {
            "History temporarily unavailable"
        } else if dialog && app.archived {
            "No archived chats"
        } else if app.in_core() {
            "No Core chats yet"
        } else {
            "No chats yet"
        };
        history = history.push(container(subtitle(line, skin)).padding(12));
    }
    history
}

/// One line of a menu.
pub fn nav<'a>(
    skin: Skin,
    glyph: &'static str,
    title: impl Into<Cow<'a, str>>,
    shortcut: &'static str,
    message: Option<Message>,
    selected: bool,
) -> Element<'a, Message> {
    let title: Cow<'a, str> = title.into();
    button(
        row![
            container(icon(glyph, 15.)).center_x(18),
            text(title).size(14.5).width(Fill).wrapping(text::Wrapping::None),
            text(shortcut).size(12.5)
        ]
        .align_y(Alignment::Center)
        .spacing(11),
    )
    .width(Fill)
    .padding([8, 11])
    .on_press_maybe(message)
    .style(move |_, state| {
        let mut style = styled(skin, if selected { ButtonLook::Selected } else { ButtonLook::Quiet }, state);
        style.text_color = if state == button::Status::Disabled { skin.muted.scale_alpha(0.55) } else { skin.ink };
        style
    })
    .into()
}

fn entries(list: Vec<crate::app::Entry>, at: Option<usize>, skin: Skin) -> iced::widget::Column<'static, Message> {
    list.into_iter().enumerate().fold(column![].spacing(1), |items, (i, (glyph, title, shortcut, message))| {
        items.push(if title.is_empty() {
            container(divider(skin)).padding([5, 8]).into()
        } else {
            nav(skin, glyph, title, shortcut, message, at == Some(i))
        })
    })
}

pub fn menu_items(app: &CoreApp, skin: Skin) -> iced::widget::Column<'static, Message> {
    entries(app.menu_actions(), app.menu_index, skin)
}

/// The project a new Thread chat belongs to, and the way to another one.
fn projects(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let name = app.project.as_ref().map_or(Cow::Borrowed("Projects"), |p| ellipsize(&p.name, 22));
    let open = app.projects_open;
    let head = button(
        row![
            container(icon("\u{e8b7}", 16.)).center_x(20),
            text(name).size(15).font(semibold()).width(Fill).wrapping(text::Wrapping::None),
            icon(if open { "\u{e70e}" } else { "\u{e70d}" }, 10.)
        ]
        .spacing(10)
        .align_y(Alignment::Center),
    )
    .width(Fill)
    .padding([10, 12])
    .on_press(Message::ProjectsMenu)
    .style(move |_, state| button::Style {
        text_color: skin.ink,
        ..styled(skin, ButtonLook::Quiet, state)
    });
    let list = open.then(|| {
        container(scrollable(entries(app.project_menu(), None, skin)).direction(slim()))
            .max_height((app.height * 0.4).clamp(150., 330.))
            .padding(6)
            .style(move |_| flat(skin.surface, 14.))
    });
    column![head, list].spacing(4).into()
}

fn slim() -> scrollable::Direction {
    scrollable::Direction::Vertical(scrollable::Scrollbar::new().width(4).scroller_width(4).spacing(3))
}

/// The last week in tokens. It is counted from the chats on this PC, so there is nothing to sign in to.
fn usage(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let week = match &app.usage {
        Some(Ok(rows)) => rows.iter().find(|r| r.days == Some(7)).and_then(|r| {
            let total = r.input_tokens.unwrap_or(0) + r.output_tokens.unwrap_or(0);
            (total > 0).then(|| format!("{} this week", compact_tokens(total)))
        }),
        _ => None,
    };
    button(
        row![
            container(icon("\u{e9d9}", 16.)).center_x(20),
            text("Usage").size(14.5).width(Fill),
            week.map(|week| text(week).size(13).color(skin.muted))
        ]
        .spacing(10)
        .align_y(Alignment::Center),
    )
    .padding([10, 12])
    .width(Fill)
    .on_press(Message::Preferences("Usage"))
    .style(move |_, state| button::Style {
        text_color: skin.ink,
        ..styled(skin, ButtonLook::Quiet, state)
    })
    .into()
}

pub fn sidebar(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let modes = Choice::track(
        Mode::ALL
            .iter()
            .map(|space| {
                let (code, about) = match space {
                    Mode::Thread => ("\u{e8bd}", "Talk, ask and search the web  ·  Ctrl+1"),
                    Mode::Core => ("\u{e756}", "Work on files and run commands  ·  Ctrl+2"),
                };
                hint(
                    row![icon(code, 17.), text(space.to_string()).size(16).font(semibold())]
                        .spacing(10)
                        .align_y(Alignment::Center),
                    about,
                )
            })
            .collect(),
        Some(app.in_core().into()),
        Skin { panel: skin.surface, ..skin },
        app.reduced(),
    )
    .height(42.)
    .fill()
    .on_pick(app.can_browse(), |i| Message::Core(Act::Go(Mode::ALL[i])));
    let new = button(
        row![
            container(icon("\u{e70f}", 16.)).center_x(20),
            text("New chat").size(15).font(semibold()).width(Fill),
            text("Ctrl+N").size(12.5).color(skin.muted)
        ]
        .spacing(10)
        .align_y(Alignment::Center),
    )
    .width(Fill)
    .padding([11, 12])
    .on_press_maybe(app.can_browse().then_some(Message::Create))
    .style(move |_, state| button::Style {
        text_color: skin.ink,
        border: border::rounded(12),
        ..styled(skin, ButtonLook::Line, state)
    });
    container(
        column![
            // These stay in place. Only the chats below them scroll.
            modes,
            new,
            (!app.in_core()).then(|| projects(app, skin)),
            // Said here, next to the entries that cannot be used, and for as long as that is so.
            working_note(app, skin),
            scrollable(history_list(app, skin, false)).height(Fill).direction(slim()),
            divider(skin),
            usage(app, skin),
        ]
        .spacing(7),
    )
    .height(Fill)
    .width(if app.width < 740.0 { Fill } else { Length::Fixed(app.sidebar_size()) })
    .padding(iced::Padding { top: 8., right: 12., bottom: 10., left: 12. })
    .style(move |_| flat(skin.panel, 0.0))
    .into()
}
