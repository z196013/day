[CmdletBinding()]
param(
    [ValidateSet('doctor', 'tick', 'status', 'dashboard', 'plan', 'audit')] [string] $Operation = 'tick',
    [string] $CredentialFile = (Join-Path $env:LOCALAPPDATA 'DayResearchValidation/provider.dpapi.json'),
    [string] $Config = (Join-Path $env:LOCALAPPDATA 'DayResearchProgram/program.toml'),
    [string] $State = (Join-Path $env:LOCALAPPDATA 'DayResearchProgram/state.sqlite3'),
    [string] $Papers = (Join-Path (Split-Path -Parent $PSScriptRoot) 'papers.db'),
    [string] $Reports = (Join-Path $env:LOCALAPPDATA 'DayResearchProgram/reports'),
    [string] $Dashboard = (Join-Path $env:LOCALAPPDATA 'DayResearchProgram/dashboard.html'),
    [string] $Inbox
)

$ErrorActionPreference = 'Stop'
$names = @('RESEARCH_LLM_BASE_URL', 'RESEARCH_LLM_API_KEY', 'RESEARCH_LLM_MODEL', 'RESEARCH_LLM_TOKEN_FIELD')
$original = @{}
foreach ($name in $names) { $original[$name] = [Environment]::GetEnvironmentVariable($name, 'Process') }
$secure = $null
$arguments = @('--config', [IO.Path]::GetFullPath($Config), '--state', [IO.Path]::GetFullPath($State),
    '--papers', [IO.Path]::GetFullPath($Papers), '--reports', [IO.Path]::GetFullPath($Reports), $Operation)
if ($Operation -eq 'dashboard') { $arguments += [IO.Path]::GetFullPath($Dashboard) }
if ($Operation -eq 'tick' -and $Inbox) { $arguments += @('--inbox', [IO.Path]::GetFullPath($Inbox)) }
Push-Location -LiteralPath (Split-Path -Parent $PSScriptRoot)
try {
    if ($Operation -in @('doctor', 'tick')) {
        $provider = Get-Content -LiteralPath $CredentialFile -Raw | ConvertFrom-Json
        $secure = ConvertTo-SecureString -String $provider.protected_key
        $env:RESEARCH_LLM_BASE_URL = $provider.base_url
        $env:RESEARCH_LLM_MODEL = $provider.model
        $env:RESEARCH_LLM_TOKEN_FIELD = $provider.token_field
        $env:RESEARCH_LLM_API_KEY = [System.Net.NetworkCredential]::new('', $secure).Password
    }
    & python -m scripts.research_program @arguments
    $code = $LASTEXITCODE
} finally {
    if ($secure) { $secure.Dispose() }
    foreach ($name in $names) { [Environment]::SetEnvironmentVariable($name, $original[$name], 'Process') }
    Pop-Location
}
exit $code
