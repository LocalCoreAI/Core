#![cfg_attr(all(windows, not(debug_assertions)), windows_subsystem = "windows")]

mod app;
mod assist;
mod bridge;
mod chrome;
mod cloud;
mod extras;
mod day;
mod domain;
mod flight;
mod greetings;
mod math;
mod model_file;
mod ocr;
mod pictures;
mod report;
#[cfg(windows)]
mod pilot;
mod sources;
mod space;
mod sse;
mod steps;
mod studio;
mod update;
mod view;
mod work;

use iced::{Font, Size, window};

fn main() -> iced::Result {
    #[cfg(windows)]
    if std::env::args_os().nth(1).is_some_and(|s| s == "--pilot") {
        pilot::run();
    }
    let check = std::env::args_os()
        .nth(1)
        .is_some_and(|s| s == "--check-install");
    #[cfg(windows)]
    if check
        || std::env::var_os("CORE_SESSION").is_none()
        || std::env::var_os("WORKBENCH_DESKTOP_URL").is_none()
    {
        use std::os::windows::process::CommandExt;
        let exe = std::env::current_exe().expect("Core installation path");
        let root = exe.parent().unwrap();
        let bundle = if root.join("runtime/python.exe").is_file() {
            root.to_path_buf()
        } else {
            root.join("release/Core")
        };
        let skip_engine = std::env::args_os().any(|arg| arg == "--no-engine");
        for attempt in 0..2 {
            let mut launcher = std::process::Command::new(bundle.join("runtime/python.exe"));
            if skip_engine {
                launcher
                    .env("CORE_MANAGED", "0")
                    .env("ICED_BACKEND", "tiny-skia");
            }
            let result = launcher
                .args(["-I", "-B"])
                .arg(bundle.join("runtime.py"))
                .args(check.then_some("--check-install"))
                .current_dir(&bundle)
                .env_remove("WORKBENCH_DESKTOP_URL")
                .env_remove("CORE_SESSION")
                .creation_flags(0x08000000)
                .status();
            if check {
                std::process::exit(result.ok().and_then(|s| s.code()).unwrap_or(10));
            }
            match result {
                Ok(status) if status.success() => {
                    update::launch_pending();
                    return Ok(());
                }
                Ok(status) if status.code() == Some(2) => return Ok(()),
                Ok(_) if attempt == 0 => std::thread::sleep(std::time::Duration::from_secs(2)),
                _ => break,
            }
        }
        #[link(name = "user32")]
        unsafe extern "system" {
            fn MessageBoxW(hwnd: usize, body: *const u16, title: *const u16, style: u32) -> i32;
        }
        let message: Vec<_> =
            "Core could not start. Run the Core Alpha installer again to repair missing app files."
                .encode_utf16()
                .chain([0])
                .collect();
        let title: Vec<_> = "Core".encode_utf16().chain([0]).collect();
        unsafe {
            MessageBoxW(0, message.as_ptr(), title.as_ptr(), 16);
        }
        return Ok(());
    }
    #[cfg(not(windows))]
    if !check && std::env::var_os("CORE_SESSION").is_none() {
        eprintln!("Start Core with tools/run.sh, which also starts its service.");
        std::process::exit(2);
    }
    if std::env::args_os()
        .nth(1)
        .is_some_and(|s| s == "--check-client")
    {
        let rt = tokio::runtime::Builder::new_current_thread()
            .enable_all()
            .build()
            .unwrap();
        let ok = rt.block_on(async {
            let Ok(url) = std::env::var("WORKBENCH_DESKTOP_URL") else {
                return false;
            };
            let Ok(client) = bridge::Bridge::new(&url) else {
                return false;
            };
            client.pulse(false).await.is_ok()
                && client.conversations().await.is_ok_and(|c| c.is_empty())
                && client.tools().await.is_ok_and(|tools| {
                    tools
                        .iter()
                        .any(|t| t.name == "python" && t.unavailable.is_none())
                })
        });
        std::process::exit(if ok { 0 } else { 12 });
    }
    if std::env::var_os("CORE_OWNER_PIPE").is_some() {
        std::thread::spawn(|| {
            use std::io::Read;
            let _ = std::io::stdin().read(&mut [0u8]);
            std::process::exit(1);
        });
    }
    report::watch();
    let _ = tracing_subscriber::fmt().with_ansi(false).try_init();
    iced::application(app::CoreApp::boot, app::CoreApp::update, view::render)
        .title("Core")
        .subscription(app::CoreApp::subscription)
        .theme(app::CoreApp::theme)
        .style(app::CoreApp::style)
        .default_font(if cfg!(windows) {
            Font::with_name("Segoe UI")
        } else {
            Font::DEFAULT
        })
        .window(window::Settings {
            size: Size::new(1190.0, 770.0),
            min_size: Some(Size::new(520.0, 500.0)),
            exit_on_close_request: false,
            icon: chrome::icon(),
            ..window::Settings::default()
        })
        .run()
}
