; GovClaim Studio — per-user Windows 10/11 x64 installer (Inno Setup 6)
; Compiled from the onedir portable package; never uses onefile packaging.
; No administrator rights, no Python, Node.js or Docker required.
;
; Compile with:
;   ISCC.exe /DStageDir="<repo>\dist\GovClaim-Studio-Windows-Portable" ^
;           /DOutputDir="<repo>\dist" packaging\windows\installer\GovClaimStudio.iss

#ifndef StageDir
  #define StageDir "..\..\..\dist\GovClaim-Studio-Windows-Portable"
#endif
#ifndef OutputDir
  #define OutputDir "..\..\..\dist"
#endif

#define MyAppName "GovClaim Studio"
#define MyAppVersion "1.0.0"
#define MyAppExeName "GovClaim Studio.exe"

[Setup]
AppId={{8F3A7D62-5C14-4E9B-9B0A-2D6E1F4C7A31}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher=GovClaim Studio
AppComments=Local-first CGHS/Railway claim draft workstation
DefaultDirName={localappdata}\Programs\GovClaim Studio
DefaultGroupName={#MyAppName}
DisableProgramGroupPage=yes
DisableDirPage=yes
DirExistsWarning=no
UsePreviousAppDir=yes
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=commandline
UninstallDisplayIcon={app}\{#MyAppExeName}
UninstallDisplayName=GovClaim Studio
OutputDir={#OutputDir}
OutputBaseFilename=GovClaim-Studio-Setup
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; User claims, settings, DPAPI key and logs live in
; %LOCALAPPDATA%\GovClaimStudio — outside {app} — so upgrades and
; uninstallation NEVER delete user data by default.
; No [Registry] Run entries or other persistence are created.

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "Create a &desktop shortcut"; GroupDescription: "Shortcuts:"

[Files]
; Entire onedir package: both EXEs, shared _internal runtime, static files,
; PDF.js assets, catalogue and bundled fonts.
Source: "{#StageDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{group}\Uninstall {#MyAppName}"; Filename: "{uninstallexe}"

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "Launch {#MyAppName} now"; Flags: nowait postinstall skipifsilent

[Code]
// Nothing custom is written to the registry or to user-data folders.
// Inno Setup's standard per-user uninstaller removes only files under {app}
// and the shortcuts/uninstall entry it created; encrypted claims remain in
// %LOCALAPPDATA%\GovClaimStudio until the user explicitly deletes that folder.
function InitializeSetup(): Boolean;
begin
  Result := True;
end;
