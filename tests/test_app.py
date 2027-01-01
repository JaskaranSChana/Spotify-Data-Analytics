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
