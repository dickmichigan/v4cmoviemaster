# V4C Movie Master

A Windows desktop app: drop in a movie file and it will

1. **Probe** the file with ffprobe and read the exact runtime.
2. **Look up metadata** (title, year, IMDb/TMDb IDs, overview, genres, cast, poster…) from
   **TMDb** (the source Plex's movie agent uses) or **OMDb** (IMDb data). It searches using the
   title and year it parses from the filename (`The.Matrix.1999.1080p.BluRay.x264.mkv` → *The Matrix*, 1999).
3. **Encode two versions** with ffmpeg using the selected, editable preset (default: H.264 1080p + 720p MP4).
4. **Extract subtitles** (embedded SRT/ASS/mov_text tracks, plus `Movie.en.srt`-style files next to the
   movie) and convert them to **.vtt**. Cue times line up with the first video frame.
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
3. Double-click **`run.bat`**. The first run creates a virtual environment and installs dependencies.

## Build a standalone .exe

Double-click **`build.bat`**. It produces `dist\V4CMovieMaster\V4CMovieMaster.exe`. If `ffmpeg.exe` and
`ffprobe.exe` are in the project folder, they are copied next to the exe automatically. Copy the whole
`dist\V4CMovieMaster` folder anywhere you like.

You can also drag movie files onto the `.exe` icon to queue them.

## First-time setup (⚙ Settings)

| Tab | What to fill in |
|---|---|
| **General** | ffmpeg/ffprobe paths (blank = auto-detect), local output folder, auto-start, subtitle options |
| **Encoding presets** | Each preset defines **two** versions: a label, a file suffix, a container extension and the ffmpeg arguments. Add, duplicate or rename presets here. The active preset is chosen on the main window. |
| **Metadata** | Provider plus API key. TMDb: free at themoviedb.org → Settings → API (a v3 key or a v4 token both work). OMDb: free at omdbapi.com. |
| **Bunny.net** | Storage zone name, storage zone **password** (Storage Zone → *FTP & API Access*), primary region, and the **CDN hostname** of the Pull Zone linked to that storage zone (e.g. `yourzone.b-cdn.net`). Optionally set the base folder and naming templates. *Test connection* checks the credentials. |
| **JSON manifest** | The manifest template (see below). *Validate / preview* renders it with sample values. |

Settings are stored in `%APPDATA%\V4CMovieMaster\settings.json`, and the manifest template is stored in
`%APPDATA%\V4CMovieMaster\manifest_template.json`.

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
| Videos | `video_1_url video_1_label video_1_filename video_1_size video_1_width video_1_height` (same for `video_2_*`), `videos` (list) |
| Subtitles | `subtitles` (list of `{language,label,url,filename,default,forced}`), `subtitle_urls` |
| Locations | `manifest_url folder_url remote_folder` |
| Other | `generated_at` |

## Notes and limitations

* **Image-based subtitles** (Blu-ray PGS, DVD VobSub) can't be converted to VTT without OCR. They are
  skipped, and the log says so.
* The default presets use `libx264` on the CPU. The **NVENC** preset is much faster on an NVIDIA GPU.
* Filter expressions that contain commas must be quoted in the args box, e.g. `-vf "scale=-2:'min(720,ih)'"`.
* Local copies are kept in the output folder unless *Delete local encoded files after upload* is ticked.

## Project layout

```
app.py                      entry point
moviemaster/gui.py          main window, drop zone, queue, worker thread
moviemaster/settings_dialog.py
moviemaster/pipeline.py     probe → metadata → encode ×2 → subtitles → upload → manifest
moviemaster/ffmpeg_tools.py ffmpeg/ffprobe wrappers (progress, cancel, subtitles)
moviemaster/metadata.py     filename parsing, TMDb, OMDb
moviemaster/bunny.py        bunny.net storage uploads + public URLs
moviemaster/manifest.py     JSON template rendering
moviemaster/config.py       defaults, presets, settings persistence
```
