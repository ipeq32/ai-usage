; Windows installer for AI Usage: per user, no admin rights. Saved as UTF-8 with a BOM, which is
; how Inno Setup knows to read the Turkish text as UTF-8.
; From the repository root, after
; PyInstaller:  iscc /DAppVersion=1.3.0 packaging\windows.iss   ->  dist\AI-Usage-1.3.0-win-x64.exe
;
; The Start menu entry and the login item use the same names as ai_usage/autostart.py
; ("AI Usage.lnk", Run value "AI Usage"), so the app's own "start at login" switch and this
; installer always agree, and uninstalling removes both.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif

[Setup]
AppId={{8C0CE827-DE02-4F1E-9BA0-48CB655F06C0}
AppName=AI Usage
AppVersion={#AppVersion}
AppVerName=AI Usage {#AppVersion}
AppPublisher=Tunahan İPEK
AppPublisherURL=https://github.com/ipeq32/ai-usage
AppSupportURL=https://github.com/ipeq32/ai-usage/issues
DefaultDirName={localappdata}\Programs\AI Usage
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=AI-Usage-{#AppVersion}-win-x64
SetupIconFile=..\build\icons\ai-usage.ico
UninstallDisplayIcon={app}\ai-usage.exe
UninstallDisplayName=AI Usage
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
ShowLanguageDialog=auto

[Languages]
Name: "tr"; MessagesFile: "compiler:Languages\Turkish.isl"
Name: "en"; MessagesFile: "compiler:Default.isl"

[CustomMessages]
tr.StartAtLogin=Oturum açılınca tepside başlat
en.StartAtLogin=Start in the tray when I sign in

[Tasks]
Name: "startup"; Description: "{cm:StartAtLogin}"

[Files]
Source: "..\dist\ai-usage\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\AI Usage"; Filename: "{app}\ai-usage.exe"

[Registry]
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: string; ValueName: "AI Usage"; ValueData: """{app}\ai-usage.exe"" --tray"; Tasks: startup; Flags: uninsdeletevalue
; the app's own switch may have added the value later: remove it on uninstall either way
Root: HKCU; Subkey: "Software\Microsoft\Windows\CurrentVersion\Run"; ValueType: none; ValueName: "AI Usage"; Flags: uninsdeletevalue

[Run]
Filename: "{app}\ai-usage.exe"; Parameters: "--tray"; Description: "{cm:LaunchProgram,AI Usage}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{sys}\taskkill.exe"; Parameters: "/F /T /IM ai-usage.exe"; Flags: runhidden; RunOnceId: "StopAIUsage"
