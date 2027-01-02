"""Read-only, bounded recent-listen snapshots from public ListenBrainz profiles.

This is not an OAuth login or a full-history importer. Do not infer listening
duration, skip status, or private-session status from a public listen record.
"""
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from urllib.parse import quote, urlencode

import recommendations as rec

MAX_RECENT_LISTENS = 100
MAX_USERNAME_LENGTH = 100
MAX_RESPONSE_BYTES = 4 * 1024 * 1024
# Earliest representable UTC epoch for accepted ListenBrainz data and a safe upper bound.
MAX_TIMESTAMP = 253402300799


@dataclass(frozen=True)
class Listen:
    timestamp: int
    artist: str
    track: str

    @property
    def utc_time(self):
        return datetime.fromtimestamp(self.timestamp, timezone.utc).strftime("%b %d, %Y · %H:%M UTC")


@dataclass(frozen=True)
class Snapshot:
    username: str
    listens: tuple[Listen, ...]
    received: int
    excluded: int
    refreshed_at: datetime

    @property
    def unique_artists(self):
        return len({rec.name_key(item.artist) for item in self.listens})

    @property
    def unique_tracks(self):
        return len({(rec.name_key(item.artist), rec.name_key(item.track)) for item in self.listens})

    @property
    def active_days(self):
        return len(self.counts_over_time())

    def counts_over_time(self, monthly=False):
        """Aggregate recorded listens by UTC calendar day or month, without imputing gaps."""
        counts = Counter()
        for item in self.listens:
            day = datetime.fromtimestamp(item.timestamp, timezone.utc).date()
            key = day.replace(day=1) if monthly else day
            counts[key.isoformat()] += 1
        return sorted(counts.items())

    def weekday_counts(self):
        counts = Counter(datetime.fromtimestamp(item.timestamp, timezone.utc).weekday()
                         for item in self.listens)
        return [counts[i] for i in range(7)]

    def top_tracks(self, limit=5):
        """Group by normalized credited artist/title pair, not claimed recording identity."""
        names, counts = {}, Counter()
        for item in self.listens:
            key = (rec.name_key(item.artist), rec.name_key(item.track))
            names.setdefault(key, (item.artist, item.track))
            counts[key] += 1
        return [(*names[key], count) for key, count in
                sorted(counts.items(), key=lambda p: (-p[1], p[0]))[:limit]]

    def top_artists(self, limit=5):
        names = {}
        counts = Counter()
        for item in self.listens:
            key = rec.name_key(item.artist)
            names.setdefault(key, item.artist)
            counts[key] += 1
        return [(names[key], count) for key, count in sorted(counts.items(), key=lambda p: (-p[1], p[0]))[:limit]]


def validate_username(username):
    """Accept a single profile name, never a URL, email address, or credential."""
    if not isinstance(username, str):
        raise rec.RecommendationError("Enter your ListenBrainz username.")
    value = username.strip()
    if (not value or len(value) > MAX_USERNAME_LENGTH or value in {".", ".."}
            or any(c in value for c in "/\\?#@%") or any(not c.isprintable() for c in value)):
        raise rec.RecommendationError("Enter a ListenBrainz username, not a URL or email address.")
    return value


def parse_snapshot(data, username, refreshed_at):
    """Retain only dates, artist names, and track titles, not raw service metadata."""
    if not isinstance(data, dict):
        raise rec.RecommendationError("ListenBrainz returned an unexpected history response.")
    payload = data.get("payload")
    if not isinstance(payload, dict) or not isinstance(payload.get("listens"), list):
        raise rec.RecommendationError("ListenBrainz returned an unexpected history response.")
    reported = payload.get("user_name")
    if reported is not None and (not isinstance(reported, str) or rec.name_key(reported) != rec.name_key(username)):
        raise rec.RecommendationError("ListenBrainz returned a different profile. Please check your username.")
    raw = payload["listens"]
    if len(raw) > MAX_RECENT_LISTENS:
        raise rec.RecommendationError("ListenBrainz returned more records than requested. Try again later.")
    listens = []
    for row in raw:
        if not isinstance(row, dict):
            continue
        timestamp = row.get("listened_at")
        meta = row.get("track_metadata")
        if (type(timestamp) is not int or not 0 < timestamp <= MAX_TIMESTAMP
                or not isinstance(meta, dict)):
            continue
        artist, track = rec._text(meta.get("artist_name")), rec._text(meta.get("track_name"))
        if not artist or not track:
            continue
        # Keep each valid recorded listen. Repeated songs are actual listen events.
        listens.append(Listen(timestamp, artist, track))
    if raw and not listens:
        raise rec.RecommendationError("No usable recent listens were returned. Try again later.")
    return Snapshot(username, tuple(sorted(listens, key=lambda item: -item.timestamp)),
                    len(raw), len(raw) - len(listens), refreshed_at)


def fetch_recent(username):
    """Make one bounded public recent-listens query, with shared API throttling."""
    name = validate_username(username)
    url = ("https://api.listenbrainz.org/1/user/" + quote(name, safe="")
           + "/listens?" + urlencode({"count": MAX_RECENT_LISTENS}))
    data = rec._json_request(url, "ListenBrainz", max_bytes=MAX_RESPONSE_BYTES,
                             max_attempts=2)
    return parse_snapshot(data, name, datetime.now(timezone.utc))
