$ErrorActionPreference = "Stop"
$resultPath = Join-Path $PSScriptRoot "..\_installer\mtu_test_result.json"
$oldMtu = (Get-NetIPInterface -InterfaceAlias "Ethernet" -AddressFamily IPv4).NlMtu
$result = [ordered]@{
    old_mtu = $oldMtu
    requested_mtu = $null
    jumbo_ping_ok = $false
    final_mtu = $oldMtu
    ping_output = ""
    error = ""
}

try {
    Set-NetIPInterface -InterfaceAlias "Ethernet" -AddressFamily IPv4 -NlMtuBytes 9000
    $result.requested_mtu = (
        Get-NetIPInterface -InterfaceAlias "Ethernet" -AddressFamily IPv4
    ).NlMtu
    $result.ping_output = (
        & ping.exe 192.168.0.15 -n 3 -f -l 8972 2>&1 | Out-String
    ).Trim()
    $result.jumbo_ping_ok = $LASTEXITCODE -eq 0
    if (-not $result.jumbo_ping_ok) {
        Set-NetIPInterface -InterfaceAlias "Ethernet" -AddressFamily IPv4 -NlMtuBytes $oldMtu
    }
} catch {
    $result.error = $_.Exception.Message
    Set-NetIPInterface -InterfaceAlias "Ethernet" -AddressFamily IPv4 -NlMtuBytes $oldMtu `
        -ErrorAction SilentlyContinue
}

$result.final_mtu = (
    Get-NetIPInterface -InterfaceAlias "Ethernet" -AddressFamily IPv4
).NlMtu
$result | ConvertTo-Json -Depth 4 |
    Set-Content -Path $resultPath -Encoding UTF8
