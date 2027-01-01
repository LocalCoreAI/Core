//! Pictures in the message box, in the chat and full size, and the list of sources behind a bubble.
use iced::{
    Alignment, ContentFit, Element, Fill, border,
    widget::{Space, button, column, container, image, progress_bar, row, scrollable, stack, text},
};
use uuid::Uuid;

use super::{
    ButtonLook, Press, Skin, Tone, action, control, divider, ellipsize, flat, hint, icon, panel,
    semibold, subtitle,
};
use crate::{
    app::{CoreApp, Message},
    domain::{ImageRef, Turn},
};

fn square<'a>(app: &'a CoreApp, id: Uuid, side: f32, skin: Skin) -> Element<'a, Message> {
    match app.thumbs.get(&id) {
        Some(thumb) => image(thumb.tile.clone()).width(side).height(side).into(),
        None => container(icon("\u{e8b9}", 20.).color(skin.muted))
            .center_x(side)
            .center_y(side)
            .style(move |_| flat(skin.panel, 14.))
            .into(),
    }
}

fn open<'a>(content: Element<'a, Message>, id: Uuid) -> Element<'a, Message> {
    button(content)
        .padding(0)
        .on_press(Message::ViewPicture(id))
        .style(|_, _| button::Style::default())
        .into()
}

/// Pictures waiting to be sent, with what is still missing before the model can read them.
pub fn waiting(app: &CoreApp, skin: Skin) -> Option<Element<'_, Message>> {
    if app.pictures.is_empty() && app.adding == 0 {
        return None;
    }
    let mut shown = row![].spacing(10);
    for ImageRef { id, name, .. } in &app.pictures {
        let remove = container(
            button(
                container(icon("\u{e711}", 8.).color(skin.ink))
                    .center_x(20)
                    .center_y(20),
            )
            .padding(0)
            .on_press_maybe(app.can_draft().then_some(Message::RemovePicture(*id)))
            .style(move |_, status| button::Style {
                background: Some(
                    if status == button::Status::Hovered {
                        skin.surface
                    } else {
                        skin.base
                    }
                    .into(),
                ),
                border: border::rounded(10).width(1).color(skin.line),
                ..Default::default()
            }),
        )
        .align_right(Fill)
        .padding(4);
        shown = shown.push(hint(
            container(stack![open(square(app, *id, 72., skin), *id), remove]).width(72),
            name,
        ));
    }
    if app.adding > 0 {
        shown = shown.push(
            container(subtitle("Adding…", skin))
                .center_x(72)
                .center_y(72)
                .style(move |_| flat(skin.panel, 14.)),
        );
    }
    let mut content = column![shown.wrap().vertical_spacing(8)].spacing(10);
    if !app.sees_images() && !app.pictures.is_empty() {
        content = content.push(support(app, skin));
    }
    Some(container(content).padding([4, 4]).width(Fill).into())
}

fn support(app: &CoreApp, skin: Skin) -> Element<'_, Message> {
    let Some(vision) = &app.vision else {
        return subtitle("Checking whether this model can see images…", skin).into();
    };
    let line = |title: &'static str, about: String| {
        column![text(title).size(14).font(semibold()), subtitle(about, skin)]
            .spacing(2)
            .width(Fill)
    };
    let press = |label: &'static str, step: &'static str| {
        action(
            label,
            app.settings_editable().then_some(Message::Vision(step)),
            skin,
            ButtonLook::Primary,
        )
    };
    let body: Element<_> = match vision.state.as_str() {
        "missing" => row![
            line(
                "This model needs one more file to see images",
                if vision.detail.is_empty() {
                    "It runs on the processor, so chat speed and graphics memory stay the same."
                        .into()
                } else {
                    vision.detail.clone()
                }
            ),
            action(
                format!("Download  ·  {:.1} GB", vision.total as f64 / 1e9),
                Some(Message::Vision("install")),
                skin,
                ButtonLook::Primary,
            )
        ]
        .spacing(12)
        .align_y(Alignment::Center)
        .into(),
        "downloading" => column![
            row![
                text("Adding image support").size(14).width(Fill),
                subtitle(
                    format!(
                        "{:.0}%",
                        100. * vision.done as f64 / vision.total.max(1) as f64
                    ),
                    skin
                )
            ],
            progress_bar(0.0..=1., vision.done as f32 / vision.total.max(1) as f32)
                .girth(5)
                .style(move |_| progress_bar::Style {
                    background: skin.panel.into(),
                    bar: skin.accent.into(),
                    border: border::rounded(3),
                })
        ]
        .spacing(8)
        .into(),
        "ready" if app.saving => subtitle("Turning on image support…", skin).into(),
        "ready" => row![
            line(
                "Image support is ready",
                "The model reloads once to turn it on.".into()
            ),
            press("Turn on", "load")
        ]
        .spacing(12)
        .align_y(Alignment::Center)
        .into(),
        _ => line(
            "This model cannot see images",
            "Pick another model, or use Text from image in the + menu.".into(),
        )
        .into(),
    };
    container(body)
        .padding([10, 12])
        .width(Fill)
        .style(move |_| flat(skin.panel, 14.))
        .into()
}

/// Pictures above the words of a sent message.
pub fn sent<'a>(app: &'a CoreApp, turn: &'a Turn, skin: Skin) -> Option<Element<'a, Message>> {
    let content: Element<_> = match turn.images.as_slice() {
        [] => return None,
        [one] => open(
            match app.thumbs.get(&one.id) {
                Some(thumb) => image(thumb.whole.clone())
                    .width(thumb.width)
                    .height(thumb.height)
                    .into(),
                None => square(app, one.id, 180., skin),
            },
            one.id,
        ),
        many => many
            .iter()
            .fold(row![].spacing(8), |line, picture| {
                line.push(open(square(app, picture.id, 132., skin), picture.id))
            })
            .wrap()
            .vertical_spacing(8)
            .align_x(Alignment::End)
            .into(),
    };
    Some(container(content).max_width(560).into())
}

/// Pictures and videos that Core made, with what a person does next.
pub fn made<'a>(app: &'a CoreApp, turn: &'a Turn, skin: Skin) -> Option<Element<'a, Message>> {
    use crate::studio::Act;
    let picture = sent(app, turn, skin)?;
    let one = turn.images.first()?;
    let clip = one.clip.is_some();
    Some(
        column![
            picture,
            row![
                clip.then(|| action("Play video", Some(Message::Studio(Act::Play(one.id))), skin, ButtonLook::Primary)),
                action(if clip { "Save video" } else { "Save picture" }, Some(Message::Studio(Act::Save(one.id))), skin, ButtonLook::Line),
            ]
            .spacing(8)
        ]
        .spacing(10)
        .into(),
    )
}

/// What dropping a file here will do.
pub fn drop_target<'a>(skin: Skin) -> Element<'a, Message> {
    container(
        container(
            column![
                icon("\u{e8b9}", 30.).color(skin.accent),
                text("Drop to add").size(20).font(semibold()),
                subtitle("Images, documents and code", skin)
            ]
            .spacing(9)
            .align_x(Alignment::Center),
        )
        .padding([34, 60])
        .style(move |_| {
            let mut style = panel(skin, skin.surface, 26.);
            style.border = border::rounded(26).width(2).color(skin.accent);
            style
        }),
    )
    .center(Fill)
    .into()
}

pub fn viewer<'a>(app: &'a CoreApp, skin: Skin) -> Option<Element<'a, Message>> {
    let (id, whole) = app.viewing.as_ref()?;
    let picture: Element<_> = match whole
        .as_ref()
        .or_else(|| app.thumbs.get(id).map(|thumb| &thumb.whole))
    {
        Some(handle) => image(handle.clone())
            .content_fit(ContentFit::ScaleDown)
            .width(Fill)
            .height(Fill)
            .into(),
        None => container(subtitle("Opening…", skin)).center(Fill).into(),
    };
    Some(
        button(
            column![
                row![
                    Space::new().width(Fill),
                    control("\u{e711}", "Close · Esc", Some(Message::ClosePopup), skin)
                ],
                picture
            ]
            .spacing(8),
        )
        .padding(18)
        .width(Fill)
        .height(Fill)
        .on_press(Message::ClosePopup)
        .style(|_, _| button::Style::default())
        .into(),
    )
}

/// Every source behind one bubble.
pub fn source_list<'a>(app: &'a CoreApp, skin: Skin) -> Element<'a, Message> {
    let mut list = column![].spacing(2);
    for (title, url) in &app.source_list {
        list = list.push(
            Press::new(
                column![
                    text(ellipsize(title, 62)).size(15).color(skin.ink),
                    subtitle(
                        ellipsize(url.trim_start_matches("https://"), 62).into_owned(),
                        skin
                    )
                ]
                .spacing(2)
                .width(Fill),
                Some(Message::OpenLink(url.clone())),
                Tone::Bare,
                skin,
                app.reduced(),
            )
            .padding(9., 12.)
            .width(Fill),
        );
    }
    let tall = app.source_list.len() > 6;
    let list: Element<_> = if tall {
        scrollable(list).height(360).into()
    } else {
        list.into()
    };
    container(iced::widget::opaque(
        container(
            column![
                row![
                    text("Sources").size(18).font(semibold()).width(Fill),
                    control("\u{e711}", "Close · Esc", Some(Message::ClosePopup), skin)
                ]
                .padding([0, 8])
                .align_y(Alignment::Center),
                divider(skin),
                list
            ]
            .spacing(8),
        )
        .padding(12)
        .width(460)
        .style(move |_| panel(skin, skin.surface, 22.)),
    ))
    .padding(18)
    .center(Fill)
    .into()
}
