//! The Core mark, which can be played with, and the ring that shows how full the context is.
use super::controls::{quad, mix};
use super::Skin;
use crate::app::Message;
use iced::advanced::{
    Clipboard, Layout, Shell, Widget,
    layout::{self, Node},
    renderer,
    widget::tree::{self, Tree},
};
use iced::{Color, Element, Event, Length, Point, Rectangle, Renderer, Size, Theme, mouse, time::Instant, window};
use std::time::Duration;

type El<'a> = Element<'a, Message>;

const REST: [f32; 5] = [10., 21., 30., 18., 11.];
const TINT: [f32; 5] = [0.62, 0.86, 1., 0.86, 0.62];
const MARK: Size = Size::new(230., 118.);
const SCALE: f32 = 1.85;
const STEP: f32 = 7. * SCALE;
/// How long the mark rests between two small waves of its own.
const PAUSE: f32 = 9.;

/// Five bars on springs. They lean towards the mouse, can be pulled and let go, and answer a click.
pub struct Mark {
    pub skin: Skin,
    pub still: bool,
    /// How far the page has come in, from 0 to 1.
    pub progress: f32,
}

struct Play {
    height: [f32; 5],
    speed: [f32; 5],
    /// Sideways offset, for the shake.
    shift: f32,
    now: Option<Instant>,
    /// Seconds of play so far. It only runs while something moves.
    clock: f32,
    over: Option<Point>,
    held: Option<usize>,
    grabbed: Option<Point>,
    pulled: bool,
    trick: Option<(Trick, f32)>,
    clicks: u32,
    last_click: Option<Instant>,
    next: Option<Instant>,
}

#[derive(Clone, Copy, PartialEq, Debug)]
enum Trick {
    Wave,
    Jump,
    Flip,
    Shake,
    Party,
}

impl Trick {
    fn length(self) -> f32 {
        match self {
            Self::Wave => 1.1,
            Self::Jump => 0.55,
            Self::Flip => 0.9,
            Self::Shake => 0.6,
            Self::Party => 4.,
        }
    }
}

impl Default for Play {
    fn default() -> Self {
        Self {
            height: REST,
            speed: [0.; 5],
            shift: 0.,
            now: None,
            clock: 0.,
            over: None,
            held: None,
            grabbed: None,
            pulled: false,
            trick: None,
            clicks: 0,
            last_click: None,
            next: None,
        }
    }
}

impl Play {
    /// Where each bar wants to be.
    fn wants(&self) -> [f32; 5] {
        let mut goal = REST;
        if let Some(at) = self.over {
            for (i, goal) in goal.iter_mut().enumerate() {
                let away = (at.x - (MARK.width / 2. + (i as f32 - 2.) * STEP)) / (STEP * 1.5);
                let near = (-away * away).exp();
                let lift = 1. - (at.y / MARK.height).clamp(0., 1.);
                *goal += near * (6. + 22. * lift);
            }
        }
        if let Some((trick, start)) = self.trick {
            let t = self.clock - start;
            for (i, goal) in goal.iter_mut().enumerate() {
                let i = i as f32;
                match trick {
                    Trick::Wave => *goal += 15. * (-((t - 0.16 - i * 0.13) / 0.12).powi(2)).exp(),
                    Trick::Jump => *goal += if t < 0.2 { 20. } else { 0. },
                    Trick::Flip => *goal = 36. - *goal,
                    Trick::Shake => {}
                    Trick::Party => *goal = 21. + 13. * (t * 9.5 + i * 1.7).sin() * (t * 4.1 + i * 2.9).cos() + 5. * (t * 15. + i).sin(),
                }
            }
        }
        if let (Some(bar), Some(at)) = (self.held.filter(|_| self.pulled), self.over) {
            let pulled = ((MARK.height / 2. - at.y).abs() * 2. / SCALE).clamp(4., 58.);
            for (i, goal) in goal.iter_mut().enumerate() {
                let away = (i as f32 - bar as f32).abs();
                *goal += (pulled - *goal) * [1., 0.45, 0.18, 0.06, 0.][away as usize];
            }
        }
        goal
    }

    /// Moves the springs on. Returns whether anything still moves.
    fn step(&mut self, seconds: f32) -> bool {
        let mut left = seconds.min(0.1);
        while left > 0. {
            let dt = left.min(0.008);
            left -= dt;
            self.clock += dt;
            if self.trick.is_some_and(|(trick, start)| self.clock - start > trick.length()) {
                self.trick = None;
            }
            let goal = self.wants();
            for i in 0..5 {
                self.speed[i] += ((goal[i] - self.height[i]) * 330. - self.speed[i] * 15.) * dt;
                self.height[i] += self.speed[i] * dt;
            }
        }
        self.shift = match self.trick {
            Some((Trick::Shake, start)) => {
                let t = self.clock - start;
                7. * (t * 46.).sin() * (1. - t / Trick::Shake.length())
            }
            _ => 0.,
        };
        let goal = self.wants();
        let moving = self.trick.is_some()
            || (0..5).any(|i| (goal[i] - self.height[i]).abs() > 0.05 || self.speed[i].abs() > 0.4);
        if !moving {
            self.height = goal;
            self.speed = [0.; 5];
        }
        moving
    }

    fn click(&mut self, bar: usize, now: Instant) {
        let quick = self.last_click.is_some_and(|last| now.saturating_duration_since(last) < Duration::from_millis(600));
        self.clicks = if quick { self.clicks + 1 } else { 1 };
        self.last_click = Some(now);
        // The bar that was hit jumps, and its neighbours follow.
        for i in 0..5 {
            self.speed[i] += 420. / (1. + (i as f32 - bar as f32).abs() * 1.6);
        }
        let trick = match self.clicks {
            5.. => {
                self.clicks = 0;
                Trick::Party
            }
            _ => [Trick::Wave, Trick::Flip, Trick::Shake, Trick::Jump, Trick::Wave][bar],
        };
        self.trick = Some((trick, self.clock));
    }
}

fn bar_at(at: Point) -> usize {
    ((at.x - MARK.width / 2.) / STEP + 2.).round().clamp(0., 4.) as usize
}

impl Widget<Message, Theme, Renderer> for Mark {
    fn size(&self) -> Size<Length> {
        Size::new(MARK.width.into(), MARK.height.into())
    }
    fn tag(&self) -> tree::Tag {
        tree::Tag::of::<Play>()
    }
    fn state(&self) -> tree::State {
        tree::State::new(Play::default())
    }
    fn layout(&mut self, _: &mut Tree, _: &Renderer, _: &layout::Limits) -> Node {
        Node::new(MARK)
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
        if self.still {
            return;
        }
        let play = tree.state.downcast_mut::<Play>();
        let bounds = layout.bounds();
        match event {
            Event::Mouse(mouse::Event::CursorMoved { .. } | mouse::Event::CursorLeft) => {
                let at = if play.held.is_some() { cursor.position() } else { cursor.position_over(bounds) }
                    .map(|p| Point::new(p.x - bounds.x, p.y - bounds.y));
                if at != play.over {
                    play.over = at;
                    play.pulled |= play.grabbed.zip(at).is_some_and(|(a, b)| a.distance(b) > 5.);
                    shell.request_redraw();
                }
            }
            Event::Mouse(mouse::Event::ButtonPressed(mouse::Button::Left)) => {
                if let Some(p) = cursor.position_in(bounds) {
                    play.over = Some(p);
                    play.grabbed = Some(p);
                    play.held = Some(bar_at(p));
                    play.pulled = false;
                    shell.capture_event();
                }
            }
            Event::Mouse(mouse::Event::ButtonReleased(mouse::Button::Left)) => {
                if let Some(bar) = play.held.take() {
                    if !play.pulled {
                        play.click(bar, Instant::now());
                    }
                    play.pulled = false;
                    play.grabbed = None;
                    play.over = cursor.position_in(bounds);
                    shell.request_redraw();
                }
            }
            Event::Window(window::Event::RedrawRequested(now)) => {
                let passed = play.now.map_or(0., |last| now.saturating_duration_since(last).as_secs_f32());
                if play.next.is_some_and(|due| *now >= due) {
                    play.next = None;
                    if play.over.is_none() && play.trick.is_none() {
                        play.trick = Some((Trick::Wave, play.clock));
                    }
                }
                // After a rest the clock starts again, so a long pause is not one big step.
                if play.step(if passed > 0.25 { 0.016 } else { passed.max(0.001) }) {
                    play.now = Some(*now);
                    shell.request_redraw();
                } else {
                    play.now = None;
                    let due = *play.next.get_or_insert(*now + Duration::from_secs_f32(PAUSE));
                    shell.request_redraw_at(due);
                }
            }
            _ => {}
        }
    }

    fn mouse_interaction(&self, tree: &Tree, layout: Layout<'_>, cursor: mouse::Cursor, _: &Rectangle, _: &Renderer) -> mouse::Interaction {
        if self.still {
            mouse::Interaction::None
        } else if tree.state.downcast_ref::<Play>().held.is_some() {
            mouse::Interaction::Grabbing
        } else if cursor.is_over(layout.bounds()) {
            mouse::Interaction::Grab
        } else {
            mouse::Interaction::None
        }
    }

    fn draw(&self, tree: &Tree, renderer: &mut Renderer, _: &Theme, _: &renderer::Style, layout: Layout<'_>, _: mouse::Cursor, _: &Rectangle) {
        let play = tree.state.downcast_ref::<Play>();
        let b = layout.bounds();
        for i in 0..5 {
            let reveal = (self.progress * 1.6 - i as f32 * 0.15).clamp(0., 1.);
            let full = if self.still { REST[i] } else { play.height[i] };
            let height = (5. + (full - 5.) * (1. - (1. - reveal).powi(3))).clamp(4., 60.) * SCALE;
            let width = 4. * SCALE;
            let lift = ((full - REST[i]).abs() / 14.).clamp(0., 1.);
            quad(
                renderer,
                Rectangle {
                    x: b.center_x() + (i as f32 - 2.) * STEP - width / 2. + play.shift,
                    y: b.center_y() - height / 2.,
                    width,
                    height,
                },
                width / 2.,
                self.skin.accent.scale_alpha(TINT[i] + (1. - TINT[i]) * lift),
            );
        }
    }
}

impl<'a> From<Mark> for El<'a> {
    fn from(widget: Mark) -> Self {
        Element::new(widget)
    }
}

/// How full the context is, as a ring that closes. It turns red before it is full.
pub struct Ring {
    pub skin: Skin,
    pub filled: f32,
}

const RING: f32 = 18.;
const BEADS: usize = 40;

/// Red starts where the next long message may no longer fit.
pub fn tight(filled: f32) -> bool {
    filled >= 0.85
}

pub fn ring_color(filled: f32, skin: Skin) -> Color {
    if tight(filled) { skin.bad } else { mix(skin.muted, skin.accent, filled) }
}

impl Widget<Message, Theme, Renderer> for Ring {
    fn size(&self) -> Size<Length> {
        Size::new(RING.into(), RING.into())
    }
    fn layout(&mut self, _: &mut Tree, _: &Renderer, _: &layout::Limits) -> Node {
        Node::new(Size::new(RING, RING))
    }
    fn draw(&self, _: &Tree, renderer: &mut Renderer, _: &Theme, _: &renderer::Style, layout: Layout<'_>, _: mouse::Cursor, _: &Rectangle) {
        let b = layout.bounds();
        let size = 2.6;
        let radius = (RING - size) / 2.;
        let full = if self.filled > 0. { (self.filled * BEADS as f32).ceil().clamp(1., BEADS as f32) as usize } else { 0 };
        // The empty part first, so the filled part lies on top where they meet.
        for part in [full..BEADS, 0..full] {
            for i in part {
                let turn = i as f32 / BEADS as f32 * std::f32::consts::TAU;
                quad(
                    renderer,
                    Rectangle {
                        x: b.center_x() + radius * turn.sin() - size / 2.,
                        y: b.center_y() - radius * turn.cos() - size / 2.,
                        width: size,
                        height: size,
                    },
                    size / 2.,
                    if i < full { ring_color(self.filled, self.skin) } else { self.skin.line },
                );
            }
        }
    }
}

impl<'a> From<Ring> for El<'a> {
    fn from(widget: Ring) -> Self {
        Element::new(widget)
    }
}

#[test]
fn the_mark_always_comes_to_rest() {
    for bar in 0..5 {
        let mut play = Play::default();
        play.click(bar, Instant::now());
        assert!(play.step(0.016));
        let mut seconds = 0.;
        while play.step(0.016) {
            seconds += 0.016;
            assert!(play.height.iter().all(|h| h.is_finite() && *h < 200.));
            assert!(seconds < 12., "bar {bar} never rests");
        }
        assert_eq!(play.height, REST);
    }
    // Five quick clicks start the long one.
    let (mut play, now) = (Play::default(), Instant::now());
    (0..5).for_each(|_| play.click(2, now));
    assert_eq!(play.trick.unwrap().0, Trick::Party);
}
