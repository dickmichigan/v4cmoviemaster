"""Movie metadata lookup via the OMDb API (IMDb data). Free key: https://www.omdbapi.com/apikey.aspx

Without a key, the title and year parsed from the filename are used.
"""

from __future__ import annotations

import re
from pathlib import Path

import requests

TIMEOUT = 20

# Words that typically start the "junk" part of a release filename.
_JUNK = re.compile(
    r"\b(2160p|1080p|720p|576p|480p|4k|uhd|hdr10?\+?|dv|dolby|bluray|blu-ray|bdrip|brrip|"
    r"web-?dl|webrip|web|hdtv|dvdrip|dvd|remux|x264|x265|h\.?264|h\.?265|hevc|avc|"
    r"aac\d?|ac3|dts(-hd)?|truehd|atmos|ddp?\d?|10bit|8bit|proper|repack|extended|"
    r"unrated|directors\.?cut|imax|multi|dubbed|subbed|internal|limited)\b",
    re.IGNORECASE,
)
_YEAR = re.compile(r"(?<![0-9])(19[0-9]{2}|20[0-9]{2})(?![0-9])")
_IMDB = re.compile(r"\btt\d{7,9}\b")


def parse_filename(path: str) -> dict:
    """'The.Matrix.1999.1080p.BluRay.x264.mkv' -> {'title': 'The Matrix', 'year': 1999}."""
    name = Path(path).stem
    imdb = _IMDB.search(name)
    name = _IMDB.sub(" ", name)
    name = re.sub(r"[\[\(\{][^\]\)\}]*(?:1080p|720p|2160p|x26[45]|web|bluray)[^\]\)\}]*[\]\)\}]", " ",
                  name, flags=re.I)
    name = re.sub(r"[._]+", " ", name)

    year = None
    years = list(_YEAR.finditer(name))
    # Use the last year that isn't at the very start (handles "2001 A Space Odyssey 1968").
    for m in reversed(years):
        if m.start() > 0:
            year = int(m.group(1))
            name = name[: m.start()]
            break
    junk = _JUNK.search(name)
    if junk and junk.start() > 0:
        name = name[: junk.start()]
    title = re.sub(r"[\[\]\(\)\{\}]", " ", name)
    title = re.sub(r"\s+-\s*$", "", title)
    title = re.sub(r"\s+", " ", title).strip(" -")
    return {"title": title or Path(path).stem, "year": year, "imdb_id": imdb.group(0) if imdb else None}


def empty_metadata(title: str, year) -> dict:
    return {
        "title": title, "original_title": title, "year": year, "imdb_id": None, "tmdb_id": None,
        "overview": "", "tagline": "", "genres": [], "rating": None, "content_rating": "",
        "release_date": "", "director": "", "cast": [], "poster_url": "", "backdrop_url": "",
        "source": "filename",
    }


class MetadataError(RuntimeError):
    pass


# --------------------------------------------------------------------------- OMDb
def omdb_lookup(key: str, title: str, year, imdb_id=None) -> dict:
    params = {"apikey": key, "plot": "full", "type": "movie"}
    if imdb_id:
        params["i"] = imdb_id
    else:
        params["t"] = title
        if year:
            params["y"] = year
    from .vault import redact
    try:                         # the key travels in the URL: keep it out of any error message
        r = requests.get("https://www.omdbapi.com/", params=params, timeout=TIMEOUT)
    except requests.RequestException as e:
        raise MetadataError(f"OMDb couldn't be reached: {redact(str(e), [key])}") from None
    if r.status_code == 401:
        raise MetadataError("OMDb rejected the API key (401).")
    if r.status_code >= 400:
        raise MetadataError(f"OMDb error {r.status_code}.")
    d = r.json()
    if d.get("Response") != "True":
        raise MetadataError(f'OMDb: {d.get("Error", "no match")} for "{title}".')

    def clean(v):
        return "" if v in (None, "N/A") else v

    yr = clean(d.get("Year", ""))[:4]
    try:
        rating = float(clean(d.get("imdbRating")) or 0) or None
    except ValueError:
        rating = None
    return {
        "title": clean(d.get("Title")) or title,
        "original_title": clean(d.get("Title")) or title,
        "year": int(yr) if yr.isdigit() else year,
        "imdb_id": clean(d.get("imdbID")) or None,
        "tmdb_id": None,
        "overview": clean(d.get("Plot")),
        "tagline": "",
        "genres": [g.strip() for g in clean(d.get("Genre")).split(",") if g.strip()],
        "rating": rating,
        "content_rating": clean(d.get("Rated")),
        "release_date": clean(d.get("Released")),
        "director": clean(d.get("Director")),
        "cast": [a.strip() for a in clean(d.get("Actors")).split(",") if a.strip()],
        "poster_url": clean(d.get("Poster")),
        "backdrop_url": "",
        "source": "omdb",
    }


def lookup(settings: dict, title: str, year, imdb_id=None) -> dict:
    key = settings.get("omdb_api_key", "").strip()
    if not key:
        raise MetadataError("No OMDb API key set (Settings → OMDb), so the title comes from the filename.")
    return omdb_lookup(key, title, year, imdb_id)


def slugify(text: str) -> str:
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE).strip().lower()
    return re.sub(r"[\s_-]+", "-", text).strip("-") or "movie"


def safe_name(text: str) -> str:
    """Make a string safe as a file/folder name on Windows and in URLs."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f#%&{}]', "", text)
    return re.sub(r"\s+", " ", text).strip(" .") or "movie"
