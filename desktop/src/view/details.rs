//! How a reply was made: checks, files read, tools, tests and thinking. Closed unless someone opens it.
use iced::{
    Alignment, Element, Fill,
    widget::{Space, column, container, row, text},
};

use super::{
    ButtonLook, Skin, action, assist, icon, panel, render_text, semibold, subtitle, tool_fields,
    web_results, web_run, web_summary,
};
use crate::{
    app::{CoreApp, Message, Presented},
    domain::{Role, ToolRun, Turn, VerificationReport},
};

/// What happened to code in the reply. Other replies have no verdict.
fn verdict(report: &VerificationReport) -> &'static str {
    let from = report.provenance.as_deref();
    match report.status.as_str() {
        "verified" => "Supplied tests passed",
        "partially_verified" if report.method == "window_simulation" => "Ran in a simulated window",
        "partially_verified" if from == Some("none") => "Code ran, no independent tests",
        "partially_verified" if from == Some("model") => "Generated tests passed",
        "partially_verified" => "Only the earlier version was checked",
        "failed" => "Tests failed",
        _ if report.method == "compile" => "Syntax checked only",
        _ if report.method == "lint" => "Syntax and bare-except check only",
        _ if report.method == "unavailable" => "Not run here, try it on this PC",
        _ => "Code not tested",
    }
}

fn any(turn: &Turn) -> bool {
    !turn.tool_runs.is_empty()
        || !turn.reasoning.is_empty()
        || !turn.checks.is_empty()
        || !turn.readings.is_empty()
        || !turn.updates.is_empty()
        || turn.verification_report.is_some()
}

/// The button at the end of a reply.
pub fn toggle<'a>(app: &CoreApp, turn: &Turn, skin: Skin) -> Option<Element<'a, Message>> {
    if !any(turn) {
        return None;
    }
    let open = app.tool_details.contains(&turn.id);
    let mut label = row![icon("\u{e946}", 14.), text("Details").size(14)]
        .spacing(7)
        .align_y(Alignment::Center);
    // Whether code really ran matters to whoever uses it, so it is not hidden.
    if let Some(report) = &turn.verification_report {
        label = label.push(text(format!("·  {}", verdict(report))).size(14));
    }
    label = label.push(icon(if open { "\u{e70e}" } else { "\u{e70d}" }, 9.));
    Some(
        super::button(label)
            .padding([7, 11])
            .on_press(Message::ToggleToolDetails(turn.id))
            .style(move |_, state| {
                super::styled(
                    skin,
                    if open {
                        ButtonLook::Selected
                    } else {
                        ButtonLook::Quiet
                    },
                    state,
                )
            })
            .into(),
    )
}

fn part<'a>(
    title: &'a str,
    body: impl Into<Element<'a, Message>>,
) -> iced::widget::Column<'a, Message> {
    column![text(title).size(14).font(semibold()), body.into()].spacing(7)
}

fn mono<'a>(body: &'a str) -> iced::widget::Text<'a> {
    text(body)
        .font(iced::Font::MONOSPACE)
        .size(14)
        .wrapping(text::Wrapping::WordOrGlyph)
}

/// Everything recorded about a reply as text, for a bug report.
fn log(turn: &Turn) -> String {
    let mut out = String::new();
    for check in &turn.checks {
        out += &format!("check {} · {} · {}\n{}\n", check.kind, check.status, check.count, check.detail);
    }
    if let Some(report) = &turn.verification_report {
        out += &format!("tests · {} · {}\n{}\n", report.status, report.method, report.detail);
    }
    if let Some(work) = &turn.work {
        out += &format!("work · {} · {} · recovered {}\n", work.stage, work.verification, work.recovered);
        if !work.objective.is_empty() {
            out += &format!("objective · {}\n", work.objective);
        }
        if let Some(tests) = &work.tests {
            out += &format!("tests · {} · ok {} · stale {}\n", tests.command, tests.ok, tests.stale);
        }
        for point in &work.points {
            out += &format!("second reading · {point}\n");
        }
    }
    for run in &turn.tool_runs {
        out += &format!(
            "\n{} · {} · {:.0} ms{}\n{}\n{}\n",
            run.name,
            state(run),
            run.duration_ms,
            run.error_code.as_ref().map(|e| format!(" · {e}")).unwrap_or_default(),
            run.inputs.as_ref().map(ToString::to_string).unwrap_or_default(),
            run.output
        );
    }
    if !turn.reasoning.is_empty() {
        out += &format!("\nthinking\n{}\n", turn.reasoning);
    }
    out
}

fn state(run: &ToolRun) -> &str {
    run.status
        .as_deref()
        .unwrap_or(if run.ok { "succeeded" } else { "failed" })
}

fn tools<'a>(app: &'a CoreApp, turn: &'a Turn, skin: Skin) -> Element<'a, Message> {
    let raw = app.raw_tools.contains(&turn.id);
    let mut list = column![].spacing(8).width(Fill);
    if turn.tool_runs.iter().all(web_run) {
        list = list.push(subtitle(web_summary(&turn.tool_runs), skin));
    }
    for run in &turn.tool_runs {
        let name = run.display_name.as_deref().unwrap_or(&run.name);
        list = list.push(subtitle(
            format!(
                "{name}  ·  {}  ·  {:.0} ms{}{}",
                state(run),
                run.duration_ms,
                run.approval_ms
                    .map(|v| format!("  ·  {v:.0} ms waiting for approval"))
                    .unwrap_or_default(),
                run.error_code
                    .as_ref()
                    .map(|e| format!("  ·  {e}"))
                    .unwrap_or_default()
            ),
            skin,
        ));
        if let Some(inputs) = &run.inputs {
            list = list.push(subtitle(tool_fields(inputs), skin));
        }
        if run.output.is_empty() {
            continue;
        }
        if raw {
            list = list.push(mono(&run.output));
            continue;
        }
        let output = serde_json::from_str(&run.output)
            .map(|value| {
                if web_run(run) {
                    web_results(&value)
                } else {
                    tool_fields(&value)
                }
            })
            .unwrap_or_else(|_| run.output.clone());
        list = list.push(subtitle(output, skin));
    }
    list.push(action(
        if raw {
            "Formatted results"
        } else {
            "Raw recorded output"
        },
        Some(Message::ToggleRawTools(turn.id)),
        skin,
        ButtonLook::Line,
    ))
    .into()
}

fn tests<'a>(app: &'a CoreApp, turn: &'a Turn, report: &'a VerificationReport, skin: Skin) -> Element<'a, Message> {
    let mut body = column![subtitle(report.detail.as_str(), skin)].spacing(8);
    if let Some(attempt) = report.attempt.filter(|count| *count > 0) {
        let source = match report.provenance.as_deref() {
            Some("user") => "  ·  Tests you supplied",
            Some("model") => "  ·  Tests the model wrote",
            _ => "",
        };
        body = body.push(subtitle(format!("Check {attempt}{source}"), skin));
    }
    if report.provenance.as_deref() == Some("user")
        && let Some(supplied) = app
            .transcript
            .iter()
            .take_while(|t| t.turn.id != turn.id)
            .filter(|t| t.turn.role == Role::User)
            .last()
            .and_then(|t| t.turn.verification_tests.as_deref())
    {
        body = body.push(mono(supplied));
    }
    if let Some(candidate) = &report.candidate {
        body = body.push(action(
            "Copy tested code",
            Some(Message::CopyCode(candidate.clone())),
            skin,
            ButtonLook::Line,
        ));
    }
    body.into()
}

pub fn body<'a>(app: &'a CoreApp, entry: &'a Presented, skin: Skin) -> Option<Element<'a, Message>> {
    let turn = &entry.turn;
    if !app.tool_details.contains(&turn.id) || !any(turn) {
        return None;
    }
    let mut page = column![
        row![
            text("How this reply was made").size(16).font(semibold()),
            Space::new().width(Fill),
            action(
                "Copy log",
                Some(Message::CopyCode(log(turn))),
                skin,
                ButtonLook::Line
            )
        ]
        .align_y(Alignment::Center)
    ]
    .spacing(18)
    .width(Fill);
    if let Some(lines) = assist::evidence(turn, skin) {
        page = page.push(part("Automatic checks", lines));
    }
    if let Some(report) = &turn.verification_report {
        page = page.push(part("Code tests", tests(app, turn, report, skin)));
    }
    // In Core the timeline above already shows these.
    if let Some(notes) = assist::updates(turn, skin).filter(|_| !app.in_core()) {
        page = page.push(part("Said while working", notes));
    }
    if !turn.tool_runs.is_empty() && (!app.in_core() || app.raw_tools.contains(&turn.id)) {
        page = page.push(part("Tools", tools(app, turn, skin)));
    }
    if !turn.reasoning.is_empty() {
        let open = app.reasoning_open.contains(&turn.id);
        let mut thinking = column![
            row![
                action(
                    if open { "Hide thinking" } else { "Show thinking" },
                    Some(Message::ToggleReasoning(turn.id)),
                    skin,
                    ButtonLook::Line,
                ),
                open.then(|| action(
                    "Copy",
                    Some(Message::Copy(turn.id, true)),
                    skin,
                    ButtonLook::Quiet
                )),
                open.then(|| action(
                    "Select text",
                    Some(Message::Select(turn.id, true)),
                    skin,
                    ButtonLook::Quiet
                )),
            ]
            .spacing(4)
        ]
        .spacing(8);
        if open {
            thinking = thinking.push(render_text(app, entry, true, skin));
        }
        page = page.push(part("Thinking", thinking));
    }
    Some(
        container(page)
            .padding([16, 18])
            .width(Fill)
            .style(move |_| panel(skin, skin.panel, 16.))
            .into(),
    )
}
