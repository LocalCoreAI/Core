; Build.ps1 passes the version from desktop\Cargo.toml.
#ifndef Version
  #error Run Build.ps1
#endif
[Setup]
AppId={{1B3B3444-3F7F-4161-9117-2B59367DE677}
AppName=Core
AppVersion={#Version}
AppVerName=Core {#Version}
AppPublisher=Core
AppSupportURL=https://github.com/jeremymhayes/Core/issues
AppUpdatesURL=https://github.com/jeremymhayes/Core/releases
VersionInfoVersion={#FileVersion}
VersionInfoDescription=Core Alpha Setup
VersionInfoProductName=Core
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
PrivilegesRequired=lowest
DefaultDirName={localappdata}\Programs\Core
DefaultGroupName=Core
DisableProgramGroupPage=yes
DisableWelcomePage=no
WizardStyle=modern
SetupIconFile=..\desktop\Core.ico
UninstallDisplayIcon={app}\Core.exe
OutputDir={#Dest}
OutputBaseFilename=Core-Setup-{#Version}-x64
Compression=lzma2/fast
SolidCompression=yes
CloseApplications=yes
CloseApplicationsFilter=Core.exe
RestartApplications=no
InfoBeforeFile=Welcome.txt
[Tasks]
Name: "desktopicon"; Description: "Create a Core desktop shortcut"; GroupDescription: "Shortcuts"
[Files]
Source: "{#Payload}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{userprograms}\Core"; Filename: "{app}\Core.exe"; WorkingDir: "{app}"
Name: "{userdesktop}\Core"; Filename: "{app}\Core.exe"; WorkingDir: "{app}"; Tasks: desktopicon
[Run]
Filename: "{app}\Core.exe"; Description: "Open Core"; Flags: nowait postinstall skipifsilent
; The in-app updater runs Setup silently and asks for Core to be reopened.
Filename: "{app}\Core.exe"; WorkingDir: "{app}"; Flags: nowait; Check: Relaunch
[Code]
function Relaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;
