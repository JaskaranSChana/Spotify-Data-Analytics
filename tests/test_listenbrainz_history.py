"""Offline tests for bounded public-profile snapshots."""
from datetime import datetime, timezone
import unittest
from unittest.mock import patch
from urllib.parse import urlsplit, parse_qs

import listenbrainz_history as lb
import recommendations as rec


NOW = datetime(2026, 6, 1, tzinfo=timezone.utc)


def row(timestamp, artist, track):
    return {"listened_at": timestamp, "track_metadata": {
        "artist_name": artist, "track_name": track, "additional_info": {
            "duration_ms": 400000, "username": "not retained", "private": True,
        },
    }}


def payload(rows, username="Test User"):
    return {"payload": {"user_name": username, "listens": rows}}


class ListenBrainzHistoryTests(unittest.TestCase):
    def test_bounded_request_uses_encoded_username_and_no_token(self):
        with patch.object(rec, "_json_request", return_value=payload([row(5, "A", "Song")])) as request:
            snapshot = lb.fetch_recent(" Test User ")
        url, service = request.call_args.args
        self.assertEqual(urlsplit(url).netloc, "api.listenbrainz.org")
        self.assertEqual(urlsplit(url).path, "/1/user/Test%20User/listens")
        self.assertEqual(parse_qs(urlsplit(url).query), {"count": ["100"]})
        self.assertEqual(service, "ListenBrainz")
        self.assertEqual(request.call_args.kwargs, {"max_bytes": lb.MAX_RESPONSE_BYTES, "max_attempts": 2})
        self.assertEqual(snapshot.username, "Test User")
        self.assertEqual(snapshot.listens, (lb.Listen(5, "A", "Song"),))

    def test_username_validation_no_network(self):
        with patch.object(rec, "_json_request") as request:
            for invalid in ("", "  ", "..", "https://listenbrainz.org/foo", "abc@example.com",
                            "a/b", "a%2fb", "a?b", "a\x00b", "a"*101, None):
                with self.subTest(invalid=invalid), self.assertRaises(rec.RecommendationError):
                    lb.fetch_recent(invalid)
            request.assert_not_called()

    def test_rows_are_counted_not_duration_estimated(self):
        rows = [row(100, "Artist A", "Same song"), row(300, " artist A ", "same song"),
                row(200, "Artist B", "Same song"), row(400, "Artist A", "Another song"),
                row(0, "Invalid", "Zero"), row(True, "Invalid", "Boolean"),
                row(10, "", "Missing artist"), {"listened_at": 9}, None]
        snapshot = lb.parse_snapshot(payload(rows), "Test User", NOW)
        self.assertEqual(snapshot.received, 9)
        self.assertEqual(snapshot.excluded, 5)
        self.assertEqual(len(snapshot.listens), 4)
        self.assertEqual([x.timestamp for x in snapshot.listens], [400, 300, 200, 100])
        self.assertEqual(snapshot.unique_artists, 2)
        self.assertEqual(snapshot.unique_tracks, 3)
        self.assertEqual(snapshot.top_artists(), [("Artist A", 3), ("Artist B", 1)])
        self.assertFalse(hasattr(snapshot.listens[0], "duration"))
        self.assertFalse(hasattr(snapshot.listens[0], "private"))
        self.assertEqual(snapshot.refreshed_at, NOW)

    def test_count_based_overview_groups_utc_dates_and_normalized_pairs(self):
        def ts(y, m, d, h=0):
            return int(datetime(y, m, d, h, tzinfo=timezone.utc).timestamp())
        snapshot = lb.parse_snapshot(payload([
            row(ts(2026, 5, 31, 23), "Artist A", "Song"),
            row(ts(2026, 6, 1), " artist a ", "song"),
            row(ts(2026, 6, 1), "Artist B", "Song"),
            row(ts(2026, 6, 3), "Artist A", "New song"),
        ]), "Test User", NOW)
        self.assertEqual(snapshot.active_days, 3)
        self.assertEqual(snapshot.counts_over_time(), [
            ("2026-05-31", 1), ("2026-06-01", 2), ("2026-06-03", 1)])
        self.assertEqual(snapshot.counts_over_time(monthly=True), [
            ("2026-05-01", 1), ("2026-06-01", 3)])
        self.assertEqual(snapshot.weekday_counts(), [2, 0, 1, 0, 0, 0, 1])
        self.assertEqual(snapshot.unique_tracks, 3)
        self.assertEqual(snapshot.top_tracks(), [
            ("artist a", "song", 2), ("Artist A", "New song", 1), ("Artist B", "Song", 1)])
        self.assertEqual(len(snapshot.top_tracks(1)), 1)

    def test_empty_valid_profile(self):
        snapshot = lb.parse_snapshot(payload([]), "Test User", NOW)
        self.assertEqual(snapshot.listens, ())
        self.assertEqual(snapshot.unique_tracks, 0)
        self.assertEqual(snapshot.top_artists(), [])
        self.assertEqual(snapshot.active_days, 0)
        self.assertEqual(snapshot.counts_over_time(), [])
        self.assertEqual(snapshot.weekday_counts(), [0] * 7)
        self.assertEqual(snapshot.top_tracks(), [])

    def test_malformed_wrong_profile_and_oversized_rejected(self):
        for data in (None, {}, {"payload": {"listens": "bad"}}, payload([], "Different"),
                     payload([None]), payload([row(1, "A", "B")] * 101)):
            with self.subTest(data_type=type(data)), self.assertRaises(rec.RecommendationError):
                lb.parse_snapshot(data, "Test User", NOW)

    def test_repeat_listens_not_deduplicated_or_accumulated(self):
        first = lb.parse_snapshot(payload([row(1, "A", "B"), row(1, "A", "B")]), "Test User", NOW)
        second = lb.parse_snapshot(payload([row(2, "C", "D")]), "Test User", NOW)
        self.assertEqual(len(first.listens), 2)
        self.assertEqual(len(second.listens), 1)
        self.assertEqual(second.top_artists(), [("C", 1)])


if __name__ == "__main__":
    unittest.main()
