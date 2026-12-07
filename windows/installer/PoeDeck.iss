#ifndef PoeDeckVersion
  #error PoeDeckVersion is required.
#endif
#ifndef PayloadDir
  #error PayloadDir is required.
#endif
#ifndef ArtifactDir
  #error ArtifactDir is required.
#endif

[Setup]
AppId={{146C752F-F244-4F24-8DE1-29AD71AC2563}
AppName=PoeDeck
AppVersion={#PoeDeckVersion}
AppPublisher=PoeDeck contributors
AppPublisherURL=https://github.com/cyberpoe-uk/PoeDeck
DefaultDirName={localappdata}\Programs\PoeDeck
UsePreviousAppDir=yes
DisableDirPage=yes
DisableProgramGroupPage=yes
PrivilegesRequired=lowest
ArchitecturesAllowed=x64os
ArchitecturesInstallIn64BitMode=x64os
MinVersion=10.0.22000
Uninstallable=yes
UninstallDisplayName=PoeDeck
UninstallDisplayIcon={app}\PoeDeck.exe
AppMutex=Local\PoeDeck.Windows.MainDeck
CloseApplications=no
RestartApplications=no
SetupIconFile=..\PoeDeck\Assets\PoeDeck.ico
WizardStyle=modern
Compression=lzma2
SolidCompression=yes
OutputDir={#ArtifactDir}
OutputBaseFilename=PoeDeck-Setup
#ifdef SignInstaller
SignTool=PoeDeck
SignedUninstaller=yes
#endif

[Files]
Source: "{#PayloadDir}\*"; DestDir: "{app}"; Flags: ignoreversion recursesubdirs createallsubdirs

[Icons]
Name: "{userprograms}\PoeDeck"; Filename: "{app}\PoeDeck.exe"; WorkingDir: "{app}"
