import importlib.util
import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "update_character_database.py"
SPEC = importlib.util.spec_from_file_location("update_character_database", SCRIPT)
updater = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(updater)


class CharacterDatabaseUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        updater.CHARACTER_DATA = root / "character_data.js"
        updater.OFFICIAL_DATA = root / "character_official_data.json"
        updater.CHARACTER_DATA.write_text(
            'const characterData = [{"name":"existing","copyright":"series",'
            '"post_count":10,"gender":"1girl","hair":"blue","eye":"blue"}];\n\n'
            "window.characterData = characterData;\n",
            encoding="utf-8",
        )
        updater.OFFICIAL_DATA.write_text(
            '{"existing||series":{"trigger":"existing, series","tags":["old tag"]}}',
            encoding="utf-8",
        )

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_updates_catalog_and_official_tags_from_all_pages(self):
        responses = {
            1: {
                "pages": 2,
                "results": [
                    {
                        "slug": "existing",
                        "copyright": "series",
                        "count": 20,
                        "trigger": "existing, series",
                        "tags": ["new tag"],
                    },
                    {
                        "slug": "new character",
                        "copyright": "new series",
                        "count": 15,
                        "trigger": "new character, new series",
                        "tags": ["new feature"],
                    },
                ],
            },
            2: {
                "pages": 2,
                "results": [
                    {
                        "slug": "another",
                        "copyright": "another series",
                        "count": 5,
                        "trigger": "another, another series",
                        "tags": ["another feature"],
                    }
                ],
            },
        }

        with patch.object(updater, "fetch_page", side_effect=lambda page: responses[page]), patch.object(
            updater.time, "sleep"
        ):
            counts = updater.update_database()

        self.assertEqual(counts, (3, 1))
        raw = updater.CHARACTER_DATA.read_text(encoding="utf-8")
        characters = json.loads(raw.removeprefix("const characterData = ").split(";\n\nwindow", 1)[0])
        self.assertEqual([item["name"] for item in characters], ["existing", "new character", "another"])
        self.assertEqual(characters[0]["gender"], "1girl")
        self.assertEqual(characters[1]["gender"], "")
        official = json.loads(updater.OFFICIAL_DATA.read_text(encoding="utf-8"))
        self.assertEqual(official["existing||series"]["tags"], ["new tag"])
        self.assertNotIn("new character||new series", official)

    def test_incomplete_pagination_keeps_checked_in_data_unchanged(self):
        before_characters = updater.CHARACTER_DATA.read_text(encoding="utf-8")
        before_official = updater.OFFICIAL_DATA.read_text(encoding="utf-8")
        responses = {
            1: {"pages": 2, "results": [{"slug": "first", "count": 10}]},
            2: {"pages": 2, "results": []},
        }

        with patch.object(updater, "fetch_page", side_effect=lambda page: responses[page]), patch.object(
            updater.time, "sleep"
        ):
            with self.assertRaisesRegex(RuntimeError, "no character results for page 2"):
                updater.update_database()

        self.assertEqual(updater.CHARACTER_DATA.read_text(encoding="utf-8"), before_characters)
        self.assertEqual(updater.OFFICIAL_DATA.read_text(encoding="utf-8"), before_official)


if __name__ == "__main__":
    unittest.main()
