# Starts VeriShift: the backend with your Gemini settings loaded, and the frontend if it is not already running.
#   powershell -ExecutionPolicy Bypass -File tools\start.ps1
# Settings come from .env (lines GEMINI_API_KEY=... and GEMINI_MODEL=...). The key is never printed.
param(
    [string]$EnvFile,
    [int]$Port = 8000,
    [switch]$BackendOnly
)
$ErrorActionPreference = "Stop"
$root = Split-Path -Parent $PSScriptRoot
$sibling = Join-Path (Split-Path -Parent $root) "VeriShift"

function Find-First([string[]]$paths) { $paths | Where-Object { Test-Path $_ } | Select-Object -First 1 }
function Test-Listening([int]$number) { [bool](Get-NetTCPConnection -State Listen -LocalPort $number -ErrorAction SilentlyContinue) }
function Stop-Start([string]$message) { Write-Host "Not started: $message" -ForegroundColor Red; exit 1 }

if (-not $EnvFile) { $EnvFile = Find-First @((Join-Path $root ".env"), (Join-Path $sibling ".env")) }
if (-not $EnvFile -or -not (Test-Path $EnvFile)) { Stop-Start "no .env file. Create $root\.env with GEMINI_API_KEY and GEMINI_MODEL." }
foreach ($name in "GEMINI_API_KEY", "GEMINI_MODEL") {
    if (-not (Select-String -Path $EnvFile -Pattern "^\s*$name\s*=\s*\S" -Quiet)) { Stop-Start "$name is missing in $EnvFile" }
    # uvicorn does not override variables that are already set, so a stale one in this terminal would win
    Remove-Item "Env:$name" -ErrorAction SilentlyContinue
}

# used only when the main model is overloaded or too slow; set GEMINI_FALLBACK_MODEL in .env to choose another
if (-not (Select-String -Path $EnvFile -Pattern "^\s*GEMINI_FALLBACK_MODEL\s*=" -Quiet)) { $env:GEMINI_FALLBACK_MODEL = "gemini-3.1-flash-lite" }

$python = Find-First @((Join-Path $root ".venv\Scripts\python.exe"), (Join-Path $sibling ".integration\venv-app\Scripts\python.exe"))
if (-not $python) { Stop-Start "no Python environment. See README.md, step 2." }
& $python -c "import google.genai, dotenv, uvicorn"
if ($LASTEXITCODE -ne 0) { Stop-Start "packages are missing: pip install -r backend/requirements.txt -r backend/requirements-core.txt" }

foreach ($image in "verishift-cobol:latest", "verishift-python:latest") {
    $found = $false
    try { $null = docker image inspect $image 2>$null; $found = $LASTEXITCODE -eq 0 } catch {}
    if (-not $found) { Stop-Start "Docker Desktop is not running, or the image $image is not built (README.md, step 1)." }
}

if (Test-Listening $Port) { Stop-Start "port $Port is already in use. Stop the old backend first (Ctrl+C in its terminal)." }

if (-not $BackendOnly -and -not (Test-Listening 5173)) {
    Start-Process powershell -WorkingDirectory (Join-Path $root "frontend") -ArgumentList "-NoExit", "-Command", "npm run dev"
}

Write-Host "Backend on http://localhost:$Port, settings from $EnvFile. Open http://localhost:5173. Ctrl+C stops the backend."
Set-Location (Join-Path $root "backend")
# uvicorn logs to stderr, which PowerShell 5.1 would treat as fatal when a caller redirects it
$ErrorActionPreference = "Continue"
& $python -m uvicorn app.main:app --port $Port --env-file $EnvFile
