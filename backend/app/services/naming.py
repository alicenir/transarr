"""What a video is, read from its file and folder names: "Tulsa.King.S03E01.1080p.mkv" is Tulsa King, season 3, episode 1.

Pure text work, no disk and no database. Nothing is guessed that the name doesn't say: a name that can't be read
gives a reason instead, and a person types the right one.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, replace
from datetime import date
from pathlib import PurePosixPath

#: folders that never hold a title of their own; the second set only counts inside another folder, as a title can have that name
NEVER = {"@eadir", "@recycle", "#recycle", "$recycle.bin", "lost+found", "system volume information", "bdmv", "video_ts", "certificate", "incomplete", "__macosx"}
EXTRAS = {"extras", "extra", "featurettes", "featurette", "behind the scenes", "deleted scenes", "interviews", "scenes", "shorts", "trailers", "trailer",
          "sample", "samples", "other", "others", "bonus", "subs", "subtitles"}
_EXTRA_FILE = re.compile(r"(?:^|[ ._-])sample$|^sample[ ._-]|-(?:trailer|featurette|behindthescenes|deleted|interview|scene|short|other)$|(?:^|[ ._])trailer\d?$", re.I)

_SXXEXX = re.compile(r"(?<![a-z0-9])s(\d{1,4})[ ._-]*e(\d{1,4})(?:(?:[ ._]*-[ ._]*e?|[ ._]*e)(\d{1,4})(?!\d|p\b))?(?![a-z0-9])", re.I)
_NXN = re.compile(r"(?<![a-z0-9])(\d{1,2})x(\d{2,3})(?:-(?:\d{1,2}x)?(\d{2,3}))?(?![a-z0-9])", re.I)
_WORDS = re.compile(r"season[ ._-]*(\d{1,3})[ ._,-]*(?:episode|ep)[ ._-]*(\d{1,4})(?!\d)", re.I)
_DAILY = re.compile(r"(?<!\d)((?:19|20)\d{2})[ ._-](0[1-9]|1[0-2])[ ._-](0[1-9]|[12]\d|3[01])(?!\d)")
#: without a season in the name, only inside a season folder or a folder of shows
_EPISODE = re.compile(r"(?<![a-z])(?:episode|ep|e|פרק)[ ._-]*(\d{1,4})(?![0-9a-z])", re.I)
_LEADING = re.compile(r"^(\d{1,3})(?=$|[ ._-])")
_ABSOLUTE = re.compile(r"[ _]-[ _](\d{1,4})(?:v\d)?(?=$|[ ._\[(-])")
_SEASON_DIR = re.compile(r"^(?:season|series|staffel|saison|temporada|עונה|s)[ ._-]*(\d{1,4})$", re.I)
_SEASON_IN_NAME = re.compile(r"(?<![a-z0-9])(?:s\d{1,2}(?:[ ._]*-[ ._]*s?\d{1,2})?|season[ ._-]*\d{1,2}|complete)(?![a-z0-9]).*$", re.I)

_TAG = re.compile(
    r"(?<![a-z0-9])(?:\d{3,4}[pi]|[48]k|uhd|hdr(?:10)?\+?|dolby|blu-?ray|b[dr]-?rip|bdremux|remux|web-?dl|web-?rip|web(?=[ ._-]+(?:h|x)?[ ._-]?26)|hdtv|pdtv|dvd-?(?:rip|scr|r|\d)?|hd-?rip|hdcam|telesync"
    r"|[xh][ ._]?26[45]|hevc|avc|xvid|divx|av1|10-?bit|aac|ac3|e-?ac-?3|ddp?\d|dts|truehd|atmos|flac|proper|repack|internal|extended|unrated|uncut|remastered"
    r"|director'?s[ ._]cut|theatrical|imax|multi|dual[ ._-]audio|limited|amzn|nf|dsnp|hmax|atvp|hulu)(?![a-z0-9])", re.I)
_YEAR = re.compile(r"(?<!\d)((?:19|20)\d{2})(?!\d)")
_YEAR_IN_BRACKETS = re.compile(r"[(\[]((?:19|20)\d{2})[)\]]")
_IDS = re.compile(r"[\[{(](tmdb|tvdb|imdb)(?:id)?[-= ](tt\d+|\d+)[\]})]", re.I)
_SITE = re.compile(r"^\s*(?:\[[^\]]*\]|www\.[\w-]+(?:\.[a-z]{2,6})+)[\s._-]*", re.I)
_GENERIC = {"movie", "movies", "film", "films", "video", "videos", "title", "untitled", "new", "download", "downloads", "disc", "disk", "cd", "part", "main", "index", "stream", "season", "episode",
            "tv", "tv shows", "tvshows", "tv series", "shows", "series", "media", "library", "anime", "kids", "torrents", "complete", "completed"}
_SMALL = {"a", "an", "and", "as", "at", "but", "by", "for", "in", "of", "on", "or", "the", "to", "vs", "with"}


@dataclass(frozen=True)
class Named:
    kind: str  # "movie" or "episode"
    title: str
    year: int | None = None
    season: int | None = None
    episode: int | None = None
    last_episode: int | None = None  # one file with several episodes
    episode_title: str | None = None
    air_date: str | None = None
    ids: tuple[tuple[str, str], ...] = ()  # ("tmdb", "603") when a name carries one

    @property
    def key(self) -> str:
        return key_of(self.title, self.year)


class Unreadable(ValueError):
    """The name doesn't say what this is. The message is for a person; `needs` is what they have to fill in."""

    def __init__(self, needs: str, message: str):
        super().__init__(message)
        self.needs = needs  # "show", "episode", "movie" or "kind"


def norm(title: str) -> str:
    """Two spellings of one title: "Mission: Impossible" and "mission.impossible"."""
    t = re.sub(r"['’`]", "", title.casefold().replace("&", " and "))
    return " ".join(re.sub(r"[\W_]+", " ", t).split())


def key_of(title: str, year: int | None) -> str:
    return f"{norm(title)}|{year or ''}"


def skip_dir(name: str, inside: bool) -> bool:
    low = name.lower()
    return low.startswith((".", "_unpack", "_failed")) or low in NEVER or (inside and low in EXTRAS)


def skip_file(stem: str) -> bool:
    return stem.startswith((".", "~")) or bool(_EXTRA_FILE.search(stem))


# ------------------------------------------------------------------ text
def tidy(text: str) -> str:
    """Dots and underscores to spaces, brackets and loose ends gone."""
    t = _IDS.sub(" ", text)
    t = re.sub(r"\[[^\]]*\]|\{[^}]*\}", " ", t).replace("_", " ")
    if " " not in t.strip():
        t = t.replace(".", " ")
    t = re.sub(r"\(\s*\)", " ", t)
    t = re.sub(r"(?<!\w)(?:\w ){2,}\w(?!\w)", _initials, " ".join(t.split()))
    t = re.sub(r"^[\s\-–.,(\[]+|[\s\-–,(\[]+$", "", t)
    return _capitals(t) if t == t.lower() else t


def _initials(m: re.Match) -> str:
    """"S W A T" was "S.W.A.T" before the dots became spaces. "1 2 3" was not."""
    s = m.group()
    return s.replace(" ", ".") if s.replace(" ", "").isalpha() and s == s.upper() else s


def _capitals(t: str) -> str:
    words = t.split(" ")
    return " ".join(w if i and w in _SMALL else w[:1].upper() + w[1:] for i, w in enumerate(words))


def _known_year(text: str, now: int) -> re.Match | None:
    """The year a title came out: the last one before the technical part, never the first word ("2012", "1917")."""
    if m := [m for m in _YEAR_IN_BRACKETS.finditer(text) if int(m.group(1)) <= now + 1]:
        return m[-1]
    tag = _TAG.search(text)
    end = tag.start() if tag and tag.start() else len(text)
    found = [m for m in _YEAR.finditer(text, 0, end) if int(m.group(1)) <= now + 1 and re.search(r"\w", text[: m.start()])]
    return found[-1] if found else None


def _title_year(text: str, now: int) -> tuple[str, int | None]:
    text = _SITE.sub("", text)
    if y := _known_year(text, now):
        if title := tidy(text[: y.start()]):
            return title, int(y.group(1))
    tag = _TAG.search(text)
    return tidy(text[: tag.start()] if tag and tag.start() else text), None


def _says_little(title: str, numbers: bool = False) -> bool:
    """"movie", "00001", "a1b2c3d4e5f6": a name nobody would call the title. `numbers`: "24" and "1917" are fine here."""
    n = norm(title)
    if not n or n in _GENERIC or not (numbers or re.search(r"[^\W\d_]", n)):
        return True
    return " " not in n and len(n) >= 10 and sum(c.isdigit() for c in n) >= 3 and not re.search(r"[^\W\d_]{5,}", n)


def _ids(*names: str) -> tuple[tuple[str, str], ...]:
    out: dict[str, str] = {}
    for n in names:
        for kind, value in _IDS.findall(n):
            out.setdefault(kind.lower(), value)
    return tuple(out.items())


# ------------------------------------------------------------------ episodes
@dataclass(frozen=True)
class _Mark:
    season: int
    episode: int
    last: int | None
    start: int
    end: int
    air_date: str | None = None


def _mark(stem: str, season_dir: int | None, shows_only: bool) -> _Mark | None:
    for rx in (_SXXEXX, _NXN, _WORDS):
        if m := rx.search(stem):
            last = int(m.group(3)) if rx is not _WORDS and m.group(3) else None
            first = int(m.group(2))
            return _Mark(int(m.group(1)), first, last if last and last > first else None, m.start(), m.end())
    if season_dir is not None:
        clean = _SITE.sub("", stem)
        cut = len(stem) - len(clean)
        for rx in (_EPISODE, _LEADING, _ABSOLUTE):
            if m := rx.search(clean):
                return _Mark(season_dir, int(m.group(1)), None, cut + m.start(), cut + m.end())
    if (shows_only or season_dir is not None) and (m := _DAILY.search(stem)):
        y, mo, d = (int(x) for x in m.groups())
        try:
            return _Mark(y, mo * 100 + d, None, m.start(), m.end(), date(y, mo, d).isoformat())
        except ValueError:
            return None
    if shows_only:
        for rx in (_ABSOLUTE, _EPISODE):
            if m := rx.search(stem):
                return _Mark(1, int(m.group(1)), None, m.start(), m.end())
    return None


def _episode(stem: str, dirs: list[str], root: str, mark: _Mark, now: int) -> Named:
    title, year = _title_year(stem[: mark.start], now)
    # the folder of the show is the nearest one that isn't a season
    seasons = 0
    folder = None
    for d in reversed(dirs):
        if _season_of(d) is not None:
            seasons += 1
            continue
        folder = d
        break
    f_title, f_year = _title_year(_SEASON_IN_NAME.sub("", folder), now) if folder else ("", None)
    if folder is None and not title:
        f_title, f_year = _title_year(_SEASON_IN_NAME.sub("", root), now)
    a, b = norm(title), norm(f_title)
    alike = bool(a and b) and (a == b or a.startswith(b + " ") or b.startswith(a + " "))
    if b and (seasons or not a or alike or f_year) and not _says_little(f_title, numbers=True):
        title, year = f_title, f_year or (year if alike else None)
    if _says_little(title, numbers=True):
        raise Unreadable("show", "The name says which episode it is, but not of which show.")
    after = stem[mark.end:]
    tag = _TAG.search(after)
    name = tidy(after[: tag.start()] if tag else after)
    return Named("episode", title, year, mark.season, mark.episode, mark.last, name if re.search(r"[^\W\d_]{2}", name) and not re.search(r"[A-Za-z0-9]-[A-Z0-9]{2,}$", name) else None,
                 mark.air_date, _ids(stem, *dirs))


def _season_of(folder: str) -> int | None:
    if folder.strip().lower() in ("specials", "special"):
        return 0
    m = _SEASON_DIR.match(folder.strip())
    return int(m.group(1)) if m else None


# ------------------------------------------------------------------ movies
def _movie(stem: str, dirs: list[str], now: int) -> Named:
    title, year = _title_year(stem, now)
    f_title, f_year = _title_year(dirs[-1], now) if dirs else ("", None)
    a, b = norm(title), norm(f_title)
    alike = bool(a and b) and (a == b or a.startswith(b) or b.startswith(a))
    if b and f_year and not _says_little(f_title, numbers=True) and (not year or (alike and year == f_year)):
        title, year = f_title, f_year  # "Movie (2020)/movie.mkv"; the folder also keeps commas and colons
    elif _says_little(title) and not year:
        if not b or _says_little(f_title):
            raise Unreadable("movie", "The name doesn't say which movie it is.")
        title = f_title
    return Named("movie", title, year, ids=_ids(stem, *dirs[-1:]))


def read(relative: str, kind: str, root: str = "", now: int | None = None) -> Named:
    """`relative` is the path under the folder a person picked, `kind` what they said it holds: movies, shows or mixed."""
    now = now or date.today().year
    p = PurePosixPath(relative.replace("\\", "/"))
    dirs = list(p.parts[:-1])
    season_dir = _season_of(dirs[-1]) if dirs else _season_of(root)
    mark = _mark(p.stem, season_dir if kind != "movies" else None, kind == "shows")
    if mark and kind != "movies":
        return _episode(p.stem, dirs, root, mark, now)
    if kind == "shows":
        raise Unreadable("episode", "The name doesn't say which season and episode it is.")
    if mark:
        raise Unreadable("kind", "This looks like an episode of a show, and the folder was added as movies.")
    return _movie(p.stem, dirs, now)


def numbers(relative: str, root: str = "") -> tuple[int, int, int | None] | None:
    """Season, episode and last episode, for a file whose show a person named."""
    p = PurePosixPath(relative.replace("\\", "/"))
    m = _mark(p.stem, _season_of(p.parts[-2]) if len(p.parts) > 1 else _season_of(root), True)
    return (m.season, m.episode, m.last) if m else None


def show_folder(relative: str) -> str | None:
    """The show's own folder, under the one a person picked. None when its episodes lie loose in it."""
    dirs = PurePosixPath(relative.replace("\\", "/")).parts[:-1]
    while dirs and _season_of(dirs[-1]) is not None:
        dirs = dirs[:-1]
    return "/".join(dirs) or None


def one_year(names: list[Named]) -> list[Named]:
    """Episodes that leave the year out belong to the same show as those that say it, when there is only one such year."""
    years: dict[str, set[int]] = {}
    for n in names:
        if n.kind == "episode" and n.year:
            years.setdefault(norm(n.title), set()).add(n.year)
    out = []
    for n in names:
        known = years.get(norm(n.title), set())
        out.append(replace(n, year=next(iter(known))) if n.kind == "episode" and not n.year and len(known) == 1 else n)
    return out
