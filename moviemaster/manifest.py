"""JSON manifest generation.

The manifest is produced from an editable JSON *template*.  Any string value in
the template may contain ``{{token}}`` placeholders:

* A string that is *exactly* one token (e.g. ``"{{subtitles}}"``) is replaced by
  the token's native value - a number, list, object, null...
* A string that merely *contains* tokens (e.g. ``"Watch {{title}} now"``) gets
  the values interpolated as text.
* Unknown tokens are left untouched so typos are easy to spot.

Run the app and open Settings -> Manifest template to see the token list.
"""

from __future__ import annotations

import json
import re
from typing import Any

TOKEN_RE = re.compile(r"\{\{\s*([a-zA-Z0-9_\.]+)\s*\}\}")

DEFAULT_TEMPLATE = """{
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
"""


def _lookup(values: dict, key: str) -> Any:
    cur: Any = values
    for part in key.split("."):
        if isinstance(cur, dict) and part in cur:
            cur = cur[part]
        else:
            raise KeyError(key)
    return cur


def _render(node: Any, values: dict) -> Any:
    if isinstance(node, dict):
        return {k: _render(v, values) for k, v in node.items()}
    if isinstance(node, list):
        return [_render(v, values) for v in node]
    if isinstance(node, str):
        whole = TOKEN_RE.fullmatch(node.strip())
        if whole:
            try:
                return _lookup(values, whole.group(1))
            except KeyError:
                return node

        def sub(m: re.Match) -> str:
            try:
                v = _lookup(values, m.group(1))
            except KeyError:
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

Movie:      title, original_title, year, slug, imdb_id, tmdb_id, overview,
            tagline, genres (list), rating, content_rating, release_date,
            director, cast (list), poster_url, backdrop_url, source_filename
Runtime:    runtime_seconds (float), runtime_minutes (int), runtime_hms ("01:52:33")
Videos:     video_1_url, video_1_label, video_1_filename, video_1_size,
            video_1_width, video_1_height, video_1_bitrate_kbps  (same for video_2_*)
            videos (list of {label, url, filename, size_bytes, width, height, bitrate_kbps})
Subtitles:  subtitles (list of {language, label, url, filename, default, forced})
            subtitle_urls (list of strings)
Locations:  folder_url, manifest_url, remote_folder
Other:      generated_at (ISO 8601 UTC)
"""
