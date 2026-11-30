"""Movie metadata lookup.

* ``tmdb`` - The Movie Database. This is the source Plex's own movie agent
  uses, and it also returns the IMDb ID. Free API key: themoviedb.org -> Settings -> API.
* ``omdb`` - OMDb API, which serves IMDb data. Free key: omdbapi.com/apikey.aspx
* ``none`` - only use what can be parsed from the filename.
"""

from __future__ import annotations

import re
from pathlib import Path

import requests

TIMEOUT = 20
TMDB_IMG = "https://image.tmdb.org/t/p/original"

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


# --------------------------------------------------------------------------- TMDb
def _tmdb_request(key: str, path: str, params: dict) -> dict:
    headers = {"Accept": "application/json"}
    params = dict(params)
    if key.startswith("eyJ") or len(key) > 60:   # v4 read-access token (JWT)
        headers["Authorization"] = f"Bearer {key}"
    else:
        params["api_key"] = key
    r = requests.get(f"https://api.themoviedb.org/3{path}", params=params, headers=headers, timeout=TIMEOUT)
    if r.status_code == 401:
        raise MetadataError("TMDb rejected the API key (401).")
    r.raise_for_status()
    return r.json()


def tmdb_lookup(key: str, title: str, year, imdb_id=None, language="en-US") -> dict:
    movie_id = None
    if imdb_id:
        found = _tmdb_request(key, f"/find/{imdb_id}", {"external_source": "imdb_id"})
        if found.get("movie_results"):
            movie_id = found["movie_results"][0]["id"]
    if movie_id is None:
        params = {"query": title, "language": language, "include_adult": "false"}
        if year:
            params["year"] = year
        res = _tmdb_request(key, "/search/movie", params).get("results", [])
        if not res and year:  # year in filename is sometimes off by one
            params.pop("year")
            params["primary_release_year"] = ""
            res = _tmdb_request(key, "/search/movie", {k: v for k, v in params.items() if v}).get("results", [])
        if not res:
            raise MetadataError(f'No TMDb match for "{title}" ({year or "any year"}).')
        movie_id = res[0]["id"]

    d = _tmdb_request(key, f"/movie/{movie_id}",
                      {"language": language, "append_to_response": "credits,release_dates,external_ids"})
    country = language.split("-")[-1] if "-" in language else "US"
    cert = ""
    for rel in d.get("release_dates", {}).get("results", []):
        if rel.get("iso_3166_1") == country:
            for x in rel.get("release_dates", []):
                if x.get("certification"):
                    cert = x["certification"]
                    break
    crew = d.get("credits", {}).get("crew", [])
    rd = d.get("release_date") or ""
    return {
        "title": d.get("title") or title,
        "original_title": d.get("original_title") or d.get("title") or title,
        "year": int(rd[:4]) if rd[:4].isdigit() else year,
        "imdb_id": d.get("imdb_id") or d.get("external_ids", {}).get("imdb_id"),
        "tmdb_id": d.get("id"),
        "overview": d.get("overview") or "",
        "tagline": d.get("tagline") or "",
        "genres": [g["name"] for g in d.get("genres", [])],
        "rating": d.get("vote_average"),
        "content_rating": cert,
        "release_date": rd,
        "director": ", ".join(c["name"] for c in crew if c.get("job") == "Director"),
        "cast": [c["name"] for c in d.get("credits", {}).get("cast", [])[:10]],
        "poster_url": TMDB_IMG + d["poster_path"] if d.get("poster_path") else "",
        "backdrop_url": TMDB_IMG + d["backdrop_path"] if d.get("backdrop_path") else "",
        "source": "tmdb",
    }


# --------------------------------------------------------------------------- OMDb
def omdb_lookup(key: str, title: str, year, imdb_id=None) -> dict:
    params = {"apikey": key, "plot": "full", "type": "movie"}
    if imdb_id:
        params["i"] = imdb_id
    else:
        params["t"] = title
        if year:
            params["y"] = year
    r = requests.get("https://www.omdbapi.com/", params=params, timeout=TIMEOUT)
    if r.status_code == 401:
        raise MetadataError("OMDb rejected the API key (401).")
    r.raise_for_status()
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
    provider = settings.get("metadata_provider", "tmdb")
    if provider == "tmdb":
        key = settings.get("tmdb_api_key", "").strip()
        if not key:
            raise MetadataError("No TMDb API key set (Settings -> Metadata).")
        return tmdb_lookup(key, title, year, imdb_id, settings.get("metadata_language", "en-US"))
    if provider == "omdb":
        key = settings.get("omdb_api_key", "").strip()
        if not key:
            raise MetadataError("No OMDb API key set (Settings -> Metadata).")
        return omdb_lookup(key, title, year, imdb_id)
    return empty_metadata(title, year)


def slugify(text: str) -> str:
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE).strip().lower()
    return re.sub(r"[\s_-]+", "-", text).strip("-") or "movie"


def safe_name(text: str) -> str:
    """Make a string safe as a file/folder name on Windows and in URLs."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f#%&{}]', "", text)
    return re.sub(r"\s+", " ", text).strip(" .") or "movie"
