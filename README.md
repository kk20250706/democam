# Democrare · 双相机帧同步录制

海康 GigE 工业相机录制服务：Bayer8、1280×1024、90fps 目标，支持 Web
预览、启停录像和 H.264 MP4 回放。

## 当前真机配置

- MVS 5.1.1 已安装。
- 已接入 `MV-CU013-A0GC / DA6512948 / 192.168.0.15`。
- 像素格式为 `BayerGB8`，分辨率为 `1280×1024`。
- 曝光 `8287μs`、Gain `13.57`。
- 白平衡为 R/G/B `1140/1024/1540`，并已修正 Bayer 解码顺序。
- 该机型没有 `Action1`，当前用 MVS SDK `TriggerSoftware` 帧同步。
- 当前 MTU 1500 的千兆网卡下实测约 44.7fps；90fps 仍作为触发目标。

严格的双机微秒级同步需要给两台相机的 `Line0` 接入同一个硬件触发源。
要接近 90fps，还需支持 Jumbo Frame 9K 的网卡，并增加照明以缩短曝光时间。

## 启动

```powershell
.\run.ps1
```

浏览器打开：http://127.0.0.1:8080

## Web 功能

- 双路实时预览（只接一台时显示 CAM 0）
- 启动/停止 MVS SDK 帧同步
- 开始/停止录像
- 历史录像回放

录像目录为 `recordings/<时间戳>/`。新录像直接保存为浏览器兼容的
`cam0.mp4`、`cam1.mp4`（按实际收帧率记录）及 `meta.json`。

## 第二台相机

接入第二台后编辑 `config.yaml`：

```yaml
camera:
  count: 2
  devices:
    - "DA6512948"
    - "第二台相机序列号"
```

两台相机均不支持 Action1 时继续使用 `sync_mode: software`；接好共用硬触发线后，
把触发源改为对应的 `Line0`。
