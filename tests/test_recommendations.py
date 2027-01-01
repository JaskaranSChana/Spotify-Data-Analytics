"""Offline tests for the two public metadata APIs."""
import io
import json
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, urlsplit

import recommendations as rec

SEED = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
THIRD = "00000000-0000-4000-8000-000000000003"


def artist_row(mbid, name):
    return {"similar_artist_mbid": mbid, "similar_artist_name": name,
            "recording_mbid": "ignored", "total_listen_count": 300}


class RecommendationTests(unittest.TestCase):
    def setUp(self):
        rate = patch.object(rec, "_LAST_REQUEST", 0.0)
        rate.start()
        self.addCleanup(rate.stop)
        sleep = patch.object(rec.time, "sleep")
        sleep.start()
        self.addCleanup(sleep.stop)

    def response(self, payload):
        response = MagicMock()
        response.__enter__.return_value = io.BytesIO(json.dumps(payload).encode())
        return response

    def test_search_explicit_query_identity_and_deduplication(self):
        payload = {"artists": [
            {"id": SEED, "name": "Same Name", "disambiguation": "US band", "type": "Group", "country": "US"},
            {"id": OTHER, "name": "Same Name", "disambiguation": "Canadian singer", "type": "Person"},
            {"id": SEED, "name": "duplicate"}, {"id": "bad", "name": "invalid"},
            {"id": THIRD, "name": ""},
        ]}
        with patch.object(rec, "urlopen", return_value=self.response(payload)) as fetch:
            results = rec.search_artists('  Same "Name" & Friends  ')
        self.assertEqual([a.mbid for a in results], [SEED, OTHER])
        self.assertEqual(results[0].details, "US band · Group · US")
        request = fetch.call_args.args[0]
        parts = urlsplit(request.full_url)
        self.assertEqual((parts.scheme, parts.netloc, parts.path), ("https", "musicbrainz.org", "/ws/2/artist/"))
        self.assertEqual(parse_qs(parts.query), {"query": ['artist:"Same \\"Name\\" & Friends"'], "fmt": ["json"], "limit": ["12"]})
        self.assertEqual(fetch.call_args.kwargs["timeout"], 8)
        self.assertIn("Soundprint", request.get_header("User-agent"))
        self.assertIsNone(request.get_header("Authorization"))

    def test_similar_modes_exclude_seed_and_duplicate_ids(self):
        payload = {SEED: [artist_row(SEED, "Seed")], OTHER: [artist_row(OTHER, "Zulu"), artist_row(OTHER, "Zulu")],
                   THIRD: [artist_row(THIRD, "Alpha")]}
        for name, api_mode in rec.MODES.items():
            with self.subTest(name=name), patch.object(rec, "urlopen", return_value=self.response(payload)) as fetch:
                results = rec.similar_artists(SEED, name)
                self.assertEqual([a.name for a in results], ["Alpha", "Zulu"])
                self.assertEqual([a.mbid for a in results], [THIRD, OTHER])
                parts = urlsplit(fetch.call_args.args[0].full_url)
                self.assertEqual(parts.netloc, "api.listenbrainz.org")
                self.assertEqual(parts.path, f"/1/lb-radio/artist/{SEED}")
                self.assertEqual(parse_qs(parts.query), {"mode": [api_mode], "max_similar_artists": ["9"],
                                 "max_recordings_per_artist": ["1"], "pop_begin": ["0"], "pop_end": ["100"]})
                self.assertEqual(results[0].url, f"https://musicbrainz.org/artist/{THIRD}")

    def test_empty_responses_and_seed_only(self):
        with patch.object(rec, "urlopen", return_value=self.response({"artists": []})):
            self.assertEqual(rec.search_artists("Unknown"), [])
        for payload in ({}, {SEED: [artist_row(SEED, "Seed")]}):
            with patch.object(rec, "urlopen", return_value=self.response(payload)):
                self.assertEqual(rec.similar_artists(SEED, "Balanced"), [])

    def test_invalid_inputs_never_call_network(self):
        with patch.object(rec, "urlopen") as fetch:
            for name in ("", "   ", "x" * 121):
                with self.assertRaises(rec.RecommendationError):
                    rec.search_artists(name)
            for mbid, mode in (("../other", "Similar"), (SEED, "unknown"), (None, "Balanced")):
                with self.assertRaises(rec.RecommendationError):
                    rec.similar_artists(mbid, mode)
            fetch.assert_not_called()

    def test_invalid_response_shapes(self):
        cases = [({"count": 1}, rec.search_artists, ("Artist",)),
                 ({"artists": [{"id": "invalid", "name": "Artist"}]}, rec.search_artists, ("Artist",)),
                 ({"error": "private response"}, rec.similar_artists, (SEED, "Similar")),
                 ({SEED: [{"similar_artist_mbid": "invalid"}]}, rec.similar_artists, (SEED, "Similar"))]
        for payload, method, args in cases:
            with self.subTest(payload=payload), patch.object(rec, "urlopen", return_value=self.response(payload)):
                with self.assertRaises(rec.RecommendationError):
                    method(*args)

    def test_service_errors_use_safe_message(self):
        for error, message in (
            (HTTPError("https://example.org", 429, "private query", {}, None), "rate-limited"),
            (HTTPError("https://example.org", 500, "private query", {}, None), "could not complete"),
            (URLError("private query"), "Could not reach"),
            (TimeoutError("private query"), "Could not reach"),
        ):
            with self.subTest(error=error), patch.object(rec, "urlopen", side_effect=error):
                with self.assertRaises(rec.RecommendationError) as outcome:
                    rec.search_artists("private query")
                self.assertIn(message, str(outcome.exception))
                self.assertNotIn("private query", str(outcome.exception))

    def test_response_size_and_malformed_json(self):
        for content, msg in ((b"!" * (rec.MAX_RESPONSE_BYTES + 1), "too much data"), (b"not json", "unreadable")):
            response = MagicMock()
            response.__enter__.return_value = io.BytesIO(content)
            with patch.object(rec, "urlopen", return_value=response):
                with self.assertRaisesRegex(rec.RecommendationError, msg):
                    rec.search_artists("Artist")


if __name__ == "__main__":
    unittest.main()
