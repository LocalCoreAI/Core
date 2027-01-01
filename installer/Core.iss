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
AppSupportURL=https://github.com/LocalCoreAI/Core/issues
AppUpdatesURL=https://github.com/LocalCoreAI/Core/releases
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
; Windows opens Core, not Setup. Setup may not follow folder links, and what it opens itself inherits that:
; Core would not find models behind a link, and commands in a project would not find linked packages.
Filename: "{win}\explorer.exe"; Parameters: """{app}\Core.exe"""; Description: "Open Core"; Flags: nowait postinstall skipifsilent
; The in-app updater runs Setup silently and asks for Core to be reopened.
Filename: "{win}\explorer.exe"; Parameters: """{app}\Core.exe"""; Flags: nowait; Check: Relaunch
[Code]
var
  Installed: Boolean;

function Relaunch: Boolean;
begin
  Result := WizardSilent and (ExpandConstant('{param:RELAUNCH|0}') = '1');
end;

function GetWindowLong(Window: HWND; Index: Integer): Integer; external 'GetWindowLongW@user32.dll stdcall';
function SetWindowLong(Window: HWND; Index, Value: Integer): Integer; external 'SetWindowLongW@user32.dll stdcall';
function SetLayeredWindowAttributes(Window: HWND; Key: Integer; Alpha: Byte; Flags: Integer): Boolean;
  external 'SetLayeredWindowAttributes@user32.dll stdcall';

{ Up to Alpha 6 the updater asks for /SILENT, which shows a progress window. Make it fully transparent
  and keep it off the taskbar: layered ($80000), click-through ($20), tool window ($80), never active ($8000000). }
procedure InitializeWizard;
begin
  if Relaunch then begin
    SetWindowLong(WizardForm.Handle, -20, GetWindowLong(WizardForm.Handle, -20) or $80000 or $20 or $80 or $8000000);
    SetLayeredWindowAttributes(WizardForm.Handle, 0, 0, 2);
  end;
end;

procedure CurStepChanged(Step: TSetupStep);
begin
  if Step = ssPostInstall then
    Installed := True;
end;

{ Chats and settings stay unless the person asks for more. The answer that keeps them is the default. }
procedure CurUninstallStepChanged(Step: TUninstallStep);
var
  Data: String;
begin
  Data := ExpandConstant('{localappdata}\Core');
  if (Step = usPostUninstall) and not UninstallSilent and DirExists(Data) then
    if MsgBox('Also delete your chats, memories, settings and downloads of Core?' + #13#10 + #13#10 + Data + #13#10 + #13#10 + 'This cannot be undone. Models of other programs stay.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES then
      DelTree(Data, True, True, True);
end;

{ Nothing is on screen during an update, so a failed one must still bring Core back. It then says what happened. }
procedure DeinitializeSetup;
var
  Code: Integer;
  App: String;
begin
  App := AddBackslash(ExpandConstant('{param:DIR}')) + 'Core.exe';
  if Relaunch and not Installed and FileExists(App) then
    Exec(ExpandConstant('{win}\explorer.exe'), '"' + App + '"', '', SW_SHOWNORMAL, ewNoWait, Code);
end;
