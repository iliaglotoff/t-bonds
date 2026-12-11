from __future__ import annotations

import csv
import io
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from uuid import uuid4

from pydantic import BaseModel, Field, field_validator, model_validator


Cell = str | int | float | bool | None
MARKDOWN_LINK_RE = re.compile(r"^\[([^\]]+)\]\((https?://[^\s)]+)\)$")


class TablePayload(BaseModel):
    title: str = Field(min_length=1, max_length=160)
    columns: list[str] = Field(min_length=1, max_length=20)
    rows: list[list[Cell]] = Field(min_length=1, max_length=200)
    notes: str | None = Field(default=None, max_length=2000)
    # Идентификаторы «ТИКЕР_КЛАСС» по строкам — для логотипов в приложении; в CSV не попадают.
    instrument_ids: list[str | None] | None = None

    @field_validator("columns")
    @classmethod
    def validate_columns(cls, columns: list[str]) -> list[str]:
        normalized = [column.strip() for column in columns]
        if any(not column or len(column) > 80 for column in normalized):
            raise ValueError("Название столбца должно содержать от 1 до 80 символов")
        if len(set(normalized)) != len(normalized):
            raise ValueError("Названия столбцов должны быть уникальными")
        return normalized

    @model_validator(mode="after")
    def validate_row_width(self) -> "TablePayload":
        width = len(self.columns)
        if any(len(row) != width for row in self.rows):
            raise ValueError("В каждой строке должно быть столько же ячеек, сколько столбцов")
        return self


class TableArtifact(TablePayload):
    artifact_id: str
    csv_path: Path
    markdown_path: Path
    created_at: datetime


def _safe_csv_cell(value: Cell) -> Cell:
    if not isinstance(value, str):
        return value
    # Spreadsheet applications may execute a cell beginning with these characters.
    if value.lstrip().startswith(("=", "+", "-", "@")):
        return "'" + value
    return value


def _markdown_cell(value: Cell) -> str:
    if value is None:
        return ""
    return str(value).replace("\\", "\\\\").replace("|", "\\|").replace("\n", "<br>")


def dataframe_view(
    table: TablePayload,
) -> tuple[list[dict[str, Cell]], dict[str, str]]:
    """Convert Markdown/URL cells into values suitable for Streamlit LinkColumn."""

    records = [dict(zip(table.columns, row, strict=True)) for row in table.rows]
    link_labels: dict[str, str] = {}
    for column in table.columns:
        labels: list[str] = []
        found_link = False
        for record in records:
            value = record[column]
            if not isinstance(value, str):
                continue
            match = MARKDOWN_LINK_RE.fullmatch(value.strip())
            if match:
                label, url = match.groups()
                record[column] = url
                labels.append(label)
                found_link = True
            elif value.startswith(("https://", "http://")):
                found_link = True
        if found_link:
            unique_labels = list(dict.fromkeys(labels))
            link_labels[column] = (
                unique_labels[0] if len(unique_labels) == 1 else "Открыть"
            )
    return records, link_labels


class TableArtifactStore:
    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self.manifest_path = directory / "latest.json"

    def publish(self, payload: dict[str, Any]) -> TableArtifact:
        table = TablePayload.model_validate(payload)
        artifact_id = str(uuid4())
        slug = re.sub(r"[^a-zA-Z0-9а-яА-ЯёЁ]+", "-", table.title).strip("-")[:50] or "table"
        csv_path = self.directory / f"{slug}-{artifact_id[:8]}.csv"
        markdown_path = self.directory / f"{slug}-{artifact_id[:8]}.md"
        self.directory.mkdir(parents=True, exist_ok=True)

        csv_stream = io.StringIO(newline="")
        writer = csv.writer(csv_stream)
        writer.writerow(table.columns)
        writer.writerows([[_safe_csv_cell(cell) for cell in row] for row in table.rows])
        csv_path.write_text(csv_stream.getvalue(), encoding="utf-8-sig")

        header = "| " + " | ".join(_markdown_cell(column) for column in table.columns) + " |"
        separator = "| " + " | ".join("---" for _ in table.columns) + " |"
        body = ["| " + " | ".join(_markdown_cell(cell) for cell in row) + " |" for row in table.rows]
        markdown = "\n".join([f"# {table.title}", "", header, separator, *body])
        if table.notes:
            markdown += f"\n\n{table.notes.strip()}\n"
        markdown_path.write_text(markdown + "\n", encoding="utf-8")

        artifact = TableArtifact(
            **table.model_dump(),
            artifact_id=artifact_id,
            csv_path=csv_path,
            markdown_path=markdown_path,
            created_at=datetime.now(timezone.utc),
        )
        manifest = artifact.model_dump_json(indent=2)
        (self.directory / f"{artifact_id}.json").write_text(manifest, encoding="utf-8")
        self.manifest_path.write_text(manifest, encoding="utf-8")
        return artifact

    def latest(self) -> TableArtifact | None:
        return self._read(self.manifest_path)

    def get(self, artifact_id: str) -> TableArtifact | None:
        if not re.fullmatch(r"[a-f0-9-]{36}", artifact_id):
            return None
        archive = self.directory / f"{artifact_id}.json"
        if archive.exists():
            return self._read(archive)
        latest = self.latest()
        return latest if latest and latest.artifact_id == artifact_id else None

    @staticmethod
    def _read(path: Path) -> TableArtifact | None:
        if not path.exists():
            return None
        artifact = TableArtifact.model_validate_json(path.read_text("utf-8"))
        if not artifact.csv_path.exists() or not artifact.markdown_path.exists():
            return None
        return artifact
