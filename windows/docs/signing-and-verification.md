# Windows signing and clean-VM verification

## Local testing

The default build produces unsigned PoeDeck and Setup executables for private review. Run them only where your existing Windows policy permits unsigned test builds. If your organisation requires signatures for testing, use an approved lab-only certificate in a disposable test VM. Keep its private key out of the repository, and limit any trust configuration to your test environment. Leave Windows security protections enabled.

## Public distribution

Public distribution requires a separately approved Authenticode signing identity and a trusted timestamp service. Keep the signing credentials in an approved signing service, protected certificate store, or hardware-backed key store. Use a test certificate only in your lab.

1. Prepare the payload with `./build-installer.ps1 -Version 0.1.0 -PreparePayloadOnly`.
2. Sign the app's own `artifacts\0.1.0\publish\PoeDeck.exe` using SignTool or the approved signing client. Use SHA-256 for the file digest and, where supported by the signing identity, SHA-256 with an RFC 3161 timestamp.
3. Configure Inno Setup's signing command under the name `PoeDeck`. It must accept the file argument supplied by Inno Setup. Compile the same installer definition with the signed payload and `SignInstaller` enabled. This configuration signs Setup and its uninstaller.
4. Verify the public signature and timestamp on the app, Setup, and an installed test uninstaller with `signtool verify /pa /all /v <file>`. Record the final Setup SHA-256 after signing. [Microsoft SignTool documentation](https://learn.microsoft.com/en-us/windows/win32/seccrypto/signtool) · [Inno Setup signing configuration](https://jrsoftware.org/inno-setup/documentation/topic_setup_signtool.htm)

Example Inno Setup command from the `windows` directory after configuring the signing tool and signing the payload:

```powershell
$compiler = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe"
$artifact = (Resolve-Path .\artifacts\0.1.0).Path
& $compiler /DSignInstaller /DPoeDeckVersion=0.1.0 "/DPayloadDir=$artifact\publish" "/DArtifactDir=$artifact" .\installer\PoeDeck.iss
```

## Clean Windows 11 x64 VM checklist

Use a disposable VM and a standard Windows account. Leave it free of developer tools and independently installed app runtimes to exercise the bundled payload.

1. On the build machine create version `0.1.0` and a separate upgrade fixture with `./build-installer.ps1 -Version 0.1.1`. The second build changes the Windows app and installer version used by this test. Copy both installers to clearly labelled directories on the VM.
2. Run the first installer. Confirm Setup completes from the standard account, **PoeDeck** appears once in Installed apps, and Start opens the Main deck. Confirm the system, performance, connectivity, and power cards render. Use the Calculator or File Explorer shortcut.
3. Change the refresh interval to **10 seconds** and turn off clock seconds. Exit and reopen PoeDeck to check that both preferences persisted.
4. Exit PoeDeck and install the `0.1.1` fixture. Confirm the Installed apps version, single Start shortcut, and original install location. Open PoeDeck and verify both preferences.
5. Uninstall from Installed apps. Confirm that the app files, registration, and Start shortcut are removed. Confirm that `%LOCALAPPDATA%\PoeDeck\Windows\MainDeck.json` still contains the test preferences. Delete that disposable profile or directory at the end of the test.

Record the Windows build, architecture, account type, installer hashes, signing status, and observed result for each step.
