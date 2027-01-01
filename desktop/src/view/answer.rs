//! Draws replies.
use iced::{
    Alignment, Element, Fill, Theme, border,
    widget::{column, container, markdown, rich_text, row, text},
};

use super::{ButtonLook, Skin, action, panel, semibold};
use crate::app::Message;

/// Iced draws code on black in every theme. This follows the page.
pub fn settings(size: f32, theme: Theme, skin: Skin) -> markdown::Settings {
    let mut settings = markdown::Settings::with_text_size(size, theme);
    // Headings order a reply. They should not shout.
    let step = |by: f32| iced::Pixels(size * by);
    (settings.h1_size, settings.h2_size, settings.h3_size) = (step(1.5), step(1.25), step(1.1));
    (settings.h4_size, settings.h5_size, settings.h6_size) = (step(1.), step(1.), step(1.));
    settings.style.inline_code_color = skin.ink;
    settings.style.inline_code_highlight.background = skin.hover.into();
    settings
}

/// Replies as plain Markdown, with sources in small bubbles.
pub struct Reader(pub Skin);

impl<'a> markdown::Viewer<'a, Message> for Reader {
    fn on_link_click(url: markdown::Uri) -> Message {
        Message::OpenLink(url)
    }

    fn paragraph(
        &self,
        settings: markdown::Settings,
        body: &markdown::Text,
    ) -> Element<'a, Message> {
        let mut style = settings.style;
        style.link_color = self.0.muted;
        let skin = self.0;
        // Sources sit in a small bubble. Everything else keeps its own look.
        let spans: Vec<_> = body
            .spans(style)
            .iter()
            .cloned()
            .map(|span| {
                if span
                    .link
                    .as_deref()
                    .is_none_or(|link| crate::sources::links(link).is_none())
                {
                    return span;
                }
                span.size(12.5)
                    .color(skin.ink.scale_alpha(0.8))
                    .background(skin.ink.scale_alpha(0.11))
                    .border(border::rounded(10))
                    .padding(iced::Padding {
                        top: -1.,
                        bottom: 1.,
                        left: 7.,
                        right: 7.,
                    })
            })
            .collect();
        rich_text(spans)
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
