from __future__ import annotations

import json
import re
import time
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
CHARACTER_DATA = ROOT / "js" / "character_data.js"
OFFICIAL_DATA = ROOT / "js" / "character_official_data.json"
SEARCH_API = "https://animadex.net/api/characters/search"
REQUEST_DELAY = 0.1


def normalize(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("_", " ").strip().lower())


def key_for(name: str | None, copyright: str | None) -> str:
    return f"{normalize(name)}||{normalize(copyright)}"


def load_local_characters() -> list[dict]:
    raw = CHARACTER_DATA.read_text(encoding="utf-8")
    raw = re.sub(r"^const characterData = ", "", raw)
    raw = re.sub(r";\s*window\.characterData = characterData;\s*$", "", raw)
    return json.loads(raw)


def load_local_official_data() -> dict:
    if not OFFICIAL_DATA.exists():
        return {}
    return json.loads(OFFICIAL_DATA.read_text(encoding="utf-8"))


def fetch_page(page: int) -> dict:
    url = f"{SEARCH_API}?sort=count&page={page}"
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ComfyUI-Anima-Tools/database-updater",
            "Accept": "application/json",
        },
    )
    for attempt in range(3):
        try:
            with urllib.request.urlopen(request, timeout=30) as response:
                payload = json.loads(response.read().decode("utf-8"))
            if not isinstance(payload, dict):
                raise RuntimeError(f"Animadex returned an invalid response for page {page}")
            return payload
        except (urllib.error.URLError, TimeoutError, json.JSONDecodeError):
            if attempt == 2:
                raise
            time.sleep(2**attempt)
    raise RuntimeError(f"Failed to fetch Animadex page {page}")


def _text(value, fallback: str = "") -> str:
    if isinstance(value, str):
        return value.strip() or fallback
    return fallback


def _stage(path: Path, contents: str) -> Path:
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8", newline="\n") as handle:
        handle.write(contents)
    return temporary


def update_database() -> tuple[int, int]:
    old_characters = load_local_characters()
    old_by_key = {
        key_for(item.get("name"), item.get("copyright")): item
        for item in old_characters
    }
    old_official = load_local_official_data()
    official = {}
    cached_official_keys = set(old_official) | set(old_by_key)
    characters_by_key = {}
    page = 1
    total_pages = None
    page_size = None

    while total_pages is None or page <= total_pages:
        payload = fetch_page(page)
        rows = payload.get("results")
        if not isinstance(rows, list) or not rows:
            raise RuntimeError(f"Animadex returned no character results for page {page}")

        if total_pages is None:
            try:
                total_pages = int(payload["pages"])
            except (KeyError, TypeError, ValueError) as error:
                raise RuntimeError("Animadex response did not include a valid page count") from error
            if total_pages < 1:
                raise RuntimeError(f"Animadex returned an invalid page count: {total_pages}")
            page_size = len(rows)
        elif page < total_pages and len(rows) < page_size:
            raise RuntimeError(
                f"Animadex returned an incomplete page {page}: "
                f"expected at least {page_size} rows, received {len(rows)}"
            )

        for row in rows:
            name = _text(row.get("slug") or row.get("name"))
            if not name:
                raise RuntimeError(f"Animadex returned a character without a name on page {page}")
            copyright = _text(row.get("copyright"))
            try:
                count = int(row.get("count", row.get("post_count")))
            except (TypeError, ValueError) as error:
                raise RuntimeError(f"Animadex returned an invalid count for {name}") from error

            key = key_for(name, copyright)
            previous = old_by_key.get(key, {})
            characters_by_key[key] = {
                "name": name,
                "copyright": copyright,
                "post_count": count,
                "gender": _text(row.get("gender"), previous.get("gender", "")),
                "hair": _text(row.get("hair"), previous.get("hair", "")),
                "eye": _text(row.get("eye"), previous.get("eye", "")),
            }

            if key in cached_official_keys:
                previous_official = old_official.get(key, {})
                official[key] = {
                    "trigger": _text(row.get("trigger"), previous_official.get("trigger", "")),
                    "tags": row["tags"] if isinstance(row.get("tags"), list) else previous_official.get("tags", []),
                }

        if page % 25 == 0:
            print(f"page={page}/{total_pages} characters={len(characters_by_key)}", flush=True)
        if page < total_pages:
            time.sleep(REQUEST_DELAY)
        page += 1

    minimum_complete_size = page_size * (total_pages - 1)
    if len(characters_by_key) < minimum_complete_size:
        raise RuntimeError(
            "Animadex pagination was incomplete: "
            f"expected at least {minimum_complete_size} unique characters, "
            f"received {len(characters_by_key)}"
        )

    characters = sorted(
        characters_by_key.values(),
        key=lambda item: item["post_count"],
        reverse=True,
    )
    character_contents = (
        "const characterData = "
        + json.dumps(characters, ensure_ascii=False, indent=4)
        + ";\n\nwindow.characterData = characterData;\n"
    )
    official_contents = json.dumps(official, ensure_ascii=False, separators=(",", ":"))

    staged = [
        (_stage(CHARACTER_DATA, character_contents), CHARACTER_DATA),
        (_stage(OFFICIAL_DATA, official_contents), OFFICIAL_DATA),
    ]
    try:
        for temporary, destination in staged:
            temporary.replace(destination)
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)

    return len(characters), len(official)


def main() -> None:
    characters, official = update_database()
    print(f"updated characters={characters} officialTags={official}", flush=True)


if __name__ == "__main__":
    main()
