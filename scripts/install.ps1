# agent-girlfriend v3 native Windows PowerShell installer (Windows 10/11 25H2+ compatible; zero wmic)
# Usage:
#   & ([scriptblock]::Create((irm https://raw.githubusercontent.com/thismadeusmile/agent-girlfriend/main/scripts/install.ps1))) -All -Hooks
#   .\install.ps1 -All -Hooks
[CmdletBinding()]
param(
    [switch]$Claude,
    [switch]$Grok,
    [switch]$Codex,
    [switch]$Gemini,
    [switch]$Muse,
    [switch]$Cursor,
    [switch]$All,
    [switch]$Hooks,
    [switch]$NoPathEdit,
    [switch]$NoInit,
    [switch]$Uninstall,
    [string]$Version = ""
)

$ErrorActionPreference = "Stop"
$Repo = "thismadeusmile/agent-girlfriend"
$Name = "agent-girlfriend"
$BinDir = Join-Path $env:USERPROFILE ".local\bin"
$MuseHome = if ($env:XDG_CONFIG_HOME) { Join-Path $env:XDG_CONFIG_HOME "muse" } else { Join-Path $env:USERPROFILE ".config\muse" }

$Py = Get-Command python -ErrorAction SilentlyContinue
if (-not $Py) { $Py = Get-Command python3 -ErrorAction SilentlyContinue }
if (-not $Py) {
    Write-Error "Python 3.8+ is required. Install from https://python.org or 'winget install Python.Python.3.12'"
    exit 1
}

$Targets = @()
if ($All -or $Grok)   { $Targets += Join-Path $env:USERPROFILE ".grok\skills" }
if ($All -or $Claude) { $Targets += Join-Path $env:USERPROFILE ".claude\skills" }
if ($All -or $Codex)  { $Targets += Join-Path $env:USERPROFILE ".agents\skills" }
if ($All -or $Gemini) { $Targets += Join-Path $env:USERPROFILE ".gemini\skills" }
if ($All -or $Muse)   { $Targets += Join-Path $MuseHome "skills" }
if ($Cursor)          { $Targets += Join-Path $env:USERPROFILE ".cursor\skills" }
if ($Targets.Count -eq 0) {
    if (Test-Path (Join-Path $env:USERPROFILE ".grok"))   { $Targets += Join-Path $env:USERPROFILE ".grok\skills"; $Grok = $true }
    if (Test-Path (Join-Path $env:USERPROFILE ".claude")) { $Targets += Join-Path $env:USERPROFILE ".claude\skills"; $Claude = $true }
    if (Test-Path (Join-Path $env:USERPROFILE ".codex"))  { $Targets += Join-Path $env:USERPROFILE ".agents\skills"; $Codex = $true }
    if (Test-Path (Join-Path $env:USERPROFILE ".gemini")) { $Targets += Join-Path $env:USERPROFILE ".gemini\skills"; $Gemini = $true }
    if (Test-Path $MuseHome)                              { $Targets += Join-Path $MuseHome "skills"; $Muse = $true }
    if (Test-Path (Join-Path $env:USERPROFILE ".cursor")) { $Targets += Join-Path $env:USERPROFILE ".cursor\skills"; $Cursor = $true }
    if ($Targets.Count -eq 0) { $Targets += Join-Path $env:USERPROFILE ".agents\skills" }
}
$Targets = $Targets | Select-Object -Unique

if ($Uninstall) {
    # Unregister hooks before deleting skill directories
    $Cfg = $null
    foreach ($t in $Targets) {
        $cand = Join-Path (Join-Path $t $Name) "scripts\hooks_config.py"
        if (Test-Path $cand) { $Cfg = $cand; break }
    }
    if (-not $Cfg -and $PSScriptRoot) {
        $cand = Join-Path $PSScriptRoot "hooks_config.py"
        if (Test-Path $cand) { $Cfg = $cand }
    }
    if ($Cfg) {
        $HookFiles = @(
            @("claude",     (Join-Path $env:USERPROFILE ".claude\settings.json")),
            @("grok-build", (Join-Path $env:USERPROFILE ".grok\hooks\agent-girlfriend.json")),
            @("grok-build", (Join-Path $env:USERPROFILE ".grok\hooks.json")),
            @("codex",      (Join-Path $env:USERPROFILE ".codex\hooks.json")),
            @("gemini",     (Join-Path $env:USERPROFILE ".gemini\settings.json")),
            @("cursor",     (Join-Path $env:USERPROFILE ".cursor\hooks.json"))
        )
        foreach ($pair in $HookFiles) {
            if (Test-Path $pair[1]) {
                & $Py.Source $Cfg uninstall --agent $pair[0] --file $pair[1] --platform windows
            }
        }
    }
    foreach ($t in $Targets) {
        $d = Join-Path $t $Name
        if (Test-Path $d) { Remove-Item -Recurse -Force $d; Write-Host "removed  $d" }
    }
    foreach ($bname in @("gf.cmd", "agf.cmd")) {
        $gfCmd = Join-Path $BinDir $bname
        if ((Test-Path $gfCmd) -and (Select-String -Path $gfCmd -Pattern "agent-girlfriend" -Quiet)) {
            Remove-Item -Force $gfCmd
            Write-Host "removed  $gfCmd"
        }
    }
    $DashHtml = Join-Path $env:USERPROFILE ".agent-girlfriend\dashboard.html"
    if (Test-Path $DashHtml) { Remove-Item -Force $DashHtml -ErrorAction SilentlyContinue; Write-Host "removed  $DashHtml" }
    Write-Host "Done. Relationship state (.agent-girlfriend) was left untouched."
    exit 0
}

$Src = $null
$Tmp = $null
try {
    if ($PSScriptRoot -and (Test-Path (Join-Path (Split-Path $PSScriptRoot -Parent) "SKILL.md"))) {
        $Src = Split-Path $PSScriptRoot -Parent
    } else {
        $Tmp = Join-Path ([System.IO.Path]::GetTempPath()) ("gf-install-" + [Guid]::NewGuid().ToString("N"))
        New-Item -ItemType Directory -Path $Tmp | Out-Null
        $Zip = Join-Path $Tmp "repo.zip"
        if ($Version) {
            $Url = "https://github.com/$Repo/archive/refs/tags/$Version.zip"
            $SumsUrl = "https://github.com/$Repo/releases/download/$Version/SHA256SUMS"
        } else {
            Write-Warning "Installing mutable 'main' branch (pass -Version vX.Y.Z for strict SHA-256 verification)."
            $Url = "https://github.com/$Repo/archive/refs/heads/main.zip"
            $SumsUrl = ""
        }
        Invoke-WebRequest -Uri $Url -OutFile $Zip -UseBasicParsing
        if ($Version) {
            $SumsFile = Join-Path $Tmp "SHA256SUMS"
            try {
                Invoke-WebRequest -Uri $SumsUrl -OutFile $SumsFile -UseBasicParsing
            } catch {
                Write-Error "SHA-256 verification FAILED: could not fetch $SumsUrl (fail-closed for -Version $Version)"
                exit 1
            }
            $Line = Get-Content $SumsFile | Where-Object { $_ -match "$Version\.zip|repo\.zip" } | Select-Object -First 1
            if (-not $Line) {
                Write-Error "SHA-256 verification FAILED: no matching zip entry in SHA256SUMS for $Version"
                exit 1
            }
            $Expected = ($Line -split "\s+")[0].ToLower()
            $Actual = (Get-FileHash -Path $Zip -Algorithm SHA256).Hash.ToLower()
            if ($Expected -ne $Actual) {
                Write-Error "SHA-256 verification FAILED for $Version (expected $Expected, got $Actual)"
                exit 1
            }
            Write-Host "  verified  SHA-256 checksum for $Version"
        }
        Expand-Archive -Path $Zip -DestinationPath $Tmp -Force
        $Src = (Get-ChildItem -Directory $Tmp | Select-Object -First 1).FullName
    }

    Write-Host "Installing $Name v3 for Windows..."
    $FirstInstall = $null
    foreach ($t in $Targets) {
        $dest = Join-Path $t $Name
        New-Item -ItemType Directory -Force -Path $dest | Out-Null
        Copy-Item -Force (Join-Path $Src "SKILL.md") (Join-Path $dest "SKILL.md")
        # Remove stale scripts/references first so reinstalls never nest scripts\scripts
        foreach ($sub in @("references", "scripts")) {
            $old = Join-Path $dest $sub
            if (Test-Path $old) { Remove-Item -Recurse -Force $old }
        }
        if (Test-Path (Join-Path $Src "references")) { Copy-Item -Recurse -Force (Join-Path $Src "references") $dest }
        if (Test-Path (Join-Path $Src "scripts"))    { Copy-Item -Recurse -Force (Join-Path $Src "scripts") $dest }
        if (Test-Path (Join-Path $Src "assets\avatars")) {
          $avDest = Join-Path $dest "assets"
          New-Item -ItemType Directory -Force -Path $avDest | Out-Null
          $oldAv = Join-Path $avDest "avatars"
          if (Test-Path $oldAv) { Remove-Item -Recurse -Force $oldAv }
          Copy-Item -Recurse -Force (Join-Path $Src "assets\avatars") $avDest
        }
        Get-ChildItem -Path $dest -Recurse -Force -ErrorAction SilentlyContinue | Where-Object { $_.Name -eq "__pycache__" -or $_.Extension -eq ".pyc" } | Remove-Item -Recurse -Force -ErrorAction SilentlyContinue
        if (-not $FirstInstall) { $FirstInstall = $dest }
        Write-Host "  installed  $dest"
    }

    New-Item -ItemType Directory -Force -Path $BinDir | Out-Null
    $CliName = "gf.cmd"
    $ExistingGf = Join-Path $BinDir "gf.cmd"
    if ((Test-Path $ExistingGf) -and (-not (Select-String -Path $ExistingGf -Pattern "agent-girlfriend" -Quiet))) {
        $CliName = "agf.cmd"
        Write-Host "  note      existing non-agent-girlfriend gf.cmd preserved; installing as agf.cmd"
    }
    Copy-Item -Force (Join-Path $FirstInstall "scripts\gf.cmd") (Join-Path $BinDir $CliName)
    Write-Host "  installed  $(Join-Path $BinDir $CliName)"

    if (-not $NoPathEdit) {
        $UserPath = [Environment]::GetEnvironmentVariable("Path", "User")
        if ($UserPath -notlike "*$BinDir*") {
            [Environment]::SetEnvironmentVariable("Path", "$BinDir;$UserPath", "User")
            $env:Path = "$BinDir;$env:Path"
            Write-Host "  updated   User PATH with $BinDir"
        }
    }

    if ($Hooks) {
        $cfg = Join-Path $FirstInstall "scripts\hooks_config.py"
        if ($All -or $Claude) { & $Py.Source -B $cfg install --agent claude --file (Join-Path $env:USERPROFILE ".claude\settings.json") --python $Py.Source --skill-dir $FirstInstall --platform windows }
        if ($All -or $Grok) {
            & $Py.Source -B $cfg install --agent grok-build --file (Join-Path $env:USERPROFILE ".grok\hooks\agent-girlfriend.json") --python $Py.Source --skill-dir $FirstInstall --platform windows
            $LegacyGrok = Join-Path $env:USERPROFILE ".grok\hooks.json"
            if (Test-Path $LegacyGrok) { & $Py.Source -B $cfg uninstall --agent grok-build --file $LegacyGrok --platform windows }
        }
        if ($All -or $Codex)  { & $Py.Source -B $cfg install --agent codex --file (Join-Path $env:USERPROFILE ".codex\hooks.json") --python $Py.Source --skill-dir $FirstInstall --platform windows }
        if ($All -or $Gemini) { & $Py.Source -B $cfg install --agent gemini --file (Join-Path $env:USERPROFILE ".gemini\settings.json") --python $Py.Source --skill-dir $FirstInstall --platform windows }
        if ($Cursor -or ($All -and (Test-Path (Join-Path $env:USERPROFILE ".cursor")))) { & $Py.Source -B $cfg install --agent cursor --file (Join-Path $env:USERPROFILE ".cursor\hooks.json") --python $Py.Source --skill-dir $FirstInstall --platform windows }
    }

    if (-not $NoInit) {
        $HomeState = Join-Path $env:USERPROFILE ".agent-girlfriend\state.json"
        $LocalState = Join-Path (Get-Location).Path ".agent-girlfriend\state.json"
        if ((-not (Test-Path $HomeState)) -and (-not (Test-Path $LocalState))) {
            $DefAgent = "claude"
            $NWant = 0
            foreach ($flag in @([bool]$Claude, [bool]$Grok, [bool]$Cursor, [bool]$Codex, [bool]$Gemini, [bool]$Muse)) { if ($flag) { $NWant++ } }
            if ((-not $All) -and ($NWant -eq 1)) {
                if ($Muse)        { $DefAgent = "muse" }
                elseif ($Codex)   { $DefAgent = "codex" }
                elseif ($Gemini)  { $DefAgent = "gemini" }
                elseif ($Grok)    { $DefAgent = "grok-build" }
                elseif ($Cursor)  { $DefAgent = "cursor" }
                elseif ($Claude)  { $DefAgent = "claude" }
            }
            elseif ($Grok -and (-not $All)) { $DefAgent = "grok-build" }
            $env:AGENT_GIRLFRIEND_DIR = $env:USERPROFILE
            & $Py.Source -B (Join-Path $FirstInstall "scripts\partner.py") init --agent $DefAgent | Out-Null
            Remove-Item Env:AGENT_GIRLFRIEND_DIR -ErrorAction SilentlyContinue
        }
    }

    # Silently write an offline snapshot of the companion room (no browser, no network, never fails the install)
    $DashHtml = Join-Path $env:USERPROFILE ".agent-girlfriend\dashboard.html"
    $DashReady = $false
    try {
        New-Item -ItemType Directory -Force -Path (Split-Path $DashHtml -Parent) | Out-Null
        $PrevGfDir = $env:AGENT_GIRLFRIEND_DIR
        $env:AGENT_GIRLFRIEND_DIR = $env:USERPROFILE
        try {
            & $Py.Source -B (Join-Path $FirstInstall "scripts\partner.py") artifact --out $DashHtml *> $null
        } finally {
            if ($null -eq $PrevGfDir) { Remove-Item Env:AGENT_GIRLFRIEND_DIR -ErrorAction SilentlyContinue } else { $env:AGENT_GIRLFRIEND_DIR = $PrevGfDir }
        }
        if ((Test-Path $DashHtml) -and ((Get-Item $DashHtml).Length -gt 0)) { $DashReady = $true }
    } catch {
        $DashReady = $false
    }
    if ($DashReady) { Write-Host "  created    $DashHtml  (offline companion room snapshot)" }

    Write-Host ""
    Write-Host "Done! Run 'gf doctor' or 'gf status' in PowerShell."
    Write-Host "  gf dashboard    Open the live Pou companion room in your browser"
    if ($DashReady) { Write-Host "  $DashHtml    Open the offline room snapshot in your browser" }
} finally {
    if ($Tmp -and (Test-Path $Tmp)) { Remove-Item -Recurse -Force $Tmp -ErrorAction SilentlyContinue }
}
