//! Only paths returned by the interactive image picker reach this local OCR task.
#[cfg(windows)]
pub fn read_image(path: std::path::PathBuf) -> Result<String, String> {
    use std::{os::windows::process::CommandExt, process::Command};
    if path.to_string_lossy().starts_with(r"\\")
        || !std::fs::symlink_metadata(&path).is_ok_and(|m| m.is_file() && m.len() <= 20_000_000)
    {
        return Err("Choose a local image up to 20 MB.".into());
    }
    let script = r#"
$ErrorActionPreference='Stop'
[Console]::OutputEncoding=[Text.UTF8Encoding]::new($false)
Add-Type -AssemblyName System.Runtime.WindowsRuntime
$asTask=[System.WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { $_.Name -eq 'AsTask' -and $_.IsGenericMethod -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' } | Select-Object -First 1
function Resolve-OcrOperation($op, $type) {
    $task=$asTask.MakeGenericMethod($type).Invoke($null,@($op))
    if (!$task.Wait(15000)) {throw 'Timeout'}
    $task.Result
}
$engine=[Windows.Media.Ocr.OcrEngine,Windows.Foundation,ContentType=WindowsRuntime]::TryCreateFromUserProfileLanguages()
if (!$engine) {exit 3}
$file=Resolve-OcrOperation ([Windows.Storage.StorageFile,Windows.Storage,ContentType=WindowsRuntime]::GetFileFromPathAsync($env:CORE_OCR_FILE.Replace('/', '\'))) ([Windows.Storage.StorageFile])
$stream=Resolve-OcrOperation ($file.OpenReadAsync()) ([Windows.Storage.Streams.IRandomAccessStreamWithContentType,Windows.Storage.Streams,ContentType=WindowsRuntime])
$decoder=Resolve-OcrOperation ([Windows.Graphics.Imaging.BitmapDecoder,Windows.Graphics.Imaging,ContentType=WindowsRuntime]::CreateAsync($stream)) ([Windows.Graphics.Imaging.BitmapDecoder])
if ($decoder.PixelWidth -gt [Windows.Media.Ocr.OcrEngine]::MaxImageDimension -or $decoder.PixelHeight -gt [Windows.Media.Ocr.OcrEngine]::MaxImageDimension) {exit 4}
$bitmap=Resolve-OcrOperation ($decoder.GetSoftwareBitmapAsync([Windows.Graphics.Imaging.BitmapPixelFormat]::Bgra8,[Windows.Graphics.Imaging.BitmapAlphaMode]::Premultiplied)) ([Windows.Graphics.Imaging.SoftwareBitmap,Windows.Graphics.Imaging,ContentType=WindowsRuntime])
$result=Resolve-OcrOperation ($engine.RecognizeAsync($bitmap)) ([Windows.Media.Ocr.OcrResult,Windows.Foundation,ContentType=WindowsRuntime])
[Console]::Write(($result.Lines | ForEach-Object { $_.Text }) -join [Environment]::NewLine)
"#;
    let exe =
        std::path::PathBuf::from(std::env::var_os("SystemRoot").ok_or("Windows unavailable")?)
            .join(r"System32\WindowsPowerShell\v1.0\powershell.exe");
    let out = Command::new(exe)
        .args(["-NoProfile", "-NonInteractive", "-Command", script])
        .env("CORE_OCR_FILE", path)
        .creation_flags(0x08000000)
        .output()
        .map_err(|_| "Windows OCR unavailable")?;
    let text = String::from_utf8_lossy(&out.stdout).trim().to_owned();
    match out.status.code() {
        Some(0) if !text.is_empty() => Ok(text),
        Some(0) => Err("No text detected in this image.".into()),
        Some(4) => Err("Image dimensions exceed the Windows OCR limit.".into()),
        _ => Err(
            "Could not read this image. Check the image format and installed Windows OCR language."
                .into(),
        ),
    }
}
#[cfg(not(windows))]
pub fn read_image(_: std::path::PathBuf) -> Result<String, String> {
    Err("Image text recognition needs Windows.".into())
}
