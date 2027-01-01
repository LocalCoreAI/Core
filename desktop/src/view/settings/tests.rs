use std::time::{Duration, Instant};

use iced::advanced::{
    renderer::{Headless, Style},
    widget::{
        Id, Operation,
        operation::{Focusable, Outcome, focusable},
    },
};
use iced::{
    Animation, Event, Font, Point, Rectangle, Renderer, Size,
    keyboard::{self, Key, key::Named},
    mouse, window,
};
use iced_runtime::user_interface::{Cache, State, UserInterface};

use super::{CoreApp, Effort, Message, SECTIONS, Verification};

/// Drives the real page: real layout, real events and a clock the test controls.
struct Rig {
    app: CoreApp,
    renderer: Renderer,
    cache: Cache,
    size: Size,
    now: Instant,
}

impl Rig {
    async fn new(section: &'static str, width: f32, height: f32) -> Self {
        let (mut app, _) = CoreApp::boot();
        app.checking = false;
        app.entrance = Animation::new(true);
        app.panel_motion = Animation::new(true);
        app.preferences.name = "Alex".into();
        app.preferences.reduce_motion = false;
        app.settings = Some(
            serde_json::from_value(serde_json::json!({
                "model":"Qwen4-35B-A3B","temperature":0.7,"top_p":0.95,"max_tokens":2048,
                "system_prompt":"","reasoning":"default","prompt_policy":"default",
                "context_policy":"keep","tool_permissions":["sandbox_python"],"auto_verify":true
            }))
            .unwrap(),
        );
        app.provider = Some(serde_json::from_value(serde_json::json!({
            "online":true,"engine_context":32768,"context_choices":[16384,32768,65536],
            "models":[{"id":"Qwen4-35B-A3B","context":32768,"capabilities":{
                "top_k":true,"min_p":true,"repetition_penalty":true,"seed":true,"reasoning_budget":true,"reasoning":["default","instant","low","high"]}}]
        })).unwrap());
        app.tool_catalog = serde_json::from_value(serde_json::json!([
            {"name":"calc","display_name":"Calculator","permission":"local_compute","confirmation":false,"unavailable":null},
            {"name":"python","display_name":"Python","permission":"sandbox_python","confirmation":false,"unavailable":null},
            {"name":"web_search","display_name":"Search","permission":"web_search","confirmation":true,"unavailable":null},
            {"name":"specialist","display_name":"Specialist","permission":"specialist","confirmation":false,"unavailable":"No second model is loaded."}
        ])).unwrap();
        app.usage = Some(Ok(vec![crate::domain::UsageWindow {
            days: app.usage_days,
            replies: 3,
            measured: 2,
            input_tokens: Some(1042),
            output_tokens: Some(219),
        }]));
        app.speech.status = serde_json::from_value(
            serde_json::json!({"state":"ready","done":0,"total":515_494_994}),
        )
        .ok();
        app.speech.settings = serde_json::from_value(
            serde_json::json!({"device":"","vocabulary":[],"devices":["Desk microphone"]}),
        )
        .ok();
        app.speech.vocabulary =
            iced::widget::text_editor::Content::with_text("PolyStrata\nQwen = quen, kwen\nROCm");
        app.memories.loaded = true;
        app.memories.rows = serde_json::from_value(serde_json::json!([
            {"id":uuid::Uuid::from_u128(1),"text":"Prefers short answers with the result first","kind":"preference","origin":"user","updated":"2026-12-20T10:00:00Z"},
            {"id":uuid::Uuid::from_u128(2),"text":"Builds a Windows app in Rust, and tests it on an RX 9070 XT with 16 GB","kind":"fact","origin":"model","updated":"2026-12-24T10:00:00Z","chat_title":"Release plan","previous":"Builds a web app","project":"Study"}
        ])).unwrap();
        app.daily = crate::day::last_days(9)
            .into_iter()
            .map(|day| crate::domain::UsageDay { day, input: 5000, output: 700, replies: 2 })
            .collect();
        app.conversations = serde_json::from_value(serde_json::json!([
            {"id":uuid::Uuid::from_u128(1),"title":"Old plan","archived":true,"updated_at":"2026-12-20T10:00:00Z"},
            {"id":uuid::Uuid::from_u128(2),"title":"Router notes, with a title that is far too long for a narrow window","archived":true,"kind":"core","folder":"C:\\work\\api"}
        ])).unwrap();
        app.extras.connectors = serde_json::from_value(serde_json::json!([{"id":"n","name":"Notes","enabled":true,"ask":"changes","where":"npx notes","remote":false,
            "state":"ready","detail":"","tools":["read_note","write_note"]}])).ok();
        app.extras.plugins = serde_json::from_value(serde_json::json!([{"id":"p","name":"Reports","about":"Writes reports","version":"1","enabled":true,
            "skills":[{"name":"report","about":"Writes one","path":"C:\\x"}],"connectors":[]}])).unwrap();
        app.studio.makers = serde_json::from_value(serde_json::json!({"makers":[{"id":"comfy:z","name":"Z-Image in ComfyUI","kind":"image"}],
            "image":"comfy:z","video":"","workflows":["A workflow with a rather long name for a narrow window"]})).ok();
        app.studio.voice = serde_json::from_value(serde_json::json!({"voices":[{"id":"z","name":"Zira - English (United States)"}],"voice":"z","rate":1,"detail":""})).ok();
        app.inspector_open = true;
        app.inspector_settings = true;
        app.settings_section = section;
        (app.width, app.height) = (width, height);
        Self {
            app,
            renderer: <Renderer as Headless>::new(
                Font::with_name("Segoe UI"),
                iced::Pixels(16.),
                Some("tiny-skia"),
            )
            .await
            .unwrap(),
            cache: Cache::default(),
            size: Size::new(width, height),
            now: Instant::now(),
        }
    }

    /// Sends the events and one redraw. Returns the messages, and whether motion continues.
    fn frame(&mut self, events: &[Event], cursor: mouse::Cursor) -> (Vec<Message>, bool) {
        let mut ui = UserInterface::build(
            crate::view::render(&self.app),
            self.size,
            std::mem::take(&mut self.cache),
            &mut self.renderer,
        );
        let mut messages = Vec::new();
        let mut moving = false;
        for batch in [
            events.to_vec(),
            vec![Event::Window(window::Event::RedrawRequested(self.now))],
        ] {
            let (state, _) = ui.update(
                &batch,
                cursor,
                &mut self.renderer,
                &mut iced::advanced::clipboard::Null,
                &mut messages,
            );
            moving = matches!(
                state,
                State::Updated {
                    redraw_request: window::RedrawRequest::NextFrame,
                    ..
                }
            );
        }
        let theme = self.app.theme();
        ui.draw(
            &mut self.renderer,
            &theme,
            &Style {
                text_color: theme.palette().text,
            },
            cursor,
        );
        self.cache = ui.into_cache();
        (messages, moving)
    }

    fn idle(&mut self) -> bool {
        self.frame(&[], mouse::Cursor::Unavailable).1
    }

    fn wait(&mut self, ms: u64) {
        self.now += Duration::from_millis(ms);
    }

    /// Lets every motion finish, then reports whether anything still asks for frames.
    fn settled(&mut self) -> bool {
        for _ in 0..3 {
            self.wait(700);
            self.idle();
        }
        !self.idle()
    }

    fn click(&mut self, at: Point) -> Vec<Message> {
        let button = mouse::Button::Left;
        self.frame(
            &[
                Event::Mouse(mouse::Event::ButtonPressed(button)),
                Event::Mouse(mouse::Event::ButtonReleased(button)),
            ],
            mouse::Cursor::Available(at),
        )
        .0
    }

    fn key(&mut self, named: Named) -> Vec<Message> {
        let event = Event::Keyboard(keyboard::Event::KeyPressed {
            key: Key::Named(named),
            modified_key: Key::Named(named),
            physical_key: keyboard::key::Physical::Unidentified(
                keyboard::key::NativeCode::Unidentified,
            ),
            location: keyboard::Location::Standard,
            modifiers: keyboard::Modifiers::empty(),
            text: None,
            repeat: false,
        });
        self.frame(&[event], mouse::Cursor::Unavailable).0
    }

    fn operate(&mut self, mut operation: Box<dyn Operation>) {
        let mut ui = UserInterface::build(
            crate::view::render(&self.app),
            self.size,
            std::mem::take(&mut self.cache),
            &mut self.renderer,
        );
        loop {
            ui.operate(&self.renderer, operation.as_mut());
            match operation.finish() {
                Outcome::Chain(next) => operation = next,
                _ => break,
            }
        }
        self.cache = ui.into_cache();
    }

    /// Everything Tab can reach, in order, and which one has focus.
    fn stops(&mut self) -> (Vec<Rectangle>, Option<usize>) {
        struct Stops<'a>(&'a mut Vec<Rectangle>, &'a mut Option<usize>);
        impl Operation for Stops<'_> {
            fn traverse(&mut self, visit: &mut dyn FnMut(&mut dyn Operation)) {
                visit(self);
            }
            fn focusable(&mut self, _: Option<&Id>, bounds: Rectangle, state: &mut dyn Focusable) {
                if state.is_focused() {
                    *self.1 = Some(self.0.len());
                }
                self.0.push(bounds);
            }
        }
        let (mut stops, mut focused) = (Vec::new(), None);
        let mut ui = UserInterface::build(
            crate::view::render(&self.app),
            self.size,
            std::mem::take(&mut self.cache),
            &mut self.renderer,
        );
        ui.operate(&self.renderer, &mut Stops(&mut stops, &mut focused));
        self.cache = ui.into_cache();
        (stops, focused)
    }

    fn save(&mut self, name: &str) {
        let Some(folder) = std::env::var_os("CORE_SCREENSHOTS") else {
            return;
        };
        let size = Size::new(self.size.width as u32, self.size.height as u32);
        let base = self.app.theme().palette().background;
        let mut pixels = self.renderer.screenshot(size, 1., base);
        for pixel in pixels.chunks_exact_mut(4) {
            pixel.swap(0, 2);
        }
        let file = format!("{name}-{}-{}.bgra", size.width, size.height);
        std::fs::write(std::path::Path::new(&folder).join(file), pixels).unwrap();
    }
}

#[tokio::test]
async fn controls_stay_inside_and_apart_at_every_size() {
    for (section, ..) in SECTIONS {
        for width in [2560., 1920., 1640., 1240., 940., 780., 520.] {
            let mut rig = Rig::new(section, width, 3200.).await;
            rig.idle();
            let (stops, _) = rig.stops();
            assert!(stops.len() >= 4, "{section} {width}");
            for (i, a) in stops.iter().enumerate() {
                assert!(
                    a.x >= 0. && a.x + a.width <= width,
                    "{section} at {width}: {a:?}"
                );
                for b in &stops[i + 1..] {
                    assert!(
                        a.intersection(b).is_none(),
                        "{section} {width}: {a:?} {b:?}"
                    );
                }
            }
        }
    }
}

#[tokio::test]
async fn settings_fill_a_large_window() {
    for (section, ..) in SECTIONS {
        for (width, height) in [(1920., 1080.), (2560., 1440.)] {
            let mut rig = Rig::new(section, width, height).await;
            rig.app.provider.as_mut().unwrap().context_choices =
                [32, 64, 128, 256, 400, 512, 768, 1024]
                    .map(|k| crate::domain::EngineContext(k * 1024))
                    .to_vec();
            rig.settled();
            let right = rig
                .stops()
                .0
                .iter()
                .map(|b| b.x + b.width)
                .fold(0., f32::max);
            assert!(
                right > width * 0.88,
                "{section} stops at {right} of {width}"
            );
            rig.save(&format!("full-{}", section.split(' ').next().unwrap()));
        }
    }
    assert_eq!(
        crate::domain::EngineContext(400 * 1024).to_string(),
        "400K tokens"
    );
    assert_eq!(
        crate::domain::EngineContext(1024 * 1024).to_string(),
        "1M tokens"
    );
}

#[tokio::test]
async fn a_switch_answers_to_mouse_and_keyboard_then_comes_to_rest() {
    let mut rig = Rig::new("Appearance", 1240., 900.).await;
    rig.idle();
    let (stops, _) = rig.stops();
    let index = stops.iter().position(|b| b.width == 46.).unwrap();
    let sent = rig.click(stops[index].center());
    assert!(matches!(sent[..], [Message::ToggleMotion]), "{sent:?}");
    assert!(rig.settled(), "nothing redraws at rest");

    for _ in 0..=index {
        rig.operate(Box::new(focusable::focus_next()));
    }
    assert_eq!(rig.stops().1, Some(index));
    let sent = rig.key(Named::Space);
    assert!(matches!(sent[..], [Message::ToggleMotion]), "{sent:?}");
    rig.click(Point::new(5., 5.));
    assert_eq!(rig.stops().1, None, "a click puts the focus ring away");

    // GPU rendering is the second switch and shows its new state with motion.
    rig.app.preferences.gpu = !rig.app.preferences.gpu;
    assert!(rig.idle());
    assert!(rig.settled());
}

#[tokio::test]
async fn reduced_motion_settles_at_once() {
    let mut rig = Rig::new("Agents & tools", 1240., 1200.).await;
    rig.app.preferences.reduce_motion = true;
    rig.idle();
    let before = rig.stops().0.len();
    rig.app.settings.as_mut().unwrap().verification = Verification::Off;
    rig.idle();
    assert!(!rig.idle());
    assert!(
        rig.stops().0.len() < before,
        "a closed fold holds no controls"
    );
    rig.app.settings_section = "Privacy";
    rig.idle();
    assert!(!rig.idle());
}

#[tokio::test]
async fn choices_pick_once_and_follow_the_arrows() {
    let mut rig = Rig::new("Models", 1240., 900.).await;
    rig.idle();
    let (stops, _) = rig.stops();
    // One header button, search, sections, then effort.
    let (rail, effort) = (stops[2], stops[3]);
    let sent = rig.click(Point::new(rail.x + 30., rail.y + 20.));
    assert!(
        matches!(sent[..], [Message::Section("Appearance")]),
        "{sent:?}"
    );
    assert!(
        rig.click(Point::new(effort.x + 20., effort.center_y()))
            .is_empty(),
        "the current choice stays quiet"
    );
    let sent = rig.click(Point::new(effort.x + effort.width - 12., effort.center_y()));
    assert!(
        matches!(sent[..], [Message::PickEffort(Effort::High)]),
        "{sent:?}"
    );
    for _ in 0..4 {
        rig.operate(Box::new(focusable::focus_next()));
    }
    let sent = rig.key(Named::ArrowRight);
    assert!(
        matches!(sent[..], [Message::PickEffort(Effort::Instant)]),
        "{sent:?}"
    );
    assert!(
        rig.key(Named::ArrowLeft).is_empty(),
        "stops at the first option"
    );
}

#[tokio::test]
async fn settings_wait_while_core_is_busy() {
    let mut rig = Rig::new("Advanced", 1240., 2400.).await;
    rig.idle();
    let ready = rig.stops().0;
    rig.app.checking = true;
    rig.idle();
    let blocked = rig.stops().0;
    assert!(blocked.len() < ready.len());
    for stop in ready {
        let sent = rig.click(stop.center());
        assert!(
            sent.iter().all(|m| matches!(
                m,
                Message::Section(_) | Message::ToggleInspector
            )),
            "{sent:?}"
        );
    }
}

#[tokio::test]
async fn stepping_a_limit_respects_its_range() {
    let mut rig = Rig::new("Advanced", 1240., 2400.).await;
    rig.app.settings.as_mut().unwrap().agent.calls = 16;
    rig.idle();
    // The tool call stepper has lost its plus button at the maximum.
    let steps = rig
        .stops()
        .0
        .into_iter()
        .filter(|b| b.width == 46. && b.x > 600.)
        .collect::<Vec<_>>();
    let calls = steps[0];
    assert!(
        rig.click(Point::new(calls.x + calls.width + 12., calls.center_y()))
            .is_empty()
    );
    let sent = rig.click(Point::new(calls.x - 12., calls.center_y()));
    assert!(matches!(sent[..], [Message::StepLimit(_, 15)]), "{sent:?}");
}

#[tokio::test]
#[ignore = "writes synthetic frames to CORE_SCREENSHOTS"]
async fn settings_frames() {
    for (section, ..) in SECTIONS {
        let slug = section.split(' ').next().unwrap().to_lowercase();
        for (width, height, light) in [
            (1180., 1080., false),
            (1180., 1080., true),
            (520., 1500., false),
        ] {
            let mut rig = Rig::new(section, width, height).await;
            rig.app.preferences.appearance = light.into();
            rig.idle();
            rig.save(&format!("set-{slug}{}", if light { "-light" } else { "" }));
        }
    }
    let mut rig = Rig::new("Agents & tools", 1180., 1080.).await;
    rig.idle();
    rig.app.settings_section = "Models";
    rig.idle();
    for (i, ms) in [40, 60, 100].into_iter().enumerate() {
        rig.wait(ms);
        rig.idle();
        rig.save(&format!("set-move-{i}"));
    }
}

fn typed(c: &str) -> Event {
    Event::Keyboard(keyboard::Event::KeyPressed {
        key: Key::Character(c.into()),
        modified_key: Key::Character(c.into()),
        physical_key: keyboard::key::Physical::Unidentified(
            keyboard::key::NativeCode::Unidentified,
        ),
        location: keyboard::Location::Standard,
        modifiers: keyboard::Modifiers::empty(),
        text: Some(c.into()),
        repeat: false,
    })
}

#[tokio::test]
async fn message_box_takes_typing_and_stays_in_the_window() {
    for (width, height) in [
        (520., 500.),
        (520., 640.),
        (790., 690.),
        (1100., 760.),
        (1500., 900.),
    ] {
        let mut rig = Rig::new("General", width, height).await;
        rig.app.inspector_open = false;
        rig.app.inspector_settings = false;
        rig.app.panel_motion = Animation::new(false);
        rig.app.sidebar_override = Some(false);
        rig.app.sidebar_motion = Animation::new(false);
        rig.settled();
        rig.operate(Box::new(focusable::focus::<()>(Id::new(
            crate::app::COMPOSER,
        ))));
        let messages = rig.frame(&[typed("a")], mouse::Cursor::Unavailable).0;
        assert!(
            messages.iter().any(|m| matches!(m, Message::Compose(_))),
            "typing reaches the box at {width}x{height}"
        );
        let (stops, focused) = rig.stops();
        let empty = stops[focused.unwrap()];

        // The edge around the text belongs to the box as well.
        let gap = Point::new(empty.center_x(), empty.y - 6.);
        let messages = rig.click(gap);
        assert!(
            messages.iter().any(|m| matches!(m, Message::FocusComposer)),
            "empty space starts typing at {width}x{height}: {messages:?}"
        );

        rig.app.composer =
            iced::widget::text_editor::Content::with_text(&"A line of the draft\n".repeat(60));
        rig.settled();
        rig.operate(Box::new(focusable::focus::<()>(Id::new(
            crate::app::COMPOSER,
        ))));
        let (stops, focused) = rig.stops();
        let full = stops[focused.unwrap()];
        assert!(full.height > empty.height, "the box grows");
        assert!(
            full.y >= 40. && full.y + full.height + 48. <= height,
            "a long draft fits {width}x{height}: {full:?}"
        );
    }
}
