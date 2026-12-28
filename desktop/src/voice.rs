//! One utterance through the installed Windows desktop speech recognizer.
//! Fixed command, no arguments from conversation content or model output.
use std::sync::{
    Arc,
    atomic::{AtomicBool, Ordering},
};
pub type Cancel = Arc<AtomicBool>;
#[cfg(windows)]
pub async fn listen(cancel: Cancel) -> Result<String, String> {
    run(cancel, false).await
}
#[cfg(windows)]
pub async fn probe() -> Result<String, String> {
    run(Arc::new(AtomicBool::new(false)), true).await
}
#[cfg(not(windows))]
pub async fn probe() -> Result<String, String> {
    Err("Dictation requires Windows.".into())
}
#[cfg(windows)]
async fn run(cancel: Cancel, probe: bool) -> Result<String, String> {
    use std::{
        os::windows::process::CommandExt,
        process::{Command, Stdio},
        time::{Duration, Instant},
    };
    let script = r#"
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Speech
$info=[System.Speech.Recognition.SpeechRecognitionEngine]::InstalledRecognizers() | Select-Object -First 1
if(!$info){exit 3}
$r=[System.Speech.Recognition.SpeechRecognitionEngine]::new($info)
try {
$r.LoadGrammar([System.Speech.Recognition.DictationGrammar]::new())
try {$r.SetInputToDefaultAudioDevice()} catch {exit 4}
if($env:CORE_PROBE_INPUT -eq '1'){[Console]::Write("Recognizer · "+$info.Description+" · Default input opened. No speech captured.");exit 0}
$v=$r.Recognize([TimeSpan]::FromSeconds(7))
if($v){[Console]::Write($v.Text)}
} finally {$r.Dispose()}
"#;
    let unavailable="Local dictation unavailable. Check your default microphone and Windows desktop speech language.".to_string();
    let exe = std::path::PathBuf::from(
        std::env::var_os("SystemRoot").ok_or_else(|| unavailable.clone())?,
    )
    .join("System32/WindowsPowerShell/v1.0/powershell.exe");
    let mut child = Command::new(exe)
        .args(["-NoProfile", "-NonInteractive", "-Command", script])
        .creation_flags(0x08000000)
        .env("CORE_PROBE_INPUT", if probe { "1" } else { "0" })
        .env_remove("CORE_SESSION")
        .env_remove("CORE_MCP_TOKEN")
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(Stdio::null())
        .spawn()
        .map_err(|_| unavailable.clone())?;
    let start = Instant::now();
    loop {
        if cancel.load(Ordering::Acquire) || start.elapsed() > Duration::from_secs(25) {
            let _ = child.kill();
            let _ = child.wait();
            return Err("Dictation stopped.".into());
        }
        if let Ok(Some(status)) = child.try_wait() {
            if !status.success() {
                return Err(match status.code() {Some(3)=>"No Windows desktop recognizer. Install Speech in Windows language options.".into(), Some(4)=>"Cannot open the default microphone. Check Windows Sound input and desktop microphone permissions.".into(), _=>unavailable });
            }
            let output = child.wait_with_output().map_err(|_| unavailable)?;
            let text = String::from_utf8_lossy(&output.stdout).trim().to_owned();
            return if text.is_empty() {
                Err("No speech detected. Try again.".into())
            } else {
                Ok(text)
            };
        }
        tokio::time::sleep(Duration::from_millis(80)).await;
    }
}
#[cfg(not(windows))]
pub async fn listen(_: Cancel) -> Result<String, String> {
    Err("Dictation requires Windows.".into())
}
