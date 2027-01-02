<#
.SYNOPSIS
    Zero-dependency native Windows installer for agent-offload (PowerShell 5.1+ / 7+).

.DESCRIPTION
    Clones or fast-forwards agent-offload, verifies Python >= 3.10 (auto-detecting
    `py -3`, `python`, or `python3`), runs the interactive cheap-worker setup wizard
    and `doctor` health check, and prints Windows-native CLI-First / MCP / host hook
    instructions (with copy-install guidance so admin symlink privileges are not required).

.EXAMPLE
    irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1 | iex

.EXAMPLE
    & .\scripts\install.ps1 -Mode mcp -Lang zh
#>
[CmdletBinding()]
param(
    [ValidateSet("cli", "mcp")]
    [string]$Mode = "cli",

    [string]$Dir = "",

    [ValidateSet("en", "zh")]
    [string]$Lang = "en",

    [switch]$NoSetup,

    [switch]$NoDefaultPlugins,

    [switch]$Uninstall,

    [switch]$Purge,

    [switch]$DryRun,

    [switch]$Yes,

    [string[]]$HostName = @()
)

Set-StrictMode -Version Latest
$ErrorActionPreference = "Stop"

$RepoUrl = if ($env:AGENT_OFFLOAD_REPO_URL) { $env:AGENT_OFFLOAD_REPO_URL } elseif ($env:AGENT_OFFLOAD_REPO) { $env:AGENT_OFFLOAD_REPO } else { "https://github.com/JazzuLu/agent-offload.git" }
$UserHome = if ($HOME) { $HOME } else { $env:USERPROFILE }
$InstallDir = if ($Dir) {
    $Dir
} elseif ($env:AGENT_OFFLOAD_HOME) {
    $env:AGENT_OFFLOAD_HOME
} else {
    Join-Path $UserHome ".local\share\agent-offload"
}

function Write-Info([string]$Msg) { Write-Host "[agent-offload] $Msg" -ForegroundColor Cyan }
function Write-Warn([string]$Msg) { Write-Host "[agent-offload] WARN: $Msg" -ForegroundColor Yellow }
function Write-Err([string]$Msg)  { Write-Host "[agent-offload] ERROR: $Msg" -ForegroundColor Red }

function Resolve-Python310 {
    $candidates = @(
        @{ Exe = "python";  Prefix = @() },
        @{ Exe = "py";      Prefix = @("-3") },
        @{ Exe = "python3"; Prefix = @() }
    )
    foreach ($cand in $candidates) {
        $cmd = Get-Command $cand.Exe -ErrorAction SilentlyContinue
        if (-not $cmd) { continue }
        $prevEap = $ErrorActionPreference
        try {
            $ErrorActionPreference = "Continue"
            $probeArgs = @()
            foreach ($p in $cand.Prefix) { $probeArgs += $p }
            $probeArgs += "--version"
            $global:LASTEXITCODE = 0
            $verOut = (& $cmd.Source @probeArgs 2>&1 | Out-String).Trim()
            if ($LASTEXITCODE -ne 0 -or -not $verOut) { continue }
            if ($verOut -match 'Python\s+(\d+)\.(\d+)') {
                $maj = [int]$Matches[1]
                $min = [int]$Matches[2]
                if ($maj -gt 3 -or ($maj -eq 3 -and $min -ge 10)) {
                    $disp = if ($cand.Prefix.Count -gt 0) { "$($cand.Exe) $($cand.Prefix -join ' ')" } else { $cand.Exe }
                    return @{
                        Exe     = $cmd.Source
                        Prefix  = $cand.Prefix
                        Version = "$maj.$min"
                        Display = $disp
                    }
                }
            }
        } catch {
            continue
        } finally {
            $ErrorActionPreference = $prevEap
        }
    }
    return $null
}

$py = Resolve-Python310
if (-not $py) {
    Write-Err "Python >= 3.10 is required. Install Python 3.10+ (https://www.python.org/downloads/windows/) or winget install Python.Python.3.12 and re-run."
    exit 1
}

if ($Uninstall) {
    $offloadPy = Join-Path $InstallDir "scripts\offload.py"
    if (-not (Test-Path $offloadPy) -and $PSScriptRoot) {
        $sib = Join-Path $PSScriptRoot "offload.py"
        if (Test-Path $sib) { $offloadPy = $sib }
    }
    if (-not (Test-Path $offloadPy)) {
        Write-Warn "agent-offload CLI not found at $offloadPy; nothing further to uninstall."
        exit 0
    }
    $unArgs = @()
    foreach ($p in $py.Prefix) { $unArgs += $p }
    $unArgs += @($offloadPy, "uninstall", "--install-dir", $InstallDir, "--lang", $Lang)
    if ($DryRun) { $unArgs += "--dry-run" }
    if ($Purge)  { $unArgs += "--purge" }
    if ($Yes)    { $unArgs += "--yes" }
    foreach ($h in $HostName) {
        if ($h) { $unArgs += @("--host", $h) }
    }
    & $py.Exe @unArgs
    exit $LASTEXITCODE
}

$gitCmd = Get-Command git -ErrorAction SilentlyContinue
if (-not $gitCmd) {
    Write-Err "git is required. Install Git for Windows (https://git-scm.com/download/win) or winget install Git.Git and re-run."
    exit 1
}

$drySuffix = if ($DryRun) { " [dry-run]" } else { "" }
Write-Info "Using Python $($py.Version) ($($py.Display)) - Mode: $Mode - Dir: $InstallDir$drySuffix"

$gitDir = Join-Path $InstallDir ".git"
if ($DryRun) {
    if (Test-Path $gitDir) {
        Write-Info "[dry-run] Would fast-forward git pull in $InstallDir (skipped)."
    } else {
        Write-Info "[dry-run] Would clone $RepoUrl into $InstallDir (skipped)."
    }
} elseif (Test-Path $gitDir) {
    $dirty = & $gitCmd.Source -C $InstallDir status --porcelain 2>$null
    $branchRef = & $gitCmd.Source -C $InstallDir symbolic-ref -q HEAD 2>$null
    if ($dirty) {
        Write-Warn "Local uncommitted changes found in $InstallDir; skipping git pull and reusing checkout as-is."
    } elseif (-not $branchRef) {
        Write-Info "Detached HEAD checkout in $InstallDir; skipping git pull and reusing checkout as-is."
    } else {
        Write-Info "Updating existing checkout in $InstallDir..."
        & $gitCmd.Source -C $InstallDir pull --ff-only
        if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
    }
} elseif (-not $DryRun) {
    $parent = Split-Path -Parent $InstallDir
    if ($parent -and -not (Test-Path $parent)) {
        New-Item -ItemType Directory -Force -Path $parent | Out-Null
    }
    Write-Info "Cloning $RepoUrl into $InstallDir..."
    & $gitCmd.Source clone $RepoUrl $InstallDir
    if ($LASTEXITCODE -ne 0) { exit $LASTEXITCODE }
}

$offloadScript = Join-Path $InstallDir "scripts\offload.py"
if (-not (Test-Path $offloadScript)) {
    if ($DryRun) {
        Write-Info "[dry-run] Expected $offloadScript not found after checkout (skipped); dry-run ends here."
        exit 0
    }
    Write-Err "Expected $offloadScript not found after checkout."
    exit 1
}

function Invoke-Offload([string[]]$OffloadArgs) {
    $allArgs = @($py.Prefix) + @($offloadScript, "--lang", $Lang) + $OffloadArgs
    & $py.Exe @allArgs
}

if (-not $NoSetup) {
    if ($DryRun) {
        Write-Info "[dry-run] Would run cheap-worker setup wizard (skipped)."
    } else {
        Write-Info "Running cheap-worker setup scanner..."
        if ([Environment]::UserInteractive) {
            Invoke-Offload @("setup", "-i", "--write", "--smoke")
        } else {
            Invoke-Offload @("setup", "--write")
        }
    }
}

if ($DryRun) {
    Write-Info "[dry-run] Would run doctor health check (skipped)."
    Write-Host ""
    Write-Info "Dry-run complete ($Mode mode). No changes were made."
    exit 0
}

if (-not $NoDefaultPlugins) {
    Write-Info "Reconciling default-optional plugins..."
    Invoke-Offload @("plugin", "reconcile-defaults")
    if ($LASTEXITCODE -ne 0) {
        Write-Warn "Default-optional plugin reconciliation skipped (offline or registry unavailable)."
        $global:LASTEXITCODE = 0
    }
}

Write-Info "Running doctor health check..."
Invoke-Offload @("doctor")
if ($LASTEXITCODE -ne 0) {
    Write-Warn "doctor reported issues above (normal before binding a worker CLI); review the fix hints once ready."
    $global:LASTEXITCODE = 0
}

Write-Host ""
Write-Info "Installation complete ($Mode mode)."
if ($Mode -eq "cli") {
    Write-Host "Next steps (CLI-First - 0 idle MCP processes, 0 MCP schema tokens):" -ForegroundColor Green
    Write-Host "  1. Verify runtime summary:"
    Write-Host "       $($py.Display) `"$offloadScript`" show"
    Write-Host "  2. Install rules/skill/hooks (copy-install works without Windows Admin/Developer Mode symlinks):"
    Write-Host "       Copy `"$InstallDir\rules\AGENTS.md`" and `"$InstallDir\skills\agent-offload\SKILL.md`" into your host rules/skills folder"
    Write-Host "       (or copy `"$InstallDir`" to `"$UserHome\.gemini\config\plugins\agent-offload`" for Antigravity CLI-First plugin rules/hooks)."
    Write-Host "  3. Optional PreToolUse guardrails: run $($py.Display) `"$offloadScript`" setup and paste the absolute-path Claude Code / Cursor hook snippet."
} else {
    Write-Host "Next steps (Optional MCP mode - explicit opt-in; root plugin stays CLI-First):" -ForegroundColor Green
    Write-Host "  1. Print your exact Windows absolute-path MCP & hook snippets:"
    Write-Host "       $($py.Display) `"$offloadScript`" setup"
    Write-Host "  2. Paste the Antigravity / Claude Code / Codex / Cursor MCP snippet (or reference template `"$InstallDir\docs\templates\mcp_config.json`" with python) into your host config and restart the host."
    Write-Host "     (Copying `"$InstallDir`" to `"$UserHome\.gemini\config\plugins\agent-offload`" enables Antigravity rules/skills/hooks only; MCP requires pasting the snippet into your host mcp_config.json.)"
}
Write-Host "  Optional local dashboard: $($py.Display) `"$offloadScript`" ui"
