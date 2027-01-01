"""Public artist discovery; independent of imported listening history.

MusicBrainz supplies artist identities. ListenBrainz Radio supplies candidates
based on a single, explicitly selected artist. No accounts, audio, or listening
history are sent or retrieved by this module.
"""
from dataclasses import dataclass
import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import urlencode
from urllib.request import Request, urlopen
from uuid import UUID

USER_AGENT = "Soundprint/1.0 (https://github.com/JaskaranSChana/Spotify-Data-Analytics)"
MODES = {"Similar": "easy", "Balanced": "medium", "Explore": "hard"}
MAX_QUERY_LENGTH = 120
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_ARTISTS = 8
_REQUEST_LOCK = threading.Lock()
_LAST_REQUEST = 0.0


class RecommendationError(Exception):
    """A safe, user-facing message when the service cannot return results."""


@dataclass(frozen=True)
class Artist:
    mbid: str
    name: str
    details: str = ""

    @property
    def url(self):
        return f"https://musicbrainz.org/artist/{self.mbid}"


def _mbid(value):
    if not isinstance(value, str):
        return None
    try:
        canonical = str(UUID(value))
        return canonical if value.lower() == canonical else None
    except ValueError:
        return None


def _text(value):
    # Remove control characters and bound labels before displaying public metadata.
    return " ".join(value.split())[:300] if isinstance(value, str) else ""


def _json_request(url, service):
    """Bound network use and avoid exposing remote error bodies or query text."""
    global _LAST_REQUEST
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    try:
        # Serialize calls in this app process and space them by at least one second
        # (MusicBrainz's public API limit). No cross-user query cache or retries.
        with _REQUEST_LOCK:
            delay = 1.05 - (time.monotonic() - _LAST_REQUEST)
            if delay > 0:
                time.sleep(delay)
            _LAST_REQUEST = time.monotonic()
            with urlopen(request, timeout=8) as response:
                raw = response.read(MAX_RESPONSE_BYTES + 1)
        if len(raw) > MAX_RESPONSE_BYTES:
            raise RecommendationError(f"{service} returned too much data. Try again later.")
        data = json.loads(raw)
    except HTTPError as exc:
        if exc.code == 429 or exc.code == 503:
            raise RecommendationError(f"{service} is busy or rate-limited. Wait a moment and try again.") from None
        raise RecommendationError(f"{service} could not complete the request. Try again later.") from None
    except (URLError, OSError, TimeoutError):
        raise RecommendationError(f"Could not reach {service}. Check your connection or try again later.") from None
    except (ValueError, UnicodeError, RecursionError):
        raise RecommendationError(f"{service} returned an unreadable response. Try again later.") from None
    if not isinstance(data, dict):
        raise RecommendationError(f"{service} returned an unexpected response. Try again later.")
    return data


def search_artists(name):
    """Search a manually entered artist name, not a user's history."""
    name = name.strip()
    if not name or len(name) > MAX_QUERY_LENGTH:
        raise RecommendationError(f"Enter an artist name of 1–{MAX_QUERY_LENGTH} characters.")
    # Quote the name as a literal phrase rather than accepting arbitrary Lucene syntax.
    phrase = name.replace("\\", "\\\\").replace('"', '\\"')
    url = "https://musicbrainz.org/ws/2/artist/?" + urlencode({
        "query": f'artist:"{phrase}"', "fmt": "json", "limit": 12,
    })
    data = _json_request(url, "MusicBrainz")
    rows = data.get("artists")
    if not isinstance(rows, list):
        raise RecommendationError("MusicBrainz returned an unexpected artist list. Try again later.")
    artists, seen = [], set()
    for row in rows:
        if not isinstance(row, dict):
            continue
        mbid, artist_name = _mbid(row.get("id")), _text(row.get("name"))
        if not mbid or not artist_name or mbid in seen:
            continue
        seen.add(mbid)
        details = " · ".join(dict.fromkeys(x for x in (
            _text(row.get("disambiguation")), _text(row.get("type")), _text(row.get("country")),
        ) if x))
        artists.append(Artist(mbid, artist_name, details))
    if rows and not artists:
        raise RecommendationError("MusicBrainz returned no usable artist identities. Try again later.")
    return artists


def similar_artists(seed_mbid, mode):
    """Return distinct, unranked artists from ListenBrainz Radio's candidate groups."""
    seed = _mbid(seed_mbid)
    if seed is None or mode not in MODES:
        raise RecommendationError("Choose a valid artist and discovery preference.")
    url = f"https://api.listenbrainz.org/1/lb-radio/artist/{seed}?" + urlencode({
        "mode": MODES[mode],
        "max_similar_artists": MAX_ARTISTS + 1,
        "max_recordings_per_artist": 1,
        "pop_begin": 0,
        "pop_end": 100,
    })
    data = _json_request(url, "ListenBrainz")
    candidates = {}
    # API returns a mapping of artists to lists of recording records, including
    # the seed. Only artist IDs and names are used; no recording content is used.
    if any(not isinstance(group, list) for group in data.values()):
        raise RecommendationError("ListenBrainz returned an unexpected artist list. Try again later.")
    nonempty = False
    usable = False
    for group in data.values():
        for row in group:
            nonempty = True
            if not isinstance(row, dict):
                continue
            mbid = _mbid(row.get("similar_artist_mbid"))
            name = _text(row.get("similar_artist_name"))
            if not mbid or not name:
                continue
            usable = True
            if mbid != seed and mbid not in candidates:
                candidates[mbid] = Artist(mbid, name)
    if nonempty and not usable:
        raise RecommendationError("ListenBrainz returned no usable artist identities. Try again later.")
    # Alphabetical order makes clear that these are suggestions, not a ranked score.
    return sorted(candidates.values(), key=lambda a: (a.name.casefold(), a.mbid))[:MAX_ARTISTS]
