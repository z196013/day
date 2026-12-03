[CmdletBinding()]
param(
    [Parameter(Mandatory = $true)] [uri] $BaseUrl,
    [Parameter(Mandatory = $true)] [string] $Model,
    [ValidateSet('max_tokens', 'max_completion_tokens')] [string] $TokenField = 'max_tokens',
    [string] $CredentialFile = (Join-Path $env:LOCALAPPDATA 'DayResearchValidation/provider.dpapi.json'),
    [switch] $FromClipboard,
    [switch] $ClearClipboard,
    [switch] $ReplaceExisting
)

$ErrorActionPreference = 'Stop'
if ($BaseUrl.Scheme -ne 'https' -or -not $BaseUrl.Host -or $BaseUrl.UserInfo -or $BaseUrl.Query -or $BaseUrl.Fragment) {
    throw 'Use an HTTPS API prefix without credentials, query, or fragment.'
}
if (Test-Path -LiteralPath $CredentialFile) {
    if (-not $ReplaceExisting) { throw 'Credential file already exists. Use -ReplaceExisting to change it.' }
}
$secret = $null
try {
    if ($FromClipboard) {
        $value = ([string](Get-Clipboard -Raw)).Trim()
        if (-not $value) { throw 'Copy the API key before using -FromClipboard.' }
        try { $secret = ConvertTo-SecureString $value -AsPlainText -Force }
        finally { Remove-Variable -Name value -ErrorAction SilentlyContinue }
    } else {
        $secret = Read-Host 'Cloud API key' -AsSecureString
    }
    if (-not $secret -or $secret.Length -eq 0) { throw 'An API key is required.' }
    $path = [IO.Path]::GetFullPath($CredentialFile)
    [void][IO.Directory]::CreateDirectory([IO.Path]::GetDirectoryName($path))
    $configuration = @{
        base_url = $BaseUrl.AbsoluteUri.TrimEnd('/')
        model = $Model.Trim()
        token_field = $TokenField
        protected_key = ConvertFrom-SecureString $secret
    } | ConvertTo-Json
    $temp = "$path.$([guid]::NewGuid().ToString('N')).tmp"
    $backup = "$temp.backup"
    try {
        [IO.File]::WriteAllText($temp, $configuration)
        if ($ReplaceExisting -and [IO.File]::Exists($path)) { [IO.File]::Replace($temp, $path, $backup) }
        else { [IO.File]::Move($temp, $path) }
    } finally {
        if ([IO.File]::Exists($temp)) { [IO.File]::Delete($temp) }
        if ([IO.File]::Exists($backup)) { [IO.File]::Delete($backup) }
    }
    if ($FromClipboard -and $ClearClipboard) { Set-Clipboard -Value '' }
    Write-Output 'Saved credentials protected by the current Windows account.'
} finally {
    if ($secret) { $secret.Dispose() }
}
