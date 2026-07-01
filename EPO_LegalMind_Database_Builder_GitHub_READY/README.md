# EPO LegalMind Database Builder

This package contains a Windows desktop application source project for converting the EPO Board of Appeal XML bulk file into a Legal Mind-ready document database.

## What it does

- Reads an EPO XML file or ZIP containing an XML file.
- Streams through the XML, so it does not need to load the full file into memory.
- Creates one `.txt` file per decision.
- Organises files by year and division:

```text
LegalMind_EPO/
  metadata_index.xlsx
  metadata_index.csv
  import_log.csv
  2001/
    DBA/
      20010724_D1-00_de.txt
```

- Uses filenames in the format:

```text
YYYYMMDD_T342-89_en.txt
YYYYMMDD_D1-00_de.txt
```

- Supports incremental updates.
- Skips decisions already present in `metadata_index.csv` / `metadata_index.xlsx`.
- Detects changed/corrected decisions by comparing SHA-256 hashes and updates them.
- Writes a metadata index for fast filtering/searching.

## Output metadata

The metadata index includes:

- ECLI
- case number
- date
- year
- division
- language
- procedure language
- headword/title
- keywords
- legal provisions
- text hash
- source file
- status

## Running the application after it is built

Double-click:

```text
EPO_LegalMind_Database_Builder.exe
```

Then select:

1. the EPO XML/ZIP file; and
2. the output database folder.

Click **Build / Update Database**.

## Building the `.exe` on Windows

A Windows machine with Python installed can build the executable by double-clicking:

```text
build_windows_exe.bat
```

The `.exe` will be created in:

```text
dist/EPO_LegalMind_Database_Builder.exe
```

## Building without installing Python locally

Use the included GitHub Actions workflow:

1. Create a new private GitHub repository.
2. Upload the contents of this package.
3. Go to **Actions**.
4. Run **Build Windows EXE**.
5. Download the generated artifact.

The artifact will contain:

```text
EPO_LegalMind_Database_Builder.exe
```

## Command-line mode

The same executable can also be run from the command line:

```bash
EPO_LegalMind_Database_Builder.exe EPDecisions_March2026.zip LegalMind_EPO_Cases --language-mode all
```

Language modes:

- `all`: export each language record separately.
- `en`: export English records only.
- `procedure`: export only records in the procedure language.
- `first-per-ecli`: export one record per ECLI.

## Recommended Legal Mind upload

Upload:

1. the generated year/division folders containing `.txt` files; and
2. `metadata_index.xlsx`.

Each `.txt` file embeds its key metadata at the top, so Legal Mind can retrieve both the judgment text and the surrounding metadata.
