//! Watches one screen, up to forty times a second, and keeps the newest picture.
//!
//! The model is far slower than that. The steady look is what tells when a page has stopped moving, so the next step
//! starts as soon as it can and never on a half-drawn window.
use super::{Failure, flash::Recorder, watch};
use std::{
    sync::{
        Mutex,
        atomic::{AtomicBool, AtomicIsize, AtomicU32, Ordering::SeqCst},
    },
    time::{Duration, Instant},
};
use windows::{
    Win32::{
        Foundation::{HWND, RECT},
        Graphics::{
            Direct3D::D3D_DRIVER_TYPE_UNKNOWN,
            Direct3D11::*,
            Dxgi::{Common::DXGI_FORMAT_B8G8R8A8_UNORM, *},
            Gdi::*,
        },
        Storage::Xps::{PRINT_WINDOW_FLAGS, PrintWindow},
    },
    core::Interface,
};

const TICK: Duration = Duration::from_millis(25);
/// How long the screen has to stand still to count as finished.
const QUIET: Duration = Duration::from_millis(170);
const PLAYING: Duration = Duration::from_millis(450);

#[derive(Clone, Default)]
pub struct Picture {
    /// Where it lies on the desktop.
    pub area: RECT,
    pub width: usize,
    pub height: usize,
    /// Blue, green, red, unused.
    pub pixels: Vec<u8>,
}

impl Picture {
    pub fn cut(&self, area: RECT) -> Picture {
        let left = (area.left - self.area.left).clamp(0, self.width as i32) as usize;
        let right = (area.right - self.area.left).clamp(left as i32, self.width as i32) as usize;
        let top = (area.top - self.area.top).clamp(0, self.height as i32) as usize;
        let bottom = (area.bottom - self.area.top).clamp(top as i32, self.height as i32) as usize;
        let mut pixels = Vec::with_capacity((right - left) * (bottom - top) * 4);
        for row in top..bottom {
            let start = (row * self.width + left) * 4;
            pixels.extend_from_slice(&self.pixels[start..start + (right - left) * 4]);
        }
        let corner = (self.area.left + left as i32, self.area.top + top as i32);
        Picture {
            area: RECT { left: corner.0, top: corner.1, right: corner.0 + (right - left) as i32, bottom: corner.1 + (bottom - top) as i32 },
            width: right - left,
            height: bottom - top,
            pixels,
        }
    }

    /// A JPEG no longer than `side`, as the model gets it.
    pub fn jpeg(&self, side: u32) -> Result<(Vec<u8>, u32, u32), Failure> {
        let rgb: Vec<u8> = self.pixels.chunks_exact(4).flat_map(|p| [p[2], p[1], p[0]]).collect();
        let full = image::RgbImage::from_raw(self.width as u32, self.height as u32, rgb).ok_or("The screen could not be read.")?;
        let share = (f64::from(side) / self.width.max(self.height).max(1) as f64).min(1.);
        let size = |n: usize| ((n as f64 * share).round() as u32).max(1);
        let small = if share < 1. { image::imageops::thumbnail(&full, size(self.width), size(self.height)) } else { full };
        let mut out = Vec::new();
        image::codecs::jpeg::JpegEncoder::new_with_quality(&mut out, 82)
            .encode_image(&small)
            .map_err(|_| "The picture could not be packed.")?;
        Ok((out, small.width(), small.height()))
    }

    /// How much of the picture differs, from a grid of samples. A blinking cursor stays far below any limit used here.
    pub fn differs(&self, other: &Picture) -> f32 {
        if self.width != other.width || self.height != other.height || self.pixels.len() != other.pixels.len() {
            return 1.;
        }
        let (mut all, mut changed) = (0u32, 0u32);
        for row in (0..self.height).step_by(6) {
            for at in (0..self.width).step_by(6).map(|x| (row * self.width + x) * 4) {
                all += 1;
                let far = |i: usize| self.pixels[at + i].abs_diff(other.pixels[at + i]) > 12;
                changed += u32::from(far(0) || far(1) || far(2));
            }
        }
        changed as f32 / all.max(1) as f32
    }
    /// Whether the few pixels around a place on the screen look different.
    pub fn differs_at(&self, other: &Picture, (x, y): (i32, i32)) -> bool {
        let near = RECT { left: x - 14, top: y - 14, right: x + 14, bottom: y + 14 };
        let (now, last) = (self.cut(near), other.cut(near));
        let changed = now.pixels.chunks_exact(4).zip(last.pixels.chunks_exact(4)).filter(|(a, b)| (0..3).any(|i| a[i].abs_diff(b[i]) > 24)).count();
        now.pixels.len() != last.pixels.len() || changed > 40
    }
}

struct Sight {
    picture: Picture,
    moved: Instant,
    /// Since when it has moved without a pause.
    restless: Instant,
    looks: u32,
    since: Instant,
}

static SIGHT: Mutex<Option<Sight>> = Mutex::new(None);
/// What lit up in the window being worked in.
static FLASHES: Mutex<Option<Recorder>> = Mutex::new(None);
/// On a hidden desktop there is no screen, only this window.
static WINDOW: AtomicIsize = AtomicIsize::new(0);
static SCREEN: AtomicIsize = AtomicIsize::new(0);
static ON: AtomicBool = AtomicBool::new(false);
static RATE: AtomicU32 = AtomicU32::new(0);

pub fn begin() {
    if ON.swap(true, SeqCst) {
        return;
    }
    if super::hidden() {
        std::thread::spawn(|| {
            while ON.load(SeqCst) {
                let window = WINDOW.load(SeqCst);
                if window != 0 && let Ok(picture) = printed(HWND(window as _)) {
                    record(&picture);
                }
                std::thread::sleep(TICK);
            }
        });
        return;
    }
    *SIGHT.lock().unwrap() = None;
    std::thread::spawn(|| {
        let mut source: Option<(isize, Source)> = None;
        while ON.load(SeqCst) {
            let started = Instant::now();
            let screen = SCREEN.load(SeqCst);
            if screen == 0 {
                std::thread::sleep(TICK);
                continue;
            }
            if source.as_ref().is_none_or(|(at, _)| *at != screen) {
                source = Some((screen, Source::new(HMONITOR(screen as _))));
                *SIGHT.lock().unwrap() = None;
            }
            match source.as_mut().unwrap().1.next() {
                Ok(picture) => note(picture),
                Err(_) => {
                    // The screen was locked, turned off or changed its size.
                    source = None;
                    std::thread::sleep(Duration::from_millis(200));
                }
            }
            std::thread::sleep(TICK.saturating_sub(started.elapsed()));
        }
    });
}

pub fn rest() {
    ON.store(false, SeqCst);
    *FLASHES.lock().unwrap() = None;
    // The pictures are not kept once the work is over.
    *SIGHT.lock().unwrap() = None;
}

pub fn rate() -> u32 {
    RATE.load(SeqCst)
}

fn record(picture: &Picture) {
    if let Some(recorder) = FLASHES.lock().unwrap().as_mut() {
        recorder.see(picture, Instant::now());
    }
}

/// The recorder for this part of the screen.
pub fn flashes<T>(view: RECT, ask: impl FnOnce(&mut Recorder) -> T) -> T {
    let mut recorder = FLASHES.lock().unwrap();
    let recorder = recorder.get_or_insert_default();
    recorder.aim(view);
    ask(recorder)
}

/// Waits for something to light up and go back, and until it is over. Without any, until nothing has moved for a while.
pub fn stare(view: RECT, most: Duration) -> Result<(), Failure> {
    let started = Instant::now();
    while started.elapsed() < most {
        watch::pause(25)?;
        let (still, lit) = flashes(view, |r| (r.quiet().unwrap_or_default(), !r.flashes().is_empty()));
        // One light after another comes within a second.
        let enough = Duration::from_millis(if lit { 800 } else { 2200 });
        if still > enough && started.elapsed() > enough.min(Duration::from_millis(1500)) {
            break;
        }
    }
    Ok(())
}

fn note(picture: Option<Picture>) {
    let mut sight = SIGHT.lock().unwrap();
    let now = Instant::now();
    match (sight.as_mut(), picture) {
        (Some(sight), picture) => {
            if let Some(picture) = picture {
                if picture.differs(&sight.picture) > 0.002 {
                    if now - sight.moved > QUIET {
                        sight.restless = now;
                    }
                    sight.moved = now;
                }
                sight.picture = picture;
            }
            sight.looks += 1;
            let passed = now - sight.since;
            if passed > Duration::from_secs(1) {
                RATE.store((sight.looks as f32 / passed.as_secs_f32()).round() as u32, SeqCst);
                (sight.looks, sight.since) = (0, now);
            }
        }
        (None, Some(picture)) => *sight = Some(Sight { picture, moved: now, restless: now, looks: 1, since: now }),
        (None, None) => {}
    }
    // Also when nothing changed: only then is a color known to have stayed.
    if let Some(sight) = sight.as_ref() {
        record(&sight.picture);
    }
}

/// Points the eyes at the screen this window is on, and waits for its first picture.
pub fn watch_window(window: HWND) -> Result<RECT, Failure> {
    let screen = unsafe { MonitorFromWindow(window, MONITOR_DEFAULTTOPRIMARY) };
    let area = area_of(screen);
    if super::hidden() {
        WINDOW.store(window.0 as isize, SeqCst);
        return Ok(area);
    }
    if SCREEN.swap(screen.0 as isize, SeqCst) != screen.0 as isize {
        *SIGHT.lock().unwrap() = None;
    }
    watch::frame(area);
    for _ in 0..150 {
        if SIGHT.lock().unwrap().as_ref().is_some_and(|s| s.picture.area == area) {
            return Ok(area);
        }
        watch::pause(20)?;
    }
    Err("The screen could not be captured.".into())
}

pub fn picture(window: HWND) -> Result<Picture, Failure> {
    if super::hidden() {
        return printed(window);
    }
    SIGHT.lock().unwrap().as_ref().map(|s| s.picture.clone()).ok_or_else(|| "The screen could not be captured.".into())
}

/// Returns as soon as the screen stands still. False: it was still moving when the time was up.
pub fn settle(most: Duration) -> bool {
    let started = Instant::now();
    if super::hidden() {
        std::thread::sleep(Duration::from_millis(150));
        return true;
    }
    // With a video somewhere on the screen it never becomes quiet. Then there is nothing to wait for but the click itself.
    let playing = SIGHT.lock().unwrap().as_ref().is_some_and(|s| plays(s.restless, s.moved, started));
    let most = if playing { most.min(PLAYING) } else { most };
    // What a click causes takes a moment to appear at all.
    std::thread::sleep(Duration::from_millis(90));
    while started.elapsed() < most && !watch::stopped() {
        if SIGHT.lock().unwrap().as_ref().is_some_and(|s| s.moved.elapsed() > QUIET) {
            return true;
        }
        std::thread::sleep(Duration::from_millis(15));
    }
    playing
}

/// Whether the screen moved for longer than a click can explain, and still does.
fn plays(restless: Instant, moved: Instant, now: Instant) -> bool {
    now - moved < QUIET && now - restless > Duration::from_millis(900)
}

pub fn area_of(screen: HMONITOR) -> RECT {
    let mut info = MONITORINFO { cbSize: size_of::<MONITORINFO>() as u32, ..Default::default() };
    let _ = unsafe { GetMonitorInfoW(screen, &mut info) };
    info.rcMonitor
}

/// The graphics card hands over finished pictures. Where it does not, Windows copies the screen the old way.
enum Source {
    Card { context: ID3D11DeviceContext, copy: IDXGIOutputDuplication, still: ID3D11Texture2D, area: RECT },
    Copy(RECT),
}

impl Source {
    fn new(screen: HMONITOR) -> Self {
        unsafe { Self::card(screen) }.unwrap_or_else(|_| Source::Copy(area_of(screen)))
    }

    unsafe fn card(screen: HMONITOR) -> windows::core::Result<Self> {
        unsafe {
            let factory: IDXGIFactory1 = CreateDXGIFactory1()?;
            let mut n = 0;
            while let Ok(adapter) = factory.EnumAdapters1(n) {
                n += 1;
                let mut m = 0;
                while let Ok(output) = adapter.EnumOutputs(m) {
                    m += 1;
                    if output.GetDesc()?.Monitor != screen {
                        continue;
                    }
                    let (mut device, mut context) = (None, None);
                    D3D11CreateDevice(&adapter, D3D_DRIVER_TYPE_UNKNOWN, None, D3D11_CREATE_DEVICE_BGRA_SUPPORT, None, D3D11_SDK_VERSION, Some(&mut device), None, Some(&mut context))?;
                    let (device, context) = (device.unwrap(), context.unwrap());
                    let copy = output.cast::<IDXGIOutput1>()?.DuplicateOutput(&device)?;
                    let area = area_of(screen);
                    let shape = copy.GetDesc();
                    // A turned screen arrives unturned. The plain copy gets it right.
                    if shape.ModeDesc.Width as i32 != area.right - area.left || shape.Rotation.0 > 1 {
                        return Err(windows::core::Error::empty());
                    }
                    let mut still = None;
                    device.CreateTexture2D(
                        &D3D11_TEXTURE2D_DESC {
                            Width: shape.ModeDesc.Width,
                            Height: shape.ModeDesc.Height,
                            MipLevels: 1,
                            ArraySize: 1,
                            Format: DXGI_FORMAT_B8G8R8A8_UNORM,
                            SampleDesc: Common::DXGI_SAMPLE_DESC { Count: 1, Quality: 0 },
                            Usage: D3D11_USAGE_STAGING,
                            CPUAccessFlags: D3D11_CPU_ACCESS_READ.0 as u32,
                            ..Default::default()
                        },
                        None,
                        Some(&mut still),
                    )?;
                    return Ok(Source::Card { context, copy, still: still.unwrap(), area });
                }
            }
            Err(windows::core::Error::empty())
        }
    }

    /// None: nothing on the screen has changed.
    fn next(&mut self) -> windows::core::Result<Option<Picture>> {
        match self {
            Source::Copy(area) => copied(*area).map(Some),
            Source::Card { context, copy, still, area } => unsafe {
                let (mut info, mut found) = (DXGI_OUTDUPL_FRAME_INFO::default(), None);
                match copy.AcquireNextFrame(20, &mut info, &mut found) {
                    Err(error) if error.code() == DXGI_ERROR_WAIT_TIMEOUT => return Ok(None),
                    Err(error) => return Err(error),
                    Ok(()) => {}
                }
                let picture = (|| {
                    // Only the mouse pointer moved.
                    if info.LastPresentTime == 0 {
                        return Ok(None);
                    }
                    let texture: ID3D11Texture2D = found.ok_or_else(windows::core::Error::empty)?.cast()?;
                    context.CopyResource(&*still, &texture);
                    let mut map = D3D11_MAPPED_SUBRESOURCE::default();
                    context.Map(&*still, 0, D3D11_MAP_READ, 0, Some(&mut map))?;
                    let (width, height) = ((area.right - area.left) as usize, (area.bottom - area.top) as usize);
                    let mut pixels = Vec::with_capacity(width * height * 4);
                    for row in 0..height {
                        pixels.extend_from_slice(std::slice::from_raw_parts(map.pData.cast::<u8>().add(row * map.RowPitch as usize), width * 4));
                    }
                    context.Unmap(&*still, 0);
                    Ok(Some(Picture { area: *area, width, height, pixels }))
                })();
                let _ = copy.ReleaseFrame();
                picture
            },
        }
    }
}

fn copied(area: RECT) -> windows::core::Result<Picture> {
    drawn(area, |target| unsafe {
        let screen = GetDC(None);
        let done = BitBlt(target, 0, 0, area.right - area.left, area.bottom - area.top, screen, area.left, area.top, SRCCOPY).is_ok();
        ReleaseDC(None, screen);
        done
    })
}

fn printed(window: HWND) -> Result<Picture, Failure> {
    let mut area = RECT::default();
    let _ = unsafe { windows::Win32::UI::WindowsAndMessaging::GetWindowRect(window, &mut area) };
    // 2: also what the graphics card draws.
    drawn(area, |target| unsafe { PrintWindow(window, target, PRINT_WINDOW_FLAGS(2)).as_bool() })
        .map_err(|_| "The window could not be captured.".into())
}

fn drawn(area: RECT, draw: impl FnOnce(HDC) -> bool) -> windows::core::Result<Picture> {
    let (width, height) = (area.right - area.left, area.bottom - area.top);
    if width < 1 || height < 1 {
        return Err(windows::core::Error::empty());
    }
    unsafe {
        let screen = GetDC(None);
        let target = CreateCompatibleDC(screen);
        let bitmap = CreateCompatibleBitmap(screen, width, height);
        let before = SelectObject(target, bitmap);
        let fine = draw(target);
        SelectObject(target, before);
        let mut pixels = vec![0; (width * height * 4) as usize];
        let mut info = BITMAPINFO {
            bmiHeader: BITMAPINFOHEADER { biSize: size_of::<BITMAPINFOHEADER>() as u32, biWidth: width, biHeight: -height, biPlanes: 1, biBitCount: 32, ..Default::default() },
            ..Default::default()
        };
        let rows = GetDIBits(target, bitmap, 0, height as u32, Some(pixels.as_mut_ptr().cast()), &mut info, DIB_RGB_COLORS);
        let _ = DeleteObject(bitmap);
        let _ = DeleteDC(target);
        ReleaseDC(None, screen);
        if !fine || rows == 0 {
            return Err(windows::core::Error::empty());
        }
        Ok(Picture { area, width: width as usize, height: height as usize, pixels })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    fn plain(width: usize, height: usize) -> Picture {
        Picture { area: RECT { left: -(width as i32), top: 0, right: 0, bottom: height as i32 }, width, height, pixels: vec![90; width * height * 4] }
    }

    #[test]
    fn a_video_is_told_from_the_effect_of_a_click() {
        let now = Instant::now();
        let ago = |ms| now - Duration::from_millis(ms);
        assert!(plays(ago(5_000), ago(20), now));
        assert!(!plays(ago(300), ago(20), now), "a menu that opens");
        assert!(!plays(ago(5_000), ago(400), now), "a video that has ended");
    }

    #[test]
    fn a_cut_keeps_its_place_and_stays_inside() {
        let mut whole = plain(100, 50);
        whole.pixels[(20 * 100 + 30) * 4] = 7;
        let part = whole.cut(RECT { left: -70, top: 20, right: 40, bottom: 400 });
        assert_eq!((part.width, part.height, part.area.left, part.area.top), (70, 30, -70, 20));
        assert_eq!(part.pixels[0], 7);
        let (bytes, w, h) = whole.jpeg(50).unwrap();
        assert_eq!((w, h, &bytes[..2]), (50, 25, &[0xff, 0xd8][..]));
        assert_eq!(whole.cut(RECT { left: 500, top: 0, right: 600, bottom: 10 }).width, 0);
    }

    #[test]
    #[ignore = "copies the real screen for two seconds and keeps nothing"]
    fn the_screen_is_seen_often_enough() {
        begin();
        let desk = unsafe { windows::Win32::UI::WindowsAndMessaging::GetDesktopWindow() };
        watch_window(desk).unwrap();
        std::thread::sleep(Duration::from_millis(2300));
        let started = Instant::now();
        let seen = picture(desk).unwrap();
        println!("{} a second, {}x{}, picture ready in {:?}", rate(), seen.width, seen.height, started.elapsed());
        assert!(rate() >= 30 && seen.pixels.iter().any(|p| *p != 0));
        rest();
    }

    #[test]
    fn a_blinking_cursor_is_not_movement() {
        let before = plain(1200, 800);
        let mut after = before.clone();
        for row in 100..120 {
            after.pixels[(row * 1200 + 60) * 4..(row * 1200 + 62) * 4].fill(255);
        }
        assert!(after.differs(&before) < 0.002);
        for row in 0..100 {
            after.pixels[row * 1200 * 4..(row * 1200 + 300) * 4].fill(255);
        }
        assert!(after.differs(&before) > 0.002);
    }
}
