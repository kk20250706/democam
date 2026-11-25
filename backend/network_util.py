from __future__ import annotations

import ipaddress
import json
import platform
import socket
import subprocess
from pathlib import Path
from typing import Any


def _powershell(cmd: str) -> str:
    completed = subprocess.run(
        ["powershell", "-NoProfile", "-Command", cmd],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
    )
    return (completed.stdout or "").strip()


def ethernet_info() -> dict[str, Any]:
    """读取相机侧有线网卡状态，兼容 Windows 和 Linux。"""
    if platform.system() != "Windows":
        return _linux_ethernet_info()

    script = r"""
$adapters = Get-NetAdapter | Where-Object {
  $_.Status -eq 'Up' -and
  $_.Name -notmatch 'Wi-Fi|Bluetooth|vEthernet|WSL|Loopback' -and
  $_.InterfaceDescription -notmatch 'Virtual|PANGP|Cisco|Hyper-V|VPN'
}
$out = @()
foreach ($a in $adapters) {
  $ip = Get-NetIPAddress -InterfaceIndex $a.ifIndex -AddressFamily IPv4 -ErrorAction SilentlyContinue |
        Where-Object { $_.IPAddress -notlike '127.*' } | Select-Object -First 1
  if ($ip) {
    $prefix = [int]$ip.PrefixLength
    $addr = [System.Net.IPAddress]::Parse($ip.IPAddress).GetAddressBytes()
    $mask = [byte[]]@(0,0,0,0)
    for ($i=0; $i -lt $prefix; $i++) { $mask[[Math]::Floor($i/8)] = $mask[[Math]::Floor($i/8)] -bor (128 -shr ($i % 8)) }
    $bcast = [byte[]]@(0,0,0,0)
    for ($i=0; $i -lt 4; $i++) { $bcast[$i] = $addr[$i] -bor (-bnot $mask[$i] -band 255) }
    $broadcast = ($bcast -join '.')
    $out += [pscustomobject]@{
      Name=$a.Name; Status=$a.Status; LinkSpeed=$a.LinkSpeed;
      IPv4=$ip.IPAddress; PrefixLength=$prefix; Broadcast=$broadcast; Mac=$a.MacAddress
    }
  }
}
$out | ConvertTo-Json -Compress
"""
    raw = _powershell(script)
    if not raw:
        return {"adapters": [], "hint": "未找到已连接的有线网卡"}

    data = json.loads(raw)
    adapters = data if isinstance(data, list) else [data]
    return {"adapters": adapters}


def _linux_ethernet_info() -> dict[str, Any]:
    try:
        completed = subprocess.run(
            ["ip", "-j", "-4", "addr", "show", "up"],
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if completed.returncode != 0:
            return {"adapters": [], "hint": completed.stderr.strip() or "ip 命令执行失败"}
        interfaces = json.loads(completed.stdout or "[]")
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        return {"adapters": [], "hint": f"读取 Linux 网卡失败: {exc}"}

    adapters: list[dict[str, Any]] = []
    ignored_prefixes = ("lo", "docker", "veth", "br-", "virbr", "tun", "tap")
    for interface in interfaces:
        name = str(interface.get("ifname") or "")
        if not name or name.startswith(ignored_prefixes):
            continue
        ipv4 = next(
            (
                item
                for item in interface.get("addr_info") or []
                if item.get("family") == "inet" and item.get("local")
            ),
            None,
        )
        if not ipv4:
            continue
        address = str(ipv4["local"])
        prefix = int(ipv4.get("prefixlen") or 24)
        broadcast = ipv4.get("broadcast") or str(
            ipaddress.ip_network(f"{address}/{prefix}", strict=False).broadcast_address
        )
        speed = ""
        try:
            speed_mbps = int(
                (Path("/sys/class/net") / name / "speed").read_text(encoding="ascii").strip()
            )
            if speed_mbps > 0:
                speed = f"{speed_mbps / 1000:g} Gbps" if speed_mbps >= 1000 else f"{speed_mbps} Mbps"
        except (OSError, ValueError):
            pass
        adapters.append(
            {
                "Name": name,
                "Status": str(interface.get("operstate") or "UP"),
                "LinkSpeed": speed,
                "IPv4": address,
                "PrefixLength": prefix,
                "Broadcast": broadcast,
                "Mac": str(interface.get("address") or ""),
            }
        )
    if not adapters:
        return {"adapters": [], "hint": "未找到已连接并配置 IPv4 的有线网卡"}
    return {"adapters": adapters}


def guess_broadcast(preferred: str = "") -> str:
    if preferred:
        return preferred
    info = ethernet_info()
    adapters = info.get("adapters") or []
    for a in adapters:
        if a.get("Broadcast"):
            return a["Broadcast"]
    # 回退：本机路由探测
    try:
        s = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        s.connect(("8.8.8.8", 80))
        ip = s.getsockname()[0]
        s.close()
        parts = ip.split(".")
        parts[-1] = "255"
        return ".".join(parts)
    except OSError:
        return "255.255.255.255"
