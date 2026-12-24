# PoeDeck for Windows

PoeDeck's Windows 11 x64 edition opens the Main deck in a standard WinUI 3 window. It includes the system overview, CPU and memory readings, connectivity, power status, and shortcuts to everyday Windows apps and settings. The Settings flyout controls the refresh interval and clock seconds.

PoeDeck is licensed under [GPL-3.0-only](LICENSE). See the [project notices](../NOTICE).
Distribute the installer with its matching source, build scripts and any changes.
The Windows CI artifact includes a source archive from the same commit.

## Build the Windows test installer

Use a Windows 11 x64 build machine with:

- The .NET 10 SDK and the Windows 11 SDK 10.0.26100.
- Visual Studio or Build Tools with the **Desktop development with C++** workload and an x64 Visual C++ redistributable folder. Use a Developer PowerShell so `VCToolsRedistDir` is available, or supply the folder explicitly.
- Inno Setup 6.3 or later. Supply `-InnoCompiler` if `ISCC.exe` is outside the default location.
- Network access to NuGet for the first build. The project pins the Windows App SDK package.

From the repository root in Developer PowerShell:

```powershell
Set-Location windows
dotnet run --project .\Tests\PoeDeck.Tests.csproj -c Release
.\build-installer.ps1 -Version 0.1.0
```

If the Visual C++ redistributable folder needs to be supplied, pass `-VcRuntimeDirectory 'C:\path\to\Redist\MSVC\<version>\x64\Microsoft.VC143.CRT'`. Use the matching redistributable directory from your Visual Studio installation, which may have a different CRT generation name.

The script runs the following self-contained publish and compiles the resulting payload with Inno Setup:

```powershell
dotnet publish .\PoeDeck\PoeDeck.csproj -c Release -r win-x64 -p:Platform=x64 -p:PoeDeckVersion=0.1.0 --self-contained true -o .\artifacts\0.1.0\publish
```

Expected installer path is `windows\artifacts\0.1.0\PoeDeck-Setup.exe`. The default build is an **unsigned local test build**. See the [signing and VM verification guide](docs/signing-and-verification.md).

## Install and upgrade

Run the built `PoeDeck-Setup.exe` as a standard user on Windows 11 x64. Setup installs `PoeDeck.exe` and its supporting files in `%LOCALAPPDATA%\Programs\PoeDeck`, adds **PoeDeck** to Start, and registers it in **Settings → Apps → Installed apps**. The app-local payload includes the .NET runtime, Windows App SDK frameworks, and the x64 Visual C++ CRT. Users run the installer and need no developer tools or separate runtime installers. [Microsoft self-contained deployment guide](https://learn.microsoft.com/en-us/windows/apps/package-and-deploy/self-contained-deploy/deploy-self-contained-apps)

Close PoeDeck before running another build of the installer. The installer uses a fixed application ID and install location across versions. The same Start shortcut and uninstall registration are reused.

Deck preferences are stored at `%LOCALAPPDATA%\PoeDeck\Windows\MainDeck.json`. Setup and upgrades preserve this file. Uninstall removes the app, shortcut, and registration and leaves user data in that directory. Delete the user data directory manually if you want a clean start.

## Windows versioning

Use the Windows project version and installer `-Version` independently of the Linux release version. A future Windows release tag would be `windows-v0.1.0`. Bare `vX.Y.Z` tags are reserved for Linux because its bootstrapper selects that format. This directory contains the Windows project, tests, installer definition, and documentation.
