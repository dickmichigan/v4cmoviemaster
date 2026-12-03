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
    """OMDb metadata for a movie: an exact title match first, then a looser search that copes with
    typos, a missing / extra word, punctuation or a year that's off by one (see fuzzy_match)."""
    key = settings.get("omdb_api_key", "").strip()
    if not key:
        raise MetadataError("No OMDb API key set (Settings → OMDb), so the title comes from the filename.")
    if imdb_id:
        return omdb_lookup(key, title, year, imdb_id)
    try:
        return omdb_lookup(key, title, year)
    except MetadataError as e:
        if not _not_found(e):
            raise                                  # a bad key / no connection: searching won't help
        first = e
    if year:
        try:
            return omdb_lookup(key, title, None)   # the right title, a wrong year in the file name
        except MetadataError as e:
            if not _not_found(e):
                raise
    best = fuzzy_match(key, title, year)
    if best is not None:
        return omdb_lookup(key, title, year, best)
    found = spelling_match(key, title, year)        # a typo inside a word: try likely corrections
    if found is None:
        raise first
    return found


# --------------------------------------------------------------------------- loose matching
_STOP = {"the", "a", "an", "and", "of", "in", "on", "to", "for", "with", "at", "by", "from", "part", "movie"}
MATCH_THRESHOLD = 0.72                  # how alike (0..1) a search result must be to be taken
SEARCH_LIMIT = 4                        # OMDb searches per lookup, at most (the free key allows 1000 a day)


def _not_found(e: Exception) -> bool:
    msg = str(e).lower()
    return "not found" in msg or "no match" in msg or "too many results" in msg


def _plain(t: str) -> str:
    """Lower case, no accents or punctuation, "&" as "and"."""
    import unicodedata
    t = unicodedata.normalize("NFKD", str(t)).encode("ascii", "ignore").decode()
    t = t.lower().replace("&", " and ")
    return re.sub(r"[^a-z0-9]+", " ", t).strip()


def _norm(t: str) -> str:
    """``_plain``, with a leading "the"/"a"/"an" dropped."""
    return re.sub(r"^(the|a|an) ", "", _plain(t))


def _words(t: str) -> list[str]:
    return [w for w in _norm(t).split() if w not in _STOP and len(w) >= 2]


def title_score(query: str, year, cand_title: str, cand_year) -> float:
    """How alike a search result is to what was asked for, about 0..1 (+/- a little for the year).
    Words are compared one by one with typos allowed ("Redemtion" ~ "Redemption"); a word that has
    no counterpart on the other side (missing or extra) counts against it."""
    from difflib import SequenceMatcher
    a, b = _norm(query), _norm(cand_title)
    if not a or not b:
        return 0.0
    whole = SequenceMatcher(None, a, b).ratio()
    wa, wb = _words(query) or a.split(), _words(cand_title) or b.split()

    def alike(x, y):
        return x == y or (min(len(x), len(y)) >= 4 and SequenceMatcher(None, x, y).ratio() >= 0.8)
    hits = sum(any(alike(x, y) for y in wb) for x in wa) + sum(any(alike(y, x) for x in wa) for y in wb)
    words = hits / (len(wa) + len(wb))
    score = max(words, whole if whole >= 0.85 else 0.0)   # the whole string only when it's very close
    try:
        cy = int(str(cand_year)[:4])
    except (TypeError, ValueError):
        cy = None
    if year and cy:
        d = abs(int(year) - cy)
        score += 0.06 if d == 0 else 0.03 if d == 1 else -0.25 if d > 3 else -0.05
    return score


def _queries(title: str) -> list[str]:
    """Search words to try: the whole title, then single words, longest first (a typo in one word
    then doesn't sink the others)."""
    words = [w for w in _norm(title).split() if w not in _STOP and len(w) >= 3]
    out = [_norm(title)] + sorted(dict.fromkeys(words), key=len, reverse=True)
    seen, res = set(), []
    for q in out:
        if q and q not in seen:
            seen.add(q)
            res.append(q)
    return res[:SEARCH_LIMIT]


# ---- spelling variants: a few likely corrections of the title's words, looked up in one batch
# A typo usually brings in letter runs English rarely has ("godfahter": "fah", "aht"); the
# corrected word swaps them for common ones ("godfather": "fat", "ath"). Candidates are the
# one-slip edits of each word, ranked by how much more English they look, minus a cost for
# the kind of slip (a swap or a doubled letter is cheaper than a stray or missing letter).
SPELLING_VARIANTS = 8                   # titles tried when nothing else matched
SPELLING_WAVE = 2                       # of those, looked up at the same time (stops at the first match)
PLURAL_VARIANTS = 2                     # of those, ones with an "s" added or dropped
PLAUSIBLE_WORD = 3.0                    # _english() score above which a word looks correctly spelled
_LETTERS = "abcdefghijklmnopqrstuvwxyz"
_VOWELS = "aeiou"


def _english(word: str) -> float:
    """How English-like ``word`` looks: the average commonness of its letter trios, pulled down
    by its rarest one."""
    from .trigrams import TRIGRAM_LEVEL
    w = "^" + word + "$"
    levels = [TRIGRAM_LEVEL.get(w[i:i + 3], -4) for i in range(len(w) - 2)]
    return sum(levels) / len(levels) + 0.3 * min(levels)


def _edits(w: str) -> dict[str, float]:
    """The one-slip typos of ``w``, undone, each with a cost for how unlikely that slip is."""
    out: dict[str, float] = {}

    def add(v, cost):
        if v != w and out.get(v, 99) > cost:
            out[v] = cost
    for i in range(len(w) - 1):
        add(w[:i] + w[i + 1] + w[i] + w[i + 2:], 0)                 # two letters swapped
    for i in range(len(w) + 1):
        for c in _LETTERS:                                           # a letter left out
            add(w[:i] + c + w[i:], 0.5 if c in _VOWELS or (i and w[i - 1] == c) else 1)
    for i, ch in enumerate(w):
        add(w[:i] + w[i + 1:], 0.3 if i and w[i - 1] == ch else 1)   # a stray letter
        for c in _LETTERS:                                           # a wrong letter
            add(w[:i] + c + w[i + 1:], 0.5 if ch in _VOWELS and c in _VOWELS else 1.2)
    return out


def _plurals(words: list[str]) -> list[str]:
    """Titles with one word's plural "s" added or dropped, last word first (the usual slip)."""
    out = []
    for n in range(len(words) - 1, -1, -1):
        w = words[n]
        if len(w) < 3 or w in _STOP or w.isdigit() or (len(w) > 4 and _english(w) < PLAUSIBLE_WORD):
            continue                    # (a garbled word's slip is the spelling, not the "s")
        v = w[:-1] if w.endswith("s") and not w.endswith("ss") else w + "s"
        out.append(" ".join(words[:n] + [v] + words[n + 1:]))
    return out


def spelling_variants(title: str, limit: int = SPELLING_VARIANTS) -> list[str]:
    """Up to ``limit`` versions of ``title`` with one word changed: a couple with a plural "s"
    added or dropped, then the likeliest single-typo corrections."""
    words = _plain(title).split()
    out = _plurals(words)[:min(PLURAL_VARIANTS, limit)]
    cands = []
    for n, w in enumerate(words):
        if len(w) < 4 or w in _STOP or w.isdigit():
            continue
        base = _english(w)
        for v, cost in _edits(w).items():
            gain = _english(v) - base - 1.5 * cost
            if gain > 0:
                cands.append((gain, " ".join(words[:n] + [v] + words[n + 1:])))
    cands.sort(key=lambda c: -c[0])
    for _g, t in cands:
        if len(out) >= limit:
            break
        if t not in out:
            out.append(t)
    return out


def spelling_match(key: str, title: str, year) -> dict | None:
    """Look the spelling variants up on OMDb, likeliest first, a couple at a time (quick, but
    without spending requests past the first match); the first close hit, or None."""
    from concurrent.futures import ThreadPoolExecutor
    variants = spelling_variants(title)

    def get(t):
        try:
            return omdb_lookup(key, t, None)
        except MetadataError:
            return None
    with ThreadPoolExecutor(max_workers=SPELLING_WAVE) as ex:
        for i in range(0, len(variants), SPELLING_WAVE):
            hits = [m for m in ex.map(get, variants[i:i + SPELLING_WAVE]) if m]
            best = max(hits, key=lambda m: title_score(title, year, m["title"], m.get("year")), default=None)
            if best is not None and title_score(title, year, best["title"], best.get("year")) >= MATCH_THRESHOLD:
                return best
    return None


def omdb_search(key: str, query: str) -> list[dict]:
    """OMDb's keyword search (movies): [{"Title", "Year", "imdbID"}...], [] when nothing matches."""
    from .vault import redact
    try:
        r = requests.get("https://www.omdbapi.com/", params={"apikey": key, "s": query, "type": "movie"},
                         timeout=TIMEOUT)
    except requests.RequestException as e:
        raise MetadataError(f"OMDb couldn't be reached: {redact(str(e), [key])}") from None
    if r.status_code == 401:
        raise MetadataError("OMDb rejected the API key (401).")
    if r.status_code >= 400:
        return []
    d = r.json()
    return d.get("Search") or [] if d.get("Response") == "True" else []


def fuzzy_match(key: str, title: str, year) -> str | None:
    """The IMDb id of the closest OMDb search result for ``title`` (and ``year``), or None when
    nothing is close enough."""
    best, best_score = None, 0.0
    for q in _queries(title):
        for c in omdb_search(key, q):
            sc = title_score(title, year, c.get("Title", ""), c.get("Year"))
            if sc > best_score and c.get("imdbID"):
                best, best_score = c["imdbID"], sc
        if best_score >= MATCH_THRESHOLD:
            break                                  # a match: no more searches (they cost requests)
    return best if best_score >= MATCH_THRESHOLD else None


def slugify(text: str) -> str:
    text = re.sub(r"[^\w\s-]", "", text, flags=re.UNICODE).strip().lower()
    return re.sub(r"[\s_-]+", "-", text).strip("-") or "movie"


def safe_name(text: str) -> str:
    """Make a string safe as a file/folder name on Windows and in URLs."""
    text = re.sub(r'[<>:"/\\|?*\x00-\x1f#%&{}]', "", text)
    return re.sub(r"\s+", " ", text).strip(" .") or "movie"
