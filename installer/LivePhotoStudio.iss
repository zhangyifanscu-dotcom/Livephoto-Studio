; ============================================================================
;  LivePhoto Studio — Inno Setup 6 installer script
;
;  Packages the PyInstaller onedir build (dist\LivePhotoStudio\*) into
;  dist\installer\LivePhotoStudio-Setup.exe.
;
;  Compile from anywhere (paths are relative to this .iss file):
;      ISCC.exe installer\LivePhotoStudio.iss
;  or run the full pipeline:
;      .venv\Scripts\python.exe scripts\build_windows.py
;
;  Features
;    * Per-user install by default (PrivilegesRequired=lowest -> no UAC);
;      administrators get a dialog to optionally install for all users.
;    * Start Menu shortcut, optional Desktop shortcut, standard Add/Remove
;      Programs entry with uninstaller.
;    * Uses the Chinese (Simplified) setup messages when
;      <Inno Setup>\Languages\ChineseSimplified.isl is installed; otherwise
;      falls back to the bundled Default.isl (English) so ISCC never fails on
;      a missing unofficial language file.
; ============================================================================

#define MyAppName "LivePhoto Studio"
; Keep in sync with backend/__init__.py (__version__) and the PyInstaller spec.
#define MyAppVersion "2.2.0"
#define MyAppPublisher "LivePhoto Studio"
#define MyAppExeName "LivePhotoStudio.exe"
#define MyAppIcon "..\assets\app.ico"

; CompilerPath is the directory that contains ISCC.exe; its Languages folder
; holds the bundled official .isl files (ChineseSimplified.isl is an optional
; unofficial translation that is not shipped with Inno Setup by default).
#define CompilerDir AddBackslash(CompilerPath)
#if FileExists(CompilerDir + "Languages\ChineseSimplified.isl")
  #define UseChinese "yes"
#else
  #define UseChinese "no"
#endif

[Setup]
; A stable AppId keeps upgrades and the Add/Remove Programs entry consistent.
AppId={{76787A1C-F986-4A5F-B527-96342E1FC5EF}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppVerName={#MyAppName} {#MyAppVersion}
AppPublisher={#MyAppPublisher}
VersionInfoVersion={#MyAppVersion}
VersionInfoDescription={#MyAppName} Setup
VersionInfoProductName={#MyAppName}
VersionInfoProductVersion={#MyAppVersion}
; {autopf} resolves to {localappdata}\Programs for per-user installs and to
; {commonpf} when the user picks "install for all users".
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
AllowNoIcons=yes
; Per-user install works without UAC; admins may elevate via the dialog.
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
; The frozen executable and WebView2 runtime are 64-bit.
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
MinVersion=10.0
OutputDir=..\dist\installer
OutputBaseFilename=LivePhotoStudio-Setup
SetupIconFile={#MyAppIcon}
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName={#MyAppName}
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no

[Languages]
#if UseChinese == "yes"
Name: "chinesesimplified"; MessagesFile: "{#CompilerDir}Languages\ChineseSimplified.isl"
#else
Name: "english"; MessagesFile: "compiler:Default.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
; Whole PyInstaller onedir output: LivePhotoStudio.exe + _internal\...
Source: "..\dist\LivePhotoStudio\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Comment: "视频一键转实况图"
Name: "{group}\{cm:UninstallProgram,{#MyAppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent
