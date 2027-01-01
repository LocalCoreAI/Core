//! Pilot's island: one bar at the top of the screen that grows for questions, answers and steps.
use super::*;
use iced::widget::column;
use crate::{
    assist::Phase,
    flight::{Act, ROW, State, TASK},
};

fn say(act: Act) -> Message {
    Message::Pilot(act)
}

/// The button that opens Pilot.
pub fn entry(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let label = (app.width > 620.).then(|| text("Pilot").size(14));
    hint(
        button(row![icon("\u{e7c9}", 15.), label].spacing(7).align_y(Alignment::Center))
            .padding([8, 11])
            .on_press_maybe(cfg!(windows).then(|| say(Act::Open)))
            .style(move |_, state| styled(skin, ButtonLook::Line, state)),
        "Let the model use this PC  ·  Ctrl+3",
    )
}

/// A round button in the bar.
fn round<'a>(content: impl Into<Element<'a, Message>>, look: ButtonLook, skin: Skin, act: Option<Act>) -> Element<'a, Message> {
    button(container(content).center(34))
        .padding(0)
        .on_press_maybe(act.map(say))
        .style(move |_, state| {
            let mut style = styled(skin, look, state);
            style.border = border::rounded(17);
            style
        })
        .into()
}

/// The microphone, or five bars that move with the voice.
fn microphone(pilot: &State, skin: Skin) -> Element<'_, Message> {
    match &pilot.voice {
        None => round(icon("\u{e720}", 16.), ButtonLook::Quiet, skin, Some(Act::Voice)),
        Some(voice) => {
            let live = voice.phase == Phase::Listening;
            let bars = [0.45, 0.8, 1., 0.7, 0.4].map(|part: f32| {
                let height = if live { 4. + (voice.level * part * 26.).min(16.) } else { 4. };
                container(Space::new()).width(3).height(height).style(move |_| flat(skin.accent_ink, 2.)).into()
            });
            round(iced::widget::Row::from_iter(bars).spacing(2).align_y(Alignment::Center), ButtonLook::Primary, skin, Some(Act::Voice))
        }
    }
}

fn bar(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let pilot = &app.pilot;
    let (now, running) = (&pilot.now, pilot.running());
    let doing = now.steps.iter().rev().find(|s| s.state != "said").map(|s| s.text.as_str());
    let placeholder: Cow<'_, str> = if now.ask.as_ref().is_some_and(|a| a.answer) {
        "Your answer".into()
    } else if running {
        // The bar itself says what is going on.
        ellipsize(doing.unwrap_or("Starting…"), 42)
    } else if pilot.voice.as_ref().is_some_and(|v| v.phase == Phase::Loading) {
        "Getting ready to listen…".into()
    } else if pilot.voice.is_some() {
        if pilot.mic.is_empty() { "Listening. What should I do?".into() } else { format!("Listening through {}", ellipsize(&pilot.mic, 24)).into() }
    } else {
        "What should I do?".into()
    };
    let field = text_input(&placeholder, &pilot.draft)
        .id(TASK)
        .size(15)
        .padding([8, 6])
        .on_input(|t| say(Act::Write(t)))
        .on_submit(say(Act::Send))
        .style(move |_, _| text_input::Style {
            background: Color::TRANSPARENT.into(),
            border: border::rounded(0),
            icon: skin.muted,
            placeholder: if running { skin.ink } else { skin.muted },
            value: skin.ink,
            selection: skin.accent_bg,
        });
    let folds = pilot.answer().is_some() || pilot.unfolded;
    row![
        microphone(pilot, skin),
        field.width(Fill),
        pilot.written().then(|| round(icon("\u{e74a}", 14.), ButtonLook::Primary, skin, Some(Act::Send))),
        (running && !pilot.written()).then(|| round(icon("\u{e71a}", 13.), ButtonLook::Primary, skin, Some(Act::Stop))),
        round(icon(if folds { "\u{e70e}" } else { "\u{e70d}" }, 11.), ButtonLook::Quiet, skin, Some(Act::Unfold)),
        round(icon("\u{e740}", 13.), ButtonLook::Quiet, skin, Some(Act::Close)),
    ]
    .spacing(3)
    .height(ROW)
    .padding([0, 10])
    .align_y(Alignment::Center)
    .into()
}

fn steps(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let pilot = &app.pilot;
    let running = pilot.running();
    let mut list = column![].spacing(6);
    if pilot.now.steps.is_empty() {
        list = list.push(subtitle("Say or type what to do. You can change your mind while I work. Esc stops me.", skin).size(13));
    }
    for step in &pilot.now.steps {
        let (code, tint) = match step.state.as_str() {
            "done" => ("\u{e73e}", skin.muted),
            "failed" => ("\u{e711}", skin.bad),
            "stopped" => ("\u{e71a}", skin.muted),
            "said" => ("\u{e8bd}", skin.ink),
            _ => ("\u{e76c}", skin.ink),
        };
        let tone = if matches!(step.state.as_str(), "doing" | "said") { skin.ink } else { skin.muted };
        list = list.push(
            row![
                container(icon(code, 11.).color(tint)).width(20).padding(iced::Padding::ZERO.top(3)),
                column![
                    text(&step.text).size(13).color(tone).wrapping(text::Wrapping::WordOrGlyph),
                    (!step.detail.is_empty()).then(|| subtitle(&step.detail, skin).size(12)),
                ]
                .spacing(1)
                .width(Fill),
            ]
            .spacing(3),
        );
    }
    let option = |label: String, act: Act| {
        button(text(label).size(12)).padding([5, 8]).on_press_maybe((!running).then(|| say(act))).style(move |_, state| styled(skin, ButtonLook::Quiet, state))
    };
    column![
        scrollable(container(list).padding(iced::Padding { top: 0., right: 16., bottom: 6., left: 4. })).id("pilot-steps").width(Fill).height(Fill),
        row![
            option(if pilot.every { "Asks: every step" } else { "Asks: risky steps" }.into(), Act::Every),
            option(if pilot.picture { "Eyes: pictures" } else { "Eyes: fast" }.into(), Act::Picture),
            option(if pilot.now.words { "Log: with words" } else { "Log: no words" }.into(), Act::Log),
            option(format!("Mic: {}", if pilot.mic.is_empty() { "automatic".into() } else { ellipsize(&pilot.mic, 10) }), Act::Mic),
            Space::new().width(Fill),
            (!pilot.now.task.is_empty()).then(|| option("Start fresh".into(), Act::New)),
        ]
    ]
    .spacing(4)
    .into()
}

pub fn page(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let pilot = &app.pilot;
    let mut below = column![].spacing(8);
    if let Some(partial) = pilot.partial() {
        below = below.push(text(partial).size(14).color(skin.muted).wrapping(text::Wrapping::WordOrGlyph));
    }
    if let Some(ask) = &pilot.now.ask {
        below = below.push(text(&ask.title).size(15).font(semibold()).wrapping(text::Wrapping::WordOrGlyph));
        if !ask.answer {
            below = below.push(
                row![
                    action("Allow", Some(say(Act::Answer(true))), skin, ButtonLook::Primary),
                    action("No", Some(say(Act::Answer(false))), skin, ButtonLook::Line),
                ]
                .spacing(8),
            );
        }
    } else if let Some(answer) = pilot.answer() {
        below = below.push(scrollable(text(answer).size(14).width(Fill).wrapping(text::Wrapping::WordOrGlyph)));
    }
    if let Some(note) = pilot.note() {
        below = below.push(text(note).size(12).color(if pilot.error.is_some() { skin.bad } else { skin.muted }));
    }
    if pilot.unfolded {
        below = below.push(steps(app, skin));
    }
    let shown = pilot.size.1 > ROW + 4.;
    container(column![
        bar(app, skin),
        shown.then(|| container(below).padding(iced::Padding { top: 0., right: 18., bottom: 12., left: 18. }).height(Fill).clip(true)),
    ])
    .width(Fill)
    .height(Fill)
    .clip(true)
    .style(move |_| container::Style {
        text_color: Some(skin.ink),
        border: border::rounded(27).width(1).color(skin.line),
        ..flat(skin.panel, 27.)
    })
    .into()
}
