from __future__ import annotations

import os
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from anima_character_database import load_character_data, load_json, sync_catalog, write_catalog  # noqa: E402


CHARACTER_DATA = ROOT / "js" / "character_data.js"
OFFICIAL_DATA = ROOT / "js" / "character_official_data.json"
DATABASE_META = ROOT / "js" / "character_database_meta.json"
EXPORT_TOKEN_ENV = "ANIMADEX_EXPORT_TOKEN"


def update_database() -> tuple[int, int, bool]:
    token = os.environ.get(EXPORT_TOKEN_ENV, "").strip()
    if not token:
        raise RuntimeError(
            f"Set the GitHub Actions secret {EXPORT_TOKEN_ENV} to an Animadex Offline dataset export token."
        )

    old_characters = load_character_data(CHARACTER_DATA)
    old_official = load_json(OFFICIAL_DATA, {})
    old_meta = load_json(DATABASE_META, {})
    characters, official, version, changed = sync_catalog(
        token,
        old_characters,
        old_official,
        old_meta.get("version"),
    )
    if not changed:
        return len(characters), len(official), False

    write_catalog(CHARACTER_DATA, OFFICIAL_DATA, DATABASE_META, characters, official, version)

    return len(characters), len(official), True


def main() -> None:
    characters, official, changed = update_database()
    if changed:
        print(f"updated characters={characters} cachedOfficialTags={official}", flush=True)
    else:
        print(
            f"Animadex catalogue {load_json(DATABASE_META, {}).get('version')} is already current",
            flush=True,
        )


if __name__ == "__main__":
    main()
