import json
import unittest
import pandas as pd
from analytics import (activity_patterns, import_history, make_demo, enrich, filter_history, metrics,
                       daily_trend, hourly_heatmap, discovery_series, longest_streak,
                       artist_summary, track_summary, known_rate, compare_windows)


def payload(rows):
    return json.dumps(rows).encode()


def basic(time, artist="A", track="One", ms=180000):
    return {"endTime": time, "artistName": artist, "trackName": track, "msPlayed": ms}


def extended(time, artist="A", track="One", ms=180000, skipped=None, **extra):
    return {"ts": time, "master_metadata_album_artist_name": artist,
            "master_metadata_track_name": track, "ms_played": ms, "skipped": skipped, **extra}


class AnalyticsTests(unittest.TestCase):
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
