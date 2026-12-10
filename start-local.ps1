$ErrorActionPreference = 'Stop'

$python = Join-Path $PSScriptRoot '.venv/Scripts/python.exe'
if (-not (Test-Path -LiteralPath $python -PathType Leaf)) {
    throw 'Missing .venv Python. Set up the virtual environment using the Windows instructions in README.md.'
}

$instance = Join-Path $PSScriptRoot 'instance'
$database = Join-Path $instance 'studio-local-test.sqlite3'
[void][System.IO.Directory]::CreateDirectory($instance)

function Get-LocalKey {
    param([string]$File, [switch]$Fernet)

    if (-not [System.IO.File]::Exists($File)) {
        $random = [System.Security.Cryptography.RandomNumberGenerator]::Create()
        try {
            $bytes = New-Object byte[] 32
            $random.GetBytes($bytes)
        } finally {
            $random.Dispose()
        }

        if ($Fernet) {
            $value = [Convert]::ToBase64String($bytes).Replace('+', '-').Replace('/', '_')
        } else {
            $value = [System.BitConverter]::ToString($bytes).Replace('-', '').ToLowerInvariant()
        }
        $keyBytes = [System.Text.Encoding]::ASCII.GetBytes($value)
        $stream = [System.IO.File]::Open($File, 'CreateNew', 'Write', 'None')
        try {
            $stream.Write($keyBytes, 0, $keyBytes.Length)
        } finally {
            $stream.Dispose()
        }
    }

    $value = [System.IO.File]::ReadAllText($File).Trim()
    $pattern = if ($Fernet) { '^[A-Za-z0-9_-]{43}=$' } else { '^[0-9a-f]{64}$' }
    if ($value -cnotmatch $pattern) {
        throw "The local key is invalid. Restore $File from your local backup."
    }
    return $value
}

$key = Get-LocalKey (Join-Path $instance 'studio-local-signing.key')
$totpKey = Get-LocalKey (Join-Path $instance 'studio-local-totp.key') -Fernet

$settings = @{
    DAYANA_DATABASE = $database
    DAYANA_MEDIA_ROOT = $null
    DAYANA_SECRET_KEY = $key
    DAYANA_TOTP_KEY = $totpKey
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
