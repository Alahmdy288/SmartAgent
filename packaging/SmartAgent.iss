; Windows installer recipe for the PyInstaller onedir output; built with Inno Setup 6.
#ifndef MyAppVersion
  #error MyAppVersion must be supplied by build_setup.bat from version.py
#endif
#define MyAppName "SmartAgent"
[Setup]
AppId={{9F6E12ED-765F-4964-8706-DC9C8F70DEA5}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
DefaultDirName={localappdata}\Programs\SmartAgent
DefaultGroupName=SmartAgent
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
OutputDir=..\dist
OutputBaseFilename=SmartAgent_Windows_v{#MyAppVersion}_Setup
SetupIconFile=SmartAgent.ico
UninstallDisplayIcon={app}\SmartAgent.exe
Compression=lzma2
SolidCompression=yes
WizardStyle=modern
CloseApplications=yes
RestartApplications=no
DisableProgramGroupPage=yes
[Files]
Source: "..\dist\SmartAgent\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
[Icons]
Name: "{group}\SmartAgent"; Filename: "{app}\SmartAgent.exe"
Name: "{autodesktop}\SmartAgent"; Filename: "{app}\SmartAgent.exe"; Tasks: desktopicon
[Tasks]
Name: "desktopicon"; Description: "Create a desktop shortcut"; Flags: unchecked
[Run]
Filename: "{app}\SmartAgent.exe"; Description: "Launch SmartAgent"; Flags: nowait postinstall skipifsilent
; No [UninstallDelete] for %LOCALAPPDATA%\SmartAgent; user data remains intact.
