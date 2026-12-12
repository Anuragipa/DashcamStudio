# Dashcam Studio 1.3 preview for VUEROID dashcams

**Supported brand: VUEROID only.** GPS and speed were verified with VUEROID S1-4K front and rear recordings, tested individually in v1.2. Paired playback still needs testing on real footage. Other VUEROID models and firmware versions are unverified.

Play VUEROID footage, follow your route and speed offline, and export MP4 clips.

## Version 1.3 preview

Version 1.3 is in development. The Windows download below is the stable v1.2 release. To test the preview, follow the source build instructions below.

- Choose **Scan SD / folder** to index MP4 files recursively. Double-click a recording or use Previous and Next. Auto-next advances in filename order with a brief loading pause.
- Matching names like `20260101_120000_INF_F_N.mp4` and `20260101_120000_INF_R_N.mp4` open together. Ambiguous duplicates stay separate. The upper video controls audio, GPS, trimming and the timeline. The lower video follows its time and rate, correcting drift above 180 ms. Both files must start together. Open footage loads a single file.
- Scroll over either video to zoom up to 8×, drag to pan and double-click to reset. Snapshot saves a full decoded frame as PNG, independent of zoom.
- Click the speed graph to seek. Enable Street map to follow the current GPS point and scroll over the map to zoom. This requests map tiles from OpenStreetMap, revealing the viewed area and IP address. Tiles may be cached locally. The option persists across the queue. Disable it to restore the offline route.
- Dual 4K playback depends on available decoding resources. The build is unsigned.

## Stable Windows download (v1.2)

[Download Dashcam Studio 1.2 for VUEROID (Windows ZIP)](https://github.com/Anuragipa/DashcamStudio/releases/download/v1.2/DashcamStudio-v1.2-Windows-portable.zip). GitHub’s automatic source archives contain the development files only.

Extract the portable ZIP, then double-click **DashcamStudio.exe** on Windows 10/11, 64-bit. No Python installation or separate FFmpeg installation is needed. The first start extracts bundled components into the Windows temporary folder and can take a few seconds. This build is unsigned.

## Use

1. Choose **Open footage**, or drag a video onto the window. The app displays **Loading…** while preparing GPS, then shows the starting GPS/speed and begins playback from the beginning. Video codec diagnostics run separately and do not delay the GPS display. Play/pause, seek, change playback rate, and adjust volume below the picture. You can also drag an MP4 onto the EXE in Explorer.
2. **Inspect metadata** shows codec, resolution, duration, stream descriptions and supported telemetry status. Save the report if troubleshooting.
3. Where supported GPS exists, the offline route map and speed follow playback. Missing or stale GPS displays a dash rather than a fabricated value. Samples older than two seconds are unavailable. The map has geographic orientation but no street tiles. **Open current location in Google Maps** opens Google Maps in your browser at the current playback coordinate and shares that coordinate with Google; internet is needed for Google Maps and optional street tiles. It opens a location pin for that moment; it does not continuously update the external browser while video plays.
4. **Mark In** and **Mark Out** set trim boundaries; you can type exact seconds. Choose **Accurate trim** and **Export MP4** for cuts at video frame precision. This re-encodes to H.264/AAC while retaining frame dimensions. It takes time with 4K footage. **Fast trim** preserves the original codecs but its actual boundaries can differ from your marks because of keyframes.
5. Export selects the first video stream and optional first audio stream. Original footage remains untouched. Proprietary telemetry/subtitle streams are not retained in the exported MP4. For accurate exports with loaded GPS, a timed CSV is written alongside the MP4 unless a CSV with that name already exists. No synchronized CSV is generated for fast exports because the actual start can shift. Keep the app open until background work finishes.

## GPS support and verified sample

Version 1.2 was checked with separate front (4K/60 fps) and rear (1440p/30 fps) VUEROID S1 recordings. The front parser accepts flag `0x40`. Each recording yielded 1,191 valid GPS samples synchronized using MP4 timestamps. Support for other firmware and record layouts requires verification. Open one camera file at a time.

If the S1 layout is not recognized, the app scans for embedded, checksum-valid GP/GN NMEA RMC sentences and accepts only valid GPS fixes. Unused MP4 padding is excluded from the search to avoid reading old recording remnants. NMEA time is measured relative to the first valid sentence; this does not establish the sentence's exact offset within the video. The **GPS alignment** control shifts telemetry relative to the video (positive values delay the track). Leave it at zero for the verified S1 timed track. Verify alignment for NMEA or imported CSV. Video overlays are not converted to GPS using OCR. If only unsupported proprietary metadata or burned-in text is present, playback and trimming still work and the app clearly reports unavailable telemetry.

You can import a CSV with these columns:

```csv
seconds,latitude,longitude,speed_kmh
0,25.200000,55.300000,30
1,25.200100,55.300150,31
2,25.200200,55.300300,
```

Times are seconds relative to the video start, strictly increasing and nonnegative. Coordinates are decimal degrees; speed is optional and measured in km/h. Blank speed stays unknown. An imported CSV replaces automatic telemetry for the opened video. Reopening a video resets telemetry; import its CSV again. The values above are illustrative, not your recording's data.

## Run or rebuild the source

Install Python 3.13 for Windows 64-bit. In the `source` folder:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe viewer.py
```

Run `source/build.ps1` in PowerShell to install dependencies in a local virtual environment, run telemetry tests, and build `source/dist/DashcamStudio.exe`. To launch with a video, append its quoted path. The supplied EXE was built using Python 3.13.5, PySide6 6.10.2, PyInstaller 6.22.0 and imageio-ffmpeg 0.6.0.

## Verification and known limits

Telemetry unit tests cover CSV validation, missing speed, offsets, stale samples, trimmed CSV timestamps, NMEA checksums, sentences crossing a read-buffer boundary, S1 record/sample timing validation and exclusion of unused padding. A generated 1080p H.264/AAC clip exercised playback, route/speed synchronization, accurate export, fast export and output decoding. The precise export was two seconds; fast mode produced 2.77 seconds for the same requested interval, demonstrating its keyframe limitation. A generated 3840×2160 HEVC clip delivered 45 decoded video frames and passed accurate H.264 export and output decoding at 4K dimensions. The supplied real rear-camera clip passed full audio/video decoding, Qt frame delivery, GPS/speed synchronization and a two-second accurate trim. Rendering was checked with the offscreen Qt backend; actual speaker output and visible video presentation were not manually checked. Other firmware and record layouts still require verification.

Exports process the primary file only. The app does not restore license plates or interpolate GPS. Its VUEROID reader supports the sample-verified TXET layout only. No video is uploaded by the app. Unsupported media yields a playback error in the bottom status bar; try an H.264 MP4 conversion if needed. The bundled encoder can export many formats even when local playback fails, but trim duration currently requires a successfully loaded video.

## Third-party components

Python, PySide6/Qt, Shiboken, PyInstaller and imageio-ffmpeg are bundled. FFmpeg 7.1 essentials by Gyan is included under GPLv3-or-later and includes x264/x265. Qt/PySide6 have LGPL/GPL/commercial licensing options; this build uses their open-source distributions. Dependency license files are in `licenses`. Application source is supplied under GPLv3-or-later; see `source/LICENSE.md`. Review the upstream component licenses before redistributing a modified binary.

- VUEROID documentation: https://vueroid.com/wp-content/uploads/2025/02/VUEROID_S1-4K-Infinite_MANUAL_V1.1.pdf
- Qt/PySide source and licenses: https://download.qt.io/official_releases/QtForPython/pyside6/ and https://www.qt.io/licensing/open-source-lgpl-obligations
- FFmpeg source: https://ffmpeg.org/releases/ffmpeg-7.1.tar.xz and Windows build source information: https://www.gyan.dev/ffmpeg/builds/
- Binary wrapper: https://github.com/imageio/imageio-ffmpeg/tree/v0.6.0
- Google Maps URL format: https://developers.google.com/maps/documentation/urls/get-started
- PyInstaller source/license: https://github.com/pyinstaller/pyinstaller/tree/v6.22.0

