# Installation and troubleshooting

[简体中文](INSTALLATION.md)

For VocalPitchLab 1.4.0 on Windows x64. See the [1.4.0 installation guide](releases/INSTALLATION_1.4.0.en.md) for installer, volume, and update filenames.

## Install

1. Choose the single-file CPU installer if you do not have a compatible NVIDIA GPU. For NVIDIA, download the installer and all three volumes.
2. Keep the NVIDIA installer and volumes in one folder with their original names. Run the `.exe` for your edition and follow the wizard.
3. If a required Microsoft runtime is missing, the installer adds it offline. Windows may request administrator permission. This step is skipped if a sufficiently recent runtime is already installed.
4. If the runtime needs a restart, the wizard prompts after installation finishes. You can restart immediately or later. Start VocalPitchLab after restarting. There is no need to rerun the installer.

After installation, start VocalPitchLab from the Start menu or desktop shortcut, or run `VocalPitchLab.exe` in the installation folder.

A compatible NVIDIA GPU and driver can speed up analysis. The GPU runtime in this release requires a Windows NVIDIA driver version 570.65 or later that supports your GPU model. If GPU acceleration is unavailable, analysis runs on the CPU and takes considerably longer.

## Upgrade

Close VocalPitchLab and back up your library and analysis data in `%LOCALAPPDATA%\VocalPitchLab` before upgrading.

- **Upgrading from 1.3.0** — Run only the CPU or NVIDIA updater that matches your installed edition. It reuses the existing runtime and models. If prompted, select the folder containing `VocalPitchLab.exe`.
- **Upgrading from an older release or repairing an installation** — Run the full installer for the same edition in the original folder. If the updater reports missing or modified files, first check that you chose the right edition.
- **Switching editions** — Uninstall the current edition, then run the full installer for the new edition.

Updates and uninstalls preserve your library, settings, and analysis results. If installation is interrupted, run the full installer again to finish or repair the installation. The source archive is for development and is optional for regular installation.

## Troubleshooting

- **A volume is missing or a file is damaged.** Check that all files are from the same version and that the browser has not added a suffix such as `(1)` to a filename.
- **The runtime did not finish installing.** Grant administrator permission if Windows requests it. On a managed computer, contact your administrator. Runtime installation logs are in `%LOCALAPPDATA%\VocalPitchLab\installer-logs`. Avoid downloading individual DLLs from unfamiliar sites.
- **The original mix or isolated vocals play without sound.** Enable **Playback compatibility** in Settings. Fully close and reopen the app, then play an existing result. There is no need to run analysis again.
- **Analysis is slow or falls back to the CPU.** If you use an NVIDIA GPU, check that your driver supports it. For a cappella recordings, open the menu next to **Import songs** and choose **Quick** to skip separation. For songs with accompaniment, choose **Standard** to reduce interference from instruments.
- **Some vocals are missing after separation.** Use the **Harmony separation** control in the playback area to turn it off for the current song. Existing results are reused when available. The first switch may require analysis. The model can attenuate some group vocals and layered high notes.
- **Freeing disk space.** Open **Settings → Cache storage** to see how much space you can free. Confirm cleanup to remove unused cache files. Your original files, library, and previous analysis results are kept. If a task is using the cache, rescan when it finishes.
- **Where data is stored.** The song library and analysis data are stored in `%LOCALAPPDATA%\VocalPitchLab`. Uninstalling preserves this data and leaves the shared Microsoft runtime in place.
