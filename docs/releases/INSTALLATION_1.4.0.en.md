# Install VocalPitchLab 1.4.0

[简体中文](INSTALLATION_1.4.0.md)

For Windows x64. Installation and analysis work offline.

## First install or repair

| Edition | Required files |
| --- | --- |
| CPU | `VocalPitchLab-1.4.0-windows-x64-cpu-offline-setup.exe` |
| NVIDIA | `VocalPitchLab-1.4.0-windows-x64-setup.exe` and its three volumes ending in `-1.bin`, `-2.bin` and `-3.bin` |

Choose CPU if you do not have a compatible NVIDIA GPU. The NVIDIA edition includes CUDA 12.8 and requires a Windows NVIDIA driver that supports your GPU, version 570.65 or later.

Keep the NVIDIA installer and all three volumes together with their original filenames. Run the installer for your edition. If prompted, restart Windows before launching VocalPitchLab.

## Update from 1.3.0

Close VocalPitchLab. Run the one updater that matches your installed edition.

| Installed edition | Updater |
| --- | --- |
| CPU | `VocalPitchLab-1.4.0-windows-x64-cpu-update-from-1.3.0.exe` |
| NVIDIA | `VocalPitchLab-1.4.0-windows-x64-update-from-1.3.0.exe` |

If prompted for the install folder, choose the folder containing `VocalPitchLab.exe`. The updater reuses the runtime and models and keeps your library, settings and analysis results.

For older releases or missing files, run the full installer for the same edition in the existing folder. To switch editions, uninstall the current edition first. Your data stays in `%LOCALAPPDATA%\VocalPitchLab`.
