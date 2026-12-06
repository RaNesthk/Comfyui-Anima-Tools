from __future__ import annotations

import csv
import http.client
import io
import json
import os
import re
import socket
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Callable


EXPORT_MANIFEST_URL = "https://animadex.net/api/export/manifest"
MAX_EXPORT_BYTES = 128 * 1024 * 1024

HAIR_TAGS = {
    "black hair": "black",
    "blonde hair": "blonde",
    "white hair": "white",
    "silver hair": "white",
    "gray hair": "white",
    "grey hair": "white",
    "brown hair": "brown",
    "blue hair": "blue",
    "aqua hair": "blue",
    "cyan hair": "blue",
    "pink hair": "pink",
    "red hair": "red",
    "purple hair": "purple",
    "green hair": "green",
}
EYE_TAGS = {
    "black eyes": "black",
    "blue eyes": "blue",
    "aqua eyes": "blue",
    "cyan eyes": "blue",
    "white eyes": "white",
    "silver eyes": "white",
    "gray eyes": "white",
    "grey eyes": "white",
    "brown eyes": "brown",
    "blonde eyes": "yellow",
    "yellow eyes": "yellow",
    "gold eyes": "yellow",
    "pink eyes": "pink",
    "red eyes": "red",
    "purple eyes": "purple",
    "green eyes": "green",
}


def _create_ipv4_connection(address, timeout, source_address=None):
    host, port = address
    try:
        addresses = socket.getaddrinfo(host, port, socket.AF_INET, socket.SOCK_STREAM)
    except socket.gaierror:
        return socket.create_connection(address, timeout, source_address)

    last_error = None
    for family, socktype, protocol, _, sockaddr in addresses:
        try:
            return socket.create_connection((sockaddr[0], port), timeout, source_address)
        except OSError as error:
            last_error = error
    if last_error:
        raise last_error
    raise OSError(f"No IPv4 address found for {host}")


class _IPv4HTTPSConnection(http.client.HTTPSConnection):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        self._create_connection = _create_ipv4_connection


class _IPv4HTTPSHandler(urllib.request.HTTPSHandler):
    def https_open(self, request):
        return self.do_open(_IPv4HTTPSConnection, request, context=self._context)


def _open_url(request, timeout):
    opener = urllib.request.build_opener(_IPv4HTTPSHandler())
    return opener.open(request, timeout=timeout)


def normalize(value: str | None) -> str:
    return re.sub(r"\s+", " ", str(value or "").replace("_", " ").strip().lower())


def key_for(name: str | None, copyright: str | None) -> str:
    return f"{normalize(name)}||{normalize(copyright)}"


def load_character_data(path) -> list[dict]:
    raw = path.read_text(encoding="utf-8")
    raw = re.sub(r"^const characterData = ", "", raw)
    raw = re.sub(r";\s*window\.characterData = characterData;\s*$", "", raw)
    return json.loads(raw)


def load_json(path, default):
    if not path.exists():
        return default
    result = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(result, type(default)):
        raise RuntimeError(f"Invalid JSON data in {path}")
    return result


def load_export_token(path: Path) -> str:
    try:
        return path.read_text(encoding="utf-8").strip()
    except FileNotFoundError:
        return ""


def save_export_token(path: Path, token: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    os.chmod(path.parent, 0o700)
    temporary = path.with_suffix(path.suffix + ".tmp")
    try:
        descriptor = os.open(temporary, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(token)
        os.chmod(temporary, 0o600)
        temporary.replace(path)
    finally:
        temporary.unlink(missing_ok=True)


def write_catalog(character_path: Path, official_path: Path, meta_path: Path, characters: list[dict], official: dict, version: str) -> None:
    character_contents = (
        "const characterData = "
        + json.dumps(characters, ensure_ascii=False, indent=4)
        + ";\n\nwindow.characterData = characterData;\n"
    )
    official_contents = json.dumps(official, ensure_ascii=False, separators=(",", ":"))
    meta_contents = json.dumps({"version": version}, ensure_ascii=False, separators=(",", ":"))
    outputs = (
        (character_path, character_contents),
        (official_path, official_contents),
        (meta_path, meta_contents),
    )
    staged = []
    try:
        for path, contents in outputs:
            path.parent.mkdir(parents=True, exist_ok=True)
            temporary = path.with_suffix(path.suffix + ".tmp")
            with temporary.open("w", encoding="utf-8", newline="\n") as handle:
                handle.write(contents)
            staged.append((temporary, path))
        for temporary, destination in staged:
            temporary.replace(destination)
    finally:
        for temporary, _ in staged:
            temporary.unlink(missing_ok=True)


def _read_url(url: str, headers: dict[str, str], label: str, timeout: int, attempts: int) -> bytes:
    request = urllib.request.Request(
        url,
        headers={
            "User-Agent": "ComfyUI-Anima-Tools/database-updater",
            "Accept": "application/json,text/csv;q=0.9,*/*;q=0.8",
            **headers,
        },
    )
    for attempt in range(attempts):
        try:
            with _open_url(request, timeout=timeout) as response:
                body = response.read(MAX_EXPORT_BYTES + 1)
            if len(body) > MAX_EXPORT_BYTES:
                raise RuntimeError(f"Animadex {label} exceeds the {MAX_EXPORT_BYTES}-byte limit")
            return body
        except urllib.error.HTTPError as error:
            if error.code in (401, 403):
                raise RuntimeError("Animadex export token was rejected; replace the configured token.") from error
            if error.code == 503:
                raise RuntimeError("Animadex has not published the catalogue export yet.") from error
            if attempt == attempts - 1 or error.code < 500 and error.code != 429:
                raise RuntimeError(f"Animadex {label} request failed with HTTP {error.code}") from error
        except urllib.error.URLError as error:
            if isinstance(error.reason, socket.gaierror) or "getaddrinfo" in str(error.reason).lower():
                host = urllib.parse.urlsplit(url).hostname or "animadex.net"
                raise RuntimeError(
                    f"Cannot resolve {host}. Check your internet connection, DNS, VPN, proxy, or firewall, then retry."
                ) from error
            reason = error.reason
            reset = (
                isinstance(reason, ConnectionResetError)
                or getattr(reason, "winerror", None) == 10054
                or "10054" in str(reason)
            )
            if reset and attempt == attempts - 1:
                host = urllib.parse.urlsplit(url).hostname or "Animadex"
                raise RuntimeError(
                    f"The HTTPS connection to {host} was reset. Check your VPN, proxy, firewall, or network filtering, "
                    "then retry."
                ) from error
            if attempt == attempts - 1:
                raise
        except TimeoutError:
            if attempt == attempts - 1:
                raise
        except OSError as error:
            if not isinstance(error, ConnectionResetError) and getattr(error, "winerror", None) != 10054:
                raise
            if attempt == attempts - 1:
                host = urllib.parse.urlsplit(url).hostname or "Animadex"
                raise RuntimeError(
                    f"The HTTPS connection to {host} was reset. Check your VPN, proxy, firewall, or network filtering, "
                    "then retry."
                ) from error
        time.sleep(2**attempt)
    raise RuntimeError(f"Failed to fetch Animadex {label}")


def fetch_manifest(token: str, timeout: int = 60, attempts: int = 3) -> dict:
    payload = json.loads(
        _read_url(
            EXPORT_MANIFEST_URL,
            {"X-Export-Token": token},
            "export manifest",
            timeout,
            attempts,
        ).decode("utf-8")
    )
    if not isinstance(payload, dict):
        raise RuntimeError("Animadex returned an invalid export manifest")
    return payload


def _validate_export_url(url: str, r2_base: str) -> None:
    parsed_url = urllib.parse.urlsplit(url)
    parsed_base = urllib.parse.urlsplit(r2_base)
    if (
        parsed_url.scheme != "https"
        or parsed_base.scheme != "https"
        or not parsed_url.hostname
        or parsed_url.hostname != parsed_base.hostname
    ):
        raise RuntimeError("Animadex manifest contained an unexpected character CSV URL")


def fetch_character_csv(url: str, r2_base: str, timeout: int = 60, attempts: int = 3) -> bytes:
    _validate_export_url(url, r2_base)
    return _read_url(url, {}, "character CSV", timeout, attempts)


def _parse_tags(value: str) -> list[str]:
    return [tag.strip() for tag in str(value or "").split(",") if tag.strip()]


def _facet(tags: list[str], vocabulary: dict[str, str], fallback: str) -> str:
    for tag in tags:
        normalized = tag.lower().replace("_", " ").strip()
        if normalized in vocabulary:
            return vocabulary[normalized]
    return fallback


def parse_character_csv(
    csv_data: bytes,
    old_characters: list[dict],
    old_official: dict,
) -> tuple[list[dict], dict]:
    try:
        text = csv_data.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise RuntimeError("Animadex character CSV is not valid UTF-8") from error

    reader = csv.DictReader(io.StringIO(text))
    required = {"character", "copyright", "trigger", "core_tags"}
    missing = required - set(reader.fieldnames or [])
    if missing:
        raise RuntimeError(f"Animadex character CSV is missing columns: {', '.join(sorted(missing))}")

    old_by_key = {
        key_for(item.get("name"), item.get("copyright")): item
        for item in old_characters
    }
    cached_official_keys = set(old_official) | set(old_by_key)
    characters_by_key = {}
    official = {}

    for line_number, row in enumerate(reader, start=2):
        name = normalize(row.get("character"))
        copyright = normalize(row.get("copyright"))
        if not name or not copyright:
            raise RuntimeError(f"Animadex character CSV has a missing character or copyright on line {line_number}")

        key = key_for(name, copyright)
        previous = old_by_key.get(key, {})
        tags = _parse_tags(row.get("core_tags", ""))
        try:
            count = int(row.get("count") or previous.get("post_count") or 0)
        except (TypeError, ValueError) as error:
            raise RuntimeError(f"Animadex character CSV has an invalid count on line {line_number}") from error

        characters_by_key[key] = {
            "name": name,
            "copyright": copyright,
            "post_count": count,
            "gender": _facet(tags, {"1girl": "1girl", "1boy": "1boy"}, previous.get("gender", "")),
            "hair": _facet(tags, HAIR_TAGS, previous.get("hair", "")),
            "eye": _facet(tags, EYE_TAGS, previous.get("eye", "")),
        }

        if key in cached_official_keys:
            official[key] = {
                "trigger": str(row.get("trigger") or "").strip() or f"{name}, {copyright}",
                "tags": tags,
            }

    minimum_expected = max(1, int(len(old_characters) * 0.8))
    if len(characters_by_key) < minimum_expected:
        raise RuntimeError(
            f"Animadex character CSV appears incomplete: expected at least {minimum_expected} "
            f"characters, received {len(characters_by_key)}"
        )

    characters = sorted(
        characters_by_key.values(),
        key=lambda item: item["post_count"],
        reverse=True,
    )
    return characters, official


def sync_catalog(
    token: str,
    old_characters: list[dict],
    old_official: dict,
    current_version: str | None,
    timeout: int = 60,
    attempts: int = 3,
    on_manifest_valid: Callable[[], None] | None = None,
) -> tuple[list[dict], dict, str, bool]:
    manifest = fetch_manifest(token, timeout=timeout, attempts=attempts)
    version = str(manifest.get("version") or "").strip()
    csv_info = manifest.get("csv")
    r2_base = str(manifest.get("r2_base") or "").strip()
    csv_url = csv_info.get("characters") if isinstance(csv_info, dict) else None
    if not version or not isinstance(csv_url, str) or not r2_base:
        raise RuntimeError("Animadex export manifest is missing its version or character CSV URL")

    if on_manifest_valid is not None:
        on_manifest_valid()

    if current_version == version:
        return old_characters, old_official, version, False

    csv_data = fetch_character_csv(csv_url, r2_base, timeout=timeout, attempts=attempts)
    characters, official = parse_character_csv(csv_data, old_characters, old_official)
    return characters, official, version, True
