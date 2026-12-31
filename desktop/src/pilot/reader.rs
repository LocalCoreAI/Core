//! Reads a window: its real buttons and fields through Windows, and the words on it through Windows text recognition.
use super::{Failure, Scene, eyes, watch};
use serde_json::{Value, json};
use windows::{
    Graphics::Imaging::{BitmapPixelFormat, SoftwareBitmap},
    Media::Ocr::OcrEngine,
    Storage::Streams::DataWriter,
    Win32::{
        Foundation::{BOOL, CloseHandle, HWND, LPARAM, POINT, RECT},
        Graphics::Dwm::{DWMWA_CLOAKED, DWMWA_EXTENDED_FRAME_BOUNDS, DwmGetWindowAttribute},
        System::{
            Com::{CLSCTX_INPROC_SERVER, CoCreateInstance},
            Threading::{OpenProcess, PROCESS_NAME_WIN32, PROCESS_QUERY_LIMITED_INFORMATION, QueryFullProcessImageNameW},
        },
        UI::{Accessibility::*, WindowsAndMessaging::*},
    },
    core::{PWSTR, VARIANT},
};

/// More than this is a long page. The model asks for the rest by scrolling.
const CONTROLS: usize = 170;
const LINES: usize = 80;

#[derive(Debug, Clone, Default)]
pub struct Target {
    pub x: i32,
    pub y: i32,
    pub area: (i32, i32, i32, i32),
    pub name: String,
    pub role: &'static str,
    pub value: String,
    pub state: String,
    pub password: bool,
    pub focused: bool,
}

pub struct Reader {
    ui: IUIAutomation2,
    wanted: IUIAutomationCacheRequest,
    visible: IUIAutomationCondition,
    words: Option<OcrEngine>,
}

/// Whether a kind of control can be used, and what to call it.
fn role(kind: UIA_CONTROLTYPE_ID) -> (bool, &'static str) {
    match kind.0 {
        50000 => (true, "button"),
        50001 => (true, "calendar"),
        50002 => (true, "checkbox"),
        50003 => (true, "dropdown"),
        50004 => (true, "field"),
        50005 => (true, "link"),
        50007 => (true, "item"),
        50011 => (true, "menu"),
        50013 => (true, "radio"),
        50015 => (true, "slider"),
        50016 => (true, "number"),
        50019 => (true, "tab"),
        50020 => (false, "text"),
        50024 => (true, "tree item"),
        50029 => (true, "row"),
        50030 => (false, "document"),
        50031 => (true, "button"),
        50035 => (true, "column"),
        _ => (false, ""),
    }
}

impl Reader {
    pub fn new() -> Result<Self, Failure> {
        let make = || unsafe {
            let ui: IUIAutomation2 = CoCreateInstance(&CUIAutomation8, None, CLSCTX_INPROC_SERVER)?;
            // One window that hangs must not hang Pilot.
            ui.SetConnectionTimeout(2000)?;
            ui.SetTransactionTimeout(2500)?;
            let wanted = ui.CreateCacheRequest()?;
            for property in [
                UIA_NamePropertyId,
                UIA_ControlTypePropertyId,
                UIA_BoundingRectanglePropertyId,
                UIA_IsEnabledPropertyId,
                UIA_HasKeyboardFocusPropertyId,
                UIA_IsKeyboardFocusablePropertyId,
                UIA_IsPasswordPropertyId,
                UIA_ValueValuePropertyId,
                UIA_ToggleToggleStatePropertyId,
                UIA_SelectionItemIsSelectedPropertyId,
                UIA_ExpandCollapseExpandCollapseStatePropertyId,
            ] {
                wanted.AddProperty(property)?;
            }
            let on_screen = ui.CreatePropertyCondition(UIA_IsOffscreenPropertyId, &VARIANT::from(false))?;
            let visible = ui.CreateAndCondition(&on_screen, &ui.ControlViewCondition()?)?;
            windows::core::Result::Ok(Self { ui, wanted, visible, words: OcrEngine::TryCreateFromUserProfileLanguages().ok() })
        };
        make().map_err(|e| format!("Windows does not let Core read other windows ({}).", e.code()))
    }

    fn describe(element: &IUIAutomationElement) -> windows::core::Result<(Target, bool, i32)> {
        unsafe {
            let kind = element.CachedControlType()?;
            let r = element.CachedBoundingRectangle()?;
            let (mut usable, mut name_of) = role(kind);
            if !usable && name_of.is_empty() && element.CachedIsKeyboardFocusable()?.as_bool() {
                (usable, name_of) = (true, "area");
            }
            let password = element.CachedIsPassword()?.as_bool();
            let property = |id| element.GetCachedPropertyValue(id).ok();
            let number = |id| property(id).and_then(|v| i32::try_from(&v).ok());
            let mut state = Vec::new();
            if !element.CachedIsEnabled()?.as_bool() {
                state.push("disabled");
            }
            if number(UIA_ToggleToggleStatePropertyId) == Some(1) {
                state.push("on");
            } else if name_of == "checkbox" || number(UIA_ToggleToggleStatePropertyId) == Some(0) {
                // "Mute" alone does not say whether it is on. Things that cannot be switched have a third value here.
                state.push("off");
            }
            if property(UIA_SelectionItemIsSelectedPropertyId).and_then(|v| bool::try_from(&v).ok()) == Some(true) {
                state.push("selected");
            }
            if number(UIA_ExpandCollapseExpandCollapseStatePropertyId) == Some(1) {
                state.push("open");
            }
            let value = if password { String::new() } else { property(UIA_ValueValuePropertyId).map(|v| v.to_string()).unwrap_or_default() };
            Ok((
                Target {
                    x: (r.left + r.right) / 2,
                    y: (r.top + r.bottom) / 2,
                    area: (r.left, r.top, r.right, r.bottom),
                    name: clean(&element.CachedName().map(|n| n.to_string()).unwrap_or_default(), 90),
                    role: name_of,
                    // Of the text that is being worked on, more is shown.
                    value: clean(&value, if name_of == "field" && kind.0 == 50004 { 600 } else { 160 }),
                    state: state.join(", "),
                    password,
                    focused: element.CachedHasKeyboardFocus()?.as_bool(),
                },
                usable,
                kind.0,
            ))
        }
    }

    /// The controls of a window that lie inside `view`, and its plain text.
    fn controls(&self, window: HWND, view: RECT) -> (Vec<Target>, Vec<Target>) {
        let (mut usable, mut text) = (Vec::new(), Vec::new());
        // A search from the frame of a browser ends before the page. The page answers only when its own window is asked. This holds for
        // every app made with Chromium, such as Discord.
        let mut elements = Vec::new();
        for part in [window].into_iter().chain(pages(window)) {
            let found = unsafe {
                self.ui
                    .ElementFromHandle(part)
                    .and_then(|root| root.FindAllBuildCache(TreeScope_Descendants, &self.visible, &self.wanted))
            };
            let Ok(found) = found else { continue };
            elements.extend((0..unsafe { found.Length() }.unwrap_or(0).min(4000)).filter_map(|i| unsafe { found.GetElement(i) }.ok()));
        }
        for element in elements {
            let Ok((mut target, use_it, kind)) = Self::describe(&element) else { continue };
            let (left, top, right, bottom) = target.area;
            // The part that can be seen is the part that can be clicked.
            let (l, t, r, b) = (left.max(view.left), top.max(view.top), right.min(view.right), bottom.min(view.bottom));
            if r - l < 3 || b - t < 3 {
                continue;
            }
            (target.x, target.y) = ((l + r) / 2, (t + b) / 2);
            if use_it {
                usable.push(target);
            } else if kind == 50006 && target.name.is_empty() && r - l <= 72 && b - t <= 72 {
                target.role = "icon";
                usable.push(target);
            } else if kind == 50020 && !target.name.is_empty() {
                text.push(target);
            } else if kind == 50030 && !target.value.is_empty() && usable.is_empty() {
                target.role = "field";
                usable.push(target);
            }
        }
        (usable, text)
    }

    /// Words with their places, from the picture alone.
    fn lines(&self, picture: &eyes::Picture) -> Vec<Target> {
        let read = || -> windows::core::Result<Vec<Target>> {
            let engine = self.words.as_ref().ok_or_else(windows::core::Error::empty)?;
            let writer = DataWriter::new()?;
            writer.WriteBytes(&picture.pixels)?;
            let bitmap = SoftwareBitmap::CreateCopyFromBuffer(&writer.DetachBuffer()?, BitmapPixelFormat::Bgra8, picture.width as i32, picture.height as i32)?;
            let mut found = Vec::new();
            for line in engine.RecognizeAsync(&bitmap)?.get()?.Lines()? {
                let (mut l, mut t, mut r, mut b) = (f32::MAX, f32::MAX, 0f32, 0f32);
                for word in line.Words()? {
                    let at = word.BoundingRect()?;
                    (l, t) = (l.min(at.X), t.min(at.Y));
                    (r, b) = (r.max(at.X + at.Width), b.max(at.Y + at.Height));
                }
                let (left, top) = (picture.area.left + l as i32, picture.area.top + t as i32);
                let (right, bottom) = (picture.area.left + r as i32, picture.area.top + b as i32);
                found.push(Target {
                    x: (left + right) / 2,
                    y: (top + bottom) / 2,
                    area: (left, top, right, bottom),
                    name: clean(&line.Text()?.to_string(), 120),
                    role: "text",
                    ..Target::default()
                });
            }
            Ok(found)
        };
        if picture.width < 40 || picture.height < 20 { vec![] } else { read().unwrap_or_default() }
    }

    /// What stands on a small part of the window.
    pub fn words_in(&self, whole: &eyes::Picture, area: RECT, (x, y): (i32, i32)) -> String {
        let there = self.at(x, y);
        // The page itself is no name of a card.
        let fits = there.area.2 - there.area.0 <= (area.right - area.left) * 2 && there.area.3 - there.area.1 <= (area.bottom - area.top) * 2;
        if fits && !there.name.is_empty() {
            return there.name;
        }
        self.lines(&whole.cut(area)).into_iter().map(|t| t.name).collect::<Vec<_>>().join(" ")
    }

    pub fn at(&self, x: i32, y: i32) -> Target {
        unsafe { self.ui.ElementFromPointBuildCache(POINT { x, y }, &self.wanted) }
            .and_then(|e| Self::describe(&e))
            .map(|(target, ..)| target)
            .unwrap_or_default()
    }

    /// The control that has the keyboard.
    pub fn keyboard(&self) -> Option<Target> {
        // Windows would answer for the desktop of the user, after two seconds.
        if super::hidden() {
            return None;
        }
        unsafe { self.ui.GetFocusedElementBuildCache(&self.wanted) }.ok().and_then(|e| Self::describe(&e).ok()).map(|(target, ..)| target)
    }

    /// The text box at a place. What lies there may be a line of text inside it.
    fn box_at(&self, x: i32, y: i32) -> Option<IUIAutomationElement> {
        unsafe {
            let walk = self.ui.ControlViewWalker().ok()?;
            let mut element = self.ui.ElementFromPoint(POINT { x, y }).ok()?;
            for _ in 0..5 {
                if matches!(element.CurrentControlType().ok()?.0, 50003 | 50004 | 50030) {
                    return (!element.CurrentIsPassword().ok()?.as_bool()).then_some(element);
                }
                element = walk.GetParentElement(&element).ok()?;
            }
            None
        }
    }

    /// Scrolls to the thing with these words. Gives its name and how many there are.
    pub fn reveal(&self, window: HWND, words: &str) -> Result<(String, usize), Failure> {
        let wanted = words.trim().to_lowercase();
        if wanted.is_empty() {
            return Err("Say the words to scroll to.".into());
        }
        let mut best: Option<(usize, IUIAutomationElement, String)> = None;
        let mut names = std::collections::HashSet::new();
        for part in [window].into_iter().chain(pages(window)) {
            let found = unsafe {
                let flags = PropertyConditionFlags(PropertyConditionFlags_IgnoreCase.0 | PropertyConditionFlags_MatchSubstring.0);
                self.ui
                    .CreatePropertyConditionEx(UIA_NamePropertyId, &VARIANT::from(windows::core::BSTR::from(words.trim())), flags)
                    .and_then(|named| self.ui.CreateAndCondition(&named, &self.ui.ControlViewCondition()?))
                    .and_then(|named| self.ui.ElementFromHandle(part)?.FindAllBuildCache(TreeScope_Descendants, &named, &self.wanted))
            };
            let Ok(found) = found else { continue };
            for i in 0..unsafe { found.Length() }.unwrap_or(0).min(400) {
                let Ok(element) = (unsafe { found.GetElement(i) }) else { continue };
                let (Ok(name), Ok(kind)) = (unsafe { element.CachedName() }, unsafe { element.CachedControlType() }) else { continue };
                let name = clean(&name.to_string(), 90);
                // The page itself often has the words in its title.
                if kind.0 == 50030 || kind.0 == 50032 || kind.0 == 50033 {
                    continue;
                }
                names.insert(name.clone());
                let exact = name.to_lowercase() == wanted;
                let rank = usize::from(!exact) * 2 + usize::from(!role(kind).0);
                if best.as_ref().is_none_or(|b| rank < b.0) {
                    best = Some((rank, element, name));
                }
            }
        }
        let (_, element, name) = best.ok_or_else(|| format!("“{}” is nowhere in this window.", clean(words, 60)))?;
        unsafe {
            let scroll = element
                .GetCurrentPatternAs::<IUIAutomationScrollItemPattern>(UIA_ScrollItemPatternId)
                .map_err(|_| "This app cannot be scrolled to a place. Scroll with a direction instead.".to_string())?;
            scroll.ScrollIntoView().map_err(|e| e.message())?;
        }
        Ok((name, names.len()))
    }

    /// All words of the largest page or document in a window.
    pub fn page(&self, window: HWND) -> Option<String> {
        const MOST: i32 = 400_000;
        unsafe {
            let kind = self.ui.CreatePropertyCondition(UIA_ControlTypePropertyId, &VARIANT::from(50030)).ok()?;
            let shown = self.ui.CreatePropertyCondition(UIA_IsOffscreenPropertyId, &VARIANT::from(false)).ok()?;
            let wanted = self.ui.CreateAndCondition(&kind, &shown).ok()?;
            let mut best: Option<(i64, String)> = None;
            for part in [window].into_iter().chain(pages(window)) {
                let Ok(found) = self.ui.ElementFromHandle(part).and_then(|root| root.FindAll(TreeScope_Subtree, &wanted)) else { continue };
                for i in 0..found.Length().unwrap_or(0).min(12) {
                    let Ok(element) = found.GetElement(i) else { continue };
                    let Ok(r) = element.CurrentBoundingRectangle() else { continue };
                    let size = i64::from(r.right - r.left) * i64::from(r.bottom - r.top);
                    if best.as_ref().is_some_and(|b| b.0 >= size) {
                        continue;
                    }
                    let text = element.GetCurrentPatternAs::<IUIAutomationTextPattern>(UIA_TextPatternId).and_then(|p| p.DocumentRange()).and_then(|all| all.GetText(MOST));
                    if let Ok(text) = text.map(|t| t.to_string()) {
                        if !text.trim().is_empty() {
                            best = Some((size, text));
                        }
                    }
                }
            }
            best.map(|b| b.1)
        }
    }

    pub fn text_at(&self, x: i32, y: i32) -> Option<String> {
        unsafe { self.box_at(x, y)?.GetCurrentPropertyValue(UIA_ValueValuePropertyId).ok().map(|v| v.to_string()) }
    }

    /// Only for tests on a hidden desktop, where Ctrl+A does not reach a browser.
    pub fn empty(&self, x: i32, y: i32) -> bool {
        let clear = || unsafe {
            let value: IUIAutomationValuePattern = self.box_at(x, y)?.GetCurrentPatternAs(UIA_ValuePatternId).ok()?;
            // Setting it takes a browser two seconds there.
            if value.CurrentValue().ok()?.is_empty() {
                return Some(());
            }
            value.SetValue(&windows::core::BSTR::new()).ok()
        };
        clear().is_some()
    }

    /// Value, lowest and highest of the slider at a place.
    pub fn range_at(&self, x: i32, y: i32) -> Option<(f64, f64, f64)> {
        unsafe {
            let walk = self.ui.ControlViewWalker().ok()?;
            let mut element = self.ui.ElementFromPoint(POINT { x, y }).ok()?;
            // The knob is a part of its own in many apps.
            for _ in 0..4 {
                if let Ok(range) = element.GetCurrentPatternAs::<IUIAutomationRangeValuePattern>(UIA_RangeValuePatternId) {
                    let (now, low, high) = (range.CurrentValue().ok()?, range.CurrentMinimum().ok()?, range.CurrentMaximum().ok()?);
                    return (high > low).then_some((now, low, high));
                }
                element = walk.GetParentElement(&element).ok()?;
            }
            None
        }
    }

    /// All that is in the text box with the keyboard, or nothing where an app does not tell.
    pub fn written(&self) -> String {
        let read = || unsafe {
            let element = self.ui.GetFocusedElementBuildCache(&self.wanted)?;
            if element.CachedIsPassword()?.as_bool() {
                return windows::core::Result::Ok(String::new());
            }
            element.GetCachedPropertyValue(UIA_ValueValuePropertyId).map(|v| v.to_string())
        };
        read().unwrap_or_default()
    }

    pub fn password_focused(&self) -> bool {
        if super::hidden() {
            return false;
        }
        unsafe { self.ui.GetFocusedElementBuildCache(&self.wanted).and_then(|e| e.CachedIsPassword()) }.is_ok_and(|p| p.as_bool())
    }
}

/// Controls that a key would press instead of writing into them. Enter would click them again.
pub const PRESSED: [&str; 8] = ["button", "tab", "checkbox", "link", "menu", "radio", "slider", "tree item"];

/// Whether what has the keyboard is a text box, and the one that is meant.
pub fn writes_into(there: &Target, meant: Option<&Target>) -> bool {
    let (l, t, r, b) = there.area;
    matches!(there.role, "field" | "document" | "dropdown" | "number")
        && meant.is_none_or(|m| ((l - 4)..=(r + 4)).contains(&m.x) && ((t - 4)..=(b + 4)).contains(&m.y))
}

#[derive(Debug, PartialEq)]
pub enum Arrived {
    Whole,
    /// Some letters are missing. This is what the box says.
    Part(String),
    /// The app does not say, or it changed the text in its own way.
    Unknown,
}

/// Letters and digits only. Apps change quotes, spaces and smileys while one types.
pub fn letters(text: &str) -> String {
    text.chars().filter(|c| c.is_alphanumeric()).flat_map(char::to_lowercase).collect()
}

fn compare(before: &str, text: &str, now: &str) -> Arrived {
    let whole = letters(text);
    let (before, mut sent, there) = (letters(before), whole.clone(), letters(now));
    // A chat turns "1. " at the start of a line into a list, and its numbers are no longer part of the text.
    let item = |l: &str| {
        let rest = l.trim_start().trim_start_matches(|c: char| c.is_ascii_digit());
        rest.strip_prefix(". ").or(rest.strip_prefix(") ")).unwrap_or(l).to_string()
    };
    let bare = letters(&text.lines().map(item).collect::<Vec<_>>().join("\n"));
    if bare != whole && !bare.is_empty() && there.matches(&bare).count() > before.matches(&bare).count() {
        sent = bare;
    }
    if sent.is_empty() || there == before {
        return Arrived::Unknown;
    }
    if there.matches(&sent).count() > before.matches(&sent).count() {
        return Arrived::Whole;
    }
    // A typing game takes each word away once it is written. What is left then are the last words, whole.
    let words: Vec<&str> = text.split_whitespace().collect();
    if before.is_empty() && (2..words.len()).any(|n| letters(&words[n..].concat()) == there) {
        return Arrived::Unknown;
    }
    // What came is the text with gaps, and nothing else.
    let added = there.strip_prefix(&before).or_else(|| there.strip_suffix(&before)).unwrap_or(&there);
    let mut left = sent.chars();
    if added.len() < sent.len() && added.chars().all(|c| left.any(|s| s == c)) { Arrived::Part(clean(now, 160)) } else { Arrived::Unknown }
}

/// Waits until the text is there. A busy app shows it late.
pub fn arrived(before: &str, text: &str, now: impl Fn() -> String) -> Result<Arrived, Failure> {
    let (mut last, mut same) = (String::new(), 0);
    for _ in 0..40 {
        let there = now();
        let result = compare(before, text, &there);
        same = if there == last { same + 1 } else { 0 };
        // Letters are missing only when no more come. An app that says nothing gets less time.
        if result == Arrived::Whole || same >= if matches!(result, Arrived::Part(_)) { 12 } else { 8 } {
            return Ok(result);
        }
        last = there;
        watch::pause(40)?;
    }
    Ok(compare(before, text, &last))
}

fn clean(value: &str, most: usize) -> String {
    let line = value.chars().map(|c| if c.is_control() { ' ' } else { c }).collect::<String>().split_whitespace().collect::<Vec<_>>().join(" ");
    if line.chars().count() > most { line.chars().take(most).chain(['…']).collect() } else { line }
}

/// The process of a window and its file name, such as notepad.exe.
pub fn process_of(window: HWND) -> (u32, String) {
    let mut id = 0;
    unsafe {
        GetWindowThreadProcessId(window, Some(&mut id));
        let mut name = String::new();
        if let Ok(process) = OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, false, id) {
            let (mut path, mut length) = ([0u16; 600], 600);
            if QueryFullProcessImageNameW(process, PROCESS_NAME_WIN32, PWSTR(path.as_mut_ptr()), &mut length).is_ok() {
                name = String::from_utf16_lossy(&path[..length as usize]).rsplit('\\').next().unwrap_or_default().to_lowercase();
            }
            let _ = CloseHandle(process);
        }
        (id, name)
    }
}

/// The visible frame, without the shadow that Windows counts as part of the window.
pub fn frame_of(window: HWND) -> RECT {
    let mut r = RECT::default();
    unsafe {
        if DwmGetWindowAttribute(window, DWMWA_EXTENDED_FRAME_BOUNDS, (&raw mut r).cast(), size_of::<RECT>() as u32).is_err() || r.right <= r.left {
            let _ = GetWindowRect(window, &mut r);
        }
    }
    r
}

pub fn root_at(x: i32, y: i32) -> HWND {
    unsafe {
        if super::hidden() {
            // Without a visible desktop the order of the windows has to do.
            return windows().into_iter().find(|w| {
                let r = frame_of(*w);
                (r.left..r.right).contains(&x) && (r.top..r.bottom).contains(&y)
            }).unwrap_or_default();
        }
        GetAncestor(WindowFromPoint(POINT { x, y }), GA_ROOT)
    }
}

pub fn app_at(x: i32, y: i32) -> String {
    process_of(root_at(x, y)).1
}

pub fn title_of(window: HWND) -> String {
    let mut text = [0u16; 300];
    let n = unsafe { GetWindowTextW(window, &mut text) };
    clean(&String::from_utf16_lossy(&text[..n.max(0) as usize]), 120)
}

fn class_of(window: HWND) -> String {
    let mut text = [0u16; 100];
    let n = unsafe { GetClassNameW(window, &mut text) };
    String::from_utf16_lossy(&text[..n.max(0) as usize])
}

/// Every window a person could see, front to back.
pub fn windows() -> Vec<HWND> {
    unsafe extern "system" fn add(window: HWND, list: LPARAM) -> BOOL {
        unsafe {
            let mut cloaked = 0u32;
            let _ = DwmGetWindowAttribute(window, DWMWA_CLOAKED, (&raw mut cloaked).cast(), 4);
            if IsWindowVisible(window).as_bool() && !IsIconic(window).as_bool() && cloaked == 0 {
                (*(list.0 as *mut Vec<HWND>)).push(window);
            }
        }
        true.into()
    }
    let mut list: Vec<HWND> = Vec::new();
    let _ = unsafe { EnumWindows(Some(add), LPARAM(&raw mut list as isize)) };
    list
}

fn small(window: HWND) -> bool {
    let r = frame_of(window);
    r.right - r.left < 60 || r.bottom - r.top < 30
}

/// The windows inside a browser or an app like it that hold its pages.
fn pages(window: HWND) -> Vec<HWND> {
    unsafe extern "system" fn add(window: HWND, list: LPARAM) -> BOOL {
        let list = unsafe { &mut *(list.0 as *mut Vec<HWND>) };
        if class_of(window) == "Chrome_RenderWidgetHostHWND" && unsafe { IsWindowVisible(window) }.as_bool() {
            list.push(window);
        }
        (list.len() < 6).into()
    }
    let mut list: Vec<HWND> = Vec::new();
    unsafe { _ = EnumChildWindows(window, Some(add), LPARAM(&mut list as *mut _ as isize)) };
    list
}

/// Windows of apps, without the desktop, the taskbar and Core.
fn apps(scene: &Scene) -> Vec<HWND> {
    windows()
        .into_iter()
        .filter(|w| {
            let style = unsafe { GetWindowLongW(*w, GWL_EXSTYLE) } as u32;
            !scene.off_limits(*w)
                && style & (WS_EX_TOOLWINDOW.0 | WS_EX_NOACTIVATE.0) == 0
                && !small(*w)
                && !title_of(*w).is_empty()
                && !matches!(class_of(*w).as_str(), "Progman" | "WorkerW" | "Shell_TrayWnd" | "Shell_SecondaryTrayWnd")
        })
        .collect()
}

pub fn look(reader: &Reader, scene: &mut Scene, picture: bool, side: u32) -> Result<Value, Failure> {
    watch::go()?;
    let list = apps(scene);
    let front = unsafe { GetForegroundWindow() };
    let current = HWND(scene.window as _);
    // The window in front, unless that is Core. Then the one that was being worked in, or the next one below.
    let window = if list.contains(&front) {
        front
    } else if list.contains(&current) {
        current
    } else {
        *list.first().ok_or("No other window is open. Open an app first.")?
    };
    scene.window = window.0 as isize;
    let screen = eyes::watch_window(window)?;
    let frame = frame_of(window);
    let mut view = RECT { left: frame.left.max(screen.left), top: frame.top.max(screen.top), right: frame.right.min(screen.right), bottom: frame.bottom.min(screen.bottom) };
    // Menus and dropdowns are windows of their own, above the one they belong to.
    let owner = process_of(window).0;
    let above: Vec<HWND> = windows()
        .into_iter()
        .take_while(|w| *w != window)
        .filter(|w| !scene.off_limits(*w) && (process_of(*w).0 == owner || class_of(w.to_owned()) == "#32768"))
        .filter(|w| {
            let r = frame_of(*w);
            r.right - r.left > 20 && r.bottom - r.top > 12
        })
        .take(4)
        .collect();
    let (mut usable, mut text) = (Vec::new(), Vec::new());
    for layer in above.iter().chain([&window]) {
        let r = frame_of(*layer);
        let part = RECT { left: r.left.max(screen.left), top: r.top.max(screen.top), right: r.right.min(screen.right), bottom: r.bottom.min(screen.bottom) };
        view = RECT { left: view.left.min(part.left), top: view.top.min(part.top), right: view.right.max(part.right), bottom: view.bottom.max(part.bottom) };
        let (mut a, mut b) = reader.controls(*layer, part);
        // What lies under an open menu cannot be clicked.
        let covered = |t: &Target| above.iter().take_while(|w| *w != layer).any(|w| inside(frame_of(*w), t.x, t.y));
        a.retain(|t| !covered(t));
        b.retain(|t| !covered(t));
        usable.append(&mut a);
        text.append(&mut b);
    }
    watch::go()?;
    let seen = eyes::picture(window)?.cut(view);
    // Few controls mean that the app draws itself. Its words are still there to be read.
    let named = usable.iter().filter(|t| !t.name.is_empty()).count();
    let drawn = named < 12 || text.is_empty() && usable.iter().filter(|t| t.value.is_empty()).count() < 25;
    if drawn {
        for line in reader.lines(&seen) {
            // What Windows names is spelled right. The words read from the picture only fill the gaps.
            let known = usable.iter().chain(&text).any(|t| {
                let (l, top, r, b) = t.area;
                let whole = matches!(t.role, "text" | "button" | "icon" | "checkbox" | "radio" | "tab" | "menu" | "link" | "field");
                (l..r).contains(&line.x) && (top..b).contains(&line.y) && (whole || t.name.contains(&line.name) || t.value.contains(&line.name))
            });
            if !known {
                text.push(line);
            }
        }
    }
    let mut text = joined(text);
    beside(&mut usable, &text);
    belongs(&mut usable, &text, 24);
    let all = text.clone();
    belongs(&mut text, &all, 12);
    let mut targets = ordered(usable, CONTROLS);
    let count = targets.len();
    targets.extend(ordered(text, LINES));
    let line = |(i, t): (usize, &Target)| {
        json!({"id": i + 1, "role": t.role, "name": t.name, "value": t.value, "state": t.state, "focused": t.focused, "password": t.password,
               "x": share(t.x, view.left, view.right), "y": share(t.y, view.top, view.bottom)})
    };
    let mut reply = json!({
        "app": process_of(window).1,
        "title": title_of(window),
        "window": window.0 as isize,
        "controls": targets.iter().enumerate().take(count).map(line).collect::<Vec<_>>(),
        "text": targets.iter().enumerate().skip(count).map(line).collect::<Vec<_>>(),
        "drawn": drawn,
        "windows": list.iter().filter(|w| **w != window).take(8).map(|w| json!({"window": w.0 as isize, "app": process_of(*w).1, "title": title_of(*w)})).collect::<Vec<_>>(),
        "fps": eyes::rate(),
        // For what no control and no text tells, such as a drawing.
        "changed": scene.seen.as_ref().is_none_or(|last| seen.differs(last) > 0.0008),
        "spot": scene.seen.as_ref().zip(scene.clicked.take()).is_some_and(|(last, at)| seen.differs_at(last, at)),
    });
    if picture {
        let (bytes, width, height) = seen.jpeg(sharp(side, seen.width))?;
        reply["picture"] = json!({"jpeg": base64_lite(&bytes), "width": width, "height": height});
    }
    (scene.view, scene.targets, scene.seen) = (view, targets, Some(seen));
    reply["flashes"] = lit(scene).into();
    Ok(reply)
}

/// A window that fills a 1440p screen would reach the model with things half as large as those of a small window. It gets more pixels.
fn sharp(side: u32, width: usize) -> u32 {
    if width > 1600 { side * 4 / 3 } else { side }
}

/// The middles of what lit up since the last click, with the time in tenths of a second. Told once.
pub fn lit(scene: &Scene) -> Vec<Value> {
    let found = eyes::flashes(scene.view, |r| {
        let found = r.flashes();
        r.clear();
        found
    });
    let Some(first) = found.first().map(|f| f.at) else { return Vec::new() };
    found
        .iter()
        .map(|f| {
            let (l, t, r, b) = f.area;
            json!({"x": share((l + r) / 2, scene.view.left, scene.view.right), "y": share((t + b) / 2, scene.view.top, scene.view.bottom), "w": r - l, "h": b - t, "at": (f.at - first).as_millis() as u64 / 100})
        })
        .collect()
}

fn inside(r: RECT, x: i32, y: i32) -> bool {
    (r.left..r.right).contains(&x) && (r.top..r.bottom).contains(&y)
}

/// A place as thousandths of the picture.
fn share(at: i32, from: i32, to: i32) -> i32 {
    ((i64::from(at - from) * 1000) / i64::from((to - from).max(1))) as i32
}

/// Many apps give their icons no name. Then what stands next to one says which it is, such as the star after a message.
fn beside(usable: &mut [Target], text: &[Target]) {
    let bare = |t: &Target| t.name.is_empty() && t.value.is_empty() && matches!(t.role, "icon" | "button" | "link" | "area");
    let named: Vec<(i32, i32, i32, String)> =
        usable.iter().chain(text).filter(|t| !t.name.is_empty()).map(|t| (t.area.0, t.area.2, t.y, clean(&t.name, 60))).collect();
    for t in usable.iter_mut().filter(|t| bare(t) && t.area.2 - t.area.0 <= 72 && t.area.3 - t.area.1 <= 72) {
        let gap = |n: &&(i32, i32, i32, String)| (n.0 - t.x).max(t.x - n.1).max(0) + 40 * (n.2 - t.y).abs();
        // Of two in the same row, the words before it count: a row begins with what it is about.
        let row = named.iter().filter(|n| (n.2 - t.y).abs() <= 16);
        let near = row.clone().filter(|n| n.0 < t.x).min_by_key(gap).or_else(|| row.min_by_key(gap));
        t.value = near.map_or_else(|| "no name".into(), |n| format!("no name, near “{}”", n.3));
        if t.role == "area" {
            t.role = "icon";
        }
    }
    // A box to write in is often no real field, only something low and wide that takes the keyboard.
    for t in usable.iter_mut().filter(|t| t.role == "area" && bare(t) && t.area.2 - t.area.0 > 120 && t.area.3 - t.area.1 < 160) {
        t.value = "takes the keyboard".into();
    }
}

/// A shop has "Add to cart" under every product. Without the words around it, one is like the other.
fn belongs(usable: &mut [Target], text: &[Target], most: usize) {
    let mut often = std::collections::HashMap::new();
    // A browser names what is on its page twice.
    let mut once = std::collections::HashSet::new();
    for t in usable.iter().filter(|t| matches!(t.role, "button" | "link" | "text") && !t.name.is_empty() && once.insert((t.name.clone(), t.x / 8, t.y / 8))) {
        *often.entry((t.role, t.name.clone())).or_insert(0usize) += 1;
    }
    let mut groups: Vec<_> = often.into_iter().filter(|(_, n)| *n > 1).collect();
    groups.sort_by_key(|(key, n)| (*n, key.1.clone()));
    let mut left = most;
    for ((role, name), n) in groups {
        if n > left {
            break;
        }
        left -= n;
        let twins: Vec<(i32, i32)> = usable.iter().filter(|t| t.role == role && t.name == name).map(|t| (t.x, t.y)).collect();
        for t in usable.iter_mut().filter(|t| t.role == role && t.name == name && t.value.is_empty()) {
            let (l, _, r, _) = t.area;
            // In a table, the words are in the same row. The next twin to the left has its own.
            let edge = twins.iter().filter(|(x, y)| *x < l && (y - t.y).abs() <= 16).map(|(x, _)| *x).max().unwrap_or(i32::MIN);
            let mut words: Vec<&Target> = text.iter().filter(|w| (w.y - t.y).abs() <= 16 && w.x < l && w.area.0 > edge && !w.name.is_empty() && w.name != name).collect();
            if words.is_empty() {
                // On a card, they are above it, down from the twin before.
                let top = twins.iter().filter(|(x, y)| *y < t.y - 16 && (l..r).contains(x)).map(|(_, y)| *y + 12).max().unwrap_or(i32::MIN).max(t.y - 420);
                words = text.iter().filter(|w| (top..t.y).contains(&w.y) && w.area.0 < r + 40 && w.area.0 > l - 60 && !w.name.is_empty() && w.name != name).collect();
                // The words nearest to the button matter. A heading of the page is far away.
                words.sort_by_key(|w| -w.y);
                let mut last = t.area.1;
                words.retain(|w| {
                    let near = last - w.area.3 < 90;
                    if near {
                        last = last.min(w.area.1);
                    }
                    near
                });
            }
            // A heading above the first card belongs to all of them.
            let tall = |w: &Target| w.area.3 - w.area.1;
            let usual = words.iter().map(|w| tall(w)).min().unwrap_or(0);
            words.retain(|w| tall(w) * 2 <= usual * 3);
            words.sort_by_key(|w| (w.y / 10, w.x));
            words.dedup_by(|a, b| a.name == b.name);
            let line = words.iter().map(|w| w.name.as_str()).collect::<Vec<_>>().join(", ");
            if !line.is_empty() {
                t.value = format!("for “{}”", clean(&line, 70));
            }
        }
    }
}

/// Typing games put every letter or word into a part of its own. Loose letters are no words, and of two equal ones side by side only one would
/// stay. Pieces that touch become one line again. A few words side by side stay as they are: those are most often things of their own.
fn joined(mut text: Vec<Target>) -> Vec<Target> {
    text.sort_by_key(|t| (t.y, t.x));
    let mut rows: Vec<Vec<Target>> = Vec::new();
    for t in text {
        let tall = |t: &Target| t.area.3 - t.area.1;
        let fits = |row: &&mut Vec<Target>| (row[0].y - t.y).abs() * 3 <= tall(&t).min(tall(&row[0])) && tall(&t) * 2 <= tall(&row[0]) * 3 && tall(&row[0]) * 2 <= tall(&t) * 3;
        match rows.iter_mut().rev().take(8).find(fits) {
            Some(row) => row.push(t),
            None => rows.push(vec![t]),
        }
    }
    let mut out = Vec::new();
    for mut row in rows {
        row.sort_by_key(|t| t.area.0);
        // A browser names many pieces twice, at the same place.
        row.dedup_by(|b, a| a.name == b.name && (a.area.0 - b.area.0).abs() <= 2 && (a.area.2 - b.area.2).abs() <= 2);
        let mut run: Vec<Target> = Vec::new();
        for t in row {
            let near = run.last().is_none_or(|last| {
                let gap = t.area.0 - last.area.2;
                let tall = t.area.3 - t.area.1;
                gap * 10 <= tall * 8 && gap * 4 >= -tall
            });
            if !near {
                out.append(&mut one_line(std::mem::take(&mut run)));
            }
            run.push(t);
        }
        out.append(&mut one_line(run));
    }
    out
}

fn one_line(run: Vec<Target>) -> Vec<Target> {
    let signs: usize = run.iter().map(|t| t.name.chars().count()).sum();
    if run.len() < 4 || signs > run.len() * 9 {
        return run;
    }
    let mut line = run[0].clone();
    for t in &run[1..] {
        if (t.area.0 - line.area.2) * 100 > (t.area.3 - t.area.1) * 14 {
            line.name.push(' ');
        }
        line.name.push_str(&t.name);
        line.area = (line.area.0, line.area.1.min(t.area.1), line.area.2.max(t.area.2), line.area.3.max(t.area.3));
    }
    (line.x, line.y) = ((line.area.0 + line.area.2) / 2, (line.area.1 + line.area.3) / 2);
    line.name = clean(&line.name, 400);
    vec![line]
}

/// Reading order, each thing once, and never more than fits.
fn ordered(mut list: Vec<Target>, most: usize) -> Vec<Target> {
    // Nameless controls that hold nothing help nobody, except fields.
    list.retain(|t| !t.name.is_empty() || !t.value.is_empty() || matches!(t.role, "field" | "checkbox" | "slider" | "dropdown"));
    // The frame of a window holds its title and its system menu. Both are known.
    list.retain(|t| (t.role != "area" || !t.name.is_empty() || !t.value.is_empty()) && !(matches!(t.role, "area" | "menu") && t.name == "System"));
    list.sort_by_key(|t| (t.y / 14, t.x));
    let mut kept: Vec<Target> = Vec::new();
    for target in list {
        // An icon and the button around it are one thing.
        let twin = kept.iter().rev().take(12).any(|k| (k.name == target.name || target.role == "icon") && (k.x - target.x).abs() < 14 && (k.y - target.y).abs() < 14);
        if !twin {
            kept.push(target);
        }
    }
    if kept.len() > most {
        // The box to write in is at the very bottom of a chat. So the end of the list is not simply cut off: what is least useful goes.
        let mut often = std::collections::HashMap::new();
        for t in &kept {
            *often.entry((t.role, t.name.clone())).or_insert(0) += 1;
        }
        let last = kept.len();
        let rank = |(i, t): (usize, &Target)| {
            let kind = match t.role {
                _ if t.focused => 0,
                "field" | "dropdown" | "checkbox" | "slider" => 0,
                _ if often[&(t.role, t.name.clone())] > 2 => 4,
                "button" | "tab" | "menu" | "radio" => 1,
                "icon" => 3,
                _ => 2,
            };
            // In the middle of a long list is what can be scrolled to.
            (kind, usize::from((last / 4..last - last / 3).contains(&i)))
        };
        let mut best: Vec<usize> = (0..last).collect();
        best.sort_by_key(|i| rank((*i, &kept[*i])));
        let keep: std::collections::HashSet<usize> = best.into_iter().take(most).collect();
        let mut i = 0;
        kept.retain(|_| {
            i += 1;
            keep.contains(&(i - 1))
        });
    }
    kept
}

fn base64_lite(bytes: &[u8]) -> String {
    const SIGNS: &[u8; 64] = b"ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/";
    let mut out = String::with_capacity(bytes.len().div_ceil(3) * 4);
    for part in bytes.chunks(3) {
        let n = u32::from(part[0]) << 16 | u32::from(*part.get(1).unwrap_or(&0)) << 8 | u32::from(*part.get(2).unwrap_or(&0));
        for i in 0..4 {
            out.push(if i <= part.len() { SIGNS[(n >> (18 - 6 * i) & 63) as usize] as char } else { '=' });
        }
    }
    out
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn buttons_with_the_same_name_say_what_they_belong_to() {
        let at = |role, name: &str, l: i32, t: i32, w: i32, h: i32| Target { x: l + w / 2, y: t + h / 2, area: (l, t, l + w, t + h), name: name.into(), role, ..Target::default() };
        let mut usable = Vec::new();
        let mut text = vec![at("text", "Headphones", 20, 10, 200, 40)];
        for (n, (name, price)) in [("Aria", "$39"), ("Quiet", "$189"), ("Hush", "$129")].into_iter().enumerate() {
            let left = 20 + n as i32 % 2 * 280;
            let top = 150 + n as i32 / 2 * 180;
            text.extend([at("text", name, left, top, 80, 20), at("text", price, left, top + 40, 40, 20)]);
            usable.push(at("button", "Add to cart", left, top + 80, 120, 36));
        }
        usable.push(at("button", "Checkout", 20, 700, 120, 36));
        belongs(&mut usable, &text, 24);
        assert_eq!(usable.iter().map(|t| t.value.as_str()).collect::<Vec<_>>(), ["for “Aria, $39”", "for “Quiet, $189”", "for “Hush, $129”", ""]);
        // Rows of a table.
        let text = [at("text", "report", 20, 100, 90, 20), at("text", "invoice", 20, 140, 90, 20)];
        let mut usable = vec![at("button", "Open", 200, 98, 60, 24), at("button", "Open", 200, 138, 60, 24)];
        belongs(&mut usable, &text, 24);
        assert_eq!((usable[0].value.as_str(), usable[1].value.as_str()), ("for “report”", "for “invoice”"));
        // Cards of which the page says no more than their words.
        let mut text = vec![at("text", "Verbal Memory", 20, 100, 120, 20), at("text", "Test yourself", 20, 130, 90, 20), at("text", "Aim Trainer", 20, 200, 120, 20), at("text", "Test yourself", 20, 230, 90, 20)];
        let all = text.clone();
        belongs(&mut text, &all, 12);
        assert_eq!(text.iter().map(|t| t.value.as_str()).collect::<Vec<_>>(), ["", "for “Verbal Memory”", "", "for “Aim Trainer”"]);
    }

    #[test]
    fn loose_letters_become_words_again() {
        let piece = |name: &str, l: i32, t: i32, w: i32| Target { x: l + w / 2, y: t + 12, area: (l, t, l + w, t + 24), name: name.into(), role: "text", ..Target::default() };
        let mut text = Vec::new();
        for (n, sign) in "happy little".chars().enumerate().filter(|(_, c)| *c != ' ') {
            text.extend([piece(&sign.to_string(), 100 + n as i32 * 12, 200, 12), piece(&sign.to_string(), 100 + n as i32 * 12, 200, 12)]);
        }
        // Words, each in its own part, in the next line. Then things that only stand side by side.
        for (n, word) in ["brown", "foxes", "jump", "over"].iter().enumerate() {
            text.push(piece(word, 100 + n as i32 * 68, 236, 60));
        }
        text.extend([piece("Price", 100, 400, 50), piece("$39", 160, 400, 30), piece("Home", 100, 500, 50), piece("News", 300, 500, 50), piece("Shop", 500, 500, 50), piece("Help", 700, 500, 50)]);
        let names: Vec<String> = ordered(joined(text), 80).into_iter().map(|t| t.name).collect();
        assert_eq!(names, ["happy little", "brown foxes jump over", "Price", "$39", "Home", "News", "Shop", "Help"]);
    }

    #[test]
    fn a_list_without_its_numbers_is_whole() {
        assert!(matches!(compare("", "Done:\n1. app.py starts\n2. agent.py runs", "Done:\napp.py starts\nagent.py runs"), Arrived::Whole));
        assert!(matches!(compare("", "Done:\n1. app.py starts\n2. agent.py runs", "Done:\napp.py sta"), Arrived::Part(_)));
    }

    #[test]
    fn missing_letters_are_noticed() {
        assert_eq!(compare("", "hello everyone", "llo everyone"), Arrived::Part("llo everyone".into()));
        assert_eq!(compare("", "Hello, everyone!", "Hello, everyone!\n"), Arrived::Whole);
        assert_eq!(compare("dear Sam ", "hello", "dear Sam llo"), Arrived::Part("dear Sam llo".into()));
        assert_eq!(compare("hello ", "hello", "hello hello"), Arrived::Whole);
        // The browser completes an address, a form changes a date, and some apps say nothing.
        assert_eq!(compare("", "human", "humanbenchmark.com"), Arrived::Whole);
        assert_eq!(compare("", "12/1/2026", "December 1, 2026"), Arrived::Unknown);
        assert_eq!(compare("", "hello", ""), Arrived::Unknown);
        assert_eq!(compare("", ":)", "x"), Arrived::Unknown);
        assert_eq!(compare("", "the quick brown fox", "fox"), Arrived::Unknown);
        assert_eq!(compare("", "the quick brown fox", "ck brown fox"), Arrived::Part("ck brown fox".into()));
    }

    #[test]
    fn typing_waits_for_the_box_that_was_clicked() {
        let field = |area| Target { x: 500, y: 950, area, role: "field", ..Target::default() };
        let chat = field((300, 920, 900, 980));
        assert!(writes_into(&chat, Some(&chat)) && writes_into(&chat, None));
        let search = field((900, 10, 1100, 40));
        assert!(!writes_into(&search, Some(&chat)));
        assert!(!writes_into(&Target { role: "button", ..chat.clone() }, Some(&chat)));
        assert!(!writes_into(&Target { role: "", ..chat.clone() }, Some(&chat)));
    }


    #[test]
    fn a_long_window_keeps_its_text_box_at_the_bottom() {
        let one = |i: i32, role, name: String| Target { x: 100, y: i * 20, role, name, ..Target::default() };
        let mut all: Vec<Target> = (0..150).map(|i| one(i, "item", format!("Message {i}"))).collect();
        all.extend((150..200).map(|i| one(i, "button", "Add reaction".into())));
        all.push(one(200, "field", "Message #general".into()));
        all.push(one(201, "button", "Mute".into()));
        let kept = ordered(all, 60);
        assert_eq!(kept.len(), 60);
        assert_eq!(kept[58].name, "Message #general");
        assert_eq!(kept[59].name, "Mute");
        assert!(kept.windows(2).all(|w| w[0].y < w[1].y));
    }


    #[test]
    #[ignore = "times the windows that are open now and prints no contents"]
    fn real_windows_are_read_in_time() {
        unsafe { windows::Win32::System::Com::CoInitializeEx(None, windows::Win32::System::Com::COINIT_MULTITHREADED) }.unwrap();
        let reader = Reader::new().unwrap();
        for window in apps(&Scene::default()) {
            let started = std::time::Instant::now();
            let (usable, text) = reader.controls(window, frame_of(window));
            println!("{:<24} {:>4} controls {:>4} texts {:>5} ms", process_of(window).1, usable.len(), text.len(), started.elapsed().as_millis());
        }
    }

    #[test]
    fn pictures_travel_as_base64() {
        for (bytes, text) in [(&b""[..], ""), (b"f", "Zg=="), (b"fo", "Zm8="), (b"foo", "Zm9v"), (b"foobar", "Zm9vYmFy"), (&[255, 254, 0], "//4A")] {
            assert_eq!(base64_lite(bytes), text);
        }
    }

    #[test]
    fn an_icon_without_a_name_is_told_by_its_neighbour() {
        let at = |role, name: &str, x: i32, y: i32, w: i32| Target { x, y, area: (x - w / 2, y - 8, x + w / 2, y + 8), name: name.into(), role, ..Target::default() };
        let mut usable = vec![at("icon", "", 900, 100, 16), at("icon", "", 900, 140, 16), at("button", "", 300, 500, 20), at("button", "Send", 700, 140, 40)];
        beside(&mut usable, &[at("text", "Mia: hello", 300, 100, 200), at("text", "Leo: bye", 300, 140, 200)]);
        assert_eq!(usable.iter().map(|t| t.value.as_str()).collect::<Vec<_>>(), ["no name, near “Mia: hello”", "no name, near “Send”", "no name", ""]);
        assert_eq!(ordered(usable, 9).len(), 4);
    }

    #[test]
    fn controls_come_once_and_in_reading_order() {
        let at = |x, y, name: &str, role| Target { x, y, name: name.into(), role, ..Target::default() };
        let list = ordered(vec![at(90, 10, "Edit", "menu"), at(10, 12, "File", "menu"), at(12, 13, "File", "text"), at(5, 80, "", "button"), at(5, 90, "", "field")], 9);
        assert_eq!(list.iter().map(|t| t.name.as_str()).collect::<Vec<_>>(), ["File", "Edit", ""]);
        assert_eq!(share(0, -1440, 0), 1000);
        assert_eq!((sharp(768, 1280), sharp(768, 1920), sharp(768, 2560), sharp(1024, 2560)), (768, 1024, 1024, 1365));
        assert_eq!(share(-720, -1440, 0), 500);
        assert_eq!(clean("a\r\n b\tc", 9), "a b c");
        assert_eq!(clean("abcdef", 3), "abc…");
    }
}
