<p align="center">
  <img src="moviemaster/assets/icon.png" width="120" alt="">
</p>

<h1 align="center">V4C Movie Master</h1>

<p align="center">
  <b>Drop in a movie. Get back web-ready MP4s, subtitles and a JSON manifest, live on your Bunny CDN.</b><br>
  A friendly Windows app that does the fiddly ffmpeg, subtitle and upload work for you.
</p>

<p align="center">
  <a href="https://github.com/dickmichigan/v4cmoviemaster/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/dickmichigan/v4cmoviemaster?label=download&style=for-the-badge&color=c39a6e"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-5b8fc9?style=for-the-badge">
  <img alt="Updates itself" src="https://img.shields.io/badge/updates-automatic-6aa86a?style=for-the-badge">
</p>

<p align="center">
  <a href="https://github.com/dickmichigan/v4cmoviemaster/releases/latest"><b>⬇ Download the installer</b></a>
  &nbsp;·&nbsp; <a href="#quick-start">Quick start</a>
  &nbsp;·&nbsp; <a href="#reference">Reference</a>
</p>

<p align="center">
  <img src="docs/screenshots/encode.png" width="900" alt="The Encode page: a queue of movies on the left (one encoding, one ready, two finished), the selected movie's preview on the right">
</p>

<p align="center">
  <b>New in 1.2.0 "Punished Robert":</b> pause and resume, edit movies right on their cards, one status
  dot for every connection, all-in-one key files, smarter metadata.
  <a href="docs/releases/1.2.0.md">See what's new →</a>
</p>

## What it does

You drag movie files onto the window. For each one, V4C Movie Master:

* 🔎 **looks it up** on OMDb (title, year, IMDb ID, genres, cast, poster) from the file name,
* 🎞️ **encodes web-ready versions**, 1080p and 720p by default: **MP4, H.264, constant frame rate,
  AAC**, web optimized, so they play in any browser,
* 💬 **turns every subtitle into `.vtt`**, including picture subtitles from Blu-rays and DVDs (via
  OCR), and **downloads subtitles from OpenSubtitles** when a movie has none,
* ☁️ **uploads everything to Bunny.net** with a **JSON manifest** listing every link, so your
  player only needs one URL,
* ✏️ **lets you change things where you see them**: rename a movie, pick its subtitle tracks, or
  change a stream's bitrate, volume or channels right on its card,
* ⏸️ **pauses and resumes** encodes and uploads whenever you need your PC or your connection back,
* 🎨 **looks the way you like**: six built-in colour themes, every colour editable, and a UI
  scale for big or high-resolution screens,
* 🔄 **keeps itself up to date**: it installs like any Windows app and updates itself as it starts.

Nothing is uploaded until you say so: movies are encoded onto this PC first, and you upload them
from the **Upload** tab when you're ready.

```
https://yourzone.b-cdn.net/movies/chrd-1963/
    chrd_1963_1080p.mp4
    chrd_1963_720p.mp4
    chrd_1963_eng.vtt
    chrd_1963.json             ← the manifest your player reads
```

### A queue you can steer

Cards are dragged like real cards: pick one up, and a line shows where it will land. The **queue
line** says where the queue stops; it runs caramel while working, and turns green when everything
above it is done.

<table align="center">
  <tr>
    <td align="center"><img src="docs/screenshots/queue_drag.gif" width="360" alt="Dragging Nosferatu to the top of the queue, then dragging the queue line to the bottom"></td>
    <td align="center"><img src="docs/screenshots/queue_line.gif" width="360" alt="Encode Queue: the line turns caramel, each movie fills its progress bar, turns green and moves below the line, and the line turns green"></td>
  </tr>
  <tr>
    <td align="center"><sub>Drag cards, or the queue line itself, into any order</sub></td>
    <td align="center"><sub>Encode Queue: caramel while working, green when done</sub></td>
  </tr>
  <tr>
    <td align="center"><img src="docs/screenshots/pause.gif" width="360" alt="Pausing an encode: the throbber turns into a pause sign, the progress bar stops shimmering and the button reads Paused; resuming carries on"></td>
    <td align="center"><img src="docs/screenshots/rename.gif" width="360" alt="Renaming a movie: hovering its title shows an edit box, one click starts editing"></td>
  </tr>
  <tr>
    <td align="center"><sub>Pause and resume a queue at any time</sub></td>
    <td align="center"><sub>Rename a movie right on its card</sub></td>
  </tr>
</table>

---

## Quick start

### 1. Install

Download **`V4CMovieMaster-<version>-setup.exe`** from the
[**latest release**](https://github.com/dickmichigan/v4cmoviemaster/releases/latest) and run it. It
installs for your Windows account (no admin rights needed) and puts **V4C Movie Master** in the
Start menu and on the desktop. ffmpeg comes bundled, so there's nothing else to install.

From then on the app **updates itself**: when a new version is out, it installs it as the app
starts, then opens (*Settings → Updates → Update on launch*; see [Updates](#updates)).

> Rather not install anything? The release also has a portable **`…-win64.zip`**: unzip it anywhere
> and run `V4CMovieMaster.exe` (it doesn't update itself).

### 2. Add your accounts

The **status dot** at the top right of the window shows how the app is set up: **green** when
every account and tool is ready, **yellow** when something is missing, **red** when Bunny.net can't
connect. Click it for a short note on what's missing, with buttons that take you straight to the
fix; when it's green, it lists every connection.

<p align="center">
  <img src="docs/screenshots/bubble_missing.png" width="540" alt="The help bubble by the yellow status dot: Missing logins: OpenSubtitles, with Import Key and Settings buttons">
  &nbsp;
  <img src="docs/screenshots/bubble_ok.png" width="300" alt="The green bubble: Bunny.net, OMDb, OpenSubtitles, FFmpeg and Subtitle OCR, each with a green dot">
</p>

Already set up on another PC? Export a **key file** there (*Settings → Credentials → Export key
file…*) and import it here, or simply drag the file onto the window: every login and API key comes
across in one go, encrypted.

Otherwise, open the **Settings** tab. **Credentials** lists every account and tool with its state;
the sections next to it (*FFmpeg*, *Subtitle OCR*, *OpenSubtitles*, *OMDb*, *Bunny.net*) hold their
settings, and the app's own (*General*, *Encoding presets*, *Theme*, *Updates*) are on the left.
**Save settings** and **Discard changes** sit at the bottom; switch away or close the app with
unsaved changes and you're asked whether to keep them.

<p align="center">
  <img src="docs/screenshots/credentials.png" width="900" alt="Settings, Credentials: Import Key, Export key file and Install packages, then every account and package with a green dot">
</p>

| Tab | What you need | Required? |
|---|---|---|
| **Bunny.net** | Your storage zone name and its **password** (*Storage → your zone → FTP & API Access*), its region, and the **CDN hostname** of the pull zone linked to it. *Test connection* checks both the storage password and the optional account API key, each in green (works), red (rejected), orange (not set) or grey (couldn't check). | Yes, to upload |
| **OMDb** | A free API key from [omdbapi.com](https://www.omdbapi.com/apikey.aspx). | Recommended |
| **OpenSubtitles** | A free API key, plus your username and password, from [opensubtitles.com](https://www.opensubtitles.com/en/consumers). | Optional |

Every field has an example under it, and **Saved logins** lets you keep several accounts and switch
between them.

### 3. Drop in your movies and check the preview

Drag movie files, or whole folders, anywhere onto the window. Each one is analysed in a few
seconds; select it to see exactly what's going to happen before anything runs.

Most changes can be made **right on the movie's card** in the queue: click the title to rename it,
a video pill ("1080p 3200k") to pick that stream's bitrate, the subtitle pill to choose, reorder or
add subtitle tracks, and the volume and channel pills to change the sound. Right-click an edited
pill to put it back to its default. A **Metadata ✓** pill shows the movie was found on OMDb.

<p align="center">
  <img src="docs/screenshots/card_subs.png" width="560" alt="A queue card with its subtitle tracks open: English (main track), Spanish (forced) and French, with Add subtitle and Done">
</p>

In the preview, every output stream gets its own card too. **Click any pill to change that setting
for just that stream**: edited pills get a thicker outline, and *Reset to default* undoes it.

<p align="center">
  <img src="docs/screenshots/streams.png" width="740" alt="Stream cards in the preview, with the video bitrate editor open on the 720p stream">
</p>

The pills on a queue card jump to the matching part of the preview too: a stream pill
("1080p 3200k") to that video stream, the subtitle pill to the subtitles. The card pulses, and so do
the pills on it you can click to change it.

If something needs a look (a variable frame rate, a missing subtitle language, a damaged source),
the movie's card shows a **warning** pill. Click it to jump straight to the explanation:

<p align="center">
  <img src="docs/screenshots/warnings.png" width="740" alt="The preview scrolled to the warnings card">
</p>

Under the title, **Saved as** shows the name every file of the movie will get. With **Encrypt
Filename** ticked (next to the queue buttons; on by default) the vowels are dropped from the file
names, which are all lowercase with underscores, e.g. `nght_f_th_lvng_dd_1968_1080p.mp4`. Only file
names change: the title in the metadata and the manifest stays complete.

<p align="center">
  <img src="docs/screenshots/saved_as.png" width="740" alt="The preview header: title, IMDb ID, genres, search fields and the Saved as line">
</p>

### 4. Encode

Press **▶ Encode** to encode the selected movie, or **☰ Encode Queue** to encode every Ready movie
from the top. The **queue line** marks where the queue stops: *Encode* puts it right under the chosen
movie, *Encode Queue* at the bottom. Movies between the one encoding and the line go next, so drag
cards (or the line itself) to change what's included, even while it runs. Each movie gets a progress
bar split into its steps (one segment per video, one for subtitles). The movie being encoded is
caramel, finished ones turn green and move below the line, and failed ones turn red (uploads in the
Upload tab use the same colours).

<p align="center">
  <img src="docs/screenshots/queue.png" width="460" alt="The queue: one movie encoding at 27% (caramel), two ready, the queue line, and a finished movie (green) below it">
</p>

Need your PC (or your connection) back for a while? **Pause** freezes the movie that's encoding
right where it is, and the button turns yellow and reads *Paused*; click it again to carry on. The
Upload tab has the same button for uploads.

<p align="center">
  <img src="docs/screenshots/paused_queue.png" width="460" alt="A paused queue: the encoding card shows a pause sign and a still progress bar, and the Paused button is yellow with a play icon">
</p>

If a movie has been encoded before, you're asked what to do: leave it out, overwrite it, or keep
both by saving this one as a copy. Tick **Always** under a button to stop asking. With a rule set
(*Settings → General*) you still see the question, with 30 seconds to choose yourself before the
rule is applied:

<p align="center">
  <img src="docs/screenshots/duplicate.png" width="480" alt="The duplicate question: Cancel, Overwrite or Make a copy, each with an Always box, and a 24-second countdown to Make a copy">
</p>

You don't have to watch it: a badge on the **Encode** tab counts down the files left and fills up
with the overall progress, then turns into a green ✔ (or a red ! if something failed). The app's
button on the Windows taskbar fills up too, and flashes when everything is done or a question is
waiting.

<p align="center">
  <img src="docs/screenshots/topbar.png" width="900" alt="The top bar: the bronze title and version, a progress badge on the Encode tab, a green check on the Upload tab, and the status dot">
</p>

### 5. Upload

Open the **Upload** tab. On the left is everything you've encoded; on the right, what's already on
your Bunny.net storage zone. Select a movie and press **▶ Upload**, or **☰ Upload Queue** for every
movie that isn't uploaded yet; the same kind of queue line as on the Encode tab marks where it stops.
While a movie uploads, its card shows the upload speed (in Mbps, or MB/s with *Settings → General*).
When a movie is live, its card turns green, and the copy button in the server card's corner copies
its JSON link. If an upload is cancelled or fails, what it had sent is removed again. A **plug**
on a card means the same movie is both on this PC and on the server; a server movie you don't have
here can be **downloaded** back with the arrow on its card.

<p align="center">
  <img src="docs/screenshots/upload.png" width="900" alt="The Upload tab: encoded movies on the left (one uploaded, green, with a plug), the live movie on the server on the right, and the upload log below">
</p>

That's it. Point your player at the JSON link and enjoy the movie. 🍿

### Bonus: subtitles from OpenSubtitles

With an OpenSubtitles key set, a movie that has no subtitles gets the best English match downloaded
automatically, as long as it was found on OMDb (so the right movie is searched). Tracks from
OpenSubtitles show a small ☁ on their pill. To pick one yourself, or another language, use **＋ Add subtitle stream →
Download from OpenSubtitles…**:

<p align="center">
  <img src="docs/screenshots/opensubtitles.png" width="560" alt="The OpenSubtitles picker, with an exact match for the file listed first">
</p>

---

# Reference

Everything below goes into more detail. You don't need it to get started.

## Installing

### The installer (recommended)

Every [release](https://github.com/dickmichigan/v4cmoviemaster/releases) has
**`V4CMovieMaster-<version>-setup.exe`**. It:

* installs for your Windows account into `%LOCALAPPDATA%\Programs\V4C Movie Master`, with **no admin
  rights** (someone with admin rights can choose *all users* on its first page instead),
* adds a **Start menu** entry and a **desktop icon** (untick it on the *Additional tasks* page),
* registers an **uninstaller** in *Windows Settings → Apps*.

Your settings, saved logins, the downloaded Tesseract and your encoded movies live outside the app
folder, so updating or uninstalling never touches them. **ffmpeg and ffprobe are bundled**.
Tesseract (only needed for picture subtitles) installs with one click from the top bar's
**Install OCR** button.

### Portable zip

`V4CMovieMaster-<version>-win64.zip` is the same app without the installer: unzip it anywhere and
run `V4CMovieMaster.exe`. It can't update itself; *Settings → Updates* links to the releases page.

### Updates

*Settings → Updates* shows the version you have and the changelog.

<p align="center">
  <img src="docs/screenshots/updates.png" width="900" alt="Settings, Updates tab: the version, Check for updates, the badge and Update on launch boxes, and the changelog">
</p>

* **Update on launch** (on by default): the app checks GitHub quietly a moment after it opens. When a
  new version is out and nothing is queued, running or unsaved, it installs it straight away and
  opens again in the new version. You'll see a small throbber on the Settings tab while it
  downloads; there are no questions and no popups. If you start working before it's ready, it
  waits for you instead.
* **Check for updates** looks right away. If there's a newer version, it shows what's new (marked
  **New** in the changelog) and asks whether to update and restart. If something is running
  (encodes, analysis, uploads, removals from the server, or unsaved settings), that question lists
  what a restart would stop first.
* With *Update on launch* off, a new version shows as a small **up-arrow badge** on the Settings tab
  and on *Updates* until it's installed. *Show a badge on the Settings tab when an update is waiting*
  (in General or in Updates: one setting, two boxes) switches the badge off. The app never pops up
  about updates on its own.

The installed app updates by downloading the release's installer (its size and SHA-256 checksum
are checked first) and running it silently: it closes the app, replaces the files and starts the
new version.

### Testing the latest version (auto-updating folder)

For the newest code before it's released:

1. Download **`tools/Setup V4C Movie Master.bat`** and double-click it, once. It installs Git and
   Python with winget if they're missing, then clones this repo into a **V4C Movie Master** folder
   on your Desktop and starts the app.
2. From then on, the app updates itself the same way (*Update on launch* runs `git pull`), or
   double-click **`Update and Run.bat`** in that folder. It runs `git pull`, updates the Python
   dependencies if needed, and starts the newest version. If files in the folder were edited, git
   won't overwrite them and the app says so instead.

### Run from source

1. Install **Python 3.10+** from python.org (tick "Add python.exe to PATH").
2. Double-click **`run.bat`**. The first run creates a virtual environment and installs dependencies.
3. If ffmpeg isn't found, the app offers to **download it for you** (about 90 MB, installed to
   `%LOCALAPPDATA%\V4CMovieMaster\ffmpeg`). You can also do this any time from *Settings → FFmpeg →
   Download / update ffmpeg*.
4. *(For picture subtitles)* Click **Install OCR** in the top bar, or *Settings → Subtitle OCR → Install /
   update Tesseract*. The app downloads the UB-Mannheim build of **Tesseract OCR** and *unpacks* it
   (the installer is never run, so there's no setup wizard and no admin prompt) into
   `%LOCALAPPDATA%\V4CMovieMaster\tesseract`, using your 7-Zip or a private copy fetched from 7-Zip's
   official MSI. An existing install in `C:\Program Files\Tesseract-OCR` is also detected.

### Build it yourself

Double-click **`build.bat`** (add `--installer` for the installer too; that needs
[Inno Setup 6](https://jrsoftware.org/isdl.php)). It needs internet access to fetch ffmpeg, and it
produces:

* `dist\V4CMovieMaster\V4CMovieMaster.exe`, with ffmpeg + ffprobe bundled in `dist\V4CMovieMaster\ffmpeg\bin`
* `dist\V4CMovieMaster-<version>-win64.zip`, the whole folder, ready to copy or share
* `dist\V4CMovieMaster-<version>-setup.exe` (with `--installer`), from `packaging\windows\installer.iss`
* a `.sha256` checksum next to each

ffmpeg comes from [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds): the newest stable
release branch, GPL "shared" variant, so ffmpeg and ffprobe share their DLLs (~200 MB instead of
~350 MB). Options:

* Put your own `ffmpeg.exe` and `ffprobe.exe` in the project folder to bundle those instead.
* `build.bat --no-ffmpeg` skips bundling; the app then offers the download on first run.
* A portable `tesseract\` folder in the project folder is bundled too.

ffmpeg is looked up in this order: the copy downloaded from inside the app → `ffmpeg\bin` next to the
exe → next to the exe → `bin\` → PATH. A custom path in Settings overrides all of them.

**Releases** are made by GitHub Actions (*Build Windows app*): every push builds the installer and
the zip, and tests the installer on Windows (silent install, the app starts, shortcuts, uninstall).
Pushing a tag such as `v1.2.0` (it must match the app's version) publishes a GitHub release with
both files, their checksums, and that version's changelog section as the notes. Installed copies
pick it up from there.

You can also drag movie files onto the app's icon to queue them.

## Themes and UI scale

*Settings → Theme* changes every colour in the app and its overall size.

<p align="center">
  <img src="docs/screenshots/theme_tab.png" width="900" alt="Settings, Theme tab: presets, UI scale, colour fields and a live preview">
</p>

* **Presets.** Six built-in schemes: **Midnight** (the default), **Twilight** (Midnight leaning
  slightly lavender), **Coffee**, **Forest**, **Plum** and **Slate**. They're all made from Coffee by changing each colour's hue and saturation while keeping its
  exact *luminance* (perceived brightness), so every light/dark relationship and all the contrast
  are the same, only the colour changes. The task-state colours are shared by every scheme:
  in progress is caramel orange-yellow (running cards, progress bars, throbbers, the tab badges),
  finished is green and failed is red.
* **Every colour is editable**, grouped as backgrounds, inputs and lines, text, accent (including
  *Encode pills*, the near-neutral colour of pills like "1080p 3200k", with a hint of the accent), buttons,
  and the three task states (*In progress*, *Finished*, *Failed*), which each have their own
  **↺ Reset** back to the default colours. Click a swatch to pick a colour or type a hex value. The preview on the right
  updates as you go.
* **Save as…** stores the colours as a named theme; **Import…** / **Export…** share them as a
  `.json` file; **Delete** removes a saved one; **Open folder** shows
  `%APPDATA%\V4CMovieMaster\profiles\theme\`. *Reset to Midnight* goes back to the default.
* **Robert background** (on by default): a faint newsprint picture of Robert behind the whole app,
  the app icon in a halftone dot screen, blended in at 5 % in the theme's own accent colour (it only
  ever lightens, so everything stays readable). Untick it for plain backgrounds. **Evil mode** (on
  by default) shows him in negative. `tools/make_robert_background.py` rebuilds both pictures from
  the icon.
* **UI scale** (80–200 %) makes everything bigger or smaller. *100 %* is a little more compact than
  Windows' own size (95 % of it), and the other steps scale from there.
* Saving switches the colours straight away. A few parts, and the UI scale, finish switching after
  a restart, which the app offers to do for you.

<p align="center">
  <img src="docs/screenshots/themes.png" width="900" alt="The six built-in schemes: Midnight, Twilight, Coffee, Forest, Plum and Slate">
</p>

## Saved logins (presets)

On the **Bunny.net**, **OMDb** and **OpenSubtitles** tabs in Settings, the *Saved logins* bar stores the fields as named
preset files: storage zone, password, region, CDN hostname and folder, the OMDb API key, or the OpenSubtitles key and login. Pick a preset to fill the fields in. Use *Save as…* to store the current fields, *Delete* to
remove one, *Import…* to add a preset file (e.g. copied from another PC), and *Open folder* to see the
files. They're stored in `%APPDATA%\V4CMovieMaster\profiles\` (one folder per tab).

## How passwords and keys are protected

* **Saved login files are encrypted.** Bunny.net, OMDb and OpenSubtitles presets are sealed with
  authenticated encryption built into the app: you can still copy one to another PC and import it
  there, but to anything other than V4C Movie Master it's unreadable, and a file that has been
  edited or wasn't made by the app is refused. (Theme presets hold no secrets and stay plain JSON.)
* **Settings are encrypted too.** The storage password and API keys in `settings.json` are
  encrypted with Windows' own per-user protection (DPAPI) plus an app-specific key, so they only
  open for your Windows account, through this app. Copied to another account or PC, they're simply
  asked for again.
* **Files from older versions** (plain JSON) are encrypted automatically the first time the app
  starts.
* **Nothing secret can be copied out of the window.** Password and key fields always show dots
  (also while you type), and copy, cut, drag and the right-click menu are switched off in them.
  You can still type or paste a key *into* them. Logs and error messages never show them either:
  keys and passwords are replaced by `••••••`.
* This is "basic" protection: it stops casual reading, copying and accidental sharing, not someone
  who has your Windows login or takes the app apart.

## First-time setup (the Settings tab)

| Tab | What to fill in |
|---|---|
| **Credentials** | Every account and tool with its state; **Import Key…** / **Export key file…** move all logins and API keys between PCs in one encrypted `.v4ckey` file (or drop the file onto the window); **Install packages** installs a missing FFmpeg or Tesseract. |
| **General** | Local output folder, auto-start, deleting local files after upload, upload speed in Mbps or MB/s, the update badge (the same setting as in Updates), what to do when a movie is already encoded / already on the server (*Ask each time*, *Skip*, *Overwrite* or *Make a copy*; the **Always** box under a button in that question sets it too; with a rule set, the question still appears and you have 30 seconds to choose before the rule is applied to the rest of that batch), which subtitles to convert, preferred audio language |
| **FFmpeg** | ffmpeg/ffprobe paths (blank = auto-detect), *Check tools*, *Download / update ffmpeg* |
| **Subtitle OCR** | OCR on/off for picture subtitles, Tesseract path, *Install / update Tesseract*, *Add OCR languages…* |
| **Encoding presets** | Each preset defines up to **two** versions: label, max resolution, encoder (x264 or NVENC), video/audio bitrate and two-pass. The tab shows live size estimates. New movies use the preset you last picked in a movie's preview. Built in: *1080p + 720p* (x264 or NVENC) and *Basic*: one 1080p stream at 2400k with stereo 128k audio and no subtitle tracks (no OpenSubtitles lookups). Every preset matches the source: a bitrate above the source's is lowered to it (video to the nearest 100k, audio to the nearest usual AAC rate), and streams that would come out at the same resolution (a 720p source with the 1080p + 720p preset) are encoded once. A bitrate you set on a stream yourself is kept. |
| **OMDb** | OMDb API key (free at omdbapi.com). Without one, the title and year come from the file name. |
| **OpenSubtitles** | API key (opensubtitles.com → profile → API consumers), plus your username and password (optional, but without a login the daily download allowance is tiny). *Download automatically* fetches the best match when a movie has no subtitles at all, in the languages listed (default `eng`). |
| **Theme** | Colour scheme (built-in presets or your own), every colour, and UI scale. See [Themes and UI scale](#themes-and-ui-scale). |
| **Updates** | The version you have, the changelog (from 1.0), **Check for updates**, the update badge and **Update on launch**. See [Updates](#updates). |
| **Bunny.net** | Storage zone name, storage zone **password** (Storage Zone → *FTP & API Access*), primary region, and the **CDN hostname** of the Pull Zone linked to that storage zone (e.g. `yourzone.b-cdn.net`). Optionally set the base folder. Optionally add your **account API key** (bunny.net → Account settings → API key) so removed or replaced movies are also cleared from the CDN cache. Each field has a hint with an example underneath it. *Test connection* checks the credentials. |

Settings are stored in `%APPDATA%\V4CMovieMaster\settings.json`, and the manifest template is stored in
`%APPDATA%\V4CMovieMaster\manifest_template.json`.

## Output rules

Every video file is **.mp4 + H.264 (8-bit 4:2:0, High profile, square pixels) at a constant frame rate +
AAC**. Video and audio are **always re-encoded**, even when the source is already H.264/AAC. x264 uses the **slower** preset (as in HandBrake) with the Encode tab's speed box on *Slow* (the default), **medium** (about twice as fast) on *Fast*, and **medium** with one pass per stream on *Turbo* (quickest; busy scenes look worse). Every MP4 is **web optimized**
(`+faststart`: the index sits at the front, so playback starts before the whole file has downloaded).
Neither is a setting.

**Damaged sources are flagged.** While a movie is analysed, the app samples it at eight points
(packet lists and a few seconds of decoding each, so it takes seconds, not a full read) and warns
"This source looks damaged and may produce a broken encode" when it finds what makes a movie
freeze part-way or stall on seeking: video decode errors, video missing while the sound plays, a
video track that stops long before the sound, timestamps that jump or go backwards, or no keyframes
for a long stretch. Re-encoding can't repair that damage, so get a good copy of the file instead.

While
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
*Settings → Subtitle OCR → Add OCR languages…*. The status dot turns yellow while Tesseract is missing
(*Settings → Credentials → Install packages* installs it). Text subtitles (SRT/ASS) never need it. Subtitles positioned at the top of the screen keep that position in the VTT.

OCR isn't perfect. Expect about 99% character accuracy on Blu-ray subtitles and a little less on
low-resolution DVD subtitles, so spot-check the `.vtt` for important titles. DVB subtitles (TV
recordings) aren't supported.

## Using it

The window has its own title bar in the theme's colours (Windows 10 layout: minimize, maximize and close on the right). Drag it to move the window (snapping to the screen edges works as usual), double-click it to maximize, and drag any edge or corner to resize.

Switch between the pages with **Encode**, **Upload** and **Settings** in the top bar. The **status
dot** on the right is green when every account and tool is ready, yellow when something is missing
and red when Bunny.net can't connect; click it to show or hide a short note on what's missing (with
*Import Key* / *Install* and *Settings* buttons), or, when all is well, every connection with its
own dot. A small shield on the Bunny.net Settings tab means the storage *and* the account API key
are both connected, so removed movies are cleared from the CDN cache straight away.

### Encode

The **queue** is on the left and the **preview** of the selected movie is on the right.

* **Add movies** by dropping files or whole folders **anywhere on the window**, or with *Add files…*.
  Each file is analyzed in the background: streams, real frame timing, audio bitrate, subtitles and
  the metadata match.
* **Queue cards** are grey while waiting, caramel while encoding, green when finished and red if
  something failed; the selected card uses the theme's accent colour.
* **Preview** (right side). It dims slightly while you're working elsewhere and comes back to full
  colour when you point at it (and for a few seconds after jumping to its warnings). Select a queued movie to see, before anything runs:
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
* **Tab badges.** While a queue is encoding or uploading, a circle inside the *Encode* / *Upload* tab
  shows how many files are left and fills up with the overall progress, with a throbber around it. When
  the queue finishes it turns into a green ✔ (plus a red ! to its left if anything failed). They clear
  when you open that tab, or after a few seconds if you're already on it.
* **Taskbar progress.** The app's button on the Windows taskbar fills with the combined progress of
  everything running (encodes and uploads, weighted by number of files). It turns red if something
  failed, until you switch back to the app, and disappears when all is done. When the bar fills up
  (the last running encode or upload finishes), or a question pops up (such as "already encoded"),
  while the app is in the background, its taskbar button flashes until you bring the app to the
  front (on Linux the dock entry is marked urgent instead).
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
    video bitrate, encoder/two-pass, AAC bitrate, channels, DRC and volume. On subtitle streams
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
* **Duplicates.** When you press *Encode* / *Encode Queue* (or a file finishes analysing while the queue runs),
  any movie whose output folder already holds an encoded movie, or that another queued movie will
  also be saved as, gets a question: **Cancel** (leave it out; its card's circling arrows put it back),
  **Overwrite**, or **Make a copy**, which saves it as `Title Year (2)` in `title-year-2/`. Tick
  *Do the same for the other duplicates* to answer once for the whole batch.
* **Encode speed** (the box next to *Encrypt Filename*, Encode tab only): **Slow (High Quality)**,
  the default, uses x264's *slower* preset, two passes: the best picture for the file size. **Fast**
  uses *medium*, about twice as fast for a slightly softer picture. **Turbo** is Fast with one pass
  per stream: quickest, but busy scenes get worse. It applies to each movie as it starts encoding.
* **Pause** (next to *Stop*) freezes the running encode, and the queue with it, until you click
  *Paused* again; the card's throbber turns into a pause sign. *Stop* while paused cancels as usual.
* **Edit on the card.** Click a card's title to rename it (Enter saves, Esc cancels); a video pill
  to pick that stream's bitrate; the subtitle pill to open its subtitle tracks (language, forced,
  main track, add or remove tracks); the volume and channel pills for the sound. Right-click an
  edited pill to reset it. The **Metadata** pill shows whether OMDb found the movie; renaming a card
  without a match searches again.
* **Encrypt Filename** (a tick box next to the queue buttons, on by default) saves new encodes under
  vowel-less file names: the vowels (accented ones too) are removed from the title part, the year
  and any copy number stay, and everything is lowercase with underscores instead of spaces, e.g.
  `nght-f-th-lvng-dd-1968/` holding `nght_f_th_lvng_dd_1968_1080p.mp4`,
  `nght_f_th_lvng_dd_1968_eng.vtt` and `nght_f_th_lvng_dd_1968.json` (a copy: `..._1968_2_1080p.mp4`). *Saved as* in
  the preview header follows the box. **Only the file names change**: the title in `package.json`'s
  metadata and in the manifest stays complete ("Night of the Living Dead (1968)"). A title made only
  of vowels keeps its letters. Packages shrunk by older versions (`Nght f th Lvng Dd 1968_1080p.mp4`)
  keep their names.

* **Delete selection.** Select several cards (Ctrl/Shift-click) and a red *Delete selection* button appears next to *Add files…* (Encode: removes them from the queue) or *Rescan* (Upload tab: deletes those packages from this PC, never from the server); on the server list it appears next to *Refresh* and removes those movies from the server (same confirmation and safeguards as a server card's trash can).
* **Card buttons.** In the bottom-left corner of every movie card:
  * on a queue card, the **⊗** cancels that movie's encode, or clears the card from the list (the
    Delete key does the same for the selected cards), and the **trash can** deletes its encoded
    files from this PC once it's finished;
  * the **trash can** on an Upload card removes that movie from this PC (after a
    confirmation; the server isn't touched), or from the server on a server card (with the same
    confirmation and safeguards described under the server list below; if that card is part of a
    multi-selection, the whole selection is removed);
  * the **down arrow** on a server card downloads that movie back to this PC (with a short
    warning about the data it uses), to re-link it with a local copy.
* **▶ Encode** encodes the selected movie; **☰ Encode Queue** encodes every *Ready* movie from the top.
  The **queue line** (a divider with the queue icon in its middle) marks where the queue stops:
  *Encode* moves it right under the chosen movie, *Encode Queue* to the bottom. Movies below the one
  being encoded and above the line go next; the ones under the line wait. Cards and the line can be
  dragged freely, also while encoding: a see-through copy of the card follows the mouse, and a bright
  line shows where it will land. (The mouse wheel scrolls smoothly in every list and panel.) Hold it near the top or bottom of the list to scroll (faster the
  closer you get to the edge). The line is caramel while the queue runs, turns green with a
  ✔ when the queue has reached it (nothing else starts until the next *Encode* / *Encode Queue*), and
  goes grey when you press **Stop**. Files dropped during an *Encode Queue* run join the queue; at
  other times they're added below the line. **Stop** cancels the current movie and halts the queue.
  While a queue runs, a small throbber spins in the corner of the line's icon.
* The **Log** tab shows the full log for the selected movie. Double-click a finished movie to open its
  output folder.
* Finished movies go to the **Upload** tab. Nothing is uploaded at this stage.

### Upload

* **Encoded on this PC** (left) lists every package in the output folder: title, runtime, each
  version's size and the subtitle count, plus a status: *Ready to upload*, *Uploaded \<date\>*
  (green), *Incomplete on server* (uploaded, but the server copy now has a problem),
  *Gone from server* (uploaded once, but the folder has since disappeared from the server),
  *On server (not from here)*, or *Files missing*.
* **▶ Upload** uploads the selected movie and puts the queue line under it; **☰ Upload Queue** uploads
  every movie that isn't uploaded yet, from the top, with the line at the bottom. As on the Encode tab,
  the movies between the one uploading and the line go next (already uploaded ones are skipped), cards
  and the line can be dragged (your order is kept), and the line turns green when the queue reaches
  it. Each row shows its progress. **Stop** cancels. When a movie's folder already exists on the server
  (including your own earlier upload of it), you're asked: **Cancel** (leave it out),
  **Overwrite**, or **Make a copy**, which uploads it as `title-year-2/` with `Title Year (2)`
  file names.
* **Pause** (next to *Stop*) holds the upload where it is (the card shows 0.0 Mbps) until you click
  *Paused* again.
* **Encrypt Filename** (a tick box on the Upload tab, on by default) uploads movies under vowel-less file
  names, unless their files already have them. Only the uploaded file names change: the files on
  this PC keep theirs, the manifest's links point at the shrunk names, and its title stays complete.
  A card shows *uploads as …* while that applies.
* **Server folder**: above the server list you always see the storage zone and folder in use,
  e.g. `v4cup : /store/movies/_m4c/movienight files/fanksgivin innit`. **Browse…** opens a folder
  browser for the storage zone. Double-click to go into folders, *Up* to go back, or type a path and
  press *Go*. Each subfolder is scanned and tagged *Movie* (videos and a JSON manifest),
  *Videos, no manifest*, *N folders* or *Empty*. **Use this folder** makes it the library folder:
  movies are listed from it and uploaded into it. A folder that doesn't exist yet is created by the
  first upload. If you've saved several Bunny.net logins, a drop-down next to *Browse…* switches
  between them.
* **On the server** (right) lists the movie folders in that folder: title (from its manifest),
  file and video/subtitle counts, size, and last change. A movie that's complete on the server
  (its manifest is there and every file it links to exists) is **green**, like an uploaded card on
  the left; one with a problem (no manifest, no videos, or files the manifest links to are
  missing) says so instead. The list is checked when you open the Upload tab (switch this off in
  *Settings → Bunny.net*), when you press **Refresh**, and after each package finishes uploading. The copy icon on each movie card copies its JSON link in
  one click; double-click a card to open its manifest. The upload activity log sits under the
  server list. Removing movies from the server (a card's **trash can**, *Delete selection*, or the
  Delete key on the selected cards) deletes them from the storage zone after a confirmation,
  with failsafes so nothing else on your CDN can be touched:
  * Only files the app can prove it uploaded are deleted: files this PC's upload record lists for
    that folder, and files linked by the folder's own V4C manifest (named and shaped like the app's
    manifests, linking into that folder on your CDN hostname), plus that movie's other
    `Title Year_….mp4` / `.vtt` files. Only `.mp4`, `.vtt` and that one manifest `.json` qualify.
  * Files are deleted one by one, never a whole folder. Anything else in a folder (images, notes,
    another app's files) is left alone, and the folder itself is removed only once a fresh listing
    shows it's empty.
  * **Empty folders** (for example, left behind by a cancelled upload) show as *Empty folder* and
    can be removed with their trash can or *Delete selection*. Right before deleting, the app
    lists the folder again and removes it only if it's still completely empty: no files and no
    subfolders. A folder holding files or folders the app didn't upload is never removed. The app
    says it has no permission to remove unknown files, and you can check that folder on the server
    yourself.
  * The confirmation is short: one line per movie (how many files go, and a ⚠ if other files in
    its folder are kept), a ⚠ for folders that are skipped, and a colour-coded cache line: green when
    the account API key works (the app checks it once per session), red if bunny.net rejects it,
    amber if there's no key, grey if it couldn't be checked.
  * Underneath, the storage code refuses any delete outside the base folder, at any depth other than
    `<base>/<movie folder>/<file>`, with `..` in the path, or of any other file type.
  * Deleting files in storage doesn't clear Bunny's CDN cache, so with an **account API key** set
    (*Settings → Bunny.net*) exactly the deleted files are purged from the cache and stop playing
    straight away (re-uploads that overwrite files purge exactly those files too). Without the key,
    cached copies can play until they expire.

  The packages on this PC are kept and go back to
  *Ready to upload*.
* Double-click a package to open its folder; its trash can removes it from this PC only, never from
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
| Videos | `video_N_url video_N_quality` (always one of 2160 / 1080 / 720 / 480, the only values the player accepts: the nearest to the video's real size, judged as 16:9, so 1920×800 is 1080 and a 576-line PAL video 480) `video_N_label video_N_filename video_N_size video_N_width video_N_height video_N_bitrate_kbps`; `sources` (all, in the format above); `videos` (all fields) |
| Subtitles | `subtitle_N_url subtitle_N_name` ("English", "Spanish (Forced)") `subtitle_N_language subtitle_N_label subtitle_N_filename subtitle_N_default subtitle_N_forced`; `textTracks` (all, in the format above); `subtitles`, `subtitle_urls` |
| Locations | `manifest_url folder_url remote_folder` |
| Other | `generated_at` |

File names are fixed and share one base name: `Title Year_1080p.mp4`, `Title Year_eng.vtt` (forced/SDH
tracks get `_forced` / `_sdh`) and `Title Year.json`. A second copy of a movie gets `Title Year (2)` and
`title-year-2`, and file names can be shrunk (see *Encrypt Filename* above). A missing year is tidied up, e.g.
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
  In that case `package.json` and the manifest stay, so the movie still appears in the Upload tab.

## Project layout

```
app.py                      entry point
moviemaster/gui.py          main window, drop zone, queue, worker thread
moviemaster/settings_dialog.py
moviemaster/pipeline.py     probe → metadata → encode ×2 → subtitles → package folder
moviemaster/encoding.py     output rules: source analysis, encode planning, ffmpeg commands
moviemaster/library.py      packages (package.json), upload + manifest, server listing
moviemaster/library_view.py Upload tab and server folder browser
moviemaster/profiles.py     saved Bunny.net / OMDb / OpenSubtitles login presets
moviemaster/bitmap_subs.py  PGS / VobSub decoding + Tesseract OCR → VTT
moviemaster/ffmpeg_tools.py ffmpeg/ffprobe wrappers (progress, cancel, subtitles)
moviemaster/ffmpeg_setup.py downloads/installs the Windows ffmpeg build (build, CI and in-app)
build.py                    PyInstaller build + bundled ffmpeg + zip + installer (build.bat and CI call it)
packaging/windows/          the Inno Setup installer script
.github/workflows/          Windows build, installer test and releases on GitHub Actions
tools/release_notes.py      release notes from the changelog (used by the workflow)
moviemaster/metadata.py     filename parsing, OMDb lookup
moviemaster/opensubs.py     OpenSubtitles search/download
moviemaster/subs_dialog.py  OpenSubtitles picker
moviemaster/theme.py        palette roles, stylesheet, painted widgets (cards, pills, badges, progress)
moviemaster/themes.py       built-in colour schemes (luminance-matched)
moviemaster/theme_tab.py    Settings → Theme
moviemaster/naming_dialogs.py duplicate (cancel / overwrite / copy) and remove-from-server dialogs
moviemaster/bunny.py        bunny.net storage uploads + public URLs
moviemaster/manifest.py     JSON template rendering
moviemaster/config.py       defaults, presets, settings persistence
moviemaster/taskbar.py      taskbar progress bar and "finished" flash (Windows; Linux docks via D-Bus)
moviemaster/updater.py      update check and install (GitHub releases for installed copies, git for the folder)
moviemaster/assets/CHANGELOG.md  the changelog shown in Settings → Updates
moviemaster/desktop.py      everything OS-specific: app identity, opening folders, tool installs, fonts
moviemaster/icon.py         app icon (moviemaster/assets/icon.png) for the window and the .exe
moviemaster/assets/fonts/   the title font (Limelight) and its licence
docs/screenshots/           the pictures in this README
```

## Linux

The app is made for Windows, but it runs on Linux too (`python3 app.py`), and everything
OS-specific sits in `moviemaster/desktop.py` and `moviemaster/taskbar.py` for a future port:
ffmpeg and Tesseract come from the package manager (the install buttons show the command), and
the taskbar progress bar and "finished" flash use the launcher API that KDE Plasma, Ubuntu Dock,
Dash to Dock and Plank understand. See `packaging/linux/` for the desktop entry those need.

## Credits

* The title font is [Limelight](https://fonts.google.com/specimen/Limelight) by Sorkin Type Co,
  used under the SIL Open Font License 1.1 (`moviemaster/assets/fonts/Limelight-OFL.txt`).
* ffmpeg builds by [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds) (GPL), Tesseract OCR
  builds by UB Mannheim, and the installer is made with [Inno Setup](https://jrsoftware.org/isinfo.php).
