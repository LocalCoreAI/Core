//! The eyes and hands of Pilot, Core's computer control. This runs as its own small process: `Core.exe --pilot`.
//!
//! It reads one JSON request per line and answers each with one line. It decides nothing by itself. The service asks the
//! model, applies the rules and asks the user. What must hold no matter what the service says is enforced here:
//! Core's own windows are never clicked or typed into, password fields are never filled in, and Esc stops everything.
mod eyes;
mod flash;
mod hands;
mod reader;
mod reflex;
mod shown;
mod watch;

use serde::Deserialize;
use serde_json::{Value, json};
use std::{
    io::{BufRead, Write},
    sync::{Mutex, mpsc},
    time::{Duration, Instant},
};
use windows::Win32::{
    Foundation::{HWND, RECT},
    System::Com::{COINIT_MULTITHREADED, CoInitializeEx},
    UI::HiDpi::{DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2, SetProcessDpiAwarenessContext},
    UI::WindowsAndMessaging::GetForegroundWindow,
};

pub type Failure = String;

#[derive(Debug, Deserialize)]
#[serde(tag = "do", rename_all = "snake_case")]
enum Request {
    /// Processes whose windows are off limits: Core itself.
    Start { own: Vec<u32> },
    Look {
        #[serde(default)]
        picture: bool,
        /// The longest side of the picture.
        #[serde(default = "side")]
        side: u32,
    },
    /// What an action would hit, so that the rules can be applied before it happens.
    Aim(Spot),
    Click {
        #[serde(flatten)]
        spot: Spot,
        #[serde(default)]
        right: bool,
        #[serde(default = "one")]
        count: u32,
        /// Keeps what was there before, so that `Shown` can tell what the click brought up.
        #[serde(default)]
        keep: bool,
    },
    /// What appeared at the place of the last click, and where the same was seen before.
    Shown,
    Drag { from: Spot, to: Spot },
    Scroll {
        #[serde(flatten)]
        spot: Spot,
        #[serde(default)]
        across: i32,
        #[serde(default)]
        down: i32,
    },
    /// `id` is the text box that was clicked for it.
    Type { text: String, #[serde(default)] id: Option<usize>, #[serde(default)] replace: bool, #[serde(default)] soft: bool, #[serde(default)] play: bool },
    Press { keys: Vec<String> },
    /// All that is written in a text box.
    Read(Spot),
    /// Brings something with these words into view, wherever it is on the page.
    Reveal { words: String },
    /// The whole text of the page or document in the window, also what is not on the screen.
    Page,
    /// Puts a slider on a value with the mouse.
    Slide { #[serde(flatten)] spot: Spot, to: f64 },
    Switch { window: isize },
    /// Waits until the picture stands still.
    Settle { most: u64 },
    /// Waits until nothing in the window moves for a while, and tells what lit up until then.
    Watch { most: u64 },
    /// Clicks a place at the moment when its color changes.
    Strike { #[serde(flatten)] spot: Spot, most: u64 },
    /// Clicks a target, and again wherever it is after each click.
    Chase { #[serde(flatten)] spot: Spot, count: u32 },
    /// Things on the page that Windows has no name for, with their exact places.
    Drawn,
    /// The thing right beside a place where nothing is, for a place that was read off a picture.
    Beside(Spot),
    /// Moves the pointer without a click: to a place, or so many thousandths of the window from where it is.
    Move { #[serde(flatten)] spot: Spot, #[serde(default)] across: f64, #[serde(default)] down: f64 },
    Rest,
}

fn side() -> u32 {
    1280
}

fn one() -> u32 {
    1
}

/// A numbered control from the last look, or a place in the last picture as a share of its width and height.
#[derive(Debug, Clone, Copy, Default, Deserialize)]
pub struct Spot {
    pub id: Option<usize>,
    pub x: Option<f64>,
    pub y: Option<f64>,
}

static OUT: Mutex<()> = Mutex::new(());

pub fn say(value: &Value) {
    let _one = OUT.lock();
    let mut out = std::io::stdout().lock();
    let _ = writeln!(out, "{value}").and_then(|_| out.flush());
}

/// Tests run on a desktop that nobody sees. Windows sends no real input there, so messages stand in for it.
pub fn hidden() -> bool {
    std::env::var_os("CORE_PILOT_HIDDEN").is_some()
}

#[derive(Default)]
pub struct Scene {
    pub own: Vec<u32>,
    /// The window that is being worked in.
    pub window: isize,
    pub view: RECT,
    /// What the window looked like last time. It goes when the work is over.
    pub seen: Option<eyes::Picture>,
    pub targets: Vec<reader::Target>,
    /// Where the last click went. A small icon that turns yellow is easy to miss in a whole window.
    pub clicked: Option<(i32, i32)>,
    pub cards: shown::Cards,
}

impl Scene {
    /// Core never controls itself: not the app that started this, and no other copy of it.
    pub fn off_limits(&self, window: HWND) -> bool {
        let (process, name) = reader::process_of(window);
        self.own.contains(&process) || matches!(name.as_str(), "core.exe" | "core-desktop.exe")
    }

    /// The place on the screen that a request means, and the control there if it is known.
    fn place(&self, spot: Spot) -> Result<(i32, i32, Option<&reader::Target>), Failure> {
        if let Some(id) = spot.id {
            let target = id.checked_sub(1).and_then(|i| self.targets.get(i)).ok_or("There is no control with this number now. Look again.")?;
            return Ok((target.x, target.y, Some(target)));
        }
        let (Some(x), Some(y)) = (spot.x, spot.y) else {
            return Err("Name a control or a place.".into());
        };
        let (width, height) = (self.view.right - self.view.left, self.view.bottom - self.view.top);
        if !(0. ..=1.).contains(&x) || !(0. ..=1.).contains(&y) || width < 1 || height < 1 {
            return Err("This place is outside the picture.".into());
        }
        let on = |share: f64, size: i32| ((share * f64::from(size)) as i32).min(size - 1);
        Ok((self.view.left + on(x, width), self.view.top + on(y, height), None))
    }
}

pub fn run() -> ! {
    unsafe {
        let _ = SetProcessDpiAwarenessContext(DPI_AWARENESS_CONTEXT_PER_MONITOR_AWARE_V2);
        let _ = CoInitializeEx(None, COINIT_MULTITHREADED);
    }
    let (send, requests) = mpsc::channel::<(u64, Request)>();
    std::thread::spawn(move || {
        for line in std::io::stdin().lock().lines() {
            let Ok(line) = line else { break };
            let Ok(value) = serde_json::from_str::<Value>(&line) else { continue };
            let id = value["n"].as_u64().unwrap_or(0);
            // Stop does not wait in the queue behind what it is meant to stop.
            if value["do"] == "stop" {
                watch::halt();
                say(&json!({"n": id, "ok": true}));
                continue;
            }
            match serde_json::from_value(value) {
                Ok(request) => {
                    if send.send((id, request)).is_err() {
                        break;
                    }
                }
                Err(error) => say(&json!({"n": id, "error": format!("Unknown request: {error}")})),
            }
        }
        // The service is gone. Nothing may stay pressed.
        watch::halt();
        hands::release();
        std::process::exit(0);
    });
    let mut scene = Scene::default();
    let mut reader = None;
    for (id, request) in requests {
        let started = Instant::now();
        let mut reply = match handle(request, &mut scene, &mut reader) {
            Ok(value) => value,
            Err(error) => json!({"error": error}),
        };
        reply["n"] = id.into();
        reply["ms"] = (started.elapsed().as_millis() as u64).into();
        say(&reply);
    }
    std::process::exit(0)
}

fn handle(request: Request, scene: &mut Scene, reader: &mut Option<reader::Reader>) -> Result<Value, Failure> {
    match request {
        Request::Start { own } => {
            scene.own = own;
            scene.window = 0;
            scene.cards = shown::Cards::default();
            watch::begin();
            eyes::begin();
            Ok(json!({"ok": true}))
        }
        Request::Rest => {
            watch::rest();
            eyes::rest();
            scene.seen = None;
            scene.cards = shown::Cards::default();
            hands::release();
            Ok(json!({"ok": true}))
        }
        Request::Look { picture, side } => {
            if reader.is_none() {
                *reader = Some(reader::Reader::new()?);
            }
            reader::look(reader.as_ref().unwrap(), scene, picture, side.clamp(320, 2048))
        }
        Request::Aim(spot) => {
            let (x, y, _) = scene.place(spot)?;
            // The island lies over the tabs and the address field of a browser. What counts is what is under it.
            if scene.off_limits(reader::root_at(x, y)) {
                hands::clear_way(scene, x, y)?;
            }
            let (_, _, target) = scene.place(spot)?;
            let found = match target {
                Some(target) => target.clone(),
                None => reader.as_ref().ok_or("Look first.")?.at(x, y),
            };
            Ok(json!({"name": found.name, "role": found.role, "password": found.password, "app": reader::app_at(x, y), "x": x, "y": y}))
        }
        Request::Click { spot, right, count, keep } => {
            let (x, y, _) = scene.place(spot)?;
            hands::clear_way(scene, x, y)?;
            // What lit up before belongs to the step before.
            eyes::flashes(scene.view, |r| r.clear());
            if keep {
                scene.cards.before(eyes::picture(HWND(scene.window as _))?.cut(scene.view), (x, y));
            }
            hands::click(x, y, right, count.clamp(1, 3))?;
            eyes::flashes(scene.view, |r| r.clicked(Instant::now()));
            scene.clicked = Some((x, y));
            Ok(json!({"ok": true}))
        }
        Request::Shown => {
            eyes::settle(Duration::from_millis(1300));
            let now = eyes::picture(HWND(scene.window as _))?.cut(scene.view);
            let Some(card) = scene.cards.after(&now) else { return Ok(json!({"changed": false})) };
            // Rounded up, because the way back rounds down.
            let share = |at: i32, from: i32, to: i32| ((i64::from(at - from) * 1000 + i64::from(to - from) - 1) / i64::from((to - from).max(1))) as i32;
            let v = scene.view;
            let like: Vec<_> = card.like.iter().map(|(x, y)| json!([share(*x, v.left, v.right), share(*y, v.top, v.bottom)])).collect();
            let name = reader.as_ref().map(|r| r.words_in(&now, card.area, card.at)).unwrap_or_default();
            Ok(json!({"changed": true, "blank": card.blank, "like": like, "name": name, "jumped": card.jumped.map(|(x, y)| [share(x, v.left, v.right), share(y, v.top, v.bottom)])}))
        }
        Request::Move { spot, across, down } => {
            let v = scene.view;
            let (x, y) = if spot.id.is_some() || spot.x.is_some() {
                let (x, y, _) = scene.place(spot)?;
                (x, y)
            } else {
                let (x, y) = hands::pointer();
                let by = |share: f64, size: i32| (share * f64::from(size)) as i32;
                ((x + by(across, v.right - v.left)).clamp(v.left, v.right - 1), (y + by(down, v.bottom - v.top)).clamp(v.top, v.bottom - 1))
            };
            hands::clear_way(scene, x, y)?;
            hands::point(x, y)?;
            let share = |at: i32, from: i32, to: i32| (i64::from(at - from) * 1000 / i64::from((to - from).max(1))) as i32;
            Ok(json!({"ok": true, "x": share(x, v.left, v.right), "y": share(y, v.top, v.bottom)}))
        }
        Request::Drag { from, to } => {
            let ((ax, ay, _), (bx, by, _)) = (scene.place(from)?, scene.place(to)?);
            hands::clear_way(scene, ax, ay)?;
            hands::clear_way(scene, bx, by)?;
            hands::drag((ax, ay), (bx, by))?;
            Ok(json!({"ok": true}))
        }
        Request::Scroll { spot, across, down } => {
            let (x, y, _) = if spot.id.is_none() && spot.x.is_none() {
                let r = reader::frame_of(HWND(scene.window as _));
                ((r.left + r.right) / 2, (r.top + r.bottom) / 2, None)
            } else {
                scene.place(spot)?
            };
            hands::clear_way(scene, x, y)?;
            hands::scroll(x, y, across.clamp(-20, 20), down.clamp(-20, 20))?;
            Ok(json!({"ok": true}))
        }
        Request::Type { text, id, replace, soft, play } => {
            hands::front(scene)?;
            let reader = reader.as_ref().ok_or("Look first.")?;
            let target = id.and_then(|i| scene.targets.get(i.checked_sub(1)?)).cloned();
            // After a click it takes a moment until the keyboard is there, and longer when a game keeps the PC busy. Letters that come
            // too early are lost, and those are the first ones.
            let (mut ready, mut wrong) = (0, None);
            for turn in 0..if hidden() { 1 } else if play { 6 } else { 30 } {
                let there = reader.keyboard();
                ready = if there.as_ref().is_some_and(|t| reader::writes_into(t, target.as_ref())) { ready + 1 } else { 0 };
                wrong = there;
                if ready == 2 {
                    break;
                }
                // The click itself can get lost too. A second one in a text box does no harm.
                if let Some(t) = target.as_ref().filter(|t| turn == 14 && ready == 0 && t.role == "field") {
                    hands::click(t.x, t.y, false, 1)?;
                }
                watch::pause(40)?;
            }
            if reader.password_focused() {
                return Err("This is a password field. Core never types into those. Ask the user to do it.".into());
            }
            if let Some(there) = wrong.filter(|t| !hidden() && reader::PRESSED.contains(&t.role)) {
                return Err(format!("Nothing was typed. The keyboard is on the {} “{}”, not in a text box. Give the number of the text box as target.", there.role, there.name));
            }
            // A typing game takes every word away as soon as it is written. Reading the box back and writing again would ruin it.
            if play {
                hands::write(scene, &text, 12, false)?;
                return Ok(json!({"ok": true, "checked": false}));
            }
            let all = ["ctrl+a".to_string()];
            if replace && !(hidden() && target.as_ref().is_some_and(|t| reader.empty(t.x, t.y))) {
                hands::press(scene, &all)?;
            }
            // Only a box that surely has the keyboard can be read back and put right.
            let sure = ready == 2;
            let before = if replace { String::new() } else { reader.written() };
            hands::write(scene, &text, 4, soft)?;
            if !sure {
                return Ok(json!({"ok": true, "checked": false}));
            }
            let mut result = reader::arrived(&before, &text, || reader.written())?;
            if let reader::Arrived::Part(_) = result {
                if reader::letters(&before).is_empty() {
                    hands::press(scene, &all)?;
                    hands::write(scene, &text, 18, soft)?;
                    result = reader::arrived("", &text, || reader.written())?;
                }
            }
            match result {
                reader::Arrived::Part(now) => Err(format!("Only a part of the text arrived. The box now says “{now}”. Enter was not pressed. Use type_text with replace.")),
                other => Ok(json!({"ok": true, "checked": matches!(other, reader::Arrived::Whole)})),
            }
        }
        Request::Reveal { words } => {
            hands::front(scene)?;
            let (name, found) = reader.as_ref().ok_or("Look first.")?.reveal(windows::Win32::Foundation::HWND(scene.window as _), &words)?;
            Ok(json!({"name": name, "found": found}))
        }
        Request::Page => {
            let text = reader.as_ref().ok_or("Look first.")?.page(HWND(scene.window as _));
            Ok(json!({"text": text.ok_or("This window does not give its whole text. Scroll and read the screen instead.")?}))
        }
        Request::Read(spot) => {
            let (x, y, _) = scene.place(spot)?;
            Ok(json!({"text": reader.as_ref().ok_or("Look first.")?.text_at(x, y).ok_or("This app does not tell what is in the box.")?}))
        }
        Request::Slide { spot, to } => {
            let (l, t, r, b) = scene.place(spot)?.2.ok_or("Name the slider by its number.")?.area;
            let reader = reader.as_ref().ok_or("Look first.")?;
            let (x, y) = ((l + r) / 2, (t + b) / 2);
            hands::clear_way(scene, x, y)?;
            let (_, low, high) = reader.range_at(x, y).ok_or("This slider does not tell its values. Click a place on it instead.")?;
            let to = to.clamp(low, high);
            let along = |share: f64| if r - l >= b - t { (l + (f64::from(r - l - 1) * share) as i32, y) } else { (x, b - 1 - (f64::from(b - t - 1) * share) as i32) };
            let mut share = (to - low) / (high - low);
            let mut now = low;
            // The ends of a slider are half a knob wide. A second click takes that into account.
            for _ in 0..4 {
                let (px, py) = along(share.clamp(0., 1.));
                hands::click(px, py, false, 1)?;
                watch::pause(140)?;
                now = reader.range_at(x, y).map_or(now, |r| r.0);
                if (now - to).abs() * 100. <= high - low {
                    break;
                }
                share += (to - now) / (high - low);
            }
            Ok(json!({"ok": true, "value": now}))
        }
        Request::Press { keys } => {
            hands::front(scene)?;
            hands::press(scene, &keys)?;
            Ok(json!({"ok": true}))
        }
        Request::Switch { window } => {
            if scene.off_limits(HWND(window as _)) {
                return Err("Core does not control itself.".into());
            }
            scene.window = window;
            hands::front(scene)?;
            Ok(json!({"ok": true}))
        }
        Request::Watch { most } => {
            eyes::stare(scene.view, Duration::from_millis(most.min(30_000)))?;
            Ok(json!({"ok": true, "flashes": reader::lit(scene)}))
        }
        Request::Strike { spot, most } => {
            let (x, y, _) = scene.place(spot)?;
            hands::clear_way(scene, x, y)?;
            // The hand waits there already. A page may show that the mouse is over it, so that comes before the first picture.
            if !hidden() {
                hands::glide(x, y)?;
            }
            watch::pause(120)?;
            let (view, window, end) = (scene.view, HWND(scene.window as _), Instant::now() + Duration::from_millis(most.min(30_000)));
            let seen = reflex::turned((x, y), || Ok(eyes::picture(window)?.cut(view)), || watch::pause(4).map(|_| Instant::now() < end))?;
            if seen.is_none() {
                return Ok(json!({"ok": true, "clicked": false}));
            }
            hands::click(x, y, false, 1)?;
            Ok(json!({"ok": true, "clicked": true}))
        }
        Request::Chase { spot, count } => {
            let (x, y, _) = scene.place(spot)?;
            hands::clear_way(scene, x, y)?;
            let (view, window) = (scene.view, HWND(scene.window as _));
            let (mut at, mut hits) = ((x, y), 0);
            while hits < count.min(200) {
                let was = eyes::picture(window)?.cut(view);
                // Only this window. A message of another program may have come over it.
                if !hidden() && unsafe { GetForegroundWindow() } != window {
                    break;
                }
                hands::click(at.0, at.1, false, 1)?;
                hits += 1;
                let end = Instant::now() + Duration::from_millis(1200);
                let next = loop {
                    watch::pause(20)?;
                    let now = eyes::picture(window)?.cut(view);
                    if let Some(next) = reflex::moved_to(&was, &now, at) {
                        break Some(next);
                    }
                    if Instant::now() > end {
                        break None;
                    }
                };
                let Some(next) = next else {
                    // A click that changed nothing at its place hit nothing.
                    let now = eyes::picture(window)?.cut(view);
                    if hits == 1 && !reflex::changes(&was, &now).iter().any(|r| (r.left - 6..=r.right + 6).contains(&at.0) && (r.top - 6..=r.bottom + 6).contains(&at.1)) {
                        hits = 0;
                    }
                    break;
                };
                at = next;
            }
            Ok(json!({"ok": true, "hits": hits}))
        }
        Request::Beside(spot) => {
            let (x, y, target) = scene.place(spot)?;
            let inside = |t: &reader::Target| (t.area.0..t.area.2).contains(&x) && (t.area.1..t.area.3).contains(&y) && !matches!(t.role, "text" | "");
            if target.is_some() || scene.targets.iter().any(inside) {
                return Ok(json!({}));
            }
            let v = scene.view;
            // Rounded up, because the way back rounds down.
            let share = |at: i32, from: i32, to: i32| ((i64::from(at - from) * 1000 + i64::from(to - from) - 1) / i64::from((to - from).max(1))) as i32;
            let now = eyes::picture(HWND(scene.window as _))?.cut(v);
            Ok(reflex::beside(&now, (x, y)).map_or(json!({}), |(x, y)| json!({"x": share(x, v.left, v.right), "y": share(y, v.top, v.bottom)})))
        }
        Request::Drawn => {
            let v = scene.view;
            let now = eyes::picture(HWND(scene.window as _))?.cut(v);
            let known: Vec<_> = scene.targets.iter().map(|t| (t.x, t.y)).collect();
            let share = |at: i32, from: i32, to: i32| (i64::from(at - from) * 1000 / i64::from((to - from).max(1))) as i32;
            let places: Vec<_> = reflex::drawn(&now, &known).iter().take(6).map(|r| json!([share((r.left + r.right) / 2, v.left, v.right), share((r.top + r.bottom) / 2, v.top, v.bottom)])).collect();
            Ok(json!({"places": places}))
        }
        Request::Settle { most } => {
            let quiet = eyes::settle(Duration::from_millis(most.min(15_000)));
            Ok(json!({"ok": true, "quiet": quiet, "fps": eyes::rate()}))
        }
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn places_in_the_picture_become_places_on_the_screen() {
        // A second screen above the first one has negative coordinates.
        let mut scene = Scene { view: RECT { left: 0, top: -1440, right: 2560, bottom: 0 }, ..Scene::default() };
        let at = |scene: &Scene, x, y| scene.place(Spot { id: None, x: Some(x), y: Some(y) }).map(|p| (p.0, p.1));
        assert_eq!(at(&scene, 0.5, 0.25), Ok((1280, -1080)));
        assert_eq!(at(&scene, 1., 1.), Ok((2559, -1)));
        assert!(at(&scene, 1.2, 0.5).is_err());
        assert!(scene.place(Spot { id: Some(1), ..Spot::default() }).is_err());
        assert!(scene.place(Spot { id: Some(0), ..Spot::default() }).is_err());
        scene.targets.push(reader::Target { x: 7, y: 9, ..Default::default() });
        assert_eq!(scene.place(Spot { id: Some(1), ..Spot::default() }).map(|p| (p.0, p.1)).unwrap(), (7, 9));
    }

    #[test]
    fn requests_from_the_service_are_understood() {
        for line in [
            r#"{"n":1,"do":"start","own":[4]}"#,
            r#"{"n":2,"do":"look","picture":true}"#,
            r#"{"n":3,"do":"click","id":4,"count":2}"#,
            r#"{"n":4,"do":"click","x":0.2,"y":0.4,"right":true}"#,
            r#"{"n":5,"do":"drag","from":{"id":1},"to":{"x":0.1,"y":0.2}}"#,
            r#"{"n":6,"do":"scroll","down":3}"#,
            r#"{"n":7,"do":"press","keys":["ctrl+s"]}"#,
            r#"{"n":8,"do":"aim","id":2}"#,
            r#"{"n":9,"do":"rest"}"#,
            r#"{"n":10,"do":"shown"}"#,
            r#"{"n":15,"do":"beside","x":0.5,"y":0.5}"#,
            r#"{"n":13,"do":"strike","x":0.5,"y":0.5,"most":9000}"#,
            r#"{"n":14,"do":"chase","x":0.5,"y":0.5,"count":30}"#,
            r#"{"n":11,"do":"click","id":4,"keep":true}"#,
            r#"{"n":12,"do":"type","text":"a b","play":true}"#,
        ] {
            serde_json::from_value::<Request>(serde_json::from_str(line).unwrap()).unwrap_or_else(|e| panic!("{line}: {e}"));
        }
        assert!(serde_json::from_str::<Request>(r#"{"do":"format"}"#).is_err());
    }
}
