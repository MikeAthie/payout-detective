# Launch only the project-local portable Ollama binary, in the foreground.
param([string] $Root = "$env:LOCALAPPDATA\payout-detective\s02")
$ErrorActionPreference = 'Stop'
$binary = Join-Path $Root 'ollama\ollama.exe'
$models = Join-Path $Root 'instruct'
$homeDir = Join-Path $Root 'instruct-home'
if (!(Test-Path -LiteralPath $binary -PathType Leaf) -or
    !(Test-Path -LiteralPath "$models\manifests\registry.ollama.ai\library\qwen3\4b-instruct")) {
    throw 'Install the project-local runtime and model first.'
}
# An empty directory prevents auto-generation of a signing key on first launch.
New-Item -ItemType Directory -Force -Path "$homeDir\.ollama\id_ed25519","$homeDir\temp" | Out-Null
$start = [System.Diagnostics.ProcessStartInfo]::new($binary, 'serve')
$start.UseShellExecute = $false
$start.WorkingDirectory = $homeDir
$start.Environment.Clear()
$start.Environment['SystemRoot'] = $env:SystemRoot
$start.Environment['WINDIR'] = $env:SystemRoot
$start.Environment['PATH'] = "$env:SystemRoot\System32;$env:SystemRoot"
$start.Environment['USERPROFILE'] = $homeDir
$start.Environment['HOME'] = $homeDir
$start.Environment['TEMP'] = "$homeDir\temp"
$start.Environment['TMP'] = "$homeDir\temp"
$start.Environment['LOCALAPPDATA'] = $homeDir
$start.Environment['APPDATA'] = $homeDir
$start.Environment['OLLAMA_HOST'] = '127.0.0.1:21434'
$start.Environment['OLLAMA_MODELS'] = $models
$start.Environment['OLLAMA_NO_CLOUD'] = '1'
$start.Environment['OLLAMA_GO_TEMPLATE'] = '0'
$start.Environment['OLLAMA_CONTEXT_LENGTH'] = '16384'
$start.Environment['OLLAMA_NUM_PARALLEL'] = '1'
$start.Environment['OLLAMA_KEEP_ALIVE'] = '1m'
$process = [System.Diagnostics.Process]::Start($start)
try {
    while (!$process.WaitForExit(500)) { }
    if ($process.ExitCode -ne 0) { throw 'Private daemon failed.' }
} finally {
    if (!$process.HasExited) { $process.Kill($true) }
    $process.Dispose()
}
