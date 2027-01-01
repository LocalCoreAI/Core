//! The changes in the folder with a commit, and the programs that run in the background.
use iced::{
    Alignment, Element, Fill, Font, border,
    widget::{Space, checkbox, column, container, pick_list, row, scrollable, text, text_editor},
};

use super::{
    ButtonLook, Press, Skin, Tone, action, button, core, divider, ellipsize, field_style, flat, hint, icon, input, menu_surface,
    semibold, styled, subtitle,
};
use crate::{
    app::{CoreApp, Message},
    steps::time,
    work::{Act, File},
};

fn act(act: Act) -> Message {
    Message::Work(act)
}

fn mono<'a>(body: impl text::IntoFragment<'a>) -> iced::widget::Text<'a> {
    text(body).font(Font::MONOSPACE).size(13)
}

/// The branch and the number of changed files, next to the folder.
pub fn chip<'a>(app: &'a CoreApp, room: f32, skin: Skin) -> Option<Element<'a, Message>> {
    let git = app.desk_work.git.as_ref().filter(|g| g.repository && room > 620.)?;
    let count = git.files.len() as u64 + git.more;
    Some(hint(
        Press::new(
            row![
                text(ellipsize(&git.branch, 18)).size(14),
                (count > 0).then(|| text(count.to_string()).size(13).color(skin.muted))
            ]
            .spacing(7)
            .align_y(Alignment::Center),
            Some(act(Act::Page)),
            if app.desk_work.page { Tone::Soft } else { Tone::Bare },
            skin,
            app.reduced(),
        )
        .padding(8., 10.),
        "Git: see what changed and commit it",
    ))
}

fn file_row<'a>(app: &'a CoreApp, file: &'a File, skin: Skin) -> Element<'a, Message> {
    let shown = app.desk_work.shown.as_ref().filter(|(path, ..)| *path == file.path);
    let path = file.path.clone();
    let word = match file.state.as_str() {
        "new" => "new",
        "deleted" => "deleted",
        "conflict" => "conflict",
        _ => "",
    };
    let line = row![
        checkbox(app.desk_work.chosen(file))
            .on_toggle_maybe((file.state != "conflict").then_some(move |_| act(Act::Choose(path.clone()))))
            .size(17)
            .style(move |_, status| {
                let (checkbox::Status::Active { is_checked } | checkbox::Status::Hovered { is_checked } | checkbox::Status::Disabled { is_checked }) = status;
                checkbox::Style {
                    background: if is_checked { skin.ink } else { skin.base }.into(),
                    icon_color: skin.base,
                    border: border::rounded(5).width(1).color(if is_checked { skin.ink } else { skin.edge }),
                    text_color: None,
                }
            }),
        button(
            row![
                container(mono(file.path.as_str()).color(skin.ink).wrapping(text::Wrapping::None)).width(Fill).clip(true),
                file.private.then(|| subtitle("may hold secrets", skin)),
                (!word.is_empty()).then(|| subtitle(word, skin)),
                (file.added > 0).then(|| mono(format!("+{}", file.added)).color(skin.good)),
                (file.removed > 0).then(|| mono(format!("−{}", file.removed)).color(skin.bad)),
                icon(if shown.is_some() { "\u{e70e}" } else { "\u{e70d}" }, 8.).color(skin.muted),
            ]
            .spacing(10)
            .align_y(Alignment::Center)
        )
        .padding([7, 9])
        .width(Fill)
        .on_press(act(Act::Show(file.path.clone())))
        .style(move |_, state| styled(skin, ButtonLook::Quiet, state)),
    ]
    .spacing(9)
    .align_y(Alignment::Center);
    let Some((_, rows, cut)) = shown else {
        return line.into();
    };
    column![
        line,
        if rows.is_empty() { subtitle("Nothing to show, such as a change of its permissions only.", skin).into() } else { core::sheet(core::lines(rows, skin), 380., skin) },
        (*cut || rows.len() > 400).then(|| subtitle("This is only the beginning of the change.", skin)),
    ]
    .spacing(6)
    .padding(iced::Padding::ZERO.bottom(8))
    .into()
}

pub fn page<'a>(app: &'a CoreApp, skin: Skin) -> Element<'a, Message> {
    let desk = &app.desk_work;
    let Some(git) = &desk.git else {
        return container(subtitle("Looking at the folder…", skin)).center(Fill).into();
    };
    let live = app.settings_editable() && !desk.working;
    let chosen = git.files.iter().filter(|f| desk.chosen(f)).count();
    let (added, removed) = git.files.iter().fold((0, 0), |(a, r), f| (a + f.added, r + f.removed));
    let mut state = Vec::new();
    if git.ahead > 0 {
        state.push(format!("{} not pushed yet", git.ahead));
    }
    if git.behind > 0 {
        state.push(format!("{} newer online", git.behind));
    }
    let mut top = row![
        text("Changes").size(24).font(semibold()),
        pick_list(git.branches.as_slice(), Some(&git.branch), |name: String| act(Act::Branch(name, false)))
            .text_size(14)
            .style(field_style)
            .menu_style(menu_surface)
            .padding(8),
        action(if desk.branch.is_some() { "Cancel" } else { "New branch" }, live.then_some(act(Act::NewBranch)), skin, ButtonLook::Quiet),
        subtitle(state.join("  ·  "), skin),
        Space::new().width(Fill),
    ]
    .spacing(10)
    .align_y(Alignment::Center);
    top = top
        .push(action("Refresh", Some(act(Act::Refresh)), skin, ButtonLook::Quiet))
        .push(action("Back to chat", Some(act(Act::Page)), skin, ButtonLook::Line));
    let mut body = column![top].spacing(14);
    if let Some(name) = &desk.branch {
        let make = (live && !name.trim().is_empty()).then(|| act(Act::Branch(name.clone(), true)));
        body = body.push(
            row![
                input(skin, "Name of the new branch", name).on_input(|name| act(Act::BranchName(name))).on_submit_maybe(make.clone()).width(320).size(14),
                action("Create", make, skin, ButtonLook::Primary)
            ]
            .spacing(8)
            .align_y(Alignment::Center),
        );
    }
    if git.files.is_empty() {
        body = body.push(divider(skin)).push(subtitle("Nothing has changed since the last commit.", skin));
    } else {
        let count = git.files.len() as u64 + git.more;
        body = body
            .push(
                row![
                    text(format!("{count} file{}", if count == 1 { "" } else { "s" })).size(15),
                    mono(format!("+{added}")).color(skin.good),
                    mono(format!("−{removed}")).color(skin.bad),
                    Space::new().width(Fill),
                    action("Choose all or none", live.then_some(act(Act::ChooseAll)), skin, ButtonLook::Quiet)
                ]
                .spacing(10)
                .align_y(Alignment::Center),
            )
            .push(divider(skin));
        let list = git.files.iter().fold(column![].spacing(2), |list, file| list.push(file_row(app, file, skin)));
        let more = (git.more > 0).then(|| subtitle(format!("{} more files are not listed. Use a terminal for a change this large.", git.more), skin));
        body = body.push(scrollable(column![list, more].spacing(8).padding(iced::Padding::ZERO.right(12))).height(Fill));
        let editor = text_editor(&desk.words)
            .placeholder("What does this change do?")
            .min_height(64.)
            .max_height(150.)
            .padding([11, 13])
            .size(15)
            .on_action(|action| act(Act::Words(action)))
            .style(move |_, status| text_editor::Style {
                background: skin.surface.into(),
                border: border::rounded(14).width(1).color(if matches!(status, text_editor::Status::Focused { .. }) { skin.muted } else { skin.edge }),
                placeholder: skin.muted,
                value: skin.ink,
                selection: skin.ink.scale_alpha(0.23),
            });
        body = body.push(editor).push(
            row![
                subtitle(if app.busy() { "Core is still working. You can commit when it is done." } else { "A commit stays on this PC until you push it." }, skin).width(Fill),
                action(
                    if desk.working { "Committing…".to_owned() } else { format!("Commit {chosen} file{}", if chosen == 1 { "" } else { "s" }) },
                    app.may_commit().then_some(act(Act::Commit)),
                    skin,
                    ButtonLook::Primary
                )
            ]
            .spacing(10)
            .align_y(Alignment::Center),
        );
    }
    container(body.width(Fill).max_width(900)).padding([14, 24]).center_x(Fill).height(Fill).into()
}

/// One line above the message box while programs run. A click shows them with their newest output.
pub fn programs<'a>(app: &'a CoreApp, skin: Skin) -> Option<Element<'a, Message>> {
    let desk = &app.desk_work;
    let running: Vec<_> = desk.programs.iter().filter(|p| p.running).collect();
    let first = running.first()?;
    let words = if running.len() == 1 { "Running in the background".to_owned() } else { format!("{} programs run in the background", running.len()) };
    let head = button(
        row![
            icon("\u{e756}", 14.).color(skin.muted),
            text(words).size(14).color(skin.muted),
            container(mono(ellipsize(first.command.lines().next().unwrap_or_default(), 60)).wrapping(text::Wrapping::None)).width(Fill).clip(true),
            icon(if desk.open { "\u{e70d}" } else { "\u{e70e}" }, 9.).color(skin.muted)
        ]
        .spacing(10)
        .align_y(Alignment::Center),
    )
    .padding([9, 16])
    .width(Fill)
    .on_press(act(Act::Open))
    .style(move |_, _| button::Style { text_color: skin.ink, ..button::Style::default() });
    let list = desk.open.then(|| {
        let list = running.iter().fold(column![].spacing(12), |list, program| {
            let start = program.output.trim_end().rmatch_indices('\n').nth(7).map_or(0, |(at, _)| at + 1);
            list.push(
                column![
                    row![
                        mono(program.command.as_str()).wrapping(text::Wrapping::WordOrGlyph).width(Fill),
                        subtitle(time(program.seconds * 1000.), skin),
                        action("Stop", Some(act(Act::Stop(program.number))), skin, ButtonLook::Line)
                    ]
                    .spacing(10)
                    .align_y(Alignment::Center),
                    mono(program.output[start..].trim_end()).color(skin.muted).wrapping(text::Wrapping::WordOrGlyph)
                ]
                .spacing(6),
            )
        });
        container(scrollable(list).width(Fill)).max_height(app.height * 0.3).padding(iced::Padding { top: 2., right: 16., bottom: 12., left: 16. })
    });
    Some(
        container(column![head, list])
            .width(Fill)
            .style(move |_| container::Style { border: border::rounded(16).width(1).color(skin.line.scale_alpha(0.7)), ..flat(skin.base, 16.) })
            .into(),
    )
}
