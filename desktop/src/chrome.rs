//! Keep the OS frame styles for native resizing, snapping and system commands.
//! Only the caption layout moves into the client area.
pub const HEIGHT: f32 = 42.0;
pub const BUTTON: f32 = 48.0;
/// The left side of the title bar: a margin, three buttons and four menus. The rest moves the window.
pub const EDGE: f32 = 8.0;
pub const TOOL: f32 = 36.0;
pub const MENU: f32 = 50.0;
const LEFT: f32 = EDGE + 3.0 * TOOL + 4.0 * MENU;

/// The island has no title bar and no edges to pull.
static ISLAND: std::sync::atomic::AtomicBool = std::sync::atomic::AtomicBool::new(false);

fn hit(x: i32, y: i32, w: i32, h: i32, dpi: i32, zoom: bool) -> isize {
    if ISLAND.load(std::sync::atomic::Ordering::Relaxed) {
        return 1;
    }
    let px = |n: i32| (n * dpi + 48) / 96;
    if !zoom {
        let b = px(6);
        match (x < b, x >= w - b, y < b, y >= h - b) {
            (true, _, true, _) => return 13,
            (_, true, true, _) => return 14,
            (true, _, _, true) => return 16,
            (_, true, _, true) => return 17,
            (true, _, _, _) => return 10,
            (_, true, _, _) => return 11,
            (_, _, true, _) => return 12,
            (_, _, _, true) => return 15,
            _ => {}
        }
    }
    if y < px(HEIGHT as i32) {
        if x < px(LEFT as i32) {
            return 1;
        }
        let from_right = w - x;
        if from_right > px(3 * BUTTON as i32) {
            return 2;
        }
        if from_right > px(BUTTON as i32) && from_right <= px(2 * BUTTON as i32) {
            return 9;
        }
    }
    1
}

#[cfg(windows)]
mod native {
    use std::{
        ffi::c_void,
        sync::atomic::{AtomicBool, Ordering::Relaxed},
    };
    /// The mouse is on the maximize button. Windows owns that button, so Iced only hears about it from here.
    static OVER: AtomicBool = AtomicBool::new(false);
    #[repr(C)]
    struct Track {
        size: u32,
        flags: u32,
        window: Handle,
        time: u32,
    }
    #[repr(C)]
    struct Spot {
        x: i32,
        y: i32,
    }
    type Handle = *mut c_void;
    #[repr(C)]
    #[derive(Default)]
    struct Rect {
        left: i32,
        top: i32,
        right: i32,
        bottom: i32,
    }
    type Callback = unsafe extern "system" fn(Handle, u32, usize, isize, usize, usize) -> isize;
    #[link(name = "comctl32")]
    unsafe extern "system" {
        fn SetWindowSubclass(hwnd: Handle, proc: Callback, id: usize, data: usize) -> i32;
        fn RemoveWindowSubclass(hwnd: Handle, proc: Callback, id: usize) -> i32;
        fn DefSubclassProc(hwnd: Handle, msg: u32, w: usize, l: isize) -> isize;
    }
    #[link(name = "user32")]
    unsafe extern "system" {
        fn TrackMouseEvent(track: *mut Track) -> i32;
        fn ScreenToClient(hwnd: Handle, spot: *mut Spot) -> i32;
        fn GetWindowRect(hwnd: Handle, r: *mut Rect) -> i32;
        fn GetDpiForWindow(hwnd: Handle) -> u32;
        fn GetSystemMetricsForDpi(index: i32, dpi: u32) -> i32;
        fn IsZoomed(hwnd: Handle) -> i32;
        fn PostMessageW(hwnd: Handle, msg: u32, w: usize, l: isize) -> i32;
        fn SetWindowPos(
            hwnd: Handle,
            other: Handle,
            x: i32,
            y: i32,
            w: i32,
            h: i32,
            flags: u32,
        ) -> i32;
    }
    // The window thread installs and removes the callback. No Rust pointers or
    // application state cross the lifetime of the HWND.
    unsafe extern "system" fn proc(
        hwnd: Handle,
        msg: u32,
        w: usize,
        l: isize,
        id: usize,
        _: usize,
    ) -> isize {
        unsafe {
            match msg {
                0x83 if w != 0 && l != 0 => {
                    // WM_NCCALCSIZE, first field is the proposed RECT
                    if IsZoomed(hwnd) != 0 {
                        let dpi = GetDpiForWindow(hwnd);
                        let b = GetSystemMetricsForDpi(32, dpi) + GetSystemMetricsForDpi(92, dpi);
                        let r = &mut *(l as *mut Rect);
                        r.left += b;
                        r.right -= b;
                        r.top += b;
                        r.bottom -= b;
                    }
                    return 0;
                }
                0x84 => {
                    // WM_NCHITTEST
                    let mut r = Rect::default();
                    if GetWindowRect(hwnd, &mut r) != 0 {
                        let dpi = GetDpiForWindow(hwnd);
                        let zoom = IsZoomed(hwnd) != 0;
                        let b = if zoom {
                            GetSystemMetricsForDpi(32, dpi) + GetSystemMetricsForDpi(92, dpi)
                        } else {
                            0
                        };
                        let x = (l as i16) as i32 - r.left - b;
                        let y = ((l >> 16) as i16) as i32 - r.top - b;
                        return super::hit(
                            x,
                            y,
                            r.right - r.left - b * 2,
                            r.bottom - r.top - b * 2,
                            dpi as i32,
                            zoom,
                        );
                    }
                }
                // HTMAXBUTTON keeps the Windows Snap flyout, but its click never
                // reaches Iced. Dispatch the system command on the native path.
                0xa1 if w == 9 => {
                    let command = if IsZoomed(hwnd) != 0 { 0xf120 } else { 0xf030 };
                    PostMessageW(hwnd, 0x112, command, 0);
                    return 0;
                }
                0xa2 if w == 9 => return 0,
                // Moving onto the button. Iced gets the move as well, so the button lights up.
                0xa0 if w == 9 => {
                    let mut spot = Spot { x: (l as i16).into(), y: ((l >> 16) as i16).into() };
                    if ScreenToClient(hwnd, &mut spot) != 0 {
                        OVER.store(true, Relaxed);
                        // TME_LEAVE | TME_NONCLIENT
                        let mut track = Track { size: size_of::<Track>() as u32, flags: 0x12, window: hwnd, time: 0 };
                        TrackMouseEvent(&mut track);
                        DefSubclassProc(hwnd, 0x200, 0, ((spot.y as u16 as isize) << 16) | spot.x as u16 as isize);
                    }
                }
                // Another part of the frame, or out of the window.
                0xa0 | 0x2a2 => {
                    if OVER.swap(false, Relaxed) {
                        DefSubclassProc(hwnd, 0x2a3, 0, 0);
                    }
                }
                // For Windows the mouse has left the inside of the window. It is still on the button.
                0x2a3 if OVER.load(Relaxed) => return 0,
                0x200 => OVER.store(false, Relaxed),
                0x82 => {
                    RemoveWindowSubclass(hwnd, proc, id);
                }
                _ => {}
            }
            DefSubclassProc(hwnd, msg, w, l)
        }
    }
    /// A window that is never shown takes the messages Windows sends for the maximize button.
    #[test]
    fn the_maximize_button_tells_iced_about_the_mouse() {
        use std::sync::Mutex;
        static SEEN: Mutex<Vec<(u32, isize)>> = Mutex::new(Vec::new());
        #[link(name = "user32")]
        unsafe extern "system" {
            fn CreateWindowExW(
                ex: u32, class: *const u16, title: *const u16, style: u32, x: i32, y: i32, w: i32, h: i32,
                parent: Handle, menu: Handle, instance: Handle, param: Handle,
            ) -> Handle;
            fn DestroyWindow(hwnd: Handle) -> i32;
            fn SendMessageW(hwnd: Handle, msg: u32, w: usize, l: isize) -> isize;
        }
        unsafe extern "system" fn record(hwnd: Handle, msg: u32, w: usize, l: isize, _: usize, _: usize) -> isize {
            if matches!(msg, 0x200 | 0x2a3) {
                SEEN.lock().unwrap().push((msg, l));
                return 0;
            }
            unsafe { DefSubclassProc(hwnd, msg, w, l) }
        }
        let class: Vec<u16> = "STATIC\0".encode_utf16().collect();
        let none = std::ptr::null_mut();
        let seen = || std::mem::take(&mut *SEEN.lock().unwrap());
        unsafe {
            // WS_POPUP, without WS_VISIBLE.
            let hwnd = CreateWindowExW(0, class.as_ptr(), class.as_ptr(), 0x8000_0000, 100, 200, 900, 600, none, none, none, none);
            assert!(!hwnd.is_null());
            // Iced sits below, so it is there first.
            assert_ne!(SetWindowSubclass(hwnd, record, 2, 0), 0);
            assert!(install(hwnd as isize));
            seen();
            let at = |x: isize, y: isize| (y << 16) | x;
            SendMessageW(hwnd, 0xa0, 9, at(930, 220));
            assert_eq!(seen(), [(0x200, at(830, 20))], "the move arrives, inside the window");
            SendMessageW(hwnd, 0x2a3, 0, 0);
            assert!(seen().is_empty(), "Windows says the mouse left. It is still on the button");
            SendMessageW(hwnd, 0x2a2, 0, 0);
            assert_eq!(seen(), [(0x2a3, 0)]);
            // Straight on to Close: only the move counts.
            SendMessageW(hwnd, 0xa0, 9, at(930, 220));
            SendMessageW(hwnd, 0x200, 0, at(880, 20));
            SendMessageW(hwnd, 0x2a2, 0, 0);
            assert_eq!(seen().iter().map(|m| m.0).collect::<Vec<_>>(), [0x200, 0x200]);
            DestroyWindow(hwnd);
        }
    }

    #[repr(C)]
    #[derive(Clone, Copy)]
    struct Placement {
        length: u32,
        flags: u32,
        show: u32,
        points: [i32; 4],
        normal: [i32; 4],
    }
    #[repr(C)]
    struct Screen {
        size: u32,
        whole: [i32; 4],
        work: [i32; 4],
        flags: u32,
    }
    #[link(name = "user32")]
    unsafe extern "system" {
        fn GetWindowPlacement(hwnd: Handle, place: *mut Placement) -> i32;
        fn SetWindowPlacement(hwnd: Handle, place: *const Placement) -> i32;
        fn MonitorFromWindow(hwnd: Handle, flags: u32) -> Handle;
        fn GetMonitorInfoW(screen: Handle, info: *mut Screen) -> i32;
        fn ShowWindow(hwnd: Handle, how: i32) -> i32;
        fn SetWindowDisplayAffinity(hwnd: Handle, how: u32) -> i32;
        fn AllowSetForegroundWindow(process: u32) -> i32;
    }
    #[repr(C)]
    struct Behind {
        flags: u32,
        on: i32,
        region: Handle,
        maximized: i32,
    }
    #[link(name = "user32")]
    unsafe extern "system" {
        fn GetForegroundWindow() -> usize;
        fn SetWindowRgn(hwnd: Handle, region: Handle, redraw: i32) -> i32;
    }
    #[link(name = "gdi32")]
    unsafe extern "system" {
        fn CreateRoundRectRgn(l: i32, t: i32, r: i32, b: i32, w: i32, h: i32) -> Handle;
        fn CreateRectRgn(l: i32, t: i32, r: i32, b: i32) -> Handle;
        fn DeleteObject(thing: Handle) -> i32;
    }
    #[link(name = "dwmapi")]
    unsafe extern "system" {
        fn DwmEnableBlurBehindWindow(hwnd: Handle, how: *const Behind) -> i32;
    }
    static BEFORE: std::sync::Mutex<Option<Placement>> = std::sync::Mutex::new(None);
    /// The screen the island is on, and how often it was found somewhere else.
    static HOME: std::sync::Mutex<(isize, u32)> = std::sync::Mutex::new((0, 0));

    /// With this, Windows uses the transparency of the picture. The round corners become smooth.
    unsafe fn see_through(window: Handle, yes: bool) {
        unsafe {
            let region = CreateRectRgn(0, 0, -1, -1);
            DwmEnableBlurBehindWindow(window, &Behind { flags: 3, on: yes.into(), region, maximized: 0 });
            DeleteObject(region);
        }
    }

    /// Where the island belongs on this screen: at the top, in the middle.
    unsafe fn spot(window: Handle, screen: Handle, (width, height): (f32, f32)) -> [i32; 4] {
        unsafe {
            let mut info = Screen { size: size_of::<Screen>() as u32, whole: [0; 4], work: [0; 4], flags: 0 };
            GetMonitorInfoW(screen, &mut info);
            let scale = GetDpiForWindow(window) as f32 / 96.;
            let (w, h) = ((width * scale).round() as i32, (height * scale).round() as i32);
            [(info.work[0] + info.work[2] - w) / 2, info.work[1] + (8. * scale) as i32, w, h]
        }
    }

    unsafe fn put(window: Handle, screen: Handle, size: (f32, f32)) {
        unsafe {
            let [x, y, w, h] = spot(window, screen, size);
            // HWND_TOPMOST, without taking the keys from another window.
            SetWindowPos(window, -1isize as Handle, x, y, w, h, 0x10 | 0x20);
            // One pixel more than what is drawn, so that this hard edge stays out of sight.
            let round = (56. * GetDpiForWindow(window) as f32 / 96.) as i32;
            SetWindowRgn(window, CreateRoundRectRgn(-1, -1, w + 2, h + 2, round, round), 1);
        }
    }

    /// Turns the window into the island, or back into what it was.
    pub fn island(hwnd: isize, size: Option<(f32, f32)>) {
        const SAME: u32 = 0x1 | 0x2; // SWP_NOSIZE | SWP_NOMOVE
        let window = hwnd as Handle;
        let mut before = BEFORE.lock().unwrap();
        unsafe {
            if let Some(size) = size {
                let mut home = HOME.lock().unwrap();
                if before.is_none() {
                    let mut place = Placement { length: size_of::<Placement>() as u32, flags: 0, show: 0, points: [0; 4], normal: [0; 4] };
                    if GetWindowPlacement(window, &mut place) != 0 {
                        *before = Some(place);
                    }
                    *home = (MonitorFromWindow(window, 2) as isize, 0);
                    if IsZoomed(window) != 0 {
                        ShowWindow(window, 1);
                    }
                    see_through(window, true);
                }
                put(window, home.0 as Handle, size);
            } else if let Some(place) = before.take() {
                SetWindowRgn(window, std::ptr::null_mut(), 1);
                see_through(window, false);
                // HWND_NOTOPMOST
                SetWindowPos(window, -2isize as Handle, 0, 0, 0, 0, SAME | 0x20);
                SetWindowPlacement(window, &place);
            }
        }
    }

    /// Goes to the screen the user is working on, and back to its place after it had to step aside.
    pub fn follow(hwnd: isize, size: (f32, f32)) {
        let window = hwnd as Handle;
        if BEFORE.lock().unwrap().is_none() {
            return;
        }
        let mut home = HOME.lock().unwrap();
        unsafe {
            let front = GetForegroundWindow() as Handle;
            if !front.is_null() && front != window {
                let screen = MonitorFromWindow(front, 2) as isize;
                if screen != home.0 {
                    *home = (screen, 0);
                    return put(window, screen as Handle, size);
                }
            }
            let mut r = Rect::default();
            GetWindowRect(window, &mut r);
            let [x, y, ..] = spot(window, home.0 as Handle, size);
            home.1 = if (r.left, r.top) == (x, y) { 0 } else { home.1 + 1 };
            if home.1 > 2 {
                home.1 = 0;
                put(window, home.0 as Handle, size);
            }
        }
    }

    /// Leaves the window out of screenshots, so that Pilot does not see itself.
    pub fn unseen(hwnd: isize, yes: bool) {
        unsafe {
            SetWindowDisplayAffinity(hwnd as Handle, if yes { 0x11 } else { 0 });
        }
    }

    /// Only the app in front may hand the front to another process.
    pub fn let_others_front() {
        unsafe {
            AllowSetForegroundWindow(u32::MAX);
        }
    }

    #[test]
    #[ignore = "shows a window: run it on a desktop of its own"]
    fn the_island_goes_to_the_top_and_back() {
        #[link(name = "user32")]
        unsafe extern "system" {
            fn CreateWindowExW(
                ex: u32, class: *const u16, title: *const u16, style: u32, x: i32, y: i32, w: i32, h: i32,
                parent: Handle, menu: Handle, instance: Handle, param: Handle,
            ) -> Handle;
            fn DestroyWindow(hwnd: Handle) -> i32;
        }
        let class: Vec<u16> = "STATIC\0".encode_utf16().collect();
        let none = std::ptr::null_mut();
        for large in [false, true] {
            unsafe {
                let hwnd = CreateWindowExW(0, class.as_ptr(), class.as_ptr(), 0x10CF_0000, 100, 120, 900, 600, none, none, none, none);
                ShowWindow(hwnd, if large { 3 } else { 1 });
                let place = || {
                    let mut r = Rect::default();
                    GetWindowRect(hwnd, &mut r);
                    (r.left, r.top, r.right - r.left, r.bottom - r.top)
                };
                let before = place();
                island(hwnd as isize, Some((460., 54.)));
                let top = place();
                assert!(top.1 < 40 && (top.2, top.3) == (460, 54) && IsZoomed(hwnd) == 0, "{top:?}");
                island(hwnd as isize, Some((460., 200.)));
                assert_eq!(place(), (top.0, top.1, 460, 200));
                // Pushed aside, it comes back after a while and not at once.
                SetWindowPos(hwnd, none, 5, 300, 460, 200, 0x14);
                follow(hwnd as isize, (460., 200.));
                assert_eq!(place().0, 5);
                follow(hwnd as isize, (460., 200.));
                follow(hwnd as isize, (460., 200.));
                assert_eq!(place(), (top.0, top.1, 460, 200));
                island(hwnd as isize, None);
                assert_eq!((place(), IsZoomed(hwnd) != 0), (before, large));
                DestroyWindow(hwnd);
            }
        }
    }

    pub fn install(hwnd: isize) -> bool {
        unsafe {
            let handle = hwnd as Handle;
            if SetWindowSubclass(handle, proc, 1, 0) == 0 {
                return false;
            }
            SetWindowPos(handle, std::ptr::null_mut(), 0, 0, 0, 0, 0x37);
            true
        }
    }
}

pub fn install(window: &dyn iced::window::Window) -> bool {
    #[cfg(windows)]
    if let Ok(handle) = window.window_handle()
        && let iced::window::raw_window_handle::RawWindowHandle::Win32(w) = handle.as_raw()
    {
        return native::install(w.hwnd.get());
    }
    false
}

#[cfg(windows)]
fn handle_of(window: &dyn iced::window::Window) -> Option<isize> {
    match window.window_handle().ok()?.as_raw() {
        iced::window::raw_window_handle::RawWindowHandle::Win32(w) => Some(w.hwnd.get()),
        _ => None,
    }
}

pub fn island(window: &dyn iced::window::Window, size: Option<(f32, f32)>) {
    ISLAND.store(size.is_some(), std::sync::atomic::Ordering::Relaxed);
    #[cfg(windows)]
    if let Some(handle) = handle_of(window) {
        native::island(handle, size);
    }
}

pub fn follow(window: &dyn iced::window::Window, size: (f32, f32)) {
    #[cfg(windows)]
    if let Some(handle) = handle_of(window) {
        native::follow(handle, size);
    }
}

pub fn unseen(window: &dyn iced::window::Window, yes: bool) {
    #[cfg(windows)]
    if let Some(handle) = handle_of(window) {
        native::unseen(handle, yes);
    }
}

pub fn let_others_front() {
    #[cfg(all(windows, not(test)))]
    native::let_others_front();
}

pub fn icon() -> Option<iced::window::Icon> {
    let mut bytes = Vec::new();
    for y in -32i32..32 {
        for x in -32i32..32 {
            let r = x * x + y * y;
            let ink = (r <= 24 * 24 && r >= 16 * 16 && !(x > 0 && y.abs() < 9)) || r < 7 * 7;
            let corner = (x.abs() - 16).max(0).pow(2) + (y.abs() - 16).max(0).pow(2);
            bytes.extend_from_slice(if corner > 255 {
                &[0, 0, 0, 0]
            } else if ink {
                &[245, 245, 245, 255]
            } else {
                &[18, 18, 18, 255]
            })
        }
    }
    iced::window::icon::from_rgba(bytes, 64, 64).ok()
}

#[test]
fn caption_regions_scale_without_stealing_buttons() {
    for scale in [96, 120, 144, 192] {
        let dp = |x| x * scale / 96;
        let test = |x, y| hit(dp(x), dp(y), dp(900), dp(650), scale, false);
        assert_eq!(test(400, 20), 2);
        // The menus take clicks. Only the space behind them moves the window.
        assert_eq!(test(12, 20), 1);
        assert_eq!(test(LEFT as i32 - 4, 20), 1);
        assert_eq!(test(LEFT as i32 + 4, 20), 2);
        assert_eq!(test(875, 20), 1);
        assert_eq!(test(830, 20), 9);
        assert_eq!(test(775, 20), 1);
        assert_eq!(test(1, 1), 13);
        assert_eq!(test(898, 648), 17);
        assert_eq!(test(200, 45), 1);
    }
}

/// What the file picker offers: a name and its patterns, each ended by a zero.
pub const IMAGES: &str = "Images\0*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp;*.tiff\0\0";
pub const DOCUMENTS: &str = "Documents, tables and code\0*.pdf;*.docx;*.xlsx;*.pptx;*.csv;*.tsv;*.txt;*.md;*.json;*.wav;*.yaml;*.toml;*.xml;*.py;*.rs;*.js;*.ts;*.html;*.css;*.log\0All files\0*.*\0\0";
pub const MODELS: &str = "Model files\0*.gguf\0\0";
pub const LLAMA: &str = "llama.cpp server\0llama-server.exe\0\0";
pub const WORKFLOWS: &str = "ComfyUI workflows\0*.json\0\0";
pub const EXPORTS: &str = "Exports from ChatGPT or Claude\0*.zip;*.json\0\0";
pub const PLUGINS: &str = "Plugins and skills\0*.zip;*.plugin;*.md\0\0";

#[cfg(windows)]
pub fn choose_file(kinds: &str) -> Option<std::path::PathBuf> {
    use std::os::windows::ffi::OsStringExt;
    #[repr(C)]
    struct OpenFileName {
        size: u32,
        owner: usize,
        instance: usize,
        filter: *const u16,
        custom: *mut u16,
        custom_len: u32,
        index: u32,
        file: *mut u16,
        length: u32,
        filename: *mut u16,
        filename_len: u32,
        directory: *const u16,
        title: *const u16,
        flags: u32,
        offset: u16,
        extension: u16,
        default_ext: *const u16,
        data: usize,
        hook: usize,
        template: usize,
        reserved: usize,
        reserved_word: u32,
        flags_ex: u32,
    }
    #[link(name = "comdlg32")]
    unsafe extern "system" {
        fn GetOpenFileNameW(dialog: *mut OpenFileName) -> i32;
    }
    let filter: Vec<u16> = kinds.encode_utf16().collect();
    let mut buf = vec![0u16; 32768];
    // No filename is supplied by a model. The picker leaves the working directory unchanged.
    let mut dlg: OpenFileName = unsafe { std::mem::zeroed() };
    dlg.size = std::mem::size_of::<OpenFileName>() as u32;
    dlg.filter = filter.as_ptr();
    dlg.file = buf.as_mut_ptr();
    dlg.length = buf.len() as u32;
    dlg.flags = 0x80000 | 0x1000 | 0x800 | 0x8 | 0x4;
    if unsafe { GetOpenFileNameW(&mut dlg) } == 0 {
        return None;
    }
    Some(std::ffi::OsString::from_wide(&buf[..buf.iter().position(|c| *c == 0)?]).into())
}
#[cfg(not(windows))]
pub fn choose_file(_kinds: &str) -> Option<std::path::PathBuf> {
    choose(false)
}

/// The picker of the system: AppleScript on a Mac, Zenity or KDialog on Linux. What was picked is checked where it is used.
#[cfg(not(windows))]
fn choose(folder: bool) -> Option<std::path::PathBuf> {
    let ways: &[(&str, &[&str])] = match (cfg!(target_os = "macos"), folder) {
        (true, true) => &[("osascript", &["-e", "POSIX path of (choose folder)"])],
        (true, false) => &[("osascript", &["-e", "POSIX path of (choose file)"])],
        (false, true) => &[("zenity", &["--file-selection", "--directory"]), ("kdialog", &["--getexistingdirectory", "."])],
        (false, false) => &[("zenity", &["--file-selection"]), ("kdialog", &["--getopenfilename", "."])],
    };
    // The first one that exists answers, also when that is "cancelled".
    let shown = ways.iter().find_map(|(program, args)| std::process::Command::new(program).args(*args).output().ok())?;
    let path = String::from_utf8(shown.stdout).ok()?;
    let path = path.trim_end_matches(['\r', '\n']);
    (shown.status.success() && !path.is_empty()).then(|| path.into())
}

/// Opens a web address in the person's browser.
pub fn browse(url: &str) -> std::io::Result<()> {
    let (program, before): (_, &[&str]) = if cfg!(windows) {
        ("rundll32.exe", &["url.dll,FileProtocolHandler"])
    } else if cfg!(target_os = "macos") {
        ("open", &[])
    } else {
        ("xdg-open", &[])
    };
    std::process::Command::new(program).args(before).arg(url).spawn().map(|_| ())
}

/// The standard Windows folder picker.
#[cfg(windows)]
pub fn choose_folder() -> Option<std::path::PathBuf> {
    use std::{ffi::c_void, os::windows::ffi::OsStringExt, ptr};
    #[repr(C)]
    struct Guid(u32, u16, u16, [u8; 8]);
    const DIALOG: Guid = Guid(0xdc1c5a9c, 0xe88a, 0x4dde, [0xa5, 0xa1, 0x60, 0xf8, 0x2a, 0x20, 0xae, 0xf7]);
    const OPEN: Guid = Guid(0xd57c7288, 0xd4ad, 0x4768, [0xbe, 0x02, 0x9d, 0x96, 0x95, 0x32, 0xd9, 0x60]);
    type Object = *mut *const *const c_void;
    #[link(name = "ole32")]
    unsafe extern "system" {
        fn CoInitializeEx(reserved: *const c_void, mode: u32) -> i32;
        fn CoUninitialize();
        fn CoCreateInstance(class: *const Guid, outer: *const c_void, context: u32, id: *const Guid, out: *mut Object) -> i32;
        fn CoTaskMemFree(memory: *const c_void);
    }
    #[link(name = "user32")]
    unsafe extern "system" {
        fn GetForegroundWindow() -> usize;
        fn GetWindowThreadProcessId(window: usize, process: *mut u32) -> u32;
    }
    // Positions in the interface tables: Release 2, Show 3, SetOptions 9, GetOptions 10, GetResult 20, GetDisplayName 5.
    unsafe {
        let started = CoInitializeEx(ptr::null(), 2) >= 0;
        let mut found = None;
        let mut dialog: Object = ptr::null_mut();
        if CoCreateInstance(&DIALOG, ptr::null(), 1, &OPEN, &mut dialog) >= 0 && !dialog.is_null() {
            let call = |object: Object, index: usize| *(*object).add(index);
            let get: extern "system" fn(Object, *mut u32) -> i32 = std::mem::transmute(call(dialog, 10));
            let set: extern "system" fn(Object, u32) -> i32 = std::mem::transmute(call(dialog, 9));
            let show: extern "system" fn(Object, usize) -> i32 = std::mem::transmute(call(dialog, 3));
            let result: extern "system" fn(Object, *mut Object) -> i32 = std::mem::transmute(call(dialog, 20));
            let mut options = 0;
            get(dialog, &mut options);
            // Folders only, on a real drive, that exist, without changing the working directory.
            set(dialog, options | 0x20 | 0x40 | 0x800 | 0x8);
            // The picker belongs to Core's window, unless another program came to the front.
            let (front, mut process) = (GetForegroundWindow(), 0);
            GetWindowThreadProcessId(front, &mut process);
            let owner = if process == std::process::id() { front } else { 0 };
            let mut item: Object = ptr::null_mut();
            if show(dialog, owner) >= 0 && result(dialog, &mut item) >= 0 && !item.is_null() {
                let name: extern "system" fn(Object, u32, *mut *mut u16) -> i32 = std::mem::transmute(call(item, 5));
                let mut path: *mut u16 = ptr::null_mut();
                if name(item, 0x80058000, &mut path) >= 0 && !path.is_null() {
                    let length = (0..32768).take_while(|i| *path.add(*i) != 0).count();
                    found = Some(std::ffi::OsString::from_wide(std::slice::from_raw_parts(path, length)).into());
                    CoTaskMemFree(path.cast());
                }
                let release: extern "system" fn(Object) -> u32 = std::mem::transmute(call(item, 2));
                release(item);
            }
            let release: extern "system" fn(Object) -> u32 = std::mem::transmute(call(dialog, 2));
            release(dialog);
        }
        if started {
            CoUninitialize();
        }
        found
    }
}
#[cfg(not(windows))]
pub fn choose_folder() -> Option<std::path::PathBuf> {
    choose(true)
}

/// The version of Windows as three numbers. Other systems name only themselves.
#[cfg(windows)]
pub fn system_version() -> String {
    #[repr(C)]
    struct Info {
        size: u32,
        major: u32,
        minor: u32,
        build: u32,
        platform: u32,
        pack: [u16; 128],
    }
    #[link(name = "ntdll")]
    unsafe extern "system" {
        fn RtlGetVersion(info: *mut Info) -> i32;
    }
    let mut info = Info { size: size_of::<Info>() as u32, major: 0, minor: 0, build: 0, platform: 0, pack: [0; 128] };
    // Fills in the structure above, whose size it checks.
    unsafe { RtlGetVersion(&mut info) };
    format!("{}.{}.{}", info.major, info.minor, info.build)
}

#[cfg(not(windows))]
pub fn system_version() -> String {
    String::new()
}
