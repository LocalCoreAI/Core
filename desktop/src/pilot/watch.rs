//! Notices the person at the PC: Esc stops Pilot, and any use of the mouse or keyboard makes it wait.
//! It also draws the thin frame that shows which screen Pilot is working on.
use super::say;
use serde_json::json;
use std::sync::atomic::{AtomicBool, AtomicI32, AtomicU64, Ordering::SeqCst};
use std::time::Duration;
use windows::{
    Win32::{
        Foundation::{COLORREF, HWND, LPARAM, LRESULT, RECT, WPARAM},
        Graphics::Gdi::{GetStockObject, HBRUSH, WHITE_BRUSH},
        System::{LibraryLoader::GetModuleHandleW, Threading::GetCurrentThreadId},
        UI::WindowsAndMessaging::*,
    },
    core::w,
};

/// Marks what Pilot itself sends, so that it is not taken for the user.
pub const MINE: usize = 0x436f_7265;
const PLACE: u32 = WM_APP + 1;

static ON: AtomicBool = AtomicBool::new(false);
static STOPPED: AtomicBool = AtomicBool::new(false);
static USER: AtomicU64 = AtomicU64::new(0);
static TRAVEL: AtomicI32 = AtomicI32::new(0);
static MOVED: AtomicU64 = AtomicU64::new(0);
static THREAD: AtomicU64 = AtomicU64::new(0);
static FRAME: std::sync::Mutex<RECT> = std::sync::Mutex::new(RECT { left: 0, top: 0, right: 0, bottom: 0 });

fn now() -> u64 {
    unsafe { windows::Win32::System::SystemInformation::GetTickCount64() }
}

pub fn halt() {
    STOPPED.store(true, SeqCst);
}

pub fn stopped() -> bool {
    STOPPED.load(SeqCst)
}

/// Every step of an action passes here. It waits while the person uses the PC and fails after Esc.
pub fn go() -> Result<(), super::Failure> {
    let mut told = false;
    loop {
        if stopped() {
            return Err("stopped".into());
        }
        let last = USER.load(SeqCst);
        if last == 0 || now().saturating_sub(last) > 900 {
            if told {
                say(&json!({"event": "resumed"}));
            }
            return Ok(());
        }
        if !told {
            say(&json!({"event": "waiting"}));
            told = true;
        }
        std::thread::sleep(Duration::from_millis(40));
    }
}

/// A pause that Esc can end.
pub fn pause(ms: u64) -> Result<(), super::Failure> {
    for _ in 0..ms.div_ceil(10) {
        if stopped() {
            return Err("stopped".into());
        }
        std::thread::sleep(Duration::from_millis(ms.min(10)));
    }
    Ok(())
}

unsafe extern "system" fn keyboard(code: i32, w: WPARAM, l: LPARAM) -> LRESULT {
    if code >= 0 && ON.load(SeqCst) {
        let key = unsafe { &*(l.0 as *const KBDLLHOOKSTRUCT) };
        if key.dwExtraInfo != MINE {
            if key.vkCode == 0x1b {
                if matches!(w.0 as u32, WM_KEYDOWN | WM_SYSKEYDOWN) && !STOPPED.swap(true, SeqCst) {
                    say(&json!({"event": "esc"}));
                }
                // The key belongs to Pilot while it works. The app in front does not get it.
                return LRESULT(1);
            }
            USER.store(now(), SeqCst);
        }
    }
    unsafe { CallNextHookEx(None, code, w, l) }
}

unsafe extern "system" fn mouse(code: i32, w: WPARAM, l: LPARAM) -> LRESULT {
    if code >= 0 && ON.load(SeqCst) {
        let event = unsafe { &*(l.0 as *const MSLLHOOKSTRUCT) };
        if event.dwExtraInfo != MINE {
            let time = now();
            if w.0 as u32 == WM_MOUSEMOVE {
                // A bump against the desk is not a wish to take over.
                let mut spot = Default::default();
                let _ = unsafe { GetCursorPos(&mut spot) };
                let step = (event.pt.x - spot.x).abs() + (event.pt.y - spot.y).abs();
                if time.saturating_sub(MOVED.swap(time, SeqCst)) > 250 {
                    TRAVEL.store(0, SeqCst);
                }
                if TRAVEL.fetch_add(step, SeqCst) + step > 40 {
                    USER.store(time, SeqCst);
                }
            } else {
                USER.store(time, SeqCst);
            }
        }
    }
    unsafe { CallNextHookEx(None, code, w, l) }
}

pub fn begin() {
    STOPPED.store(false, SeqCst);
    USER.store(0, SeqCst);
    TRAVEL.store(0, SeqCst);
    ON.store(true, SeqCst);
    if super::hidden() || THREAD.load(SeqCst) != 0 {
        return;
    }
    let (ready, wait) = std::sync::mpsc::channel();
    std::thread::spawn(move || unsafe {
        let own = GetModuleHandleW(None).unwrap_or_default();
        let hooks = [
            SetWindowsHookExW(WH_KEYBOARD_LL, Some(keyboard), own, 0),
            SetWindowsHookExW(WH_MOUSE_LL, Some(mouse), own, 0),
        ];
        let edges = edges(own.into());
        // Makes the queue, so that messages sent from now on arrive.
        let mut message = MSG::default();
        let _ = PeekMessageW(&mut message, None, WM_USER, WM_USER, PM_NOREMOVE);
        THREAD.store(GetCurrentThreadId().into(), SeqCst);
        let _ = ready.send(hooks[0].is_ok());
        while GetMessageW(&mut message, None, 0, 0).as_bool() {
            if message.message == PLACE {
                place(&edges, *FRAME.lock().unwrap());
            } else {
                let _ = TranslateMessage(&message);
                DispatchMessageW(&message);
            }
        }
        for hook in hooks.into_iter().flatten() {
            let _ = UnhookWindowsHookEx(hook);
        }
        for edge in edges {
            let _ = DestroyWindow(edge);
        }
    });
    // Without the Esc key there is no control.
    if !wait.recv_timeout(Duration::from_secs(3)).unwrap_or(false) {
        halt();
    }
}

pub fn rest() {
    ON.store(false, SeqCst);
    let thread = THREAD.swap(0, SeqCst);
    if thread != 0 {
        unsafe {
            let _ = PostThreadMessageW(thread as u32, WM_QUIT, WPARAM(0), LPARAM(0));
        }
    }
}

/// Shows the frame around this screen.
pub fn frame(screen: RECT) {
    let mut last = FRAME.lock().unwrap();
    if *last != screen {
        *last = screen;
        unsafe {
            let _ = PostThreadMessageW(THREAD.load(SeqCst) as u32, PLACE, WPARAM(0), LPARAM(0));
        }
    }
}

unsafe extern "system" fn plain(hwnd: HWND, message: u32, w: WPARAM, l: LPARAM) -> LRESULT {
    unsafe { DefWindowProcW(hwnd, message, w, l) }
}

/// Four strips that let every click through and do not show up in what Pilot sees.
unsafe fn edges(own: windows::Win32::Foundation::HINSTANCE) -> Vec<HWND> {
    unsafe {
        let class = WNDCLASSW {
            lpfnWndProc: Some(plain),
            hInstance: own,
            lpszClassName: w!("CorePilotEdge"),
            hbrBackground: HBRUSH(GetStockObject(WHITE_BRUSH).0),
            ..Default::default()
        };
        RegisterClassW(&class);
        *FRAME.lock().unwrap() = RECT::default();
        (0..4)
            .filter_map(|_| {
                let window = CreateWindowExW(
                    WS_EX_LAYERED | WS_EX_TRANSPARENT | WS_EX_TOPMOST | WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW,
                    w!("CorePilotEdge"),
                    w!(""),
                    WS_POPUP,
                    0,
                    0,
                    0,
                    0,
                    None,
                    None,
                    own,
                    None,
                )
                .ok()?;
                let _ = SetLayeredWindowAttributes(window, COLORREF(0), 200, LWA_ALPHA);
                let _ = SetWindowDisplayAffinity(window, WDA_EXCLUDEFROMCAPTURE);
                Some(window)
            })
            .collect()
    }
}

unsafe fn place(edges: &[HWND], r: RECT) {
    const THICK: i32 = 4;
    let (w, h) = (r.right - r.left, r.bottom - r.top);
    let spots = [(r.left, r.top, w, THICK), (r.left, r.bottom - THICK, w, THICK), (r.left, r.top, THICK, h), (r.right - THICK, r.top, THICK, h)];
    for (edge, (x, y, w, h)) in edges.iter().zip(spots) {
        unsafe {
            let _ = SetWindowPos(*edge, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW);
        }
    }
}
