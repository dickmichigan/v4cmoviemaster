"""JSON manifest generation.

The manifest is produced from an editable JSON *template*.  Any string value in
the template may contain ``{{token}}`` placeholders:

* A string that is *exactly* one token (e.g. ``"{{subtitles}}"``) is replaced by
  the token's native value - a number, list, object, null...
* A string that merely *contains* tokens (e.g. ``"Watch {{title}} now"``) gets
  the values interpolated as text.
* Unknown tokens are left untouched so typos are easy to spot.

* A list entry (e.g. one object in "sources") that uses a token with no value is
  dropped. So the template can list video_3_* or subtitle_2_* entries, and they only
  appear for movies that actually have a third video or a second subtitle track.

Run the app and open Settings -> JSON manifest to see the token list.
"""

from __future__ import annotations

import json
import re
from typing import Any

TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_\.]+)\s*\}\}")

DEFAULT_TEMPLATE = """{
  "title": "{{display_title}}",
  "duration": "{{duration}}",
  "sources": [
    {
      "url": "{{video_1_url}}",
      "contentType": "video/mp4",
      "quality": "{{video_1_quality}}"
    },
    {
      "url": "{{video_2_url}}",
      "contentType": "video/mp4",
      "quality": "{{video_2_quality}}"
    }
  ],
  "textTracks": [
    {
      "url": "{{subtitle_1_url}}",
      "contentType": "text/vtt",
      "name": "{{subtitle_1_name}}",
      "default": true
    }
  ]
}
"""

# Earlier built-in defaults. A saved template identical to one of these was never
# customised, so it is upgraded to the current default automatically.
LEGACY_DEFAULT_TEMPLATES = [
    """{
  "schema_version": 1,
  "id": "{{slug}}",
  "title": "{{title}}",
  "original_title": "{{original_title}}",
  "year": "{{year}}",
  "runtime": {
    "seconds": "{{runtime_seconds}}",
    "minutes": "{{runtime_minutes}}",
    "display": "{{runtime_hms}}"
  },
  "metadata": {
    "imdb_id": "{{imdb_id}}",
    "tmdb_id": "{{tmdb_id}}",
    "overview": "{{overview}}",
    "tagline": "{{tagline}}",
    "genres": "{{genres}}",
    "rating": "{{rating}}",
    "content_rating": "{{content_rating}}",
    "release_date": "{{release_date}}",
    "director": "{{director}}",
    "cast": "{{cast}}",
    "poster_url": "{{poster_url}}",
    "backdrop_url": "{{backdrop_url}}"
  },
  "sources": [
    {
      "label": "{{video_1_label}}",
      "url": "{{video_1_url}}",
      "width": "{{video_1_width}}",
      "height": "{{video_1_height}}",
      "size_bytes": "{{video_1_size}}",
      "type": "video/mp4"
    },
    {
      "label": "{{video_2_label}}",
      "url": "{{video_2_url}}",
      "width": "{{video_2_width}}",
      "height": "{{video_2_height}}",
      "size_bytes": "{{video_2_size}}",
      "type": "video/mp4"
    }
  ],
  "subtitles": "{{subtitles}}",
  "manifest_url": "{{manifest_url}}",
  "folder_url": "{{folder_url}}",
  "custom": {
    "category": "DUMMY_CATEGORY",
    "featured": false,
    "access_tier": "DUMMY_TIER",
    "notes": "Dummy fields - edit the manifest template in Settings to change this layout."
  },
  "generated_at": "{{generated_at}}",
  "generator": "V4C Movie Master"
}
""",
    """{
  "schema_version": 1,
  "id": "{{slug}}",
  "title": "{{title}}",
  "original_title": "{{original_title}}",
  "year": "{{year}}",
  "runtime": {
    "seconds": "{{runtime_seconds}}",
    "minutes": "{{runtime_minutes}}",
    "display": "{{runtime_hms}}"
  },
  "metadata": {
    "imdb_id": "{{imdb_id}}",
    "tmdb_id": "{{tmdb_id}}",
    "overview": "{{overview}}",
    "tagline": "{{tagline}}",
    "genres": "{{genres}}",
    "rating": "{{rating}}",
    "content_rating": "{{content_rating}}",
    "release_date": "{{release_date}}",
    "director": "{{director}}",
    "cast": "{{cast}}",
    "poster_url": "{{poster_url}}",
    "backdrop_url": "{{backdrop_url}}"
  },
  "sources": [
    {
      "label": "{{video_1_label}}",
      "url": "{{video_1_url}}",
      "width": "{{video_1_width}}",
      "height": "{{video_1_height}}",
      "size_bytes": "{{video_1_size}}",
      "bitrate_kbps": "{{video_1_bitrate_kbps}}",
      "type": "video/mp4"
    },
    {
      "label": "{{video_2_label}}",
      "url": "{{video_2_url}}",
      "width": "{{video_2_width}}",
      "height": "{{video_2_height}}",
      "size_bytes": "{{video_2_size}}",
      "bitrate_kbps": "{{video_2_bitrate_kbps}}",
      "type": "video/mp4"
    }
  ],
  "subtitles": "{{subtitles}}",
  "manifest_url": "{{manifest_url}}",
  "folder_url": "{{folder_url}}",
  "custom": {
    "category": "DUMMY_CATEGORY",
    "featured": false,
    "access_tier": "DUMMY_TIER",
    "notes": "Dummy fields - edit the manifest template in Settings to change this layout."
  },
  "generated_at": "{{generated_at}}",
  "generator": "V4C Movie Master"
}
""",
]


def _lookup(values: dict, key: str) -> Any:
    cur: Any = values
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(key)
    return cur


class _Missing(Exception):
    """A token inside a list entry has no value (e.g. video_3_url for a movie with two videos)."""


def _render(node: Any, values: dict, in_list: bool = False) -> Any:
    if isinstance(node, dict):
        return {k: _render(v, values, in_list) for k, v in node.items()}
    if isinstance(node, list):
        out = []
        for v in node:
            try:
                out.append(_render(v, values, True))
            except _Missing:
                pass          # stream not present in this movie: leave the entry out
        return out
    if isinstance(node, str):
        whole = TOKEN_RE.fullmatch(node.strip())
        if whole:
            try:
                return _lookup(values, whole.group(1))
            except KeyError:
                if in_list:
                    raise _Missing(whole.group(1))
                return node    # left visible so typos are easy to spot

        def sub(m: re.Match) -> str:
            try:
                v = _lookup(values, m.group(1))
            except KeyError:
                if in_list:
                    raise _Missing(m.group(1))
                return m.group(0)
            if v is None:
                return ""
            if isinstance(v, list):
                return ", ".join(map(str, v))
            if isinstance(v, dict):
                return json.dumps(v, ensure_ascii=False)
            return str(v)

        return TOKEN_RE.sub(sub, node)
    return node


def render_manifest(template_text: str, values: dict) -> dict:
    """Parse the template and substitute tokens. Raises ValueError on bad JSON."""
    try:
        template = json.loads(template_text)
    except json.JSONDecodeError as e:
        raise ValueError(f"Manifest template is not valid JSON: {e}") from e
    return _render(template, values)


def describe_tokens() -> str:
    return """Available tokens (use as "{{token}}"):

Movie:      display_title ("Uncle Buck (1989)"), title, original_title,
            year, slug, imdb_id, tmdb_id, overview, tagline, genres (list),
            rating, content_rating, release_date, director, cast (list),
            poster_url, backdrop_url, source_filename
Runtime:    duration (whole seconds, e.g. 5980), runtime_seconds (exact),
            runtime_minutes, runtime_hms ("01:39:40")
Videos:     video_N_url, video_N_quality (2160 / 1080 / 720 / 480 only), video_N_label,
            video_N_filename, video_N_size, video_N_width, video_N_height,
            video_N_bitrate_kbps   (N = 1, 2, …)
            sources: every video as {url, contentType, quality}
            videos: every video with all fields
Subtitles:  subtitle_N_url, subtitle_N_name ("English", "Spanish (Forced)"),
            subtitle_N_language ("eng"), subtitle_N_label, subtitle_N_filename,
            subtitle_N_default, subtitle_N_forced   (N = 1, 2, …)
            subtitle_1 is the main track: full (not forced) and in your
            preferred language when available.
            textTracks: every subtitle as {url, contentType, name, default}
            subtitles, subtitle_urls: every subtitle with all fields / URLs

A list entry using a video_N / subtitle_N token the movie doesn't have is
left out, so extra entries in the template are safe.
Locations:  folder_url, manifest_url, remote_folder
Other:      generated_at (ISO 8601 UTC)
"""
