<p align="center">
  <img src="moviemaster/assets/icon.png" width="120" alt="">
</p>

<h1 align="center">V4C Movie Master</h1>

<p align="center">
  <b>Drop in movies. Press one button. They're encoded, subtitled and live on your Bunny CDN.</b><br>
  A fast, focused Windows app that does the ffmpeg, subtitle and upload work for you.
</p>

<p align="center">
  <a href="https://github.com/dickmichigan/v4cmoviemaster/releases/latest"><img alt="Latest release" src="https://img.shields.io/github/v/release/dickmichigan/v4cmoviemaster?label=download&style=for-the-badge&color=c39a6e"></a>
  <img alt="Windows 10 and 11" src="https://img.shields.io/badge/Windows-10%20%7C%2011-5b8fc9?style=for-the-badge">
  <img alt="NVENC" src="https://img.shields.io/badge/NVIDIA-NVENC-76b900?style=for-the-badge">
  <img alt="Updates itself" src="https://img.shields.io/badge/updates-automatic-6aa86a?style=for-the-badge">
</p>

<p align="center">
  <a href="https://github.com/dickmichigan/v4cmoviemaster/releases/latest"><b>⬇ Download the installer</b></a>
  &nbsp;·&nbsp; <a href="#quick-start">Quick start</a>
  &nbsp;·&nbsp; <a href="#reference">Reference</a>
</p>

<p align="center">
  <img src="docs/releases/1.3.0/hero.png" width="900" alt="V4C Movie Master: the queue on the left, encoding a movie, and the server on the right">
</p>

<p align="center">
  <b>New in 1.3.0 "Lil' Robert":</b> one page, one button, three speeds, NVENC, the Trash Cache and
  your own server folders. <a href="docs/releases/1.3.0.md">See what's new →</a>
</p>

## One page. One button. Done.

Your queue on the left, your server on the right. Press **Run Queue** and each movie is:

| | |
|---|---|
| 🔎 **Identified** | title, year, IMDb ID, cast and poster from OMDb, straight from the file name |
| 🎞️ **Encoded** | 1080p + 720p **MP4 / H.264 / AAC**, constant frame rate, web optimized: plays in any browser |
| 💬 **Subtitled** | every track becomes `.vtt`, Blu-ray and DVD picture subtitles too (OCR), or fetched from OpenSubtitles |
| ☁️ **Uploaded** | to Bunny.net the moment it's encoded, with a **JSON manifest** so your player needs one URL |
| ✅ **Checked** | verified on the server, then tidied into the Trash Cache so your queue stays clean |

```
https://yourzone.b-cdn.net/movies/chrd-1963/
    chrd_1963_1080p.mp4
    chrd_1963_720p.mp4
    chrd_1963_eng.vtt
    chrd_1963.json             ← the manifest your player reads
```

## 🚀 Built for speed

<table>
  <tr>
    <td><img src="docs/releases/1.3.0/speed.png" width="300" alt="The speed list: Slow (Kino Quality), Fast (Normal Quality), Turbo (Crap Quality)"></td>
    <td>
      🐢 <b>Slow</b>: two-pass x264 <i>slower</i>, the best picture for the size.<br>
      🐇 <b>Fast</b>: about twice as quick, still looks great.<br>
      🚀 <b>Turbo</b>: one pass, as fast as it gets.<br><br>
      Got an <b>NVIDIA</b> card? Fast and Turbo run on <b>NVENC</b> automatically.<br>
      <b>Pause</b> any time to get your PC back; it picks up where it left off.
    </td>
  </tr>
</table>

## 🧹 Stays out of your way

<p align="center">
  <img src="docs/releases/1.3.0/trash.png" width="760" alt="The Trash Cache box: 2/3 Items, 3/3 Items with a warning mark, and Trash Cleared! 6.12 GiB freed!">
</p>

* **Trash Cache**: finished movies slide out of the queue and their local files are cleared
  automatically once the cache fills (3 by default), telling you how much space came back.
  Nothing is ever deleted from the server.
* **Edit right on the card**: rename, pick subtitle tracks, change a stream's bitrate, volume or
  channels by clicking the pill.
* **One status dot** shows whether every account and tool is ready, and one encrypted **key file**
  moves all your logins to another PC.
* **Updates itself** quietly as it starts.

## 📁 Your server, organised

<table>
  <tr>
    <td align="center"><img src="docs/releases/1.3.0/done.png" width="520" alt="After the run: the queue is empty, the Trash Cache cleared itself, and the new movies are on the server"></td>
    <td align="center"><img src="docs/releases/1.3.0/delete_folder.png" width="320" alt="Deleting a folder made with New folder: every movie in it is listed in green"></td>
  </tr>
</table>

Browse your storage zone, see how many movies each folder holds, and make **new folders** right
from the app. Folders the app made can be deleted again (you see every file first); **everything
else is locked** 🔒, so the app can't remove what it didn't create.

## Quick start

1. **Install.** Run **`V4CMovieMaster-<version>-setup.exe`** from the
   [latest release](https://github.com/dickmichigan/v4cmoviemaster/releases/latest). No admin
   rights, ffmpeg included.
2. **Add your accounts.** Click the **status dot** (top right) and follow it, or drop a `.v4ckey`
   file from another PC onto the window.

   | Account | What you need | |
   |---|---|---|
   | **Bunny.net** | Storage zone name + password (*FTP & API Access*), region, pull zone CDN hostname | Required |
   | **OMDb** | Free key from [omdbapi.com](https://www.omdbapi.com/apikey.aspx) | Recommended |
   | **OpenSubtitles** | Free API key + login from [opensubtitles.com](https://www.opensubtitles.com/en/consumers) | Optional |

3. **Drop in your movies.** Drag files onto the window (or onto the app's icon). Pick a server
   folder on the right.
4. **Pick a speed and press Run Queue.** That's it. **Start** does just the selected one.

---

# Reference

### Installing and updates

* **Installer**: installs per user into `%LOCALAPPDATA%\Programs\V4C Movie Master`, with Start menu,
  desktop icon and uninstaller. Settings, logins and encodes live elsewhere and survive updates.
* **Portable**: unzip `…-win64.zip` and run `V4CMovieMaster.exe` (no self-update).
* **Updates**: *Settings → Updates → Update on launch* (on by default) installs new versions as the
  app starts, when nothing is running. Turn it off to get a badge instead.
* **Picture subtitles** need Tesseract: *Settings → Credentials → Install packages*, no admin
  prompt. Missing OCR languages download themselves.
* **Latest dev build**: run `tools/Setup V4C Movie Master.bat` once; it clones the repo to your
  Desktop and updates with `git pull`.
* **From source**: Python 3.10+, then `run.bat`. **Build**: `build.bat` (`--installer` needs
  [Inno Setup 6](https://jrsoftware.org/isdl.php)). GitHub Actions builds every push; a `v*` tag
  that matches the app version publishes a release.

### Settings worth knowing

| Where | What |
|---|---|
| **General** | Output folder, **GPU acceleration** (NVENC for Fast/Turbo), **Trash Cache** auto-clear limit (0 = never), **Encrypt Filename** (vowel-less file names), duplicate handling, preferred audio language |
| **Encoding presets** | Up to two versions per preset (resolution, x264 or NVENC, bitrates). Bitrates never exceed the source's |
| **Credentials** | Every account and tool at a glance; import/export the encrypted key file |

Passwords and keys are encrypted at rest (DPAPI + an app key), always shown as dots, can't be
copied out of the window, and are masked in logs and errors.

### What the encoder handles

Always re-encoded to MP4 / H.264 High 8-bit / AAC with `+faststart`. Variable frame rate is
converted to constant, interlaced video is deinterlaced, HDR is tone-mapped to SDR, anamorphic DVDs
get square pixels, and surround sound is mixed to the channels you choose (with optional DRC and
volume boost). Damaged sources are flagged before you waste an encode on them.

| Version | Target | ≈ size, 2 h movie |
|---|---|---|
| 1080p | 3200k video + 192k AAC | 2.84 GiB |
| 720p | 1600k video + 128k AAC | 1.45 GiB |

### The JSON manifest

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

The layout comes from `%APPDATA%\V4CMovieMaster\manifest_template.json` (delete it to restore the
default). Strings can hold `{{tokens}}`: `display_title`, `title`, `year`, `imdb_id`, `duration`,
`video_N_url`, `video_N_quality`, `subtitle_N_url`, `subtitle_N_name`, `sources`, `textTracks`,
`manifest_url` and more. An entry whose `video_N` / `subtitle_N` doesn't exist for a movie is left
out.

### Notes

* Everything about a movie lives in its folder in the output directory (`package.json`, videos,
  `.vtt`s, manifest). A failed or cancelled encode never shows as ready.
* HDR tone mapping uses the bundled ffmpeg's `zscale`. ffmpeg builds come from
  [BtbN](https://github.com/BtbN/FFmpeg-Builds) (GPL; licence included).
* Made for Windows; it also runs on Linux with `python3 app.py`.

### Credits

Title font [Limelight](https://fonts.google.com/specimen/Limelight) by Sorkin Type Co (SIL OFL 1.1).
ffmpeg by [BtbN/FFmpeg-Builds](https://github.com/BtbN/FFmpeg-Builds), Tesseract builds by UB
Mannheim, installer by [Inno Setup](https://jrsoftware.org/isinfo.php).
