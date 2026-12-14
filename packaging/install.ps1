# Hermes Agent installer for Windows (x64 and ARM64).
#
#   irm https://hermes-agent.nousresearch.com/install.ps1 | iex
#   powershell -ExecutionPolicy Bypass -File install.ps1 -SkipBrowser
#
# Clones Hermes into $HermesHome\hermes-agent (git from PATH, else the pinned Git for Windows),
# finds or downloads a Python >= 3.14 to run pm, lets pm install the pinned tools and the Python
# environment, and puts <checkout>\.hermes\bin on the user PATH. Re-running converges: a clean
# checkout moves forward, and when pm fails after the move the checkout is put back, so the
# install that worked keeps working. `hermes` lands on PATH only once it runs.
#
#   -Channel stable|main   stable (default for the official main branch): the latest vX.Y.Z
#                          release; main: every commit. Under `irm | iex` use
#                          $env:HERMES_INSTALL_CHANNEL (iex passes no parameters).
#   -Branch NAME, -Commit SHA, -InstallDir PATH, -HermesHome PATH
#   -SkipBrowser           leave Chromium out, now and on later updates (`hermes pm install chromium`)
#   -SkipComputerUse       leave cua-driver out (`hermes pm install cua-driver`)
#   -IncludeDesktop       build Hermes Desktop from source (automatic on repair of an existing app)
#   -NonInteractive        skip the stages that ask questions. Alias: -SkipSetup
#   -InstallGatewayService | -NoGatewayService
#   -PrintPython           print a Python that can run pm for -InstallDir, downloading it if needed
#   -ShowResolvedPaths     print the paths this run would use, as JSON, and change nothing
#   Hermes-Setup's stage protocol: -Manifest, -Stage NAME -NonInteractive -Json, -ProtocolVersion
#
# $env:HERMES_REPO_URL may name another git URL or a local repository.
# The file is ASCII on purpose: Windows PowerShell reads a BOM-less script in the ANSI code page.
[CmdletBinding(PositionalBinding = $false)]
param(
    [string]$Branch = 'main',
    [string]$Commit = '',
    [string]$Channel = "$env:HERMES_INSTALL_CHANNEL",
    [string]$HermesHome = $(if ($env:HERMES_HOME) { $env:HERMES_HOME } else { Join-Path $env:LOCALAPPDATA 'hermes' }),
    [string]$InstallDir = "$env:HERMES_INSTALL_DIR",
    [switch]$Manifest,
    [string]$Stage = '',
    [switch]$Json,
    [switch]$ProtocolVersion,
    [switch]$NonInteractive,
    [switch]$SkipSetup,
    [switch]$IncludeDesktop,
    [switch]$InstallGatewayService,
    [switch]$NoGatewayService,
    [switch]$SkipBrowser,
    [switch]$SkipComputerUse,
    [switch]$PrintPython,
    [switch]$ShowResolvedPaths
)

# Native tools report failure through $LASTEXITCODE; under 'Stop', Windows PowerShell 5.1 would turn
# their stderr lines into terminating errors. Failures are thrown explicitly instead.
$ErrorActionPreference = 'Continue'
$ProgressPreference = 'SilentlyContinue'
$script:AsFile = [bool]{}.File
$script:Ok = [char]0x2713; $script:No = [char]0x2717; $script:Arrow = [char]0x2192; $script:Warn = [char]0x26A0
$script:Reason = ''
try { [Console]::OutputEncoding = [Text.Encoding]::UTF8 } catch { }
[Net.ServicePointManager]::SecurityProtocol = [Net.ServicePointManager]::SecurityProtocol -bor [Net.SecurityProtocolType]::Tls12

# BEGIN GENERATED from src/pm/lock.json packages.git (tests/integration/test_packaging_pins.py checks it)
$script:GitPins = @{
    'win32-arm64' = @{ Version = '2.56.1+1'; Url = 'https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.1/PortableGit-2.56.1-arm64.7z.exe'; Sha256 = '0dca0d9f760924a7e6752235d7dd6eb1a9b508ee714b6ed15d89252e5a58c5c9' }
    'win32-x64' = @{ Version = '2.56.1+1'; Url = 'https://github.com/git-for-windows/git/releases/download/v2.56.1.windows.1/PortableGit-2.56.1-64-bit.7z.exe'; Sha256 = '9dd04a608ceb5f6ab32a73709e0ecb159d211da71b697c45ff81f6dd0c6b49c7' }
}
$script:MirrorPrefix = 'https://hermes-assets.nousresearch.com/upstream/sha256/'
# END GENERATED

# config comes before python-deps, so the new `hermes` is tried against the files it will read.
$Stages = @('prerequisites', 'repository', 'config', 'python-deps', 'command', 'setup', 'gateway', 'complete')
$Titles = @{
    'prerequisites' = @('System prerequisites', 'runtime', $false)
    'repository'    = @('Download Hermes Agent', 'runtime', $false)
    'python-deps'   = @('Install tools and Python dependencies', 'runtime', $false)
    'config'        = @('Prepare config and skills', 'configuration', $false)
    'command'       = @('Install the hermes command', 'runtime', $false)
    'setup'         = @('Configure API keys and settings', 'configuration', $true)
    'gateway'       = @('Configure gateway service', 'configuration', $true)
    'complete'      = @('Finish install', 'runtime', $false)
}

function Say([string]$Text) { Write-Host "$script:Arrow $Text" }
function Done([string]$Text) { Write-Host "$script:Ok $Text" }
function Warn([string]$Text) { Write-Host "$script:Warn $Text" }
function Fail([string]$Text) { $script:Reason = $Text; throw $Text }

function Get-Target {
    $arch = if ($env:PROCESSOR_ARCHITEW6432) { $env:PROCESSOR_ARCHITEW6432 } else { $env:PROCESSOR_ARCHITECTURE }
    switch ($arch) {
        'ARM64' { return 'win32-arm64' }
        'AMD64' { return 'win32-x64' }
        default { Fail "unsupported architecture: $arch (Hermes supports x64 and ARM64)" }
    }
}

# The data root above a profile home, and pm's tool store (src/pm/layout.py).
function Get-DataRoot {
    $parent = [IO.Path]::GetDirectoryName($HermesHome)
    if ([IO.Path]::GetFileName($parent) -eq 'profiles') { return [IO.Path]::GetDirectoryName($parent) }
    return $HermesHome
}
function Get-Store { if ($env:HERMES_RUNTIME_DIR) { $env:HERMES_RUNTIME_DIR } else { Join-Path (Get-DataRoot) 'tools' } }

# The verified file in pm's own download cache (<store>\.downloads\<sha256>), so pm reuses it.
function Assert-Pin([string]$Sha256) {
    if ($Sha256 -cnotmatch '\A[0-9a-f]{64}\z') { Fail 'invalid sha256 pin' }
}

function Save-Pinned([string]$Url, [string]$Sha256) {
    Assert-Pin $Sha256
    $downloads = Join-Path (Get-Store) '.downloads'
    $final = Join-Path $downloads $Sha256
    if ([IO.File]::Exists($final)) {
        if ([IO.File]::GetAttributes($final) -band [IO.FileAttributes]::ReparsePoint) {
            Fail "expected a regular file at $final"
        }
        if ((Get-FileHash -Algorithm SHA256 -LiteralPath $final).Hash -eq $Sha256) { return $final }
    }
    [void][IO.Directory]::CreateDirectory($downloads)
    $part = Join-Path $downloads ".$Sha256.installer-$([Guid]::NewGuid())"
    foreach ($source in @($Url, "$script:MirrorPrefix$Sha256")) {
        Say "Downloading $source"
        try {
            Invoke-WebRequest -UseBasicParsing -Uri $source -OutFile $part -ErrorAction Stop
            $got = (Get-FileHash -Algorithm SHA256 -LiteralPath $part).Hash.ToLowerInvariant()
            if ($got -eq $Sha256) {
                if ([IO.File]::Exists($final)) { [IO.File]::Replace($part, $final, $null) }
                else { [IO.File]::Move($part, $final) }
                return $final
            }
            Warn "sha256 mismatch from ${source}: got $got, pinned $Sha256"
        } catch { Warn "download failed: $($_.Exception.Message)" }
        if ([IO.File]::Exists($part)) { [IO.File]::Delete($part) }
    }
    Fail "could not download $Url"
}

function Test-Runs([string]$Exe, [string[]]$Arguments) {
    try { & $Exe @Arguments *> $null; return $LASTEXITCODE -eq 0 } catch { return $false }
}

# Never reclaim a stale pid-named directory. An interrupted extraction is not a usable cache.
function New-PrivateFolder([string]$Parent, [string]$Prefix) {
    [void][IO.Directory]::CreateDirectory($Parent)
    $name = "$Prefix-$([Guid]::NewGuid())"
    return (New-Item -ItemType Directory -Path $Parent -Name $name -ErrorAction Stop).FullName
}

function Get-BootstrapExecutables([string]$Dest, [string]$Relative) {
    $parent = [IO.Path]::GetDirectoryName($Dest)
    if (-not [IO.Directory]::Exists($parent)) { return }
    $pattern = [IO.Path]::GetFileName($Dest) + '.ready-*'
    foreach ($dir in (@($Dest) + [IO.Directory]::GetDirectories($parent, $pattern))) {
        $exe = Join-Path $dir $Relative
        if (-not [IO.File]::Exists($exe)) { continue }
        $folder = [IO.Path]::GetDirectoryName($exe)
        $links = [IO.FileAttributes]::ReparsePoint
        if (([IO.File]::GetAttributes($dir) -band $links) -or
                ([IO.File]::GetAttributes($folder) -band $links) -or
                ([IO.File]::GetAttributes($exe) -band $links)) { continue }
        $exe
    }
}

function Get-Git {
    if ($script:GitExe) { return $script:GitExe }
    $found = Get-Command git.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
    $candidates = @()
    if ($found) { $candidates += $found.Source }
    $candidates += @(Get-ChildItem -Path (Join-Path (Get-Store) 'git-*\cmd\git.exe') -ErrorAction SilentlyContinue | ForEach-Object FullName)
    foreach ($candidate in $candidates) {
        if (Test-Runs $candidate @('--version')) { $script:GitExe = $candidate; return $candidate }
    }
    $pin = $script:GitPins[(Get-Target)]
    $dest = Join-Path (Get-DataRoot) ("cache\bootstrap\git-" + $pin.Sha256.Substring(0, 12))
    foreach ($exe in (Get-BootstrapExecutables $dest 'cmd\git.exe')) {
        if (Test-Runs $exe @('--version')) { $script:GitExe = $exe; return $exe }
    }
    $archive = Save-Pinned $pin.Url $pin.Sha256
    $staging = New-PrivateFolder ([IO.Path]::GetDirectoryName($dest)) 'git.staging'
    # Only the private copy is executable. Never overwrite a file beside the cached archive.
    $sfx = Join-Path $staging 'PortableGit.exe'
    [IO.File]::Copy($archive, $sfx)
    if ((Get-FileHash -Algorithm SHA256 -LiteralPath $sfx).Hash -ne $pin.Sha256) { Fail 'Git archive changed' }
    & $sfx -y "-o$staging" | Out-Null
    if ($LASTEXITCODE -ne 0) { Fail "could not unpack Git for Windows" }
    [IO.File]::Delete($sfx)
    if (-not (Test-Runs (Join-Path $staging 'cmd\git.exe') @('--version'))) { Fail "the pinned Git for Windows does not run" }
    $ready = "$dest.ready-$([Guid]::NewGuid())"
    [IO.Directory]::Move($staging, $ready)
    $exe = Join-Path $ready 'cmd\git.exe'
    $script:GitExe = $exe
    return $exe
}

function Test-Python([string]$Exe) {
    Test-Runs $Exe @('-c', 'import sys; sys.exit(sys.version_info < (3, 14))')
}

# A Python that can run pm for $Checkout: one on PATH (not the Microsoft Store alias), else pm's
# store Python, else the pinned python-build-standalone build from the checkout's lock.json.
function Get-BootstrapPython([string]$Checkout) {
    if ($env:HERMES_INSTALL_SYSTEM_PYTHON -ne '0') {
        $launcher = Get-Command py.exe -CommandType Application -ErrorAction SilentlyContinue | Select-Object -First 1
        foreach ($minor in @('3.14')) {
            if ($launcher) {
                $exe = & $launcher.Source "-$minor" -c 'import sys; print(sys.executable)' 2>$null
                if ($LASTEXITCODE -eq 0 -and $exe -and (Test-Python $exe)) { return "$exe".Trim() }
            }
        }
        foreach ($name in @('python.exe', 'python3.exe')) {
            foreach ($command in @(Get-Command $name -CommandType Application -ErrorAction SilentlyContinue)) {
                if ($command.Source -notlike '*\WindowsApps\*' -and (Test-Python $command.Source)) { return $command.Source }
            }
        }
    }
    foreach ($exe in @(Get-ChildItem -Path (Join-Path (Get-Store) 'python-*\python.exe') -ErrorAction SilentlyContinue)) {
        if (Test-Python $exe.FullName) { return $exe.FullName }
    }
    $lockPath = Join-Path $Checkout 'src\pm\lock.json'
    if (-not [IO.File]::Exists($lockPath)) { Fail "$lockPath is missing: not a checkout this installer understands" }
    $target = Get-Target
    $pin = (Get-Content -Raw -LiteralPath $lockPath | ConvertFrom-Json).packages.python.artifacts.$target
    if (-not $pin) { Fail "src\pm\lock.json pins no Python for $target" }
    Assert-Pin $pin.sha256
    $dest = Join-Path (Get-DataRoot) ("cache\bootstrap\python-" + $pin.sha256.Substring(0, 12))
    foreach ($exe in (Get-BootstrapExecutables $dest 'python\python.exe')) {
        if (Test-Python $exe) { return $exe }
    }
    $archive = Save-Pinned $pin.url $pin.sha256
    $staging = New-PrivateFolder ([IO.Path]::GetDirectoryName($dest)) 'python.staging'
    $created = [IO.Directory]::GetCreationTimeUtc($staging)
    & "$env:SystemRoot\System32\tar.exe" -xzf $archive -C $staging | Out-Host
    if ($LASTEXITCODE -ne 0) { Fail "could not unpack $archive" }
    $exe = Join-Path $staging 'python\python.exe'
    if (-not (Test-Python $exe)) { Fail "the pinned Python does not run on this host" }
    if ($PrintPython) {
        # The caller uses this path after the script has exited.
        $ready = "$dest.ready-$([Guid]::NewGuid())"
        [IO.Directory]::Move($staging, $ready)
        return Join-Path $ready 'python\python.exe'
    }
    $script:PrivatePython = @{ FullName = $staging; CreationTimeUtc = $created }
    return $exe
}

function Invoke-Pm([string[]]$Arguments) {
    $script:PrivatePython = $null
    $python = Get-BootstrapPython $InstallDir
    $saved = $env:PYTHONPATH
    $env:PYTHONPATH = Join-Path $InstallDir 'src'
    Push-Location -LiteralPath (Join-Path $InstallDir 'src')
    try { & $python -s -m pm @Arguments | Out-Host; return $LASTEXITCODE -eq 0 }
    finally {
        Pop-Location
        $env:PYTHONPATH = $saved
        if ($script:PrivatePython) {
            $dir = $script:PrivatePython
            $now = Get-Item -LiteralPath $dir.FullName -ErrorAction SilentlyContinue
            if ($now -and $now.CreationTimeUtc -eq $dir.CreationTimeUtc -and
                    -not ($now.Attributes -band [IO.FileAttributes]::ReparsePoint)) {
                try { [IO.Directory]::Delete($dir.FullName, $true) }
                catch { Warn "could not release temporary Python at $($dir.FullName)" }
            }
        }
    }
}

# git -C <checkout>: Invoke-Git streams and answers success; Get-GitText returns the output.
function Invoke-Git { & (Get-Git) -c gc.autoDetach=false -c maintenance.auto=false -C $InstallDir @args | Out-Host; return $LASTEXITCODE -eq 0 }
function Get-GitText { $text = & (Get-Git) -c gc.autoDetach=false -c maintenance.auto=false -C $InstallDir @args 2>$null; if ($LASTEXITCODE -eq 0) { "$text".Trim() } else { '' } }

function Test-OfficialRepo([string]$Url) {
    $Url -match '^(https://github\.com/|git@github\.com:|ssh://git@github\.com/)nousresearch/hermes-agent(\.git)?/?$'
}

# The release to install, '' to follow the branch, or '-' when stable applies but none answered.
function Get-StableRelease([string]$Url) {
    if ($Commit -or $Channel -eq 'main') { return '' }
    if ($Channel -ne 'stable' -and -not ($Branch -eq 'main' -and (Test-OfficialRepo $Url))) { return '' }
    $tags = & (Get-Git) ls-remote --tags --refs $Url 'refs/tags/v*' 2>$null
    $best = $tags | ForEach-Object { if ($_ -match 'refs/tags/v(\d+)\.(\d+)\.(\d+)$') { [version]"$($Matches[1]).$($Matches[2]).$($Matches[3])" } } |
        Sort-Object | Select-Object -Last 1
    if ($best) { return "v$best" }
    return '-'
}

function Stage-prerequisites {
    if ([Environment]::OSVersion.Version.Major -lt 10) { Fail 'Hermes needs Windows 10 or later' }
    $target = Get-Target
    [void](Get-Git)
    if (-not [IO.File]::Exists("$env:SystemRoot\System32\tar.exe")) { Fail 'tar.exe is missing (Windows 10 1803 or later ships it)' }
    Done "prerequisites ($target, git $((& (Get-Git) --version) -replace '^git version ', ''))"
}

function Stage-repository {
    $gitDir = Join-Path $InstallDir '.git'
    if (([IO.Directory]::Exists($gitDir) -or [IO.File]::Exists($gitDir)) -and -not (Get-GitText rev-parse --verify -q HEAD)) {
        $aside = "$InstallDir.broken-$((Get-Date).ToUniversalTime().ToString('yyyyMMdd-HHmmss'))"
        Warn "$InstallDir is not a usable git checkout; moving it aside to $aside"
        [IO.Directory]::Move($InstallDir, $aside)
    }
    if ([IO.Directory]::Exists($gitDir)) { Update-Checkout } else { New-Checkout }
}

function New-Checkout {
    if ([IO.Directory]::Exists($InstallDir)) {
        if (@([IO.Directory]::EnumerateFileSystemEntries($InstallDir)).Count -gt 0) {
            Fail "$InstallDir exists and is not a Hermes checkout; move it aside or pass -InstallDir"
        }
        [IO.Directory]::Delete($InstallDir)
    } elseif ([IO.File]::Exists($InstallDir)) { Fail "$InstallDir is a file" }
    $release = Get-StableRelease $RepoUrl
    if ($release -eq '-') { Fail 'could not look up the latest stable release; re-run, or pass -Channel main' }
    $parent = [IO.Path]::GetDirectoryName($InstallDir)
    $staged = New-PrivateFolder $parent ".hermes-clone"
    $tree = Join-Path $staged 'tree'
    $git = Get-Git
    $cloned = $false
    foreach ($attempt in 1..3) {
        Say "Cloning $RepoUrl ($Branch)"
        & $git -c gc.autoDetach=false -c maintenance.auto=false clone -q -c core.longpaths=true --filter=blob:none --no-checkout --branch $Branch $RepoUrl $tree | Out-Host
        if ($LASTEXITCODE -eq 0) { $cloned = $true; break }
        if ([IO.Directory]::Exists($tree)) { [IO.Directory]::Delete($tree, $true) }
        Start-Sleep -Seconds (5 * $attempt)
    }
    try {
        if (-not $cloned) { Fail "git clone of $RepoUrl failed" }
        $checkout = @('reset', '-q', '--hard', 'HEAD')
        if ($Commit) {
            & $git -c gc.autoDetach=false -c maintenance.auto=false -C $tree merge-base --is-ancestor $Commit "origin/$Branch"
            if ($LASTEXITCODE -ne 0) { Fail "commit $Commit is not on branch $Branch" }
            $checkout = @('checkout', '-q', '--detach', $Commit)
        } elseif ($release) {
            & $git -c gc.autoDetach=false -c maintenance.auto=false -C $tree fetch -q origin "+refs/tags/${release}:refs/tags/$release" | Out-Host
            if ($LASTEXITCODE -ne 0) { Fail "could not fetch $release" }
            Say "Installing the latest stable release ($release); -Channel main follows every commit"
            $checkout = @('checkout', '-q', '--detach', $release)
        }
        & $git -c gc.autoDetach=false -c maintenance.auto=false -C $tree @checkout | Out-Host
        if ($LASTEXITCODE -ne 0) { Fail "could not check out the clone" }
        [IO.Directory]::Move($tree, $InstallDir)
    } finally {
        if ([IO.Directory]::Exists($staged)) { [IO.Directory]::Delete($staged, $true) }
    }
    Done "Hermes Agent cloned into $InstallDir"
}

function Get-CheckoutBranch {
    $ref = Get-GitText symbolic-ref -q HEAD
    if (-not $ref) { return '-' }
    return $ref -creplace '^refs/heads/', ''
}

function Get-MoveReceipt {
    $state = Join-Path $InstallDir '.hermes'
    $file = Join-Path $state 'install-rollback'
    foreach ($path in @($state, $file)) {
        $item = Get-Item -LiteralPath $path -Force -ErrorAction SilentlyContinue
        if ($item -and ($item.Attributes -band [IO.FileAttributes]::ReparsePoint)) { Fail "linked rollback path: $path" }
    }
    if ([IO.Directory]::Exists($file)) { Fail "expected a rollback file at $file" }
    if (-not [IO.File]::Exists($file)) { return '' }
    $text = [IO.File]::ReadAllText($file).TrimEnd()
    $sha = '(?:[0-9a-f]{40}|[0-9a-f]{64})'
    if ($text -cnotmatch "^v2 $sha \S+ $sha \S+$" -and $text -cnotmatch "^$sha( \S+)?$") {
        Fail "unrecognized rollback file: $file"
    }
    return $text
}

function New-ReceiptFile([string]$File, [string]$Value) {
    $part = "$File.$([Guid]::NewGuid())"
    $stream = [IO.File]::Open($part, [IO.FileMode]::CreateNew)
    try {
        $bytes = [Text.Encoding]::UTF8.GetBytes($Value)
        $stream.Write($bytes, 0, $bytes.Length)
        $stream.Flush($true)
    } finally { $stream.Dispose() }
    return $part
}

function Save-MoveReceipt([string]$Before, [string]$OldBranch, [string]$After, [string]$NewBranch) {
    if (-not $Before -or -not $After) { Fail 'cannot identify the checkout move' }
    if ($Before -ceq $After -and $OldBranch -ceq $NewBranch) { return }
    $prior = Get-MoveReceipt
    $file = Join-Path $InstallDir '.hermes\install-rollback'
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($file))
    $part = New-ReceiptFile $file "v2 $Before $OldBranch $After $NewBranch`n"
    if ((Get-MoveReceipt) -cne $prior) { Fail 'another installer changed the rollback file' }
    if ($prior) { [IO.File]::Replace($part, $file, $null) }
    else { [IO.File]::Move($part, $file) }
}

# Record both sides of the move before checkout, including the branch or detached state.
function Update-Checkout {
    if ($env:HERMES_REPO_URL -and -not (Invoke-Git remote set-url origin $RepoUrl)) { Fail 'cannot set origin' }
    $changes = Get-GitText status --porcelain --untracked-files=no
    if ($LASTEXITCODE -ne 0) { Fail 'cannot inspect the checkout' }
    if ($changes) {
        Warn "$InstallDir has local changes; leaving its code as it is (``hermes update`` moves it)"
        return
    }
    $before = Get-GitText rev-parse --verify HEAD
    $oldBranch = Get-CheckoutBranch
    $release = Get-StableRelease (Get-GitText config --get remote.origin.url)
    if ($release -eq '-') { Warn 'could not look up the latest stable release; keeping the checkout where it is'; return }
    if ($release) {
        $tag = "refs/tags/$release"
        if (-not (Invoke-Git fetch -q origin "+${tag}:$tag")) { Fail "could not fetch $release" }
        if (-not (Invoke-Git merge-base --is-ancestor HEAD $tag)) { Say "Keeping the checkout: it is not behind $release"; return }
        $target = Get-GitText rev-parse --verify "$tag^{commit}"
    } else {
        if ($Branch.StartsWith('-') -or -not (Invoke-Git check-ref-format "refs/heads/$Branch")) { Fail 'invalid branch name' }
        $remote = "refs/remotes/origin/$Branch"
        if (-not (Invoke-Git fetch -q origin "+refs/heads/${Branch}:$remote")) { Fail 'git fetch failed' }
        if ($Commit) {
            $target = Get-GitText rev-parse --verify --end-of-options "$Commit^{commit}"
            if (-not $target -or -not (Invoke-Git merge-base --is-ancestor $target $remote)) { Fail "commit $Commit is not on branch $Branch" }
        } else {
            $target = Get-GitText rev-parse --verify "$remote^{commit}"
        }
    }
    if ($Commit -or $release) {
        Save-MoveReceipt $before $oldBranch $target '-'
        if (-not (Invoke-Git checkout -q --no-overwrite-ignore --detach $target)) { Fail "could not check out $target" }
    } else {
        $existing = Invoke-Git show-ref --verify -q "refs/heads/$Branch"
        if ($existing -and -not (Invoke-Git merge-base --is-ancestor "refs/heads/$Branch" $target)) {
            Warn "keeping $Branch because it is not behind origin/$Branch"
            return
        }
        Save-MoveReceipt $before $oldBranch $target $Branch
        if (-not $existing) {
            if (-not (Invoke-Git checkout -q --no-overwrite-ignore -b $Branch $target)) { Fail "could not create $Branch" }
            if (-not (Invoke-Git branch -q --set-upstream-to $remote $Branch)) { Fail "could not track $Branch" }
        } else {
            if ($oldBranch -cne $Branch -and -not (Invoke-Git checkout -q --no-overwrite-ignore $Branch)) { Fail "could not check out $Branch" }
            if (-not (Invoke-Git merge --ff-only --no-overwrite-ignore -q $target)) { Fail "could not update $Branch" }
        }
    }
    if ((Get-GitText rev-parse HEAD) -ne $before) { Done "checkout moved to $(Get-GitText rev-parse --short HEAD)" }
    else { Done 'checkout is current' }
}

function Restore-Move([string]$Receipt) {
    if (-not $Receipt.StartsWith('v2 ')) { return $false }
    $schema, $before, $oldBranch, $after, $newBranch = $Receipt -split ' '
    if ((Get-GitText rev-parse --verify "$before^{commit}") -cne $before) { return $false }
    if ((Get-CheckoutBranch) -cne $newBranch -or (Get-GitText rev-parse HEAD) -cne $after) { return $false }
    $changes = Get-GitText status --porcelain --untracked-files=no
    if ($LASTEXITCODE -ne 0 -or $changes) { return $false }
    if ($oldBranch -eq '-') { return Invoke-Git checkout -q --no-overwrite-ignore --detach $before }
    $ref = "refs/heads/$oldBranch"
    if ($oldBranch.StartsWith('-') -or -not (Invoke-Git check-ref-format $ref)) { return $false }
    if ($oldBranch -ceq $newBranch) {
        if (-not (Invoke-Git checkout -q --no-overwrite-ignore --detach $before)) { return $false }
        if (-not (Invoke-Git update-ref $ref $before $after)) { return $false }
    } elseif ((Get-GitText rev-parse --verify $ref) -cne $before) { return $false }
    return Invoke-Git checkout -q --no-overwrite-ignore $oldBranch
}

function Stage-python-deps {
    if (-not [IO.File]::Exists((Join-Path $InstallDir 'src\pm\lock.json'))) { Fail "$InstallDir has no src\pm" }
    $pending = Get-MoveReceipt
    $arguments = @('install')
    if ($SkipBrowser) { $arguments += @('--without', 'chromium') }
    if ($SkipComputerUse) { $arguments += @('--without', 'cua-driver') }
    $launcher = Join-Path $InstallDir '.hermes\bin\hermes.cmd'
    $installed = $false
    try { $installed = (Invoke-Pm $arguments) -and (Test-Runs $launcher @('--version')) } catch { Write-Host "$script:No $_" }
    $file = Join-Path $InstallDir '.hermes\install-rollback'
    if ($pending -and (Get-MoveReceipt) -ceq $pending) {
        if ($installed -or (Restore-Move $pending)) {
            if ((Get-MoveReceipt) -ceq $pending) { [IO.File]::Delete($file) }
            if (-not $installed) { Warn "the checkout is back at $(Get-GitText rev-parse --short HEAD)" }
        } else {
            Warn "could not safely restore this checkout; inspect $file before retrying"
        }
    }
    if (-not $installed) { Fail 'pm install failed; re-run the installer to retry' }
    Done 'tools and Python environment installed'
}

function Stage-config {
    foreach ($dir in 'cron', 'sessions', 'logs', 'pairing', 'hooks', 'image_cache', 'audio_cache', 'memories', 'skills') {
        [void][IO.Directory]::CreateDirectory((Join-Path $HermesHome $dir))
    }
    $envFile = Join-Path $HermesHome '.env'
    if (-not [IO.File]::Exists($envFile)) {
        $example = Join-Path $InstallDir '.env.example'
        if ([IO.File]::Exists($example)) { [IO.File]::Copy($example, $envFile) } else { [IO.File]::WriteAllText($envFile, '') }
    }
    $config = Join-Path $HermesHome 'config.yaml'
    $example = Join-Path $InstallDir 'cli-config.yaml.example'
    if (-not [IO.File]::Exists($config) -and [IO.File]::Exists($example)) { [IO.File]::Copy($example, $config) }
    Done "config prepared in $HermesHome"
}

function Test-DesktopPresent {
    $release = Join-Path $InstallDir 'apps\desktop\release'
    foreach ($folder in 'win-unpacked', 'win-ia32-unpacked', 'win-arm64-unpacked',
            'linux-unpacked', 'linux-arm64-unpacked', 'mac', 'mac-arm64') {
        if ([IO.Directory]::Exists((Join-Path $release $folder)) -or
                [IO.Directory]::Exists((Join-Path $release ".previous\$folder"))) { return $true }
    }
    return $false
}

function Stage-command([switch]$ForceDesktop) {
    $bin = Join-Path $InstallDir '.hermes\bin'
    $launcher = Get-Hermes
    if (-not [IO.File]::Exists($launcher)) { Fail "$launcher is missing; run the python-deps stage first" }
    if ($ForceDesktop -or $IncludeDesktop -or (Test-DesktopPresent)) {
        Say "Preparing Hermes Desktop"
        Push-Location -LiteralPath $InstallDir -ErrorAction Stop
        try {
            & $launcher desktop --build-only | Out-Host
            if ($LASTEXITCODE -ne 0) { Fail "Hermes Desktop build failed (exit $LASTEXITCODE)" }
        } finally { Pop-Location }
    }
    Publish-HermesCommand $bin
}

# The user PATH is read and written raw, so %VARIABLE% entries stay unexpanded.
function Publish-HermesCommand([string]$bin) {
    $key = [Microsoft.Win32.Registry]::CurrentUser.CreateSubKey('Environment')
    try {
        $raw = [string]$key.GetValue('Path', '', [Microsoft.Win32.RegistryValueOptions]::DoNotExpandEnvironmentNames)
        $entries = @($raw -split ';' | Where-Object { $_ })
        if ($entries -notcontains $bin) {
            $key.SetValue('Path', (@($bin) + $entries) -join ';', [Microsoft.Win32.RegistryValueKind]::ExpandString)
            # Setting and clearing a variable through .NET broadcasts WM_SETTINGCHANGE to Explorer.
            [Environment]::SetEnvironmentVariable('HERMES_PATH_REFRESH', '1', 'User')
            [Environment]::SetEnvironmentVariable('HERMES_PATH_REFRESH', $null, 'User')
            Done "added $bin to your PATH"
        }
    } finally { $key.Close() }
    if (($env:Path -split ';') -notcontains $bin) { $env:Path = "$bin;$env:Path" }
    Done "hermes command in $bin"
}

function Get-Hermes { Join-Path $InstallDir '.hermes\bin\hermes.cmd' }

function Stage-setup {
    if ($NoGatewayService) { & (Get-Hermes) gateway install --decline | Out-Host }
    if (-not [Environment]::UserInteractive -or [Console]::IsInputRedirected) {
        Say "no console: run 'hermes setup' to configure Hermes"; return
    }
    & (Get-Hermes) setup
    if ($LASTEXITCODE -ne 0) { Warn "setup did not finish; run 'hermes setup' later" }
}

function Stage-gateway {
    if ($NoGatewayService) { & (Get-Hermes) gateway install --decline | Out-Host; return }
    if ($InstallGatewayService) {
        & (Get-Hermes) gateway install --if-missing --start-on-login --no-start-now | Out-Host
        if ($LASTEXITCODE -ne 0) { $script:Reason = 'gateway service not enabled'; Warn "run 'hermes gateway install' later" }
        return
    }
    if ([Console]::IsInputRedirected) { Say "no console: run 'hermes gateway install' to set up the gateway"; return }
    & (Get-Hermes) gateway install --if-missing
    if ($LASTEXITCODE -ne 0) { Warn "run 'hermes gateway install' later" }
}

function Stage-complete {
    $commitNow = Get-GitText rev-parse --verify HEAD
    if (-not $commitNow) { Fail 'cannot identify the installed checkout' }
    $marker = Join-Path $InstallDir '.hermes-bootstrap-complete'
    $item = Get-Item -LiteralPath $marker -Force -ErrorAction SilentlyContinue
    if ($item -and ($item.PSIsContainer -or ($item.Attributes -band [IO.FileAttributes]::ReparsePoint))) {
        Fail "expected a regular file at $marker"
    }
    $current = if ($item) { [IO.File]::ReadAllText($marker) } else { '' }
    $branchJson = ConvertTo-Json -InputObject $Branch -Compress
    # Read by Hermes-Setup and the desktop app. Never remove the previous marker before publication.
    if (-not ($current.Contains("`"pinnedCommit`": `"$commitNow`"") -and $current.Contains("`"pinnedBranch`": $branchJson"))) {
        $stamp = (Get-Date).ToUniversalTime().ToString('yyyy-MM-ddTHH:mm:ss.fffZ')
        $text = "{`n  `"schemaVersion`": 1,`n  `"pinnedCommit`": `"$commitNow`",`n  `"pinnedBranch`": $branchJson,`n  `"completedAt`": `"$stamp`"`n}`n"
        $part = New-ReceiptFile $marker $text
        if ($item) { [IO.File]::Replace($part, $marker, $null) }
        else { [IO.File]::Move($part, $marker) }
    }
    if ($Channel) {
        & (Get-Hermes) update --set-channel $Channel | Out-Host
        if ($LASTEXITCODE -ne 0) { Warn "could not save the $Channel update channel" }
    }
    Done 'Hermes Agent is installed. Open a new terminal and run: hermes'
    # `hermes update` follows main (as main's does): an install of another branch is told how to stay on it.
    if ($Branch -cne 'main') { Say "This is a trial install of branch ${Branch}: update it with hermes update --branch $Branch" }
}

function Invoke-Stage([string]$Name) {
    $script:Reason = ''
    $skipped = $false
    $ok = $true
    # A hook can invoke any one of these stages in isolation. Restore the
    # caller's Git context after each invocation, including under irm | iex.
    $context = @{}
    foreach ($key in 'GIT_DIR', 'GIT_WORK_TREE', 'GIT_INDEX_FILE', 'GIT_OBJECT_DIRECTORY',
            'GIT_COMMON_DIR', 'GIT_NAMESPACE', 'GIT_CEILING_DIRECTORIES') {
        $context[$key] = [Environment]::GetEnvironmentVariable($key)
        Remove-Item -LiteralPath "Env:$key" -ErrorAction SilentlyContinue
    }
    $env:GIT_CEILING_DIRECTORIES = [IO.Path]::GetDirectoryName($InstallDir)
    try {
        $choice = $InstallGatewayService -or $NoGatewayService
        if ($NonInteractive -and ($Name -eq 'setup' -or ($Name -eq 'gateway' -and -not $choice))) {
            $skipped = $true
            $script:Reason = 'needs user input'
        } elseif ($Name -in 'desktop', 'products') {
            # External callers can still select the old combined stage or force a Desktop build.
            Stage-command -ForceDesktop:($Name -eq 'desktop')
        } elseif ($Titles.ContainsKey($Name)) {
            $null = & "Stage-$Name"
        } else {
            Fail "unknown stage: $Name"
        }
    } catch {
        $ok = $false
        if (-not $script:Reason) { $script:Reason = "$($_.Exception.Message)" }
        Write-Host "$script:No $script:Reason"
    } finally {
        foreach ($key in $context.Keys) {
            if ($null -eq $context[$key]) { Remove-Item -LiteralPath "Env:$key" -ErrorAction SilentlyContinue }
            else { [Environment]::SetEnvironmentVariable($key, $context[$key]) }
        }
    }
    if ($Json) {
        $frame = [ordered]@{ ok = $ok; stage = $Name; skipped = $skipped }
        if ($script:Reason) { $frame.reason = $script:Reason }
        [Console]::Out.WriteLine(($frame | ConvertTo-Json -Compress))
    }
    return $ok
}

function Invoke-Main {
    if ($SkipSetup) { $script:NonInteractive = $true }
    if ($Channel -notin @('', 'stable', 'main')) { Write-Host '-Channel must be stable or main'; return 2 }
    if (-not $InstallDir) { $script:InstallDir = Join-Path $HermesHome 'hermes-agent' }
    $script:InstallDir = [IO.Path]::GetFullPath($InstallDir)
    $script:HermesHome = [IO.Path]::GetFullPath($HermesHome)
    $env:HERMES_HOME = $HermesHome
    $env:UV_NO_CONFIG = '1'
    $script:RepoUrl = if ($env:HERMES_REPO_URL) { $env:HERMES_REPO_URL } else { 'https://github.com/NousResearch/hermes-agent.git' }
    if ($ProtocolVersion) { [Console]::Out.WriteLine('1'); return 0 }
    if ($ShowResolvedPaths) {
        $paths = [ordered]@{ HermesHome = $HermesHome; InstallDir = $InstallDir; Store = (Get-Store); Bin = (Join-Path $InstallDir '.hermes\bin') }
        [Console]::Out.WriteLine(($paths | ConvertTo-Json -Compress)); return 0
    }
    if ($Manifest) {
        $list = foreach ($name in $Stages) {
            [ordered]@{ name = $name; title = $Titles[$name][0]; category = $Titles[$name][1]; needs_user_input = $Titles[$name][2] }
        }
        [Console]::Out.WriteLine(([ordered]@{ protocol_version = 1; stages = @($list) } | ConvertTo-Json -Compress -Depth 4))
        return 0
    }
    if ($PrintPython) {
        try { [Console]::Out.WriteLine((Get-BootstrapPython $InstallDir)); return 0 } catch { Write-Host "$script:No $_"; return 1 }
    }
    if ($Stage) { if (Invoke-Stage $Stage) { return 0 } else { return 1 } }
    Write-Host "`n  Hermes Agent installer`n"
    foreach ($name in $Stages) { if (-not (Invoke-Stage $name)) { return 1 } }
    return 0
}

$code = Invoke-Main
# Under `irm | iex` this text runs in the caller's session, where `exit` would close the window.
if ($script:AsFile) { exit $code } elseif ($code -ne 0) { Write-Host "$script:No the install did not finish" }
