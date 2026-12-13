; Installateur Projet CAO - per-user, sans UAC (PrivilegesRequired=lowest)
; Prerequis : pack portable genere (py tools/make_dist.py --build)
; Build : tools\build_installer.bat  -> platform_pc\dist\ProjetCAO_Setup.exe

#define MyAppName "Projet CAO"
#define MyAppVersion "0.3.1"
#define MyAppExeName "ProjetCAO.exe"

[Setup]
AppId={{8E3B2F1A-5C4D-4A7B-9E2F-3D6C1A8B4F70}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\ProjetCAO
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
DisableProgramGroupPage=yes
OutputDir=..\dist
OutputBaseFilename=ProjetCAO_Setup
Compression=lzma2/ultra64
SolidCompression=yes
WizardStyle=modern
UninstallDisplayIcon={app}\{#MyAppExeName}

[Tasks]
Name: "desktopicon"; Description: "Raccourci sur le Bureau"; GroupDescription: "Raccourcis :"
Name: "autostart"; Description: "Demarrer a l'ouverture de session"; GroupDescription: "Options :"; Flags: unchecked

[Files]
Source: "..\dist\portable\ProjetCAO\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs; Excludes: "master.db,logs\*"
Source: "..\dist\portable\ProjetCAO\master.db"; DestDir: "{app}"; Flags: onlyifdoesntexist uninsneveruninstall

[Icons]
Name: "{userprograms}\{#MyAppName}"; Filename: "{app}\Demarrer.bat"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"
Name: "{userdesktop}\{#MyAppName}"; Filename: "{app}\Demarrer.bat"; WorkingDir: "{app}"; IconFilename: "{app}\{#MyAppExeName}"; Tasks: desktopicon
Name: "{userstartup}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; WorkingDir: "{app}"; Tasks: autostart

[Run]
Filename: "{app}\Demarrer.bat"; Description: "Demarrer le hub et ouvrir le navigateur"; Flags: nowait postinstall skipifsilent
