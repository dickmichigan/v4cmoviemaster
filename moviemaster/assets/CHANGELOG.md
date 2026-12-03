# Changelog

Newest first. The Updates tab in Settings shows this list.

## 1.2.3 (Punished Robert · 2026-12-03)

- **Browse folders in the server list**: folders that aren't movies show as folder cards. Double-click
  one to open it, and use the new ↑ button next to Server Folder to go back up. The folder you open
  becomes the server folder, as with Browse…, so uploads go there too.
- **"No JSON!" only on real movie folders**: the warning now shows only on folders that have videos
  or subtitles but no working manifest. Empty and other folders are no longer flagged.
- UI adjustments.

## 1.2.2 (Punished Robert · 2026-12-03)

- **Time left on cards**: encoding and uploading cards show about how long is left ("12m left"),
  next to the progress. It's hidden while paused.
- **Purge links when the cache can't be cleared**: deleting server files without a full-access API key
  now lists the CDN links of every deleted file, with a button to copy them all, so you can purge
  them yourself in the Bunny dashboard.
- **Copy icon**: movies saved as a copy at the duplicate question ("Title Year (2)") get a small
  icon next to their file name, on encode, upload and server cards.
- **Encrypt Filename for encodes moved to Settings → General** (the Upload tab keeps its own
  toggle).
- UI adjustments.

## 1.2.1 (Punished Robert · 2026-12-03)

- **Much faster uploads** to Bunny.net: uploads now run several times faster, close to uploading
  through the Bunny dashboard.
- **Subtitles from OpenSubtitles are synced to the movie's audio**: a download that's a second or two
  early or late, or drifts (made for a 25 fps release), is lined up with the dialogue automatically
  (Settings → OpenSubtitles → Sync, on by default).
- **Better OpenSubtitles matches**: subtitles made for the same frame rate, the same cut (not an
  Extended or Director's Cut) and a similar release (Blu-ray, WEB, DVD, release group) come first. If
  a download looks made for another cut, the next best match is tried.
- **"No JSON!" on server cards**: a server folder with videos (and subtitles) but no manifest can get
  one with a click. Handy after copying movies between storage zones or uploading them by hand.
- UI adjustments.

## 1.2.0 (Punished Robert · 2026-12-03)

- **Pause and resume** the encode and upload queues. While paused, the button turns process yellow
  and reads "Paused", throbbers turn into pause signs, and uploads show 0.0 speed.
- **Status dot and help bubble** replace the row of status pills: one glowing dot (green, yellow or
  red) in the top bar. Click it for a short bubble that says what's missing, with buttons to fix it;
  when everything is connected it lists each connection.
- **Key files**: export all your logins and API keys to one encrypted file, and import them again on
  another PC (Settings → Credentials, or drag the file onto the window). Settings → General can
  clear all local data.
- **Edit movies right on their cards**: rename a title with one click, change a stream's bitrate
  from its video pill, set audio channels and volume boost, and pick subtitle tracks inline.
  Right-click an edited pill to put it back to its default.
- **Rename movies** from their cards in the queue, the Upload list and the server list (the live
  manifest is renamed too).
- **Download a server movie** back to this PC to re-link it with a local copy.
- **Smarter metadata**: looser OMDb matching (typos, missing words, the year off by one, spelling
  and plural variants), checked as soon as a movie is added, with a metadata pill on each card.
  Renaming a card without metadata searches again.
- **Subtitles**: found in Subs folders and loose files, any text encoding is cleaned up, at most
  three are added automatically, and a red "no subs" pill shows when no track is chosen.
  OpenSubtitles is only searched automatically when the movie has a metadata match, and tracks
  downloaded from it show a small cloud.
- **Encode speed** box (Slow / Fast / Turbo) replaces the Fast Encoding toggle.
- Presets keep their own subtitle and one-stream setup, and every launch starts on the default
  preset.
- Upload tab cards show a plug when the same movie is on the server.
- The Encode tab's preview is narrower, can be resized, and starts hidden (the button next to the queue shows it).
- UI scale now works cleanly with Windows' display scale.
- More stable: fixed several crashes (adding videos, dragging cards, the subtitle pill), and a
  crash log is kept for hard crashes (code locations only, never settings or keys).
- UI adjustments.

## 1.1.4 (2026-12-02)

- Fixed issue where Robert would reach through the screen and grab users. Grab strength has been
  limited as a failsafe.

## 1.1.3 (2026-12-02)

- **Windows installer**: install V4C Movie Master like any other Windows app, with a Start menu
  entry, a desktop icon and an uninstaller (Settings → Apps). No admin rights needed.
- **Update on launch** (Settings → Updates, on by default): when a new version is out, the app
  updates itself as it starts, then opens. Switch it off to update only when you choose.
- The app checks for updates quietly in the background as it starts.
- UI adjustments.

## 1.1.2 (2026-12-02)

- The title in the top bar uses **Limelight** (SIL Open Font License, bundled with the app) in
  frosted, reflective bronze with a subtle drop shadow, the same in every colour scheme.
- **Evil mode** is now on by default (switched on once for existing settings; turning it off in
  Settings → Theme sticks).

## 1.1.1 (2026-12-02)

- New built-in theme: **Twilight**, Midnight with a gentle lavender lean (violet-navy greys and a
  periwinkle accent). Settings → Theme.

## 1.1.0 (2026-12-02)

- New **Updates** tab in Settings: this changelog, and a button that checks for a new version and
  installs it (the app restarts). When an update is waiting, a small up-arrow badge shows on the
  Settings tab until it's installed; nothing ever pops up by itself. Turn the badge off in
  Settings → General or Settings → Updates.
- Settings is now a tab next to Encode and Library, in two groups (the app's own settings, and the
  services and tools), with FFmpeg and Subtitle OCR sections.
- Encode Queue and Upload Queue, with a draggable queue line: everything above it runs, and the
  line turns green once something has finished (it stays grey if everything was skipped).
- Trash cans, redo arrows and a cancel X on every card; select several cards for a red
  "Delete selection" button (Encode, Library and the server list).
- "Already encoded" / "already on the server" questions get "Always" boxes; with a rule set in
  Settings → General you still get the question, with 30 seconds to choose yourself.
- Shrink Filename: short, vowel-less lowercase file names; the metadata keeps the full title.
- Upload speed on uploading cards (Mbps, or MB/s in Settings → General).
- New Basic preset (one 2400k stream, stereo audio, no subtitles); bitrates never exceed what the
  source has, and same-resolution streams are merged.
- The manifest's quality is always one of 2160 / 1080 / 720 / 480, the values the player accepts.
- Warns when a source file looks damaged.
- Server list: shows each movie's real title, turns red while a movie is being removed, finds
  files left by cancelled uploads, and removes empty folders. The upload log now sits under the
  server list.
- The taskbar button flashes when all work is done or a question is waiting.
- Themes: an editable colour palette, built-in schemes (Midnight is the default), UI scale, an
  optional Robert background, and a borderless window with a themed title bar.
- Smoother scrolling and drag and drop throughout; many layout and colour refinements.

## 1.0.0 (2026-12-01)

- First release: drop movies in, get web-ready MP4/H.264 + AAC files with WebVTT subtitles, and
  publish them to Bunny.net with a JSON manifest.
- Batch queue with a live conversion preview, and per-movie video, audio and subtitle streams you
  can edit inline.
- Subtitles: embedded and side-car subtitles converted to .vtt, OCR for picture subtitles (one-click
  Tesseract setup), and OpenSubtitles downloads.
- OMDb metadata for titles, years and posters.
- Library tab: encoded movies on this PC and the movies on your Bunny.net storage zone, a folder
  browser, saved logins, and safe removal from the server with CDN cache purging.
- Saved credentials are encrypted, and secrets are kept out of copy/paste, logs and errors.
- ffmpeg and ffprobe bundled with the Windows build; one-click desktop setup and an
  update-and-run script.
- Progress on the Windows taskbar button and in the tab badges.
