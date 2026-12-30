//! How full the context is: the ring in the message box, and what opens from it.
use super::{play::{Ring, ring_color, tight}, *};
use iced::widget::column;

/// Tokens in use and the size at which something has to give. Measured where the engine reported it, else estimated.
pub fn used(app: &CoreApp) -> Option<(f64, f64)> {
    if app.in_core() {
        let window = f64::from(app.model()?.context?);
        return Some(app.context_size().unwrap_or((0., window)));
    }
    let loaded = app.model()?.context?;
    let cap = app.settings.as_ref()?.context_window.unwrap_or(loaded).min(loaded);
    let draft = app.composer.text().chars().count();
    let mut later = draft;
    // The last measured request, and what was written since.
    let mut measured = None;
    for entry in app.transcript.iter().rev() {
        later += entry.turn.content.chars().count();
        let window = entry.turn.context.as_ref().and_then(|c| c.context_window);
        if let (Some(share), Some(window)) = (entry.turn.metrics.get("context_utilization"), window) {
            measured = Some(share.value / 100. * f64::from(window));
            break;
        }
    }
    let (rough, _) = context_estimate(later, cap as usize);
    Some((measured.unwrap_or(0.) + rough as f64, f64::from(cap)))
}

fn share((used, limit): (f64, f64)) -> f32 {
    (used / limit.max(1.)).clamp(0., 1.) as f32
}

pub fn ring<'a>(app: &'a CoreApp, room: f32, skin: Skin) -> Option<Element<'a, Message>> {
    let now = used(app)?;
    let filled = share(now);
    let label = (filled >= 0.6 && room > 430.).then(|| text(format!("{:.0}%", filled * 100.)).size(13).color(ring_color(filled, skin)));
    Some(
        container(hint(
            Press::new(
                container(row![Element::from(Ring { skin, filled }), label].spacing(7).align_y(Alignment::Center))
                    .center_y(36)
                    .padding([0, 9]),
                Some(Message::Popup(crate::app::Pop::Context)),
                Tone::Bare,
                skin,
                app.reduced(),
            )
            .padding(0., 0.)
            .radius(18.),
            if tight(filled) { "The context is almost full  ·  Ctrl+." } else { "Context in use  ·  Ctrl+." },
        ))
        .id(crate::app::Pop::Context.anchor())
        .into(),
    )
}

/// What opens above the ring.
pub fn panel_body(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let Some(now) = used(app) else {
        return subtitle("Connect a model to see its context.", skin).into();
    };
    let filled = share(now);
    // The same K as in the name of the context size.
    let count = |n: f64| if n < 1024. { format!("{n:.0}") } else if n < 10_240. { format!("{:.1}K", n / 1024.) } else { format!("{:.0}K", n / 1024.) };
    let mut page = column![
        row![
            text("Context").size(16).font(semibold()).width(Fill),
            text(format!("{:.0}% used", filled * 100.)).size(14).color(ring_color(filled, skin))
        ]
        .align_y(Alignment::Center),
        meter(filled, ring_color(filled, skin), skin),
        subtitle(format!("{} of {} tokens, {} left", count(now.0), count(now.1), count((now.1 - now.0).max(0.))), skin),
    ]
    .spacing(10);
    if app.in_core() {
        return page.push(core::context(app, skin)).into();
    }
    page = page.push(subtitle(
        "When it is full, Core shortens or leaves out the oldest messages. The chat on screen stays complete. A new chat starts empty.",
        skin,
    ));
    if let (Some(settings), Some(max)) = (&app.settings, app.model().and_then(|m| m.context))
        && app.settings_editable()
    {
        let presets: Vec<_> = [4, 8, 16, 32, 64, 128, 256, 400, 512, 768, 1024]
            .into_iter()
            .map(|k| k * 1024)
            .filter(|n| *n <= max)
            .map(crate::domain::EngineContext)
            .collect();
        page = page.push(
            row![
                subtitle("Limit", skin),
                pick_list(presets, Some(crate::domain::EngineContext(settings.context_window.unwrap_or(max).min(max))), Message::PickCap)
                    .text_size(14)
                    .style(field_style)
                    .menu_style(menu_surface)
                    .padding(7),
                Space::new().width(Fill),
                action("More settings", Some(Message::OpenAdvanced), skin, ButtonLook::Line)
            ]
            .align_y(Alignment::Center)
            .spacing(10),
        );
    }
    page.into()
}
