param(
 [Parameter(Mandatory)][string]$RuntimeZip,
 [string]$ISCC="ISCC.exe",
 [string]$Output="$PSScriptRoot\dist",
 [switch]$Offline
)
$ErrorActionPreference="Stop"
Set-Location $PSScriptRoot
if((Get-FileHash -LiteralPath $RuntimeZip).Hash -ne (Get-Content installer\runtime.sha256 -Raw).Trim()){throw 'Runtime archive checksum mismatch'}
$version=[regex]::Match((Get-Content desktop\Cargo.toml -Raw),'(?m)^version = "(.+?)"').Groups[1].Value
$fileVersion=[regex]::Match((Get-Content desktop\Core.rc -Raw),'FILEVERSION ([\d,]+)').Groups[1].Value.Replace(',','.')
if(!$version -or !$fileVersion){throw 'Version not found'}
$env:CARGO_ENCODED_RUSTFLAGS="--remap-path-prefix=$HOME=/build"
$flags=@("build","--locked","--release")
if($Offline){$flags+="--offline"}
cargo @flags
if($LASTEXITCODE){throw 'Desktop build failed'}
$target=if($env:CARGO_TARGET_DIR){$env:CARGO_TARGET_DIR}else{"target"}
$Output=(New-Item -ItemType Directory -Force $Output).FullName
$payload=Join-Path $Output 'Core'
if(Test-Path $payload){throw 'Choose a new output directory.'}
New-Item -ItemType Directory $payload | Out-Null
& "$env:SystemRoot\System32\tar.exe" -xf $RuntimeZip -C $payload
if($LASTEXITCODE){throw 'Runtime extraction failed'}
Copy-Item "$target\release\core-desktop.exe" "$payload\Core.exe"
Copy-Item runtime.py,requirements*.txt,installer\Welcome.txt -Destination $payload
Copy-Item installer\notices\* -Destination "$payload\notices" -Recurse
Copy-Item Cargo.lock -Destination "$payload\notices\Cargo.lock" -Force
New-Item -ItemType Directory "$payload\backend" | Out-Null
Copy-Item backend\*.py,backend\*.txt -Destination "$payload\backend"
$check=Start-Process "$payload\Core.exe" -ArgumentList '--check-install' -WorkingDirectory $payload -WindowStyle Hidden -Wait -PassThru
if($check.ExitCode -ne 0){throw "Core installation check failed with code $($check.ExitCode)"}
& $ISCC "/DPayload=$payload" "/DDest=$Output" "/DVersion=$version" "/DFileVersion=$fileVersion" installer\Core.iss
if($LASTEXITCODE){throw 'Installer compile failed'}
Get-ChildItem "$Output\Core-Setup*.exe" | ForEach-Object {
 "$((Get-FileHash $_).Hash.ToLower())  $($_.Name)"|Set-Content "$($_.FullName).sha256" -Encoding ascii
}
