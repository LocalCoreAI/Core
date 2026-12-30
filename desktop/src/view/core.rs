//! How Core looks: a task, a live timeline of what it does, the files it changed, then the result.
use iced::{
    Alignment, Color, Element, Fill, Font, border,
    widget::{Space, column, container, pick_list, row, scrollable, text},
};

use super::{
    ButtonLook, Press, Skin, Tone, action, assist, button, control, core_mark, details, divider, dots,
    ellipsize, ending, field_style, flat, hint, icon, menu_surface, meter, pictures, render_text, semibold,
    sources_row, styled, subtitle, tool_fields,
};
use crate::{
    app::{CoreApp, Message, Presented},
    domain::{Access, Role, Status, ToolRun, Turn},
    space::{Act, Budget},
    steps::{Detail, Kind, Line, State, Step, Work, diff, short, thousands, time},
};

const RAIL: f32 = 26.;

fn act(act: Act) -> Message {
    Message::Core(act)
}

fn mono<'a>(body: impl text::IntoFragment<'a>) -> iced::widget::Text<'a> {
    text(body).font(Font::MONOSPACE).size(13)
}

/// Core uses the same colours as Thread. Colour on its own is kept for results: red for trouble, green for added lines.
fn glyph(step: &Step, skin: Skin) -> (&'static str, Color) {
    let code = match step.kind {
        Kind::Folder => "\u{e8b7}",
        Kind::Read => "\u{e8a5}",
        Kind::Search => "\u{e721}",
        Kind::Edit => "\u{e70f}",
        Kind::Run => "\u{e756}",
        Kind::Web => "\u{e774}",
        Kind::Tidy => "\u{e74c}",
        Kind::Other => "\u{e90f}",
    };
    (code, if step.state == State::Failed { skin.bad } else { skin.muted })
}

/// The thin line on the left that ties the steps together.
fn rail<'a>(mark: Option<(&'static str, Color)>, body: impl Into<Element<'a, Message>>) -> Element<'a, Message> {
    let badge: Element<_> = match mark {
        Some((code, tint)) => container(icon(code, 12.).color(tint))
            .center_x(RAIL)
            .center_y(RAIL)
            .style(move |_| flat(tint.scale_alpha(0.15), 8.))
            .into(),
        None => Space::new().width(RAIL).height(1).into(),
    };
    row![badge, container(body).width(Fill)].spacing(12).into()
}

fn lines<'a>(body: &'a [(char, String)], skin: Skin) -> Element<'a, Message> {
    let mut sheet = column![].width(Fill);
    for (mark, line) in body.iter().take(400) {
        let (ink, back) = match mark {
            '+' => (skin.good, Some(skin.good.scale_alpha(0.13))),
            '-' => (skin.bad, Some(skin.bad.scale_alpha(0.13))),
            '@' => (skin.muted, None),
            _ => (skin.ink, None),
        };
        let sign = if *mark == '@' { "" } else { ["-", "+", " "][match mark { '-' => 0, '+' => 1, _ => 2 }] };
        sheet = sheet.push(
            container(
                row![
                    mono(sign).color(ink).width(14),
                    mono(line.as_str()).color(if *mark == ' ' { skin.ink } else { ink }).wrapping(text::Wrapping::WordOrGlyph)
                ],
            )
            .padding([1, 10])
            .width(Fill)
            .style(move |_| flat(back.unwrap_or(Color::TRANSPARENT), 0.)),
        );
    }
    sheet.into()
}

fn sheet<'a>(body: impl Into<Element<'a, Message>>, height: f32, skin: Skin) -> Element<'a, Message> {
    container(scrollable(container(body).width(Fill).padding([8, 0])).width(Fill))
        .max_height(height)
        .width(Fill)
        .clip(true)
        .style(move |_| container::Style {
            border: border::rounded(10).width(1).color(skin.line.scale_alpha(0.5)),
            ..flat(skin.panel, 10.)
        })
        .into()
}

fn detail<'a>(step: &'a Step, skin: Skin) -> Option<Element<'a, Message>> {
    match &step.detail {
        Detail::None => None,
        Detail::Diff(rows) if rows.is_empty() => None,
        Detail::Diff(rows) => Some(sheet(lines(rows, skin), 340., skin)),
        Detail::Text(body) => {
            // A running command shows its newest lines.
            let body = if step.state == State::Running {
                let start = body.rmatch_indices('\n').nth(7).map_or(0, |(i, _)| i + 1);
                &body[start..]
            } else {
                body.as_str()
            };
            Some(sheet(
                container(mono(body).color(skin.muted).wrapping(text::Wrapping::WordOrGlyph)).padding([0, 12]),
                300.,
                skin,
            ))
        }
    }
}

fn step_line<'a>(app: &'a CoreApp, id: uuid::Uuid, step: &'a Step, skin: Skin) -> Element<'a, Message> {
    let open = step.opens() != app.core.toggled.contains(&(id, step.run));
    let (code, tint) = glyph(step, skin);
    let running = matches!(step.state, State::Running | State::Waiting);
    let target = match step.kind {
        Kind::Run | Kind::Web | Kind::Search | Kind::Other => step.target.as_str(),
        _ if app.folder().is_some_and(|f| f.eq_ignore_ascii_case(&step.target)) => "the working folder",
        _ => short(&step.target, app.folder()),
    };
    // Only the first line of a command. All of it is in the detail of the approval and the log.
    let target = target.lines().next().unwrap_or_default();
    let room = if app.width < 740. { 44 } else { 82 };
    let can_open = !matches!(step.detail, Detail::None) || step.script.is_some() || step.errors.is_some();
    let mut head = row![
        text(step.verb).size(14.5).font(semibold()).color(if step.state == State::Failed { skin.bad } else { skin.ink }),
        container(mono(ellipsize(target, room)).color(skin.muted).wrapping(text::Wrapping::None)).width(Fill).clip(true),
    ]
    .spacing(9)
    .align_y(Alignment::Center);
    if step.kind == Kind::Edit && step.state == State::Done {
        let (plus, minus) = step.stat.split_once(' ').unwrap_or((&step.stat, ""));
        head = head.push(mono(plus).color(skin.good)).push(mono(minus).color(skin.bad));
    } else if !step.stat.is_empty() {
        head = head.push(text(step.stat.as_str()).size(13).color(if step.state == State::Failed { skin.bad } else { skin.muted }));
    }
    if running {
        head = head.push(dots(app, skin));
    } else if can_open {
        head = head.push(icon(if open { "\u{e70e}" } else { "\u{e70d}" }, 8.).color(skin.muted));
    }
    let head = button(container(head).height(RAIL).center_y(RAIL))
        .padding([0, 6])
        .width(Fill)
        .on_press_maybe(can_open.then(|| act(Act::Step(id, step.run))))
        .style(move |_, state| {
            let mut style = styled(skin, ButtonLook::Quiet, state);
            style.text_color = skin.ink;
            if state == button::Status::Disabled {
                style.background = None;
            }
            style
        });
    rail(
        Some((code, tint)),
        column![
            head,
            step.script.as_deref().filter(|_| open && !running).map(|script| sheet(
                container(mono(script).color(skin.ink).wrapping(text::Wrapping::WordOrGlyph)).padding([0, 12]),
                220.,
                skin
            )),
            if open { detail(step, skin) } else { None },
            // The error stream is not always about errors. Test runners report there too.
            step.errors.as_deref().filter(|_| open).map(|errors| column![
                container(text("Error stream").size(13).color(skin.muted)).padding([0, 12]),
                sheet(container(mono(errors).color(skin.muted).wrapping(text::Wrapping::WordOrGlyph)).padding([0, 12]), 300., skin)
            ]
            .spacing(4))
        ]
        .spacing(6),
    )
}

fn group_line<'a>(app: &'a CoreApp, id: uuid::Uuid, group: &'a [Step], skin: Skin) -> Element<'a, Message> {
    let key = usize::MAX - group[0].run;
    let open = app.core.toggled.contains(&(id, key));
    let count = |kinds: &[Kind]| group.iter().filter(|s| kinds.contains(&s.kind)).count();
    // A long file read in parts is still one file.
    let mut read: Vec<_> = group.iter().filter(|s| s.kind == Kind::Read).map(|s| s.target.to_lowercase()).collect();
    read.sort();
    read.dedup();
    let files = read.len();
    let looks = count(&[Kind::Search, Kind::Folder]);
    let mut words = Vec::new();
    if files > 0 {
        words.push(if files == 1 { "Read 1 file".to_owned() } else { format!("Read {files} files") });
    }
    if looks > 0 {
        let start = if files > 0 { "looked around" } else { "Looked around" };
        words.push(if looks == 1 { start.to_owned() } else { format!("{start} {looks} times") });
    }
    let mut names: Vec<&str> = group
        .iter()
        .filter(|s| s.kind == Kind::Read)
        .map(|s| s.target.rsplit('\\').next().unwrap_or(&s.target))
        .collect();
    let mut seen = std::collections::HashSet::new();
    names.retain(|name| seen.insert(*name));
    let head = row![
        text(words.join(" and ")).size(14.5).font(semibold()),
        container(mono(ellipsize(&names.join(", "), 64).into_owned()).color(skin.muted).wrapping(text::Wrapping::None))
            .width(Fill)
            .clip(true),
        icon(if open { "\u{e70e}" } else { "\u{e70d}" }, 8.).color(skin.muted),
    ]
    .spacing(9)
    .align_y(Alignment::Center);
    let head = button(container(head).height(RAIL).center_y(RAIL))
        .padding([0, 6])
        .width(Fill)
        .on_press(act(Act::Step(id, key)))
        .style(move |_, state| {
            let mut style = styled(skin, ButtonLook::Quiet, state);
            style.text_color = skin.ink;
            style
        });
    let mut body = column![rail(Some(("\u{e721}", skin.muted)), head)].spacing(4);
    if open {
        for step in group {
            body = body.push(row![Space::new().width(RAIL + 6.), step_line(app, id, step, skin)]);
        }
    }
    body.into()
}

fn plan<'a>(work: &'a Work, skin: Skin) -> Option<Element<'a, Message>> {
    if work.plan.is_empty() {
        return None;
    }
    let done = work.plan.iter().filter(|(_, state)| state == "done").count();
    let mut list = column![
        row![
            text("Plan").size(15).font(semibold()),
            subtitle(format!("{done} of {}", work.plan.len()), skin)
        ]
        .spacing(9)
        .align_y(Alignment::Center),
        meter(done as f32 / work.plan.len() as f32, skin.accent, skin)
    ]
    .spacing(9);
    for (label, state) in &work.plan {
        let (code, tint, ink) = match state.as_str() {
            "done" => ("\u{e73e}", skin.accent, skin.muted),
            "doing" => ("\u{e76c}", skin.accent, skin.ink),
            _ => ("\u{ea3a}", skin.line, skin.muted),
        };
        list = list.push(
            row![
                container(icon(code, 12.).color(tint)).center_x(18),
                text(label.as_str())
                    .size(14.5)
                    .font(if state == "doing" { semibold() } else { Font::with_name("Segoe UI") })
                    .color(ink)
            ]
            .spacing(9)
            .align_y(Alignment::Center),
        );
    }
    Some(container(list).padding([13, 16]).width(Fill).style(move |_| flat(skin.surface, 14.)).into())
}

fn timeline<'a>(app: &'a CoreApp, turn: &'a Turn, work: &'a Work, skin: Skin) -> iced::widget::Column<'a, Message> {
    let mut list = column![].spacing(8).width(Fill);
    // A very long job shows its newest steps. The rest stays in the log.
    let start = work.lines.len().saturating_sub(if turn.status == Status::Running { 60 } else { 200 });
    if start > 0 {
        list = list.push(rail(None, subtitle(format!("{start} earlier steps are in Details"), skin)));
    }
    for line in &work.lines[start..] {
        list = list.push(match line {
            Line::Note(note) => rail(
                None,
                container(text(note.as_str()).size(15).line_height(text::LineHeight::Relative(1.42)).color(skin.ink))
                    .padding([4, 6]),
            ),
            Line::Step(step) => step_line(app, turn.id, step, skin),
            Line::Group(group) => group_line(app, turn.id, group, skin),
        });
    }
    list
}

/// The changed files of a finished reply, with a way back.
fn files<'a>(app: &'a CoreApp, turn: &'a Turn, work: &'a Work, skin: Skin) -> Option<Element<'a, Message>> {
    if work.files.is_empty() {
        return None;
    }
    let (added, removed) = work.files.iter().fold((0, 0), |(a, r), f| (a + f.added, r + f.removed));
    let count = work.files.len() + work.more_files as usize;
    let title = if count == 1 { "1 file changed".to_owned() } else { format!("{count} files changed") };
    let mut list = column![
        row![
            text(title).size(15).font(semibold()),
            mono(format!("+{added}")).color(skin.good),
            mono(format!("−{removed}")).color(skin.bad),
            Space::new().width(Fill),
            turn.has_changes.then(|| hint(
                action(
                    "Undo",
                    app.settings_editable().then_some(act(Act::Undo(turn.id))),
                    skin,
                    ButtonLook::Line
                ),
                "Put these files back as they were before this reply"
            ))
        ]
        .spacing(9)
        .align_y(Alignment::Center)
    ]
    .spacing(3);
    for file in work.files.iter().take(12) {
        list = list.push(hint(
            button(
                row![
                    icon(if file.deleted { "\u{e74d}" } else if file.created { "\u{e710}" } else { "\u{e70f}" }, 11.).color(skin.muted),
                    container(mono(short(&file.path, app.folder())).color(skin.ink).wrapping(text::Wrapping::None))
                        .width(Fill)
                        .clip(true),
                    file.deleted.then(|| subtitle("deleted", skin)),
                    (!file.kept).then(|| subtitle("no undo", skin)),
                    (file.added + file.removed > 0).then(|| mono(format!("+{}", file.added)).color(skin.good)),
                    (file.added + file.removed > 0).then(|| mono(format!("−{}", file.removed)).color(skin.bad)),
                ]
                .spacing(10)
                .align_y(Alignment::Center),
            )
            .padding([6, 8])
            .width(Fill)
            .on_press_maybe((!file.deleted).then(|| act(Act::Show(file.path.clone()))))
            .style(move |_, state| styled(skin, ButtonLook::Quiet, state)),
            match (file.kept, file.deleted) {
                (false, _) => "A command changed this. Core has no copy from before, because the file is large, may hold secrets or was not copied in time",
                (_, true) => "A command deleted this. Undo brings it back",
                _ => "Show in folder",
            },
        ));
    }
    if count > work.files.len().min(12) {
        list = list.push(subtitle(format!("and {} more", count - work.files.len().min(12)), skin));
    }
    Some(
        container(list)
            .padding([12, 14])
            .width(Fill)
            .style(move |_| container::Style {
                border: border::rounded(14).width(1).color(skin.line.scale_alpha(0.7)),
                ..flat(skin.surface, 14.)
            })
            .into(),
    )
}

/// What supports the result: tests, the second reading and what stays open. Nothing here comes from the model's own words.
fn proof<'a>(turn: &'a Turn, skin: Skin) -> Option<Element<'a, Message>> {
    let work = turn.work.as_ref()?;
    let (code, title) = match work.verification.as_str() {
        "reviewed" => ("\u{e73e}", "Checked by a second reading"),
        "own_tests" => ("\u{e73e}", "Its own tests pass"),
        "ran" => ("\u{e73e}", "It ran without errors"),
        "unchecked" => ("\u{e946}", "Not checked after the last change"),
        "failed" => ("\u{e783}", "Known problems remain"),
        _ => return None,
    };
    let bad = work.verification == "failed";
    let mut facts = Vec::new();
    if let Some(tests) = work.tests.as_ref().filter(|t| !t.stale)
        && let (Some(passed), Some(failed)) = (tests.passed, tests.failed)
    {
        facts.push(if failed > 0 { format!("{failed} of {} tests fail", passed + failed) } else { format!("{passed} tests pass") });
    }
    if !work.detail.is_empty() {
        facts.push(work.detail.clone());
    }
    let mut list = column![
        row![
            icon(code, 13.).color(if bad { skin.bad } else { skin.muted }),
            text(title).size(14.5).font(semibold()).color(if bad { skin.bad } else { skin.ink }),
            subtitle(facts.join("  ·  "), skin)
        ]
        .spacing(9)
        .align_y(Alignment::Center)
        .wrap()
    ]
    .spacing(5);
    for line in work.limits.iter().take(5) {
        list = list.push(row![Space::new().width(13), subtitle(ellipsize(line, 220).into_owned(), skin)].spacing(9));
    }
    Some(container(list).padding([2, 4]).width(Fill).into())
}

/// What the user asked for. A block across the page, where Thread has a bubble.
pub fn request<'a>(app: &'a CoreApp, entry: &'a Presented, latest: bool, skin: Skin) -> Element<'a, Message> {
    let turn = &entry.turn;
    let tint = skin.accent;
    let actions = row![
        control("\u{e8c8}", "Copy", Some(Message::Copy(turn.id, false)), skin),
        latest.then(|| control(
            "\u{e70f}",
            "Edit message",
            (!app.busy()).then_some(Message::Edit(turn.id)),
            skin
        ))
    ];
    let block = container(row![
        container(Space::new().width(3).height(22)).style(move |_| flat(tint, 2.)),
        container(render_text(app, entry, false, skin)).width(Fill)
    ]
    .spacing(13))
    .padding([13, 16])
    .width(Fill)
    .style(move |_| flat(skin.surface, 12.));
    iced::widget::hover(
        column![pictures::sent(app, turn, skin), assist::sent(app, turn, skin), block].spacing(8).width(Fill),
        container(actions).align_right(Fill).padding(5),
    )
}

pub fn reply<'a>(app: &'a CoreApp, entry: &'a Presented, latest: bool, skin: Skin) -> Element<'a, Message> {
    let (turn, work) = (&entry.turn, &entry.work);
    let running = turn.status == Status::Running;
    let mut page = column![].spacing(14).width(Fill);
    if running {
        page = page.push(plan(work, skin)).push(timeline(app, turn, work, skin));
        if !turn.content.is_empty() {
            // Most of what appears here becomes a line in the timeline. Only a real reply gets the full layout.
            page = page.push(if turn.content.len() < 500 && !turn.content.contains("\n#") {
                rail(None, container(text(turn.content.as_str()).size(15).line_height(text::LineHeight::Relative(1.42))).padding([4, 6]))
            } else {
                render_text(app, entry, false, skin)
            });
        }
        return page.push(status(app, turn, work, skin)).into();
    }
    if work.steps > 0 {
        let open = app.core.opened.contains(&turn.id) || turn.status != Status::Complete;
        let took = time(turn.metrics.get("total_ms").map_or(0., |m| m.value));
        let label = format!(
            "{}{}",
            if took.is_empty() { "Worked".to_owned() } else { format!("Worked for {took}") },
            format_args!("  ·  {} step{}", work.steps, if work.steps == 1 { "" } else { "s" })
        );
        page = page.push(
            button(
                row![
                    icon("\u{e9d5}", 14.).color(skin.muted),
                    text(label).size(14),
                    icon(if open { "\u{e70e}" } else { "\u{e70d}" }, 9.)
                ]
                .spacing(9)
                .align_y(Alignment::Center),
            )
            .padding([7, 11])
            .on_press_maybe((turn.status == Status::Complete).then(|| act(Act::Work(turn.id))))
            .style(move |_, state| {
                let mut style = styled(skin, ButtonLook::Quiet, state);
                style.text_color = skin.muted;
                style
            }),
        );
        if open {
            page = page.push(plan(work, skin)).push(timeline(app, turn, work, skin)).push(divider(skin));
        }
    }
    if !turn.content.is_empty() {
        page = page.push(render_text(app, entry, false, skin));
    }
    page = page.push(files(app, turn, work, skin));
    if turn.status == Status::Complete {
        page = page.push(proof(turn, skin));
    }
    page = page.push(sources_row(app, turn, turn.tool_runs.iter().any(super::web_run), skin));
    page = ending(app, turn, latest, skin, page);
    if let Some(body) = details::body(app, entry, skin) {
        page = page.push(body);
    }
    let mut actions = row![].spacing(4).align_y(Alignment::Center);
    if !turn.content.is_empty() {
        actions = actions
            .push(control("\u{e8c8}", "Copy answer", Some(Message::Copy(turn.id, false)), skin))
            .push(control("\u{e8b3}", "Select text", Some(Message::Select(turn.id, false)), skin));
    }
    if latest {
        actions = actions.push(if turn.status == Status::Complete {
            control("\u{e72c}", "Do it again", app.may_generate().then_some(Message::Regenerate), skin)
        } else {
            action("Carry on", app.may_generate().then_some(Message::Continue), skin, ButtonLook::Line).into()
        });
    }
    actions = actions.push(details::toggle(app, turn, skin));
    page.push(actions).into()
}

/// The last line while Core works: what, and for how long.
fn status<'a>(app: &'a CoreApp, turn: &'a Turn, work: &'a Work, skin: Skin) -> Element<'a, Message> {
    let now = match work.lines.last() {
        Some(Line::Step(step)) if step.state == State::Waiting => "Waiting for your answer below",
        Some(Line::Step(step)) if step.state == State::Running => "Working",
        _ if turn.work.as_ref().is_some_and(|w| w.stage == "checking") => "Reading the work a second time",
        _ if turn.work.as_ref().is_some_and(|w| w.stage == "fixing") => "Testing what the second reading found",
        _ if !turn.content.is_empty() => "Writing",
        _ if turn.reasoning.is_empty() && work.lines.is_empty() => "Reading your request",
        _ => "Thinking",
    };
    let took = app.core.since.map_or_else(String::new, |start| time(app.now.saturating_duration_since(start).as_millis() as f64));
    let mut parts = vec![now.to_owned()];
    parts.extend((!took.is_empty()).then_some(took));
    if let Some(tests) = turn.work.as_ref().and_then(|w| w.tests.as_ref()).filter(|t| !t.stale) {
        match (tests.passed, tests.failed) {
            (_, Some(failed)) if failed > 0 => parts.push(format!("{failed} tests fail")),
            (Some(passed), _) => parts.push(format!("{passed} tests pass")),
            _ => {}
        }
    }
    rail(
        None,
        row![
            dots(app, skin),
            subtitle(parts.join("  ·  "), skin)
        ]
        .spacing(9)
        .align_y(Alignment::Center),
    )
}

// Approval ----------------------------------------------------------------------------------------------------------

fn question(run: &ToolRun) -> (&'static str, &'static str) {
    match run.name.as_str() {
        "run_command" => ("Run this command?", "Always allow this command"),
        "write_file" => ("Write this file?", "Always allow this file"),
        "edit_file" => ("Make this change?", "Always allow this file"),
        "web_search" => ("Search the web for this?", ""),
        "read_page" => ("Open this page?", ""),
        _ => ("Read this? It can hold passwords or keys.", "Always allow this"),
    }
}

/// The request as it will run, never a summary of it.
fn proposal(run: &ToolRun) -> (Option<String>, Vec<(char, String)>) {
    let none = serde_json::Value::Null;
    let inputs = run.inputs.as_ref().unwrap_or(&none);
    let field = |name: &str| inputs[name].as_str().unwrap_or_default();
    let marked = |mark: char, body: &str| body.lines().map(|line| format!("{mark}{line}")).collect::<Vec<_>>().join("\n");
    match run.name.as_str() {
        "run_command" => (Some(field("folder").to_owned()), field("command").lines().map(|line| (' ', line.to_owned())).collect()),
        "write_file" => (Some(field("path").to_owned()), diff(&marked('+', field("text")))),
        "edit_file" => {
            let mut rows = diff(&marked('-', field("old")));
            rows.extend(diff(&marked('+', field("new"))));
            let place = field("path").to_owned();
            (Some(if inputs["all"].as_bool() == Some(true) { format!("{place}  ·  every occurrence") } else { place }), rows)
        }
        "read_file" | "list_files" | "find_files" | "search_text" => (Some(field("path").to_owned()), Vec::new()),
        _ => (None, tool_fields(inputs).lines().map(|line| (' ', line.to_owned())).collect()),
    }
}

/// Takes the place of the message box while Core waits for a decision.
pub fn approval<'a>(app: &'a CoreApp, turn: &'a Turn, run: &'a ToolRun, skin: Skin) -> Option<Element<'a, Message>> {
    let key = run.approval?;
    let (mut title, always) = question(run);
    if run.name == "run_command" && app.access() == Access::Full {
        title = "This command can do lasting damage or reach a private file. Run it?";
    }
    let (place, rows) = proposal(run);
    let hidden = rows.len().saturating_sub(400);
    let mut body = column![text(title).size(17).font(semibold())].spacing(10);
    if let Some(place) = place {
        body = body.push(mono(place).color(skin.muted).wrapping(text::Wrapping::WordOrGlyph));
    }
    if !rows.is_empty() {
        let mut page = column![].width(Fill);
        for (mark, line) in rows.into_iter().take(400) {
            let (ink, back) = match mark {
                '+' => (skin.good, skin.good.scale_alpha(0.13)),
                '-' => (skin.bad, skin.bad.scale_alpha(0.13)),
                _ => (skin.ink, Color::TRANSPARENT),
            };
            page = page.push(
                container(mono(line).size(14).color(ink).wrapping(text::Wrapping::WordOrGlyph))
                    .padding([1, 12])
                    .width(Fill)
                    .style(move |_| flat(back, 0.)),
            );
        }
        body = body.push(sheet(page, (app.height * 0.32).clamp(90., 320.), skin));
    }
    if hidden > 0 {
        body = body.push(text(format!("{hidden} more lines are not shown. Open the full request before you allow it.")).size(14).color(skin.bad));
    }
    let mut choices = row![action("No", Some(Message::Approve(turn.id, key, false)), skin, ButtonLook::Line)]
        .spacing(8)
        .align_y(Alignment::Center);
    if !always.is_empty() {
        choices = choices.push(hint(
            action(always, Some(act(Act::Always(turn.id, key))), skin, ButtonLook::Line),
            "Only in this chat, until Core closes",
        ));
    }
    choices = choices
        .push(action("Yes, once", Some(Message::Approve(turn.id, key, true)), skin, ButtonLook::Primary))
        .push(Space::new().width(6))
        .push(action("Full request", Some(Message::ReviewPayload(Some(key))), skin, ButtonLook::Quiet))
        .push(action("Stop", Some(Message::Stop), skin, ButtonLook::Quiet));
    body = body.push(choices.wrap());
    Some(
        container(
            container(body)
                .padding(16)
                .width(Fill)
                .max_width(super::CHAT_WIDTH)
                .style(move |_| container::Style {
                    border: border::rounded(18).width(1.5).color(skin.accent.scale_alpha(0.7)),
                    ..flat(skin.surface, 18.)
                }),
        )
        .center_x(Fill)
        .padding([8, 18])
        .into(),
    )
}

// Message box -------------------------------------------------------------------------------------------------------

/// The last part of a path, which is how people know a folder.
pub fn folder_name(path: &str) -> &str {
    path.trim_end_matches('\\').rsplit('\\').next().unwrap_or(path)
}

pub fn folder_chip<'a>(app: &'a CoreApp, room: f32, skin: Skin) -> Element<'a, Message> {
    let name = app.folder().map_or(Cow::Borrowed("Choose a folder"), |path| {
        ellipsize(folder_name(path), if room < 620. { 14 } else { 26 })
    });
    hint(
        Press::new(
            row![
                icon("\u{e8b7}", 15.).color(skin.muted),
                text(name).size(14),
                icon("\u{e70d}", 8.).color(skin.muted)
            ]
            .spacing(8)
            .align_y(Alignment::Center),
            app.settings_editable().then_some(act(Act::Folders)),
            if app.core.folders || app.folder().is_none() { Tone::Soft } else { Tone::Bare },
            skin,
            app.reduced(),
        )
        .padding(8., 11.),
        app.folder().unwrap_or("The folder Core works in"),
    )
}

pub fn access_pick<'a>(app: &'a CoreApp, skin: Skin) -> Element<'a, Message> {
    let access = app.access();
    if !app.settings_editable() {
        return container(subtitle(access.to_string(), skin)).padding([8, 11]).into();
    }
    hint(
        pick_list(Access::ALL, Some(access), |access| act(Act::Access(access)))
            .text_size(14)
            .padding([8, 11])
            .menu_style(menu_surface)
            .style(move |theme, status| pick_list::Style {
                text_color: if access == Access::Full { skin.ink } else { skin.muted },
                background: Color::TRANSPARENT.into(),
                border: border::rounded(11),
                ..field_style(theme, status)
            }),
        access.about(),
    )
}

/// Recent folders above the message box.
pub fn folder_list<'a>(app: &'a CoreApp, skin: Skin) -> Option<Element<'a, Message>> {
    if !app.core.folders {
        return None;
    }
    let live = app.settings_editable();
    let mut list = column![subtitle("Core works in this folder and reads it without asking.", skin)].spacing(2);
    for path in app.recent_folders().iter().take(if app.height < 640. { 3 } else { 6 }) {
        let chosen = app.folder() == Some(path);
        list = list.push(
            button(
                row![
                    icon("\u{e8b7}", 14.).color(skin.muted),
                    text(folder_name(path)).size(14.5).font(semibold()),
                    container(mono(ellipsize(path, 60)).color(skin.muted).wrapping(text::Wrapping::None)).width(Fill).clip(true),
                    chosen.then(|| icon("\u{e73e}", 12.))
                ]
                .spacing(10)
                .align_y(Alignment::Center),
            )
            .padding([8, 10])
            .width(Fill)
            .on_press_maybe(live.then(|| act(Act::Recent(path.clone()))))
            .style(move |_, state| styled(skin, ButtonLook::Quiet, state)),
        );
    }
    list = list.push(
        row![
            action("Choose another folder…", live.then_some(act(Act::PickFolder)), skin, ButtonLook::Line),
            action("Close", Some(act(Act::Folders)), skin, ButtonLook::Quiet)
        ]
        .spacing(6),
    );
    Some(container(list).padding([6, 8]).width(Fill).into())
}

/// The context sheet for Core: what is in use, and how to make it smaller.
pub fn context<'a>(app: &'a CoreApp, skin: Skin) -> Element<'a, Message> {
    let live = app.settings_editable();
    let mut page = column![].spacing(10);
    match app.context_size() {
        Some((used, budget)) => {
            page = page
                .push(
                    row![
                        text(format!("{} tokens in use", thousands(used))).size(19).font(semibold()).width(Fill),
                        subtitle(format!("tidied up at {}", thousands(budget)), skin)
                    ]
                    .align_y(Alignment::Center),
                )
                .push(meter((used / budget.max(1.)) as f32, skin.accent, skin));
        }
        None => page = page.push(subtitle("Core measures the context with the first task.", skin)),
    }
    let window = app.model().and_then(|m| m.context).unwrap_or(32768);
    let choices = Budget::choices(window);
    let budget = Budget(app.settings.as_ref().and_then(|s| s.core_context));
    page = page.push(
        row![
            subtitle("Tidy up at", skin),
            pick_list(choices, Some(budget), |b| act(Act::Budget(b)))
                .text_size(14)
                .style(field_style)
                .menu_style(menu_surface)
                .padding(7),
            action(
                if app.core.tidying { "Tidying up…" } else { "Tidy up now" },
                (live && app.context_size().is_some()).then_some(act(Act::Compact)),
                skin,
                ButtonLook::Line
            )
        ]
        .spacing(10)
        .align_y(Alignment::Center)
        .wrap(),
    );
    page.push(subtitle(
        "Old tool results go first. After that, Core writes notes about earlier work and keeps the exact list of your requests, changed files and commands. The chat on screen stays complete.",
        skin,
    ))
    .into()
}

pub fn context_note(app: &CoreApp) -> Option<String> {
    app.context_size()
        .map(|(used, budget)| format!("{} / {}", thousands(used), thousands(budget)))
}

// Start page --------------------------------------------------------------------------------------------------------

const IDEAS: [(&str, &str, &str); 4] = [
    ("\u{e721}", "Explain this project", "Look through this folder and explain what it does, how it is built and where to start."),
    ("\u{ebe8}", "Find a bug", "Find and fix this bug: "),
    ("\u{e9d5}", "Run the tests", "Find out how the tests run here, run them and fix what fails."),
    ("\u{e710}", "Add a feature", "Add this feature and check that it works: "),
];

pub fn welcome<'a>(app: &'a CoreApp, compact: bool, progress: f32, skin: Skin) -> iced::widget::Column<'a, Message> {
    let mut page = column![].spacing(14).width(Fill).align_x(Alignment::Center);
    if !compact {
        page = page.push(container(core_mark(skin, 1.12, progress)).center_y(42));
    }
    page = page.push(
        text(match app.folder() {
            Some(path) => format!("What should Core do in {}?", ellipsize(folder_name(path), 28)),
            None => "Where should Core work?".to_owned(),
        })
        .size(if app.width < 740. { 24 } else { 31 })
        .font(semibold())
        .align_x(Alignment::Center),
    );
    let needs = app.model().is_some_and(|m| !m.capabilities.native_tools);
    page.push(
        text(if needs {
            "The loaded model cannot use tools. Core needs Qwen 4 with PolyStrata."
        } else if app.folder().is_none() {
            "Pick a folder. Core reads it, changes files, runs commands and shows every step."
        } else {
            app.access().about()
        })
        .size(14.5)
        .color(if needs { skin.bad } else { skin.muted })
        .align_x(Alignment::Center),
    )
}

pub fn ideas<'a>(app: &'a CoreApp, skin: Skin) -> Element<'a, Message> {
    let mut cards = row![].spacing(9);
    if app.folder().is_none() {
        return container(action("Choose a folder…", app.settings_editable().then_some(act(Act::PickFolder)), skin, ButtonLook::Primary))
            .center_x(Fill)
            .into();
    }
    for (code, label, prompt) in IDEAS {
        cards = cards.push(
            button(
                row![icon(code, 15.).color(skin.muted), text(label).size(14)]
                    .spacing(9)
                    .align_y(Alignment::Center),
            )
            .padding([11, 15])
            .on_press_maybe((!app.busy_here() && !app.switching()).then_some(Message::UsePrompt(prompt)))
            .style(move |_, state| button::Style {
                border: border::rounded(10).width(1).color(skin.line.scale_alpha(0.7)),
                text_color: skin.ink,
                ..styled(skin, ButtonLook::Quiet, state)
            }),
        );
    }
    container(cards.wrap()).center_x(Fill).padding([0, 12]).into()
}

pub fn turn<'a>(app: &'a CoreApp, entry: &'a Presented, latest: bool, latest_prompt: bool, skin: Skin) -> Element<'a, Message> {
    if entry.turn.role == Role::User {
        request(app, entry, latest_prompt, skin)
    } else {
        reply(app, entry, latest, skin)
    }
}

use std::borrow::Cow;

#[test]
fn approvals_show_the_whole_request() {
    let run = |name: &str, inputs| -> ToolRun {
        serde_json::from_value(serde_json::json!({"name":name,"ok":false,"output":"","inputs":inputs})).unwrap()
    };
    let (place, rows) = proposal(&run("edit_file", serde_json::json!({"path":"C:\\a.py","old":"- x\ny","new":"+z","all":true})));
    assert_eq!(place.unwrap(), "C:\\a.py  ·  every occurrence");
    assert_eq!(rows, [('-', "- x".into()), ('-', "y".into()), ('+', "+z".into())]);
    let (place, rows) = proposal(&run("run_command", serde_json::json!({"command":"git status\ngit diff","folder":"C:\\a","seconds":120})));
    assert_eq!((place.unwrap().as_str(), rows.len()), ("C:\\a", 2));
    assert_eq!(folder_name("C:\\work\\app\\"), "app");
    assert_eq!(folder_name("C:\\"), "C:");
}
