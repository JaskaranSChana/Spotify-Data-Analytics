"""Public artist and track discovery; independent of imported listening history.

MusicBrainz supplies artist identities. ListenBrainz Radio supplies candidates
based on a single, explicitly selected artist. Recording details come from
ListenBrainz's bulk metadata API, with MusicBrainz as a fallback. No accounts, audio, or raw listening history are sent or retrieved.
Personalized discovery combines explicitly approved artist IDs; listening weights
and already-heard names are used locally only.
"""
from collections import OrderedDict
from dataclasses import dataclass
from math import isfinite
from unicodedata import normalize
from email.utils import parsedate_to_datetime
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
_MAX_ATTEMPTS = 3
_MAX_RETRY_WAIT = 5.0
_RETRY_NOT_BEFORE = {}
_CACHE_LOCK = threading.Lock()
_TRACK_CACHE = OrderedDict()
_CACHE_TTL = 24 * 60 * 60
_CACHE_CAPACITY = 512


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
    pending_recording_ids: tuple[str, ...] = ()


@dataclass(frozen=True)
class TrackLoad:
    tracks: list[Track]
    pending_recording_ids: tuple[str, ...] = ()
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


def _retry_after(headers):
    """Parse either HTTP Retry-After format without shortening a server's wait."""
    value = headers.get("Retry-After") if headers else None
    if not value:
        return 0.0
    try:
        return float(max(0, int(value)))
    except (ValueError, OverflowError):
        try:
            return max(0.0, parsedate_to_datetime(value).timestamp() - time.time())
        except (ValueError, TypeError, OverflowError, OSError):
            return 0.0


def _listenbrainz_reset_wait(headers, rate_limited=False):
    """Respect ListenBrainz's advertised remaining quota and reset time."""
    if not headers:
        return 0.0
    try:
        if not rate_limited and int(headers.get("X-RateLimit-Remaining", "1")) > 0:
            return 0.0
        relative = headers.get("X-RateLimit-Reset-In")
        if relative is not None:
            return float(max(0, int(relative)))
        absolute = headers.get("X-RateLimit-Reset")
        return max(0.0, int(absolute) - time.time()) if absolute is not None else 0.0
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _json_request(url, service, max_bytes=MAX_RESPONSE_BYTES, max_attempts=_MAX_ATTEMPTS):
    """Bound retries, serialize requests, and respect a shared provider cooldown."""
    global _LAST_REQUEST
    request = Request(url, headers={"User-Agent": USER_AGENT, "Accept": "application/json"})
    for attempt in range(max_attempts):
        retry_delay = 2.0 ** (attempt + 1)
        with _REQUEST_LOCK:
            # MusicBrainz limits traffic by source IP; this protects this process.
            now = time.monotonic()
            cooldown = _RETRY_NOT_BEFORE.get(service, 0.0) - now
            if cooldown > _MAX_RETRY_WAIT:
                raise RecommendationError(f"{service} is busy or rate-limited. Wait a moment and try again.")
            delay = max(0.0, 1.05 - (now - _LAST_REQUEST), cooldown)
            if delay:
                time.sleep(delay)
            _LAST_REQUEST = time.monotonic()
            try:
                with urlopen(request, timeout=8) as response:
                    raw = response.read(max_bytes + 1)
                    quota_wait = (_listenbrainz_reset_wait(getattr(response, "headers", None))
                                  if service == "ListenBrainz" else 0.0)
            except HTTPError as exc:
                transient = exc.code in (429, 500, 502, 503, 504)
                message = (f"{service} is busy or rate-limited. Wait a moment and try again."
                           if exc.code in (429, 503) else
                           f"{service} could not complete the request. Try again later.")
                if not transient:
                    raise RecommendationError(message) from None
                retry_delay = max(retry_delay, _retry_after(exc.headers))
                if service == "ListenBrainz":
                    retry_delay = max(retry_delay, _listenbrainz_reset_wait(exc.headers, exc.code == 429))
                # Share throttling cooldown across browser sessions in this process,
                # including the final failed attempt. Never retry before Retry-After.
                _RETRY_NOT_BEFORE[service] = time.monotonic() + retry_delay
            except (URLError, OSError, TimeoutError):
                message = f"Could not reach {service}. Check your connection or try again later."
                _RETRY_NOT_BEFORE[service] = time.monotonic() + retry_delay
            else:
                if quota_wait:
                    _RETRY_NOT_BEFORE[service] = time.monotonic() + quota_wait
                else:
                    _RETRY_NOT_BEFORE.pop(service, None)
                break
        if attempt == max_attempts - 1 or retry_delay > _MAX_RETRY_WAIT:
            raise RecommendationError(message)
        # The next iteration waits under the request lock, not here, so concurrent
        # requests cannot bypass the provider cooldown.
    if len(raw) > max_bytes:
        raise RecommendationError(f"{service} returned too much data. Try again later.")
    try:
        data = json.loads(raw)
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


def _listenbrainz_recording_details(recording_ids):
    """Resolve exact recording IDs via ListenBrainz's public batch metadata API."""
    valid = list(dict.fromkeys(mbid for value in recording_ids if (mbid := _mbid(value))))[:MAX_TRACKS]
    if not valid:
        return {}
    url = "https://api.listenbrainz.org/1/metadata/recording/?" + urlencode({
        "recording_mbids": ",".join(valid),
        "inc": "artist",
    })
    # Normal path needs one compact batch call. Allow one transient retry here
    # before the independent MusicBrainz fallback; honor provider cooldowns.
    data = _json_request(url, "ListenBrainz", max_bytes=MAX_RECORDING_RESPONSE_BYTES, max_attempts=2)
    found = {}
    for mbid in valid:
        entry = data.get(mbid)
        if not isinstance(entry, dict):
            continue
        recording, artist = entry.get("recording"), entry.get("artist")
        if not isinstance(recording, dict) or not isinstance(artist, dict):
            continue
        title = _text(recording.get("name"))
        credit = _text(artist.get("name"))
        if title and credit:
            found[mbid] = Track(mbid, title, credit)
    return found


def _recording_details(recording_ids):
    """MusicBrainz fallback: resolve a bounded batch of exact IDs."""
    valid = list(dict.fromkeys(mbid for value in recording_ids if (mbid := _mbid(value))))[:MAX_TRACKS]
    if not valid:
        return {}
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
    return by_id


def _cached_tracks(ids):
    """Cache successful public recording facts only; no user queries or history."""
    now = time.monotonic()
    found = {}
    with _CACHE_LOCK:
        for mbid in ids:
            entry = _TRACK_CACHE.get(mbid)
            if entry is None:
                continue
            expires, track = entry
            if expires <= now:
                del _TRACK_CACHE[mbid]
            else:
                found[mbid] = track
                _TRACK_CACHE.move_to_end(mbid)
    return found


def _cache_tracks(tracks):
    with _CACHE_LOCK:
        expires = time.monotonic() + _CACHE_TTL
        for mbid, track in tracks.items():
            _TRACK_CACHE[mbid] = (expires, track)
            _TRACK_CACHE.move_to_end(mbid)
        while len(_TRACK_CACHE) > _CACHE_CAPACITY:
            _TRACK_CACHE.popitem(last=False)


def _unique_tracks(tracks):
    """Avoid duplicate search destinations while retaining exact recording identity."""
    unique = {}
    for track in tracks:
        unique.setdefault((track.title.casefold(), track.artist_credit.casefold()), track)
    return sorted(unique.values(), key=lambda t: (t.artist_credit.casefold(), t.title.casefold(), t.mbid))


def retry_tracks(recording_ids, previous_tracks=()):
    """Load only unresolved IDs; keep previously verified tracks even on failure."""
    valid = list(dict.fromkeys(mbid for value in recording_ids if (mbid := _mbid(value))))[:MAX_TRACKS]
    found = _cached_tracks(valid)
    previous_ids = {track.mbid for track in previous_tracks}
    missing = [mbid for mbid in valid if mbid not in found and mbid not in previous_ids]
    errors = []
    # Ask the bulk metadata endpoint first, then MusicBrainz only for unresolved IDs.
    # A partial response is immediately cached and never discarded on fallback error.
    for loader in (_listenbrainz_recording_details, _recording_details):
        unresolved = [mbid for mbid in missing if mbid not in found]
        if not unresolved:
            break
        try:
            fetched = loader(unresolved)
            _cache_tracks(fetched)
            found.update(fetched)
        except RecommendationError as exc:
            errors.append(str(exc))
    pending = tuple(mbid for mbid in missing if mbid not in found)
    tracks = _unique_tracks([*previous_tracks, *(found[mbid] for mbid in valid if mbid in found)])
    if pending and errors:
        notice = ("Some song details are temporarily unavailable." if tracks else
                  "Song details are temporarily unavailable.")
        notice += " Try again in a moment."
    elif pending:
        notice = "Some song details are missing. Retry remaining songs." if tracks else "No song details were returned yet. Retry songs."
    elif not tracks:
        notice = "No song details were available for these artists. Try another preference or artist."
    else:
        notice = ""
    return TrackLoad(tracks, pending, notice)


def discover(seed_mbid, mode):
    """Fetch artists once, then resolve their recording IDs independently."""
    artists, recording_ids = _radio_candidates(seed_mbid, mode)
    if not artists:
        return DiscoveryResult([], [])
    loaded = retry_tracks(recording_ids)
    return DiscoveryResult(artists, loaded.tracks, loaded.track_notice, loaded.pending_recording_ids)


MAX_TASTE_SEEDS = 3


@dataclass(frozen=True)
class TasteSeed:
    artist: Artist
    minutes: float


@dataclass(frozen=True)
class PersonalizedResult:
    artists: list[Artist]
    tracks: list[Track]
    artist_reasons: dict[str, tuple[str, ...]]
    track_reasons: dict[str, tuple[str, ...]]
    notice: str = ""


def name_key(value):
    """Conservative, local name matching; not a recording identity guarantee."""
    return " ".join(normalize("NFKC", value).casefold().split())


def personalize(seeds, heard_artists, heard_tracks):
    """Combine approved public seed IDs, rank by listening minutes and filter locally.

    At most three radio requests and one bounded recording-detail batch (with
    the existing metadata fallback). No histories, durations or exclusions leave
    this function in an API request.
    """
    if not 1 <= len(seeds) <= MAX_TASTE_SEEDS:
        raise RecommendationError("Choose one to three matched artists.")
    seed_ids = [seed.artist.mbid for seed in seeds]
    if (any(_mbid(mbid) is None for mbid in seed_ids) or
            len(set(seed_ids)) != len(seed_ids) or
            any(not isfinite(seed.minutes) or seed.minutes <= 0 for seed in seeds)):
        raise RecommendationError("Choose distinct matched artists with positive listening time.")
    known_artists = {name_key(name) for name in heard_artists}
    known_artists.update(name_key(seed.artist.name) for seed in seeds)
    known_tracks = {(name_key(artist), name_key(title)) for artist, title in heard_tracks}

    artist_candidates, artist_sources, track_sources = {}, {}, {}
    failed = 0
    for seed in seeds:
        try:
            artists, recordings = _radio_candidates(seed.artist.mbid, "Balanced")
        except RecommendationError:
            failed += 1
            continue
        for artist in artists:
            if artist.mbid not in seed_ids and name_key(artist.name) not in known_artists:
                artist_candidates.setdefault(artist.mbid, artist)
                artist_sources.setdefault(artist.mbid, set()).add(seed.artist.mbid)
        for recording in recordings:
            track_sources.setdefault(recording, set()).add(seed.artist.mbid)
    if failed == len(seeds):
        raise RecommendationError("Personalized suggestions could not load. Try again in a moment.")

    weights = {seed.artist.mbid: seed.minutes for seed in seeds}
    def score(sources):
        return sum(weights[mbid] for mbid in sorted(sources))
    def reasons(sources):
        return tuple(seed.artist.name for seed in seeds if seed.artist.mbid in sources)

    ranked_artists = sorted(artist_candidates.values(), key=lambda a: (
        -score(artist_sources[a.mbid]), name_key(a.name), a.mbid))
    # Matching by name is deliberately conservative; do not show duplicate search destinations.
    unique_artists = {}
    for artist in ranked_artists:
        unique_artists.setdefault(name_key(artist.name), artist)
    artists = list(unique_artists.values())[:MAX_ARTISTS]
    recording_ids = sorted(track_sources, key=lambda mbid: (-score(track_sources[mbid]), mbid))[:MAX_TRACKS]
    loaded = retry_tracks(recording_ids) if recording_ids else TrackLoad([])
    ranked_tracks = sorted(
        (track for track in loaded.tracks
         if track.mbid in track_sources and
         (name_key(track.artist_credit), name_key(track.title)) not in known_tracks),
        key=lambda t: (-score(track_sources[t.mbid]), name_key(t.artist_credit), name_key(t.title), t.mbid))
    notices = []
    if failed:
        notices.append(f"Suggestions loaded for {len(seeds)-failed} of {len(seeds)} matched artists.")
    if loaded.track_notice:
        notices.append(loaded.track_notice)
    return PersonalizedResult(
        artists, ranked_tracks,
        {artist.mbid: reasons(artist_sources[artist.mbid]) for artist in artists},
        {track.mbid: reasons(track_sources[track.mbid]) for track in ranked_tracks},
        " ".join(notices),
    )
