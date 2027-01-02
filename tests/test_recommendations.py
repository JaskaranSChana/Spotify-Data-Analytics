"""Offline tests for the two public metadata APIs."""
from collections import OrderedDict
import io
import json
import unittest
from unittest.mock import MagicMock, patch
from urllib.error import HTTPError, URLError
from urllib.parse import parse_qs, unquote, urlsplit

import recommendations as rec

SEED = "00000000-0000-4000-8000-000000000001"
OTHER = "00000000-0000-4000-8000-000000000002"
THIRD = "00000000-0000-4000-8000-000000000003"
TRACK_A = "00000000-0000-4000-8000-000000000004"
TRACK_B = "00000000-0000-4000-8000-000000000005"
TRACK_SEED = "00000000-0000-4000-8000-000000000006"
TRACK_UNRELATED = "00000000-0000-4000-8000-000000000007"


def artist_row(mbid, name, recording="ignored"):
    return {"similar_artist_mbid": mbid, "similar_artist_name": name,
            "recording_mbid": recording, "total_listen_count": 300}


def recording_row(mbid, title, name):
    return {"id": mbid, "title": title, "artist-credit": [{"name": name, "joinphrase": "", "artist": {"name": name}}]}


def lb_recording(title, credit):
    return {"recording": {"name": title}, "artist": {"name": credit}}


class RecommendationTests(unittest.TestCase):
    def setUp(self):
        self.clock = 100.0
        def advance(seconds):
            self.clock += seconds
        for mock in (
            patch.object(rec, "_LAST_REQUEST", 0.0),
            patch.object(rec, "_RETRY_NOT_BEFORE", {}),
            patch.object(rec, "_TRACK_CACHE", OrderedDict()),
            patch.object(rec.time, "monotonic", side_effect=lambda: self.clock),
            patch.object(rec.time, "sleep", side_effect=advance),
        ):
            mock.start()
            self.addCleanup(mock.stop)

    def response(self, payload, headers=None):
        response = MagicMock()
        body = io.BytesIO(json.dumps(payload).encode())
        body.headers = headers or {}
        response.__enter__.return_value = body
        return response

    def test_personalized_combines_seeds_and_excludes_known_names(self):
        seeds = [rec.TasteSeed(rec.Artist(SEED, "Favorite A"), 100.0),
                 rec.TasteSeed(rec.Artist(OTHER, "Favorite B"), 20.0)]
        new = rec.Artist(THIRD, "New artist")
        known = rec.Artist(TRACK_UNRELATED, "  KNOWN artist  ")
        second = rec.Artist(TRACK_SEED, "Another new artist")
        song_a = rec.Track(TRACK_A, "Different song", "New artist")
        song_b = rec.Track(TRACK_B, "Already heard", "Known artist")
        with patch.object(rec, "_radio_candidates", side_effect=[
            ([new, known], [TRACK_A, TRACK_B]),
            ([new, second], [TRACK_A]),
        ]) as radio, patch.object(rec, "retry_tracks", return_value=rec.TrackLoad([song_b, song_a])) as metadata:
            result = rec.personalize(seeds, {"Known artist"}, {("known artist", "ALREADY HEARD")})
        self.assertEqual(radio.call_args_list[0].args, (SEED, "Balanced"))
        self.assertEqual(radio.call_args_list[1].args, (OTHER, "Balanced"))
        metadata.assert_called_once_with([TRACK_A, TRACK_B])
        self.assertEqual(result.artists, [new, second])
        self.assertEqual(result.tracks, [song_a])
        self.assertEqual(result.artist_reasons[THIRD], ("Favorite A", "Favorite B"))
        self.assertEqual(result.track_reasons[TRACK_A], ("Favorite A", "Favorite B"))

    def test_personalized_weights_and_partial_failure(self):
        seeds = [rec.TasteSeed(rec.Artist(SEED, "Favorite A"), 100),
                 rec.TasteSeed(rec.Artist(OTHER, "Favorite B"), 20)]
        first = rec.Artist(THIRD, "Zulu")
        second = rec.Artist(TRACK_SEED, "Alpha")
        with patch.object(rec, "_radio_candidates", side_effect=[([first], []), ([second], [])]), \
             patch.object(rec, "retry_tracks") as details:
            result = rec.personalize(seeds, set(), set())
        self.assertEqual(result.artists, [first, second])
        details.assert_not_called()
        with patch.object(rec, "_radio_candidates", side_effect=[
            rec.RecommendationError("Unavailable"), ([second], []),
        ]):
            result = rec.personalize(seeds, set(), set())
        self.assertEqual(result.artists, [second])
        self.assertIn("1 of 2", result.notice)
        with patch.object(rec, "_radio_candidates", side_effect=rec.RecommendationError("Unavailable")):
            with self.assertRaises(rec.RecommendationError):
                rec.personalize(seeds, set(), set())

    def test_personalized_validates_seed_limit_and_duplicate_ids(self):
        seed = rec.TasteSeed(rec.Artist(SEED, "Favorite"), 12)
        with patch.object(rec, "_radio_candidates") as radio:
            for seeds in ([], [seed, seed], [seed] * 4,
                          [rec.TasteSeed(seed.artist, float("nan"))],
                          [rec.TasteSeed(seed.artist, 0)]):
                with self.subTest(seeds=seeds), self.assertRaises(rec.RecommendationError):
                    rec.personalize(seeds, set(), set())
            radio.assert_not_called()

    def test_personalized_limits_metadata_and_keeps_partial_results(self):
        seeds = [rec.TasteSeed(rec.Artist(SEED, "Favorite A"), 5),
                 rec.TasteSeed(rec.Artist(OTHER, "Favorite B"), 2)]
        ids = [f"00000000-0000-4000-8000-{i:012d}" for i in range(20, 36)]
        related = rec.Artist(THIRD, "Related")
        song = rec.Track(ids[0], "Fresh track", "Related")
        with patch.object(rec, "_radio_candidates", side_effect=[
            ([related], ids[:8]), ([related], ids[8:]),
        ]), patch.object(rec, "retry_tracks", return_value=rec.TrackLoad(
            [song], (ids[1],), "Some song details are temporarily unavailable.")) as details:
            result = rec.personalize(seeds, set(), set())
        details.assert_called_once_with(ids[:8])
        self.assertEqual(result.tracks, [song])
        self.assertEqual(result.artists, [related])
        self.assertIn("temporarily unavailable", result.notice)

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

    def test_discover_batches_exact_recording_ids_and_preserves_artist_credits(self):
        radio = {
            SEED: [artist_row(SEED, "Seed", TRACK_SEED)],
            OTHER: [artist_row(OTHER, "Zulu", TRACK_A), artist_row(OTHER, "Zulu", TRACK_A)],
            THIRD: [artist_row(THIRD, "Alpha", TRACK_B)],
        }
        record_a = recording_row(TRACK_A, "Song / title & more", "Zulu")
        record_a["artist-credit"][0]["joinphrase"] = " feat. "
        record_a["artist-credit"].append({"artist": {"name": "Guest"}, "joinphrase": ""})
        details = {"recordings": [
            recording_row(TRACK_UNRELATED, "Never requested", "Unrelated"),
            record_a, recording_row(TRACK_B, "Another song", "Alpha"),
            recording_row(TRACK_SEED, "Seed song", "Seed"),
            record_a,
        ]}
        with patch.object(rec, "urlopen", side_effect=[self.response(radio), self.response({}), self.response(details)]) as fetch:
            result = rec.discover(SEED, "Explore")
        self.assertEqual([a.name for a in result.artists], ["Alpha", "Zulu"])
        self.assertEqual([(t.title, t.artist_credit) for t in result.tracks],
                         [("Another song", "Alpha"), ("Song / title & more", "Zulu feat. Guest")])
        self.assertEqual(result.track_notice, "")
        self.assertEqual(fetch.call_count, 3)
        parts = urlsplit(fetch.call_args_list[2].args[0].full_url)
        self.assertEqual((parts.scheme, parts.netloc, parts.path), ("https", "musicbrainz.org", "/ws/2/recording/"))
        self.assertEqual(parse_qs(parts.query), {"query": [f'rid:"{TRACK_B}" OR rid:"{TRACK_A}"'], "fmt": ["json"], "limit": ["2"]})
        self.assertEqual(result.tracks[1].url, f"https://musicbrainz.org/recording/{TRACK_A}")
        spotify = urlsplit(result.tracks[1].spotify_url)
        self.assertEqual(spotify.netloc, "open.spotify.com")
        self.assertEqual(unquote(spotify.path), "/search/Song / title & more Zulu feat. Guest")
        self.assertEqual(result.artists[0].spotify_url, "https://open.spotify.com/search/Alpha")

    def test_recording_details_deduplicate_display_names_and_skip_invalid_or_unrequested(self):
        radio = {OTHER: [artist_row(OTHER, "Zulu", TRACK_A)],
                 THIRD: [artist_row(THIRD, "Alpha", TRACK_B)]}
        details = {"recordings": [
            recording_row(TRACK_A, "SAME", "Credit"),
            {"id": TRACK_A, "title": "Ignored duplicate", "artist-credit": []},
            recording_row(TRACK_B, "same", "credit"),
            recording_row(TRACK_UNRELATED, "Unrequested", "Unrequested"),
        ]}
        with patch.object(rec, "urlopen", side_effect=[self.response(radio), self.response({}), self.response(details)]):
            result = rec.discover(SEED, "Similar")
        self.assertEqual(len(result.artists), 2)
        self.assertEqual(len(result.tracks), 1)
        self.assertEqual(result.tracks[0].mbid, TRACK_B)

    def test_missing_or_seed_recordings_never_query_musicbrainz(self):
        radio = {SEED: [artist_row(SEED, "Seed", TRACK_SEED)],
                 OTHER: [artist_row(OTHER, "Zulu", TRACK_SEED)],
                 THIRD: [artist_row(THIRD, "Alpha", "../invalid")]}
        with patch.object(rec, "urlopen", return_value=self.response(radio)) as fetch:
            result = rec.discover(SEED, "Similar")
        self.assertEqual(len(result.artists), 2)
        self.assertEqual(result.tracks, [])
        self.assertIn("No song details", result.track_notice)
        fetch.assert_called_once()

    def test_recording_error_keeps_artist_suggestions(self):
        radio = {OTHER: [artist_row(OTHER, "Zulu", TRACK_A)]}
        for error_response in (URLError("private info"), self.response({"unexpected": []}),
                               self.response({"recordings": [{"id": TRACK_A, "title": "Missing credits"}]})):
            with self.subTest(error_response=error_response), patch.object(
                rec, "urlopen", side_effect=[self.response(radio), self.response({})] + (
                    [error_response] * rec._MAX_ATTEMPTS if isinstance(error_response, URLError) else [error_response]
                )
            ):
                result = rec.discover(SEED, "Balanced")
                self.assertEqual([a.name for a in result.artists], ["Zulu"])
                self.assertEqual(result.tracks, [])
                self.assertTrue(result.track_notice)
                self.assertNotIn("private info", result.track_notice)
                self.assertEqual(result.pending_recording_ids, (TRACK_A,))
                rec._RETRY_NOT_BEFORE.clear()

    def test_spotify_search_url_escapes_unicode_and_query_characters(self):
        artist = rec.Artist(OTHER, "ਦਿਲਜੀਤ / &?#")
        spotify = urlsplit(artist.spotify_url)
        self.assertEqual((spotify.scheme, spotify.netloc, spotify.query, spotify.fragment),
                         ("https", "open.spotify.com", "", ""))
        self.assertEqual(unquote(spotify.path), "/search/ਦਿਲਜੀਤ / &?#")
        self.assertIn("%2F", spotify.path)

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
            rec._RETRY_NOT_BEFORE.clear()
            with self.subTest(error=error), patch.object(rec, "urlopen", side_effect=error):
                with self.assertRaises(rec.RecommendationError) as outcome:
                    rec.search_artists("private query")
                self.assertIn(message, str(outcome.exception))
                self.assertNotIn("private query", str(outcome.exception))

    @patch.object(rec, "_listenbrainz_recording_details", return_value={})
    def test_busy_then_success_retries_once_and_honors_retry_after(self, primary):
        busy = HTTPError("https://example.org", 503, "busy", {"Retry-After": "3"}, None)
        payload = {"recordings": [recording_row(TRACK_A, "Song", "Credit")]}
        with patch.object(rec, "urlopen", side_effect=[busy, self.response(payload)]) as fetch:
            result = rec.retry_tracks([TRACK_A])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(result.tracks[0].title, "Song")
        self.assertEqual(result.pending_recording_ids, ())
        self.assertEqual(result.track_notice, "")
        self.assertGreaterEqual(self.clock, 103.0)

    @patch.object(rec, "_listenbrainz_recording_details", return_value={})
    def test_long_retry_after_prevents_repeat_clicks_until_cooldown_expires(self, primary):
        busy = HTTPError("https://example.org", 429, "busy", {"Retry-After": "60"}, None)
        payload = {"recordings": [recording_row(TRACK_A, "Song", "Credit")]}
        with patch.object(rec, "urlopen", side_effect=[busy, self.response(payload)]) as fetch:
            first = rec.retry_tracks([TRACK_A])
            second = rec.retry_tracks([TRACK_A])
            self.assertEqual(fetch.call_count, 1)
            self.assertEqual(first.pending_recording_ids, (TRACK_A,))
            self.assertEqual(second.pending_recording_ids, (TRACK_A,))
            self.clock += 60
            third = rec.retry_tracks([TRACK_A])
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(third.tracks[0].title, "Song")

    @patch.object(rec, "_listenbrainz_recording_details", return_value={})
    def test_permanent_error_not_retried(self, primary):
        error = HTTPError("https://example.org", 400, "bad", {}, None)
        with patch.object(rec, "urlopen", side_effect=error) as fetch:
            result = rec.retry_tracks([TRACK_A])
        self.assertEqual(result.pending_recording_ids, (TRACK_A,))
        fetch.assert_called_once()

    @patch.object(rec, "_listenbrainz_recording_details", return_value={})
    def test_partial_results_retry_only_missing_and_keep_success_on_error(self, primary):
        first_payload = {"recordings": [recording_row(TRACK_A, "First song", "Alpha")]}
        second_payload = {"recordings": [recording_row(TRACK_B, "Second song", "Beta")]}
        unavailable = HTTPError("https://example.org", 503, "busy", {}, None)
        with patch.object(rec, "urlopen", side_effect=[
            self.response(first_payload), unavailable, unavailable, unavailable,
            self.response(second_payload),
        ]) as fetch:
            first = rec.retry_tracks([TRACK_A, TRACK_B])
            self.assertEqual([t.mbid for t in first.tracks], [TRACK_A])
            self.assertEqual(first.pending_recording_ids, (TRACK_B,))
            failed = rec.retry_tracks(first.pending_recording_ids, first.tracks)
            self.assertEqual(failed.tracks, first.tracks)
            self.assertEqual(failed.pending_recording_ids, (TRACK_B,))
            self.assertEqual(fetch.call_count, 4)
            for call in fetch.call_args_list[1:]:
                self.assertEqual(parse_qs(urlsplit(call.args[0].full_url).query)["query"], [f'rid:"{TRACK_B}"'])
            self.clock += 8
            complete = rec.retry_tracks(failed.pending_recording_ids, failed.tracks)
            self.assertEqual([t.mbid for t in complete.tracks], [TRACK_A, TRACK_B])
            self.assertEqual(complete.pending_recording_ids, ())
            cached = rec.retry_tracks([TRACK_A, TRACK_B])
        self.assertEqual(fetch.call_count, 5)
        self.assertEqual(cached.tracks, complete.tracks)

    def test_cache_expires_and_is_bounded(self):
        payload = {TRACK_A: lb_recording("Song", "Credit")}
        with patch.object(rec, "urlopen", side_effect=[self.response(payload), self.response(payload)]) as fetch:
            rec.retry_tracks([TRACK_A])
            rec.retry_tracks([TRACK_A])
            self.assertEqual(fetch.call_count, 1)
            self.clock += rec._CACHE_TTL + 1
            rec.retry_tracks([TRACK_A])
            self.assertEqual(fetch.call_count, 2)
        with patch.object(rec, "_CACHE_CAPACITY", 1):
            rec._cache_tracks({TRACK_B: rec.Track(TRACK_B, "Second", "Credit")})
            self.assertEqual(list(rec._TRACK_CACHE), [TRACK_B])

    def test_listenbrainz_full_batch_skips_musicbrainz(self):
        radio = {OTHER: [artist_row(OTHER, "Zulu", TRACK_A)],
                 THIRD: [artist_row(THIRD, "Alpha", TRACK_B)]}
        details = {
            TRACK_A: lb_recording("Song / title & more", "Zulu feat. Guest"),
            TRACK_B: lb_recording("Another song", "Alpha"),
            TRACK_UNRELATED: lb_recording("Not requested", "Unrelated"),
        }
        with patch.object(rec, "urlopen", side_effect=[self.response(radio), self.response(details)]) as fetch:
            result = rec.discover(SEED, "Balanced")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual([t.mbid for t in result.tracks], [TRACK_B, TRACK_A])
        self.assertEqual(result.tracks[1].artist_credit, "Zulu feat. Guest")
        self.assertEqual(result.track_notice, "")
        self.assertEqual(result.pending_recording_ids, ())
        url = urlsplit(fetch.call_args_list[1].args[0].full_url)
        self.assertEqual((url.scheme, url.netloc, url.path), ("https", "api.listenbrainz.org", "/1/metadata/recording/"))
        self.assertEqual(parse_qs(url.query), {"recording_mbids": [f"{TRACK_B},{TRACK_A}"], "inc": ["artist"]})

    def test_listenbrainz_partial_fallback_only_requests_missing_ids(self):
        primary = {TRACK_A: lb_recording("First song", "Alpha"),
                   TRACK_B: {"recording": {"name": "Missing credit"}, "artist": None},
                   TRACK_UNRELATED: lb_recording("Unrequested", "Other")}
        fallback = {"recordings": [recording_row(TRACK_B, "Second song", "Beta"),
                                    recording_row(TRACK_A, "Should not replace", "Other")]}
        with patch.object(rec, "urlopen", side_effect=[self.response(primary), self.response(fallback)]) as fetch:
            result = rec.retry_tracks([TRACK_A, TRACK_B, "invalid"])
        self.assertEqual([t.title for t in result.tracks], ["First song", "Second song"])
        self.assertEqual(result.pending_recording_ids, ())
        query = parse_qs(urlsplit(fetch.call_args_list[1].args[0].full_url).query)
        self.assertEqual(query, {"query": [f'rid:"{TRACK_B}"'], "fmt": ["json"], "limit": ["1"]})
        self.assertEqual(fetch.call_count, 2)

    def test_listenbrainz_quota_exhausted_uses_fallback_without_extra_primary_calls(self):
        busy = HTTPError("https://example.org", 429, "busy", {"X-RateLimit-Reset-In": "60"}, None)
        fallback_a = {"recordings": [recording_row(TRACK_A, "First", "Alpha")]}
        fallback_b = {"recordings": [recording_row(TRACK_B, "Second", "Beta")]}
        with patch.object(rec, "urlopen", side_effect=[
            busy, self.response(fallback_a), self.response(fallback_b),
        ]) as fetch:
            first = rec.retry_tracks([TRACK_A])
            second = rec.retry_tracks([TRACK_B])
        self.assertEqual(first.tracks[0].title, "First")
        self.assertEqual(second.tracks[0].title, "Second")
        self.assertEqual([urlsplit(c.args[0].full_url).netloc for c in fetch.call_args_list],
                         ["api.listenbrainz.org", "musicbrainz.org", "musicbrainz.org"])
        self.assertGreater(rec._RETRY_NOT_BEFORE["ListenBrainz"], self.clock)

    def test_listenbrainz_success_headers_pause_future_primary_calls(self):
        radio = {OTHER: [artist_row(OTHER, "Alpha", TRACK_A)]}
        fallback = {"recordings": [recording_row(TRACK_A, "Song", "Alpha")]}
        with patch.object(rec, "urlopen", side_effect=[
            self.response(radio, {"X-RateLimit-Remaining": "0", "X-RateLimit-Reset-In": "30"}),
            self.response(fallback),
        ]) as fetch:
            result = rec.discover(SEED, "Balanced")
        self.assertEqual(result.tracks[0].title, "Song")
        self.assertEqual(fetch.call_count, 2)
        self.assertEqual(urlsplit(fetch.call_args_list[1].args[0].full_url).netloc, "musicbrainz.org")

    def test_both_providers_fail_preserves_partial_primary_result_and_retry(self):
        primary = {TRACK_A: lb_recording("First", "Alpha")}
        busy = HTTPError("https://example.org", 503, "busy", {"Retry-After": "30"}, None)
        with patch.object(rec, "urlopen", side_effect=[
            self.response(primary), busy, self.response({TRACK_B: lb_recording("Second", "Beta")})
        ]) as fetch:
            result = rec.retry_tracks([TRACK_A, TRACK_B])
            self.assertEqual([t.title for t in result.tracks], ["First"])
            self.assertEqual(result.pending_recording_ids, (TRACK_B,))
            self.assertIn("temporarily unavailable", result.track_notice)
            updated = rec.retry_tracks(result.pending_recording_ids, result.tracks)
        self.assertEqual([t.title for t in updated.tracks], ["First", "Second"])
        self.assertEqual(updated.pending_recording_ids, ())
        self.assertEqual(updated.track_notice, "")
        self.assertEqual(fetch.call_count, 3)
        self.assertEqual(parse_qs(urlsplit(fetch.call_args_list[-1].args[0].full_url).query),
                         {"recording_mbids": [TRACK_B], "inc": ["artist"]})

    def test_primary_transient_retry_is_bounded_before_fallback(self):
        fallback = {"recordings": [recording_row(TRACK_A, "Song", "Alpha")]}
        with patch.object(rec, "urlopen", side_effect=[
            URLError("private"), URLError("private"), self.response(fallback),
        ]) as fetch:
            result = rec.retry_tracks([TRACK_A])
        self.assertEqual(result.tracks[0].title, "Song")
        self.assertEqual(result.track_notice, "")
        self.assertEqual([urlsplit(c.args[0].full_url).netloc for c in fetch.call_args_list],
                         ["api.listenbrainz.org", "api.listenbrainz.org", "musicbrainz.org"])

    def test_response_size_and_malformed_json(self):
        for content, msg in ((b"!" * (rec.MAX_RESPONSE_BYTES + 1), "too much data"), (b"not json", "unreadable")):
            response = MagicMock()
            response.__enter__.return_value = io.BytesIO(content)
            with patch.object(rec, "urlopen", return_value=response):
                with self.assertRaisesRegex(rec.RecommendationError, msg):
                    rec.search_artists("Artist")


if __name__ == "__main__":
    unittest.main()
