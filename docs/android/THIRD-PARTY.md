# Bundled components

Universal Video Downloader for Android is built from the downloader interface and engine in [ThechillBoy/Universal-Video-Downloader](https://github.com/ThechillBoy/Universal-Video-Downloader), using the paste-to-download changes in [pull request 1](https://github.com/ThechillBoy/Universal-Video-Downloader/pull/1).

## Android runtime

The native Python 3.12, QuickJS, FFmpeg and FFprobe packages are from the [youtubedl-android project](https://github.com/yausername/youtubedl-android). The build extracts the native executables and their runtime archives from Maven Central, without using the Java wrapper or its prepackaged downloader. See the [upstream GPL version 3 license](youtubedl-android-GPL-3.0.txt).

- [Android library 0.18.1](https://central.sonatype.com/artifact/io.github.junkfood02.youtubedl-android/library/0.18.1)
- [FFmpeg for Android 0.18.1](https://central.sonatype.com/artifact/io.github.junkfood02.youtubedl-android/ffmpeg/0.18.1)
- [Upstream Python build instructions](https://github.com/yausername/youtubedl-android/blob/master/BUILD_PYTHON.md)
- [Upstream FFmpeg build instructions](https://github.com/yausername/youtubedl-android/blob/master/BUILD_FFMPEG.md)
- [Termux source packages and build scripts](https://github.com/termux/termux-packages)
- [Python](https://github.com/python/cpython), [QuickJS](https://bellard.org/quickjs/), [FFmpeg](https://ffmpeg.org/download.html), [Mutagen](https://github.com/quodlibet/mutagen), [PyCryptodome](https://github.com/Legrandin/pycryptodome)

## Python packages

The original wheels and their license files are unpacked into `assets/packages.zip` in the APK.

- [yt-dlp 2026.12.12](https://github.com/yt-dlp/yt-dlp)
- [yt-dlp-ejs 0.9.0](https://github.com/yt-dlp/ejs)
- [certifi 2026.11.20](https://github.com/certifi/python-certifi)

Third-party components retain their respective copyright and license notices.
