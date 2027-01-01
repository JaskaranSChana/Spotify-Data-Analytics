"""Public artist and track discovery; independent of imported listening history.

MusicBrainz supplies artist identities and recording metadata. ListenBrainz Radio supplies candidates
based on a single, explicitly selected artist. No accounts, audio, or listening
history are sent or retrieved by this module.
"""
from dataclasses import dataclass
import json
import threading
import time
from urllib.error import HTTPError, URLError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen
from uuid import UUID

USER_AGENT = "Soundprint/1.0 (https://github.com/JaskaranSChana/Spotify-Data-Analytics)"
MODES = {"Similar": "easy", "Balanced": "medium", "Explore": "hard"}
MAX_QUERY_LENGTH = 120
MAX_RESPONSE_BYTES = 1024 * 1024
MAX_ARTISTS = 8
MAX_TRACKS = 8
MAX_RECORDING_RESPONSE_BYTES = 4 * MAX_RESPONSE_BYTES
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

    @property
    def spotify_url(self):
        return _spotify_search(self.name)


@dataclass(frozen=True)
class Track:
    mbid: str
    title: str
    artist_credit: str

    @property
    def url(self):
        return f"https://musicbrainz.org/recording/{self.mbid}"

    @property
    def spotify_url(self):
        return _spotify_search(f"{self.title} {self.artist_credit}")


@dataclass(frozen=True)
class DiscoveryResult:
    artists: list[Artist]
    tracks: list[Track]
    track_notice: str = ""


def _spotify_search(query):
    # A search, not an invented Spotify track/artist ID or a claimed exact match.
    return "https://open.spotify.com/search/" + quote(query, safe="")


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


def _json_request(url, service, max_bytes=MAX_RESPONSE_BYTES):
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
                raw = response.read(max_bytes + 1)
        if len(raw) > max_bytes:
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


def _radio_candidates(seed_mbid, mode):
    """Collect artists and exact recording IDs in one ListenBrainz Radio request."""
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
    recordings = {}
    seed_recordings = set()
    # The response groups recordings by artist and includes the seed artist.
    # Keep only public IDs and names; do not fetch audio or user histories.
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
            recording = _mbid(row.get("recording_mbid"))
            if mbid == seed:
                if recording:
                    seed_recordings.add(recording)
                continue
            if mbid not in candidates:
                candidates[mbid] = Artist(mbid, name)
            if recording:
                # First usable recording per artist. The provider request asks for one.
                recordings.setdefault(mbid, recording)
    if nonempty and not usable:
        raise RecommendationError("ListenBrainz returned no usable artist identities. Try again later.")
    # Alphabetical order makes clear that these are suggestions, not a ranked score.
    artists = sorted(candidates.values(), key=lambda a: (a.name.casefold(), a.mbid))[:MAX_ARTISTS]
    recording_ids = list(dict.fromkeys(
        recordings[a.mbid] for a in artists
        if a.mbid in recordings and recordings[a.mbid] not in seed_recordings
    ))[:MAX_TRACKS]
    return artists, recording_ids


def similar_artists(seed_mbid, mode):
    """Return distinct, unranked artists, retaining the Stage 1 interface."""
    artists, _ = _radio_candidates(seed_mbid, mode)
    return artists


def _artist_credit(row):
    credits = row.get("artist-credit")
    if not isinstance(credits, list) or not credits:
        return ""
    parts = []
    for index, credit in enumerate(credits):
        if not isinstance(credit, dict):
            return ""
        artist = credit.get("artist")
        name = _text(credit.get("name")) or (
            _text(artist.get("name")) if isinstance(artist, dict) else ""
        )
        if not name:
            return ""
        parts.append(name)
        if index < len(credits) - 1:
            join = credit.get("joinphrase")
            parts.append(join if isinstance(join, str) and join else " & ")
    return _text("".join(parts))


def _recording_details(recording_ids):
    """Resolve only the radio's returned recording IDs using one bounded search."""
    valid = list(dict.fromkeys(mbid for value in recording_ids if (mbid := _mbid(value))))[:MAX_TRACKS]
    if not valid:
        return []
    # UUID validation above ensures that only literal IDs enter the search syntax.
    url = "https://musicbrainz.org/ws/2/recording/?" + urlencode({
        "query": " OR ".join(f'rid:"{mbid}"' for mbid in valid),
        "fmt": "json", "limit": len(valid),
    })
    data = _json_request(url, "MusicBrainz", max_bytes=MAX_RECORDING_RESPONSE_BYTES)
    rows = data.get("recordings")
    if not isinstance(rows, list):
        raise RecommendationError("MusicBrainz returned an unexpected recording list. Try again later.")
    allowed = set(valid)
    by_id = {}
    for row in rows:
        if not isinstance(row, dict):
            continue
        mbid = _mbid(row.get("id"))
        if mbid not in allowed or mbid in by_id:
            continue
        title, credit = _text(row.get("title")), _artist_credit(row)
        if title and credit:
            by_id[mbid] = Track(mbid, title, credit)
    # Different recordings of the same credited title can otherwise create duplicate
    # Spotify search destinations. Keep one and retain the identity of that recording.
    tracks, seen = [], set()
    for mbid in valid:
        track = by_id.get(mbid)
        if track:
            key = (track.title.casefold(), track.artist_credit.casefold())
            if key not in seen:
                tracks.append(track)
                seen.add(key)
    return sorted(tracks, key=lambda t: (t.artist_credit.casefold(), t.title.casefold(), t.mbid))


def discover(seed_mbid, mode):
    """Fetch artist suggestions and resolve related track details; preserve partial success."""
    artists, recording_ids = _radio_candidates(seed_mbid, mode)
    if not artists:
        return DiscoveryResult([], [])
    try:
        tracks = _recording_details(recording_ids)
    except RecommendationError as exc:
        return DiscoveryResult(artists, [], f"Song details are temporarily unavailable. {exc}")
    if not tracks:
        return DiscoveryResult(artists, [], "No song details were available for these artists. Try another preference or artist.")
    return DiscoveryResult(artists, tracks)
