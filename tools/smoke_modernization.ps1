param(
    [switch]$Live,
    [string]$Model = 'gemini-3.5-flash-lite',
    [string]$Python = '.integration\venv311\Scripts\python.exe'
)
$ErrorActionPreference = 'Stop'
# Model configuration only. Credentials must already be provided by the launching shell.
$env:GEMINI_MODEL = $Model
$taskRoot = Split-Path -Parent $PSScriptRoot
$taskPython = if ([System.IO.Path]::IsPathRooted($Python)) { $Python } else { Join-Path $taskRoot $Python }
$taskScript = Join-Path $PSScriptRoot 'smoke_modernization.py'
if ($Live) {
    & $taskPython $taskScript --live
} else {
    & $taskPython $taskScript
}
exit $LASTEXITCODE
