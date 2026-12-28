#define Version "0.1.0-alpha.1"
[Setup]
AppId={{1B3B3444-3F7F-4161-9117-2B59367DE677}
AppName=Core
AppVersion={#Version}
AppVerName=Core 0.1.0 Alpha 1
AppPublisher=Core
AppSupportURL=https://github.com/jeremymhayes/Core/issues
AppUpdatesURL=https://github.com/jeremymhayes/Core/releases
VersionInfoVersion=0.1.0.1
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
OutputBaseFilename=Core-Setup-0.1.0-alpha.1-x64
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

