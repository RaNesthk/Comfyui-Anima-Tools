import csv
import importlib.util
import io
import json
import os
import socket
import stat
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
import anima_character_database as updater

SCRIPT_SPEC = importlib.util.spec_from_file_location("update_character_database", ROOT / "tools" / "update_character_database.py")
update_script = importlib.util.module_from_spec(SCRIPT_SPEC)
SCRIPT_SPEC.loader.exec_module(update_script)


def export_csv(rows):
    output = io.StringIO()
    writer = csv.DictWriter(
        output,
        fieldnames=("character", "copyright", "trigger", "core_tags", "count", "url"),
    )
    writer.writeheader()
    writer.writerows(rows)
    return output.getvalue().encode("utf-8")


class CharacterDatabaseUpdateTests(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        root = Path(self.temp_dir.name)
        update_script.CHARACTER_DATA = root / "character_data.js"
        update_script.OFFICIAL_DATA = root / "character_official_data.json"
        update_script.DATABASE_META = root / "character_database_meta.json"
        update_script.CHARACTER_DATA.write_text(
            'const characterData = [{"name":"existing","copyright":"series",'
            '"post_count":10,"gender":"1girl","hair":"blue","eye":"blue"}];\n\n'
            "window.characterData = characterData;\n",
            encoding="utf-8",
        )
        update_script.OFFICIAL_DATA.write_text(
            '{"existing||series":{"trigger":"existing, series","tags":["old tag"]}}',
            encoding="utf-8",
        )
        self.manifest = {
            "version": "2026-12-01",
            "r2_base": "https://cdn.animadex.net",
            "csv": {"characters": "https://cdn.animadex.net/export/characters.csv"},
        }
        self.csv_data = export_csv([
            {
                "character": "existing",
                "copyright": "series",
                "trigger": "existing, series",
                "core_tags": "1girl, blue hair, blue eyes",
                "count": "20",
                "url": "",
            },
            {
                "character": "new_character",
                "copyright": "new_series",
                "trigger": "new character, new series",
                "core_tags": "1girl, red hair, green eyes",
                "count": "15",
                "url": "",
            },
            {
                "character": "another",
                "copyright": "another_series",
                "trigger": "another, another series",
                "core_tags": "1boy, brown hair, red eyes",
                "count": "5",
                "url": "",
            },
        ])

    def tearDown(self):
        self.temp_dir.cleanup()

    def test_imports_official_csv_and_preserves_known_facets(self):
        with patch.dict(os.environ, {update_script.EXPORT_TOKEN_ENV: "test-export-token"}), patch.object(
            updater, "fetch_manifest", return_value=self.manifest
        ) as fetch_manifest, patch.object(
            updater, "fetch_character_csv", return_value=self.csv_data
        ) as fetch_csv:
            result = update_script.update_database()

        self.assertEqual(result, (3, 1, True))
        fetch_manifest.assert_called_once_with("test-export-token", timeout=60, attempts=3)
        fetch_csv.assert_called_once_with(
            self.manifest["csv"]["characters"],
            self.manifest["r2_base"],
            timeout=60,
            attempts=3,
        )
        raw = update_script.CHARACTER_DATA.read_text(encoding="utf-8")
        characters = json.loads(raw.removeprefix("const characterData = ").split(";\n\nwindow", 1)[0])
        self.assertEqual([item["name"] for item in characters], ["existing", "new character", "another"])
        self.assertEqual(characters[0]["gender"], "1girl")
        self.assertEqual(characters[0]["hair"], "blue")
        self.assertEqual(characters[1]["hair"], "red")
        self.assertEqual(characters[1]["eye"], "green")
        self.assertEqual(characters[2]["gender"], "1boy")
        official = json.loads(update_script.OFFICIAL_DATA.read_text(encoding="utf-8"))
        self.assertEqual(official["existing||series"]["tags"], ["1girl", "blue hair", "blue eyes"])
        self.assertNotIn("new character||new series", official)
        self.assertEqual(json.loads(update_script.DATABASE_META.read_text(encoding="utf-8")), {"version": "2026-12-01"})

    def test_missing_export_token_fails_before_network_access(self):
        with patch.dict(os.environ, {}, clear=True), patch.object(update_script, "sync_catalog") as sync_catalog:
            with self.assertRaisesRegex(RuntimeError, "ANIMADEX_EXPORT_TOKEN"):
                update_script.update_database()
        sync_catalog.assert_not_called()

    def test_manifest_token_is_sent_only_in_the_authorization_header(self):
        response = io.BytesIO(b'{"version":"2026-12-01"}')
        with patch.object(updater, "_open_url", return_value=response) as urlopen:
            self.assertEqual(updater.fetch_manifest("sensitive-export-token"), {"version": "2026-12-01"})
        request = urlopen.call_args.args[0]
        self.assertEqual(request.get_header("X-export-token"), "sensitive-export-token")
        self.assertNotIn("sensitive-export-token", request.full_url)

    def test_https_connection_prefers_ipv4_but_keeps_hostname(self):
        addresses = [(socket.AF_INET, socket.SOCK_STREAM, socket.IPPROTO_TCP, "", ("172.67.158.11", 443))]
        with patch.object(updater.socket, "getaddrinfo", return_value=addresses) as resolve, patch.object(
            updater.socket,
            "create_connection",
            return_value=object(),
        ) as connect:
            updater._create_ipv4_connection(("blobs.animadex.net", 443), 8)

        resolve.assert_called_once_with("blobs.animadex.net", 443, socket.AF_INET, socket.SOCK_STREAM)
        connect.assert_called_once_with(("172.67.158.11", 443), 8, None)
        connection = updater._IPv4HTTPSConnection("blobs.animadex.net", 443)
        self.assertEqual(connection.host, "blobs.animadex.net")

    def test_dns_failure_reports_connectivity_instead_of_token_failure(self):
        error = updater.urllib.error.URLError(socket.gaierror(11001, "getaddrinfo failed"))
        with patch.object(updater, "_open_url", side_effect=error):
            with self.assertRaisesRegex(RuntimeError, "Cannot resolve animadex.net") as raised:
                updater.fetch_manifest("test-export-token", timeout=1, attempts=1)

        self.assertIn("Check your internet connection, DNS", str(raised.exception))

    def test_connection_reset_retries_then_reports_the_host(self):
        reset = updater.urllib.error.URLError(ConnectionResetError(10054, "connection reset"))
        with patch.object(updater.time, "sleep"), patch.object(
            updater,
            "_open_url",
            side_effect=[reset, io.BytesIO(b'{"version":"2026-12-01"}')],
        ) as urlopen:
            manifest = updater.fetch_manifest("test-export-token", timeout=1, attempts=2)
        self.assertEqual(manifest, {"version": "2026-12-01"})
        self.assertEqual(urlopen.call_count, 2)

        with patch.object(updater, "_open_url", side_effect=reset):
            with self.assertRaisesRegex(RuntimeError, "HTTPS connection to animadex.net was reset"):
                updater.fetch_manifest("test-export-token", timeout=1, attempts=1)

        with patch.object(updater.time, "sleep"), patch.object(
            updater,
            "_open_url",
            side_effect=[ConnectionResetError(10054, "connection reset"), io.BytesIO(b'{"version":"2026-12-01"}')],
        ) as urlopen:
            manifest = updater.fetch_manifest("test-export-token", timeout=1, attempts=2)
        self.assertEqual(manifest, {"version": "2026-12-01"})
        self.assertEqual(urlopen.call_count, 2)

    def test_manifest_callback_runs_before_csv_download(self):
        on_manifest_valid = Mock()
        with patch.object(updater, "fetch_manifest", return_value=self.manifest), patch.object(
            updater,
            "fetch_character_csv",
            side_effect=RuntimeError("Cannot resolve blobs.animadex.net"),
        ):
            with self.assertRaisesRegex(RuntimeError, "Cannot resolve blobs.animadex.net"):
                updater.sync_catalog(
                    "test-export-token",
                    [],
                    {},
                    None,
                    on_manifest_valid=on_manifest_valid,
                )

        on_manifest_valid.assert_called_once_with()

    def test_saved_export_token_is_persisted_with_private_permissions(self):
        token_path = Path(self.temp_dir.name) / "user-data" / "animadex_export_token"
        updater.save_export_token(token_path, "user-export-token")

        self.assertEqual(updater.load_export_token(token_path), "user-export-token")
        self.assertEqual(stat.S_IMODE(token_path.stat().st_mode), 0o600)
        self.assertEqual(stat.S_IMODE(token_path.parent.stat().st_mode), 0o700)
        self.assertEqual(updater.load_export_token(token_path.with_name("missing-token")), "")

    def test_unchanged_export_version_skips_csv_download(self):
        update_script.DATABASE_META.write_text('{"version":"2026-12-01"}', encoding="utf-8")
        with patch.dict(os.environ, {update_script.EXPORT_TOKEN_ENV: "test-export-token"}), patch.object(
            updater, "fetch_manifest", return_value=self.manifest
        ), patch.object(updater, "fetch_character_csv") as fetch_csv:
            self.assertEqual(update_script.update_database(), (1, 1, False))
        fetch_csv.assert_not_called()

    def test_invalid_export_url_is_rejected(self):
        with self.assertRaisesRegex(RuntimeError, "unexpected character CSV URL"):
            updater.fetch_character_csv(
                "https://attacker.example/characters.csv",
                self.manifest["r2_base"],
            )

    def test_invalid_csv_does_not_replace_the_local_catalog(self):
        before_characters = update_script.CHARACTER_DATA.read_text(encoding="utf-8")
        before_official = update_script.OFFICIAL_DATA.read_text(encoding="utf-8")
        bad_csv = export_csv([{
            "character": "",
            "copyright": "",
            "trigger": "",
            "core_tags": "",
            "count": "10",
            "url": "",
        }])
        with patch.dict(os.environ, {update_script.EXPORT_TOKEN_ENV: "test-export-token"}), patch.object(
            updater, "fetch_manifest", return_value=self.manifest
        ), patch.object(updater, "fetch_character_csv", return_value=bad_csv):
            with self.assertRaisesRegex(RuntimeError, "missing character or copyright"):
                update_script.update_database()

        self.assertEqual(update_script.CHARACTER_DATA.read_text(encoding="utf-8"), before_characters)
        self.assertEqual(update_script.OFFICIAL_DATA.read_text(encoding="utf-8"), before_official)
        self.assertFalse(update_script.DATABASE_META.exists())


if __name__ == "__main__":
    unittest.main()
