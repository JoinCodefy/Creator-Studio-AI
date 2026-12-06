; Inno Setup 6 Script for Creator Studio AI (AI Video Editor)
; Compile with: iscc desktop\creator_studio_ai.iss
; Requires PyInstaller output inside ..\dist_windows\CreatorStudioAI\

#define MyAppName "AI Video Editor (Creator Studio AI)"
#define MyAppVersion "1.0.0"
#define MyAppPublisher "Creator Studio AI"
#define MyAppExeName "CreatorStudioAI.exe"

[Setup]
AppId={{8E3E12A4-5F14-4C9B-9E2E-7A4D8B91C101}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
DefaultDirName={autopf}\AI Video Editor
DefaultGroupName=AI Video Editor
AllowNoIcons=yes
OutputDir=..\dist_windows\installer
OutputBaseFilename=AIVideoEditor-Setup-v{#MyAppVersion}
Compression=lzma2/normal
SolidCompression=yes
WizardStyle=modern
PrivilegesRequired=lowest

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"

[Files]
Source: "..\dist_windows\CreatorStudioAI\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{group}\AI Video Editor"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\AI Video Editor"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,AI Video Editor}"; Flags: nowait postinstall skipifsilent
