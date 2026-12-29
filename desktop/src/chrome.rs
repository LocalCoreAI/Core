//! Keep the OS frame styles for native resizing, snapping and system commands.
//! Only the caption layout moves into the client area.
pub const HEIGHT: f32 = 42.0;
pub const BUTTON: f32 = 48.0;

fn hit(x: i32, y: i32, w: i32, h: i32, dpi: i32, zoom: bool) -> isize {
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
    use std::ffi::c_void;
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
                0x82 => {
                    RemoveWindowSubclass(hwnd, proc, id);
                }
                _ => {}
            }
            DefSubclassProc(hwnd, msg, w, l)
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
        assert_eq!(test(875, 20), 1);
        assert_eq!(test(830, 20), 9);
        assert_eq!(test(775, 20), 1);
        assert_eq!(test(1, 1), 13);
        assert_eq!(test(898, 648), 17);
        assert_eq!(test(200, 45), 1);
    }
}

#[cfg(windows)]
pub fn choose_file(image: bool) -> Option<std::path::PathBuf> {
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
    let filter:Vec<u16>=if image {"Images\0*.png;*.jpg;*.jpeg;*.webp;*.gif;*.bmp;*.tiff\0\0"} else {"Documents, tables and code\0*.pdf;*.docx;*.xlsx;*.pptx;*.csv;*.tsv;*.txt;*.md;*.json;*.wav;*.yaml;*.toml;*.xml;*.py;*.rs;*.js;*.ts;*.html;*.css;*.log\0All files\0*.*\0\0"}.encode_utf16().collect();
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
pub fn choose_file(image: bool) -> Option<std::path::PathBuf> {
    None
}
