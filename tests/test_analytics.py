import json
from io import BytesIO
from zipfile import ZipFile, ZIP_DEFLATED
from unittest.mock import patch
import unittest
import pandas as pd
from analytics import (activity_patterns, import_history, make_demo, enrich, filter_history, metrics,
                       daily_trend, hourly_heatmap, discovery_series, longest_streak,
                       artist_summary, track_summary, known_rate, compare_windows,
                       listening_profile, first_observed_artists, rediscover_artists, end_reason_label, taste_evolution, taste_change)


def payload(rows):
    return json.dumps(rows).encode()


def basic(time, artist="A", track="One", ms=180000):
    return {"endTime": time, "artistName": artist, "trackName": track, "msPlayed": ms}


def extended(time, artist="A", track="One", ms=180000, skipped=None, **extra):
    return {"ts": time, "master_metadata_album_artist_name": artist,
            "master_metadata_track_name": track, "ms_played": ms, "skipped": skipped, **extra}


class AnalyticsTests(unittest.TestCase):
    def test_taste_evolution_monthly_share_diversity_and_gap(self):
        df = pd.DataFrame({
            "day": pd.to_datetime(["2026-01-01", "2026-01-02", "2026-01-03",
                                   "2026-03-01", "2026-03-02", "2026-04-01"]),
            "artist": ["A", "B", "C", "A", "B", "C"],
            "minutes": [10., 10., 10., 30., 10., 100.],
        })
        trend, diversity = taste_evolution(df, "2026-01-01", "2026-03-31", limit=2)
        self.assertEqual(list(trend.columns), ["A", "B"])
        self.assertAlmostEqual(trend.iloc[0]["A"], 100/3)
        self.assertTrue(pd.isna(trend.iloc[1]["A"]))
        self.assertAlmostEqual(trend.iloc[2]["A"], 75)
        self.assertAlmostEqual(diversity.effective_artists.iloc[0], 3)
        self.assertTrue(pd.isna(diversity.effective_artists.iloc[1]))
        self.assertAlmostEqual(diversity.effective_artists.iloc[2], 1.7547653506)
        single, _ = taste_evolution(df[df.artist == "A"], "2026-01-01", "2026-03-31")
        self.assertEqual(single.iloc[0]["A"], 100)
        self.assertTrue(pd.isna(single.iloc[1]["A"]))

    def test_taste_change_relative_share_and_evidence(self):
        rows = []
        for start, a, b in [("2026-06-01", 8., 2.), ("2026-06-15", 2., 8.)]:
            for day in pd.date_range(start, periods=5):
                rows.extend([{"day": day, "artist": "A", "minutes": a},
                             {"day": day, "artist": "B", "minutes": b}])
        df = pd.DataFrame(rows)
        changes, status = taste_change(df, "2026-06-01", "2026-06-28", 14)
        self.assertEqual(status, "ok")
        self.assertEqual(changes.artist.tolist(), ["B", "A"])
        self.assertEqual(changes.change_pp.tolist(), [60., -60.])
        self.assertEqual(changes.previous_share.tolist(), [20., 80.])
        self.assertEqual(changes.recent_share.tolist(), [80., 20.])
        self.assertEqual(taste_change(df, "2026-06-02", "2026-06-28", 14)[1], "short_range")
        self.assertEqual(taste_change(df.iloc[:12], "2026-06-01", "2026-06-28", 14)[1], "sparse")
        # One artist filter yields 100% shares rather than a spurious change.
        only = pd.concat([df[df.artist == "A"]] * 2)
        changes, status = taste_change(only, "2026-06-01", "2026-06-28", 14)
        self.assertEqual(status, "ok")
        self.assertTrue(changes.empty)

    def test_basic_import_and_units(self):
        frame, audit = import_history([("basic.json", payload([basic("2026-01-01 12:00", ms=120000)]))])
        self.assertEqual(len(frame), 1)
        self.assertEqual(frame.iloc[0].minutes, 2)
        self.assertTrue(pd.isna(frame.iloc[0].skipped))
        self.assertEqual(audit.accepted_rows, 1)

    def test_extended_import_and_private_fields_removed(self):
        row = extended("2026-01-01T12:30:00Z", skipped=True, incognito_mode=False, ip_addr="private", username="private")
        frame, audit = import_history([("extended.json", payload([row]))])
        self.assertTrue(frame.iloc[0].skipped)
        self.assertFalse(frame.iloc[0].private)
        self.assertNotIn("ip_addr", frame.columns)
        self.assertNotIn("username", frame.columns)
        self.assertEqual(audit.supported_files, 1)

    def test_reject_bad_rows_and_duplicate(self):
        row = basic("2026-01-01 12:00")
        rows = [row, row, basic("nonsense"), basic("2026-01-03", ms=-1000), basic("2026-01-03", artist=None)]
        frame, audit = import_history([("records.json", payload(rows))])
        self.assertEqual((len(frame), audit.excluded_rows, audit.duplicates), (1, 3, 1))
        self.assertEqual(audit.input_rows, audit.accepted_rows + audit.excluded_rows + audit.duplicates)

    def test_bad_json_and_non_history(self):
        frame, audit = import_history([("bad.json", b"no"), ("other.json", payload([{"name": "unrelated"}]))])
        self.assertTrue(frame.empty)
        self.assertEqual(len(audit.warnings), 2)

    @staticmethod
    def zip_payload(entries):
        buffer = BytesIO()
        with ZipFile(buffer, "w", ZIP_DEFLATED) as archive:
            for name, data in entries:
                archive.writestr(name, data)
        return buffer.getvalue()

    def test_zip_combines_json_and_deduplicates_across_uploads(self):
        first = extended("2026-01-01T12:00:00Z", ip_addr="sensitive")
        second = extended("2026-01-02T12:00:00Z", track="Two")
        archive = self.zip_payload([
            ("MyData/Streaming_History_Audio_2025-2026_0.json", payload([first])),
            ("MyData/Streaming_History_Audio_2026_1.json", payload([first, second])),
            ("MyData/StreamingHistory_podcast_0.json", b"should never be read"),
            ("MyData/Userdata.json", b"should never be read"),
            ("readme.txt", b"not history"),
        ])
        frame, audit = import_history([("history.zip", archive), ("loose.json", payload([second]))])
        self.assertEqual(len(frame), 2)
        self.assertEqual((audit.uploads, audit.archives, audit.files, audit.supported_files), (2, 1, 3, 3))
        self.assertEqual((audit.ignored_members, audit.duplicates, audit.input_rows), (3, 2, 4))
        self.assertEqual(audit.warnings, [])
        self.assertNotIn("ip_addr", frame.columns)

    def test_zip_basic_filename_and_invalid_archive(self):
        archive = self.zip_payload([
            ("Spotify Account Data/StreamingHistory_music_0.json", payload([basic("2026-01-01 12:00")])),
            ("StreamingHistory1.JSON", payload([basic("2026-01-02 12:00")])),
            ("StreamingHistory2.json", b"invalid"),
        ])
        frame, audit = import_history([("broken.zip", b"not a zip"), ("good.ZIP", archive)])
        self.assertEqual(len(frame), 2)
        self.assertEqual((audit.files, audit.supported_files), (3, 2))
        self.assertEqual(len(audit.warnings), 2)
        self.assertFalse(audit.errors)

    def test_zip_without_history_or_nested_zip(self):
        archive = self.zip_payload([("account.json", b"private"), ("nested.zip", b"ignored")])
        frame, audit = import_history([("other.zip", archive)])
        self.assertTrue(frame.empty)
        self.assertEqual((audit.files, audit.ignored_members), (0, 2))
        self.assertIn("no recognized", audit.warnings[0])

    def test_import_limits_never_return_a_partial_history(self):
        first = payload([basic("2026-01-01 12:00")])
        archive = self.zip_payload([("StreamingHistory0.json", payload([basic("2026-01-02 12:00")]))])
        inputs = [("first.json", first), ("history.zip", archive)]
        for limit, value in [("MAX_HISTORY_BYTES", len(first)), ("MAX_HISTORY_FILES", 1),
                             ("MAX_HISTORY_ROWS", 1), ("MAX_UPLOADS", 1),
                             ("MAX_UPLOAD_BYTES", len(first)), ("MAX_ARCHIVE_MEMBERS", 0)]:
            with self.subTest(limit=limit), patch("analytics." + limit, value):
                frame, audit = import_history(inputs)
                self.assertTrue(frame.empty)
                self.assertEqual(audit.accepted_rows, 0)
                self.assertTrue(audit.errors)

    def test_zip_with_all_invalid_rows(self):
        archive = self.zip_payload([("StreamingHistory0.json", payload([basic("invalid", ms=0)]))])
        frame, audit = import_history([("history.zip", archive)])
        self.assertTrue(frame.empty)
        self.assertEqual((audit.supported_files, audit.excluded_rows, audit.accepted_rows), (1, 1, 0))

    def test_timestamps_timezone_and_sessions(self):
        rows = [basic("2026-01-02 00:02", ms=120000), basic("2026-01-02 00:05", ms=120000), basic("2026-01-02 00:50", ms=120000)]
        frame, _ = import_history([("basic.json", payload(rows))])
        out = enrich(frame, "America/Los_Angeles", 30)
        self.assertEqual(str(out.day.iloc[0].date()), "2026-01-01")
        self.assertEqual(out.session.tolist(), [1,1,2])

    def test_metrics_and_filtered_discovery(self):
        rows = [basic("2026-01-01 10:00", "A", "One"), basic("2026-01-02 10:00", "A", "One"),
                basic("2026-01-03 10:00", "B", "Two", 120000)]
        frame, _ = import_history([("basic.json", payload(rows))])
        full = enrich(frame, "UTC")
        out = filter_history(full, "2026-01-02", "2026-01-03")
        self.assertEqual(metrics(out)["events"], 2)
        self.assertEqual(metrics(full)["tracks"], 2)
        self.assertAlmostEqual(metrics(full)["repeat_share"], 200/3)
        self.assertEqual(discovery_series(full,out,"2026-01-02","2026-01-03").new_artists.sum(), 1)
        self.assertEqual(len(artist_summary(full)), 2)
        self.assertEqual(len(track_summary(full)), 2)

    def test_listening_profile_thresholds_and_small_samples(self):
        for repeat, expected in [(75, "The Loyal Listener"), (90.6, "The Loyal Listener"),
                                 (35, "The Variety Seeker"), (0, "The Variety Seeker"),
                                 (35.1, "The Mix Maker"), (74.9, "The Mix Maker")]:
            result = listening_profile({"events": 30, "active_days": 7, "repeat_share": repeat})
            self.assertEqual(result[0], expected)
            self.assertIn(f"{repeat:.1f}%", result[1])
        for events, days in [(29, 7), (30, 6), (0, 0)]:
            self.assertEqual(listening_profile({"events": events, "active_days": days,
                                                "repeat_share": 90})[0], "Not enough history yet")

    def test_recent_discoveries_use_eligible_first_seen_and_filtered_minutes(self):
        rows = [basic("2026-01-01 12:00", "Old"),
                basic("2026-02-01 12:00", "Old"),
                basic("2026-02-02 12:00", "New", ms=10000),
                basic("2026-02-03 12:00", "New", ms=120000),
                basic("2026-02-03 12:01", "Excluded", ms=10000),
                basic("2026-03-01 12:00", "Latest")]
        base, _ = import_history([("history.json", payload(rows))])
        full = enrich(base, "UTC")
        filtered = filter_history(full, "2026-02-01", "2026-03-31", min_seconds=30)
        found = first_observed_artists(full, filtered, "2026-02-01", "2026-03-31")
        self.assertEqual(found.artist.tolist(), ["Latest", "New"])
        self.assertEqual(found.first_seen.dt.strftime("%Y-%m-%d").tolist(), ["2026-03-01", "2026-02-02"])
        self.assertEqual(found.minutes.tolist(), [3, 2])
        self.assertEqual(found.events.tolist(), [1, 1])
        self.assertEqual(discovery_series(full, filtered, "2026-02-01", "2026-03-31").new_artists.tolist(), [1, 1])
        only_old = filter_history(full, "2026-02-01", "2026-03-31", ["Old"])
        self.assertTrue(first_observed_artists(full, only_old, "2026-02-01", "2026-03-31").empty)

    def test_rediscovery_equal_windows_and_thresholds(self):
        rows = []
        def add(artist, day, minutes):
            rows.append({"artist": artist, "day": pd.Timestamp(day), "minutes": minutes, "track": "Track"})
        for i in (1, 2, 3):
            add("Declined", f"2026-01-0{i}", 4)
            add("Absent", f"2026-01-0{i}", 5)
            add("Steady", f"2026-01-0{i}", 4)
            add("Small", f"2026-01-0{i}", 3)
            add("Single day", "2026-01-05", 4)
            add("Steady", f"2026-02-0{i}", 4)
        add("Declined", "2026-02-01", 9)
        # Out-of-window rows must not alter the comparison.
        add("Declined", "2025-12-31", 100)
        add("Declined", "2026-03-02", 100)
        df = pd.DataFrame(rows)
        found, status = rediscover_artists(df, "2026-01-01", "2026-03-01")
        self.assertEqual(status, "ok")
        self.assertEqual(found.artist.tolist(), ["Absent", "Declined"])
        self.assertEqual(found.previous_minutes.tolist(), [15, 12])
        self.assertEqual(found.recent_minutes.tolist(), [0, 9])
        self.assertEqual(found.decline_pct.tolist(), [100, 25])
        self.assertEqual(rediscover_artists(df, "2026-01-02", "2026-03-01")[1], "short_range")
        self.assertEqual(rediscover_artists(df[df.artist == "Declined"], "2026-01-01", "2026-03-01")[1], "sparse")
        steady, status = rediscover_artists(df[df.artist == "Steady"], "2026-01-01", "2026-03-01")
        self.assertEqual(status, "ok")
        self.assertTrue(steady.empty)

    def test_end_reason_labels_preserve_unknown_codes(self):
        self.assertEqual(end_reason_label("trackdone"), "Track completed")
        self.assertEqual(end_reason_label("fwdbtn"), "Next button")
        self.assertEqual(end_reason_label("backbtn"), "Previous button")
        self.assertEqual(end_reason_label("unrecognized"), "Other: unrecognized")

    def test_day_gap_and_heatmap(self):
        self.assertEqual(longest_streak(["2026-01-01", "2026-01-02", "2026-01-04"]), 2)
        full = enrich(make_demo())
        daily = daily_trend(full, full.day.min(), full.day.max())
        self.assertAlmostEqual(daily.minutes.sum(), full.minutes.sum())
        heat = hourly_heatmap(full)
        self.assertEqual(heat.shape, (7,24))
        self.assertAlmostEqual(heat.to_numpy().sum(), full.minutes.sum())

    def test_activity_peaks_are_independent_filtered_totals(self):
        rows = [basic("2026-01-01 10:00", ms=120000),
                basic("2026-01-02 10:00", ms=120000),
                basic("2026-01-02 11:00", ms=120000)]
        frame, _ = import_history([("test.json", payload(rows))])
        full = enrich(frame, "UTC")
        result = activity_patterns(hourly_heatmap(full))
        self.assertEqual(result, {"weekdays": [4], "weekday_minutes": 4.0,
                                  "hours": [10], "hour_minutes": 4.0})
        filtered = filter_history(full, "2026-01-01", "2026-01-01")
        self.assertEqual(activity_patterns(hourly_heatmap(filtered)),
                         {"weekdays": [3], "weekday_minutes": 2.0,
                          "hours": [10], "hour_minutes": 2.0})

    def test_activity_peak_ties_and_no_listening(self):
        rows = [basic("2026-01-01 10:00", ms=120000),
                basic("2026-01-02 11:00", ms=120000)]
        frame, _ = import_history([("test.json", payload(rows))])
        heat = hourly_heatmap(enrich(frame, "UTC"))
        self.assertEqual(activity_patterns(heat),
                         {"weekdays": [3, 4], "weekday_minutes": 2.0,
                          "hours": [10, 11], "hour_minutes": 2.0})
        self.assertEqual(activity_patterns(heat * 0),
                         {"weekdays": [], "weekday_minutes": 0.0,
                          "hours": [], "hour_minutes": 0.0})

    def test_known_flags(self):
        self.assertAlmostEqual(known_rate(pd.Series([True, False, None], dtype="boolean")), 50)
        self.assertIsNone(known_rate(pd.Series([None], dtype="boolean")))

    def test_period_comparison_and_effective_artist_count(self):
        rows = [basic("2026-01-01 10:00", "A", "One", 120000), basic("2026-01-03 10:00", "B", "Two", 120000)]
        frame, _ = import_history([("basic.json", payload(rows))])
        df = enrich(frame, "UTC")
        self.assertAlmostEqual(metrics(df)["effective_artists"], 2)
        comparison = compare_windows(df, "2026-01-04", 2)
        self.assertEqual(comparison.events.tolist(), [1,1])
        self.assertEqual(comparison.minutes.tolist(), [2,2])

    def test_fixture(self):
        from pathlib import Path
        fixture = Path(__file__).resolve().parents[1] / "examples" / "demo_history.json"
        frame, audit = import_history([(fixture.name, fixture.read_bytes())])
        self.assertEqual(audit.accepted_rows, 5)
        frame = frame.loc[~frame.private.fillna(False)]
        summary = metrics(enrich(frame, "UTC"))
        self.assertEqual((summary["events"],summary["artists"],summary["tracks"]), (4,3,3))
        self.assertAlmostEqual(frame.minutes.sum(), 9 + 1/6)

    def test_demo_deterministic_and_filter(self):
        a = make_demo()
        b = make_demo()
        pd.testing.assert_frame_equal(a,b)
        full = enrich(a, "UTC")
        out = filter_history(full, full.day.min(), full.day.max(), [full.artist.iloc[0]], 30)
        self.assertTrue(out.minutes.ge(.5).all())
        self.assertEqual(out.artist.nunique(), 1)


if __name__ == "__main__":
    unittest.main()
