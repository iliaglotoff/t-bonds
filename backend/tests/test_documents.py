from io import BytesIO
import json

import pytest
from pypdf import PdfWriter

from bond_agent.documents import (
    MAX_DOCUMENT_BYTES,
    parse_document,
    read_tabular_document,
)


def test_parses_utf8_text_document() -> None:
    parsed = parse_document(
        "условия выпуска.md",
        "Ковенант ограничивает новый долг эмитента.".encode(),
        "text/markdown",
    )

    assert parsed.document_id
    assert parsed.title == "условия выпуска"
    assert parsed.sections[0]["text"].startswith("Ковенант")
    assert parsed.pages == 0


def test_parses_cp1251_text_document() -> None:
    parsed = parse_document("отчёт.txt", "Рейтинг стабильный".encode("cp1251"), "text/plain")

    assert parsed.sections[0]["text"] == "Рейтинг стабильный"


def test_rejects_scanned_or_empty_pdf() -> None:
    writer = PdfWriter()
    writer.add_blank_page(width=100, height=100)
    buffer = BytesIO()
    writer.write(buffer)

    with pytest.raises(ValueError, match="OCR"):
        parse_document("scan.pdf", buffer.getvalue(), "application/pdf")


def test_rejects_oversized_document() -> None:
    with pytest.raises(ValueError, match="20 МБ"):
        parse_document("huge.txt", b"x" * (MAX_DOCUMENT_BYTES + 1), "text/plain")


def test_parses_semicolon_csv_as_structured_rows() -> None:
    parsed = parse_document(
        "облигации.csv",
        "ISIN;Название;Цена\nRU000A10TEST;Выпуск 1;99.5\n".encode("cp1251"),
        "text/csv",
    )

    assert parsed.columns == ["ISIN", "Название", "Цена"]
    assert parsed.rows == 1
    assert "ISIN=RU000A10TEST" in parsed.sections[0]["text"]


def test_reads_csv_document_in_bounded_pages(tmp_path) -> None:
    parsed = parse_document(
        "bonds.csv",
        b"isin,name\nRU1,First\nRU2,Second\nRU3,Third\n",
        "text/csv",
    )
    (tmp_path / f"{parsed.document_id}.csv").write_bytes(
        b"isin,name\nRU1,First\nRU2,Second\nRU3,Third\n"
    )
    (tmp_path / f"{parsed.document_id}.json").write_text(
        json.dumps({"filename": parsed.filename}),
        encoding="utf-8",
    )

    result = read_tabular_document(tmp_path, parsed.document_id, offset=1, limit=1)

    assert result["columns"] == ["isin", "name"]
    assert result["rows"] == [["RU2", "Second"]]
    assert result["total_rows"] == 3
    assert result["next_offset"] == 2


def test_xlsx_preserves_multiple_sheets_identifiers_and_paginated_rows(tmp_path):
    import json
    from io import BytesIO
    from openpyxl import Workbook
    from bond_agent.documents import parse_document, read_tabular_document
    book = Workbook()
    sheet = book.active
    sheet.title = "ОФЗ"
    sheet.append(["Код", "Выплата"])
    sheet.append(["001", 250])
    second = book.create_sheet("Компании")
    second.append(["Код", "Выплата"])
    second.append(["002", 175])
    buffer = BytesIO()
    book.save(buffer)
    contents = buffer.getvalue()
    doc = parse_document("Купоны.xlsx", contents)
    assert doc.columns == ["Лист", "Код", "Выплата"] and doc.rows == 2
    (tmp_path / (doc.document_id + ".xlsx")).write_bytes(contents)
    (tmp_path / (doc.document_id + ".json")).write_text(json.dumps({"filename": doc.filename}))
    part = read_tabular_document(tmp_path, doc.document_id, offset=1, limit=1)
    assert part["total_rows"] == 2 and part["rows"] == [["Компании", "002", "175"]]


def test_xlsx_reports_invalid_upload_as_an_input_error():
    from bond_agent.documents import parse_document
    with pytest.raises(ValueError, match="XLSX"):
        parse_document("book.xlsx", b"invalid")
