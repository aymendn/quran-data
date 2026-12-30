# quran-data

Quran page images, tafsirs and verse text used by the Quran app.

This repo only holds the **catalog** and the **publishing tool**. The data files are in
[Releases](https://github.com/aymendn/quran-data/releases), so git stays small.

```
catalog.json     every available file: version, size, checksum, download links
tools/data.py    validates and uploads files, then updates catalog.json
Releases
  riwayah-v1     page images, 604 per zip
  tafsir-v1      tafsir databases
  text-v1        verse text databases
```

The app reads `https://raw.githubusercontent.com/aymendn/quran-data/main/catalog.json`.

## Add or update a file

Needs Python 3.9+ and the [GitHub CLI](https://cli.github.com) (`gh auth login`).

```sh
tools/data.py publish ~/Downloads/tafsir.tabari.zip --type tafsir --numbering hafs \
  --name-ar "تفسير الطبري" --name-en "Tafsir Al-Tabari"

git commit -am "Add Tafsir Al-Tabari" && git push
```

The app only sees the file once `catalog.json` is pushed. Add `--dry-run` to validate without uploading.

To update a file, publish a zip with the same name. It gets the next version and keeps its names,
so only `--type` is needed. To remove one, delete its entry from `catalog.json` and leave the
release alone, so older app versions keep working.

`tools/data.py check` compares the catalog with GitHub. Add `--download` to re-download and hash everything.

## File format

| Type | The zip contains |
|---|---|
| `riwayah` | a folder named like the zip, with 604 images: `1.jpg` or `page001.png` style |
| `tafsir` | `<name>.db` with a `verses(sura, ayah, text)` table |
| `text` | `<name>.db` with an `arabic_text(sura, ayah, text)` table |

`numbering` says how verses are counted: `hafs` has 6,236 verses and `warsh` has 6,214.
The same number can mean a different verse in each, so never mix them.

## Rules

- Never replace or delete a published file. Publish a new version.
- Never commit data files. `.gitignore` blocks them.
