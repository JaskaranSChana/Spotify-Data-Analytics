import json
import unittest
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

    def test_empty_filtered_import_and_recovery(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        fixture = (ROOT / "examples" / "demo_history.json").read_bytes()
        at.get("file_uploader")[0].upload("demo_history.json", fixture, "application/json").run()
        at.button(key="analyze_1").click().run()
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
        self.assertNotIn("imported_history", at.session_state)
        self.assertEqual(len(at.metric), 0)

    def test_malformed_import_and_cancel(self):
        at = self.start()
        at.button(key="welcome_import").click().run()
        at.checkbox(key="consent_1").check().run()
        at.get("file_uploader")[0].upload("broken.json", b"not json", "application/json").run()
        at.button(key="analyze_1").click().run()
        self.assertFalse(at.exception, str(at.exception))
        self.assertTrue(any("No valid listening records" in error.value for error in at.error))
        self.assertNotIn("imported_history", at.session_state)
        at.button(key="cancel_import").click().run()
        self.assertEqual(at.session_state["source_mode"], "welcome")
        self.assertFalse(at.exception, str(at.exception))


if __name__ == "__main__":
    unittest.main()
