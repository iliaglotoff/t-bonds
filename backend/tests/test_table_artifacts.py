import csv
import io
from pathlib import Path

import pytest
from pydantic import ValidationError

from bond_agent.table_artifacts import TableArtifactStore, dataframe_view


def test_publishes_csv_and_markdown(tmp_path: Path) -> None:
    store = TableArtifactStore(tmp_path / "tables")
    artifact = store.publish(
        {
            "title": "Сравнение ОФЗ",
            "columns": ["Бумага", "Погашение", "Купон"],
            "rows": [["ОФЗ 26241", "2032-11-17", "фиксированный"]],
            "notes": "НКД не является доходностью.",
        }
    )

    assert artifact.csv_path.exists()
    assert artifact.markdown_path.exists()
    csv_bytes = artifact.csv_path.read_bytes()
    assert csv_bytes.startswith(b"\xef\xbb\xbf")
    assert list(csv.reader(io.StringIO(csv_bytes.decode("utf-8-sig")))) == [
        ["Бумага", "Погашение", "Купон"],
        ["ОФЗ 26241", "2032-11-17", "фиксированный"],
    ]
    assert store.latest() == artifact
    assert "| ОФЗ 26241 | 2032-11-17 | фиксированный |" in artifact.markdown_path.read_text("utf-8")


def test_neutralizes_csv_formula_injection(tmp_path: Path) -> None:
    artifact = TableArtifactStore(tmp_path).publish(
        {"title": "Безопасная таблица", "columns": ["Значение"], "rows": [["=1+1"]]}
    )
    csv_text = artifact.csv_path.read_text("utf-8-sig")
    assert "'=1+1" in csv_text


def test_rejects_rows_with_wrong_width(tmp_path: Path) -> None:
    with pytest.raises(ValidationError):
        TableArtifactStore(tmp_path).publish(
            {"title": "Ошибка", "columns": ["A", "B"], "rows": [[1]]}
        )


def test_dataframe_view_converts_markdown_links_to_link_columns(tmp_path: Path) -> None:
    artifact = TableArtifactStore(tmp_path).publish(
        {
            "title": "Рейтинги",
            "columns": ["Бумага", "Источник"],
            "rows": [
                ["ОФЗ", "[релиз](https://example.org/rating/1)"],
                ["Корпоративная", "[релиз](https://example.org/rating/2)"],
            ],
        }
    )

    records, link_labels = dataframe_view(artifact)

    assert records[0]["Источник"] == "https://example.org/rating/1"
    assert records[1]["Источник"] == "https://example.org/rating/2"
    assert link_labels == {"Источник": "релиз"}
