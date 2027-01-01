#!/usr/bin/env python3
"""Publish data files to GitHub Releases and keep catalog.json in sync.

  tools/data.py publish FILE.zip --type tafsir --name-en "..." --name-ar "..."
  tools/data.py check [--download]

Needs Python 3.9+ and the GitHub CLI (`gh auth login`). See README.md.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import zipfile
from datetime import datetime, timezone
from pathlib import Path

REPO = "aymendn/quran-data"
CATALOG = Path(__file__).resolve().parent.parent / "catalog.json"
PAGES = 604
VERSES = {"hafs": 6236, "warsh": 6214}
TABLES = {  # table, verse column, text column
    "tafsir": ("verses", "ayah", "text"),
    "tafsir.quranenc": ("translations", "aya", "translation"),
    "text": ("arabic_text", "ayah", "text"),
}


def fail(message):
    sys.exit(f"error: {message}")


def gh(*args, check=True):
    result = subprocess.run(["gh", *args], capture_output=True, text=True)
    if check and result.returncode:
        fail(f"gh {' '.join(args[:3])}: {result.stderr.strip()}")
    return result


def sha256(path):
    digest = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            digest.update(chunk)
    return digest.hexdigest()


def load():
    if CATALOG.exists():
        return json.loads(CATALOG.read_text("utf-8"))
    return {"schemaVersion": 1, "updatedAt": None, "items": []}


def save(catalog):
    catalog["updatedAt"] = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    tmp = CATALOG.with_suffix(".tmp")
    tmp.write_text(json.dumps(catalog, ensure_ascii=False, indent=2) + "\n", "utf-8")
    os.replace(tmp, CATALOG)


def inspect(path, kind, numbering):
    """Check the zip is complete and return what the app needs to install it."""
    try:
        archive = zipfile.ZipFile(path)
    except zipfile.BadZipFile:
        fail(f"{path.name} is not a zip file")
    with archive:
        if archive.testzip():
            fail(f"{path.name} is corrupted")
        files = [i for i in archive.infolist() if not i.is_dir()]
        names = {i.filename for i in files}
        if any(n.startswith("/") or ".." in Path(n).parts for n in names):
            fail("the zip contains unsafe paths")
        size = sum(i.file_size for i in files)

        if kind == "riwayah":
            for prefix, digits, extension in (("", 1, "jpg"), ("", 1, "png"), ("page", 3, "png"), ("page", 3, "jpg")):
                pages = {f"{path.stem}/{prefix}{p:0{digits}}.{extension}" for p in range(1, PAGES + 1)}
                if names == pages:
                    return size, {
                        "directory": path.stem,
                        "pageCount": PAGES,
                        "pagePrefix": prefix,
                        "pageDigits": digits,
                        "pageExtension": extension,
                    }
            fail(f"expected exactly {PAGES} page images inside a '{path.stem}/' folder")

        db = f"{path.stem}.db"
        if names != {db}:
            fail(f"expected exactly one file named {db}")
        with tempfile.TemporaryDirectory() as folder:
            check_database(archive.extract(db, folder), TABLES[kind], VERSES[numbering])
        return size, {"file": db}


def check_database(path, columns, verses):
    table, ayah, text = columns
    with open(path, "rb") as f:
        if f.read(20)[18:20] != b"\x01\x01":
            fail("database is in WAL mode, run: sqlite3 FILE.db 'pragma journal_mode=delete'")
    db = sqlite3.connect(path)
    try:
        count = db.execute(f"select count(*) from (select distinct sura, {ayah} from {table})").fetchone()[0]
        empty = db.execute(f"select count(*) from {table} where trim(coalesce({text}, '')) = ''").fetchone()[0]
        # A row with only a number points to the row that has the text
        texts = dict(db.execute(f"select rowid, {text} from {table}"))
    except sqlite3.Error as e:
        fail(f"cannot read the '{table}' table: {e}")
    finally:
        db.close()
    if count != verses:
        fail(f"database has {count} verses, expected {verses}")
    if empty:
        fail(f"database has {empty} verses without text")
    numbers = [str(t) for t in texts.values() if str(t).isdigit()]
    if numbers and table != "verses":
        fail(f"database has {len(numbers)} verses with a number instead of text")
    if any(str(texts.get(int(n), n)).isdigit() for n in numbers):
        fail("database has row numbers that do not lead to a text")


def remote_assets(tag):
    """Assets of a release by name, or None if the release does not exist."""
    result = gh("api", f"repos/{REPO}/releases/tags/{tag}", check=False)
    if result.returncode:
        if "404" in result.stderr:
            return None
        fail(result.stderr.strip())
    return {a["name"]: a for a in json.loads(result.stdout)["assets"]}


def upload(path, tag, digest):
    assets = remote_assets(tag)
    if assets is None:
        gh("release", "create", tag, "-R", REPO, "--title", tag, "--latest=false",
           "--notes", "Data files used by the app. See catalog.json. Published files are never replaced.")
        assets = {}
    if path.name not in assets:
        print(f"uploading {path.name} to {tag}...", flush=True)
        gh("release", "upload", tag, str(path), "-R", REPO)
        assets = remote_assets(tag) or {}
    asset = assets.get(path.name)
    if not asset or asset["state"] != "uploaded":
        fail(f"{path.name} did not finish uploading to {tag}")
    if asset["digest"] != f"sha256:{digest}":
        fail(f"{tag} already has a different {path.name}. Published files are never replaced")


def publish(args):
    path = args.file.resolve()
    if not path.is_file() or not re.fullmatch(r"[a-z0-9][a-z0-9.\-]*\.zip", path.name):
        fail("FILE must be an existing .zip with a lowercase name, like tafsir.muyassar.zip")
    catalog = load()
    old = next((i for i in catalog["items"] if i["id"] == path.stem), None)
    if old and old["type"] != args.type:
        fail(f"{path.stem} is already published as a {old['type']}")
    numbering = args.numbering or (old or {}).get("numbering")
    if not numbering:
        fail("--numbering is required for a new item")

    installed, content = inspect(path, args.type, numbering)
    digest = sha256(path)
    if old and old["sha256"] == digest:
        version = old["version"]  # same file: only the names may have changed
    else:
        version = old["version"] + 1 if old else 1
    tag = f"{args.type}-v{version}"

    item = {
        "id": path.stem,
        "type": args.type,
        "version": version,
        "name": dict((old or {}).get("name", {})),
        "description": dict((old or {}).get("description", {})),
        "numbering": numbering,
        "quality": args.quality or (old or {}).get("quality"),
        "size": path.stat().st_size,
        "installedSize": installed,
        "sha256": digest,
        "content": content,
        "urls": [f"https://github.com/{REPO}/releases/download/{tag}/{path.name}", *args.mirror],
    }
    if old and version == old["version"] and not args.mirror:
        item["urls"] = old["urls"]
    for key, value in (("name", (args.name_ar, args.name_en)), ("description", (args.desc_ar, args.desc_en))):
        item[key].update({k: v for k, v in zip(("arabic", "english"), value) if v})
    if set(item["name"]) != {"arabic", "english"}:
        fail("--name-ar and --name-en are required for a new item")
    if args.type == "riwayah" and not item["quality"]:
        fail("--quality is required for a new riwayah")
    item = {k: v for k, v in item.items() if v not in (None, {})}

    if args.dry_run:
        print(json.dumps(item, ensure_ascii=False, indent=2))
        return
    upload(path, tag, digest)
    if old:
        catalog["items"][catalog["items"].index(old)] = item
    else:
        catalog["items"].append(item)
    save(catalog)
    print(f"published {path.stem} v{version}. Now commit and push catalog.json")


def check(args):
    """Compare every catalog entry with what GitHub is really serving."""
    problems = 0
    releases = {}
    for item in load()["items"]:
        tag, name = item["urls"][0].split("/")[-2:]
        if tag not in releases:
            releases[tag] = remote_assets(tag) or {}
        asset = releases[tag].get(name)
        ok = bool(asset) and asset["digest"] == f"sha256:{item['sha256']}" and asset["size"] == item["size"]
        if ok and args.download:
            with tempfile.TemporaryDirectory() as folder:
                gh("release", "download", tag, "-R", REPO, "-p", name, "-D", folder)
                ok = sha256(Path(folder) / name) == item["sha256"]
        print("ok  " if ok else "BAD ", item["id"], f"v{item['version']}")
        problems += not ok
    if problems:
        fail(f"{problems} item(s) do not match")


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    commands = parser.add_subparsers(dest="command", required=True)
    p = commands.add_parser("publish", help="upload a zip and add it to the catalog")
    p.add_argument("file", type=Path)
    p.add_argument("--type", required=True, choices=["riwayah", *TABLES])
    p.add_argument("--numbering", choices=sorted(VERSES), help="verse numbering the file uses")
    p.add_argument("--quality", choices=["high", "low"], help="riwayah only")
    p.add_argument("--name-ar")
    p.add_argument("--name-en")
    p.add_argument("--desc-ar")
    p.add_argument("--desc-en")
    p.add_argument("--mirror", action="append", default=[], help="backup link to the same file")
    p.add_argument("--dry-run", action="store_true", help="validate and print, upload nothing")
    p.set_defaults(run=publish)
    c = commands.add_parser("check", help="verify the catalog against the releases")
    c.add_argument("--download", action="store_true", help="also download and hash every file")
    c.set_defaults(run=check)
    args = parser.parse_args()
    if not shutil.which("gh"):
        fail("GitHub CLI not found, install it with: brew install gh")
    args.run(args)


if __name__ == "__main__":
    main()
