; Fragloop installer (Inno Setup 6)

#define MyAppName "Fragloop"
#define MyAppVersion "1.2.11"
#define MyAppPublisher "Shaan Katoch"
#define MyAppExeName "Fragloop.exe"

[Setup]
AppId={{6464CB02-055E-4547-8B87-71BE26C25A94}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion=1.2.11.0
DefaultDirName={localappdata}\Programs\Fragloop
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\release
OutputBaseFilename=Fragloop-{#MyAppVersion}-win64-setup
SetupIconFile=..\icon.ico
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
CloseApplications=no
RestartApplications=no

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"
Name: "autostart"; Description: "Start Fragloop with Windows"; GroupDescription: "Startup:"; Flags: checkedonce

[InstallDelete]
; In-place updates replace the whole app folder's files, so nothing from the
; previous version is left behind. Settings (HKCU\Software\Fragloop),
; app data and clips are untouched. Fragloop.exe is overwritten in place by
; [Files] rather than deleted first: deleting the pinned executable made
; Windows drop the app from the taskbar.
Type: files; Name: "{app}\Fragloop.exe.old"
Type: files; Name: "{app}\Fragloop.exe.prev"
Type: files; Name: "{app}\ffmpeg.exe"
Type: files; Name: "{app}\ffprobe.exe"
Type: files; Name: "{app}\uninstall.ps1"
Type: files; Name: "{app}\Uninstall.bat"
Type: files; Name: "{app}\README.md"
Type: files; Name: "{app}\LICENSE"
Type: files; Name: "{app}\THIRD-PARTY-NOTICES.txt"
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\Fragloop\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
; Updates keep the existing Start Menu shortcut (and with it the app's
; taskbar pin/identity); only fresh installs create one.
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Check: not IsUpgrade
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "Fragloop"; ValueData: """{app}\{#MyAppExeName}"" --engine"; Flags: uninsdeletevalue; Tasks: autostart
Root: HKCU; Subkey: "Software\Fragloop"; Flags: uninsdeletekey

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/IM {#MyAppExeName} /F /T"; Flags: runhidden; RunOnceId: "StopFragloop"
; Keep videos here; CurUninstallStepChanged deletes them after the prompt.
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\uninstall.ps1"" -Installed -Yes -KeepRecordings"; Flags: runhidden; RunOnceId: "CleanupFragloop"

[UninstallDelete]
Type: filesandordirs; Name: "{localappdata}\Fragloop"

[Code]
var
  DeleteRecordings: Boolean;

function IsUpgrade(): Boolean;
begin
  Result := RegKeyExists(HKEY_CURRENT_USER,
    'Software\Microsoft\Windows\CurrentVersion\Uninstall\{6464CB02-055E-4547-8B87-71BE26C25A94}_is1');
end;

function InitializeUninstall(): Boolean;
begin
  Result := True;
  DeleteRecordings := False;
  if (not UninstallSilent)
      and DirExists(ExpandConstant('{userprofile}\Videos\Fragloop')) then
    DeleteRecordings := MsgBox('Also delete your Fragloop recordings, screenshots and saved replay clips?' + #13#10 + #13#10 + 'Choose No to keep the files in Videos\Fragloop. App data and settings are removed either way.', mbConfirmation, MB_YESNO or MB_DEFBUTTON2) = IDYES;
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if (CurUninstallStep = usPostUninstall) and DeleteRecordings then
    DelTree(ExpandConstant('{userprofile}\Videos\Fragloop'), True, True, True);
end;
