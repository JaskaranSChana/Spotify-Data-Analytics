import json
import unittest
from unittest.mock import patch

import recommendations as rec
from pathlib import Path

from streamlit.testing.v1 import AppTest

ROOT = Path(__file__).resolve().parents[1]


class AppTests(unittest.TestCase):
    def start(self):
        at = AppTest.from_file(str(ROOT / "app.py"), default_timeout=30).run()
        self.assertFalse(at.exception, str(at.exception))
        return at

    def test_welcome_and_every_demo_page(self):
        at = self.start()
        self.assertEqual(at.title[0].value, "Overview")
        self.assertEqual(at.button(key="welcome_demo").label, "Explore demo")
        self.assertEqual(len(at.metric), 0)
        at.button(key="welcome_demo").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertGreater(len(at.metric), 0)
        for section in ["Listening activity", "Artists & tracks", "Discover", "Data & account", "Overview"]:
            at.radio(key="navigation").set_value(section).run()
            self.assertFalse(at.exception, f"{section}: {at.exception}")
            self.assertEqual(at.title[0].value, section)
            for figure in at.get("plotly_chart"):
                layout = json.loads(figure.proto.spec)["layout"]
                self.assertEqual(layout["font"]["size"], 12)
                self.assertEqual(layout["legend"]["font"]["size"], 12)
                self.assertEqual(layout["xaxis"]["tickfont"]["size"], 12)
                self.assertEqual(layout["yaxis"]["tickfont"]["size"], 12)


    def test_polished_overview_preserves_metrics_and_charts(self):
        at = self.start()
        at.button(key="welcome_demo").click().run()
        self.assertEqual([t.value for t in at.title], ["Overview"])
        self.assertNotIn("Listening overview", [h.value for h in at.header])
        self.assertTrue(any("Fictional demo" in c.value for c in at.caption))
        self.assertFalse(any("fictional listening data" in i.value.lower() for i in at.info))
        self.assertEqual(at.button(key="overview_import").proto.type, "primary")
        self.assertEqual([m.label for m in at.metric[:4]],
                         ["Listening hours", "Listening events", "Unique artists", "Unique tracks"])
        for label in ["Active days", "Longest active streak", "Events on repeat tracks"]:
            self.assertIn(label, [m.label for m in at.metric])
        self.assertIn("Listening insights", [h.value for h in at.subheader])
        charts = at.get("plotly_chart")
        trend = next(c for c in charts if c.proto.id.endswith("-overview_time"))
        self.assertEqual(json.loads(trend.proto.spec)["data"][0]["type"], "scatter")
        at.get("button_group")[0].set_value("Monthly").run()
        self.assertFalse(at.exception, str(at.exception))
        trend = next(c for c in at.get("plotly_chart") if c.proto.id.endswith("-overview_time"))
        self.assertEqual(json.loads(trend.proto.spec)["data"][0]["type"], "bar")
        self.assertEqual(len(at.get("plotly_chart")), 3)
        at.button(key="overview_import").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(at.session_state["source_mode"], "import")
        self.assertEqual(len(at.metric), 0)

    def test_activity_insights_from_import_react_to_filters(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        fixture = (ROOT / "examples" / "demo_history.json").read_bytes()
        at.get("file_uploader")[0].upload("demo_history.json", fixture, "application/json").run()
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        at.radio(key="navigation").set_value("Listening activity").run()
        self.assertFalse(at.exception, str(at.exception))
        values = {m.label: m.value for m in at.metric}
        self.assertEqual(values["Estimated sessions"], "2")
        self.assertEqual(values["Median minutes / session"], "4.6")
        self.assertEqual(values["Active days"], "2")
        self.assertEqual(values["Busiest weekday"], "Monday")
        self.assertEqual(values["Peak listening hour"], "09:00")
        self.assertIn("When you listen", [h.value for h in at.subheader])
        self.assertIn("Listening patterns", [h.value for h in at.subheader])
        self.assertIn("Session durations", [h.value for h in at.subheader])
        charts = at.get("plotly_chart")
        self.assertEqual(len(charts), 3)
        heat = next(c for c in charts if c.proto.id.endswith("-heatmap"))
        spec = json.loads(heat.proto.spec)
        self.assertEqual(spec["data"][0]["type"], "heatmap")
        self.assertEqual(spec["data"][0]["xgap"], 2)
        self.assertEqual(spec["data"][0]["ygap"], 2)
        self.assertEqual(spec["layout"]["xaxis"]["ticktext"], ["12 AM", "6 AM", "12 PM", "6 PM"])
        next(m for m in at.multiselect if m.label == "Artists (optional)").set_value(["Harbor Theory"]).run()
        self.assertFalse(at.exception, str(at.exception))
        values = {m.label: m.value for m in at.metric}
        self.assertEqual(values["Busiest weekday"], "Tuesday")
        self.assertEqual(values["Peak listening hour"], "16:00")
        next(s for s in at.select_slider if s.label == "Minimum listening duration").set_value(120).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertTrue(any("No events match your filters" in w.value for w in at.warning))
        self.assertEqual(len(at.metric), 0)

    @staticmethod
    def ranking_html(at, label):
        return next(el.proto.body for el in at.get("html") if f'aria-label="{label}"' in el.proto.body)

    def test_artist_rank_controls_and_explorer_demo(self):
        at = self.start()
        at.button(key="welcome_demo").click().run()
        at.radio(key="navigation").set_value("Artists & tracks").run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(self.ranking_html(at, "Top artists").count('class="rank-row"'), 10)
        self.assertEqual(self.ranking_html(at, "Top tracks").count('class="rank-row"'), 10)
        self.assertIn("1,718.8 min", self.ranking_html(at, "Top artists"))
        self.assertIn("width:100.0000%", self.ranking_html(at, "Top artists"))
        self.assertIn('class="rank-artist"', self.ranking_html(at, "Top tracks"))
        favorites = self.ranking_html(at, "Favorite tracks")
        self.assertNotIn('class="rank-artist"', favorites)
        self.assertEqual(favorites.count('class="rank-row"'), 7)
        self.assertIn("Orbit Lines", favorites)
        self.assertEqual(at.selectbox(key="artist_explorer_choice").value, "Lunar Assembly")
        self.assertEqual({m.label: m.value for m in at.metric},
                         {"Listening hours": "28.6", "Listening events": "556", "Unique tracks": "47"})
        at.selectbox(key="artist_rank_limit").set_value(5).run()
        at.get("button_group")[0].set_value("Events").run()
        self.assertFalse(at.exception, str(at.exception))
        for label in ["Top artists", "Top tracks"]:
            body = self.ranking_html(at, label)
            self.assertEqual(body.count('class="rank-row"'), 5)
            self.assertIn("events", body)
            self.assertNotIn(" min</span>", body)
        self.assertIn("events", self.ranking_html(at, "Favorite tracks"))
        self.assertTrue(any(c.proto.id.endswith("-artist_trend") for c in at.get("plotly_chart")))
        self.assertEqual(at.get("download_button")[0].proto.label, "Download artist summary CSV")
        self.assertEqual(len(at.dataframe), 1)

    def test_artist_rankings_import_change_order_and_follow_filters(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        records = json.loads((ROOT / "examples" / "demo_history.json").read_text())
        # More short events make Harbor lead by count, not by minutes.
        for seconds in (21, 42):
            row = records[3].copy()
            row["ts"] = f"2026-06-02T23:01:{seconds:02d}Z"
            records.append(row)
        at.get("file_uploader")[0].upload("demo_history.json", json.dumps(records).encode(), "application/json").run()
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        at.radio(key="navigation").set_value("Artists & tracks").run()
        self.assertFalse(at.exception, str(at.exception))
        body = self.ranking_html(at, "Top artists")
        self.assertLess(body.index("Solstice Arcade"), body.index("Harbor Theory"))
        self.assertIn("5.0 min", body)
        at.get("button_group")[0].set_value("Events").run()
        body = self.ranking_html(at, "Top artists")
        self.assertLess(body.index("Harbor Theory"), body.index("Solstice Arcade"))
        self.assertIn("3 events", body)
        at.selectbox(key="artist_explorer_choice").set_value("Harbor Theory").run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual({m.label: m.value for m in at.metric},
                         {"Listening hours": "0.0", "Listening events": "3", "Unique tracks": "1"})
        self.assertIn("Low Light", self.ranking_html(at, "Favorite tracks"))
        next(m for m in at.multiselect if m.label == "Artists (optional)").set_value(["Juniper Atlas"]).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(at.selectbox(key="artist_explorer_choice").value, "Juniper Atlas")
        self.assertEqual(self.ranking_html(at, "Top artists").count('class="rank-row"'), 1)
        self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "1")
        self.assertIn("1 event</span>", self.ranking_html(at, "Top artists"))

    def test_artist_rankings_escape_metadata_and_distinguish_track_ids(self):
        from html import escape
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        rows = json.loads((ROOT / "examples" / "demo_history.json").read_text())[:3]
        artist = "<b>Long & " + "name" * 60 + "</b>"
        title = "<strong>Track & Name</strong>"
        for row in (rows[0], rows[2]):
            row["master_metadata_album_artist_name"] = artist
            row["master_metadata_track_name"] = title
        rows[2]["spotify_track_uri"] = "demo:track:alternate"
        at.get("file_uploader")[0].upload("long.json", json.dumps(rows).encode(), "application/json").run()
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        at.radio(key="navigation").set_value("Artists & tracks").run()
        self.assertFalse(at.exception, str(at.exception))
        body = self.ranking_html(at, "Top tracks")
        self.assertIn(escape(artist), body)
        self.assertNotIn(artist, body)
        self.assertIn(escape(title) + " [1]", body)
        self.assertIn(escape(title) + " [2]", body)
        self.assertNotIn(title, body)
        favorites = self.ranking_html(at, "Favorite tracks")
        self.assertIn(escape(title) + " [1]", favorites)
        self.assertIn(escape(title) + " [2]", favorites)
        self.assertNotIn(escape(artist), favorites)
        self.assertNotIn(title, favorites)
        self.assertEqual({m.label: m.value for m in at.metric}["Unique tracks"], "2")

    def test_made_for_you_only_matches_approved_imported_artists(self):
        from datetime import date
        seed = rec.Artist("00000000-0000-4000-8000-000000000001", "Public favorite")
        suggestion = rec.Artist("00000000-0000-4000-8000-000000000002", "New artist")
        song = rec.Track("00000000-0000-4000-8000-000000000003", "New song", "New artist")
        result = rec.PersonalizedResult([suggestion], [song],
                    {suggestion.mbid: (seed.name,)}, {song.mbid: (seed.name,)})
        rows = [
            {"ts": "2026-06-01T12:00:00Z", "ms_played": 180000,
             "master_metadata_album_artist_name": "Public favorite",
             "master_metadata_track_name": "Heard song", "incognito_mode": False},
            {"ts": "2026-06-02T12:00:00Z", "ms_played": 300000,
             "master_metadata_album_artist_name": "Private favorite",
             "master_metadata_track_name": "Secret song", "incognito_mode": True},
            {"ts": "2026-06-03T12:00:00Z", "ms_played": 60000,
             "master_metadata_album_artist_name": "Another artist",
             "master_metadata_track_name": "Other song", "incognito_mode": False},
        ]
        with patch.object(rec, "search_artists", return_value=[seed]) as lookup, \
             patch.object(rec, "personalize", return_value=result) as recommend:
            at = self.start()
            at.button(key="welcome_demo").click().run()
            at.radio(key="navigation").set_value("Discover").run()
            self.assertIn("Made for you", [h.value for h in at.subheader])
            lookup.assert_not_called()
            recommend.assert_not_called()
            at.button(key="made_import").click().run()
            at.checkbox(key="consent_2").check().run()
            at.get("file_uploader")[0].upload("history.json", json.dumps(rows).encode(), "application/json").run()
            at.button(key="analyze_2").click().run()
            at.button(key="confirm_import_2").click().run()
            at.radio(key="navigation").set_value("Discover").run()
            self.assertFalse(at.exception, str(at.exception))
            next(c for c in at.checkbox if c.label == "Include known private-session events").check().run()
            self.assertFalse(at.exception, str(at.exception))
            # Exclude one public artist with date filter, but retain their known
            # track in the full-history local exclusion set.
            next(d for d in at.date_input if d.label == "Date range").set_value((date(2026, 6, 1), date(2026, 6, 2))).run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertEqual(at.multiselect(key="made_seeds").value, ["Public favorite"])
            lookup.assert_not_called()
            recommend.assert_not_called()
            at.button(key="made_match_button").click().run()
            self.assertFalse(at.exception, str(at.exception))
            lookup.assert_called_once_with("Public favorite")
            self.assertTrue(at.button(key="made_generate").disabled)
            recommend.assert_not_called()
            choice = next(s for s in at.selectbox if s.label.startswith("Artist match:"))
            choice.set_value(seed.mbid).run()
            self.assertFalse(at.exception, str(at.exception))
            recommend.assert_not_called()
            at.button(key="made_generate").click().run()
            self.assertFalse(at.exception, str(at.exception))
            recommend.assert_called_once_with([rec.TasteSeed(seed, 3.0)],
                {"Public favorite", "Another artist"},
                {("Public favorite", "Heard song"), ("Another artist", "Other song")})
            self.assertIn("Related to Public favorite", self.ranking_html(at, "Personalized artists"))
            self.assertIn("New song", self.ranking_html(at, "Personalized tracks"))
            at.multiselect(key="made_seeds").set_value([]).run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertFalse(any("Personalized tracks" in e.proto.body for e in at.get("html")))
            self.assertEqual(recommend.call_count, 1)

    def test_artist_recommendations_require_explicit_actions_and_reset(self):
        seed = rec.Artist("00000000-0000-4000-8000-000000000001", "Example Artist", "US group")
        other = rec.Artist("00000000-0000-4000-8000-000000000002", "Example Artist", "UK singer")
        suggestion = rec.Artist("00000000-0000-4000-8000-000000000003", "<b>Related & artist</b>")
        song = rec.Track("00000000-0000-4000-8000-000000000004", "<b>Song & title</b>", "<i>Artist</i>")
        with patch.object(rec, "search_artists", return_value=[seed, other]) as lookup, \
             patch.object(rec, "discover", return_value=rec.DiscoveryResult([suggestion], [song])) as recommend:
            at = self.start()
            at.radio(key="navigation").set_value("Discover").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("Find your next favorite", [h.value for h in at.subheader])
            self.assertTrue(at.button(key="rec_search_button").disabled)
            lookup.assert_not_called()
            recommend.assert_not_called()

            at.text_input(key="rec_query").set_value("Example Artist").run()
            lookup.assert_not_called()
            at.button(key="rec_search_button").click().run()
            self.assertFalse(at.exception, str(at.exception))
            lookup.assert_called_once_with("Example Artist")
            recommend.assert_not_called()
            self.assertTrue(at.button(key="rec_find").disabled)
            choice = at.selectbox(key="rec_seed")
            self.assertEqual(choice.options, ["Example Artist — US group", "Example Artist — UK singer"])
            choice.set_value(other.mbid).run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertFalse(at.button(key="rec_find").disabled)
            recommend.assert_not_called()
            at.button(key="rec_find").click().run()
            self.assertFalse(at.exception, str(at.exception))
            recommend.assert_called_once_with(other.mbid, "Balanced")
            html = self.ranking_html(at, "Recommended artists")
            self.assertIn("&lt;b&gt;Related &amp; artist&lt;/b&gt;", html)
            self.assertNotIn("<b>Related & artist</b>", html)
            self.assertIn(suggestion.url, html)
            self.assertIn(suggestion.spotify_url, html)
            tracks = self.ranking_html(at, "Recommended tracks")
            self.assertIn("&lt;b&gt;Song &amp; title&lt;/b&gt;", tracks)
            self.assertIn("&lt;i&gt;Artist&lt;/i&gt;", tracks)
            self.assertNotIn("<b>Song & title</b>", tracks)
            self.assertIn(song.spotify_url, tracks)
            self.assertIn(song.url, tracks)

            at.get("button_group")[0].set_value("Explore").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertFalse(any("Recommended artists" in e.proto.body or "Recommended tracks" in e.proto.body for e in at.get("html")))
            self.assertEqual(recommend.call_count, 1)
            at.button(key="rec_find").click().run()
            self.assertFalse(at.exception, str(at.exception))
            recommend.assert_called_with(other.mbid, "Explore")
            at.selectbox(key="rec_seed").set_value(seed.mbid).run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertFalse(any("Recommended artists" in e.proto.body or "Recommended tracks" in e.proto.body for e in at.get("html")))
            at.text_input(key="rec_query").set_value("Another artist").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertFalse(any(b.key == "rec_find" for b in at.button))
            lookup.assert_called_once_with("Example Artist")

    def test_artist_recommendation_empty_and_error_states(self):
        seed = rec.Artist("00000000-0000-4000-8000-000000000001", "Example Artist")
        with patch.object(rec, "search_artists", side_effect=[
            rec.RecommendationError("MusicBrainz is busy."), [], [seed],
        ]), patch.object(rec, "discover", side_effect=[
            rec.RecommendationError("Could not reach ListenBrainz."), rec.DiscoveryResult([], []),
            rec.DiscoveryResult([rec.Artist("00000000-0000-4000-8000-000000000002", "Related")], [],
                                "Song details are temporarily unavailable."),
        ]) as recommend:
            at = self.start()
            at.radio(key="navigation").set_value("Discover").run()
            at.text_input(key="rec_query").set_value("Example Artist").run()
            at.button(key="rec_search_button").click().run()
            self.assertTrue(any("MusicBrainz is busy" in e.value for e in at.error))
            at.button(key="rec_search_button").click().run()
            self.assertTrue(any("No matching artists" in e.value for e in at.info))
            at.button(key="rec_search_button").click().run()
            at.selectbox(key="rec_seed").set_value(seed.mbid).run()
            at.button(key="rec_find").click().run()
            self.assertTrue(any("Could not reach ListenBrainz" in e.value for e in at.error))
            at.button(key="rec_find").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertTrue(any("No related artists" in e.value for e in at.info))
            self.assertFalse(at.error)
            self.assertEqual(recommend.call_count, 2)
            at.button(key="rec_find").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("Related", self.ranking_html(at, "Recommended artists"))
            self.assertTrue(any("Song details are temporarily unavailable" in e.value for e in at.info))
            self.assertEqual(recommend.call_count, 3)

    def test_recommendation_retry_preserves_artists_and_previous_songs(self):
        seed = rec.Artist("00000000-0000-4000-8000-000000000001", "Example Artist")
        related = rec.Artist("00000000-0000-4000-8000-000000000002", "Related")
        first = rec.Track("00000000-0000-4000-8000-000000000003", "First song", "Related")
        second = rec.Track("00000000-0000-4000-8000-000000000004", "Second song", "Related")
        pending = (second.mbid,)
        with patch.object(rec, "search_artists", return_value=[seed]), patch.object(
            rec, "discover", side_effect=[
                rec.DiscoveryResult([related], [first], "Some song details are missing.", pending),
                rec.RecommendationError("Could not reach ListenBrainz."),
            ]
        ) as recommend, patch.object(rec, "retry_tracks", side_effect=[
            rec.TrackLoad([first], pending, "Song details are temporarily unavailable."),
            rec.TrackLoad([first, second]),
        ]) as retry:
            at = self.start()
            at.radio(key="navigation").set_value("Discover").run()
            at.text_input(key="rec_query").set_value("Example Artist").run()
            at.button(key="rec_search_button").click().run()
            at.selectbox(key="rec_seed").set_value(seed.mbid).run()
            at.button(key="rec_find").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("First song", self.ranking_html(at, "Recommended tracks"))
            self.assertIn("Related", self.ranking_html(at, "Recommended artists"))
            at.button(key="rec_retry_tracks").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("First song", self.ranking_html(at, "Recommended tracks"))
            recommend.assert_called_once_with(seed.mbid, "Balanced")
            retry.assert_called_once_with(pending, [first])
            at.button(key="rec_retry_tracks").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("Second song", self.ranking_html(at, "Recommended tracks"))
            self.assertFalse(any(b.key == "rec_retry_tracks" for b in at.button))
            self.assertEqual(recommend.call_count, 1)
            at.button(key="rec_find").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("Second song", self.ranking_html(at, "Recommended tracks"))
            self.assertTrue(any("previous results" in e.value for e in at.info))
            self.assertEqual(recommend.call_count, 2)
            at.get("button_group")[0].set_value("Explore").run()
            self.assertFalse(any("Recommended tracks" in e.proto.body for e in at.get("html")))

    def test_discover_demo_uses_real_metrics_and_history_suggestions(self):
        at = self.start()
        at.button(key="welcome_demo").click().run()
        at.radio(key="navigation").set_value("Discover").run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertIn("The Loyal Listener", [h.value for h in at.subheader])
        self.assertEqual({m.label: m.value for m in at.metric}, {
            "Events on repeat tracks": "90.6%", "First-observed artists": "18",
            "Time with top 5 artists": "52.9%", "Skip rate": "15.2%", "Shuffle rate": "60.0%",
        })
        recent = self.ranking_html(at, "Recent discoveries")
        self.assertIn("Sable Meridian", recent)
        self.assertIn("First seen Dec 05, 2026", recent)
        self.assertEqual(recent.count('class="discovery-row"'), 5)
        favorites = self.ranking_html(at, "Rediscover favorites")
        self.assertIn("Harbor Theory", favorites)
        self.assertIn("49% less", favorites)
        self.assertIn("Cedar Echo", favorites)
        self.assertIn("Parallel Color", favorites)
        self.assertTrue(any("Effective artist count: 13.5" in m.value for m in at.markdown))
        charts = {c.proto.id.rsplit("-", 1)[-1]: json.loads(c.proto.spec)
                  for c in at.get("plotly_chart")}
        self.assertEqual(set(charts), {"discovery", "platforms", "end_reasons", "taste_share", "taste_diversity"})
        self.assertIn("Music taste evolution", [h.value for h in at.subheader])
        self.assertEqual(charts["taste_share"]["layout"]["yaxis"]["title"]["text"], "Listening share (%)")
        self.assertEqual(len(charts["taste_share"]["data"]), 3)
        self.assertEqual(len(charts["taste_share"]["data"][0]["y"]), 12)
        self.assertIn("Quartz Harbor", self.ranking_html(at, "Rising favorites"))
        self.assertIn("Harbor Theory", self.ranking_html(at, "Fading favorites"))
        self.assertEqual(charts["discovery"]["layout"]["height"], 250)
        self.assertIn("Track completed", charts["end_reasons"]["data"][0]["y"])
        self.assertIn("Next button", charts["end_reasons"]["data"][0]["y"])
        self.assertNotIn("trackdone", charts["end_reasons"]["data"][0]["y"])
        at.selectbox(key="taste_period_days").set_value(14).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertIn("Glass District", self.ranking_html(at, "Rising favorites"))
        next(m for m in at.multiselect if m.label == "Artists (optional)").set_value(["Lunar Assembly"]).run()
        self.assertFalse(at.exception, str(at.exception))
        trend = next(c for c in at.get("plotly_chart") if c.proto.id.endswith("-taste_share"))
        trace = json.loads(trend.proto.spec)["data"][0]
        self.assertTrue(all(v == 100.0 for v in trace["y"] if v is not None))
        self.assertTrue(any("No qualifying changes" in i.value for i in at.info))

    def test_discover_sparse_basic_history_and_filter_states(self):
        from datetime import date
        from html import escape
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        artist = "<b>Long & " + "artist" * 30 + "</b>"
        rows = [
            {"endTime": "2026-06-01 12:00", "msPlayed": 120000, "artistName": artist, "trackName": "Track"},
            {"endTime": "2026-06-02 12:00", "msPlayed": 120000, "artistName": artist, "trackName": "Track"},
            {"endTime": "2026-06-02 12:01", "msPlayed": 120000, "artistName": "New", "trackName": "Song"},
        ]
        at.get("file_uploader")[0].upload("basic.json", json.dumps(rows).encode(), "application/json").run()
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        at.radio(key="navigation").set_value("Discover").run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertIn("Not enough history yet", [h.value for h in at.subheader])
        values = {m.label: m.value for m in at.metric}
        self.assertEqual(values["First-observed artists"], "2")
        self.assertEqual(values["Skip rate"], "N/A")
        self.assertEqual(values["Shuffle rate"], "N/A")
        self.assertTrue(any("at least 60 calendar days" in i.value for i in at.info))
        self.assertTrue(any("Platform details aren't available" in i.value for i in at.info))
        self.assertTrue(any("End-reason details aren't available" in i.value for i in at.info))
        self.assertEqual(len(at.get("plotly_chart")), 1)
        self.assertTrue(any("at least two different months" in i.value for i in at.info))
        recent = self.ranking_html(at, "Recent discoveries")
        self.assertIn(escape(artist), recent)
        self.assertNotIn(artist, recent)
        next(d for d in at.date_input if d.label == "Date range").set_value((date(2026, 6, 2), date(2026, 6, 2))).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual({m.label: m.value for m in at.metric}["First-observed artists"], "1")
        recent = self.ranking_html(at, "Recent discoveries")
        self.assertIn("New", recent)
        self.assertNotIn(escape(artist), recent)
        next(m for m in at.multiselect if m.label == "Artists (optional)").set_value([artist]).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual({m.label: m.value for m in at.metric}["First-observed artists"], "0")
        self.assertTrue(any("No artists first appeared" in i.value for i in at.info))

    def test_empty_filtered_import_and_recovery(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        fixture = (ROOT / "examples" / "demo_history.json").read_bytes()
        at.get("file_uploader")[0].upload("demo_history.json", fixture, "application/json").run()
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        next(m for m in at.multiselect if m.label == "Artists (optional)").set_value(["Harbor Theory"]).run()
        next(s for s in at.select_slider if s.label == "Minimum listening duration").set_value(120).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertTrue(any("No events match your filters" in w.value for w in at.warning))
        self.assertEqual(len(at.metric), 0)
        next(s for s in at.select_slider if s.label == "Minimum listening duration").set_value(0).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "1")

    def test_empty_page_and_clear_demo(self):
        at = self.start()
        at.radio(key="navigation").set_value("Discover").run()
        self.assertTrue(any("Load a listening history" in i.value for i in at.info))
        at.button(key="empty_page_demo").click().run()
        self.assertEqual(at.title[0].value, "Overview")
        at.radio(key="navigation").set_value("Data & account").run()
        at.button(key="clear_data").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(at.session_state["source_mode"], "demo")
        self.assertEqual(at.title[0].value, "Data & account")
        at.button(key="cancel_clear_data").click().run()
        self.assertEqual(at.session_state["source_mode"], "demo")
        self.assertFalse(any(b.key == "confirm_clear_data" for b in at.button))
        at.button(key="clear_data").click().run()
        at.button(key="confirm_clear_data").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(at.title[0].value, "Overview")
        self.assertEqual(len(at.metric), 0)
        self.assertEqual(at.session_state["source_mode"], "welcome")

    def test_upload_fixture_and_privacy_filter(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        self.assertTrue(at.button(key="analyze_1").disabled)
        self.assertTrue(at.get("file_uploader")[0].disabled)
        at.checkbox(key="consent_1").check().run()
        self.assertFalse(at.get("file_uploader")[0].disabled)
        fixture = (ROOT / "examples" / "demo_history.json").read_bytes()
        at.get("file_uploader")[0].upload("demo_history.json", fixture, "application/json").run()
        self.assertFalse(at.button(key="analyze_1").disabled)
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(at.session_state["source_mode"], "import")
        values = {metric.label: metric.value for metric in at.metric}
        self.assertEqual(values["Listening events"], "4")
        self.assertEqual(values["Unique tracks"], "3")
        next(c for c in at.checkbox if c.label == "Include known private-session events").check().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "5")
        at.radio(key="navigation").set_value("Data & account").run()
        self.assertFalse(at.exception, str(at.exception))
        at.button(key="clear_data").click().run()
        self.assertIn("imported_history", at.session_state)
        at.button(key="confirm_clear_data").click().run()
        self.assertNotIn("imported_history", at.session_state)
        self.assertNotIn("import_audit", at.session_state)
        self.assertEqual(len(at.metric), 0)

    def test_listenbrainz_profile_explicit_load_refresh_failure_and_disconnect(self):
        from datetime import datetime, timezone
        import listenbrainz_history as lb
        now = datetime(2026, 6, 1, tzinfo=timezone.utc)
        first = lb.Snapshot("Test User", (lb.Listen(100, "<b>Artist</b>", "<script>Song</script>"),), 1, 0, now)
        second = lb.Snapshot("Test User", (lb.Listen(200, "New artist", "New track"),), 1, 0, now)
        with patch.object(lb, "fetch_recent", side_effect=[
            first, rec.RecommendationError("Service temporarily unavailable."), second
        ]) as fetch:
            at = self.start()
            at.button(key="welcome_demo").click().run()
            at.radio(key="navigation").set_value("Data & account").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertTrue(at.button(key="lb_connect").disabled)
            at.text_input(key="lb_username").set_value("Test User").run()
            self.assertTrue(at.button(key="lb_connect").disabled)
            fetch.assert_not_called()
            at.checkbox(key="lb_consent").check().run()
            self.assertFalse(at.button(key="lb_connect").disabled)
            fetch.assert_not_called()
            at.button(key="lb_connect").click().run()
            self.assertFalse(at.exception, str(at.exception))
            fetch.assert_called_once_with("Test User")
            self.assertEqual(at.session_state["source_mode"], "demo")
            self.assertEqual({m.label: m.value for m in at.metric}["Recent listens"], "1")
            html = self.ranking_html(at, "ListenBrainz latest listens")
            self.assertIn("&lt;script&gt;Song&lt;/script&gt;", html)
            self.assertNotIn("<script>Song</script>", html)
            at.radio(key="navigation").set_value("Overview").run()
            at.radio(key="navigation").set_value("Data & account").run()
            self.assertFalse(at.exception, str(at.exception))
            fetch.assert_called_once_with("Test User")
            at.button(key="lb_refresh").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertTrue(any("Refresh failed" in w.value for w in at.warning))
            self.assertEqual(at.session_state["lb_snapshot"], first)
            at.button(key="lb_refresh").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertEqual(at.session_state["lb_snapshot"], second)
            self.assertIn("New track", self.ranking_html(at, "ListenBrainz latest listens"))
            self.assertFalse(any("Refresh failed" in w.value for w in at.warning))
            at.button(key="lb_disconnect").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertNotIn("lb_snapshot", at.session_state)
            self.assertEqual(at.session_state["source_mode"], "demo")
            self.assertTrue(at.button(key="lb_connect").disabled)
            self.assertEqual(fetch.call_count, 3)

    def test_overview_source_switch_preserves_import_and_public_snapshot(self):
        from datetime import datetime, timezone
        import listenbrainz_history as lb
        now = datetime(2026, 6, 2, tzinfo=timezone.utc)
        timestamp = int(now.timestamp())
        snapshot = lb.Snapshot("Sample profile", (
            lb.Listen(timestamp, "Artist A", "<script>Song</script>"),
            lb.Listen(timestamp, "Artist A", "<script>Song</script>"),
            lb.Listen(timestamp - 86400, "Artist B", "Other song"),
        ), 3, 0, now)
        with patch.object(lb, "fetch_recent", return_value=snapshot) as fetch:
            at = self.start()
            at.button(key="welcome_import").click().run()
            at.checkbox(key="consent_1").check().run()
            fixture = (ROOT / "examples" / "demo_history.json").read_bytes()
            at.get("file_uploader")[0].upload("demo_history.json", fixture, "application/json").run()
            at.button(key="analyze_1").click().run()
            at.button(key="confirm_import_1").click().run()
            self.assertEqual(at.radio(key="overview_source_choice").value, "Imported history")
            self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "4")
            at.radio(key="overview_source_choice").set_value("ListenBrainz").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("imported_history", at.session_state)
            self.assertTrue(at.button(key="overview_lb_setup"))
            self.assertFalse(at.metric)
            fetch.assert_not_called()
            at.button(key="overview_lb_setup").click().run()
            self.assertEqual(at.title[0].value, "Data & account")
            at.text_input(key="lb_username").set_value("Sample profile").run()
            at.checkbox(key="lb_consent").check().run()
            at.button(key="lb_connect").click().run()
            fetch.assert_called_once_with("Sample profile")
            at.radio(key="navigation").set_value("Overview").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertEqual(at.radio(key="overview_source_choice").value, "ListenBrainz")
            self.assertEqual({m.label: m.value for m in at.metric}, {
                "Recorded listens": "3", "Unique artist names": "2",
                "Unique tracks": "2", "Active days (UTC)": "2",
            })
            self.assertFalse(at.date_input)
            self.assertIn("2 listens", self.ranking_html(at, "ListenBrainz Overview artists"))
            tracks = self.ranking_html(at, "ListenBrainz Overview tracks")
            self.assertIn("&lt;script&gt;Song&lt;/script&gt;", tracks)
            self.assertNotIn("<script>Song</script>", tracks)
            for key in ("lb_overview_time", "lb_overview_weekday"):
                figure = next(c for c in at.get("plotly_chart") if c.proto.id.endswith("-" + key))
                spec = json.loads(figure.proto.spec)
                self.assertEqual(spec["layout"]["yaxis"]["title"]["text"], "Recorded listens")
                self.assertEqual(sum(spec["data"][0]["y"]), 3)
            at.get("button_group")[0].set_value("Monthly").run()
            self.assertFalse(at.exception, str(at.exception))
            trend = next(c for c in at.get("plotly_chart") if c.proto.id.endswith("-lb_overview_time"))
            self.assertEqual(json.loads(trend.proto.spec)["data"][0]["y"], [3])
            at.radio(key="overview_source_choice").set_value("Demo").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "4,756")
            self.assertIn("imported_history", at.session_state)
            self.assertEqual(at.session_state["lb_snapshot"], snapshot)
            at.radio(key="navigation").set_value("Data & account").run()
            self.assertTrue(at.button(key="account_resume_import"))
            at.button(key="account_import").click().run()
            self.assertTrue(at.button(key="confirm_replace_data"))
            self.assertIn("imported_history", at.session_state)
            at.button(key="cancel_replace_data").click().run()
            at.radio(key="navigation").set_value("Overview").run()
            at.radio(key="overview_source_choice").set_value("Imported history").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "4")
            at.radio(key="overview_source_choice").set_value("ListenBrainz").run()
            at.radio(key="navigation").set_value("Artists & tracks").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertIn("Listening hours", [m.label for m in at.metric])
            at.radio(key="navigation").set_value("Overview").run()
            self.assertEqual({m.label: m.value for m in at.metric}["Recorded listens"], "3")
            fetch.assert_called_once_with("Sample profile")
            at.button(key="overview_lb_manage").click().run()
            at.button(key="lb_disconnect").click().run()
            at.radio(key="navigation").set_value("Overview").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertFalse(at.metric)
            self.assertTrue(at.button(key="overview_lb_setup"))
            at.radio(key="overview_source_choice").set_value("Imported history").run()
            self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "4")

    def test_listenbrainz_overview_empty_and_failed_refresh(self):
        from datetime import datetime, timezone
        import listenbrainz_history as lb
        snapshot = lb.Snapshot("Empty profile", (), 0, 0, datetime.now(timezone.utc))
        with patch.object(lb, "fetch_recent", side_effect=[
            snapshot, rec.RecommendationError("Temporary failure.")
        ]) as fetch:
            at = self.start()
            at.radio(key="overview_source_choice").set_value("ListenBrainz").run()
            at.button(key="overview_lb_setup").click().run()
            at.text_input(key="lb_username").set_value("Empty profile").run()
            at.checkbox(key="lb_consent").check().run()
            at.button(key="lb_connect").click().run()
            at.button(key="lb_refresh").click().run()
            at.radio(key="navigation").set_value("Overview").run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertTrue(any("no recent listens" in i.value for i in at.info))
            self.assertTrue(any("Refresh failed" in w.value for w in at.warning))
            self.assertFalse(at.metric)
            self.assertFalse(at.get("plotly_chart"))
            at.button(key="overview_lb_manage").click().run()
            at.button(key="clear_data").click().run()
            at.button(key="confirm_clear_data").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertEqual(at.radio(key="overview_source_choice").value, None)
            self.assertNotIn("lb_snapshot", at.session_state)
            self.assertEqual(fetch.call_count, 2)

    def test_listenbrainz_empty_snapshot_can_be_cleared_without_import(self):
        from datetime import datetime, timezone
        import listenbrainz_history as lb
        empty = lb.Snapshot("Test User", (), 0, 0, datetime.now(timezone.utc))
        with patch.object(lb, "fetch_recent", return_value=empty):
            at = self.start()
            at.radio(key="navigation").set_value("Data & account").run()
            at.text_input(key="lb_username").set_value("Test User").run()
            at.checkbox(key="lb_consent").check().run()
            at.button(key="lb_connect").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertTrue(any("no recent listens" in i.value for i in at.info))
            at.button(key="clear_data").click().run()
            at.button(key="confirm_clear_data").click().run()
            self.assertFalse(at.exception, str(at.exception))
            self.assertNotIn("lb_snapshot", at.session_state)
            self.assertEqual(at.title[0].value, "Overview")

    def test_account_settings_empty_and_demo(self):
        at = self.start()
        at.radio(key="navigation").set_value("Data & account").run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(at.button(key="account_import").proto.type, "primary")
        self.assertFalse(at.get("download_button"))
        self.assertFalse(any(b.key == "clear_data" for b in at.button))
        self.assertTrue(any("No listening history loaded" in m.value for m in at.markdown))
        at.button(key="account_demo").click().run()
        at.radio(key="navigation").set_value("Data & account").run()
        self.assertFalse(at.exception, str(at.exception))
        headings = [h.value for h in at.subheader]
        for heading in ("Listening history", "Data coverage", "Export data", "Privacy & data management"):
            self.assertIn(heading, headings)
        coverage = self.ranking_html(at, "Optional field coverage")
        self.assertEqual(coverage.count('class="coverage-row"'), 6)
        self.assertEqual(coverage.count("4,756 / 4,756 events"), 6)
        self.assertEqual(coverage.count('class="coverage-percent">100%'), 6)
        self.assertEqual([d.proto.label for d in at.get("download_button")],
                         ["Download artist CSV", "Download track CSV", "Download daily CSV"])
        self.assertTrue(any("Direct account sync is not supported" in c.value for c in at.caption))
        self.assertFalse(any(b.key == "confirm_clear_data" for b in at.button))
        at.button(key="clear_data").click().run()
        at.radio(key="navigation").set_value("Overview").run()
        at.radio(key="navigation").set_value("Data & account").run()
        self.assertFalse(any(b.key == "confirm_clear_data" for b in at.button))

    def test_account_partial_coverage_and_empty_filters_preserve_controls(self):
        from datetime import date
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        rows = json.loads((ROOT / "examples" / "demo_history.json").read_text())
        rows[1]["skipped"] = None
        rows[2]["shuffle"] = None
        rows[3]["master_metadata_album_album_name"] = ""
        at.get("file_uploader")[0].upload("history.json", json.dumps(rows).encode(), "application/json").run()
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        at.radio(key="navigation").set_value("Data & account").run()
        self.assertFalse(at.exception, str(at.exception))
        coverage = self.ranking_html(at, "Optional field coverage")
        self.assertEqual(coverage.count("3 / 4 events"), 3)
        self.assertEqual(coverage.count('class="coverage-percent">75%'), 3)
        self.assertEqual(coverage.count("4 / 4 events"), 3)
        self.assertTrue(any("1 known private-session events in source" in c.value for c in at.caption))
        self.assertEqual({m.label: m.value for m in at.metric}, {
            "Supported files": "1/1", "Source rows": "5", "Excluded / invalid": "0", "Duplicate rows": "0",
        })
        self.assertEqual(len(at.get("download_button")), 3)
        # Importing a replacement must not clear the current session unexpectedly.
        at.button(key="account_import").click().run()
        self.assertIn("imported_history", at.session_state)
        self.assertTrue(any(b.key == "confirm_replace_data" for b in at.button))
        at.button(key="cancel_replace_data").click().run()
        self.assertIn("imported_history", at.session_state)
        # A partial date range must not hide the account actions.
        next(d for d in at.date_input if d.label == "Date range").set_value((date(2026, 6, 1),)).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertTrue(any("Choose both a start and end date" in i.value for i in at.info))
        self.assertFalse(at.get("download_button"))
        self.assertTrue(any(b.key == "clear_data" for b in at.button))
        next(d for d in at.date_input if d.label == "Date range").set_value((date(2026, 6, 1), date(2026, 6, 2))).run()
        next(m for m in at.multiselect if m.label == "Artists (optional)").set_value(["Harbor Theory"]).run()
        next(s for s in at.select_slider if s.label == "Minimum listening duration").set_value(120).run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertTrue(any("No events match your filters" in i.value for i in at.info))
        self.assertFalse(at.get("download_button"))
        self.assertFalse(at.get("html"))
        self.assertEqual({m.label: m.value for m in at.metric}["Source rows"], "5")
        at.button(key="clear_data").click().run()
        self.assertIn("imported_history", at.session_state)
        at.button(key="confirm_clear_data").click().run()
        self.assertEqual(at.title[0].value, "Overview")
        self.assertNotIn("imported_history", at.session_state)
        self.assertFalse(at.exception, str(at.exception))

    def test_account_all_private_source_and_confirmed_replacement(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        row = json.loads((ROOT / "examples" / "demo_history.json").read_text())[-1]
        self.assertTrue(row["incognito_mode"])
        at.get("file_uploader")[0].upload("private_fixture.json", json.dumps([row]).encode(), "application/json").run()
        at.button(key="analyze_1").click().run()
        at.button(key="confirm_import_1").click().run()
        at.radio(key="navigation").set_value("Data & account").run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertTrue(any("All available events are excluded" in i.value for i in at.info))
        self.assertFalse(at.get("download_button"))
        self.assertTrue(any(b.key == "clear_data" for b in at.button))
        next(c for c in at.checkbox if c.label == "Include known private-session events").check().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertIn("1 / 1 events", self.ranking_html(at, "Optional field coverage"))
        self.assertEqual(len(at.get("download_button")), 3)
        at.button(key="account_import").click().run()
        self.assertIn("imported_history", at.session_state)
        at.button(key="confirm_replace_data").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual(at.title[0].value, "Data & account")
        self.assertEqual(at.session_state["source_mode"], "import")
        self.assertNotIn("imported_history", at.session_state)
        self.assertTrue(at.get("file_uploader"))

    def test_fictional_sample_download_and_import_controls(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        self.assertFalse(at.exception, str(at.exception))
        downloads = at.get("download_button")
        self.assertEqual(len(downloads), 1)
        self.assertEqual(downloads[0].proto.label, "Download sample JSON")
        self.assertFalse(downloads[0].proto.disabled)
        self.assertTrue(any(e.label == "File requirements and limits" for e in at.expander))
        self.assertTrue(any("80 MiB" in m.value and "300,000" in m.value for m in at.markdown))
        self.assertTrue(any("all ZIP contents" in w.value and "locally" in w.value for w in at.warning))
        self.assertTrue(at.get("file_uploader")[0].disabled)
        self.assertTrue(at.button(key="analyze_1").disabled)
        at.checkbox(key="consent_1").check().run()
        fixture = (ROOT / "examples" / "demo_history.json").read_bytes()
        at.get("file_uploader")[0].upload("soundprint_sample_history.json", fixture, "application/json").run()
        at.button(key="analyze_1").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual({m.label: m.value for m in at.metric}["Accepted events"], "5")
        self.assertNotIn("imported_history", at.session_state)
        at.button(key="confirm_import_1").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "4")

    def test_zip_review_and_explicit_activation(self):
        from io import BytesIO
        from zipfile import ZipFile, ZIP_DEFLATED

        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        rows = json.loads((ROOT / "examples" / "demo_history.json").read_text())
        buf = BytesIO()
        with ZipFile(buf, "w", ZIP_DEFLATED) as archive:
            archive.writestr("MyData/Streaming_History_Audio_2026_0.json", json.dumps(rows[:3]))
            archive.writestr("MyData/Streaming_History_Audio_2026_1.json", json.dumps(rows[2:]))
            archive.writestr("MyData/Userdata.json", '{"email": "not-an-import@invalid.example"}')
        at.get("file_uploader")[0].upload("history.zip", buf.getvalue(), "application/zip").run()
        at.button(key="analyze_1").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertNotIn("imported_history", at.session_state)
        self.assertEqual({m.label: m.value for m in at.metric}, {
            "Accepted events": "5", "Excluded / invalid rows": "0", "Duplicate rows": "1",
        })
        self.assertTrue(any("1 unrelated ZIP entry ignored" in c.value for c in at.caption))
        self.assertTrue(any("Known private-session events: 1" in c.value for c in at.caption))
        self.assertTrue(any("Optional information in accepted history" == e.label for e in at.expander))
        at.button(key="confirm_import_1").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertNotIn("import_preview", at.session_state)
        self.assertEqual({m.label: m.value for m in at.metric}["Listening events"], "4")
        at.radio(key="navigation").set_value("Data & account").run()
        self.assertTrue(any("1 ZIP archive" in c.value for c in at.caption))
        self.assertEqual({m.label: m.value for m in at.metric}["Duplicate rows"], "1")

    def test_review_invalidated_by_upload_change_or_consent(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        fixture = (ROOT / "examples" / "demo_history.json").read_bytes()
        at.get("file_uploader")[0].upload("demo_history.json", fixture, "application/json").run()
        at.button(key="analyze_1").click().run()
        self.assertIn("import_preview", at.session_state)
        at.get("file_uploader")[0].upload("additional.json", fixture, "application/json").run()
        self.assertNotIn("import_preview", at.session_state)
        self.assertFalse(any(b.key == "confirm_import_1" for b in at.button))
        at.button(key="analyze_1").click().run()
        self.assertIn("import_preview", at.session_state)
        at.checkbox(key="consent_1").uncheck().run()
        self.assertNotIn("import_preview", at.session_state)
        self.assertFalse(any(b.key == "confirm_import_1" for b in at.button))
        self.assertTrue(at.get("file_uploader")[0].disabled)
        at.button(key="cancel_import").click().run()
        self.assertNotIn("import_preview", at.session_state)

    def test_malformed_import_and_cancel(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        at.get("file_uploader")[0].upload("broken.json", b"not json", "application/json").run()
        at.button(key="analyze_1").click().run()
        self.assertFalse(any(b.key == "confirm_import_1" for b in at.button))
        self.assertFalse(at.exception, str(at.exception))
        self.assertTrue(any("No valid listening records" in error.value for error in at.error))
        self.assertNotIn("imported_history", at.session_state)
        at.button(key="cancel_import").click().run()
        self.assertEqual(at.session_state["source_mode"], "welcome")
        self.assertFalse(at.exception, str(at.exception))


if __name__ == "__main__":
    unittest.main()
