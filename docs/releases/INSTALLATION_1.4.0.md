# 安装 VocalPitchLab 1.4.0

[English](INSTALLATION_1.4.0.en.md)

适用于 Windows x64。安装和分析都可以离线完成。

## 首次安装或修复

| 版本 | 需要的文件 |
| --- | --- |
| CPU | `VocalPitchLab-1.4.0-windows-x64-cpu-offline-setup.exe` |
| NVIDIA | `VocalPitchLab-1.4.0-windows-x64-setup.exe` 和同名的 `-1.bin`、`-2.bin`、`-3.bin` 三个分卷 |

没有兼容的 NVIDIA 显卡时请选择 CPU 版。NVIDIA 版使用 CUDA 12.8，需要支持显卡型号的 Windows NVIDIA 驱动，版本至少为 570.65。

将 NVIDIA 安装程序和三个分卷放在同一文件夹，保留原文件名。运行所选版本的安装程序。若向导提示重启，请先重启再打开软件。

## 从 1.3.0 升级

退出 VocalPitchLab，按已安装的版本选择一个更新包。

| 已安装的版本 | 更新程序 |
| --- | --- |
| CPU | `VocalPitchLab-1.4.0-windows-x64-cpu-update-from-1.3.0.exe` |
| NVIDIA | `VocalPitchLab-1.4.0-windows-x64-update-from-1.3.0.exe` |

如果向导没有找到原安装目录，请手动选择包含 `VocalPitchLab.exe` 的文件夹。更新会复用运行库和模型，保留歌曲库、设置与分析结果。

其他版本升级或修复缺失的安装文件时，请使用相同版本类型的完整安装包并选择原目录。切换 CPU 与 NVIDIA 版时，请先卸载现有版本。卸载会保留 `%LOCALAPPDATA%\VocalPitchLab` 中的用户数据。
