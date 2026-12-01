# V4C Movie Master

A Windows desktop app that works in two halves.

**Encode** (drop movies in, review, start the queue). For each movie it will

1. **Probe** the file with ffprobe and read the exact runtime.
2. **Look up metadata** (title, year, IMDb ID, overview, genres, cast, poster…) from
   **OMDb** (IMDb data). It searches using the
   title and year it parses from the filename (`The.Matrix.1999.1080p.BluRay.x264.mkv` → *The Matrix*, 1999).
3. **Make two versions** (default: 1080p and 720p), following the [output rules](#output-rules):
   **.mp4, H.264, constant frame rate, AAC**. Every movie is fully re-encoded (video in two passes
   at a target bitrate), so results are consistent.
4. **Extract subtitles** and convert them to **.vtt**. Text tracks (SRT/ASS/mov_text) are converted
   directly. **Picture subtitles** (Blu-ray PGS / `.sup`, DVD VobSub / `.idx`+`.sub`) are converted
   with OCR. Files next to the movie (`Movie.en.srt`, `Movie.sup`, `Movie.idx`) are included too. Cue
   times line up with the first video frame.
5. **Save a package**: one folder per movie holding the videos, the `.vtt` files and a
   `package.json` with all of the movie's metadata.

**Library** (upload when you're ready). Select encoded packages and upload them:

6. **Upload** both videos and all `.vtt` files to a **bunny.net Storage Zone**.
7. **Build a JSON manifest** containing every CDN link, the title, the runtime and the metadata, and
   upload it to the **same folder**. The Library also lists what's already on the server.

```
https://yourzone.b-cdn.net/movies/uncle-buck-1989/
    Uncle Buck 1989_1080p.mp4
    Uncle Buck 1989_720p.mp4
    Uncle Buck 1989_eng.vtt
    Uncle Buck 1989.json
```

## Download (easiest)

Each push to GitHub runs the **Build Windows app** workflow (*Actions* tab), which produces
`V4CMovieMaster-<version>-win64.zip`. Open the run and download it from *Artifacts*. Pushing a tag
such as `v1.0.0` also attaches the zip to a GitHub release. Unzip it anywhere and run
`V4CMovieMaster.exe`.

**ffmpeg and ffprobe are bundled** in `ffmpeg\bin` inside the app folder. Tesseract (only needed for
picture subtitles) installs with one click from the top bar's **Install OCR** button.

## Testing the latest version (auto-updating folder)

1. Download **`tools/Setup V4C Movie Master.bat`** and double-click it, once. It installs Git and
   Python with winget if they're missing, then clones this repo into a **V4C Movie Master** folder
   on your Desktop and starts the app.
2. From then on, double-click **`Update and Run.bat`** in that folder. It runs `git pull`, updates the
   Python dependencies if needed, and starts the newest version.

Your settings, the downloaded ffmpeg and your encoded movies live outside this folder, so updating
never touches them.

## Quick start (from source)

1. Install **Python 3.10+** from python.org (tick "Add python.exe to PATH").
2. Double-click **`run.bat`**. The first run creates a virtual environment and installs dependencies.
3. If ffmpeg isn't found, the app offers to **download it for you** (about 90 MB, installed to
   `%LOCALAPPDATA%\V4CMovieMaster\ffmpeg`). You can also do this any time from *Settings → General →
   Download / update ffmpeg*.
4. *(For picture subtitles)* Click **Install OCR** in the top bar, or *Settings → General → Install /
   update Tesseract*. The app downloads the UB-Mannheim build of **Tesseract OCR** and *unpacks* it
   (the installer is never run, so there's no setup wizard and no admin prompt) into
   `%LOCALAPPDATA%\V4CMovieMaster\tesseract`, using your 7-Zip or a private copy fetched from 7-Zip's
   official MSI. An existing
   install in `C:\Program Files\Tesseract-OCR` is also detected.

## Build the .exe yourself

Double-click **`build.bat`**. It needs internet access to fetch ffmpeg, and it produces:

* `dist\V4CMovieMaster\V4CMovieMaster.exe`, with ffmpeg + ffprobe bundled in `dist\V4CMovieMaster\ffmpeg\bin`
* `dist\V4CMovieMaster-<version>-win64.zip`, the whole folder, ready to copy or share

ffmpeg comes from [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds): the newest stable
release branch, GPL "shared" variant, so ffmpeg and ffprobe share their DLLs (~200 MB instead of
~350 MB). Options:

* Put your own `ffmpeg.exe` and `ffprobe.exe` in the project folder to bundle those instead.
* `build.bat --no-ffmpeg` skips bundling; the app then offers the download on first run.
* A portable `tesseract\` folder in the project folder is bundled too.

ffmpeg is looked up in this order: the copy downloaded from inside the app → `ffmpeg\bin` next to the
exe → next to the exe → `bin\` → PATH. A custom path in Settings overrides all of them.

You can also drag movie files onto the `.exe` icon to queue them.

## Saved logins (presets)

On the **Bunny.net**, **OMDb** and **OpenSubtitles** tabs in Settings, the *Saved logins* bar stores the fields as named
preset files: storage zone, password, region, CDN hostname and folder, the OMDb API key, or the OpenSubtitles key and login. Pick a preset to fill the fields in. Use *Save as…* to store the current fields, *Delete* to
remove one, *Import…* to add a preset file (e.g. copied from another PC), and *Open folder* to see the
files. They're stored in `%APPDATA%\V4CMovieMaster\profiles\bunny\` and `…\profiles\metadata\` as plain
JSON, passwords and keys included, so keep them private.

## First-time setup (⚙ Settings)

| Tab | What to fill in |
|---|---|
| **General** | ffmpeg/ffprobe paths (blank = auto-detect), local output folder, auto-start, subtitle options |
| **Encoding presets** | Each preset defines **two** versions: label, max resolution, encoder (x264 or NVENC), video/audio bitrate and two-pass. The tab shows live size estimates. New movies use the preset you last picked in a movie's preview. |
| **OMDb** | OMDb API key (free at omdbapi.com). Without one, the title and year come from the file name. |
| **OpenSubtitles** | API key (opensubtitles.com → profile → API consumers), plus your username and password (optional, but without a login the daily download allowance is tiny). *Download automatically* fetches the best match when a movie has no subtitles at all, in the languages listed (default `eng`). |
| **Bunny.net** | Storage zone name, storage zone **password** (Storage Zone → *FTP & API Access*), primary region, and the **CDN hostname** of the Pull Zone linked to that storage zone (e.g. `yourzone.b-cdn.net`). Optionally set the base folder. Each field has a hint with an example underneath it. *Test connection* checks the credentials. |

Settings are stored in `%APPDATA%\V4CMovieMaster\settings.json`, and the manifest template is stored in
`%APPDATA%\V4CMovieMaster\manifest_template.json`.

## Output rules

Every video file is **.mp4 + H.264 (8-bit 4:2:0, High profile, square pixels) at a constant frame rate +
AAC**. Video and audio are **always re-encoded**, even when the source is already H.264/AAC. x264 always uses the **slower** preset (as in HandBrake), and every MP4 is **web optimized**
(`+faststart`: the index sits at the front, so playback starts before the whole file has downloaded).
Neither is a setting. While
encoding, the app also handles these cases:

* **Variable frame rate**: detected from the real frame timestamps, not just the container header, and
  converted to the dominant frame rate (e.g. a 24/30 fps mix becomes 30 fps CFR).
* **Interlaced** sources are deinterlaced (bwdif). **HDR** is tone-mapped to SDR. **Anamorphic DVD**
  video is scaled to square pixels.
* **Audio**: DTS/AC3/TrueHD/etc. become AAC. Channels follow the movie's *Audio channels* setting
  (never upmixed), with optional DRC and volume boost.

Default targets. Sizes are in GiB, which is what Windows Explorer shows as "GB":

| Version | Target | ≈ size, 2 h movie |
|---|---|---|
| 1080p (1920×1080) | 3200k video + 192k AAC, two-pass | 2.84 GiB |
| 720p (1280×720) | 1600k video + 128k AAC, two-pass | 1.45 GiB |

## Picture subtitles (OCR)

Blu-ray **PGS** and DVD **VobSub** tracks are decoded from the file (MKV, M2TS, VOB, MP4, or standalone
`.sup` / `.idx`+`.sub` files) and converted to black-on-white images. Tesseract reads all of them in one
batch, which takes about 30–60 seconds for a typical movie. The OCR language comes from the track's
language tag. A language that isn't installed yet is **downloaded automatically** (about 1-4 MB, from
the official tessdata_fast set) when a track needs it. You can also add languages up front with
*Settings → General → Add OCR languages…*. The top bar's **Subtitle OCR** indicator is green when
Tesseract is ready and orange when it's missing. Text subtitles (SRT/ASS) never need it. Subtitles positioned at the top of the screen keep that position in the VTT.

OCR isn't perfect. Expect about 99% character accuracy on Blu-ray subtitles and a little less on
low-resolution DVD subtitles, so spot-check the `.vtt` for important titles. DVB subtitles (TV
recordings) aren't supported.

## Using it

Switch between the two pages with **Encode** and **Library** in the top bar. The status pills next to them (ffmpeg, Subtitle OCR, Bunny.net, OMDb, OpenSubtitles) open the matching Settings tab when clicked. The Library button shows
how many encoded movies are waiting to be uploaded.

### Encode

The **queue** is on the left and the **preview** of the selected movie is on the right.

* **Add movies** by dropping files or whole folders **anywhere on the window**, or with *Add files…*.
  Each file is analyzed in the background: streams, real frame timing, audio bitrate, subtitles and
  the metadata match.
* **Preview** (right side). Select a queued movie to see, before anything runs:
  * the source, and what each output version will be (resolution, bitrate, frame rate, deinterlace,
    HDR→SDR, projected size), as colour-coded tags
  * the audio track picked, downmix, DRC and volume
  * every subtitle track and how it becomes VTT (direct or OCR)
  * **warnings**, e.g. variable frame rate, the source being smaller than the target, both versions
    coming out the same size, an OCR language not installed, or a metadata match failing
    (click the *warning* pill on a queue card to jump to these; they pulse briefly)
* **Subtitles from OpenSubtitles.** A movie with no subtitles inside it or next to it gets the best match
  downloaded automatically (exact file-hash matches first, then complete human-made subtitles, then the
  most downloaded). *＋ Add subtitle stream → Download from OpenSubtitles…* shows a shortlist for any
  language to pick from. Regional codes count as their base language, so British (`en-GB`), Canadian
  (`en-CA`) and American English subtitles are all English (`eng`). Downloads are kept in
  `%APPDATA%\V4CMovieMaster\downloaded_subtitles\` and reused, so they don't use up your daily allowance twice.
* **Tab badges.** While a queue is encoding or uploading, a circle next to the *Encode* / *Library* tab
  shows how many files are left and fills up with the overall progress, with a throbber around it. When
  the queue finishes it turns into a green ✔ (plus a red ! to its left if anything failed). They clear
  when you open that tab, or after a few seconds if you're already on it.
* **Video and subtitle streams** (per movie). The preview lists every output stream as its own card,
  one under another:
  * **Video streams** start as the preset's versions (e.g. 1080p and 720p). Remove one with **×**, or
    use the dashed **＋ Add video stream** card to bring back a preset version or add a new
    2160p…360p stream.
  * **Subtitle streams** start as every usable track (embedded, or files next to the movie). Remove
    one with **×**, or use **＋ Add subtitle stream** to add an unused track or any `.srt/.ass/.vtt/.sup/.idx`
    file.
  * The dashed add card is always there, even after every stream is removed.
  * **Click a pill to edit that setting for that stream only**. On video streams that's resolution,
    video bitrate, encoder/preset/two-pass, AAC bitrate, channels, DRC and volume. On subtitle streams
    it's language, forced, and main track. Edited pills get a **thicker outline**. The editor's *Reset
    to default* removes the edit, and choosing the default value again does the same. The **↺**
    button on a stream card resets every setting on that stream to the current defaults. The channel
    pill shows the layout you picked, plus the real result when the source has fewer channels, e.g.
    *5.1 → stereo* (audio is never upmixed).
    *Reset streams* restores the preset's streams and all tracks.
  * The **main** subtitle track is listed first (`subtitle_1`) and marked default in the manifest.
* **Defaults for every stream** (the fixed zone below the preview). Set the preset, each preset
  version's video bitrate, audio channels (default **Source (up to 5.1)**: stereo stays stereo, 5.1
  stays 5.1, 7.1 becomes 5.1), **volume boost** and **DRC** (on by default, ratio **6:1**). AAC
  bitrates are picked from common values (64–320 kbps for mono/stereo; 5.1 automatically gets
  double). These apply to every stream except where a stream has its own edit (thick outline).
  **Apply to all queued** applies them to this movie and every waiting movie, and replaces any
  per-stream edits of the settings it controls (preset bitrates, channels, volume, DRC). Other stream
  edits, such as resolution or encoder, and added or removed streams are kept. **↺ Reset to preset** puts the
  defaults back to the master preset from *Settings → Encoding presets*. If the
  title match is wrong, fix *Search title / Year* and press *Look up*.
* **Start queue** encodes every *Ready* movie one after another. Files dropped while it runs are picked
  up too. **Stop** cancels the current job and halts the queue. **Retry failed** puts failed or
  cancelled jobs back to *Ready*.
* The **Log** tab shows the full log for the selected movie. Double-click a finished movie to open its
  output folder.
* Finished movies go to the **Library**. Nothing is uploaded at this stage.

### Library

* **Encoded on this PC** (left) lists every package in the output folder: title, runtime, each
  version's size and the subtitle count, plus a status: *Ready to upload*, *Uploaded \<date\>*,
  *Gone from server* (uploaded once, but the folder has since disappeared from the server),
  *On server (not from here)*, or *Files missing*.
* **Upload selected** or **Upload all new** sends packages to Bunny.net one after another, with
  progress on each row. **Stop** cancels. When a folder already exists on the server, you're asked
  before it's overwritten.
* **Server folder**: above the server list you always see the storage zone and folder in use,
  e.g. `v4cup : /store/movies/_m4c/movienight files/fanksgivin innit`. **Browse…** opens a folder
  browser for the storage zone. Double-click to go into folders, *Up* to go back, or type a path and
  press *Go*. Each subfolder is scanned and tagged *Movie* (videos and a JSON manifest),
  *Videos, no manifest*, *N folders* or *Empty*. **Use this folder** makes it the library folder:
  movies are listed from it and uploaded into it. A folder that doesn't exist yet is created by the
  first upload. If you've saved several Bunny.net logins, a drop-down next to *Browse…* switches
  between them.
* **On the server** (right) lists the movie folders in that folder: title (from its manifest),
  file and video/subtitle counts, size, and last change. The server is checked **only** when you
  press **Refresh** and after each package finishes uploading. *Copy manifest URL* / *Open manifest*
  act on the selected movie. The copy icon on each movie card copies its JSON link in one click. **Remove from server…** deletes the selected movie folders (every file in
  them) from the storage zone after a confirmation. The packages on this PC are kept and go back to
  *Ready to upload*.
* *Show files* opens a package's folder. *Delete…* removes packages from this PC only, never from
  the server. *Rescan* re-reads the output folder.

### Movie folders (packages)

Everything about a movie lives in its folder in the output directory:

```
<output folder>/the-matrix-1999/
    package.json                  ← title, year, IMDb ID, overview, genres, cast, poster,
                                    runtime, source file, preset + adjustments, each video's size /
                                    resolution / bitrate, subtitle list, and upload status + URLs
    The Matrix 1999_1080p.mp4
    The Matrix 1999_720p.mp4
    The Matrix 1999_eng.vtt
    The Matrix 1999.json          ← the manifest, written when the movie is uploaded
```

`package.json` is written only after an encode finishes successfully, so a cancelled or failed encode
never shows up as ready to upload. Re-encoding the same movie replaces its package.

### DRC and volume

DRC is a compressor: above −24 dBFS, every *N* dB of input becomes 1 dB of output, and part of the
reduction is won back as make-up gain. Quiet dialogue comes up and loud effects come down, which suits
TV speakers and late-night viewing. A volume boost is applied after DRC, and a limiter at −0.3 dBFS
prevents clipping.

## The JSON manifest

The default template produces this layout (two video sources and one subtitle track):

```json
{
  "title": "Uncle Buck (1989)",
  "duration": 5980,
  "sources": [
    { "url": "https://…/Uncle%20Buck%201989_1080p.mp4", "contentType": "video/mp4", "quality": 1080 },
    { "url": "https://…/Uncle%20Buck%201989_720p.mp4",  "contentType": "video/mp4", "quality": 720 }
  ],
  "textTracks": [
    { "url": "https://…/Uncle%20Buck%201989_eng.vtt", "contentType": "text/vtt", "name": "English", "default": true }
  ]
}
```

It's saved as `<title> <year>.json` next to the videos, with the same base name as the video and subtitle files. The layout comes from a
template file, `%APPDATA%\V4CMovieMaster\manifest_template.json`. It isn't in Settings: edit it with any
text editor if the layout ever needs to change, and delete it to get the default back. Any string can
contain `{{token}}` placeholders:

* `"{{duration}}"`: when the token is the **whole** string, it is replaced with the native value
  (number, list, true/false, null).
* `"Watch {{title}} now"`: when the token is part of a longer string, the value is inserted as text.
* **Extra streams**: a list entry whose `video_N_…` / `subtitle_N_…` tokens don't exist for a movie is
  left out. So you can add a third `sources` entry (`video_3_url`) or a second `textTracks` entry
  (`subtitle_2_url`) to the template, and they only appear for movies that have them. A movie without
  subtitles gets `"textTracks": []`.
* `subtitle_1` is the **main** track: full (not forced or SDH) subtitles in your preferred language
  (Settings → General → *Preferred audio language*, English if empty). Every extracted `.vtt` is still
  uploaded, so you can reference the others later.
* To list *every* stream automatically, use `"sources": "{{sources}}"` and
  `"textTracks": "{{textTracks}}"`.

| Group | Tokens |
|---|---|
| Movie | `display_title` ("Uncle Buck (1989)"), `title original_title year slug imdb_id tmdb_id overview tagline genres cast director rating content_rating release_date poster_url backdrop_url source_filename` |
| Runtime | `duration` (whole seconds, e.g. 5980), `runtime_seconds` (exact), `runtime_minutes`, `runtime_hms` ("01:39:40") |
| Videos | `video_N_url video_N_quality` (1080/720) `video_N_label video_N_filename video_N_size video_N_width video_N_height video_N_bitrate_kbps`; `sources` (all, in the format above); `videos` (all fields) |
| Subtitles | `subtitle_N_url subtitle_N_name` ("English", "Spanish (Forced)") `subtitle_N_language subtitle_N_label subtitle_N_filename subtitle_N_default subtitle_N_forced`; `textTracks` (all, in the format above); `subtitles`, `subtitle_urls` |
| Locations | `manifest_url folder_url remote_folder` |
| Other | `generated_at` |

File names are fixed and share one base name: `Title Year_1080p.mp4`, `Title Year_eng.vtt` (forced/SDH
tracks get `_forced` / `_sdh`) and `Title Year.json`. A missing year is tidied up, e.g.
`Uncle Buck_1080p.mp4`. Each movie's folder is named after its slug, e.g. `uncle-buck-1989`. None of these names are settings.

## Notes and limitations

* The default preset uses `libx264` on the CPU. The **NVENC** preset is much faster on an NVIDIA GPU,
  and uses `-multipass fullres` in place of a separate first pass.
* HDR tone mapping needs an ffmpeg build with the `zscale` filter. The bundled BtbN build has it.
* The bundled ffmpeg is GPL-licensed. Its licence is included as `ffmpeg\bin\FFMPEG-LICENSE.txt`, and
  `SOURCE.txt` records the download URL.
* If a movie has several audio tracks, the app uses the track matching *Preferred audio language*
  (Settings → General), otherwise the file's default track.
* Local copies are kept in the output folder unless *Delete local encoded files after upload* is ticked.
  In that case `package.json` and the manifest stay, so the movie still appears in the Library.

## Project layout

```
app.py                      entry point
moviemaster/gui.py          main window, drop zone, queue, worker thread
moviemaster/settings_dialog.py
moviemaster/pipeline.py     probe → metadata → encode ×2 → subtitles → package folder
moviemaster/encoding.py     output rules: source analysis, encode planning, ffmpeg commands
moviemaster/library.py      packages (package.json), upload + manifest, server listing
moviemaster/library_view.py Library tab and server folder browser
moviemaster/profiles.py     saved Bunny.net / metadata login presets
moviemaster/bitmap_subs.py  PGS / VobSub decoding + Tesseract OCR → VTT
moviemaster/ffmpeg_tools.py ffmpeg/ffprobe wrappers (progress, cancel, subtitles)
moviemaster/ffmpeg_setup.py downloads/installs the Windows ffmpeg build (build, CI and in-app)
build.py                    PyInstaller build + bundled ffmpeg + zip (build.bat and CI call it)
.github/workflows/          Windows build on GitHub Actions
moviemaster/metadata.py     filename parsing, OMDb lookup
moviemaster/opensubs.py     OpenSubtitles search/download
moviemaster/subs_dialog.py  OpenSubtitles picker
moviemaster/bunny.py        bunny.net storage uploads + public URLs
moviemaster/manifest.py     JSON template rendering
moviemaster/config.py       defaults, presets, settings persistence
```
