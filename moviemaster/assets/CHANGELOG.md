# Changelog

Newest first. The Updates tab in Settings shows this list.

## 1.1.7 (2026-12-02)

- Title: larger, with a calmer gradient and a slightly cooler bronze that leans toward silver.

## 1.1.6 (2026-12-02)

- The app checks for updates on startup, quietly in the background a moment after the window opens
  (no slowdown, no popups): Settings → Updates shows the result straight away, and the badge appears
  if it's switched on.

## 1.1.5 (2026-12-02)

- Title: the bronze is a touch darker and less saturated.

## 1.1.4 (2026-12-02)

- Title: even calmer bronze bands, with a little more warmth back in the colour.

## 1.1.3 (2026-12-02)

- Softer title: the bronze gradient is calmer and a little less saturated.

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
