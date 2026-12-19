; HMZ Video Studio Pro — Inno Setup Installer Script
; Non-admin installation (PrivilegesRequired=lowest), Bilingual Arabic/English, Optional Desktop Shortcut

#define MyAppName "HMZ Video Studio Pro"
; The version comes from the application, not from a second copy that drifts: build.bat writes
; build\version.iss from APP_VERSION in video_studio_i18n.py, and this file includes it. Pass
; /DMyAppVersion=1.2.3 to ISCC only to override deliberately for a one-off package.
#ifndef MyAppVersion
  #if FileExists("build\version.iss")
    #include "build\version.iss"
  #else
    #error build\version.iss is missing. Run "python tools\write_version_iss.py" (build.bat does it).
  #endif
#endif
#define MyAppPublisher "HMZ-Bytes"
#define MyAppURL "https://hmz67993.github.io/HMZ-Bytes/"
#define MyAppExeName "HMZVideoStudioPro.exe"

[Setup]
AppId={{8F4C92B1-7D3A-4E19-9A61-3E92C48D5B10}
AppName={#MyAppName}
AppVersion={#MyAppVersion}
AppPublisher={#MyAppPublisher}
AppPublisherURL={#MyAppURL}
AppSupportURL={#MyAppURL}
AppUpdatesURL={#MyAppURL}
DefaultDirName={autopf}\{#MyAppName}
DefaultGroupName={#MyAppName}
PrivilegesRequired=lowest
PrivilegesRequiredOverridesAllowed=dialog
OutputDir=installer_output
OutputBaseFilename=HMZVideoStudioPro_Setup_v{#MyAppVersion}
Compression=lzma2
SolidCompression=yes
WizardStyle=modern

[Languages]
Name: "english"; MessagesFile: "compiler:Default.isl"
#if FileExists(CompilerPath + "Languages\Arabic.isl")
Name: "arabic"; MessagesFile: "compiler:Languages\Arabic.isl"
#elif FileExists(CompilerPath + "Languages\Unofficial\Arabic.isl")
Name: "arabic"; MessagesFile: "compiler:Languages\Unofficial\Arabic.isl"
#endif

[Tasks]
Name: "desktopicon"; Description: "{cm:CreateDesktopIcon}"; GroupDescription: "{cm:AdditionalIcons}"; Flags: unchecked

[Files]
#if !FileExists("dist\HMZVideoStudioPro\HMZVideoStudioPro.exe")
  #error The folder artefact is missing. Run build.bat before compiling this installer.
#endif
#if !FileExists("dist\HMZVideoStudioPro\THIRD_PARTY_NOTICES.md")
  #error The licence notice is missing from the folder artefact; build.bat must copy it in.
#endif
#if !FileExists("dist\HMZVideoStudioPro\LICENSES\GPL-3.0.txt")
  #error The licence texts are missing from the folder artefact; build.bat must copy LICENSES in.
#endif
#if !FileExists("dist\HMZVideoStudioPro\EULA.md")
  #error The licence agreement is missing from the folder artefact; build.bat must copy EULA.md in.
#endif
#if !FileExists("dist\HMZVideoStudioPro\ffmpeg\ffmpeg.exe")
  #error The bundled FFmpeg is missing from the folder artefact; run tools\fetch_ffmpeg.py.
#endif
; One source, the folder artefact, for the program and for its paperwork alike. The notices and the
; licence texts are staged into that folder by build.bat, so copying them a second time from the
; repository root is exactly how the shipped notice drifts away from the binaries beside it.
Source: "dist\HMZVideoStudioPro\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs
; Optional signed manifest (only exists when tools\keys\manifest.key was used). Never ship tools\, tests\ or keys.
Source: "dist\integrity.json"; DestDir: "{app}"; Flags: ignoreversion skipifsourcedoesntexist

[Icons]
Name: "{group}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"
Name: "{autodesktop}\{#MyAppName}"; Filename: "{app}\{#MyAppExeName}"; Tasks: desktopicon

[Run]
Filename: "{app}\{#MyAppExeName}"; Description: "{cm:LaunchProgram,{#StringChange(MyAppName, '&', '&&')}}"; Flags: nowait postinstall skipifsilent

[UninstallRun]
Filename: "{app}\{#MyAppExeName}"; Parameters: "--remove-integrations"; Flags: runhidden

[UninstallDelete]
; Only the self-extraction cache of the single-file EXE. User data (settings, license, projects) is kept on purpose.
Type: filesandordirs; Name: "{localappdata}\HMZ-Bytes\VideoStudioPro"
