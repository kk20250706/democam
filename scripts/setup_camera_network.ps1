# 将有线网卡配到已发现相机的网段：192.168.0.100/24
# 相机当前地址：192.168.0.15（MV-CU013-A0GC / DA6512948）
# 需要管理员权限运行

$ErrorActionPreference = "Stop"
$Adapter = Get-NetAdapter | Where-Object {
  $_.Status -eq "Up" -and $_.Name -match "Ethernet" -and $_.Name -notmatch "vEthernet|Bluetooth"
} | Select-Object -First 1

if (-not $Adapter) {
  Write-Host "未找到已连接的 Ethernet 网卡。请确认交换机/POE 已接好。" -ForegroundColor Red
  exit 1
}

Write-Host "目标网卡: $($Adapter.Name)  $($Adapter.LinkSpeed)  $($Adapter.MacAddress)"

Get-NetIPAddress -InterfaceIndex $Adapter.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
  Where-Object { $_.IPAddress -notlike "127.*" } |
  ForEach-Object {
    Write-Host "移除旧地址 $($_.IPAddress)"
    Remove-NetIPAddress -InterfaceIndex $Adapter.ifIndex -IPAddress $_.IPAddress -Confirm:$false -ErrorAction SilentlyContinue
  }

Set-NetIPInterface -InterfaceIndex $Adapter.ifIndex -AddressFamily IPv4 -Dhcp Disabled -ErrorAction SilentlyContinue
New-NetIPAddress -InterfaceIndex $Adapter.ifIndex -IPAddress 192.168.0.100 -PrefixLength 24 -ErrorAction Stop | Out-Null
Write-Host "已设置 192.168.0.100/24" -ForegroundColor Green

# 巨帧能提高 90fps 的稳定性；网卡不支持时忽略
try {
  Set-NetAdapterAdvancedProperty -Name $Adapter.Name -DisplayName "Jumbo Packet" -DisplayValue "9014 Bytes" -ErrorAction Stop
  Write-Host "已开启 Jumbo 9014" -ForegroundColor Green
} catch {
  try {
    Set-NetAdapterAdvancedProperty -Name $Adapter.Name -DisplayName "Jumbo Packet" -DisplayValue "9014" -ErrorAction Stop
    Write-Host "已开启 Jumbo 9014" -ForegroundColor Green
  } catch {
    Write-Host "未改 Jumbo（网卡名称不同，不影响先联调）"
  }
}
