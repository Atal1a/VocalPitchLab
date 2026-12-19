#ifndef UpdateDir
  #error UpdateDir required
#endif
#ifndef AppVersion
  #error AppVersion required
#endif
#ifndef FromVersion
  #error FromVersion required
#endif
#ifndef AppIdentity
  #define AppIdentity "VocalPitchLab.LocalPreview"
#endif
[Setup]
AppId={#AppIdentity}
AppName=VocalPitchLab
AppVersion={#AppVersion}
AppPublisher=VocalPitchLab
VersionInfoDescription=VocalPitchLab 更新程序
DefaultDirName={localappdata}\Programs\VocalPitchLab
DefaultGroupName=VocalPitchLab
PrivilegesRequired=lowest
ArchitecturesAllowed=x64compatible
ArchitecturesInstallIn64BitMode=x64compatible
UsePreviousAppDir=yes
UsePreviousGroup=yes
OutputDir={#UpdateDir}
#ifdef CpuPackage
OutputBaseFilename=VocalPitchLab-{#AppVersion}-windows-x64-cpu-update-from-{#FromVersion}
#else
OutputBaseFilename=VocalPitchLab-{#AppVersion}-windows-x64-update-from-{#FromVersion}
#endif
#ifdef RuntimeUpdate
Compression=lzma2/ultra64
DiskSpanning=yes
DiskSliceSize=1500000000
#else
Compression=lzma2/max
#endif
SolidCompression=yes
#ifdef BackupSize
ExtraDiskSpaceRequired={#BackupSize}
#endif
SetupIconFile=..\assets\vocalpitch.ico
UninstallDisplayIcon={app}\assets\vocalpitch.ico
#ifdef InstalledSize
UninstallDisplaySize={#InstalledSize}
#endif
LicenseFile=..\LICENSE
WizardStyle=modern
ShowLanguageDialog=no
LanguageDetectionMethod=none
UsePreviousLanguage=no
DisableProgramGroupPage=yes
CloseApplications=no
RestartApplications=no
SetupMutex=VocalPitchLab.Update
CreateUninstallRegKey=not IsPackageValidation
Uninstallable=not IsPackageValidation
[Languages]
Name: "chinesesimp"; MessagesFile: "compiler:Languages\ChineseSimplified.isl"
[Files]
Source: "{#UpdateDir}\checks.tsv"; Flags: dontcopy
Source: "{#UpdateDir}\removed.tsv"; Flags: dontcopy
Source: "{#UpdateDir}\changed.txt"; Flags: dontcopy
#include UpdateDir + "\files.iss"
[Code]
#include "update_guard.iss"
