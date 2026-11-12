<#
.SYNOPSIS
Creates the orders platform's secrets in a folder outside every repository (P1.4d).

.DESCRIPTION
Writes one file per secret into the secrets folder, which defaults to
$env:ORDERS_SECRETS_DIR:

  orders_mgmt_read_token     management identity mgmt-read (used from P3.5b)
  orders_mgmt_control_token  management identity mgmt-control (used from P3.5b)
  orders_operator_token      the operator identity (used from P3.5b)
  orders_db_password         the PostgreSQL password (used by compose.yaml now)

Each value is 32 random bytes from the operating system's cryptographic
generator, base64url-encoded without padding: 43 characters, no line break.

A file that already exists is kept, never overwritten: PostgreSQL reads its
password only when it first creates its data volume, so a new password would
lock the app out of an existing database. To rotate everything, stop the stack
with "docker compose down --volumes", delete the files, and run this again.

The script never prints a secret. It refuses a folder inside a git work tree,
and it refuses to finish if two secrets are equal.

.PARAMETER SecretsDir
The folder to write to. Defaults to $env:ORDERS_SECRETS_DIR.

.EXAMPLE
$env:ORDERS_SECRETS_DIR = "$HOME\.bounded-response-conf\secrets\orders"
.\scripts\new-secrets.ps1
#>
[CmdletBinding()]
param(
    [string]$SecretsDir = $env:ORDERS_SECRETS_DIR
)

Set-StrictMode -Version 3
$ErrorActionPreference = 'Stop'

$names = @(
    'orders_mgmt_read_token',
    'orders_mgmt_control_token',
    'orders_operator_token',
    'orders_db_password'
)

function New-SecretValue {
    $bytes = New-Object byte[] 32
    $rng = [System.Security.Cryptography.RandomNumberGenerator]::Create()
    try { $rng.GetBytes($bytes) } finally { $rng.Dispose() }
    return [Convert]::ToBase64String($bytes).TrimEnd('=').Replace('+', '-').Replace('/', '_')
}

if ([string]::IsNullOrWhiteSpace($SecretsDir)) {
    throw 'No secrets folder. Set ORDERS_SECRETS_DIR (for example to $HOME\.bounded-response-conf\secrets\orders) or pass -SecretsDir.'
}
$folder = [System.IO.Path]::GetFullPath($SecretsDir)

# Refuse any folder inside a git work tree, so a secret can never be committed.
$probe = $folder
while ($probe) {
    if (Test-Path -LiteralPath (Join-Path $probe '.git')) {
        throw "The secrets folder $folder is inside the git work tree at $probe. Choose a folder outside every repository."
    }
    $parent = Split-Path -Parent $probe
    if (-not $parent -or $parent -eq $probe) { break }
    $probe = $parent
}

if (Test-Path -LiteralPath $folder -PathType Leaf) {
    throw "The secrets folder $folder is a file."
}
New-Item -ItemType Directory -Force -Path $folder | Out-Null

$encoding = New-Object System.Text.UTF8Encoding $false
$values = @{}
foreach ($name in $names) {
    $path = Join-Path $folder $name
    if (Test-Path -LiteralPath $path) {
        $existing = [System.IO.File]::ReadAllText($path).Trim()
        if (-not $existing) {
            throw "$path exists but is empty. Delete it, then run this script again."
        }
        $values[$name] = $existing
        Write-Output "kept     $name"
        continue
    }
    $value = New-SecretValue
    # CreateNew fails rather than overwrite a file that appeared in the meantime.
    $stream = [System.IO.File]::Open($path, [System.IO.FileMode]::CreateNew, [System.IO.FileAccess]::Write)
    try {
        $bytes = $encoding.GetBytes($value)
        $stream.Write($bytes, 0, $bytes.Length)
    } finally {
        $stream.Dispose()
    }
    $values[$name] = $value
    Write-Output "created  $name"
}

$distinct = New-Object 'System.Collections.Generic.HashSet[string]' ([System.StringComparer]::Ordinal)
foreach ($value in $values.Values) { [void]$distinct.Add($value) }
if ($distinct.Count -ne $names.Count) {
    throw "Two secrets in $folder are equal. Each identity needs its own value; delete the files and run this script again."
}
Write-Output "Secrets are in $folder"
