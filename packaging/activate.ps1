# Hermes developer environment for PowerShell:
#
#   . .\packaging\activate.ps1 [-TestExtras a,b]
#
# The same as `activate` for bash and zsh: pm brings this checkout's install up to date (with the
# test environment), its tools go on PATH, `hermes` runs this checkout, and `deactivate` restores
# what activation changed. A failure leaves the session as it was. Dot-source it (". "), so the
# changes reach this session.
param([string[]]$TestExtras)

$repo = [IO.Path]::GetFullPath((Join-Path $PSScriptRoot '..'))
$testEnvironment = if ($PSBoundParameters.ContainsKey('TestExtras')) { "--test-environment=$($TestExtras -join ',')" } else { '--test-environment' }
if ((Test-Path Function:\deactivate) -and $env:__HERMES_ACTIVATED) { deactivate }

# This PowerShell runs the installer, which prints a Python that can run pm for this checkout.
$shell = (Get-Process -Id $PID).Path
$python = & $shell -NoProfile -ExecutionPolicy Bypass -File (Join-Path $PSScriptRoot 'install.ps1') -InstallDir $repo -PrintPython |
    Select-Object -Last 1
$composed = $null
if ($LASTEXITCODE -eq 0 -and $python) {
    $savedPythonPath = $env:PYTHONPATH
    $env:PYTHONPATH = Join-Path $repo 'src'
    Push-Location -LiteralPath (Join-Path $repo 'src')
    try {
        & $python -s -m pm install --trust-recorded $testEnvironment | Out-Host
        if ($LASTEXITCODE -eq 0) { $composed = (& $python -s -m pm env) -join "`n" | ConvertFrom-Json }
    } finally {
        Pop-Location
        $env:PYTHONPATH = $savedPythonPath
    }
}
if (-not $composed) {
    Write-Host 'activate.ps1: the install did not finish; the session is unchanged'
    Remove-Variable -Name repo, testEnvironment, shell, python, composed, savedPythonPath -ErrorAction SilentlyContinue
    return
}

# Old values by name, $null for a variable that was not set.
$global:__HermesOld = @{}
$values = [ordered]@{}
foreach ($property in $composed.PSObject.Properties) { $values[$property.Name] = [string]$property.Value }
$values['__HERMES_ACTIVATED'] = $repo
foreach ($name in $values.Keys) {
    $global:__HermesOld[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
    $value = if ($name -eq 'PATH') { $values[$name] + [IO.Path]::PathSeparator + $env:PATH } else { $values[$name] }
    [Environment]::SetEnvironmentVariable($name, $value, 'Process')
}
$global:__HermesRepo = $repo

function global:hermes {
    $bin = Join-Path $global:__HermesRepo '.hermes\bin'
    $launcher = if (Test-Path -LiteralPath (Join-Path $bin 'hermes.cmd')) { Join-Path $bin 'hermes.cmd' } else { Join-Path $bin 'hermes' }
    & $launcher @args
}

$global:__HermesOldPrompt = $function:prompt
function global:prompt { '(hermes) ' + (& $global:__HermesOldPrompt) }

function global:deactivate {
    foreach ($name in $global:__HermesOld.Keys) {
        [Environment]::SetEnvironmentVariable($name, $global:__HermesOld[$name], 'Process')
    }
    $function:global:prompt = $global:__HermesOldPrompt
    Remove-Item -Path Function:\hermes, Function:\deactivate -ErrorAction SilentlyContinue
    Remove-Variable -Name __HermesOld, __HermesRepo, __HermesOldPrompt -Scope Global -ErrorAction SilentlyContinue
}

# Dot-sourced: the working variables above would otherwise stay in the caller's session.
Remove-Variable -Name repo, testEnvironment, shell, python, composed, savedPythonPath, values, property, name, value -ErrorAction SilentlyContinue
