# Ubuntu 迁移与真机调试

## 1. 安装基础环境

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip iproute2 ethtool ffmpeg
```

安装与CPU架构匹配的海康机器人 Linux MVS SDK/Runtime，并确认存在
`libMvCameraControl.so`。常见安装目录为 `/opt/MVS/lib/64/`。

## 2. 配置相机网卡

先查看接口名称：

```bash
ip -br link
sudo ethtool <接口名> | grep -E "Speed|Link detected"
```

临时设置相机网卡地址：

```bash
sudo ip addr flush dev <接口名>
sudo ip addr add 192.168.0.100/24 dev <接口名>
sudo ip link set dev <接口名> up
ping -c 3 192.168.0.15
```

测试网卡和整条链路是否支持 Jumbo 9K：

```bash
sudo ip link set dev <接口名> mtu 9000
ping -M do -s 8972 -c 3 192.168.0.15
```

若设置时报 `Invalid argument`，说明网卡或驱动不支持。若设置成功但大包
Ping失败，说明交换机或相机侧尚未启用巨帧。恢复命令：

```bash
sudo ip link set dev <接口名> mtu 1500
```

## 3. 启动项目

```bash
chmod +x run-ubuntu.sh
./run-ubuntu.sh
```

浏览器打开 `http://127.0.0.1:8080`。

## 4. 当前硬件参数

- 相机：MV-CU013-A0GC，序列号 DA6512948，IP 192.168.0.15
- 图像：1280×1024、BayerGB8
- 当前曝光：8287μs，Gain 13.57
- 当前同步：MVS SDK TriggerSoftware
- 当前白平衡：R/G/B = 1140/1024/1540

Windows下MTU 1500实测极限约70.5fps；当前自然亮度曝光下约44.7fps。
Ubuntu不会自动突破链路带宽，仍需支持Jumbo 9K的网卡和交换机。

## 5. 双相机

两台相机接入后，把 `config.yaml` 中的 `camera.count` 改为2，并添加第二台
相机序列号。两路1280×1024 Bayer8 90fps的总原始数据接近1.89Gbps，
交换机到主机需要2.5GbE上联，或者为两台相机分别使用独立1GbE网卡。
