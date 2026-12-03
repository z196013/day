$ErrorActionPreference = 'Stop'
$sandbox = Join-Path ([IO.Path]::GetTempPath()) ('day-dpapi-test-' + [guid]::NewGuid().ToString('N'))
[void][IO.Directory]::CreateDirectory($sandbox)
$fixture = Join-Path $sandbox 'fixture.dpapi.json'
$providerScript = Join-Path (Split-Path -Parent $PSScriptRoot) 'scripts/Set-ResearchProvider.ps1'
$env:DAY_VALIDATION_DUMMY_CLIPBOARD = 'dummy-provider-' + ('x' * 180)
function Get-Clipboard { param([switch]$Raw) return $env:DAY_VALIDATION_DUMMY_CLIPBOARD }

try {
    & $providerScript -BaseUrl 'https://models.example.test/v1' -Model fixture -CredentialFile $fixture -FromClipboard
    $env:DAY_VALIDATION_DUMMY_CLIPBOARD += 'replacement'
    & $providerScript -BaseUrl 'https://models.example.test/v1' -Model fixture -CredentialFile $fixture -FromClipboard -ReplaceExisting
    $protected = Get-Content -LiteralPath $fixture -Raw | ConvertFrom-Json
    $testKey = ConvertTo-SecureString -String $protected.protected_key
    try {
        if ([System.Net.NetworkCredential]::new('', $testKey).Password -ne $env:DAY_VALIDATION_DUMMY_CLIPBOARD) {
            throw 'The whole key must survive replacement and DPAPI decoding.'
        }
    } finally {
        $testKey.Dispose()
    }
    Write-Output 'Long credential creation and replacement passed.'
} finally {
    Remove-Item Env:DAY_VALIDATION_DUMMY_CLIPBOARD
    if (Test-Path -LiteralPath $fixture) { Remove-Item -LiteralPath $fixture }
    [IO.Directory]::Delete($sandbox)
}
