from __future__ import annotations

import csv
import hashlib
import io
import json
import re
from zipfile import BadZipFile, ZipFile
from xml.etree.ElementTree import ParseError
from dataclasses import dataclass, field, replace
from io import BytesIO
from pathlib import Path
from urllib.parse import quote

from pypdf import PdfReader

from .rag import RAGIndex


MAX_DOCUMENT_BYTES = 20 * 1024 * 1024
MAX_DOCUMENT_CHARS = 2_000_000
MAX_PDF_PAGES = 400
MAX_TABLE_ROWS = 20_000
MAX_TABLE_COLUMNS = 100
MAX_TABLE_CELL_CHARS = 10_000
SAFE_FILENAME_RE = re.compile(r"[^0-9A-Za-zА-Яа-яЁё._ -]+")
DOCUMENT_ID_RE = re.compile(r"^[0-9a-f]{24}$")


@dataclass(frozen=True)
class ParsedDocument:
    document_id: str
    filename: str
    title: str
    mime_type: str
    sections: list[dict[str, str | int]]
    characters: int
    pages: int
    columns: list[str] = field(default_factory=list)
    rows: int = 0


@dataclass(frozen=True)
class ParsedTable:
    columns: list[str]
    rows: list[list[str]]
    delimiter: str


def _safe_filename(filename: str) -> str:
    cleaned = SAFE_FILENAME_RE.sub("_", Path(filename).name).strip(" .")
    return cleaned[:160] or "document"


def _decode_text(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-8", "cp1251"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    raise ValueError("Не удалось определить кодировку текстового файла")


def _unique_columns(raw_columns: list[str], width: int) -> list[str]:
    columns: list[str] = []
    counts: dict[str, int] = {}
    for index in range(width):
        base = raw_columns[index].strip() if index < len(raw_columns) else ""
        base = base or f"column_{index + 1}"
        count = counts.get(base, 0) + 1
        counts[base] = count
        columns.append(base if count == 1 else f"{base}_{count}")
    return columns


def parse_delimited_table(filename: str, data: bytes) -> ParsedTable:
    text = _decode_text(data)
    if not text.strip():
        raise ValueError("CSV-файл пуст")
    default_delimiter = "\t" if Path(filename).suffix.lower() == ".tsv" else ","
    try:
        dialect = csv.Sniffer().sniff(text[:16_384], delimiters=",;\t|")
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = default_delimiter

    reader = csv.reader(io.StringIO(text, newline=""), delimiter=delimiter)
    try:
        header = next(reader)
    except StopIteration as exc:
        raise ValueError("CSV-файл пуст") from exc

    raw_rows: list[list[str]] = []
    max_width = len(header)
    for row_number, row in enumerate(reader, start=2):
        if not any(cell.strip() for cell in row):
            continue
        if len(raw_rows) >= MAX_TABLE_ROWS:
            raise ValueError(f"CSV содержит больше {MAX_TABLE_ROWS} строк")
        if any(len(cell) > MAX_TABLE_CELL_CHARS for cell in row):
            raise ValueError(f"Слишком длинное значение в строке {row_number}")
        max_width = max(max_width, len(row))
        raw_rows.append([cell.strip() for cell in row])

    if max_width == 0:
        raise ValueError("В CSV нет колонок")
    if max_width > MAX_TABLE_COLUMNS:
        raise ValueError(f"CSV содержит больше {MAX_TABLE_COLUMNS} колонок")
    columns = _unique_columns(header, max_width)
    rows = [row + [""] * (max_width - len(row)) for row in raw_rows]
    return ParsedTable(columns=columns, rows=rows, delimiter=delimiter)


def parse_workbook(data: bytes) -> ParsedTable:
    from defusedxml.common import DefusedXmlException
    from openpyxl import load_workbook
    from openpyxl.utils.exceptions import InvalidFileException
    from datetime import date, time

    # Limit decompressed input and the eventual rectangular table independently.
    try:
        with ZipFile(BytesIO(data)) as archive:
            members = archive.infolist()
            if len(members) > 4000 or sum(m.file_size for m in members) > 64 * 1024 * 1024:
                raise ValueError("Книга Excel превышает лимит распакованных данных")
        book = load_workbook(BytesIO(data), read_only=True, data_only=True, keep_links=False)
    except (BadZipFile, KeyError, OSError, ParseError, DefusedXmlException, InvalidFileException) as exc:
        raise ValueError("Не удалось открыть книгу XLSX") from exc
    columns = []
    records = []
    text_size = 0
    try:
        sheets = [sheet for sheet in book.worksheets if sheet.sheet_state == "visible"]
        for sheet in sheets:
            sheet.reset_dimensions()
            header = None
            for values in sheet.values:
                if len(values) > MAX_TABLE_COLUMNS:
                    raise ValueError("В листе Excel слишком много колонок")
                row = [v.isoformat() if isinstance(v, (date, time)) else "" if v is None else str(v).strip() for v in values]
                if not any(row):
                    continue
                text_size += sum(map(len, row))
                if text_size > MAX_DOCUMENT_CHARS or any(len(cell) > MAX_TABLE_CELL_CHARS for cell in row):
                    raise ValueError("Содержимое Excel превышает лимит текста")
                if header is None:
                    header = row
                    for column in _unique_columns(header, len(header)):
                        if column not in columns:
                            columns.append(column)
                    if len(columns) > MAX_TABLE_COLUMNS:
                        raise ValueError(f"В таблице больше {MAX_TABLE_COLUMNS} столбцов")
                    continue
                names = _unique_columns(header, max(len(row), len(header)))
                for column in names:
                    if column not in columns:
                        columns.append(column)
                records.append((sheet.title, dict(zip(names, row))))
                if (len(records) > MAX_TABLE_ROWS or len(columns) > MAX_TABLE_COLUMNS or
                        len(records) * len(columns) > 500_000):
                    raise ValueError("Таблица Excel превышает лимит строк или колонок")
    except (KeyError, OSError, ParseError, DefusedXmlException, BadZipFile) as exc:
        raise ValueError("Не удалось прочитать лист Excel") from exc
    finally:
        book.close()
    if not columns:
        raise ValueError("В видимых листах Excel нет данных")
    rows = [[record.get(column, "") for column in columns] for _, record in records]
    if len(sheets) > 1:
        sheet_column = "Лист"
        while sheet_column in columns:
            sheet_column += " (Excel)"
        columns.insert(0, sheet_column)
        for row, (sheet_name, _) in zip(rows, records):
            row.insert(0, sheet_name)
    return ParsedTable(columns, rows, "xlsx")


def _read_table(filename: str, data: bytes) -> ParsedTable:
    return parse_workbook(data) if Path(filename).suffix.lower() == ".xlsx" else parse_delimited_table(filename, data)


def _table_sections(filename: str, table: ParsedTable) -> list[dict[str, str | int]]:
    sections: list[dict[str, str | int]] = []
    for start in range(0, len(table.rows), 50):
        group = table.rows[start : start + 50]
        lines = [
            f"Таблица: {filename}",
            "Колонки: " + ", ".join(table.columns),
        ]
        for row_number, row in enumerate(group, start=start + 1):
            values = " | ".join(
                f"{column}={value}" for column, value in zip(table.columns, row, strict=True)
            )
            lines.append(f"Строка {row_number}: {values}")
        sections.append(
            {
                "text": "\n".join(lines),
                "row_start": start + 1,
                "row_end": start + len(group),
            }
        )
    if not sections:
        sections.append(
            {
                "text": f"Таблица: {filename}\nКолонки: " + ", ".join(table.columns),
                "row_start": 0,
                "row_end": 0,
            }
        )
    return sections


def parse_document(filename: str, data: bytes, mime_type: str | None = None) -> ParsedDocument:
    if not data:
        raise ValueError("Файл пуст")
    if len(data) > MAX_DOCUMENT_BYTES:
        raise ValueError("Файл больше 20 МБ")

    safe_name = _safe_filename(filename)
    suffix = Path(safe_name).suffix.lower()
    digest = hashlib.sha256(data).hexdigest()
    document_id = digest[:24]
    is_pdf = suffix == ".pdf" or data.startswith(b"%PDF-") or mime_type == "application/pdf"

    if is_pdf:
        reader = PdfReader(BytesIO(data), strict=False)
        if reader.is_encrypted and reader.decrypt("") == 0:
            raise ValueError("PDF защищён паролем")
        if len(reader.pages) > MAX_PDF_PAGES:
            raise ValueError(f"PDF содержит больше {MAX_PDF_PAGES} страниц")
        sections: list[dict[str, str | int]] = []
        total_chars = 0
        for page_number, page in enumerate(reader.pages, start=1):
            text = (page.extract_text() or "").strip()
            if not text:
                continue
            total_chars += len(text)
            if total_chars > MAX_DOCUMENT_CHARS:
                raise ValueError("Извлечённый текст превышает лимит 2 000 000 символов")
            sections.append({"text": text, "page": page_number})
        if not sections:
            raise ValueError(
                "В PDF нет извлекаемого текста. Для сканированного документа требуется OCR."
            )
        metadata_title = str((reader.metadata or {}).get("/Title") or "").strip()
        return ParsedDocument(
            document_id=document_id,
            filename=safe_name,
            title=metadata_title or Path(safe_name).stem,
            mime_type="application/pdf",
            sections=sections,
            characters=total_chars,
            pages=len(reader.pages),
        )

    if suffix in {".csv", ".tsv", ".xlsx"}:
        table = _read_table(safe_name, data)
        sections = _table_sections(safe_name, table)
        return ParsedDocument(
            document_id=document_id,
            filename=safe_name,
            title=Path(safe_name).stem,
            mime_type={".xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
                       ".tsv": "text/tab-separated-values", ".csv": "text/csv"}[suffix],
            sections=sections,
            characters=sum(len(str(part["text"])) for part in sections) if suffix == ".xlsx" else len(_decode_text(data)),
            pages=0,
            columns=table.columns,
            rows=len(table.rows),
        )

    if suffix not in {".txt", ".md", ".csv", ".tsv"} and not (mime_type or "").startswith(
        "text/"
    ):
        raise ValueError("Поддерживаются PDF, XLSX, TXT, Markdown, CSV и TSV")
    text = _decode_text(data).strip()
    if not text:
        raise ValueError("В текстовом файле нет содержимого")
    if len(text) > MAX_DOCUMENT_CHARS:
        raise ValueError("Текст превышает лимит 2 000 000 символов")
    return ParsedDocument(
        document_id=document_id,
        filename=safe_name,
        title=Path(safe_name).stem,
        mime_type=mime_type or "text/plain",
        sections=[{"text": text}],
        characters=len(text),
        pages=0,
    )


class DocumentStore:
    def __init__(self, directory: Path, index: RAGIndex) -> None:
        self.directory = directory
        self.directory.mkdir(parents=True, exist_ok=True)
        self.index = index

    def ingest(
        self, filename: str, data: bytes, mime_type: str | None = None, *, namespace: str | None = None,
    ) -> dict:
        parsed = parse_document(filename, data, mime_type)
        return self.save(parsed, data, namespace=namespace)

    def save(self, parsed: ParsedDocument, data: bytes, *, namespace: str | None = None) -> dict:
        if namespace is not None:
            scoped_id = hashlib.sha256(f"{namespace}/{parsed.document_id}".encode()).hexdigest()[:24]
            parsed = replace(parsed, document_id=scoped_id)
        suffix = Path(parsed.filename).suffix.lower() or ".bin"
        original_path = self.directory / f"{parsed.document_id}{suffix}"
        original_path.write_bytes(data)
        document_url = f"document://{parsed.document_id}/{quote(parsed.filename)}"
        sections = [
            {
                **section,
                "document_id": parsed.document_id,
                "filename": parsed.filename,
                "mime_type": parsed.mime_type,
                "columns": parsed.columns,
                "rows": parsed.rows,
            }
            for section in parsed.sections
        ]
        indexed = self.index.index_sections(
            url=document_url,
            title=parsed.title,
            sections=sections,
            agency="Загруженный документ",
        )
        metadata = {
            "document_id": parsed.document_id,
            "filename": parsed.filename,
            "title": parsed.title,
            "mime_type": parsed.mime_type,
            "characters": parsed.characters,
            "pages": parsed.pages,
            "columns": parsed.columns,
            "rows": parsed.rows,
            "chunks": indexed.chunks,
            "indexed_at": indexed.indexed_at,
            "url": document_url,
            "sha256": hashlib.sha256(data).hexdigest(),
        }
        (self.directory / f"{parsed.document_id}.json").write_text(
            json.dumps(metadata, ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        return metadata


def read_tabular_document(
    directory: Path,
    document_id: str,
    *,
    offset: int = 0,
    limit: int = 50,
) -> dict:
    if not DOCUMENT_ID_RE.fullmatch(document_id):
        raise ValueError("Некорректный идентификатор документа")
    metadata_path = directory / f"{document_id}.json"
    if not metadata_path.exists():
        raise ValueError("Документ не найден")
    metadata = json.loads(metadata_path.read_text(encoding="utf-8"))
    filename = str(metadata.get("filename") or "")
    suffix = Path(filename).suffix.lower()
    if suffix not in {".csv", ".tsv", ".xlsx"}:
        raise ValueError("Документ не является таблицей CSV, TSV или XLSX")
    source_path = directory / f"{document_id}{suffix}"
    if not source_path.exists():
        raise ValueError("Исходный файл таблицы не найден")
    table = _read_table(filename, source_path.read_bytes())
    safe_offset = max(0, offset)
    safe_limit = max(1, min(limit, 200))
    visible_rows = table.rows[safe_offset : safe_offset + safe_limit]
    return {
        "document_id": document_id,
        "filename": filename,
        "columns": table.columns,
        "rows": visible_rows,
        "total_rows": len(table.rows),
        "offset": safe_offset,
        "returned_rows": len(visible_rows),
        "next_offset": (
            safe_offset + len(visible_rows)
            if safe_offset + len(visible_rows) < len(table.rows)
            else None
        ),
        "delimiter": "tab" if table.delimiter == "\t" else table.delimiter,
    }
