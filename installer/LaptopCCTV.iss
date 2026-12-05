; Lycandrone Server - Inno Setup 6 installer
;
; Build with installer\build_installer.ps1 (recommended), or directly:
;   ISCC.exe installer\LaptopCCTV.iss /DSourceRoot="C:\path\to\LaptopCCTV"
;
; Optional bundled dependency files (created by build_installer.ps1 -Bundle):
;   installer\build\python-3.12.10-amd64.exe
;   installer\build\wheels\*.whl
;   installer\build\vcredist\vc_redist.x64.exe

#define MyAppName "Lycandrone Server"
#define MyAppVersion "3.0.0"
#define MyAppPublisher "Lycandrone"
#define MyAppId "{{4E2F7C2A-6D3B-4C8E-9A51-7B2E9D4C1F30}"
#define MyServiceName "LaptopCCTV"

#ifndef SourceRoot
  #define SourceRoot ".."
#endif
#ifndef OutputDir
  #define OutputDir "..\dist"
#endif

[Setup]
AppId={#MyAppId}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\Lycandrone
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableDirPage=no
UsePreviousAppDir=yes
OutputDir={#OutputDir}
OutputBaseFilename=Lycandrone-Server-Setup-{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
SetupIconFile={#SourceRoot}\installer\assets\setup.ico
WizardImageFile={#SourceRoot}\installer\assets\wizard-image.bmp
WizardSmallImageFile={#SourceRoot}\installer\assets\wizard-small.bmp
UninstallDisplayIcon={app}\frontend\static\img\favicon.ico
UninstallDisplayName={#MyAppName}
SetupLogging=yes
CloseApplications=no
RestartApplications=no
; Do not overwrite user data in ProgramData on uninstall.
AllowNoIcons=yes
; Require restart if files are in use
RestartIfNeededByRun=yes

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: checkedonce
Name: "firewall"; Description: "Open Windows Firewall for LAN access (recommended)"; GroupDescription: "Network access:"; Flags: checkedonce
Name: "installvcredist"; Description: "Install Visual C++ Redistributable (required for camera/audio)"; GroupDescription: "Dependencies:"; Flags: checkedonce

[Files]
Source: "{#SourceRoot}\backend\*"; DestDir: "{app}\backend"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__\*,*.pyc,*.pyo"
Source: "{#SourceRoot}\frontend\*"; DestDir: "{app}\frontend"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\config\config.json.example"; DestDir: "{app}\config"; Flags: ignoreversion
Source: "{#SourceRoot}\database\schema.sql"; DestDir: "{app}\database"; Flags: ignoreversion
Source: "{#SourceRoot}\service\*"; DestDir: "{app}\service"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "__pycache__\*,*.pyc,*.pyo"
Source: "{#SourceRoot}\docs\*"; DestDir: "{app}\docs"; Flags: ignoreversion recursesubdirs createallsubdirs
Source: "{#SourceRoot}\README.md"; DestDir: "{app}"; Flags: ignoreversion
Source: "{#SourceRoot}\installer\assets\LaptopCCTV.url"; DestDir: "{app}"; DestName: "LaptopCCTV.url"; Flags: ignoreversion
Source: "{#SourceRoot}\installer\scripts\postinstall.ps1"; DestDir: "{app}\installer\scripts"; Flags: ignoreversion
Source: "{#SourceRoot}\installer\scripts\uninstall.ps1"; DestDir: "{app}\installer\scripts"; Flags: ignoreversion
Source: "{#SourceRoot}\installer\README.md"; DestDir: "{app}\installer"; Flags: ignoreversion
; Optional offline dependency bundle, prepared by build_installer.ps1 -Bundle.
Source: "{#SourceRoot}\installer\build\python-3.12.10-amd64.exe"; DestDir: "{tmp}\python"; Flags: skipifsourcedoesntexist deleteafterinstall
Source: "{#SourceRoot}\installer\build\wheels\*"; DestDir: "{tmp}\wheels"; Flags: skipifsourcedoesntexist recursesubdirs createallsubdirs deleteafterinstall
Source: "{#SourceRoot}\installer\build\vcredist\*"; DestDir: "{tmp}\vcredist"; Flags: skipifsourcedoesntexist recursesubdirs createallsubdirs deleteafterinstall

[Icons]
Name: "{group}\Lycandrone Server"; Filename: "{app}\LaptopCCTV.url"; WorkingDir: "{app}"; IconFilename: "{app}\frontend\static\img\favicon.ico"; IconIndex: 0; Comment: "Open the Lycandrone Server dashboard"
Name: "{group}\Stop Lycandrone Server"; Filename: "{app}\service\stop_server.cmd"; WorkingDir: "{app}"; IconFilename: "{app}\frontend\static\img\favicon.ico"; IconIndex: 0; Comment: "Stop the Lycandrone Server service"
Name: "{group}\Uninstall Lycandrone Server"; Filename: "{uninstallexe}"
Name: "{autodesktop}\Lycandrone Server"; Filename: "{app}\LaptopCCTV.url"; Tasks: desktopicon; IconFilename: "{app}\frontend\static\img\favicon.ico"; IconIndex: 0; Comment: "Open the Lycandrone Server dashboard"
Name: "{autodesktop}\Stop Lycandrone Server"; Filename: "{app}\service\stop_server.cmd"; WorkingDir: "{app}"; Tasks: desktopicon; IconFilename: "{app}\frontend\static\img\favicon.ico"; IconIndex: 0; Comment: "Stop the Lycandrone Server service"

[Run]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installer\scripts\postinstall.ps1"" -InstallDir ""{app}"" -DataDir ""{commonappdata}\LaptopCCTV"" -Port 8080 -BundleDir ""{tmp}"" -PythonInstaller ""{tmp}\python\python-3.12.10-amd64.exe"" {code:InteractiveParam} {code:FirewallParam} {code:VCppParam}"; WorkingDir: "{app}"; StatusMsg: "Configuring Lycandrone Server..."; Flags: runhidden waituntilterminated

[UninstallRun]
Filename: "{sys}\WindowsPowerShell\v1.0\powershell.exe"; Parameters: "-NoProfile -ExecutionPolicy Bypass -File ""{app}\installer\scripts\uninstall.ps1"" -InstallDir ""{app}"" -DataDir ""{commonappdata}\LaptopCCTV"""; Flags: runhidden waituntilterminated; RunOnceId: "RemoveLaptopCCTVService"

[UninstallDelete]
Type: filesandordirs; Name: "{app}\.venv"
Type: filesandordirs; Name: "{app}\logs"
Type: filesandordirs; Name: "{app}\temp"
Type: filesandordirs; Name: "{app}\backend\__pycache__"
Type: files; Name: "{app}\config\config.json"
Type: files; Name: "{app}\LaptopCCTV.url"

[Code]
function InteractiveParam(Param: String): String;
begin
  if WizardSilent then
    Result := ''
  else
    Result := '-Interactive';
end;

function FirewallParam(Param: String): String;
begin
  if WizardIsTaskSelected('firewall') then
    Result := '-Firewall'
  else
    Result := '';
end;

function VCppParam(Param: String): String;
begin
  if WizardIsTaskSelected('installvcredist') then
    Result := '-InstallVCpp'
  else
    Result := '';
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
var
  ResultCode: Integer;
begin
  // Stop the old service before replacing files in .venv or the app directory.
  Exec(ExpandConstant('{sys}\net.exe'), 'stop {#MyServiceName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Exec(ExpandConstant('{sys}\sc.exe'), 'delete {#MyServiceName}', '', SW_HIDE, ewWaitUntilTerminated, ResultCode);
  Sleep(750);
  NeedsRestart := False;
  Result := '';
end;
