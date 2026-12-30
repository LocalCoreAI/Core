//! The settings controls. One idea runs through them: a soft pill that glides to where you are.
//! Each widget owns its motion and only asks for frames while something moves.
use iced::advanced::{
    Clipboard, Layout, Renderer as _, Shell, Widget,
    layout::{self, Node},
    overlay, renderer,
    widget::{
        Id, Operation,
        operation::{self, Focusable, Outcome, Scrollable},
        tree::{self, Tree},
    },
};
use iced::{
    Color, Element, Event, Fill, Length, Rectangle, Renderer, Shrink, Size, Theme, Vector, border,
    keyboard::{self, Key, key::Named},
    mouse,
    time::Instant,
    window,
};

use super::Skin;
use crate::app::Message;

type El<'a> = Element<'a, Message>;

/// A value that eases to its target and settles exactly on it.
#[derive(Clone, Copy)]
struct Glide {
    from: f32,
    to: f32,
    start: Option<Instant>,
    ms: f32,
}

impl Glide {
    fn new(value: f32, ms: f32) -> Self {
        Self {
            from: value,
            to: value,
            start: None,
            ms,
        }
    }

    fn at(&self, now: Instant) -> f32 {
        let Some(start) = self.start else {
            return self.to;
        };
        let t = (now.saturating_duration_since(start).as_secs_f32() * 1000. / self.ms).min(1.);
        self.from + (self.to - self.from) * (1. - (1. - t).powi(3))
    }

    fn aim(&mut self, value: f32, now: Instant, still: bool) {
        if still {
            *self = Self::new(value, self.ms);
        } else if value != self.to {
            (self.from, self.to, self.start) = (self.at(now), value, Some(now));
        }
    }

    /// Saving takes a few milliseconds and must not make every control blink.
    fn dim_later(&mut self, live: bool, now: Instant, still: bool) {
        let later = if live { 0 } else { 220 };
        self.aim(
            f32::from(live),
            now + std::time::Duration::from_millis(later),
            still,
        );
    }

    fn moving(&mut self, now: Instant) -> bool {
        if self.start.is_some_and(|start| {
            now.saturating_duration_since(start).as_secs_f32() * 1000. >= self.ms
        }) {
            self.start = None;
        }
        self.start.is_some()
    }
}

pub(super) fn mix(a: Color, b: Color, t: f32) -> Color {
    let t = t.clamp(0., 1.);
    let m = |a: f32, b: f32| a + (b - a) * t;
    Color::from_rgba(m(a.r, b.r), m(a.g, b.g), m(a.b, b.b), m(a.a, b.a))
}

pub(super) fn quad(renderer: &mut Renderer, bounds: Rectangle, radius: f32, color: Color) {
    outlined(renderer, bounds, radius, color, Color::TRANSPARENT, 0.);
}

fn outlined(
    renderer: &mut Renderer,
    bounds: Rectangle,
    radius: f32,
    fill: Color,
    edge: Color,
    width: f32,
) {
    if bounds.width > 0. && bounds.height > 0. {
        renderer.fill_quad(
            renderer::Quad {
                bounds,
                border: border::rounded(radius).width(width).color(edge),
                ..renderer::Quad::default()
            },
            fill,
        );
    }
}

fn ring(renderer: &mut Renderer, bounds: Rectangle, radius: f32, skin: Skin) {
    outlined(
        renderer,
        bounds.expand(3.),
        radius + 3.,
        Color::TRANSPARENT,
        skin.accent,
        2.,
    );
}

/// Focus only arrives from the keyboard. A click clears it, so the ring never follows the mouse.
#[derive(Default)]
struct Focus(bool);

impl Focusable for Focus {
    fn is_focused(&self) -> bool {
        self.0
    }
    fn focus(&mut self) {
        self.0 = true;
    }
    fn unfocus(&mut self) {
        self.0 = false;
    }
}

struct Feel {
    focus: Focus,
    now: Option<Instant>,
    over: bool,
    down: bool,
    hover: Glide,
    press: Glide,
    on: Glide,
    live: Glide,
}

impl Feel {
    fn new(on: bool, live: bool) -> Self {
        Self {
            focus: Focus::default(),
            now: None,
            over: false,
            down: false,
            hover: Glide::new(0., 140.),
            press: Glide::new(0., 110.),
            on: Glide::new(f32::from(on), 220.),
            live: Glide::new(f32::from(live), 160.),
        }
    }

    fn now(&self) -> Instant {
        self.now.unwrap_or_else(Instant::now)
    }

    /// Returns true when the control was activated by a click, Enter or Space.
    fn update(
        &mut self,
        event: &Event,
        bounds: Rectangle,
        cursor: mouse::Cursor,
        shell: &mut Shell<'_, Message>,
        (on, live, still): (bool, bool, bool),
    ) -> bool {
        let mut fired = false;
        match event {
            Event::Mouse(mouse::Event::ButtonPressed(mouse::Button::Left)) => {
                if self.focus.0 {
                    self.focus.0 = false;
                    shell.request_redraw();
                }
                if live && cursor.is_over(bounds) {
                    self.down = true;
                    shell.capture_event();
                    shell.request_redraw();
                }
            }
            Event::Mouse(mouse::Event::ButtonReleased(mouse::Button::Left)) if self.down => {
                self.down = false;
                shell.request_redraw();
                if live && cursor.is_over(bounds) {
                    shell.capture_event();
                    fired = true;
                }
            }
            Event::Keyboard(keyboard::Event::KeyPressed { key, repeat, .. })
                if self.focus.0
                    && live
                    && !repeat
                    && !shell.is_event_captured()
                    && matches!(key, Key::Named(Named::Enter | Named::Space)) =>
            {
                shell.capture_event();
                fired = true;
            }
            Event::Window(window::Event::RedrawRequested(now)) => {
                self.now = Some(*now);
                self.hover.aim(f32::from(self.over && live), *now, still);
                self.press.aim(f32::from(self.down), *now, still);
                self.on.aim(f32::from(on), *now, still);
                self.live.dim_later(live, *now, still);
                if [
                    &mut self.hover,
                    &mut self.press,
                    &mut self.on,
                    &mut self.live,
                ]
                .into_iter()
                .fold(false, |any, glide| glide.moving(*now) || any)
                {
                    shell.request_redraw();
                }
            }
            _ => {}
        }
        let over = cursor.is_over(bounds);
        if over != self.over {
            self.over = over;
            shell.request_redraw();
        }
        fired
    }
}

fn pointer(live: bool, over: bool) -> mouse::Interaction {
    if live && over {
        mouse::Interaction::Pointer
    } else {
        mouse::Interaction::None
    }
}

// ---------------------------------------------------------------- Switch

/// The pill crosses the track and stretches on the way.
pub struct Switch {
    pub on: bool,
    pub message: Option<Message>,
    pub skin: Skin,
    pub still: bool,
}

struct SwitchState {
    feel: Feel,
    left: Glide,
    right: Glide,
}

impl Widget<Message, Theme, Renderer> for Switch {
    fn size(&self) -> Size<Length> {
        Size::new(Length::Fixed(46.), Length::Fixed(26.))
    }

    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<SwitchState>()
    }

    fn state(&self) -> tree::State {
        let on = f32::from(self.on);
        tree::State::new(SwitchState {
            feel: Feel::new(self.on, self.message.is_some()),
            left: Glide::new(on, 240.),
            right: Glide::new(on, 240.),
        })
    }

    fn layout(&mut self, _: &mut Tree, _: &Renderer, _: &layout::Limits) -> Node {
        Node::new(Size::new(46., 26.))
    }

    fn operate(
        &mut self,
        tree: &mut Tree,
        layout: Layout<'_>,
        _: &Renderer,
        operation: &mut dyn Operation,
    ) {
        if self.message.is_some() {
            let state = tree.state.downcast_mut::<SwitchState>();
            operation.focusable(None, layout.bounds(), &mut state.feel.focus);
        }
    }

    fn update(
        &mut self,
        tree: &mut Tree,
        event: &Event,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        _: &Renderer,
        _: &mut dyn Clipboard,
        shell: &mut Shell<'_, Message>,
        _: &Rectangle,
    ) {
        let state = tree.state.downcast_mut::<SwitchState>();
        let props = (self.on, self.message.is_some(), self.still);
        if state
            .feel
            .update(event, layout.bounds(), cursor, shell, props)
            && let Some(message) = &self.message
        {
            shell.publish(message.clone());
        }
        if let Event::Window(window::Event::RedrawRequested(now)) = event {
            let target = f32::from(self.on);
            if target != state.left.to {
                // The leading edge arrives first and the trailing edge catches up.
                (state.left.ms, state.right.ms) = if self.on { (300., 170.) } else { (170., 300.) };
            }
            state.left.aim(target, *now, self.still);
            state.right.aim(target, *now, self.still);
            if state.left.moving(*now) | state.right.moving(*now) {
                shell.request_redraw();
            }
        }
    }

    fn mouse_interaction(
        &self,
        _: &Tree,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        _: &Rectangle,
        _: &Renderer,
    ) -> mouse::Interaction {
        pointer(self.message.is_some(), cursor.is_over(layout.bounds()))
    }

    fn draw(
        &self,
        tree: &Tree,
        renderer: &mut Renderer,
        _: &Theme,
        _: &renderer::Style,
        layout: Layout<'_>,
        _: mouse::Cursor,
        _: &Rectangle,
    ) {
        let state = tree.state.downcast_ref::<SwitchState>();
        let (feel, now, skin) = (&state.feel, state.feel.now(), self.skin);
        let b = layout.bounds();
        let on = feel.on.at(now);
        let dim = SWITCH_DIM + (1. - SWITCH_DIM) * feel.live.at(now);
        let off = mix(skin.accent_bg, skin.line, 0.5 + 0.5 * feel.hover.at(now));
        let track = mix(off, skin.accent, on);
        quad(renderer, b, 13., track.scale_alpha(dim));
        let (travel, size, squeeze) = (b.width - b.height, 18., 3. * feel.press.at(now));
        let left = b.x + 4. + travel * state.left.at(now) - squeeze * on;
        let right = b.x + 4. + size + travel * state.right.at(now) + squeeze * (1. - on);
        quad(
            renderer,
            Rectangle {
                x: left,
                y: b.y + 4.,
                width: (right - left).max(size),
                height: size,
            },
            9.,
            mix(skin.muted, skin.accent_ink, on).scale_alpha(dim),
        );
        if feel.focus.0 {
            ring(renderer, b, 13., skin);
        }
    }
}

impl<'a> From<Switch> for El<'a> {
    fn from(widget: Switch) -> Self {
        Element::new(widget)
    }
}

// ---------------------------------------------------------------- Choice

#[derive(Clone, Copy, PartialEq)]
enum Shape {
    /// Side by side in a track. Stacks when the options do not fit.
    Track,
    /// A vertical list with a small bar from the Core mark beside the current item.
    Rail,
}

/// One pill glides between the options.
pub struct Choice<'a> {
    options: Vec<El<'a>>,
    selected: Option<usize>,
    marked: Option<usize>,
    pick: Option<Box<dyn Fn(usize) -> Message + 'a>>,
    shape: Shape,
    height: f32,
    centered: bool,
    fill: bool,
    skin: Skin,
    still: bool,
}

impl<'a> Choice<'a> {
    pub fn track(options: Vec<El<'a>>, selected: Option<usize>, skin: Skin, still: bool) -> Self {
        Self {
            options,
            selected,
            marked: None,
            pick: None,
            shape: Shape::Track,
            height: 34.,
            centered: true,
            fill: false,
            skin,
            still,
        }
    }

    pub fn rail(options: Vec<El<'a>>, selected: Option<usize>, skin: Skin, still: bool) -> Self {
        Self {
            shape: Shape::Rail,
            height: 40.,
            centered: false,
            ..Self::track(options, selected, skin, still)
        }
    }

    /// Take the whole width, shared evenly.
    pub fn fill(mut self) -> Self {
        self.fill = true;
        self
    }

    pub fn height(mut self, height: f32) -> Self {
        self.height = height;
        self
    }

    pub fn centered(mut self, centered: bool) -> Self {
        self.centered = centered;
        self
    }

    /// Outline an option without choosing it, for the Alt+E effort shortcut.
    pub fn marked(mut self, index: Option<usize>) -> Self {
        self.marked = index;
        self
    }

    pub fn on_pick(mut self, live: bool, pick: impl Fn(usize) -> Message + 'a) -> Self {
        self.pick = live.then(|| Box::new(pick) as _);
        self
    }
}

struct ChoiceState {
    focus: Focus,
    now: Option<Instant>,
    over: Option<usize>,
    down: Option<usize>,
    hover: Vec<Glide>,
    lead: Glide,
    trail: Glide,
    shown: Glide,
    live: Glide,
    cells: Vec<Rectangle>,
    upright: bool,
}

impl ChoiceState {
    /// Positions live in option space, so resizing the window never triggers a glide.
    fn edge(&self, position: f32, far: bool) -> f32 {
        let last = self.cells.len() - 1;
        let position = position.clamp(0., last as f32);
        let (low, high) = (position.floor() as usize, position.ceil() as usize);
        let side = |i: usize| {
            let c = self.cells[i];
            match (self.upright, far) {
                (true, false) => c.y,
                (true, true) => c.y + c.height,
                (false, false) => c.x,
                (false, true) => c.x + c.width,
            }
        };
        side(low) + (side(high) - side(low)) * position.fract()
    }
}

impl Widget<Message, Theme, Renderer> for Choice<'_> {
    fn size(&self) -> Size<Length> {
        Size::new(
            if self.shape == Shape::Rail || self.fill {
                Fill
            } else {
                Shrink
            },
            Shrink,
        )
    }

    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<ChoiceState>()
    }

    fn state(&self) -> tree::State {
        let at = self.selected.unwrap_or(0) as f32;
        tree::State::new(ChoiceState {
            focus: Focus::default(),
            now: None,
            over: None,
            down: None,
            hover: Vec::new(),
            lead: Glide::new(at, 260.),
            trail: Glide::new(at, 260.),
            shown: Glide::new(f32::from(self.selected.is_some()), 160.),
            live: Glide::new(f32::from(self.pick.is_some()), 160.),
            cells: Vec::new(),
            upright: self.shape == Shape::Rail,
        })
    }

    fn children(&self) -> Vec<Tree> {
        self.options.iter().map(Tree::new).collect()
    }

    fn diff(&self, tree: &mut Tree) {
        tree.diff_children(&self.options);
    }

    fn layout(&mut self, tree: &mut Tree, renderer: &Renderer, limits: &layout::Limits) -> Node {
        let state = tree.state.downcast_mut::<ChoiceState>();
        let room = limits.max().width;
        let (inset, pad) = match self.shape {
            Shape::Track => (3., 15.),
            Shape::Rail if self.centered => (0., 0.),
            Shape::Rail => (0., 17.),
        };
        let loose = layout::Limits::new(
            Size::ZERO,
            Size::new((room - 2. * (inset + pad)).max(0.), f32::INFINITY),
        );
        let nodes: Vec<Node> = self
            .options
            .iter_mut()
            .zip(&mut tree.children)
            .map(|(option, tree)| option.as_widget_mut().layout(tree, renderer, &loose))
            .collect();
        let natural: f32 = nodes.iter().map(|n| n.size().width + 2. * pad).sum();
        state.upright = self.shape == Shape::Rail || natural + 2. * inset > room;
        let gap = if self.shape == Shape::Rail { 2. } else { 0. };
        let spare = if self.fill && !state.upright { (room - 2. * inset - natural) / nodes.len().max(1) as f32 } else { 0. };
        let (mut x, mut y) = (inset, inset);
        state.cells.clear();
        for node in &nodes {
            let height = self.height.max(node.size().height + 14.);
            let width = if state.upright {
                room - 2. * inset
            } else {
                node.size().width + 2. * pad + spare
            };
            state.cells.push(Rectangle {
                x,
                y,
                width,
                height,
            });
            if state.upright {
                y += height + gap;
            } else {
                x += width;
            }
        }
        let size = if state.upright {
            Size::new(room, y - gap + inset)
        } else {
            let tallest = state.cells.iter().map(|c| c.height).fold(0., f32::max);
            for cell in &mut state.cells {
                cell.height = tallest;
            }
            Size::new(x + inset, tallest + 2. * inset)
        };
        let placed = nodes
            .into_iter()
            .zip(&state.cells)
            .map(|(node, cell)| {
                let size = node.size();
                let left = if self.centered && !(state.upright && self.shape == Shape::Track) {
                    (cell.width - size.width) / 2.
                } else {
                    pad
                };
                node.move_to((
                    (cell.x + left).round(),
                    (cell.y + (cell.height - size.height) / 2.).round(),
                ))
            })
            .collect();
        Node::with_children(size, placed)
    }

    fn operate(
        &mut self,
        tree: &mut Tree,
        layout: Layout<'_>,
        _: &Renderer,
        operation: &mut dyn Operation,
    ) {
        if self.pick.is_some() {
            let state = tree.state.downcast_mut::<ChoiceState>();
            operation.focusable(None, layout.bounds(), &mut state.focus);
        }
    }

    fn update(
        &mut self,
        tree: &mut Tree,
        event: &Event,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        renderer: &Renderer,
        clipboard: &mut dyn Clipboard,
        shell: &mut Shell<'_, Message>,
        viewport: &Rectangle,
    ) {
        for ((option, tree), layout) in self
            .options
            .iter_mut()
            .zip(&mut tree.children)
            .zip(layout.children())
        {
            option.as_widget_mut().update(
                tree, event, layout, cursor, renderer, clipboard, shell, viewport,
            );
        }
        let state = tree.state.downcast_mut::<ChoiceState>();
        let origin = layout.position();
        let over = cursor.position().and_then(|p| {
            state.cells.iter().position(|c| {
                Rectangle {
                    x: c.x + origin.x,
                    y: c.y + origin.y,
                    ..*c
                }
                .contains(p)
            })
        });
        match event {
            Event::Mouse(mouse::Event::ButtonPressed(mouse::Button::Left)) => {
                state.focus.0 = false;
                state.down = over;
                if over.is_some() && self.pick.is_some() {
                    shell.capture_event();
                }
                shell.request_redraw();
            }
            Event::Mouse(mouse::Event::ButtonReleased(mouse::Button::Left)) => {
                if let (Some(down), Some(pick)) = (state.down.take(), &self.pick)
                    && over == Some(down)
                {
                    shell.capture_event();
                    if self.selected != Some(down) {
                        shell.publish(pick(down));
                    }
                }
            }
            Event::Keyboard(keyboard::Event::KeyPressed { key, .. })
                if state.focus.0 && !shell.is_event_captured() && !self.options.is_empty() =>
            {
                let step = match key {
                    Key::Named(Named::ArrowRight | Named::ArrowDown) => 1,
                    Key::Named(Named::ArrowLeft | Named::ArrowUp) => -1,
                    _ => 0,
                };
                if step != 0
                    && let Some(pick) = &self.pick
                {
                    let last = self.options.len() as i32 - 1;
                    let next = self
                        .selected
                        .map_or(0, |i| (i as i32 + step).clamp(0, last) as usize);
                    shell.capture_event();
                    if self.selected != Some(next) {
                        shell.publish(pick(next));
                    }
                }
            }
            Event::Window(window::Event::RedrawRequested(now)) => {
                state.now = Some(*now);
                state.hover.resize(self.options.len(), Glide::new(0., 130.));
                let mut moving = false;
                for (i, glide) in state.hover.iter_mut().enumerate() {
                    let hot = self.pick.is_some() && state.over == Some(i);
                    glide.aim(f32::from(hot), *now, self.still);
                    moving |= glide.moving(*now);
                }
                if let Some(selected) = self.selected {
                    let target = selected as f32;
                    // A pill that was hidden appears in place.
                    let still = self.still || (state.shown.to == 0. && state.shown.start.is_none());
                    if target != state.lead.to {
                        (state.lead.ms, state.trail.ms) = if target > state.lead.to {
                            (320., 190.)
                        } else {
                            (190., 320.)
                        };
                    }
                    state.lead.aim(target, *now, still);
                    state.trail.aim(target, *now, still);
                }
                state
                    .shown
                    .aim(f32::from(self.selected.is_some()), *now, self.still);
                state.live.dim_later(self.pick.is_some(), *now, self.still);
                for glide in [
                    &mut state.lead,
                    &mut state.trail,
                    &mut state.shown,
                    &mut state.live,
                ] {
                    moving |= glide.moving(*now);
                }
                if moving {
                    shell.request_redraw();
                }
            }
            _ => {}
        }
        if over != state.over {
            state.over = over;
            shell.request_redraw();
        }
    }

    fn mouse_interaction(
        &self,
        tree: &Tree,
        _: Layout<'_>,
        _: mouse::Cursor,
        _: &Rectangle,
        _: &Renderer,
    ) -> mouse::Interaction {
        let state = tree.state.downcast_ref::<ChoiceState>();
        pointer(self.pick.is_some(), state.over.is_some())
    }

    fn draw(
        &self,
        tree: &Tree,
        renderer: &mut Renderer,
        theme: &Theme,
        _: &renderer::Style,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
    ) {
        let state = tree.state.downcast_ref::<ChoiceState>();
        let (skin, now, b) = (
            self.skin,
            state.now.unwrap_or_else(Instant::now),
            layout.bounds(),
        );
        if state.cells.is_empty() {
            return;
        }
        let dim = 0.65 + 0.35 * state.live.at(now);
        let track = self.shape == Shape::Track;
        if track {
            quad(renderer, b, 12., skin.panel);
        }
        let hover_fill = if track { skin.accent_bg } else { skin.hover };
        for (cell, glide) in state.cells.iter().zip(&state.hover) {
            let cell = *cell + Vector::new(b.x, b.y);
            let strength = glide.at(now) * if track { 0.45 } else { 0.6 };
            quad(renderer, cell, 9., hover_fill.scale_alpha(strength));
        }
        let (near, far) = (
            state.edge(state.lead.at(now), false),
            state.edge(state.trail.at(now), true),
        );
        let first = state.cells[0];
        let pill = if state.upright {
            Rectangle {
                x: b.x + first.x,
                y: b.y + near,
                width: first.width,
                height: far - near,
            }
        } else {
            Rectangle {
                x: b.x + near,
                y: b.y + first.y,
                width: far - near,
                height: first.height,
            }
        };
        let shown = state.shown.at(now);
        quad(renderer, pill, 9., skin.accent_bg.scale_alpha(shown * dim));
        // The bar from the Core mark names the choice without relying on a fill.
        let bar = if state.upright {
            let height = (pill.height * 0.4).max(8.);
            Rectangle {
                x: pill.x + 4.,
                y: pill.center_y() - height / 2.,
                width: 3.,
                height,
            }
        } else {
            let width = (pill.width * 0.22).max(12.);
            Rectangle {
                x: pill.center_x() - width / 2.,
                y: pill.y + pill.height - 5.,
                width,
                height: 2.5,
            }
        };
        quad(renderer, bar, 1.5, skin.accent.scale_alpha(shown * dim));
        if let Some(cell) = self.marked.and_then(|i| state.cells.get(i)) {
            let cell = *cell + Vector::new(b.x, b.y);
            outlined(renderer, cell, 9., Color::TRANSPARENT, skin.accent, 2.);
        }
        for (i, ((option, tree), child)) in self
            .options
            .iter()
            .zip(&tree.children)
            .zip(layout.children())
            .enumerate()
        {
            // Text brightens as the pill passes under it.
            let near = (1. - (state.lead.at(now) - i as f32).abs()).max(0.) * shown;
            let hot = state.hover.get(i).map_or(0., |g| g.at(now));
            let style = renderer::Style {
                text_color: mix(skin.muted, skin.ink, near.max(hot)).scale_alpha(dim.max(OPTION_DIM)),
            };
            option
                .as_widget()
                .draw(tree, renderer, theme, &style, child, cursor, viewport);
        }
        if state.focus.0 {
            ring(renderer, pill, 9., skin);
        }
    }

    fn overlay<'b>(
        &'b mut self,
        tree: &'b mut Tree,
        layout: Layout<'b>,
        renderer: &Renderer,
        viewport: &Rectangle,
        translation: Vector,
    ) -> Option<overlay::Element<'b, Message, Theme, Renderer>> {
        overlay::from_children(
            &mut self.options,
            tree,
            layout,
            renderer,
            viewport,
            translation,
        )
    }
}

impl<'a> From<Choice<'a>> for El<'a> {
    fn from(widget: Choice<'a>) -> Self {
        Element::new(widget)
    }
}

// ---------------------------------------------------------------- Press

#[derive(Clone, Copy, PartialEq)]
pub enum Tone {
    /// A quiet filled button.
    Soft,
    /// The one thing to do next.
    Strong,
    /// No fill until hovered.
    Bare,
    /// A choice with a border that follows its state.
    Tile,
    /// Fills in once there is something to send.
    Send,
}

/// A button that fades in and settles inward when pressed. A trailing glyph leans toward its destination.
pub struct Press<'a> {
    content: El<'a>,
    message: Option<Message>,
    tone: Tone,
    chosen: bool,
    lean: Option<El<'a>>,
    padding: [f32; 2],
    radius: f32,
    width: Length,
    skin: Skin,
    still: bool,
}

impl<'a> Press<'a> {
    pub fn new(
        content: impl Into<El<'a>>,
        message: Option<Message>,
        tone: Tone,
        skin: Skin,
        still: bool,
    ) -> Self {
        Self {
            content: content.into(),
            message,
            tone,
            chosen: false,
            lean: None,
            padding: [8., 14.],
            radius: 11.,
            width: Shrink,
            skin,
            still,
        }
    }

    pub fn chosen(mut self, chosen: bool) -> Self {
        self.chosen = chosen;
        self
    }

    pub fn lean(mut self, glyph: impl Into<El<'a>>) -> Self {
        self.lean = Some(glyph.into());
        self
    }

    pub fn padding(mut self, vertical: f32, horizontal: f32) -> Self {
        self.padding = [vertical, horizontal];
        self
    }

    pub fn radius(mut self, radius: f32) -> Self {
        self.radius = radius;
        self
    }

    pub fn width(mut self, width: impl Into<Length>) -> Self {
        self.width = width.into();
        self
    }
}

impl Widget<Message, Theme, Renderer> for Press<'_> {
    fn size(&self) -> Size<Length> {
        Size::new(self.width, Shrink)
    }

    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<Feel>()
    }

    fn state(&self) -> tree::State {
        tree::State::new(Feel::new(self.chosen, self.message.is_some()))
    }

    fn children(&self) -> Vec<Tree> {
        std::iter::once(&self.content)
            .chain(&self.lean)
            .map(Tree::new)
            .collect()
    }

    fn diff(&self, tree: &mut Tree) {
        let parts: Vec<&El<'_>> = std::iter::once(&self.content).chain(&self.lean).collect();
        tree.diff_children(&parts);
    }

    fn layout(&mut self, tree: &mut Tree, renderer: &Renderer, limits: &layout::Limits) -> Node {
        let [v, h] = self.padding;
        let limits = limits.width(self.width);
        let inner = limits.shrink(Size::new(2. * h, 2. * v)).loose();
        let glyph = self.lean.as_mut().map(|glyph| {
            glyph
                .as_widget_mut()
                .layout(&mut tree.children[1], renderer, &inner)
        });
        let used = glyph.as_ref().map_or(0., |g| g.size().width + 14.);
        let content = self.content.as_widget_mut().layout(
            &mut tree.children[0],
            renderer,
            &inner.shrink(Size::new(used, 0.)),
        );
        let height = content.size().height;
        let size = limits.resolve(
            self.width,
            Shrink,
            Size::new(content.size().width + used + 2. * h, height + 2. * v),
        );
        let mut nodes = vec![content.move_to((h, v))];
        if let Some(glyph) = glyph {
            let g = glyph.size();
            nodes.push(glyph.move_to((size.width - h - g.width, (size.height - g.height) / 2.)));
        }
        Node::with_children(size, nodes)
    }

    fn operate(
        &mut self,
        tree: &mut Tree,
        layout: Layout<'_>,
        _: &Renderer,
        operation: &mut dyn Operation,
    ) {
        if self.message.is_some() {
            let feel = tree.state.downcast_mut::<Feel>();
            operation.focusable(None, layout.bounds(), &mut feel.focus);
        }
    }

    fn update(
        &mut self,
        tree: &mut Tree,
        event: &Event,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        renderer: &Renderer,
        clipboard: &mut dyn Clipboard,
        shell: &mut Shell<'_, Message>,
        viewport: &Rectangle,
    ) {
        for ((part, tree), layout) in std::iter::once(&mut self.content)
            .chain(&mut self.lean)
            .zip(&mut tree.children)
            .zip(layout.children())
        {
            part.as_widget_mut().update(
                tree, event, layout, cursor, renderer, clipboard, shell, viewport,
            );
        }
        let props = (self.chosen, self.message.is_some(), self.still);
        if tree
            .state
            .downcast_mut::<Feel>()
            .update(event, layout.bounds(), cursor, shell, props)
            && let Some(message) = &self.message
        {
            shell.publish(message.clone());
        }
    }

    fn mouse_interaction(
        &self,
        _: &Tree,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        _: &Rectangle,
        _: &Renderer,
    ) -> mouse::Interaction {
        pointer(self.message.is_some(), cursor.is_over(layout.bounds()))
    }

    fn draw(
        &self,
        tree: &Tree,
        renderer: &mut Renderer,
        theme: &Theme,
        _: &renderer::Style,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
    ) {
        let feel = tree.state.downcast_ref::<Feel>();
        let (skin, now) = (self.skin, feel.now());
        let (hover, on) = (feel.hover.at(now), feel.on.at(now));
        let clear = skin.hover.scale_alpha(0.);
        let (rest, lit, ink) = match self.tone {
            Tone::Soft => (skin.hover, skin.accent_bg, skin.ink),
            Tone::Strong => (
                skin.accent,
                mix(skin.accent, skin.base, 0.14),
                skin.accent_ink,
            ),
            Tone::Bare => (clear, skin.hover, mix(skin.muted, skin.ink, hover)),
            Tone::Tile => (skin.surface, skin.hover, skin.ink),
            Tone::Send => {
                let live = feel.live.at(now);
                let fill = mix(skin.hover, skin.accent, live);
                (
                    fill,
                    mix(fill, skin.base, 0.14),
                    mix(skin.muted, skin.accent_ink, live),
                )
            }
        };
        let dim = if matches!(self.tone, Tone::Tile | Tone::Send) {
            1.
        } else {
            0.5 + 0.5 * feel.live.at(now)
        };
        let edge = match self.tone {
            Tone::Tile => mix(skin.line.scale_alpha(0.7), skin.accent, on),
            _ => Color::TRANSPARENT,
        };
        let b = layout.bounds();
        outlined(
            renderer,
            b.shrink(1.6 * feel.press.at(now)),
            self.radius,
            mix(rest, lit, hover).scale_alpha(if self.tone == Tone::Tile { 1. } else { dim }),
            edge,
            if self.tone == Tone::Tile {
                1. + 0.5 * on
            } else {
                0.
            },
        );
        // Disabled labels stay readable. The fill carries most of the change.
        let style = renderer::Style {
            text_color: if self.tone == Tone::Strong {
                mix(skin.muted, ink, feel.live.at(now))
            } else {
                ink.scale_alpha(dim.max(LABEL_DIM))
            },
        };
        let mut parts = layout.children();
        if let Some(child) = parts.next() {
            self.content.as_widget().draw(
                &tree.children[0],
                renderer,
                theme,
                &style,
                child,
                cursor,
                viewport,
            );
        }
        if let (Some(glyph), Some(child)) = (&self.lean, parts.next()) {
            let style = renderer::Style {
                text_color: mix(skin.muted, skin.ink, hover),
            };
            renderer.with_translation(Vector::new(4. * hover, 0.), |renderer| {
                glyph.as_widget().draw(
                    &tree.children[1],
                    renderer,
                    theme,
                    &style,
                    child,
                    cursor,
                    viewport,
                );
            });
        }
        if feel.focus.0 {
            ring(renderer, b, self.radius, skin);
        }
    }
}

impl<'a> From<Press<'a>> for El<'a> {
    fn from(widget: Press<'a>) -> Self {
        Element::new(widget)
    }
}

// ---------------------------------------------------------------- Reveal

/// Lets new content rise into place when its key changes. The first appearance is immediate.
/// How far a control fades when it cannot be used. A test holds what is left to a readable contrast.
pub const OPTION_DIM: f32 = 0.82;
pub const LABEL_DIM: f32 = 0.8;
pub const SWITCH_DIM: f32 = 0.75;

const VEIL: f32 = 0.35;

pub struct Reveal<'a> {
    key: String,
    content: El<'a>,
    rise: f32,
    behind: Color,
    still: bool,
}

struct RevealState {
    key: String,
    fresh: bool,
    now: Option<Instant>,
    shown: Glide,
}

impl<'a> Reveal<'a> {
    pub fn new(
        key: impl Into<String>,
        content: impl Into<El<'a>>,
        rise: f32,
        behind: Color,
        still: bool,
    ) -> Self {
        Self {
            key: key.into(),
            content: content.into(),
            rise,
            behind,
            still,
        }
    }
}

impl Widget<Message, Theme, Renderer> for Reveal<'_> {
    fn size(&self) -> Size<Length> {
        self.content.as_widget().size()
    }

    fn size_hint(&self) -> Size<Length> {
        self.content.as_widget().size_hint()
    }

    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<RevealState>()
    }

    fn state(&self) -> tree::State {
        tree::State::new(RevealState {
            key: self.key.clone(),
            fresh: false,
            now: None,
            shown: Glide::new(1., 260.),
        })
    }

    fn children(&self) -> Vec<Tree> {
        vec![Tree::new(&self.content)]
    }

    fn diff(&self, tree: &mut Tree) {
        let state = tree.state.downcast_mut::<RevealState>();
        if state.key == self.key {
            tree.diff_children(std::slice::from_ref(&self.content));
        } else {
            // New content starts clean, so one section's switches never animate into another's.
            state.key.clone_from(&self.key);
            state.fresh = true;
            tree.children = vec![Tree::new(&self.content)];
        }
    }

    fn layout(&mut self, tree: &mut Tree, renderer: &Renderer, limits: &layout::Limits) -> Node {
        let child = self
            .content
            .as_widget_mut()
            .layout(&mut tree.children[0], renderer, limits);
        Node::with_children(child.size(), vec![child])
    }

    fn operate(
        &mut self,
        tree: &mut Tree,
        layout: Layout<'_>,
        renderer: &Renderer,
        operation: &mut dyn Operation,
    ) {
        if let Some(child) = layout.children().next() {
            self.content
                .as_widget_mut()
                .operate(&mut tree.children[0], child, renderer, operation);
        }
    }

    fn update(
        &mut self,
        tree: &mut Tree,
        event: &Event,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        renderer: &Renderer,
        clipboard: &mut dyn Clipboard,
        shell: &mut Shell<'_, Message>,
        viewport: &Rectangle,
    ) {
        if let Event::Window(window::Event::Unfocused) = event {
            // Finish at once. Nobody may ask for the next frame.
            let state = tree.state.downcast_mut::<RevealState>();
            state.fresh = false;
            state.shown = Glide::new(1., 260.);
            shell.request_redraw();
        }
        if let Event::Window(window::Event::RedrawRequested(now)) = event {
            let state = tree.state.downcast_mut::<RevealState>();
            state.now = Some(*now);
            if std::mem::take(&mut state.fresh) && !self.still {
                state.shown = Glide {
                    from: 0.,
                    start: Some(*now),
                    ..Glide::new(1., 260.)
                };
            }
            if state.shown.moving(*now) {
                shell.request_redraw();
            }
        }
        if let Some(child) = layout.children().next() {
            self.content.as_widget_mut().update(
                &mut tree.children[0],
                event,
                child,
                cursor,
                renderer,
                clipboard,
                shell,
                viewport,
            );
        }
    }

    fn mouse_interaction(
        &self,
        tree: &Tree,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
        renderer: &Renderer,
    ) -> mouse::Interaction {
        layout
            .children()
            .next()
            .map_or(mouse::Interaction::None, |child| {
                self.content.as_widget().mouse_interaction(
                    &tree.children[0],
                    child,
                    cursor,
                    viewport,
                    renderer,
                )
            })
    }

    fn draw(
        &self,
        tree: &Tree,
        renderer: &mut Renderer,
        theme: &Theme,
        style: &renderer::Style,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
    ) {
        let state = tree.state.downcast_ref::<RevealState>();
        let shown = state.shown.at(state.now.unwrap_or_else(Instant::now));
        let Some(child) = layout.children().next() else {
            return;
        };
        let content = self.content.as_widget();
        if shown >= 1. {
            content.draw(
                &tree.children[0],
                renderer,
                theme,
                style,
                child,
                cursor,
                viewport,
            );
            return;
        }
        // Leave room below, where the content starts out.
        let mut area = layout.bounds();
        area.height += self.rise;
        let Some(clip) = area.intersection(viewport) else {
            return;
        };
        // A half covered edge would stay behind when the veil is gone. Steps of four are whole
        // pixels at every common display scale.
        let out = |low: f32, high: f32| ((low / 4.).floor() * 4., (high / 4.).ceil() * 4.);
        let (left, right) = out(clip.x, clip.x + clip.width);
        let (top, bottom) = out(clip.y, clip.y + clip.height);
        let clip = Rectangle {
            x: left,
            y: top,
            width: right - left,
            height: bottom - top,
        };
        renderer.with_layer(clip, |renderer| {
            renderer.with_translation(Vector::new(0., self.rise * (1. - shown)), |renderer| {
                content.draw(
                    &tree.children[0],
                    renderer,
                    theme,
                    style,
                    child,
                    cursor,
                    viewport,
                );
            });
        });
        // There is no group opacity, so a veil of the background colour lifts instead.
        renderer.with_layer(clip, |renderer| {
            // Never so dense that the page cannot be read. Windows may stop drawing a window in the background halfway.
            quad(renderer, clip, 0., self.behind.scale_alpha(VEIL * (1. - shown)));
        });
    }

    fn overlay<'b>(
        &'b mut self,
        tree: &'b mut Tree,
        layout: Layout<'b>,
        renderer: &Renderer,
        viewport: &Rectangle,
        translation: Vector,
    ) -> Option<overlay::Element<'b, Message, Theme, Renderer>> {
        self.content.as_widget_mut().overlay(
            &mut tree.children[0],
            layout.children().next()?,
            renderer,
            viewport,
            translation,
        )
    }
}

impl<'a> From<Reveal<'a>> for El<'a> {
    fn from(widget: Reveal<'a>) -> Self {
        Element::new(widget)
    }
}

// ---------------------------------------------------------------- Fold

/// Opens downward and closes again. Closed content takes no space, focus or clicks.
pub struct Fold<'a> {
    pub open: bool,
    pub content: El<'a>,
    pub still: bool,
}

struct FoldState {
    now: Option<Instant>,
    open: Glide,
}

impl FoldState {
    fn share(&self) -> f32 {
        self.open.at(self.now.unwrap_or_else(Instant::now))
    }
}

impl Widget<Message, Theme, Renderer> for Fold<'_> {
    fn size(&self) -> Size<Length> {
        Size::new(Fill, Shrink)
    }

    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<FoldState>()
    }

    fn state(&self) -> tree::State {
        tree::State::new(FoldState {
            now: None,
            open: Glide::new(f32::from(self.open), 230.),
        })
    }

    fn children(&self) -> Vec<Tree> {
        vec![Tree::new(&self.content)]
    }

    fn diff(&self, tree: &mut Tree) {
        tree.diff_children(std::slice::from_ref(&self.content));
    }

    fn layout(&mut self, tree: &mut Tree, renderer: &Renderer, limits: &layout::Limits) -> Node {
        let child = self
            .content
            .as_widget_mut()
            .layout(&mut tree.children[0], renderer, limits);
        let share = tree.state.downcast_ref::<FoldState>().share();
        let size = Size::new(limits.max().width, child.size().height * share);
        Node::with_children(size, vec![child])
    }

    fn operate(
        &mut self,
        tree: &mut Tree,
        layout: Layout<'_>,
        renderer: &Renderer,
        operation: &mut dyn Operation,
    ) {
        if self.open
            && let Some(child) = layout.children().next()
        {
            self.content
                .as_widget_mut()
                .operate(&mut tree.children[0], child, renderer, operation);
        }
    }

    fn update(
        &mut self,
        tree: &mut Tree,
        event: &Event,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        renderer: &Renderer,
        clipboard: &mut dyn Clipboard,
        shell: &mut Shell<'_, Message>,
        viewport: &Rectangle,
    ) {
        let redraw = if let Event::Window(window::Event::RedrawRequested(now)) = event {
            let state = tree.state.downcast_mut::<FoldState>();
            let before = state.share();
            state.now = Some(*now);
            state.open.aim(f32::from(self.open), *now, self.still);
            if state.open.moving(*now) {
                shell.request_redraw();
            }
            if state.share() != before {
                shell.invalidate_layout();
            }
            true
        } else {
            false
        };
        if (self.open || redraw)
            && let Some(child) = layout.children().next()
        {
            let cursor = if self.open && cursor.is_over(layout.bounds()) {
                cursor
            } else {
                mouse::Cursor::Unavailable
            };
            self.content.as_widget_mut().update(
                &mut tree.children[0],
                event,
                child,
                cursor,
                renderer,
                clipboard,
                shell,
                viewport,
            );
        }
    }

    fn mouse_interaction(
        &self,
        tree: &Tree,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
        renderer: &Renderer,
    ) -> mouse::Interaction {
        match layout.children().next() {
            Some(child) if self.open && cursor.is_over(layout.bounds()) => self
                .content
                .as_widget()
                .mouse_interaction(&tree.children[0], child, cursor, viewport, renderer),
            _ => mouse::Interaction::None,
        }
    }

    fn draw(
        &self,
        tree: &Tree,
        renderer: &mut Renderer,
        theme: &Theme,
        style: &renderer::Style,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
    ) {
        if let (Some(child), Some(clip)) = (
            layout.children().next(),
            layout.bounds().intersection(viewport),
        ) && clip.height >= 1.
        {
            renderer.with_layer(clip, |renderer| {
                self.content.as_widget().draw(
                    &tree.children[0],
                    renderer,
                    theme,
                    style,
                    child,
                    cursor,
                    viewport,
                );
            });
        }
    }

    fn overlay<'b>(
        &'b mut self,
        tree: &'b mut Tree,
        layout: Layout<'b>,
        renderer: &Renderer,
        viewport: &Rectangle,
        translation: Vector,
    ) -> Option<overlay::Element<'b, Message, Theme, Renderer>> {
        if !self.open {
            return None;
        }
        self.content.as_widget_mut().overlay(
            &mut tree.children[0],
            layout.children().next()?,
            renderer,
            viewport,
            translation,
        )
    }
}

impl<'a> From<Fold<'a>> for El<'a> {
    fn from(widget: Fold<'a>) -> Self {
        Element::new(widget)
    }
}

// ---------------------------------------------------------------- Working

/// The Core mark, breathing while something runs.
pub struct Working {
    pub skin: Skin,
    pub still: bool,
}

#[derive(Default)]
struct WorkingState(Option<(Instant, Instant)>);

impl Widget<Message, Theme, Renderer> for Working {
    fn size(&self) -> Size<Length> {
        Size::new(Length::Fixed(23.), Length::Fixed(16.))
    }

    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<WorkingState>()
    }

    fn state(&self) -> tree::State {
        tree::State::new(WorkingState::default())
    }

    fn layout(&mut self, _: &mut Tree, _: &Renderer, _: &layout::Limits) -> Node {
        Node::new(Size::new(23., 16.))
    }

    fn update(
        &mut self,
        tree: &mut Tree,
        event: &Event,
        _: Layout<'_>,
        _: mouse::Cursor,
        _: &Renderer,
        _: &mut dyn Clipboard,
        shell: &mut Shell<'_, Message>,
        _: &Rectangle,
    ) {
        if let Event::Window(window::Event::RedrawRequested(now)) = event
            && !self.still
        {
            let state = tree.state.downcast_mut::<WorkingState>();
            state.0 = Some((state.0.map_or(*now, |(start, _)| start), *now));
            shell.request_redraw();
        }
    }

    fn draw(
        &self,
        tree: &Tree,
        renderer: &mut Renderer,
        _: &Theme,
        _: &renderer::Style,
        layout: Layout<'_>,
        _: mouse::Cursor,
        _: &Rectangle,
    ) {
        let time = tree
            .state
            .downcast_ref::<WorkingState>()
            .0
            .map_or(0., |(start, now)| (now - start).as_secs_f32());
        let b = layout.bounds();
        for (i, rest) in [6., 11., 16., 11., 6.].into_iter().enumerate() {
            let wave = 0.72 + 0.28 * (time * 5.5 - i as f32 * 0.8).sin();
            let height = rest * if self.still { 1. } else { wave };
            quad(
                renderer,
                Rectangle {
                    x: b.x + i as f32 * 5.,
                    y: b.center_y() - height / 2.,
                    width: 3.,
                    height,
                },
                1.5,
                self.skin
                    .accent
                    .scale_alpha([0.62, 0.86, 1., 0.86, 0.62][i]),
            );
        }
    }
}

impl<'a> From<Working> for El<'a> {
    fn from(widget: Working) -> Self {
        Element::new(widget)
    }
}

// ---------------------------------------------------------------- Keep focus in view

/// Scrolls a container just enough to show the focused control inside it.
pub fn show_focused<T: Send + 'static>(target: impl Into<Id>) -> impl Operation<T> {
    struct Find {
        target: Id,
        view: Option<(Rectangle, Vector)>,
        focused: Option<Rectangle>,
    }

    impl<T: Send + 'static> Operation<T> for Find {
        fn traverse(&mut self, operate: &mut dyn FnMut(&mut dyn Operation<T>)) {
            operate(self);
        }

        fn scrollable(
            &mut self,
            id: Option<&Id>,
            bounds: Rectangle,
            _: Rectangle,
            translation: Vector,
            _: &mut dyn Scrollable,
        ) {
            if id == Some(&self.target) {
                self.view = Some((bounds, translation));
            }
        }

        fn focusable(&mut self, _: Option<&Id>, bounds: Rectangle, state: &mut dyn Focusable) {
            // Controls before the scrollable, such as the section list, are always visible.
            if state.is_focused() && self.view.is_some() {
                self.focused = Some(bounds);
            }
        }

        fn finish(&self) -> Outcome<T> {
            let (Some((view, offset)), Some(focused)) = (self.view, self.focused) else {
                return Outcome::None;
            };
            let (top, bottom) = (focused.y - offset.y, focused.y + focused.height - offset.y);
            let margin = 28.;
            let shift = if top < view.y + margin {
                top - view.y - margin
            } else if bottom > view.y + view.height - margin {
                bottom - view.y - view.height + margin
            } else {
                return Outcome::None;
            };
            Outcome::Chain(Box::new(operation::scrollable::scroll_to(
                self.target.clone(),
                operation::scrollable::AbsoluteOffset {
                    x: None,
                    y: Some((offset.y + shift).max(0.)),
                },
            )))
        }
    }

    Find {
        target: target.into(),
        view: None,
        focused: None,
    }
}

/// An outline that brightens while the field inside has the keyboard.
pub struct Halo<'a> {
    pub content: El<'a>,
    pub field: &'static str,
    pub radius: f32,
    pub skin: Skin,
    pub still: bool,
}

struct HaloState {
    now: Option<Instant>,
    lit: Glide,
}

/// Asks one field whether it has the keyboard. Reading it here never lags behind the field.
struct Holds {
    field: Id,
    lit: bool,
}

impl Operation for Holds {
    fn traverse(&mut self, visit: &mut dyn FnMut(&mut dyn Operation)) {
        visit(self);
    }
    fn focusable(&mut self, id: Option<&Id>, _: Rectangle, state: &mut dyn Focusable) {
        self.lit |= id == Some(&self.field) && state.is_focused();
    }
}

impl Widget<Message, Theme, Renderer> for Halo<'_> {
    fn size(&self) -> Size<Length> {
        self.content.as_widget().size()
    }

    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<HaloState>()
    }

    fn state(&self) -> tree::State {
        tree::State::new(HaloState {
            now: None,
            lit: Glide::new(0., 160.),
        })
    }

    fn children(&self) -> Vec<Tree> {
        vec![Tree::new(&self.content)]
    }

    fn diff(&self, tree: &mut Tree) {
        tree.diff_children(std::slice::from_ref(&self.content));
    }

    fn layout(&mut self, tree: &mut Tree, renderer: &Renderer, limits: &layout::Limits) -> Node {
        self.content
            .as_widget_mut()
            .layout(&mut tree.children[0], renderer, limits)
    }

    fn operate(
        &mut self,
        tree: &mut Tree,
        layout: Layout<'_>,
        renderer: &Renderer,
        operation: &mut dyn Operation,
    ) {
        self.content
            .as_widget_mut()
            .operate(&mut tree.children[0], layout, renderer, operation);
    }

    fn update(
        &mut self,
        tree: &mut Tree,
        event: &Event,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        renderer: &Renderer,
        clipboard: &mut dyn Clipboard,
        shell: &mut Shell<'_, Message>,
        viewport: &Rectangle,
    ) {
        self.content.as_widget_mut().update(
            &mut tree.children[0],
            event,
            layout,
            cursor,
            renderer,
            clipboard,
            shell,
            viewport,
        );
        let mut holds = Holds {
            field: Id::new(self.field),
            lit: false,
        };
        self.content
            .as_widget_mut()
            .operate(&mut tree.children[0], layout, renderer, &mut holds);
        let state = tree.state.downcast_mut::<HaloState>();
        let lit = f32::from(holds.lit);
        if let Event::Window(window::Event::RedrawRequested(now)) = event {
            state.now = Some(*now);
            state.lit.aim(lit, *now, self.still);
            if state.lit.moving(*now) {
                shell.request_redraw();
            }
        } else if lit != state.lit.to {
            shell.request_redraw();
        }
    }

    fn mouse_interaction(
        &self,
        tree: &Tree,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
        renderer: &Renderer,
    ) -> mouse::Interaction {
        self.content.as_widget().mouse_interaction(
            &tree.children[0],
            layout,
            cursor,
            viewport,
            renderer,
        )
    }

    fn draw(
        &self,
        tree: &Tree,
        renderer: &mut Renderer,
        theme: &Theme,
        style: &renderer::Style,
        layout: Layout<'_>,
        cursor: mouse::Cursor,
        viewport: &Rectangle,
    ) {
        self.content.as_widget().draw(
            &tree.children[0],
            renderer,
            theme,
            style,
            layout,
            cursor,
            viewport,
        );
        let state = tree.state.downcast_ref::<HaloState>();
        let lit = state.lit.at(state.now.unwrap_or_else(Instant::now));
        outlined(
            renderer,
            layout.bounds(),
            self.radius,
            Color::TRANSPARENT,
            mix(self.skin.edge, self.skin.muted, lit),
            1.,
        );
    }

    fn overlay<'b>(
        &'b mut self,
        tree: &'b mut Tree,
        layout: Layout<'b>,
        renderer: &Renderer,
        viewport: &Rectangle,
        translation: Vector,
    ) -> Option<overlay::Element<'b, Message, Theme, Renderer>> {
        self.content.as_widget_mut().overlay(
            &mut tree.children[0],
            layout,
            renderer,
            viewport,
            translation,
        )
    }
}

impl<'a> From<Halo<'a>> for El<'a> {
    fn from(halo: Halo<'a>) -> Self {
        Element::new(halo)
    }
}
