; Instalador de Cat Cinema Studio Pro (Inno Setup 6 o 7).
; Compilar después de PyInstaller (y de copiar FFmpeg a "dist\Cat Cinema Studio Pro\ffmpeg"), desde la raíz del proyecto:
;   iscc /DAppVersion=2.0 packaging\installer.iss
; GitHub Actions lo hace solo al subir una etiqueta vX.Y.
;
; - Los ajustes, la caché y los proyectos del usuario están en %LOCALAPPDATA% o donde él los guarde: no se tocan
;   al instalar encima ni al desinstalar.
; - Los proyectos .ccsp se abren con doble clic.

#define AppName "Cat Cinema Studio Pro"
#define AppExe "Cat Cinema Studio Pro.exe"
#define ProgId "CatCinemaStudioPro.Project"

#ifndef AppVersion
  #define AppVersion "dev"
#endif

[Setup]
AppId={{DA529C0B-AC3B-4667-B8CF-CFEF7DC94984}
AppName={#AppName}
AppVersion={#AppVersion}
AppVerName={#AppName} {#AppVersion}
AppPublisher=César Neftalí Ureña · Kimera Studios
AppPublisherURL=https://github.com/sIthSixx/Cat-Cinema-Studio-Pro
AppSupportURL=https://github.com/sIthSixx/Cat-Cinema-Studio-Pro/issues
AppUpdatesURL=https://github.com/sIthSixx/Cat-Cinema-Studio-Pro/releases
AppCopyright=© 2026 César Neftalí Ureña
DefaultDirName={autopf}\{#AppName}
DefaultGroupName={#AppName}
DisableProgramGroupPage=yes
UninstallDisplayIcon={app}\{#AppExe}
UninstallDisplayName={#AppName}
SetupIconFile=..\assets\icon.ico
#ifexist "..\LICENSE"
LicenseFile=..\LICENSE
#endif
SourceDir=.
OutputDir=..\Output
OutputBaseFilename=Cat_Cinema_Studio_Pro_v{#AppVersion}_Instalador
Compression=lzma2/max
SolidCompression=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Para todos los usuarios (pide administrador) o solo para el usuario actual (sin administrador): lo elige quien instala
PrivilegesRequired=admin
PrivilegesRequiredOverridesAllowed=dialog commandline
CloseApplications=yes
ChangesAssociations=yes
WizardStyle=modern

[Languages]
Name: "spanish"; MessagesFile: "compiler:Languages\Spanish.isl"
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist\{#AppName}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[InstallDelete]
; Restos de una versión anterior en la misma carpeta (librerías que ya no se usan)
Type: filesandordirs; Name: "{app}\_internal"

[Icons]
Name: "{group}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "KimeraStudios.CatCinemaStudioPro"
Name: "{group}\{cm:UninstallProgram,{#AppName}}"; Filename: "{uninstallexe}"
Name: "{autodesktop}\{#AppName}"; Filename: "{app}\{#AppExe}"; AppUserModelID: "KimeraStudios.CatCinemaStudioPro"; Tasks: desktopicon

[Run]
Filename: "{app}\{#AppExe}"; Description: "{cm:LaunchProgram,{#AppName}}"; Flags: nowait postinstall skipifsilent
; actualización automática (instalador en modo silencioso): vuelve a abrir el programa al terminar
Filename: "{app}\{#AppExe}"; Flags: nowait; Check: WizardSilent

[Registry]
; Proyectos de Cat Cinema (.ccsp): doble clic los abre en el editor
Root: HKA; Subkey: "Software\Classes\.ccsp"; ValueType: string; ValueName: ""; ValueData: "{#ProgId}"; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKA; Subkey: "Software\Classes\.ccsp\OpenWithProgids"; ValueType: string; ValueName: "{#ProgId}"; ValueData: ""; Flags: uninsdeletevalue uninsdeletekeyifempty
Root: HKA; Subkey: "Software\Classes\{#ProgId}"; ValueType: string; ValueName: ""; ValueData: "Proyecto de {#AppName}"; Flags: uninsdeletekey
Root: HKA; Subkey: "Software\Classes\{#ProgId}\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"",0"
Root: HKA; Subkey: "Software\Classes\{#ProgId}\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\{#AppExe}"" ""%1"""
