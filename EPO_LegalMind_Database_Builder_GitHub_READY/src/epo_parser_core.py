from __future__ import annotations

import csv
import hashlib
import os
import queue
import re
import sys
import tempfile
import time
import zipfile
import xml.etree.ElementTree as ET
from dataclasses import dataclass
from datetime import datetime
from pathlib import Path
from typing import Callable, Dict, Iterable, List, Optional, Set, Tuple

DECISION_TAG = "ep-appeal-decision"
BIB_TAG = "ep-appeal-bib-data"

SECTION_TITLES = {
    "ep-headword": "HEADWORD / TITLE",
    "ep-legal-refs": "LEGAL PROVISIONS",
    "ep-keywords": "KEYWORDS",
    "ep-headnote": "HEADNOTE",
    "ep-summary-of-facts": "SUMMARY OF FACTS AND SUBMISSIONS",
    "ep-reasons-for-decision": "REASONS FOR THE DECISION",
    "ep-appeal-order": "ORDER",
}

METADATA_COLUMNS = [
    "unique_key", "file_path", "file_name", "date", "year", "division", "case_number",
    "case_number_safe", "case_code", "appeal_number", "appeal_year", "ecli", "language",
    "procedure_language", "appeal_type", "reference", "volume", "headword", "keywords",
    "legal_provisions", "has_headnote", "text_characters", "text_sha256", "source_file",
    "imported_at", "status",
]

@dataclass
class ExportOptions:
    input_path: Path
    output_dir: Path
    language_mode: str = "all"  # all, procedure, en, first-per-ecli
    rebuild: bool = False
    update_changed: bool = True
    limit: Optional[int] = None
    write_txt: bool = True
    write_docx: bool = False

@dataclass
class ExportStats:
    parsed: int = 0
    written_new: int = 0
    updated_changed: int = 0
    skipped_existing: int = 0
    skipped_language: int = 0
    errors: int = 0

ProgressCallback = Callable[[str, ExportStats], None]


def clean_space(text: str) -> str:
    return re.sub(r"[ \t\r\f\v]+", " ", text or "").strip()


def strip_ns(tag: str) -> str:
    return tag.rsplit("}", 1)[-1] if "}" in tag else tag


def text_content(elem: Optional[ET.Element]) -> str:
    if elem is None:
        return ""
    return clean_space("".join(elem.itertext()))


def paragraph_text(elem: ET.Element) -> str:
    chunks: List[str] = []

    def walk(e: ET.Element) -> None:
        tag = strip_ns(e.tag)
        if tag in {"p", "li", "heading", "subheading", "br"} and chunks and chunks[-1] != "\n":
            chunks.append("\n")
        if e.text:
            chunks.append(e.text)
        for child in list(e):
            walk(child)
            if child.tail:
                chunks.append(child.tail)
        if tag in {"p", "li", "heading", "subheading"}:
            chunks.append("\n")

    walk(elem)
    lines = [clean_space(line) for line in "".join(chunks).splitlines()]
    return "\n".join(line for line in lines if line)


def find_text(elem: ET.Element, path: str) -> str:
    return text_content(elem.find(path))


def normalise_case_number(code: str, appeal_number: str, appeal_year: str) -> Tuple[str, str]:
    code = clean_space(code).upper()
    appeal_number = clean_space(appeal_number)
    appeal_year = clean_space(appeal_year)
    num = str(int(appeal_number)) if appeal_number.isdigit() else (appeal_number.lstrip("0") or appeal_number)
    yy = appeal_year[-2:] if len(appeal_year) >= 2 else appeal_year
    display = f"{code} {num}/{yy}".strip()
    safe = f"{code}{num}-{yy}".strip("_-")
    safe = re.sub(r"[^A-Za-z0-9_-]+", "", safe)
    return display, safe


def safe_filename_part(value: str, fallback: str = "unknown") -> str:
    value = clean_space(value) or fallback
    value = value.replace("/", "-")
    value = re.sub(r"[^A-Za-z0-9_.-]+", "-", value)
    value = re.sub(r"-+", "-", value).strip("-._")
    return value or fallback


def decision_metadata(elem: ET.Element) -> Dict[str, str]:
    bib = elem.find(BIB_TAG) or ET.Element(BIB_TAG)
    case_node = bib.find("ep-case-num")
    case_code = case_node.attrib.get("code", "") if case_node is not None else ""
    appeal_number = find_text(bib, "./ep-case-num/ep-appeal-num")
    appeal_year = find_text(bib, "./ep-case-num/ep-year")
    case_number, case_number_safe = normalise_case_number(case_code, appeal_number, appeal_year)
    date = find_text(bib, "./ep-date-of-decision/date")
    year = date[:4] if len(date) >= 4 else "unknown_year"
    division = find_text(bib, "./ep-board-of-appeal-code") or "UNKNOWN"
    return {
        "date": date,
        "year": year,
        "division": division,
        "case_number": case_number,
        "case_number_safe": case_number_safe,
        "case_code": case_code,
        "appeal_number": appeal_number,
        "appeal_year": appeal_year,
        "ecli": find_text(bib, "./ep-ecli"),
        "language": elem.attrib.get("lang", ""),
        "procedure_language": elem.attrib.get("procedure-lang", ""),
        "appeal_type": elem.attrib.get("appeal-type", ""),
        "reference": bib.attrib.get("reference", ""),
        "volume": bib.attrib.get("volume", ""),
        "headword": text_content(elem.find("ep-headword")),
        "keywords": text_content(elem.find("ep-keywords")),
        "legal_provisions": text_content(elem.find("ep-legal-refs")),
        "has_headnote": "yes" if elem.find("ep-headnote") is not None else "no",
    }


def unique_key(meta: Dict[str, str], language_mode: str) -> str:
    ecli = (meta.get("ecli") or "").strip()
    lang = (meta.get("language") or "").strip().lower()
    if not ecli:
        ecli = f"{meta.get('date','')}|{meta.get('case_number_safe','')}|{meta.get('reference','')}"
    return f"{ecli}|{lang}" if language_mode == "all" else ecli


def keep_for_language_mode(meta: Dict[str, str], language_mode: str, seen_ecli_this_run: Set[str]) -> bool:
    lang = (meta.get("language") or "").lower()
    proc = (meta.get("procedure_language") or "").lower()
    ecli = meta.get("ecli") or unique_key(meta, "first-per-ecli")
    if language_mode == "all":
        return True
    if language_mode == "en":
        return lang == "en"
    if language_mode == "procedure":
        return bool(lang and proc and lang == proc)
    if language_mode == "first-per-ecli":
        if ecli in seen_ecli_this_run:
            return False
        seen_ecli_this_run.add(ecli)
        return True
    raise ValueError(f"Unsupported language mode: {language_mode}")


def decision_text(elem: ET.Element, meta: Dict[str, str], source_name: str) -> str:
    header = [
        "=" * 80,
        "EPO BOARD OF APPEAL DECISION",
        "=" * 80,
        f"ECLI: {meta.get('ecli','')}",
        f"Case number: {meta.get('case_number','')}",
        f"Decision date: {meta.get('date','')}",
        f"Board/division: {meta.get('division','')}",
        f"Language: {meta.get('language','')}",
        f"Procedure language: {meta.get('procedure_language','')}",
        f"Headword/title: {meta.get('headword','')}",
        f"Keywords: {meta.get('keywords','')}",
        f"Legal provisions: {meta.get('legal_provisions','')}",
        f"Source file: {source_name}",
        "",
        "=" * 80,
        "FULL TEXT",
        "=" * 80,
    ]
    body_sections: List[str] = []
    for child in list(elem):
        tag = strip_ns(child.tag)
        if tag == BIB_TAG:
            continue
        txt = paragraph_text(child)
        if txt:
            title = SECTION_TITLES.get(tag, tag.upper())
            body_sections.append(f"\n\n{title}\n{'-' * len(title)}\n{txt}")
    return "\n".join(header) + "".join(body_sections) + "\n"


def output_path(base_dir: Path, meta: Dict[str, str], language_mode: str, existing_paths: Set[str]) -> Path:
    year = safe_filename_part(meta.get("year", "unknown_year"), "unknown_year")
    division = safe_filename_part(meta.get("division", "UNKNOWN"), "UNKNOWN")
    date = safe_filename_part(meta.get("date", "00000000"), "00000000")
    case_safe = safe_filename_part(meta.get("case_number_safe", "case"), "case")
    lang = safe_filename_part(meta.get("language", "und"), "und")
    suffix = "" if language_mode in {"procedure", "en", "first-per-ecli"} else f"_{lang}"
    folder = base_dir / year / division
    folder.mkdir(parents=True, exist_ok=True)
    stem = f"{date}_{case_safe}{suffix}"
    candidate = folder / f"{stem}.txt"
    if candidate.relative_to(base_dir).as_posix().lower() not in existing_paths and not candidate.exists():
        return candidate
    n = 2
    while True:
        candidate = folder / f"{stem}_{n}.txt"
        if candidate.relative_to(base_dir).as_posix().lower() not in existing_paths and not candidate.exists():
            return candidate
        n += 1


def open_xml_stream(input_path: Path):
    if zipfile.is_zipfile(input_path):
        zf = zipfile.ZipFile(input_path)
        xml_names = [n for n in zf.namelist() if n.lower().endswith(".xml")]
        if not xml_names:
            zf.close()
            raise ValueError("ZIP file contains no .xml file")
        return zf, zf.open(xml_names[0], "r"), xml_names[0]
    return None, open(input_path, "rb"), input_path.name


def read_existing_metadata(output_dir: Path) -> Tuple[List[Dict[str, str]], Dict[str, Dict[str, str]], Set[str]]:
    csv_path = output_dir / "metadata_index.csv"
    xlsx_path = output_dir / "metadata_index.xlsx"
    rows: List[Dict[str, str]] = []
    if csv_path.exists():
        with csv_path.open("r", newline="", encoding="utf-8") as f:
            rows = [dict(row) for row in csv.DictReader(f)]
    elif xlsx_path.exists():
        try:
            from openpyxl import load_workbook
            wb = load_workbook(xlsx_path, read_only=True, data_only=True)
            ws = wb.active
            header = [str(cell.value or "") for cell in next(ws.iter_rows(min_row=1, max_row=1))]
            for row_cells in ws.iter_rows(min_row=2):
                values = [cell.value if cell.value is not None else "" for cell in row_cells]
                rows.append({header[i]: str(values[i]) if i < len(values) else "" for i in range(len(header))})
            wb.close()
        except Exception:
            rows = []
    by_key: Dict[str, Dict[str, str]] = {}
    paths: Set[str] = set()
    for row in rows:
        key = row.get("unique_key") or ""
        if key:
            by_key[key] = row
        p = (row.get("file_path") or "").strip().lower()
        if p:
            paths.add(p)
    return rows, by_key, paths


def write_metadata_csv(rows: List[Dict[str, str]], out_path: Path) -> None:
    with out_path.open("w", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=METADATA_COLUMNS, extrasaction="ignore")
        writer.writeheader()
        for row in rows:
            writer.writerow({col: row.get(col, "") for col in METADATA_COLUMNS})


def write_metadata_xlsx(rows: List[Dict[str, str]], out_path: Path) -> bool:
    try:
        from openpyxl import Workbook
        from openpyxl.styles import Alignment, Font, PatternFill
        from openpyxl.utils import get_column_letter
    except Exception:
        return False
    wb = Workbook(write_only=False)
    ws = wb.active
    ws.title = "metadata_index"
    ws.append(METADATA_COLUMNS)
    for row in rows:
        ws.append([row.get(col, "") for col in METADATA_COLUMNS])
    fill = PatternFill("solid", fgColor="D9EAF7")
    for cell in ws[1]:
        cell.font = Font(bold=True)
        cell.fill = fill
        cell.alignment = Alignment(wrap_text=True, vertical="top")
    width_caps = {"file_path": 70, "file_name": 35, "headword": 60, "keywords": 60, "legal_provisions": 60}
    for idx, col in enumerate(METADATA_COLUMNS, start=1):
        ws.column_dimensions[get_column_letter(idx)].width = width_caps.get(col, min(max(len(col) + 2, 12), 28))
    ws.freeze_panes = "A2"
    ws.auto_filter.ref = ws.dimensions
    wb.save(out_path)
    return True


def append_log(output_dir: Path, rows: List[Dict[str, str]]) -> None:
    log_path = output_dir / "import_log.csv"
    exists = log_path.exists()
    fields = ["imported_at", "status", "unique_key", "ecli", "language", "case_number", "date", "file_path", "source_file"]
    with log_path.open("a", newline="", encoding="utf-8") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        if not exists:
            writer.writeheader()
        for row in rows:
            writer.writerow({k: row.get(k, "") for k in fields})


def export_decisions(opts: ExportOptions, progress: Optional[ProgressCallback] = None) -> ExportStats:
    stats = ExportStats()
    opts.output_dir.mkdir(parents=True, exist_ok=True)
    existing_rows, existing_by_key, existing_paths = ([], {}, set()) if opts.rebuild else read_existing_metadata(opts.output_dir)
    if progress:
        progress(f"Existing metadata rows: {len(existing_rows):,}", stats)

    new_or_changed_rows: List[Dict[str, str]] = []
    all_rows_by_key: Dict[str, Dict[str, str]] = {row.get("unique_key", ""): row for row in existing_rows if row.get("unique_key")}
    seen_ecli_this_run: Set[str] = set()
    imported_at = datetime.now().isoformat(timespec="seconds")

    zip_handle, stream, source_name = open_xml_stream(opts.input_path)
    last_report = time.time()
    try:
        for event, elem in ET.iterparse(stream, events=("end",)):
            if strip_ns(elem.tag) != DECISION_TAG:
                continue
            stats.parsed += 1
            try:
                meta = decision_metadata(elem)
                if not keep_for_language_mode(meta, opts.language_mode, seen_ecli_this_run):
                    stats.skipped_language += 1
                    elem.clear()
                    continue
                meta["unique_key"] = unique_key(meta, opts.language_mode)
                text = decision_text(elem, meta, source_name)
                digest = hashlib.sha256(text.encode("utf-8")).hexdigest()
                meta.update({
                    "text_characters": str(len(text)),
                    "text_sha256": digest,
                    "source_file": source_name,
                    "imported_at": imported_at,
                })
                existing = existing_by_key.get(meta["unique_key"])
                if existing and existing.get("text_sha256") == digest:
                    stats.skipped_existing += 1
                    elem.clear()
                    continue
                if existing and opts.update_changed:
                    old_path = opts.output_dir / (existing.get("file_path") or "")
                    if old_path.exists():
                        old_path.write_text(text, encoding="utf-8")
                        out_file = old_path
                    else:
                        out_file = output_path(opts.output_dir, meta, opts.language_mode, existing_paths)
                        out_file.write_text(text, encoding="utf-8")
                    rel_path = out_file.relative_to(opts.output_dir).as_posix()
                    meta.update({"file_path": rel_path, "file_name": out_file.name, "status": "updated"})
                    all_rows_by_key[meta["unique_key"]] = {**existing, **meta}
                    new_or_changed_rows.append(meta)
                    stats.updated_changed += 1
                elif existing:
                    stats.skipped_existing += 1
                else:
                    out_file = output_path(opts.output_dir, meta, opts.language_mode, existing_paths)
                    out_file.write_text(text, encoding="utf-8")
                    rel_path = out_file.relative_to(opts.output_dir).as_posix()
                    meta.update({"file_path": rel_path, "file_name": out_file.name, "status": "new"})
                    all_rows_by_key[meta["unique_key"]] = meta
                    existing_by_key[meta["unique_key"]] = meta
                    existing_paths.add(rel_path.lower())
                    new_or_changed_rows.append(meta)
                    stats.written_new += 1
                if opts.limit is not None and (stats.written_new + stats.updated_changed) >= opts.limit:
                    elem.clear()
                    break
            except Exception as exc:
                stats.errors += 1
                if progress:
                    progress(f"Error on record {stats.parsed}: {exc}", stats)
            finally:
                elem.clear()
            now = time.time()
            if progress and now - last_report > 1.0:
                progress(f"Parsed {stats.parsed:,}; new {stats.written_new:,}; updated {stats.updated_changed:,}; skipped {stats.skipped_existing:,}", stats)
                last_report = now
    finally:
        stream.close()
        if zip_handle is not None:
            zip_handle.close()

    final_rows = list(all_rows_by_key.values())
    final_rows.sort(key=lambda r: (r.get("date", ""), r.get("division", ""), r.get("case_number_safe", ""), r.get("language", "")))
    write_metadata_csv(final_rows, opts.output_dir / "metadata_index.csv")
    write_metadata_xlsx(final_rows, opts.output_dir / "metadata_index.xlsx")
    if new_or_changed_rows:
        append_log(opts.output_dir, new_or_changed_rows)
    if progress:
        progress("Finished.", stats)
    return stats
