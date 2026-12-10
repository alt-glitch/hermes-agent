# The Windows bundle of the commit checked out here: an MSIX for this machine (x64 or ARM64).
#
#   packaging\bundle\build.ps1 [-Ref REF] [-Out DIR] [-Version X.Y.Z.0] [-Publisher 'CN=...']
#   packaging\bundle\build.ps1 -Combine x64.msix,arm64.msix [-Out DIR]     one .msixbundle of both
#
# `hermes pm bundle` stages the payload for win32-x64 or win32-arm64 (each architecture builds on
# its own host); AppxManifest.xml declares the `hermes.exe` execution alias for the payload's
# launcher; makeappx from the Windows SDK packs it. Packages are unsigned: signtool and the Store
# identity belong to the release pipeline. macOS and Linux: packaging/bundle/build.sh.
[CmdletBinding()]
param(
    [string]$Ref = 'HEAD',
    [string]$Out = '',
    [string]$Version = '',
    [string]$Publisher = 'CN=Nous Research',
    [string[]]$Combine = @()
)
$ErrorActionPreference = 'Continue'
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
if (-not $Out) { $Out = Join-Path $repo 'dist' }
[void][IO.Directory]::CreateDirectory($Out)

function Fail([string]$Text) { Write-Host "build.ps1: $Text"; exit 1 }

function Find-MakeAppx {
    $command = Get-Command makeappx.exe -ErrorAction SilentlyContinue
    if ($command) { return $command.Source }
    $host_arch = if ($env:PROCESSOR_ARCHITECTURE -eq 'ARM64') { 'arm64' } else { 'x64' }
    $found = Get-ChildItem "${env:ProgramFiles(x86)}\Windows Kits\10\bin\*\$host_arch\makeappx.exe" -ErrorAction SilentlyContinue |
        Sort-Object FullName | Select-Object -Last 1
    if (-not $found) { Fail 'makeappx.exe not found: install the Windows SDK' }
    return $found.FullName
}
$makeappx = Find-MakeAppx

if ($Combine) {
    $stage = Join-Path ([IO.Path]::GetTempPath()) "hermes-msixbundle-$PID"
    [void][IO.Directory]::CreateDirectory($stage)
    foreach ($package in $Combine) { Copy-Item -LiteralPath $package -Destination $stage }
    $name = [IO.Path]::GetFileNameWithoutExtension($Combine[0]) -replace '-(x64|arm64)$', ''
    & $makeappx bundle /o /d $stage /p (Join-Path $Out "$name.msixbundle")
    $code = $LASTEXITCODE
    Remove-Item -Recurse -Force -LiteralPath $stage
    exit $code
}

$arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
$arch = switch ($arch) { 'ARM64' { 'arm64' } 'AMD64' { 'x64' } default { Fail "unsupported architecture $arch" } }
if (-not $Version) {
    $tag = git -C $repo describe --tags --exact-match --match 'v[0-9]*' $Ref 2>$null
    $Version = if ($LASTEXITCODE -eq 0 -and $tag -match '^v(\d+)\.(\d+)\.(\d+)$') { "$($Matches[1]).$($Matches[2]).$($Matches[3]).0" } else { '0.0.0.0' }
}

$work = Join-Path ([IO.Path]::GetTempPath()) "hermes-msix-$PID"
$stage = Join-Path $work 'stage'
try {
    $shell = (Get-Process -Id $PID).Path
    $python = & $shell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'packaging\install.ps1') -InstallDir $repo -PrintPython |
        Select-Object -Last 1
    if ($LASTEXITCODE -ne 0) { Fail 'no Python to run pm' }
    $env:PYTHONPATH = Join-Path $repo 'src'
    Push-Location -LiteralPath (Join-Path $repo 'src')
    & $python -s -m pm bundle --ref $Ref --out (Join-Path $stage 'payload')
    $bundled = $LASTEXITCODE -eq 0
    Pop-Location
    if (-not $bundled) { Fail 'pm bundle failed' }
    $manifest = Get-Content -Raw -LiteralPath (Join-Path $stage 'payload\manifest.json') | ConvertFrom-Json
    $launcher = 'payload\' + ($manifest.runtime.commands.hermes -replace '/', '\')
    # An execution alias can only name an .exe; a .cmd launcher cannot be packaged.
    if (-not $launcher.EndsWith('.exe')) { Fail "the payload launcher is $launcher; an MSIX needs an .exe launcher" }

    $assets = Join-Path $stage 'Assets'
    [void][IO.Directory]::CreateDirectory($assets)
    foreach ($logo in 'StoreLogo.png', 'Square150x150Logo.png', 'Square44x44Logo.png') {
        Copy-Item -LiteralPath (Join-Path $repo 'assets\dmg-volume.png') -Destination (Join-Path $assets $logo)
    }
    $xml = @"
<?xml version="1.0" encoding="utf-8"?>
<Package xmlns="http://schemas.microsoft.com/appx/manifest/foundation/windows10"
         xmlns:uap="http://schemas.microsoft.com/appx/manifest/uap/windows10"
         xmlns:uap3="http://schemas.microsoft.com/appx/manifest/uap/windows10/3"
         xmlns:desktop="http://schemas.microsoft.com/appx/manifest/desktop/windows10"
         xmlns:rescap="http://schemas.microsoft.com/appx/manifest/foundation/windows10/restrictedcapabilities"
         IgnorableNamespaces="uap uap3 desktop rescap">
  <Identity Name="NousResearch.HermesAgent" Publisher="$Publisher" Version="$Version" ProcessorArchitecture="$arch" />
  <Properties>
    <DisplayName>Hermes Agent</DisplayName>
    <PublisherDisplayName>Nous Research</PublisherDisplayName>
    <Logo>Assets\StoreLogo.png</Logo>
  </Properties>
  <Dependencies>
    <TargetDeviceFamily Name="Windows.Desktop" MinVersion="10.0.22621.0" MaxVersionTested="10.0.26100.0" />
  </Dependencies>
  <Resources><Resource Language="en-us" /></Resources>
  <Applications>
    <Application Id="Hermes" Executable="$launcher" EntryPoint="Windows.FullTrustApplication">
      <uap:VisualElements DisplayName="Hermes Agent" Description="Hermes Agent" BackgroundColor="transparent"
                          Square150x150Logo="Assets\Square150x150Logo.png" Square44x44Logo="Assets\Square44x44Logo.png"
                          AppListEntry="none" />
      <Extensions>
        <uap3:Extension Category="windows.appExecutionAlias" Executable="$launcher" EntryPoint="Windows.FullTrustApplication">
          <uap3:AppExecutionAlias><desktop:ExecutionAlias Alias="hermes.exe" /></uap3:AppExecutionAlias>
        </uap3:Extension>
      </Extensions>
    </Application>
  </Applications>
  <Capabilities><rescap:Capability Name="runFullTrust" /></Capabilities>
</Package>
"@
    [IO.File]::WriteAllText((Join-Path $stage 'AppxManifest.xml'), $xml)
    $commit = git -C $repo rev-parse --short $Ref
    $package = Join-Path $Out "hermes-agent-$commit-$arch.msix"
    & $makeappx pack /o /d $stage /p $package
    if ($LASTEXITCODE -ne 0) { Fail 'makeappx pack failed' }
    Write-Host "built $package"
} finally {
    if ([IO.Directory]::Exists($work)) { Remove-Item -Recurse -Force -LiteralPath $work }
}
