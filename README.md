<a name="chinese"></a>

[简体中文](#chinese) · [English](#english)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/hero-dark.svg">
  <img src="docs/images/hero-light.svg" alt="VocalPitchLab — 开源人声音高分析工具" width="1200">
</picture>

<p align="center">
  导入歌曲、清唱录音或视频，查看人声音高，跟着旋律逐句练唱。支持 Windows x64，可离线使用。
</p>

<p align="center">
  <a href="docs/releases/RELEASE_NOTES_1.4.0.md"><img src="docs/images/badge-version.svg" alt="版本 1.4.0" height="28"></a>
  <a href="LICENSE"><img src="docs/images/badge-license.svg" alt="GPL-3.0-only" height="28"></a>
</p>

## 开始使用

| 你的情况 | 下载 |
| --- | --- |
| 首次安装 · 有兼容的 NVIDIA 显卡 · **全部下载（4 个文件）** | [1/4 安装程序](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup.exe) · [2/4 分卷 1](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup-1.bin) · [3/4 分卷 2](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup-2.bin) · [4/4 分卷 3](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup-3.bin) |
| 首次安装 · 没有兼容的 NVIDIA 显卡 | [CPU 单文件安装包](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-cpu-offline-setup.exe) |
| 已安装 1.3.0 NVIDIA 版 | [NVIDIA 更新包 · 1.3.0 → 1.4.0](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-update-from-1.3.0.exe) |
| 已安装 1.3.0 CPU 版 | [CPU 更新包 · 1.3.0 → 1.4.0](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-cpu-update-from-1.3.0.exe) |

首次安装 NVIDIA 版时，将安装程序和三个分卷放在同一个文件夹，再运行 `.exe`。从 1.3.0 升级只需下载对应版本的更新包，退出 VocalPitchLab 后运行。[安装与常见问题](docs/INSTALLATION.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/workspace-dark.webp">
  <img src="docs/images/workspace-light.webp" alt="VocalPitchLab 主界面，包含歌曲库、音高曲线、音符块和播放控制" width="1200">
</picture>

## 导入与分析

点击「导入歌曲」右侧的箭头选择分析模式，再选取文件。也可以把音频和 MP4、MOV、M4V 视频一起拖进窗口。

| 录音类型 | 模式 | 处理方式 |
| --- | --- | --- |
| 清唱录音 | 快速 | 直接分析原声，跳过分离 |
| 带伴奏的歌曲 | 标准 | 先从伴奏中分离人声 |
| 有和声的歌曲 | 精细 | 进一步分离主唱与和声 |

人声分离完成后，点击「预览」就能试听。音高曲线和音符块会在同一个窗口里陆续显示，播放不会中断。下图省略了部分等待时间。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/import-demo-dark.gif">
  <img src="docs/images/import-demo.gif" alt="选择标准模式，拖入《搁浅》的 MP4 片段，试听分离人声并查看音高曲线" width="1040">
</picture>

## 看旋律

向右拖动「时间」可以多看几句。选择「音域适配 → 全音域」，图表会按整首歌的最低音和最高音调整显示范围。手动调整时最多可显示七个八度。

想看清一句里的滑音、转音和颤音，向左拖动「时间」和「音域跨度」就能放大曲线。音符块标出主旋律的音高和时长。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/range-demo-dark.gif">
  <img src="docs/images/range-demo.gif" alt="拉长《小镇姑娘》的显示时间，切换到全音域，再放大其中一句的音高曲线" width="1040">
</picture>

## 对照练唱

播放时切换原曲与分离人声。在音高图上拖出一段，反复听同一句。按住左侧音名可听对应的钢琴音，松手结束试听。

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/pitch-demo-dark.gif">
  <img src="docs/images/pitch-demo.gif" alt="切换到《搁浅》的分离人声，拖选乐句循环，再按住左侧音名试听钢琴音" width="1040">
</picture>

## 导出音轨

选择「标准」或「精细」后，点击「仅导出音轨」导入文件。分离完成后，在任务中导出 WAV 文件。做完整分析时，也可以在音高和音符分析期间导出已分离的音轨。

## 管理曲库和任务

按歌名或歌手搜索，按导入时间、名称或时长排序。在「任务管理」中可以调整排队顺序、批量取消等待中的任务或重试失败的任务。打开「设置 → 缓存空间」可查看占用情况，清理不再使用的缓存。

## 文档与反馈

[安装与常见问题](docs/INSTALLATION.md) · [更新记录](docs/CHANGELOG.md) · [开发说明](docs/DEVELOPMENT.md) · [反馈问题](https://github.com/Atal1a/VocalPitchLab/issues)

项目代码采用 [GPL-3.0-only](LICENSE) 许可。第三方组件和模型适用各自的许可。[第三方说明](docs/THIRD_PARTY_NOTICES.md)

---

<a name="english"></a>

## English

[简体中文](#chinese) · [Release notes](docs/releases/RELEASE_NOTES_1.4.0.en.md)

Explore the vocal melody in a song, an a cappella recording, or a video. Listen and practice one phrase at a time. VocalPitchLab runs offline on Windows x64.

### Get started

| Your setup | Download |
| --- | --- |
| New installation with a compatible NVIDIA GPU · **download all 4 files** | [1/4 Installer](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup.exe) · [2/4 Part 1](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup-1.bin) · [3/4 Part 2](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup-2.bin) · [4/4 Part 3](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-setup-3.bin) |
| New installation without a compatible NVIDIA GPU | [Single-file CPU installer](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-cpu-offline-setup.exe) |
| Already using 1.3.0 NVIDIA | [NVIDIA update · 1.3.0 → 1.4.0](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-update-from-1.3.0.exe) |
| Already using 1.3.0 CPU | [CPU update · 1.3.0 → 1.4.0](https://github.com/Atal1a/VocalPitchLab/releases/download/v1.4.0/VocalPitchLab-1.4.0-windows-x64-cpu-update-from-1.3.0.exe) |

For a new NVIDIA installation, put all four files in one folder and run the `.exe`. To upgrade from 1.3.0, download only the update for your edition and close VocalPitchLab before running it. [Installation and troubleshooting](docs/INSTALLATION.en.md)

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/workspace-dark.en.webp">
  <img src="docs/images/workspace-light.en.webp" alt="VocalPitchLab workspace showing the song library, pitch curve, note blocks, and playback controls" width="1200">
</picture>

### Import and analyze

Choose a mode from the arrow next to **Import songs**, then select your files. You can also drag audio files and MP4, MOV, or M4V videos into the window together.

| Recording | Mode | What it does |
| --- | --- | --- |
| A cappella | Quick | Analyzes the original recording directly |
| Vocals with accompaniment | Standard | Separates vocals from the instrumental |
| Vocals with harmonies | Detailed | Also separates lead and backing vocals |

Once the vocals are ready, choose **Preview** to listen. The pitch curve and note blocks appear in the same window as analysis progresses, without interrupting playback. The demo skips part of the wait.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/import-demo-dark.en.gif">
  <img src="docs/images/import-demo.en.gif" alt="Selecting Standard, dragging in an MP4 clip of 搁浅, and previewing the vocals and pitch curve during analysis" width="1040">
</picture>

### Inspect a melody

Drag **Time** to the right to see more of the melody. Choose **Fit pitch → Full range** to fit the chart to the lowest and highest notes in the entire song. You can also set the pitch span manually to show up to seven octaves.

Drag **Time** and **Pitch span** to the left to zoom in on slides, runs, and vibrato within a phrase. The note blocks show the pitch and duration of each note in the melody.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/range-demo-dark.en.gif">
  <img src="docs/images/range-demo.en.gif" alt="Showing a longer section of 小镇姑娘, fitting the full pitch range, then zooming in on one phrase" width="1040">
</picture>

### Practice a phrase

Switch between the original mix and the isolated vocals during playback. Drag across the pitch chart to loop a phrase, then hold a note label on the left to hear its piano pitch.

<picture>
  <source media="(prefers-color-scheme: dark)" srcset="docs/images/pitch-demo-dark.en.gif">
  <img src="docs/images/pitch-demo.en.gif" alt="Switching to isolated vocals in 搁浅, dragging to loop a phrase, and holding a note label to hear its piano pitch" width="1040">
</picture>

### Export tracks

With **Standard** or **Detailed** selected, choose **Tracks only** to import a file. When separation finishes, export WAV files from the task. During a full analysis, you can also export separated tracks while pitch and note analysis continues.

### Manage your library and tasks

Search by song or artist and sort by date added, name, or duration. Open **Manage tasks** to reorder the queue, cancel several waiting tasks, or retry failed tasks. Open **Settings → Cache storage** to check disk usage and remove unused cache files.

### Docs and feedback

[Installation and troubleshooting](docs/INSTALLATION.en.md) · [Changelog](docs/CHANGELOG.en.md) · [Development](docs/DEVELOPMENT.en.md) · [Report an issue](https://github.com/Atal1a/VocalPitchLab/issues)

Project code is licensed under [GPL-3.0-only](LICENSE). Third-party components and models retain their own licenses. [Third-party notices](docs/THIRD_PARTY_NOTICES.md)

---

<p align="center">
  VocalPitchLab &nbsp; · &nbsp; <a href="https://github.com/Atal1a">Atalia</a>
</p>
