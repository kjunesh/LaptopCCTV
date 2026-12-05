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
var
  CleanUpgradeChosen: Integer;  // -1 = not decided, 0 = keep files, 1 = clean

function InitializeSetup(): Boolean;
begin
  CleanUpgradeChosen := -1;
  Result := True;
end;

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

function CmdLineParamExists(const Value: String): Boolean;
var
  I: Integer;
begin
  Result := False;
  for I := 1 to ParamCount do
  begin
    if CompareText(ParamStr(I), Value) = 0 then
    begin
      Result := True;
      Exit;
    end;
  end;
end;

function RunHiddenCode(const FileName, Params: String): Integer;
var
  ResultCode: Integer;
begin
  if Exec(FileName, Params, '', SW_HIDE, ewWaitUntilTerminated, ResultCode) then
    Result := ResultCode
  else
    Result := -1;
end;

function ServiceExists(): Boolean;
begin
  Result := RunHiddenCode(ExpandConstant('{sys}\sc.exe'), 'query {#MyServiceName}') = 0;
end;

function ServiceStopped(): Boolean;
begin
  Result := RunHiddenCode(
    ExpandConstant('{sys}\cmd.exe'),
    '/c sc query {#MyServiceName} | find /i "STOPPED" >nul') = 0;
end;

procedure StopAndRemoveService();
var
  I: Integer;
begin
  RunHiddenCode(ExpandConstant('{sys}\net.exe'), 'stop {#MyServiceName}');
  for I := 1 to 30 do
  begin
    if not ServiceExists() then
      Break;
    if ServiceStopped() then
      Break;
    Sleep(500);
  end;
  RunHiddenCode(ExpandConstant('{sys}\sc.exe'), 'delete {#MyServiceName}');
  Sleep(750);
end;

procedure RemovePreviousProgramFiles();
begin
  // Remove code and dependencies so a reinstall cannot run stale Python
  // modules or a half-broken virtualenv.  {app}\config is kept on purpose:
  // it holds the data_dir/port/TLS settings that point at the user's data.
  DelTree(ExpandConstant('{app}\.venv'), True, True, True);
  DelTree(ExpandConstant('{app}\backend'), True, True, True);
  DelTree(ExpandConstant('{app}\frontend'), True, True, True);
  DelTree(ExpandConstant('{app}\service'), True, True, True);
  DelTree(ExpandConstant('{app}\docs'), True, True, True);
  DelTree(ExpandConstant('{app}\installer'), True, True, True);
  DelTree(ExpandConstant('{app}\logs'), True, True, True);
  DelTree(ExpandConstant('{app}\temp'), True, True, True);
  DeleteFile(ExpandConstant('{app}\LaptopCCTV.url'));
end;

function ShouldCleanUpgrade(): Boolean;
var
  HasPrevious: Boolean;
  Answer: Integer;
begin
  if CleanUpgradeChosen >= 0 then
  begin
    Result := CleanUpgradeChosen = 1;
    Exit;
  end;

  HasPrevious :=
    FileExists(ExpandConstant('{app}\backend\run.py')) or
    DirExists(ExpandConstant('{app}\.venv')) or
    FileExists(ExpandConstant('{app}\LaptopCCTV.url'));

  if not HasPrevious then
  begin
    CleanUpgradeChosen := 0;
    Result := False;
    Exit;
  end;

  if CmdLineParamExists('/CLEAN') or CmdLineParamExists('/CLEANUPGRADE') then
  begin
    CleanUpgradeChosen := 1;
    Result := True;
    Exit;
  end;

  if WizardSilent then
  begin
    // Silent upgrades keep the existing program files unless /CLEAN is
    // supplied, matching the documented behaviour.
    CleanUpgradeChosen := 0;
    Result := False;
    Exit;
  end;

  Answer := MsgBox(
    'A previous Lycandrone Server installation was found in:' + #13#10 +
    ExpandConstant('{app}') + #13#10#13#10 +
    'Remove the old program files and Python virtual environment for a clean reinstall?' + #13#10#13#10 +
    'Your data in C:\ProgramData\LaptopCCTV (database, recordings and settings) is kept, and a new setup token is generated if needed.',
    mbConfirmation, MB_YESNO or MB_DEFBUTTON1);

  if Answer = IDYES then
  begin
    CleanUpgradeChosen := 1;
    Result := True;
  end
  else
  begin
    CleanUpgradeChosen := 0;
    Result := False;
  end;
end;

function PrepareToInstall(var NeedsRestart: Boolean): String;
begin
  // Stop the old service before replacing files in .venv or the app
  // directory, then wait for it to release its file locks.
  StopAndRemoveService();

  if ShouldCleanUpgrade() then
  begin
    RemovePreviousProgramFiles();
  end;

  NeedsRestart := False;
  Result := '';
end;
