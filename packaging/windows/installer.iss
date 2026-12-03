; V4C Movie Master - Windows installer (Inno Setup 6).
;
; Built by build.py --installer (and by the GitHub Actions workflow) from dist\V4CMovieMaster\:
;   iscc /DAppVersion=1.1.3 /DSourceDir=...\dist\V4CMovieMaster /DOutputDir=...\dist /DIconFile=...\build\icon.ico installer.iss
;
; * Installs for the current user (no admin rights), into %LOCALAPPDATA%\Programs\V4C Movie Master.
;   Someone with admin rights can choose "all users" on the first page instead.
; * Start menu entry, optional desktop icon (ticked by default), uninstaller in Settings -> Apps.
; * Your settings, saved logins and encoded movies are NOT in the app folder, so uninstalling or
;   updating never touches them.
; * The app updates itself by running a newer copy of this installer silently
;   (/VERYSILENT /SUPPRESSMSGBOXES /NORESTART /CLOSEAPPLICATIONS): it closes the running app,
;   replaces the files and starts the new version.

#ifndef AppVersion
  #define AppVersion "0.0.0"
#endif
#ifndef SourceDir
  #define SourceDir "..\..\dist\V4CMovieMaster"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\dist"
#endif

#define AppName "V4C Movie Master"
#define AppExe "V4CMovieMaster.exe"
#ifndef AppUserModelID
  ; the taskbar identity; dev builds get "V4C.MovieMaster.Dev" from build.py (as the app itself uses)
  #define AppUserModelID "V4C.MovieMaster"
#endif

[Setup]
AppId={{1F42423E-2BF0-52F6-95BA-4467204478D5}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=V4C
AppPublisherURL=https://github.com/dickmichigan/v4cmoviemaster
AppSupportURL=https://github.com/dickmichigan/v4cmoviemaster/issues
AppUpdatesURL=https://github.com/dickmichigan/v4cmoviemaster/releases
VersionInfoVersion={#AppVersion}
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
DisableDirPage=auto
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir={#OutputDir}
OutputBaseFilename=V4CMovieMaster-{#AppVersion}-setup
Compression=lzma2/max
SolidCompression=yes
WizardStyle=modern
CloseApplications=force
RestartApplications=no
UninstallDisplayName={#AppName}
UninstallDisplayIcon={app}\{#AppExe}
#ifdef IconFile
SetupIconFile={#IconFile}
#endif

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[InstallDelete]
; an update replaces the whole app: no stale files from the previous version
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "{#SourceDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autoprograms}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "{#AppUserModelID}"; Tasks: desktopicon

[Run]
; a normal install: "Launch V4C Movie Master" on the last page
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; a silent update started by the app: start the new version straight away
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent
