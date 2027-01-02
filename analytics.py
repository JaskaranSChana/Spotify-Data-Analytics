"""Pure, testable music-listening analytics. No network calls or file writes."""
from dataclasses import dataclass, field
import json
import io
import re
import zipfile
import zlib
import numpy as np
import pandas as pd


@dataclass
class ImportReport:
    uploads: int = 0
    archives: int = 0
    ignored_members: int = 0
    files: int = 0
    supported_files: int = 0
    input_rows: int = 0
    excluded_rows: int = 0
    duplicates: int = 0
    accepted_rows: int = 0
    warnings: list[str] = field(default_factory=list)
    errors: list[str] = field(default_factory=list)


COLUMNS = ["timestamp", "artist", "track", "track_key", "album", "minutes",
           "platform", "skipped", "shuffle", "private", "end_reason"]


def parse_bool(value):
    """Preserve unknown values rather than confusing them with False."""
    if value is True or value is False:
        return value
    if isinstance(value, (int, float)) and value in (0, 1):
        return bool(value)
    if isinstance(value, str):
        return {"true": True, "false": False, "1": True, "0": False}.get(value.strip().lower())
    return None


def clean_text(series):
    return series.where(series.notna(), "").astype(str).str.strip()


def normalize_frame(raw):
    """Normalize standard and extended Spotify music-history formats.

    Only the fields used by the dashboard leave this function. Extended podcast
    rows without music metadata are excluded. Basic exports cannot always
    distinguish music from other media.
    """
    extended = {"ts", "ms_played", "master_metadata_album_artist_name", "master_metadata_track_name"}
    basic = {"endTime", "msPlayed", "artistName", "trackName"}
    if extended.issubset(raw.columns):
        time, duration = "ts", "ms_played"
        artist, track = "master_metadata_album_artist_name", "master_metadata_track_name"
    elif basic.issubset(raw.columns):
        time, duration = "endTime", "msPlayed"
        artist, track = "artistName", "trackName"
    else:
        raise ValueError("unsupported history format")

    def optional(name):
        return raw[name] if name in raw else pd.Series(None, index=raw.index, dtype=object)

    out = pd.DataFrame(index=raw.index)
    out["timestamp"] = pd.to_datetime(raw[time], errors="coerce", utc=True, format="mixed")
    out["artist"] = clean_text(raw[artist])
    out["track"] = clean_text(raw[track])
    out["album"] = clean_text(optional("master_metadata_album_album_name"))
    # Prefer the stable track URI; fall back to artist/title for standard exports.
    uri = clean_text(optional("spotify_track_uri"))
    fallback = out["artist"].str.casefold() + " | " + out["track"].str.casefold()
    out["track_key"] = uri.where(uri.ne(""), fallback)
    out["minutes"] = pd.to_numeric(raw[duration], errors="coerce") / 60000
    out["platform"] = clean_text(optional("platform"))
    out["end_reason"] = clean_text(optional("reason_end"))
    for output, source in [("skipped", "skipped"), ("shuffle", "shuffle"), ("private", "incognito_mode")]:
        out[output] = optional(source).map(parse_bool).astype("boolean")
    valid = (out.timestamp.notna() & out.artist.ne("") & out.track.ne("") &
             out.minutes.gt(0) & out.minutes.le(24 * 60) & np.isfinite(out.minutes))
    return out.loc[valid, COLUMNS].copy(), int((~valid).sum())


# Limits apply to an entire import, including expanded ZIP history members.
MAX_UPLOADS = 20
MAX_UPLOAD_BYTES = 80 * 1024 * 1024
MAX_HISTORY_BYTES = 80 * 1024 * 1024
MAX_HISTORY_FILES = 100
MAX_ARCHIVE_MEMBERS = 2000
MAX_HISTORY_ROWS = 300_000


class ImportLimitError(ValueError):
    """Stop the entire batch if a resource limit is exceeded."""


def is_history_member(name):
    """Recognize common Spotify JSON history names, not other account files."""
    filename = name.replace("\\", "/").rsplit("/", 1)[-1].lower()
    if not filename.endswith(".json"):
        return False
    stem = filename[:-5]
    return (bool(re.match(r"^streaming[_ -]?history(?:[0-9]|[_ .-]|$)", stem))
            and not re.search(r"(?:^|[_ .-])(?:podcasts?|videos?)(?:[_ .-]|$)", stem))


def import_history(files):
    """Read standalone JSON or selected JSON members of ZIPs, in memory.

    ZIPs are never extracted to disk. Other archive members (including profile
    files) are ignored without opening them. Bad history files are reported;
    oversized batches fail entirely rather than silently importing a subset.
    """
    report = ImportReport()
    frames = []
    expanded_bytes = 0
    inspected_rows = 0

    def reserve_history(size, count=1):
        nonlocal expanded_bytes
        if report.files + count > MAX_HISTORY_FILES:
            raise ImportLimitError("Too many history JSON files (maximum 100 per import).")
        if expanded_bytes + size > MAX_HISTORY_BYTES:
            raise ImportLimitError("Expanded history exceeds the 80 MiB import limit. Select a smaller set of JSON files.")
        expanded_bytes += size

    def parse_json(payload, label):
        nonlocal inspected_rows
        report.files += 1
        try:
            rows = json.loads(payload.decode("utf-8-sig"))
            if not isinstance(rows, list):
                raise ValueError("expected a JSON array of listening-event objects")
            inspected_rows += len(rows)
            if inspected_rows > MAX_HISTORY_ROWS:
                raise ImportLimitError("Too many source rows (maximum 300,000 per import).")
            if not all(isinstance(x, dict) for x in rows):
                raise ValueError("expected listening-event objects")
            if not rows:
                report.warnings.append(f"{label}: empty history.")
                return
            raw = pd.DataFrame(rows)
            frame, excluded = normalize_frame(raw)
            report.supported_files += 1
            report.input_rows += len(raw)
            report.excluded_rows += excluded
            frames.append(frame)
        except ImportLimitError:
            raise
        except (ValueError, UnicodeError, TypeError, OverflowError, RecursionError):
            report.warnings.append(f"{label}: invalid JSON or unsupported streaming-history format.")

    try:
        files = list(files)
        report.uploads = len(files)
        if report.uploads > MAX_UPLOADS or sum(len(payload) for _, payload in files) > MAX_UPLOAD_BYTES:
            raise ImportLimitError("Choose 20 or fewer uploads with a combined size of at most 80 MiB.")
        for i, (name, payload) in enumerate(files, 1):
            label = f"Upload {i}"
            if name.lower().endswith(".json"):
                reserve_history(len(payload))
                parse_json(payload, label)
            elif name.lower().endswith(".zip"):
                report.archives += 1
                try:
                    with zipfile.ZipFile(io.BytesIO(payload)) as archive:
                        members = archive.infolist()
                        if len(members) > MAX_ARCHIVE_MEMBERS:
                            raise ImportLimitError("ZIP contains too many entries (maximum 2,000 per archive).")
                        candidates = [member for member in members
                                      if not member.is_dir() and is_history_member(member.filename)]
                        report.ignored_members += sum(not member.is_dir() for member in members) - len(candidates)
                        if not candidates:
                            report.warnings.append(f"{label}: no recognized music streaming-history JSON found in ZIP.")
                            continue
                        reserve_history(sum(member.file_size for member in candidates), len(candidates))
                        for j, member in enumerate(candidates, 1):
                            child = f"{label}, history file {j}"
                            try:
                                # Use only common stored/deflated ZIP entries, which
                                # can be read with a bounded decompression buffer.
                                if member.compress_type not in (zipfile.ZIP_STORED, zipfile.ZIP_DEFLATED):
                                    raise NotImplementedError("unsupported compression")
                                # Limit actual reads as well as declared uncompressed sizes.
                                with archive.open(member) as entry:
                                    data = entry.read(member.file_size + 1)
                                if len(data) != member.file_size:
                                    raise zipfile.BadZipFile("member size mismatch")
                            except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, zlib.error, ValueError):
                                report.files += 1
                                report.warnings.append(f"{child}: unreadable, encrypted or damaged ZIP member.")
                                continue
                            parse_json(data, child)
                except ImportLimitError:
                    raise
                except (zipfile.BadZipFile, RuntimeError, NotImplementedError, OSError, EOFError, zlib.error, ValueError):
                    report.warnings.append(f"{label}: invalid or unreadable ZIP archive.")
            else:
                report.warnings.append(f"{label}: unsupported file type. Choose JSON or ZIP.")
    except ImportLimitError as error:
        report.errors.append(str(error))
        return pd.DataFrame(columns=COLUMNS), report

    if not frames:
        return pd.DataFrame(columns=COLUMNS), report
    combined = pd.concat(frames, ignore_index=True)
    before = len(combined)
    # Same event identity as before, including across archived and loose files.
    combined = combined.drop_duplicates(subset=["timestamp", "artist", "track", "minutes"])
    report.duplicates = before - len(combined)
    report.accepted_rows = len(combined)
    return combined.sort_values("timestamp").reset_index(drop=True), report


def make_demo(seed=19):
    """Create fictional, structured listening sessions with seasonal variation."""
    rng = np.random.default_rng(seed)
    catalog = {
        "Solstice Arcade": ["Glass Horizon", "Daybreak Circuit", "Signal in the Rain", "Blue Meridian"],
        "Juniper Atlas": ["Northbound", "Open Water", "Wildflower Static", "Paper Maps"],
        "Velvet Transit": ["Quiet Terminal", "Night Ferry", "Coastline 04", "Last Connection"],
        "Lunar Assembly": ["Orbit Lines", "Soft Gravity", "Moonlit Relay", "Zero Hour"],
        "Mira Vale": ["Violet Skies", "Stillwater", "Silver Thread", "After the Rain"],
        "Harbor Theory": ["Salt Air", "South Pier", "Tidal Memory", "Low Light"],
        "Cedar Echo": ["Mountain Signal", "Amber Roads", "A Quiet Place", "Evergreen"],
        "Parallel Color": ["Chroma Drift", "Tangerine Hour", "Ultraviolet", "Spectrum"],
        "Glass District": ["City Lines", "Voltage Garden", "Late Arrival", "Overpass"],
        "Nova Orchard": ["Fruit of the Sun", "Soft Seasons", "Cloud Steps", "Golden Fields"],
        "Static Bloom": ["Neon Fern", "Electric Petals", "Green Current", "Slow Motion"],
        "Indigo Passage": ["Night Crossing", "Hollow Sky", "Azure Room", "Beyond the Bridge"],
        "Quartz Harbor": ["Crystal Tide", "Lost Lantern", "Sea Glass", "First Light"],
        "Echo Orchard": ["Spiral Garden", "Morning Loom", "Rain Frame", "Quiet Branch"],
        "Copper Current": ["Brass Horizon", "Signal Path", "Last Ember", "Copper Coast"],
        "Atlas Fern": ["Green Atlas", "River Map", "Light Shelter", "Open Trail"],
        "Saffron Field": ["Soft Gold", "Sunlit Window", "Autumn Code", "Saffron Moon"],
        "Sable Meridian": ["Dark Meridian", "Midnight Lines", "Black Sand", "Distant Lantern"],
    }
    names = list(catalog)
    rows = []
    for day in pd.date_range("2026-01-01", "2026-12-31", tz="UTC"):
        if rng.random() < (0.16 if day.dayofweek < 5 else 0.09):
            continue
        num_sessions = rng.integers(1, 4)
        for hour in sorted(rng.choice([3, 6, 12, 15, 18, 21, 23], num_sessions, replace=False)):
            start = day + pd.Timedelta(hours=int(hour), minutes=int(rng.integers(0, 30)))
            platform = rng.choice(["Mobile", "Desktop", "Web player"], p=[.67, .24, .09])
            available = min(len(names), 6 + day.month)
            weights = np.linspace(2.3, .4, available)
            weights = np.roll(weights, (day.month - 1) // 3)
            weights /= weights.sum()
            for _ in range(int(rng.integers(3, 14))):
                artist = str(rng.choice(names[:available], p=weights))
                track = str(rng.choice(catalog[artist], p=[.48, .27, .16, .09]))
                if rng.random() < .09:
                    track = f"Field Notes Vol. {len(rows) + 1}"
                skipped = bool(rng.random() < .15)
                minutes = float(rng.uniform(.08, .5) if skipped else rng.uniform(2.2, 5.0))
                end = start + pd.Timedelta(minutes=minutes)
                rows.append({"timestamp": end, "artist": artist, "track": track,
                             "track_key": artist + " | " + track, "album": "Demo collection",
                             "minutes": minutes, "platform": platform, "skipped": skipped,
                             "shuffle": bool(rng.random() < .6), "private": False,
                             "end_reason": "fwdbtn" if skipped else "trackdone"})
                start = end + pd.Timedelta(seconds=int(rng.integers(0, 12)))
    frame = pd.DataFrame(rows, columns=COLUMNS)
    for col in ("skipped", "shuffle", "private"):
        frame[col] = frame[col].astype("boolean")
    return frame.sort_values("timestamp").reset_index(drop=True)


def enrich(df, timezone="America/Los_Angeles", session_gap=30):
    """Time features and approximate sessions from the full eligible history.

    Spotify timestamps are event ends; estimated start = end minus played time.
    A new session begins if idle gap since prior recorded end exceeds threshold.
    Session gaps are calculated before date/artist/duration filters.
    """
    out = df.sort_values("timestamp").reset_index(drop=True).copy()
    out["local_time"] = out.timestamp.dt.tz_convert(timezone)
    out["day"] = out.local_time.dt.tz_localize(None).dt.normalize()
    out["hour"] = out.local_time.dt.hour
    out["weekday"] = out.local_time.dt.dayofweek
    prior_end = out.timestamp.cummax().shift()
    approx_start = out.timestamp - pd.to_timedelta(out.minutes, unit="m")
    gap = (approx_start - prior_end).dt.total_seconds() / 60
    out["session"] = (gap.gt(session_gap) | gap.isna()).cumsum()
    return out


def filter_history(df, start, end, artists=None, min_seconds=0):
    mask = (df.day.ge(pd.Timestamp(start)) & df.day.le(pd.Timestamp(end)) &
            df.minutes.ge(min_seconds / 60))
    if artists:
        mask &= df.artist.isin(artists)
    return df.loc[mask].copy()


def known_rate(series):
    known = series.dropna()
    return float(known.mean() * 100) if len(known) else None


def longest_streak(days):
    d = pd.Series(pd.to_datetime(days)).drop_duplicates().sort_values().reset_index(drop=True)
    if d.empty:
        return 0
    groups = d.diff().dt.days.ne(1).cumsum()
    return int(groups.value_counts().max())


def artist_summary(df):
    out = df.groupby("artist").agg(minutes=("minutes", "sum"), events=("track", "size"), tracks=("track_key", "nunique")).reset_index()
    out["share_pct"] = out.minutes / out.minutes.sum() * 100 if len(out) else 0
    return out.sort_values("minutes", ascending=False).reset_index(drop=True)


def track_summary(df):
    # Group by identifier; retain representative artist/title for display.
    out = df.groupby("track_key").agg(artist=("artist", "first"), track=("track", "first"),
                                       minutes=("minutes", "sum"), events=("track", "size")).reset_index()
    out["label"] = out.track + " — " + out.artist
    return out.sort_values("minutes", ascending=False).reset_index(drop=True)


def metrics(df):
    if df.empty:
        return {"hours": 0., "events": 0, "artists": 0, "tracks": 0, "active_days": 0, "streak": 0,
                "sessions": 0, "median_session_minutes": 0., "repeat_share": 0., "top5_share": 0.,
                "skip_rate": None, "shuffle_rate": None, "effective_artists": 0.}
    tracks = df.groupby("track_key").size()
    repeat_events = tracks[tracks > 1].sum()
    artists = artist_summary(df)
    session_minutes = df.groupby("session").minutes.sum()
    shares = artists.share_pct.to_numpy() / 100
    effective_artists = float(np.exp(-np.sum(shares * np.log(shares))))
    return {"hours": float(df.minutes.sum() / 60), "events": len(df),
            "artists": df.artist.nunique(), "tracks": df.track_key.nunique(),
            "active_days": df.day.nunique(), "streak": longest_streak(df.day),
            "sessions": df.session.nunique(), "median_session_minutes": float(session_minutes.median()),
            "repeat_share": float(repeat_events / len(df) * 100),
            "top5_share": float(artists.head(5).share_pct.sum()),
            "skip_rate": known_rate(df.skipped), "shuffle_rate": known_rate(df.shuffle),
            "effective_artists": effective_artists}


def daily_trend(df, start, end):
    index = pd.date_range(start, end, freq="D")
    daily = df.groupby("day").minutes.sum().reindex(index, fill_value=0).rename("minutes").to_frame()
    daily["rolling_7d"] = daily.minutes.rolling(7, min_periods=1).mean()
    return daily.rename_axis("date").reset_index()


def hourly_heatmap(df):
    return (df.pivot_table(index="weekday", columns="hour", values="minutes", aggfunc="sum", fill_value=0)
            .reindex(index=range(7), columns=range(24), fill_value=0))


def activity_patterns(heat):
    """Find peak weekday and hour from the filtered 7-by-24 minute heatmap.

    These are separate marginal totals, not the busiest combined weekday/hour
    cell. All ties are returned in calendar/clock order. Empty or zero-minute
    heatmaps have no peak. Use a small tolerance for floating-point minute sums.
    """
    def leaders(totals):
        if totals.empty or totals.max() <= 0:
            return [], 0.0
        peak = float(totals.max())
        matches = np.isclose(totals.to_numpy(dtype=float), peak, rtol=0, atol=1e-9)
        return [int(i) for i in totals.index[matches]], peak

    weekdays, weekday_minutes = leaders(heat.sum(axis=1))
    hours, hour_minutes = leaders(heat.sum(axis=0))
    return {"weekdays": weekdays, "weekday_minutes": weekday_minutes,
            "hours": hours, "hour_minutes": hour_minutes}


def listening_profile(summary):
    """Descriptive rules for a selected history, not a psychological assessment."""
    if summary["events"] < 30 or summary["active_days"] < 7:
        return ("Not enough history yet",
                "A listening style needs at least 30 listening events across 7 active days. "
                "Try a wider date range or import more history.")
    repeat = summary["repeat_share"]
    if repeat >= 75:
        title = "The Loyal Listener"
        description = "You tend to return to the same tracks within this selection."
    elif repeat <= 35:
        title = "The Variety Seeker"
        description = "Most of your listening events are on tracks that appear only once in this selection."
    else:
        title = "The Mix Maker"
        description = "Your selected history combines repeat listening with tracks that appear only once."
    return title, f"{description} {repeat:.1f}% of events belong to tracks played more than once."


def first_observed_artists(full, filtered, start, end):
    """Artists first observed in the eligible history within the selected dates.

    Only artists with a qualifying filtered event are included. Earliest dates
    use all eligible records, before artist/date/minimum-duration filters.
    """
    first = full.groupby("artist").day.min().rename("first_seen")
    selected = filtered.groupby("artist").agg(minutes=("minutes", "sum"), events=("track", "size"))
    selected = selected.join(first)
    new = selected.loc[selected.first_seen.between(pd.Timestamp(start), pd.Timestamp(end))]
    return (new.reset_index()
            .sort_values(["first_seen", "artist"], ascending=[False, True])
            .reset_index(drop=True))


def discovery_series(full, filtered, start, end):
    """First-observed artist within imported eligible history, not first-ever."""
    new = first_observed_artists(full, filtered, start, end)
    periods = pd.period_range(start, end, freq="M")
    month_counts = new.first_seen.dt.to_period("M").value_counts().reindex(periods, fill_value=0).sort_index()
    return pd.DataFrame({"month": month_counts.index.to_timestamp(), "new_artists": month_counts.to_numpy()})


def rediscover_artists(filtered, start, end):
    """Past favorites from adjacent equal 30-day windows, using only selected events.

    The previous period's five leading artists qualify if they have at least
    ten minutes, three events across two days, and a >=25% minute decline.
    Both windows need three active days and must fit inside the selected range.
    Returns (table, status) so limited coverage is not mistaken for no favorites.
    """
    columns = ["artist", "previous_minutes", "recent_minutes", "decline_pct"]
    end = pd.Timestamp(end)
    recent_start = end - pd.Timedelta(days=29)
    previous_start = recent_start - pd.Timedelta(days=30)
    previous_end = recent_start - pd.Timedelta(days=1)
    if pd.Timestamp(start) > previous_start:
        return pd.DataFrame(columns=columns), "short_range"
    prior = filtered.loc[filtered.day.between(previous_start, previous_end)]
    recent = filtered.loc[filtered.day.between(recent_start, end)]
    if prior.day.nunique() < 3 or recent.day.nunique() < 3:
        return pd.DataFrame(columns=columns), "sparse"
    top = (prior.groupby("artist").agg(previous_minutes=("minutes", "sum"),
                                      previous_events=("track", "size"),
                                      previous_days=("day", "nunique")).reset_index()
           .sort_values(["previous_minutes", "artist"], ascending=[False, True]).head(5))
    recent_minutes = recent.groupby("artist").minutes.sum()
    top["recent_minutes"] = top.artist.map(recent_minutes).fillna(0.)
    top["decline_pct"] = (1 - top.recent_minutes / top.previous_minutes) * 100
    qualifies = (top.previous_minutes.ge(10) & top.previous_events.ge(3) &
                 top.previous_days.ge(2) & (top.recent_minutes <= top.previous_minutes * .75))
    return top.loc[qualifies, columns].reset_index(drop=True), "ok"


def end_reason_label(code):
    """Readable common codes; retain unrecognized codes as distinct categories."""
    return {"trackdone": "Track completed", "fwdbtn": "Next button",
            "backbtn": "Previous button"}.get(code, f"Other: {code}")


def compare_windows(df, end, days=30):
    """Two equal, adjacent calendar windows ending at the selected date."""
    end = pd.Timestamp(end)
    recent_start = end - pd.Timedelta(days=days - 1)
    prior_end = recent_start - pd.Timedelta(days=1)
    prior_start = prior_end - pd.Timedelta(days=days - 1)
    rows = []
    for label, start, finish in [("Previous", prior_start, prior_end), ("Recent", recent_start, end)]:
        window = df.loc[df.day.between(start, finish)]
        rows.append({"period": label, "start": start, "end": finish,
                     "minutes": float(window.minutes.sum()), "events": len(window),
                     "artists": window.artist.nunique()})
    return pd.DataFrame(rows)


def taste_evolution(df, start, end, limit=3):
    """Monthly shares of leading artists and effective artist count.

    Months with selected listening have a denominator of all selected minutes.
    Missing months have undefined shares and diversity, not zero.
    """
    periods = pd.period_range(start, end, freq="M")
    month_index = periods.to_timestamp()
    scoped = df.loc[df.day.between(pd.Timestamp(start), pd.Timestamp(end))]
    if scoped.empty:
        return pd.DataFrame(index=month_index), pd.DataFrame({"month": month_index, "effective_artists": np.nan})
    grouped = scoped.groupby([scoped.day.dt.to_period("M"), "artist"]).minutes.sum()
    totals = grouped.groupby(level=0).sum().reindex(periods)
    totals = totals.where(totals.gt(0))
    shares = grouped.div(totals, level=0)  # fractional share
    leading = (scoped.groupby("artist").minutes.sum().rename("minutes").reset_index()
               .sort_values(["minutes", "artist"], ascending=[False, True]).head(limit))
    trend = pd.DataFrame(index=month_index)
    for artist in leading.artist:
        series = grouped.xs(artist, level="artist").reindex(periods, fill_value=0)
        trend[artist] = (series / totals * 100).to_numpy()
    positive = shares[shares.gt(0)]
    entropy = -(positive * np.log(positive)).groupby(level=0).sum()
    diversity = pd.DataFrame({"month": month_index,
                              "effective_artists": np.exp(entropy.reindex(periods)).to_numpy()})
    return trend, diversity


def taste_change(df, start, end, days=30):
    """Compare equally long adjacent periods using listening-minute share.

    Require 10 selected events and 3 active days in each window. Report only
    changes of at least 3 percentage points and >=3 artist events in the
    higher-share period. Return all eligible changes with deterministic order.
    """
    if days not in (14, 30, 60):
        raise ValueError("Unsupported comparison window")
    columns = ["artist", "previous_share", "recent_share", "change_pp"]
    empty = pd.DataFrame(columns=columns)
    end = pd.Timestamp(end)
    recent_start = end - pd.Timedelta(days=days - 1)
    previous_start = recent_start - pd.Timedelta(days=days)
    previous_end = recent_start - pd.Timedelta(days=1)
    if pd.Timestamp(start) > previous_start:
        return empty, "short_range"
    prior = df.loc[df.day.between(previous_start, previous_end)]
    recent = df.loc[df.day.between(recent_start, end)]
    if any(len(w) < 10 or w.day.nunique() < 3 or w.minutes.sum() <= 0 for w in (prior, recent)):
        return empty, "sparse"

    p = prior.groupby("artist").minutes.agg(["sum", "size"])
    r = recent.groupby("artist").minutes.agg(["sum", "size"])
    changes = pd.concat([
        (p["sum"] / p["sum"].sum() * 100).rename("previous_share"),
        (r["sum"] / r["sum"].sum() * 100).rename("recent_share"),
        p["size"].rename("previous_events"), r["size"].rename("recent_events")
    ], axis=1).fillna(0)
    changes["change_pp"] = changes.recent_share - changes.previous_share
    rising = changes.change_pp.ge(3 - 1e-9) & changes.recent_events.ge(3)
    fading = changes.change_pp.le(-3 + 1e-9) & changes.previous_events.ge(3)
    return (changes.loc[rising | fading].rename_axis("artist").reset_index()[columns]
            .sort_values(["change_pp", "artist"], ascending=[False, True]).reset_index(drop=True)), "ok"
