//! Dictation in the composer, file chips, and what an answer says about its work.
use iced::{
    Alignment, Element, Fill, border,
    widget::{Space, column, container, progress_bar, row, text},
};

use super::{
    Skin,
    controls::{Press, Tone, Working},
    ellipsize, flat, hint, icon, subtitle,
};
use crate::{
    app::{CoreApp, Message},
    assist::{Dictation, Phase},
    domain::{Turn, Verification},
};

fn press<'a>(label: &'a str, message: Dictation, tone: Tone, skin: Skin, still: bool) -> Press<'a> {
    Press::new(
        text(label).size(14),
        Some(Message::Dictation(message)),
        tone,
        skin,
        still,
    )
    .padding(7., 13.)
}

/// Bars that follow the voice, so it is plain that the microphone works.
fn meter<'a>(level: f32, skin: Skin) -> Element<'a, Message> {
    let bar = |weight: f32| {
        let height = 4. + 14. * (level * weight).clamp(0., 1.);
        container(
            container(Space::new().width(3).height(height)).style(move |_| flat(skin.accent, 2.)),
        )
        .center_y(20)
    };
    row![bar(0.6), bar(1.), bar(0.8), bar(0.5)]
        .spacing(3)
        .into()
}

/// The line above the draft while someone dictates, or while dictation is being set up.
fn talking(app: &CoreApp, talk: crate::studio::Talk, skin: Skin) -> Element<'_, Message> {
    use crate::studio::{Act, Talk};
    let still = app.reduced();
    let session = app.speech.session.as_ref();
    let hears = talk == Talk::Listening && session.is_some_and(|s| s.phase == Phase::Listening);
    let sign: Element<_> = match session {
        Some(session) if hears => meter(session.level, skin),
        _ => Working { skin, still }.into(),
    };
    let label = match talk {
        Talk::Listening if hears => "I'm listening",
        Talk::Listening => "Starting…",
        Talk::Answering if app.busy() => "Thinking and answering",
        Talk::Answering => "Speaking",
    };
    let words = session.map(|s| s.partial.as_str()).filter(|w| !w.is_empty()).unwrap_or(match talk {
        Talk::Listening => "Say something. Core answers when you pause.",
        Talk::Answering => "The microphone is off until Core has finished.",
    });
    let button = |label, act, tone| Press::new(text(label).size(14), Some(Message::Studio(act)), tone, skin, still).padding(8., 14.);
    column![
        row![
            sign,
            text(label).size(15).font(super::semibold()),
            Space::new().width(Fill),
            (talk == Talk::Answering).then(|| button("Interrupt", Act::Interrupt, Tone::Soft)),
            button("End", Act::EndTalk, Tone::Strong),
        ]
        .spacing(10)
        .align_y(Alignment::Center),
        text(words).size(16).color(if session.is_some_and(|s| !s.partial.is_empty()) { skin.ink } else { skin.muted }),
    ]
    .spacing(10)
    .padding([6, 8])
    .into()
}

pub fn dictating(app: &CoreApp, skin: Skin) -> Option<Element<'_, Message>> {
    let still = app.reduced();
    if let Some(talk) = app.studio.talk {
        return Some(talking(app, talk, skin));
    }
    if let Some(session) = &app.speech.session {
        let state: Element<_> = match session.phase {
            Phase::Listening => meter(session.level, skin),
            _ => Working { skin, still }.into(),
        };
        let label = match session.phase {
            Phase::Loading => "Starting…",
            Phase::Listening => "Listening on this PC",
            Phase::Finishing => "Writing it down…",
        };
        let heard = [session.settled.as_str(), session.partial.as_str()]
            .into_iter()
            .filter(|part| !part.is_empty())
            .collect::<Vec<_>>()
            .join(" ");
        // Long dictation shows its latest words.
        let skip = heard.chars().count().saturating_sub(260);
        let mut tail: String = heard.chars().skip(skip).collect();
        if skip > 0 {
            tail.insert(0, '…');
        }
        return Some(
            column![
                row![
                    state,
                    subtitle(label, skin),
                    Space::new().width(Fill),
                    press("Cancel", Dictation::Cancel, Tone::Bare, skin, still),
                    (session.phase == Phase::Listening).then(|| press(
                        "Done",
                        Dictation::Toggle,
                        Tone::Soft,
                        skin,
                        still
                    )),
                ]
                .spacing(10)
                .align_y(Alignment::Center),
                (!tail.is_empty()).then(|| text(tail).size(15).color(skin.ink))
            ]
            .spacing(6)
            .padding([2, 8])
            .into(),
        );
    }
    if !app.speech.offered {
        return None;
    }
    let status = app.speech.status.as_ref()?;
    let body: Element<_> = match status.state.as_str() {
        "downloading" => column![
            subtitle(
                format!(
                    "Downloading speech recognition  ·  {:.0}%",
                    100. * status.done as f64 / status.total.max(1) as f64
                ),
                skin
            ),
            bar(status.done, status.total, skin)
        ]
        .spacing(8)
        .into(),
        "missing" => row![
            text(if status.detail.is_empty() {
                "Dictation needs a one-time download. It then works offline, on your processor."
            } else {
                &status.detail
            })
            .size(14)
            .width(Fill),
            press("Not now", Dictation::Later, Tone::Bare, skin, still),
            Press::new(
                text(format!("Download  ·  {:.0} MB", status.total as f64 / 1e6)).size(14),
                Some(Message::Dictation(Dictation::Install)),
                Tone::Soft,
                skin,
                still
            )
            .padding(7., 13.)
        ]
        .spacing(8)
        .align_y(Alignment::Center)
        .into(),
        _ => return None,
    };
    Some(container(body).padding([4, 8]).width(Fill).into())
}

pub fn bar<'a>(done: u64, total: u64, skin: Skin) -> Element<'a, Message> {
    progress_bar(0.0..=1., done as f32 / total.max(1) as f32)
        .girth(5)
        .style(move |_| progress_bar::Style {
            background: skin.panel.into(),
            bar: skin.accent.into(),
            border: border::rounded(3),
        })
        .into()
}

/// Files being read right now.
pub fn reading(app: &CoreApp, skin: Skin) -> Option<Element<'_, Message>> {
    let first = app.reading.first()?;
    let more = app.reading.len() + app.file_queue.len() - 1;
    let label = if more > 0 {
        format!("Reading {} and {more} more…", ellipsize(first, 36))
    } else {
        format!("Reading {}…", ellipsize(first, 44))
    };
    Some(
        row![
            Working {
                skin,
                still: app.reduced()
            },
            text(label).size(14)
        ]
        .spacing(10)
        .align_y(Alignment::Center)
        .padding([4, 8])
        .into(),
    )
}

/// The files a message came with.
pub fn sent<'a>(app: &'a CoreApp, turn: &'a Turn, skin: Skin) -> Option<Element<'a, Message>> {
    if turn.files.is_empty() {
        return None;
    }
    let mut chips = row![].spacing(8);
    for file in &turn.files {
        let there = app.sources.iter().any(|source| source.id == file.id);
        let mut label = row![
            icon("\u{e8a5}", 14.),
            text(ellipsize(&file.name, 34).into_owned()).size(14)
        ]
        .spacing(8)
        .align_y(Alignment::Center);
        if let Some(pages) = file.pages {
            label = label.push(subtitle(
                format!("{pages} page{}", if pages == 1 { "" } else { "s" }),
                skin,
            ));
        }
        chips = chips.push(hint(
            Press::new(
                label,
                there.then_some(Message::PreviewSource(file.id)),
                Tone::Soft,
                skin,
                app.reduced(),
            )
            .padding(8., 13.),
            if there {
                "Show the text Core read"
            } else {
                "Removed from this chat"
            },
        ));
    }
    Some(
        container(chips.wrap().vertical_spacing(8).align_x(Alignment::End))
            .max_width(560)
            .into(),
    )
}

/// What Core said while it worked, above the answer.
pub fn updates<'a>(turn: &'a Turn, skin: Skin) -> Option<Element<'a, Message>> {
    if turn.updates.is_empty() {
        return None;
    }
    let mut lines = column![].spacing(5);
    for note in &turn.updates {
        lines = lines.push(text(note.text.as_str()).size(15).color(skin.muted));
    }
    Some(lines.into())
}

/// Which files were read, how much of them, and which checks ran. Quiet unless something is open.
pub fn evidence<'a>(turn: &'a Turn, skin: Skin) -> Option<Element<'a, Message>> {
    let mut lines = column![].spacing(5);
    let mut any = false;
    if turn
        .settings
        .as_ref()
        .is_none_or(|s| s.verification != Verification::Off)
        || !turn.readings.is_empty()
    {
        for note in turn.readings.iter().take(6) {
            any = true;
            let state = if note.whole { "read in full" } else { "" };
            let parts: Vec<_> = [state, note.detail.as_str()]
                .into_iter()
                .filter(|part| !part.is_empty())
                .collect();
            lines = lines.push(subtitle(
                format!("{}  ·  {}", ellipsize(&note.name, 40), parts.join("  ·  ")),
                skin,
            ));
        }
    }
    let named = |status: &str| -> Vec<&str> {
        turn.checks
            .iter()
            .filter(|check| check.status == status)
            .map(|check| match check.kind.as_str() {
                "arithmetic" => "calculations",
                "conclusions" => "conclusions against the numbers",
                "sources" => "facts against their sources",
                "facts" if check.detail.starts_with("The tool record") => "what the tools did",
                "facts" if check.detail.starts_with("The calendar") => "the steps between dates",
                "facts" => "the date and name",
                _ => "your setup",
            })
            .collect()
    };
    let (passed, corrected, open) = (named("passed"), named("corrected"), named("open"));
    if !corrected.is_empty() {
        any = true;
        lines = lines.push(subtitle(
            format!("Corrected after checking {}", corrected.join(", ")),
            skin,
        ));
    }
    if !passed.is_empty() {
        any = true;
        lines = lines.push(subtitle(format!("Checked {}", passed.join(", ")), skin));
    }
    if !open.is_empty() {
        any = true;
        let details: Vec<_> = turn
            .checks
            .iter()
            .filter(|check| check.status == "open" && !check.detail.is_empty())
            .map(|check| check.detail.as_str())
            .collect();
        lines = lines.push(
            text(format!(
                "Please check {}. {}",
                open.join(", "),
                details.join(" ")
            ))
            .size(14)
            .color(skin.accent),
        );
    }
    any.then(|| lines.into())
}
