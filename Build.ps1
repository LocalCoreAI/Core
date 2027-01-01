param(
 [Parameter(Mandatory)][string]$RuntimeZip,
 [string]$ISCC="ISCC.exe",
 [string]$Output="$PSScriptRoot\dist",
 [string]$VisionReader,
 [string]$GpuVisionReader,
 [string]$PdfReader,
 [switch]$Offline
)
$ErrorActionPreference="Stop"
Set-Location $PSScriptRoot
if((Get-FileHash -LiteralPath $RuntimeZip).Hash -ne (Get-Content installer\runtime.sha256 -Raw).Trim()){throw 'Runtime archive checksum mismatch'}
if($PdfReader -and (Get-FileHash -LiteralPath $PdfReader).Hash -ne (Get-Content installer\pdf-reader.sha256 -Raw).Trim()){throw 'PDF reader checksum mismatch'}
if($VisionReader -and !(Test-Path -LiteralPath $VisionReader -PathType Leaf)){throw 'Image reader not found'}
if($GpuVisionReader -and !($VisionReader -and (Test-Path -LiteralPath $GpuVisionReader -PathType Leaf))){throw 'The image reader for the graphics card was not found, or the one for the processor is missing'}
$version=[regex]::Match((Get-Content desktop\Cargo.toml -Raw),'(?m)^version = "(.+?)"').Groups[1].Value
$fileVersion=[regex]::Match((Get-Content desktop\Core.rc -Raw),'FILEVERSION ([\d,]+)').Groups[1].Value.Replace(',','.')
if(!$version -or !$fileVersion){throw 'Version not found'}
# The C runtime goes into Core.exe. Without it, Core only starts on PCs that have the Visual C++ package.
$env:CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$HOME=/build"+[char]0x1f+"-Ctarget-feature=+crt-static"
$flags=@("build","--locked","--release")
if($Offline){$flags+="--offline"}
$env:CORE_RELEASE="1"
cargo @flags
Remove-Item Env:CORE_RELEASE
if($LASTEXITCODE){throw 'Desktop build failed'}
$target=if($env:CARGO_TARGET_DIR){$env:CARGO_TARGET_DIR}else{"target"}
$Output=(New-Item -ItemType Directory -Force $Output).FullName
$payload=Join-Path $Output 'Core'
if(Test-Path $payload){throw 'Choose a new output directory.'}
New-Item -ItemType Directory $payload | Out-Null
& "$env:SystemRoot\System32\tar.exe" -xf $RuntimeZip -C $payload
if($LASTEXITCODE){throw 'Runtime extraction failed'}
Copy-Item "$target\release\core-desktop.exe" "$payload\Core.exe"
if([Text.Encoding]::ASCII.GetString([IO.File]::ReadAllBytes("$payload\Core.exe")) -match '(?i)(vcruntime|msvcp)\d+\w*\.dll'){throw "Core.exe still needs $($Matches[0])"}
Copy-Item LICENSE,NOTICE,runtime.py,requirements*.txt,installer\Welcome.txt -Destination $payload
Copy-Item installer\notices\* -Destination "$payload\notices" -Recurse
Copy-Item Cargo.lock -Destination "$payload\notices\Cargo.lock" -Force
New-Item -ItemType Directory "$payload\backend" | Out-Null
Copy-Item backend\*.py,backend\*.txt -Destination "$payload\backend"
if($VisionReader){
 New-Item -ItemType Directory "$payload\vision" | Out-Null
 Copy-Item -LiteralPath $VisionReader "$payload\vision\strata-vision.exe"
 if($GpuVisionReader){Copy-Item -LiteralPath $GpuVisionReader "$payload\vision\strata-vision-hip.exe"}
}else{Write-Warning 'Building without -VisionReader. This Setup cannot add image support.'}
if($PdfReader){
 & "$env:SystemRoot\System32\tar.exe" -xf $PdfReader -C "$payload\runtime\Lib\site-packages"
 if($LASTEXITCODE){throw 'PDF reader extraction failed'}
}else{Write-Warning 'Building without -PdfReader. This Setup cannot read PDF files.'}
$check=Start-Process "$payload\Core.exe" -ArgumentList '--check-install' -WorkingDirectory $payload -WindowStyle Hidden -Wait -PassThru
if($check.ExitCode -ne 0){throw "Core installation check failed with code $($check.ExitCode)"}
& $ISCC "/DPayload=$payload" "/DDest=$Output" "/DVersion=$version" "/DFileVersion=$fileVersion" installer\Core.iss
if($LASTEXITCODE){throw 'Installer compile failed'}
Get-ChildItem "$Output\Core-Setup*.exe" | ForEach-Object {
 "$((Get-FileHash $_).Hash.ToLower())  $($_.Name)"|Set-Content "$($_.FullName).sha256" -Encoding ascii
}
