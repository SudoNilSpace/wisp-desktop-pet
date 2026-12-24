; Builds dist\WispSetup.exe. Installs for the current user, no admin needed.
#ifndef Version
  #define Version "0.0.0"
#endif

[Setup]
AppId={{6D0C8B52-6F1E-4C39-9A57-2B7E5D0F81C4}
AppName=Wisp
AppVersion={#Version}
AppPublisher=Wisp contributors
AppPublisherURL=https://github.com/SudoNilSpace/wisp-desktop-pet
DefaultDirName={localappdata}\Programs\Wisp
DisableProgramGroupPage=yes
DisableDirPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
SetupIconFile=build\wisp.ico
UninstallDisplayIcon={app}\Wisp.exe
OutputDir=dist
OutputBaseFilename=WispSetup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Tasks]
Name: desktopicon; Description: "Add a desktop shortcut"; Flags: unchecked
Name: startup; Description: "Start Wisp when I log in"; Flags: unchecked

[InstallDelete]
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "dist\app\Wisp\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{userprograms}\Wisp"; Filename: "{app}\Wisp.exe"
Name: "{userdesktop}\Wisp"; Filename: "{app}\Wisp.exe"; Tasks: desktopicon

[Registry]
; The same entry as "Start when I log in" in Wisp's settings.
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Wisp"; ValueData: """{app}\Wisp.exe"""; Tasks: startup; Flags: uninsdeletevalue
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "Wisp"; Flags: dontcreatekey uninsdeletevalue

[Run]
Filename: "{app}\Wisp.exe"; Description: "Start Wisp now"; Flags: nowait postinstall skipifsilent
; Wisp updating itself: open the new version again.
Filename: "{app}\Wisp.exe"; Parameters: "--updated"; Flags: nowait; Check: Relaunching

[Code]
function Relaunching: Boolean;
begin
  Result := ExpandConstant('{param:relaunch|0}') = '1';
end;

procedure ClosePet;
var
  Code: Integer;
begin
  if FileExists(ExpandConstant('{app}\Wisp.exe')) then
    Exec(ExpandConstant('{app}\Wisp.exe'), '--quit', '', SW_HIDE, ewWaitUntilTerminated, Code);
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  ClosePet;
  Result := '';
end;

procedure CurUninstallStepChanged(Step: TUninstallStep);
begin
  if Step = usUninstall then
    ClosePet;
end;
