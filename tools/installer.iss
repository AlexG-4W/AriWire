; Installer of AriWire, checked with Inno Setup 7.1.1. The compiler is a separate program, by
; default "C:\Program Files\Inno Setup 7\ISCC.exe".
;
; 1. uv run python tools/build.py                   makes dist\AriWire
; 2. iscc "-dAppVersion=N.N.N" tools\installer.iss makes dist\AriWire-N.N.N-setup.exe
;
; The version is passed on the command line, so that it is stored only in pyproject.toml.

#ifndef AppVersion
  #error Give the version: iscc -dAppVersion=...
#endif

[Setup]
; Must never change: Windows identifies the installed program by it, also during an update.
AppId={{C68C157E-AA7D-4A08-8AFD-552CF96C77C3}
AppName=AriWire
AppVersion={#AppVersion}
AppPublisher=Alex Glasov
LicenseFile=..\LICENSE
SetupIconFile=..\build\pyinstaller\ariwire.ico
UninstallDisplayIcon={app}\ariwire-gui.exe
OutputDir=..\dist
OutputBaseFilename=AriWire-{#AppVersion}-setup
; Installs for the current user, so no administrator rights are needed.
PrivilegesRequired=lowest
DefaultDirName={autopf}\AriWire
DisableProgramGroupPage=yes
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
; Makes Explorer reload icons and file associations.
ChangesAssociations=yes
Compression=lzma2
SolidCompression=yes

[Languages]
Name: "en"; MessagesFile: "compiler:Default.isl"
Name: "ru"; MessagesFile: "compiler:Languages\Russian.isl"

[CustomMessages]
en.ProjectType=AriWire project
ru.ProjectType=Проект AriWire
en.Associate=Open .ariwire files with AriWire
ru.Associate=Открывать файлы .ariwire программой AriWire

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; Flags: unchecked
Name: "associate"; Description: "{cm:Associate}"

[InstallDelete]
; Removes the Python libraries of the previous version. Projects, libraries and plugins of the
; user are in another folder, %APPDATA%\AriWire, and are never touched.
Type: filesandordirs; Name: "{app}\_internal"

[Files]
Source: "..\dist\AriWire\*"; DestDir: "{app}"; Flags: recursesubdirs ignoreversion

[Icons]
Name: "{autoprograms}\AriWire"; Filename: "{app}\ariwire-gui.exe"
Name: "{autodesktop}\AriWire"; Filename: "{app}\ariwire-gui.exe"; Tasks: desktopicon

[Registry]
; The first two entries only remove their keys if these are empty. The uninstaller works in
; reverse order, so they are processed last.
Root: HKA; Subkey: "Software\Classes\.ariwire"; Flags: uninsdeletekeyifempty; Tasks: associate
Root: HKA; Subkey: "Software\Classes\Applications\ariwire-gui.exe"; Flags: uninsdeletekeyifempty; Tasks: associate
Root: HKA; Subkey: "Software\Classes\.ariwire\OpenWithProgids"; ValueType: string; ValueName: "AriWire.Project"; ValueData: ""; Flags: uninsdeletevalue uninsdeletekeyifempty; Tasks: associate
Root: HKA; Subkey: "Software\Classes\AriWire.Project"; ValueType: string; ValueName: ""; ValueData: "{cm:ProjectType}"; Flags: uninsdeletekey; Tasks: associate
Root: HKA; Subkey: "Software\Classes\AriWire.Project\DefaultIcon"; ValueType: string; ValueName: ""; ValueData: "{app}\ariwire-gui.exe,0"; Tasks: associate
Root: HKA; Subkey: "Software\Classes\AriWire.Project\shell\open\command"; ValueType: string; ValueName: ""; ValueData: """{app}\ariwire-gui.exe"" ""%1"""; Tasks: associate
Root: HKA; Subkey: "Software\Classes\Applications\ariwire-gui.exe\SupportedTypes"; ValueType: string; ValueName: ".ariwire"; ValueData: ""; Flags: uninsdeletekey; Tasks: associate

[Run]
Filename: "{app}\ariwire-gui.exe"; Description: "{cm:LaunchProgram,AriWire}"; Flags: nowait postinstall skipifsilent
