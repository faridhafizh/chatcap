; Inno Setup script for the Chatcap Windows installer.
;
; Built by CI on a version tag:
;   ISCC.exe /DAppVersion=0.4.0 packaging\windows\chatcap.iss
;
; The payload is the staged application from packaging/stage.py
; (build\stage): a relocatable Python runtime, chatcap + PySide6, the
; browser extension and the install receipt. The result is a per-user
; installer (no UAC prompt) that works offline.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{D699EF48-53FD-4D00-8CB8-375F3DFD1979}
AppName=Chatcap
AppVersion={#AppVersion}
AppVerName=Chatcap {#AppVersion}
AppPublisher=faridhafizh
AppPublisherURL=https://github.com/faridhafizh/chatcap
AppSupportURL=https://github.com/faridhafizh/chatcap/issues
AppUpdatesURL=https://github.com/faridhafizh/chatcap/releases
DefaultDirName={localappdata}\Programs\Chatcap
DefaultGroupName=Chatcap
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
OutputDir=..\..\build
OutputBaseFilename=Chatcap-Setup-{#AppVersion}
SetupIconFile=chatcap.ico
UninstallDisplayIcon={app}\chatcap.ico
UninstallDisplayName=Chatcap {#AppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
DisableWelcomePage=no
MinVersion=10.0

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; GroupDescription: "Additional icons:"; Flags: unchecked

[Files]
Source: "..\..\build\stage\*"; DestDir: "{app}"; Flags: recursesubdirs createallsubdirs ignoreversion
Source: "chatcap.ico"; DestDir: "{app}"; Flags: ignoreversion

[Icons]
Name: "{group}\Chatcap"; Filename: "{app}\bin\chatcap.cmd"; IconFilename: "{app}\chatcap.ico"; Comment: "Capture YouTube live chat and comments"
Name: "{group}\Chatcap GUI"; Filename: "{app}\bin\chatcap-gui.cmd"; IconFilename: "{app}\chatcap.ico"; Comment: "Chatcap desktop GUI"
Name: "{group}\Uninstall Chatcap"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Chatcap"; Filename: "{app}\bin\chatcap.cmd"; IconFilename: "{app}\chatcap.ico"; Tasks: desktopicon

[Run]
Filename: "{app}\bin\chatcap.cmd"; Description: "Open Chatcap (terminal UI)"; Flags: nowait postinstall skipifsilent shellexec

[Code]
const
  EnvironmentKey = 'Environment';

procedure EnvAddPath(Path: string);
var
  Paths: string;
begin
  if not DirExists(Path) then Exit;
  if not RegQueryStringValue(HKCU, EnvironmentKey, 'Path', Paths) then
    Paths := '';
  if Pos(';' + Uppercase(Path) + ';', ';' + Uppercase(Paths) + ';') > 0 then Exit;
  if Paths = '' then
    Paths := Path
  else
    Paths := Paths + ';' + Path;
  RegWriteExpandStringValue(HKCU, EnvironmentKey, 'Path', Paths);
end;

procedure EnvRemovePath(Path: string);
var
  Paths, Augmented: string;
  P: Integer;
begin
  if not RegQueryStringValue(HKCU, EnvironmentKey, 'Path', Paths) then Exit;
  Augmented := ';' + Uppercase(Paths) + ';';
  P := Pos(';' + Uppercase(Path) + ';', Augmented);
  if P = 0 then Exit;
  if P = 1 then
    Delete(Paths, 1, Length(Path) + 1)
  else
    Delete(Paths, P - 1, Length(Path) + 1);
  RegWriteExpandStringValue(HKCU, EnvironmentKey, 'Path', Paths);
end;

procedure CurStepChanged(CurStep: TSetupStep);
begin
  if CurStep = ssPostInstall then
    EnvAddPath(ExpandConstant('{app}\bin'));
end;

procedure CurUninstallStepChanged(CurUninstallStep: TUninstallStep);
begin
  if CurUninstallStep = usUninstall then
    EnvRemovePath(ExpandConstant('{app}\bin'));
end;
