$ErrorActionPreference = 'Stop'

$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Missing .venv Python. Set up the virtual environment using the Windows instructions in README.md.'
}

$instance = Join-Path $PSScriptRoot 'instance'
$database = Join-Path $instance 'studio-local-test.sqlite3'
$keyFile = Join-Path $instance 'studio-local-signing.key'
[void][System.IO.Directory]::CreateDirectory($instance)

if (-not [System.IO.File]::Exists($keyFile)) {
    $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try {
        $bytes = New-Object byte[] 32
        $random.GetBytes($bytes)
    } finally {
        $random.Dispose()
    }

    $hex = [System.BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
    $keyBytes = [System.Text.Encoding]::ASCII.GetBytes($hex)
    $stream = [System.IO.File]::Open($keyFile, 'CreateNew', 'Write', 'None')
    try {
        $stream.Write($keyBytes, 0, $keyBytes.Length)
    } finally {
        $stream.Dispose()
    }
}

$key = [System.IO.File]::ReadAllText($keyFile).Trim()
if ($key -cnotmatch '^[0-9a-f]{64}$') {
    throw 'The local signing key is invalid. Restore instance/studio-local-signing.key from your local backup.'
}

$settings = @{
    DAYANA_DATABASE = $database
    DAYANA_SECRET_KEY = $key
    DAYANA_LOCAL_HTTP = '1'
    DAYANA_OWNER_PASSWORD_HASH = $null
    DAYANA_TRUST_PROXY = $null
    DAYANA_CONTACT_EMAIL = $null
    FLASK_SKIP_DOTENV = '1'
}
$previous = @{}

Push-Location -LiteralPath $PSScriptRoot
try {
    foreach ($name in $settings.Keys) {
        $previous[$name] = [Environment]::GetEnvironmentVariable($name, 'Process')
        [Environment]::SetEnvironmentVariable($name, $settings[$name], 'Process')
    }

    & $python -m flask --app app --no-debug run --host 127.0.0.1 --port 5000 --reload
    if ($LASTEXITCODE -ne 0) {
        throw "Flask exited with code $LASTEXITCODE."
    }
} finally {
    foreach ($name in $previous.Keys) {
        [Environment]::SetEnvironmentVariable($name, $previous[$name], 'Process')
    }
    Pop-Location
}
