# VocalPitchLab 1.4.0

[简体中文](RELEASE_NOTES_1.4.0.md)

## Import and analysis

- Import MP4, MOV, and M4V videos alongside audio files. FFmpeg automatically selects one audio track if a video has several. If a video has no audio, the app explains the problem and continues with the next file.
- Use the menu next to **Import songs** to choose **Quick** for a cappella recordings, **Standard** to isolate vocals from accompaniment, or **Detailed** to separate lead and backing vocals. Changes apply only to new tasks.
- Check elapsed time and the estimated time remaining in the current stage. Choose **Preview** to listen to separated tracks and see the pitch curve as each becomes available.

## Pitch range and practice

- Improved detection of low and high notes. Choose **Fit pitch → Full range** to see the lowest and highest detected notes in the song. You can also adjust the pitch span manually up to seven octaves.
- When a new song finishes processing in the background, playback and looping continue on the current song.

## Library and task management

- Search by song or artist and sort by date added, name, or duration.
- Open **Manage tasks** to reorder the queue, cancel several waiting tasks, or retry all failed tasks at once.
- Open **Settings → Cache storage** to review disk usage by category and remove unused cache files. Your original files, library, and previous analysis results are kept.

## Performance and fixes

- Reduced interface delays when adjusting volume or checking large imports for duplicates. Optimized vocal separation on the CPU and reduced repeated audio reads and conversions during analysis.
- The app can restore a damaged library index from a backup. If saving fails, a banner appears at the top of the window. The app retries automatically, or you can choose **Retry save**.
- Fixed an issue where reimporting a recording could reuse damaged cached results. Track exports now protect original recordings from being overwritten.

## Installation and updates

For 1.3.0, download only the update that matches your CPU or NVIDIA edition and close the app before running it. Use the full installer for a new installation or an older release. See the [installation guide](INSTALLATION_1.4.0.en.md).

Thanks to [DengLiuXing](https://github.com/DengLiuXing) for contributing video import support in [PR #1](https://github.com/Atal1a/VocalPitchLab/pull/1).
