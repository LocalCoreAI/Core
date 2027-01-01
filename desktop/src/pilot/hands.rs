//! Moves the mouse and types. Every step asks `watch::go` first, so Esc and the user's own hands always win.
use super::{Failure, Scene, eyes, reader, watch};
use std::sync::Mutex;
use windows::Win32::{
    Foundation::{HWND, LPARAM, POINT, WPARAM},
    Graphics::Gdi::ScreenToClient,
    UI::{Input::KeyboardAndMouse::*, WindowsAndMessaging::*},
};

static HELD: Mutex<Vec<u16>> = Mutex::new(Vec::new());

fn send(inputs: &[INPUT]) -> Result<(), Failure> {
    let sent = unsafe { SendInput(inputs, size_of::<INPUT>() as i32) };
    if sent as usize == inputs.len() {
        Ok(())
    } else {
        Err("Windows blocked the input. The window may belong to an app that runs as administrator.".into())
    }
}

fn mouse(x: i32, y: i32, flags: MOUSE_EVENT_FLAGS, data: i32) -> INPUT {
    INPUT { r#type: INPUT_MOUSE, Anonymous: INPUT_0 { mi: MOUSEINPUT { dx: x, dy: y, mouseData: data as u32, dwFlags: flags, time: 0, dwExtraInfo: watch::MINE } } }
}

fn key(code: u16, sign: u16, flags: KEYBD_EVENT_FLAGS) -> INPUT {
    INPUT { r#type: INPUT_KEYBOARD, Anonymous: INPUT_0 { ki: KEYBDINPUT { wVk: VIRTUAL_KEY(code), wScan: sign, dwFlags: flags, time: 0, dwExtraInfo: watch::MINE } } }
}

/// Windows counts all screens together as 65536 steps, rounded down. Rounding up here lands on the pixel.
fn steps(at: i32, from: i32, size: i32) -> i32 {
    ((i64::from(at - from) * 65536 + i64::from(size.max(1)) - 1) / i64::from(size.max(1))) as i32
}

fn moved(x: i32, y: i32) -> INPUT {
    let metric = |i| unsafe { GetSystemMetrics(i) };
    mouse(
        steps(x, metric(SM_XVIRTUALSCREEN), metric(SM_CXVIRTUALSCREEN)),
        steps(y, metric(SM_YVIRTUALSCREEN), metric(SM_CYVIRTUALSCREEN)),
        MOUSEEVENTF_MOVE | MOUSEEVENTF_ABSOLUTE | MOUSEEVENTF_VIRTUALDESK,
        0,
    )
}

pub fn pointer() -> (i32, i32) {
    let mut at = POINT::default();
    let _ = unsafe { GetCursorPos(&mut at) };
    (at.x, at.y)
}

/// Only moves the pointer. What appears under it, such as a small menu, comes with the next look.
pub fn point(x: i32, y: i32) -> Result<(), Failure> {
    if super::hidden() { Ok(()) } else { glide(x, y) }
}

/// A short glide, so that the user can follow where the pointer goes.
pub fn glide(x: i32, y: i32) -> Result<(), Failure> {
    let mut from = POINT::default();
    let _ = unsafe { GetCursorPos(&mut from) };
    // A longer way takes longer, up to a quarter of a second. A jump is hard to follow.
    let far = f64::from((x - from.x).pow(2) + (y - from.y).pow(2)).sqrt();
    let steps = ((far / 45.) as i32).clamp(6, 26);
    for i in 1..=steps {
        watch::go()?;
        let t = f64::from(i) / f64::from(steps);
        let ease = t * t * (3. - 2. * t);
        let on = |a: i32, b: i32| a + (f64::from(b - a) * ease).round() as i32;
        send(&[moved(on(from.x, x), on(from.y, y))])?;
        watch::pause(9)?;
    }
    Ok(())
}

/// Makes sure that this place shows the window being worked in. Core steps aside when it is in the way.
pub fn clear_way(scene: &Scene, x: i32, y: i32) -> Result<(), Failure> {
    watch::go()?;
    if super::hidden() {
        return Ok(());
    }
    for _ in 0..2 {
        let root = reader::root_at(x, y);
        if !scene.off_limits(root) {
            break;
        }
        step_aside(root, x);
        watch::pause(60)?;
    }
    let root = reader::root_at(x, y);
    let (process, _) = reader::process_of(root);
    if scene.off_limits(root) {
        return Err("Core's own window is in the way.".into());
    }
    let worked_in = HWND(scene.window as _);
    // Another app may have moved in front since the last look.
    if process != reader::process_of(worked_in).0 {
        front(scene)?;
        let now = reader::process_of(reader::root_at(x, y)).0;
        if now != reader::process_of(worked_in).0 {
            return Err(format!("{} covers this place now. Look again.", reader::app_at(x, y)));
        }
    }
    Ok(())
}

fn step_aside(window: HWND, x: i32) {
    let r = reader::frame_of(window);
    let screen = eyes::area_of(unsafe { windows::Win32::Graphics::Gdi::MonitorFromWindow(window, windows::Win32::Graphics::Gdi::MONITOR_DEFAULTTONEAREST) });
    let left = if x > (screen.left + screen.right) / 2 { screen.left + 16 } else { screen.right - (r.right - r.left) - 16 };
    let _ = unsafe { SetWindowPos(window, None, left, r.top, 0, 0, SWP_NOSIZE | SWP_NOZORDER | SWP_NOACTIVATE | SWP_ASYNCWINDOWPOS) };
}

/// Brings the window being worked in to the front. Keys go nowhere else.
pub fn front(scene: &Scene) -> Result<(), Failure> {
    watch::go()?;
    let window = HWND(scene.window as _);
    if super::hidden() {
        return Ok(());
    }
    let ready = || {
        let now = unsafe { GetForegroundWindow() };
        now == window || !now.is_invalid() && reader::process_of(now).0 == reader::process_of(window).0
    };
    if scene.window == 0 || !unsafe { IsWindow(window) }.as_bool() {
        return Err("The window is gone. Look again.".into());
    }
    for attempt in 0..3 {
        if ready() {
            return Ok(());
        }
        unsafe {
            if IsIconic(window).as_bool() {
                let _ = ShowWindow(window, SW_RESTORE);
            }
            if attempt > 0 {
                // Windows only lets the process that had the last input change the front window. This key does nothing.
                send(&[key(0xe8, 0, KEYBD_EVENT_FLAGS(0)), key(0xe8, 0, KEYEVENTF_KEYUP)])?;
            }
            let _ = SetForegroundWindow(window);
        }
        watch::pause(80)?;
    }
    if ready() { Ok(()) } else { Err("Windows did not bring the window to the front. Click it first.".into()) }
}

pub fn click(x: i32, y: i32, right: bool, count: u32) -> Result<(), Failure> {
    if super::hidden() {
        return message_click(x, y, right, count);
    }
    glide(x, y)?;
    let (down, up) = if right { (MOUSEEVENTF_RIGHTDOWN, MOUSEEVENTF_RIGHTUP) } else { (MOUSEEVENTF_LEFTDOWN, MOUSEEVENTF_LEFTUP) };
    for i in 0..count {
        if i > 0 {
            watch::pause(70)?;
        }
        watch::go()?;
        // Down and up go together, so nothing can come between them.
        send(&[moved(x, y), mouse(0, 0, down, 0), mouse(0, 0, up, 0)])?;
    }
    Ok(())
}

pub fn drag(from: (i32, i32), to: (i32, i32)) -> Result<(), Failure> {
    if super::hidden() {
        return Err("Not on a hidden desktop.".into());
    }
    glide(from.0, from.1)?;
    send(&[mouse(0, 0, MOUSEEVENTF_LEFTDOWN, 0)])?;
    let done = watch::pause(80).and_then(|_| glide(to.0, to.1)).and_then(|_| watch::pause(80));
    send(&[mouse(0, 0, MOUSEEVENTF_LEFTUP, 0)])?;
    done
}

pub fn scroll(x: i32, y: i32, across: i32, down: i32) -> Result<(), Failure> {
    if super::hidden() {
        return message_scroll(x, y, down);
    }
    glide(x, y)?;
    for _ in 0..down.abs() {
        watch::go()?;
        send(&[mouse(0, 0, MOUSEEVENTF_WHEEL, -120 * down.signum())])?;
        watch::pause(12)?;
    }
    for _ in 0..across.abs() {
        watch::go()?;
        send(&[mouse(0, 0, MOUSEEVENTF_HWHEEL, 120 * across.signum())])?;
        watch::pause(12)?;
    }
    Ok(())
}

/// `soft`: a new line in a message box. Enter alone would send what is there so far.
pub fn write(scene: &Scene, text: &str, pace: u64, soft: bool) -> Result<(), Failure> {
    let text = text.replace("\r\n", "\n");
    if super::hidden() {
        return message_write(&text);
    }
    for (i, sign) in text.chars().enumerate() {
        watch::go()?;
        // A window that jumps to the front in the middle of a sentence must not get the rest of it.
        if i % 12 == 0 {
            front(scene)?;
        }
        match sign {
            '\n' => {
                let codes: &[u16] = if soft { &[0x10, 0x0d] } else { &[0x0d] };
                let down = codes.iter().map(|c| key(*c, 0, KEYBD_EVENT_FLAGS(0)));
                let up = codes.iter().rev().map(|c| key(*c, 0, KEYEVENTF_KEYUP));
                send(&down.chain(up).collect::<Vec<_>>())?;
            }
            '\t' => send(&[key(0x09, 0, KEYBD_EVENT_FLAGS(0)), key(0x09, 0, KEYEVENTF_KEYUP)])?,
            sign => {
                let mut units = [0; 2];
                let both: Vec<INPUT> = sign
                    .encode_utf16(&mut units)
                    .iter()
                    .flat_map(|u| [key(0, *u, KEYEVENTF_UNICODE), key(0, *u, KEYEVENTF_UNICODE | KEYEVENTF_KEYUP)])
                    .collect();
                send(&both)?;
            }
        }
        std::thread::sleep(std::time::Duration::from_millis(pace));
    }
    Ok(())
}

/// The keys of a combination such as "ctrl+shift+s".
pub fn chord(value: &str) -> Result<Vec<u16>, Failure> {
    let value = value.trim().to_lowercase();
    // "+" on its own and "ctrl++" are keys too.
    let mut parts: Vec<&str> = value.split('+').map(str::trim).collect();
    if value.ends_with('+') {
        parts.retain(|p| !p.is_empty());
        parts.push("+");
    }
    let codes = parts.iter().map(|part| code(part).ok_or_else(|| format!("Unknown key: {part}"))).collect::<Result<Vec<_>, _>>()?;
    if codes.is_empty() || codes.len() > 4 { Err("Name one key or one combination.".into()) } else { Ok(codes) }
}

fn code(name: &str) -> Option<u16> {
    Some(match name {
        "ctrl" | "control" => 0x11,
        "shift" => 0x10,
        "alt" => 0x12,
        "win" | "windows" | "super" | "meta" => 0x5b,
        "enter" | "return" => 0x0d,
        "tab" => 0x09,
        "esc" | "escape" => 0x1b,
        "space" => 0x20,
        "backspace" => 0x08,
        "delete" | "del" => 0x2e,
        "insert" => 0x2d,
        "home" => 0x24,
        "end" => 0x23,
        "pageup" | "page up" | "pgup" => 0x21,
        "pagedown" | "page down" | "pgdn" => 0x22,
        "left" => 0x25,
        "up" => 0x26,
        "right" => 0x27,
        "down" => 0x28,
        "menu" | "apps" => 0x5d,
        "+" | "plus" => 0xbb,
        "-" | "minus" => 0xbd,
        "," => 0xbc,
        "." => 0xbe,
        "/" => 0xbf,
        ";" => 0xba,
        "'" => 0xde,
        "[" => 0xdb,
        "]" => 0xdd,
        "\\" => 0xdc,
        "`" => 0xc0,
        "=" => 0xbb,
        _ => {
            let mut signs = name.chars();
            let first = signs.next()?;
            if signs.next().is_none() && first.is_ascii_alphanumeric() {
                first.to_ascii_uppercase() as u16
            } else {
                let number: u16 = name.strip_prefix('f')?.parse().ok()?;
                (1..=12).contains(&number).then_some(0x6f + number)?
            }
        }
    })
}

/// Arrows and their neighbors. Without the mark they would count as the number pad.
fn extended(code: u16) -> KEYBD_EVENT_FLAGS {
    if matches!(code, 0x21..=0x28 | 0x2d | 0x2e | 0x5b | 0x5d) { KEYEVENTF_EXTENDEDKEY } else { KEYBD_EVENT_FLAGS(0) }
}

pub fn press(scene: &Scene, keys: &[String]) -> Result<(), Failure> {
    let chords = keys.iter().take(30).map(|k| chord(k)).collect::<Result<Vec<_>, _>>()?;
    for codes in chords {
        front(scene)?;
        if super::hidden() {
            message_press(&codes)?;
            continue;
        }
        let scan = |code: u16| unsafe { MapVirtualKeyW(code.into(), MAPVK_VK_TO_VSC) } as u16;
        *HELD.lock().unwrap() = codes.clone();
        // All go down in one piece, so that nothing can come between Ctrl and the letter.
        let done = send(&codes.iter().map(|code| key(*code, scan(*code), extended(*code))).collect::<Vec<_>>());
        std::thread::sleep(std::time::Duration::from_millis(12));
        release();
        done?;
        watch::pause(30)?;
    }
    Ok(())
}

/// Lets go of whatever is still pressed.
pub fn release() {
    let held = std::mem::take(&mut *HELD.lock().unwrap());
    for code in held.iter().rev() {
        let _ = send(&[key(*code, 0, extended(*code) | KEYEVENTF_KEYUP)]);
    }
}

// On a hidden desktop, for tests ---------------------------------------------------------------------------------

fn deepest(x: i32, y: i32) -> (HWND, POINT) {
    let mut window = reader::root_at(x, y);
    loop {
        let mut at = POINT { x, y };
        unsafe {
            let _ = ScreenToClient(window, &mut at);
            let child = ChildWindowFromPointEx(window, at, CWP_SKIPINVISIBLE | CWP_SKIPDISABLED | CWP_SKIPTRANSPARENT);
            if child.is_invalid() || child == window {
                return (window, at);
            }
            window = child;
        }
    }
}

static FOCUS: Mutex<isize> = Mutex::new(0);

fn message_click(x: i32, y: i32, right: bool, count: u32) -> Result<(), Failure> {
    let (window, at) = deepest(x, y);
    *FOCUS.lock().unwrap() = window.0 as isize;
    let place = LPARAM(((at.y as isize) << 16) | (at.x as isize & 0xffff));
    let (down, up) = if right { (WM_RBUTTONDOWN, WM_RBUTTONUP) } else { (WM_LBUTTONDOWN, WM_LBUTTONUP) };
    for _ in 0..count {
        unsafe {
            PostMessageW(window, down, WPARAM(1), place).and_then(|_| PostMessageW(window, up, WPARAM(0), place)).map_err(|e| e.message())?;
        }
    }
    watch::pause(120)
}

fn message_scroll(x: i32, y: i32, down: i32) -> Result<(), Failure> {
    let window = unsafe { WindowFromPoint(POINT { x, y }) };
    let place = LPARAM(((y as u16 as isize) << 16) | x as u16 as isize);
    for _ in 0..down.abs() {
        let turn = (-120 * down.signum()) as i16 as u16 as usize;
        unsafe { PostMessageW(window, WM_MOUSEWHEEL, WPARAM(turn << 16), place) }.map_err(|e| e.message())?;
        watch::pause(20)?;
    }
    watch::pause(120)
}

fn message_write(text: &str) -> Result<(), Failure> {
    let window = HWND(*FOCUS.lock().unwrap() as _);
    for unit in text.encode_utf16() {
        watch::go()?;
        if unit == 10 {
            message_press(&[0x0d])?;
            continue;
        }
        unsafe { PostMessageW(window, WM_CHAR, WPARAM(unit as usize), LPARAM(1)) }.map_err(|e| e.message())?;
    }
    watch::pause(80)
}

fn message_press(codes: &[u16]) -> Result<(), Failure> {
    let window = HWND(*FOCUS.lock().unwrap() as _);
    let last = *codes.last().unwrap();
    if codes == [0x11, 0x41] {
        // Messages cannot hold Ctrl down. EM_SETSEL is what Ctrl+A does in a field.
        unsafe { PostMessageW(window, 0xb1, WPARAM(0), LPARAM(-1)) }.map_err(|e| e.message())?;
        return watch::pause(60);
    }
    unsafe { PostMessageW(window, WM_KEYDOWN, WPARAM(last as usize), LPARAM(1)).and_then(|_| PostMessageW(window, WM_KEYUP, WPARAM(last as usize), LPARAM(1))) }
        .map_err(|e| e.message())?;
    watch::pause(60)
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn combinations_are_read_as_people_write_them() {
        assert_eq!(chord("Ctrl+Shift+S").unwrap(), [0x11, 0x10, 0x53]);
        assert_eq!(chord("ctrl++").unwrap(), [0x11, 0xbb]);
        assert_eq!(chord("+").unwrap(), [0xbb]);
        assert_eq!(chord("F5").unwrap(), [0x74]);
        assert_eq!(chord("Page Down").unwrap(), [0x22]);
        for wrong in ["", "ctrl+hello", "f13", "ctrl+shift+alt+win+a"] {
            assert!(chord(wrong).is_err(), "{wrong}");
        }
    }

    #[test]
    fn the_pointer_lands_on_the_pixel_on_every_screen() {
        // Three screens: 4480 wide in all, and one above that starts at -1440.
        for (from, size) in [(0, 4480), (-1440, 2880), (-1920, 5760)] {
            for at in (from..from + size).step_by(37) {
                let step = i64::from(steps(at, from, size));
                assert_eq!((step * i64::from(size) / 65536) as i32 + from, at);
            }
        }
    }
}
