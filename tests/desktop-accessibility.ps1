# Run with the path of a built Core.exe. Exercise a new isolated profile only.
param([Parameter(Mandatory)][string]$Executable)
$ErrorActionPreference='Stop'
$exe=(Resolve-Path -LiteralPath $Executable).Path
$dir=Join-Path ([IO.Path]::GetTempPath()) ("CoreAccessibility-"+[guid]::NewGuid())
New-Item -ItemType Directory $dir | Out-Null
$old=@{}
foreach($key in @("CORE_DATA","LOCALAPPDATA","WORKBENCH_DB","CORE_MANAGED")){
    $old[$key]=[Environment]::GetEnvironmentVariable($key)
}
$child=$null
try {
    $env:CORE_DATA=$dir
    $env:LOCALAPPDATA=$dir
    $env:WORKBENCH_DB=Join-Path $dir "scratch.sqlite3"
    $env:CORE_MANAGED="0"
    Add-Type -AssemblyName UIAutomationClient
    Add-Type -AssemblyName UIAutomationTypes
    $start=Get-Date
    $app=Start-Process -FilePath $exe -ArgumentList '--no-engine' -WorkingDirectory (Split-Path $exe) -WindowStyle Hidden -PassThru
    for($i=0;$i -lt 40;$i++){
        Start-Sleep -Milliseconds 350
        $child=Get-Process -Name Core -ErrorAction SilentlyContinue | Where-Object {
            $_.Path -eq $exe -and $_.MainWindowHandle -ne 0 -and $_.Id -ne $app.Id -and $_.StartTime -ge $start
        } | Select-Object -First 1
        if($child){break}
    }
    if(!$child){throw "No test window appeared"}
    Start-Sleep -Seconds 2
    $el=[Windows.Automation.AutomationElement]::FromHandle($child.MainWindowHandle)
    $els=$el.FindAll([Windows.Automation.TreeScope]::Descendants,[Windows.Automation.Condition]::TrueCondition)
    $names=@(foreach($item in $els){if($item.Current.Name){$item.Current.Name}})
    Write-Output "Root $($el.Current.Name) · $($els.Count) descendants · $($names.Count) named"
    if(!$child.Responding){throw "Core stopped responding"}
    if(!$names.Count){throw "No named controls in UI Automation. Check the accessibility adapter before release."}
} finally {
    if($child -and !$child.HasExited){
        [void]$child.CloseMainWindow()
        [void]$app.WaitForExit(14000)
    }
    foreach($key in $old.Keys){[Environment]::SetEnvironmentVariable($key,$old[$key])}
}
