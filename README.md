# V4C Movie Master

A Windows desktop app: drop in a movie file and it will

1. **Probe** the file with ffprobe and read the exact runtime.
2. **Look up metadata** (title, year, IMDb/TMDb IDs, overview, genres, cast, poster…) from
   **TMDb** (the source Plex's movie agent uses) or **OMDb** (IMDb data). It searches using the
   title and year it parses from the filename (`The.Matrix.1999.1080p.BluRay.x264.mkv` → *The Matrix*, 1999).
3. **Make two versions** (default: 1080p and 720p), following the [output rules](#output-rules):
   **.mp4, H.264, constant frame rate, AAC**. Video is encoded in two passes at a target bitrate, and
   source streams that already follow the rules are copied without re-encoding.
4. **Extract subtitles** and convert them to **.vtt**. Text tracks (SRT/ASS/mov_text) are converted
   directly. **Picture subtitles** (Blu-ray PGS / `.sup`, DVD VobSub / `.idx`+`.sub`) are converted
   with OCR. Files next to the movie (`Movie.en.srt`, `Movie.sup`, `Movie.idx`) are included too. Cue
   times line up with the first video frame.
5. **Upload** both videos and all `.vtt` files to a **bunny.net Storage Zone**.
6. **Build a JSON manifest** containing every CDN link, the title, the runtime and the metadata, and
   upload it to the **same folder**.

```
https://yourzone.b-cdn.net/movies/the-matrix-1999/
    the-matrix-1999-1080p.mp4
    the-matrix-1999-720p.mp4
    the-matrix-1999.eng.vtt
    the-matrix-1999.spa.forced.vtt
    movie.json
```

## Quick start (from source)

1. Install **Python 3.10+** from python.org (tick "Add python.exe to PATH").
2. Get **ffmpeg** for Windows (e.g. the "release essentials" build from gyan.dev) and either put
   `ffmpeg.exe` and `ffprobe.exe` in this folder, or add their `bin` folder to PATH.
3. *(For picture subtitles)* Install **Tesseract OCR** from
   [UB-Mannheim/tesseract](https://github.com/UB-Mannheim/tesseract/wiki). It's auto-detected in
   `C:\Program Files\Tesseract-OCR`. During setup, tick any extra languages you need under
   *Additional language data*.
4. Double-click **`run.bat`**. The first run creates a virtual environment and installs dependencies.

## Build a standalone .exe

Double-click **`build.bat`**. It produces `dist\V4CMovieMaster\V4CMovieMaster.exe`. If `ffmpeg.exe` and
`ffprobe.exe` are in the project folder, they are copied next to the exe automatically. The same
applies to a portable `tesseract\` folder. Copy the whole
`dist\V4CMovieMaster` folder anywhere you like.

You can also drag movie files onto the `.exe` icon to queue them.

## First-time setup (⚙ Settings)

| Tab | What to fill in |
|---|---|
| **General** | ffmpeg/ffprobe paths (blank = auto-detect), local output folder, auto-start, subtitle options |
| **Encoding presets** | Each preset defines **two** versions: label, max resolution, encoder (x264 or NVENC), video/audio bitrate, two-pass, and the **copy threshold**. The tab shows live size estimates. The active preset is chosen on the main window. |
| **Metadata** | Provider plus API key. TMDb: free at themoviedb.org → Settings → API (a v3 key or a v4 token both work). OMDb: free at omdbapi.com. |
| **Bunny.net** | Storage zone name, storage zone **password** (Storage Zone → *FTP & API Access*), primary region, and the **CDN hostname** of the Pull Zone linked to that storage zone (e.g. `yourzone.b-cdn.net`). Optionally set the base folder and naming templates. *Test connection* checks the credentials. |
| **JSON manifest** | The manifest template (see below). *Validate / preview* renders it with sample values. |

Settings are stored in `%APPDATA%\V4CMovieMaster\settings.json`, and the manifest template is stored in
`%APPDATA%\V4CMovieMaster\manifest_template.json`.

## Output rules

Every video file is **.mp4 + H.264 (8-bit 4:2:0, High profile, square pixels) at a constant frame rate +
AAC**. Before encoding, the app checks the source:

* **Copied** (no quality loss, takes seconds): an H.264 8-bit 4:2:0 video that is constant frame rate,
  progressive, not HDR, has square pixels, and fits the version's max resolution. An AAC audio track
  with no more channels than the version allows.
* **Re-encoded**: anything else, e.g. HEVC/VC-1/MPEG-2, 10-bit, variable frame rate, interlaced
  (deinterlaced with bwdif), HDR (tone-mapped to SDR), anamorphic DVD (scaled to square pixels),
  too large, DTS/AC3/TrueHD audio, or 5.1 when the version is set to stereo.
* **Copy threshold**: even when a stream could be copied, it only is if the projected average bitrate
  (video + audio) stays at or under the threshold. The planner tries, in order: copy both → copy video +
  encode audio → encode video + copy audio → encode both. The log explains every decision.
* Frame rate is detected from the real frame timestamps, not just the container header. A VFR
  source is converted to its dominant frame rate (e.g. a 24/30 fps mix becomes 30 fps CFR). A copied
  MKV stream's millisecond-rounded timestamps are snapped to an exact frame grid, so the MP4 is
  strictly CFR.

Default thresholds. The threshold is a bitrate, so it scales with runtime. Sizes are in GiB, which is
what Windows Explorer shows as "GB":

| Version | Encode target | ≈ size, 2 h movie | Copy threshold | ≈ size, 2 h movie |
|---|---|---|---|---|
| 1080p (1920×1080) | 3200k video + 192k AAC, two-pass | 2.84 GiB | 3800 kbps | 3.19 GiB (+12%) |
| 720p (1280×720) | 1600k video + 128k AAC, two-pass | 1.45 GiB | 1950 kbps | 1.63 GiB (+13%) |

## Picture subtitles (OCR)

Blu-ray **PGS** and DVD **VobSub** tracks are decoded from the file (MKV, M2TS, VOB, MP4, or standalone
`.sup` / `.idx`+`.sub` files) and converted to black-on-white images. Tesseract reads all of them in one
batch, which takes about 30–60 seconds for a typical movie. The OCR language comes from the track's
language tag. If that language's Tesseract data isn't installed, English is used and a warning is
logged. Subtitles positioned at the top of the screen keep that position in the VTT.

OCR isn't perfect. Expect about 99% character accuracy on Blu-ray subtitles and a little less on
low-resolution DVD subtitles, so spot-check the `.vtt` for important titles. DVB subtitles (TV
recordings) aren't supported.

## Using it

* Drop one or more files (or a folder) on the drop zone, or click it to browse.
* With **auto-start** on, processing begins right away and the queue runs one movie at a time.
* With auto-start off, you can first edit the **Search title / Year** cells if the filename guess is wrong,
  then press **Start**.
* If the metadata lookup fails, the job continues using the title from the filename, and a warning is logged.
* Double-click a finished row to open its output folder. Double-click the URL cell to open the manifest.
  **Copy manifest URL** copies the link.
* **Cancel current** stops ffmpeg or the upload immediately. **Retry failed** re-queues failed or cancelled jobs.

## The JSON manifest

The manifest is generated from an editable JSON template. Any string can contain `{{token}}` placeholders:

* `"{{subtitles}}"`: when the token is the **whole** string, it is replaced with the native value (a list,
  number or null).
* `"Watch {{title}} now"`: when the token is part of a longer string, the value is inserted as text.

The default template includes dummy fields (`"custom": {"category": "DUMMY_CATEGORY", …}`) to show
where your own parameters go. Tokens:

| Group | Tokens |
|---|---|
| Movie | `title original_title year slug imdb_id tmdb_id overview tagline genres cast director rating content_rating release_date poster_url backdrop_url source_filename` |
| Runtime | `runtime_seconds` (e.g. 8136.512), `runtime_minutes` (136), `runtime_hms` ("02:15:37") |
| Videos | `video_1_url video_1_label video_1_filename video_1_size video_1_width video_1_height video_1_bitrate_kbps` (same for `video_2_*`), `videos` (list) |
| Subtitles | `subtitles` (list of `{language,label,url,filename,default,forced}`), `subtitle_urls` |
| Locations | `manifest_url folder_url remote_folder` |
| Other | `generated_at` |

## Notes and limitations

* The default preset uses `libx264` on the CPU. The **NVENC** preset is much faster on an NVIDIA GPU,
  and uses `-multipass fullres` in place of a separate first pass.
* HDR tone mapping needs an ffmpeg build with the `zscale` filter. The gyan.dev and BtbN Windows builds
  have it.
* If a movie has several audio tracks, the app uses the track matching *Preferred audio language*
  (Settings → General), otherwise the file's default track.
* Local copies are kept in the output folder unless *Delete local encoded files after upload* is ticked.

## Project layout

```
app.py                      entry point
moviemaster/gui.py          main window, drop zone, queue, worker thread
moviemaster/settings_dialog.py
moviemaster/pipeline.py     probe → metadata → encode ×2 → subtitles → upload → manifest
moviemaster/encoding.py     output rules: source analysis, copy-vs-encode planning, ffmpeg commands
moviemaster/bitmap_subs.py  PGS / VobSub decoding + Tesseract OCR → VTT
moviemaster/ffmpeg_tools.py ffmpeg/ffprobe wrappers (progress, cancel, subtitles)
moviemaster/metadata.py     filename parsing, TMDb, OMDb
moviemaster/bunny.py        bunny.net storage uploads + public URLs
moviemaster/manifest.py     JSON template rendering
moviemaster/config.py       defaults, presets, settings persistence
```
