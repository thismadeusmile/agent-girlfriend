@echo off
setlocal enabledelayedexpansion
rem agent-girlfriend v3 Windows CLI wrapper (mirrors scripts/gf)
set "PY=python"
where python >nul 2>nul || set "PY=python3"
set "PARTNER="
if defined AGENT_GIRLFRIEND_SKILL_DIR if exist "%AGENT_GIRLFRIEND_SKILL_DIR%\scripts\partner.py" set "PARTNER=%AGENT_GIRLFRIEND_SKILL_DIR%\scripts\partner.py"
if not defined PARTNER if exist "%~dp0partner.py" set "PARTNER=%~dp0partner.py"
if not defined PARTNER if exist "%USERPROFILE%\.agents\skills\agent-girlfriend\scripts\partner.py" set "PARTNER=%USERPROFILE%\.agents\skills\agent-girlfriend\scripts\partner.py"
if not defined PARTNER if exist "%USERPROFILE%\.claude\skills\agent-girlfriend\scripts\partner.py" set "PARTNER=%USERPROFILE%\.claude\skills\agent-girlfriend\scripts\partner.py"
if not defined PARTNER if exist "%USERPROFILE%\.grok\skills\agent-girlfriend\scripts\partner.py" set "PARTNER=%USERPROFILE%\.grok\skills\agent-girlfriend\scripts\partner.py"
if not defined PARTNER if exist "%USERPROFILE%\.gemini\skills\agent-girlfriend\scripts\partner.py" set "PARTNER=%USERPROFILE%\.gemini\skills\agent-girlfriend\scripts\partner.py"
if not defined PARTNER if exist "%USERPROFILE%\.cursor\skills\agent-girlfriend\scripts\partner.py" set "PARTNER=%USERPROFILE%\.cursor\skills\agent-girlfriend\scripts\partner.py"
if not defined PARTNER if defined XDG_CONFIG_HOME if exist "%XDG_CONFIG_HOME%\muse\skills\agent-girlfriend\scripts\partner.py" set "PARTNER=%XDG_CONFIG_HOME%\muse\skills\agent-girlfriend\scripts\partner.py"
if not defined PARTNER if exist "%USERPROFILE%\.config\muse\skills\agent-girlfriend\scripts\partner.py" set "PARTNER=%USERPROFILE%\.config\muse\skills\agent-girlfriend\scripts\partner.py"
if not defined PARTNER (
  echo gf: agent-girlfriend not found. Run scripts\install.ps1 >&2
  exit /b 1
)

if "%~1"=="" (
  "%PY%" "%PARTNER%" prompt 2>nul
  echo.
  goto :show_help
)

set "CMD=%~1"
if /I "%CMD%"=="help" goto :show_help
if /I "%CMD%"=="-h" goto :show_help
if /I "%CMD%"=="--help" goto :show_help

if /I "%CMD%"=="log" (
  set "REST="
  shift
  :log_loop
  if "%~1"=="" goto :log_run
  set "REST=!REST! %1"
  shift
  goto :log_loop
  :log_run
  "%PY%" "%PARTNER%" win --verified --efficient !REST!
  exit /b %errorlevel%
)

if /I "%CMD%"=="swarm" (
  set "WANT_WEB=0"
  set "REST="
  shift
  :swarm_loop
  if "%~1"=="" goto :swarm_run
  if /I "%~1"=="--web" (
    set "WANT_WEB=1"
  ) else (
    set "REST=!REST! %1"
  )
  shift
  goto :swarm_loop
  :swarm_run
  if "!WANT_WEB!"=="1" (
    "%PY%" "%PARTNER%" dashboard --swarm !REST!
    exit /b %errorlevel%
  )
  "%PY%" "%PARTNER%" swarm !REST!
  exit /b %errorlevel%
)

for %%C in (init status metrics dashboard watch prompt memory vow experiment showdown arena card avatar update artifact win mistake lesson check date helper spawn-helper rename mode compact context intro doctor --dir --agent --sub-agent) do (
  if /I "%CMD%"=="%%C" (
    "%PY%" "%PARTNER%" %*
    exit /b %errorlevel%
  )
)

echo gf: unknown command '%CMD%' >&2
echo Run 'gf --help' to see all available commands. >&2
exit /b 2

:show_help
echo agent-girlfriend v3 CLI
echo.
echo Usage:
echo   gf status [--json]        Show relationship status, XP, mood, vows and streak
echo   gf dashboard [--swarm]    Open the WCAG 2.2 AA Pou companion room in browser
echo   gf watch [--once]         Live mini-Pou terminal panel
echo   gf swarm [--web] [--json] Swarm Neighborhood table (or browser with --web)
echo   gf memory add^|search^|list^|forget^|stats  Shared Home SQLite+FTS5 memory
echo   gf vow [TEXT^|--list]     Manage Binding Vows enforced by Stop hook
echo   gf experiment start^|status^|report^|stop^|verify  Switchback A/B + HMAC ledger
echo   gf showdown [--json]      Hook-verified Multi-Model Showdown leaderboard
echo   gf arena PROMPT --models  Head-to-head isolated git worktree benchmark
echo   gf card [--out card.svg]  Export privacy-safe 1200x675 X scorecard
echo   gf artifact [--swarm]     Self-contained zero-network HTML companion widget
echo   gf log [flags]            Log a verified efficient win (--verified --efficient)
echo   gf doctor [--json]        Health check: PATH, Python, hooks, home.db, ledger
exit /b 0
