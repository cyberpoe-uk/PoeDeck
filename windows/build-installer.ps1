[CmdletBinding()]
param(
    [ValidatePattern('^\d+\.\d+\.\d+$')]
    [string]$Version = '0.1.0',
    [string]$VcRuntimeDirectory,
    [string]$InnoCompiler = "${env:ProgramFiles(x86)}\Inno Setup 6\ISCC.exe",
    [switch]$PreparePayloadOnly
)

$ErrorActionPreference = 'Stop'
Set-StrictMode -Version Latest

if ([Environment]::OSVersion.Platform -ne [PlatformID]::Win32NT -or
    [Environment]::OSVersion.Version.Build -lt 22000 -or
    [System.Runtime.InteropServices.RuntimeInformation]::OSArchitecture -ne
        [System.Runtime.InteropServices.Architecture]::X64) {
    throw 'Run this script on Windows 11 x64.'
}
if (!$VcRuntimeDirectory -and $env:VCToolsRedistDir) {
    $VcRuntimeDirectory = Get-ChildItem (Join-Path $env:VCToolsRedistDir 'x64') -Directory |
        Where-Object { $_.Name -match '^Microsoft\.VC\d+\.CRT$' } |
        Sort-Object Name -Descending | Select-Object -First 1 -ExpandProperty FullName
}
if (!$VcRuntimeDirectory -or !(Test-Path -LiteralPath (Join-Path $VcRuntimeDirectory 'vcruntime140.dll'))) {
    throw 'Supply the x64 Microsoft.VC*.CRT redistributable directory from the Visual Studio C++ workload.'
}
if (!$PreparePayloadOnly -and !(Test-Path -LiteralPath $InnoCompiler -PathType Leaf)) {
    throw 'Supply the path to ISCC.exe from Inno Setup 6.3 or newer.'
}
$crtFiles = @(Get-ChildItem -LiteralPath $VcRuntimeDirectory -File -Filter '*.dll')
foreach ($required in @('vcruntime140.dll', 'vcruntime140_1.dll', 'msvcp140.dll')) {
    if ($required -notin $crtFiles.Name) {
        throw "Visual C++ app-local runtime is missing $required."
    }
}

$artifact = Join-Path $PSScriptRoot "artifacts\$Version"
$publish = Join-Path $artifact 'publish'
$installer = Join-Path $artifact 'PoeDeck-Setup.exe'
Push-Location $PSScriptRoot
try {
    if (Test-Path -LiteralPath $publish) {
        Remove-Item -LiteralPath $publish -Recurse -Force
    }
    if (Test-Path -LiteralPath $installer) {
        Remove-Item -LiteralPath $installer -Force
    }

    & dotnet publish 'PoeDeck/PoeDeck.csproj' -c Release -r win-x64 -p:Platform=x64 `
        "-p:PoeDeckVersion=$Version" --self-contained true -o $publish
    if ($LASTEXITCODE -ne 0) { throw "dotnet publish exited with $LASTEXITCODE." }

    # Keep the Visual C++ redistributable app-local for standard-user installs.
    foreach ($dll in $crtFiles) {
        Copy-Item -LiteralPath $dll.FullName -Destination $publish
    }
    $repo = Split-Path -Parent $PSScriptRoot
    foreach ($notice in @('LICENSE', 'NOTICE', 'LICENSE.PoeDash', 'LICENSE.PoeDeploy')) {
        Copy-Item -LiteralPath (Join-Path $repo $notice) -Destination $publish
    }

    foreach ($required in @('PoeDeck.exe', 'PoeDeck.dll', 'Microsoft.UI.Xaml.dll', 'coreclr.dll')) {
        if (!(Test-Path -LiteralPath (Join-Path $publish $required) -PathType Leaf)) {
            throw "Incomplete WinUI publish. Missing $required."
        }
    }

    if (!(Test-Path -LiteralPath (Join-Path $publish 'PoeDeck.pri') -PathType Leaf) -and
        !(Test-Path -LiteralPath (Join-Path $publish 'resources.pri') -PathType Leaf)) {
        throw 'Incomplete WinUI publish. Missing the application resource index.'
    }

    if ($PreparePayloadOnly) {
        Write-Output "Publish payload: $publish"
        return
    }

    & $InnoCompiler "/DPoeDeckVersion=$Version" "/DPayloadDir=$publish" "/DArtifactDir=$artifact" 'installer/PoeDeck.iss'
    if ($LASTEXITCODE -ne 0 -or !(Test-Path -LiteralPath $installer -PathType Leaf)) {
        throw "Installer compilation failed with exit code $LASTEXITCODE."
    }

    Write-Output "Installer: $installer"
    Get-AuthenticodeSignature -LiteralPath $installer | Select-Object Status, StatusMessage
    Get-FileHash -LiteralPath $installer -Algorithm SHA256 | Select-Object Hash, Path
}
finally {
    Pop-Location
}
