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
$ErrorActionPreference = 'Stop'
$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..\..'))
if (-not $Out) { $Out = Join-Path $repo 'dist' }
$Out = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($Out)

function Fail([string]$Text) { throw "build.ps1: $Text" }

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

# The SDK works on a new directory. No Python dependency for -Combine.
Add-Type -AssemblyName System.IO.Compression

function Get-FolderStamp([string]$Path) {
    $dir = [IO.DirectoryInfo]::new($Path)
    for ($p = $dir; $null -ne $p; $p = $p.Parent) {
        if (-not $p.Exists -or $p.Attributes -band [IO.FileAttributes]::ReparsePoint) { Fail "missing or linked directory $p" }
    }
    return $dir.CreationTimeUtc.Ticks
}

function Get-PackageStamp([string]$Path) {
    try { $attributes = [IO.File]::GetAttributes($Path) }
    catch [IO.FileNotFoundException] { return $null }
    if ($attributes -band ([IO.FileAttributes]::Directory -bor [IO.FileAttributes]::ReparsePoint)) {
        Fail "expected a regular package at $Path"
    }
    $file = [IO.File]::OpenRead($Path)
    try {
        $zip = [IO.Compression.ZipArchive]::new($file, [IO.Compression.ZipArchiveMode]::Read, $true)
        try {
            $root = if ($Path.EndsWith('.msixbundle')) { 'Bundle' } else { 'Package' }
            $member = if ($root -eq 'Bundle') { 'AppxMetadata/AppxBundleManifest.xml' } else { 'AppxManifest.xml' }
            $entry = $zip.GetEntry($member)
            if (-not $zip.GetEntry('[Content_Types].xml') -or -not $entry -or $entry.Length -gt 8MB) {
                Fail "missing or invalid manifest in $Path"
            }
            $reader = [Xml.XmlReader]::Create($entry.Open())
            try {
                [void]$reader.MoveToContent()
                if ($reader.LocalName -cne $root) { Fail "unexpected manifest in $Path" }
                $namespace = $reader.NamespaceURI
                $found = $false
                while ($reader.Read()) {
                    if ($reader.NodeType -eq [Xml.XmlNodeType]::Element -and $reader.Depth -eq 1 -and
                        $reader.LocalName -ceq 'Identity' -and $reader.NamespaceURI -ceq $namespace) {
                        if ($found -or $reader.GetAttribute('Name') -cne 'NousResearch.HermesAgent') {
                            Fail "unexpected identity in $Path"
                        }
                        $found = $true
                    }
                }
                if (-not $found) { Fail "missing identity in $Path" }
            } finally { $reader.Dispose() }
        } finally { $zip.Dispose() }
        $file.Position = 0
        return (Get-FileHash -Algorithm SHA256 -InputStream $file).Hash
    } finally { $file.Dispose() }
}

function Publish-Package([string]$Mode, [string]$Name) {
    $package = Join-Path $Out $Name
    $archive = Join-Path $work $Name
    $before = Get-PackageStamp $package
    & $makeappx $Mode /d $stage /p $archive
    if ($LASTEXITCODE -ne 0) { Fail "makeappx $Mode failed" }

    # Serialize the final check and swap against other builds. A failed or
    # interrupted SDK invocation never has a path to an existing release.
    if ((Get-FolderStamp $Out) -ne $destination) { Fail "output directory changed during build of $package" }
    $lock = [IO.FileStream]::new("$package.lock", [IO.FileMode]::CreateNew, [IO.FileAccess]::Write,
                                 [IO.FileShare]::None, 1, [IO.FileOptions]::DeleteOnClose)
    try {
        if ((Get-FolderStamp $Out) -ne $destination -or (Get-FolderStamp $work) -ne $created -or
            -not (Get-PackageStamp $archive) -or (Get-PackageStamp $package) -cne $before) {
            Fail "archive or destination changed during build of $package"
        }
        if ($before) {
            $backup = Join-Path $work "prior-$Name"
            $script:retain = $true
            [IO.File]::Replace($archive, $package, $backup)
            if ((Get-PackageStamp $backup) -cne $before) { Fail "unexpected previous package at $backup" }
            $script:retain = $false
        } else {
            [IO.File]::Move($archive, $package)
        }
    } finally { $lock.Dispose() }
    Write-Host "built $package"
}

function Build-Package {
    if ($Combine) {
        foreach ($package in $Combine) {
            $path = $ExecutionContext.SessionState.Path.GetUnresolvedProviderPathFromPSPath($package)
            [IO.File]::Copy($path, (Join-Path $stage ([IO.Path]::GetFileName($path))), $false)
        }
        $name = [IO.Path]::GetFileNameWithoutExtension($Combine[0]) -replace '-(x64|arm64)$', ''
        Publish-Package bundle "$name.msixbundle"
        return
    }

    $arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    $arch = switch ($arch) { 'ARM64' { 'arm64' } 'AMD64' { 'x64' } default { Fail "unsupported architecture $arch" } }
    $commit = git -C $repo rev-parse --verify --end-of-options "$Ref^{commit}"
    if ($LASTEXITCODE -ne 0 -or $commit -cnotmatch '^[a-f0-9]{40}([a-f0-9]{24})?$') { Fail "invalid commit $Ref" }
    $short = git -C $repo rev-parse --short $commit
    if ($LASTEXITCODE -ne 0) { Fail 'cannot name package' }
    if (-not $Version) {
        $tags = git -C $repo tag --points-at $commit --sort=-version:refname
        if ($LASTEXITCODE -ne 0) { Fail 'cannot resolve version' }
        $Version = '0.0.0.0'
        foreach ($tag in $tags) {
            if ($tag -cmatch '^v([0-9]+\.[0-9]+\.[0-9]+)$') { $Version = $Matches[1] + '.0'; break }
        }
    }
    if ($Version -notmatch '^[0-9]+\.[0-9]+\.[0-9]+\.0$') { Fail 'expected -Version X.Y.Z.0' }
    $Publisher = [Security.SecurityElement]::Escape($Publisher)
    $shell = (Get-Process -Id $PID).Path
    $python = & $shell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $repo 'packaging\install.ps1') -InstallDir $repo -PrintPython |
        Select-Object -Last 1
    if ($LASTEXITCODE -ne 0 -or -not $python) { Fail 'no Python to run pm' }
    $oldPath = $env:PYTHONPATH
    Push-Location -LiteralPath (Join-Path $repo 'src')
    try {
        $env:PYTHONPATH = Join-Path $repo 'src'
        & $python -s -m pm bundle --ref $commit --out (Join-Path $stage 'payload')
        if ($LASTEXITCODE -ne 0) { Fail 'pm bundle failed' }
    } finally {
        $env:PYTHONPATH = $oldPath
        Pop-Location
    }
    $manifest = Get-Content -Raw -LiteralPath (Join-Path $stage 'payload\manifest.json') | ConvertFrom-Json
    $launcher = 'payload\bin\hermes.exe'
    if ($manifest.commit -cne $commit -or $manifest.target -cne "win32-$arch" -or
        $manifest.runtime.commands.hermes -cne 'bin/hermes.exe' -or -not [IO.File]::Exists((Join-Path $stage $launcher))) {
        Fail 'unexpected payload revision, architecture or launcher'
    }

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
    Publish-Package pack "hermes-agent-$short-$arch.msix"
}

# Check existing ancestors before creating missing folders. Keep both the
# archive and the output on one volume for atomic replacement.
$parent = [IO.DirectoryInfo]::new($Out)
while (-not $parent.Exists -and $null -ne $parent.Parent) { $parent = $parent.Parent }
[void](Get-FolderStamp $parent.FullName)
[void][IO.Directory]::CreateDirectory($Out)
$destination = Get-FolderStamp $Out
$name = '.hermes-build-' + [guid]::NewGuid().ToString('N')
$work = (New-Item -Path $Out -Name $name -ItemType Directory).FullName
$created = Get-FolderStamp $work
$script:retain = $false
try {
    $stage = Join-Path $work 'stage'
    [void][IO.Directory]::CreateDirectory($stage)
    Build-Package
} finally {
    if ($script:retain) {
        Write-Warning "Check $work for the previous package after the interrupted replacement"
    } elseif ((Get-FolderStamp $Out) -eq $destination -and (Get-FolderStamp $work) -eq $created) {
        [IO.Directory]::Delete($work, $true)
    }
}
