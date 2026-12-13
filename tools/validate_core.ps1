[CmdletBinding(DefaultParameterSetName = 'Prepare')]
param(
    [Parameter(ParameterSetName = 'Live')][switch]$Live,
    [Parameter(ParameterSetName = 'Mock')][switch]$Mock,
    [Parameter(ParameterSetName = 'DockerCheck')][switch]$DockerCheck,
    [Parameter(ParameterSetName = 'Replay')][switch]$Replay,
    [string]$Model = 'gemini-3.5-flash-lite',
    [string]$Python = '.integration\venv311\Scripts\python.exe',
    [string]$DockerBin = '',
    [string]$Output = ''
)
$ErrorActionPreference = 'Stop'
$taskRoot = Split-Path -Parent $PSScriptRoot
$taskPython = if ([System.IO.Path]::IsPathRooted($Python)) { $Python } else { Join-Path $taskRoot $Python }
$taskScript = Join-Path $PSScriptRoot 'validate_core.py'
# Credentials must be supplied by the launching shell. Never read .env or inspect the key.
$env:GEMINI_MODEL = $Model
if ($DockerCheck -or $Live -or $Replay) {
    if (-not $DockerBin) {
        $taskCommand = Get-Command docker -ErrorAction SilentlyContinue
        if ($taskCommand) { $DockerBin = $taskCommand.Source }
        else {
            $DockerBin = Join-Path $env:LOCALAPPDATA 'Programs\DockerDesktop\resources\bin\docker.exe'
            if (-not (Test-Path -LiteralPath $DockerBin)) { throw 'Supply -DockerBin with the Docker executable path.' }
        }
    }
    $env:VERISHIFT_DOCKER_BIN = $DockerBin
    $env:VERISHIFT_COBOL_IMAGE = 'verishift-cobol:phase8a-41b831c'
    $env:VERISHIFT_PYTHON_IMAGE = 'verishift-python:phase8a-41b831c'
    $env:DOCKER_CONTEXT = 'desktop-linux'
}
$taskArguments = @()
if ($Replay) { $taskArguments += '--replay' }
elseif ($Live) { $taskArguments += '--live' }
elseif ($Mock) { $taskArguments += '--mock' }
elseif ($DockerCheck) { $taskArguments += '--docker-check' }
if ($Output) {
    $taskOutput = if ([System.IO.Path]::IsPathRooted($Output)) { $Output } else { Join-Path $taskRoot $Output }
    $taskArguments += @('--output', $taskOutput)
}
& $taskPython $taskScript @taskArguments
exit $LASTEXITCODE
