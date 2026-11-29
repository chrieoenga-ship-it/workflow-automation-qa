"""Stage 1: input ingestion.

Reads orders from CSV or JSON and returns one RawRecord per input row.
File-level problems (missing file, malformed JSON, missing CSV columns) raise
IngestionError and stop the run. Row-level problems (a ragged CSV row, a JSON
element that isn't an object) are attached to the record so later stages reject
only that row.
"""

from __future__ import annotations

import csv
import hashlib
import io
import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

ORDER_FIELDS: tuple[str, ...] = (
    "order_id",
    "customer_name",
    "customer_email",
    "product_sku",
    "quantity",
    "unit_price",
    "currency",
    "order_date",
    "country",
)

MAX_FILE_BYTES = 20 * 1024 * 1024  # refuse unexpectedly large inputs


class IngestionError(Exception):
    """The whole input file is unusable."""

    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code
        self.message = message


@dataclass
class RawRecord:
    row_number: int  # 1-based data row (CSV header not counted; JSON array index + 1)
    data: dict[str, Any]
    row_error: tuple[str, str] | None = None  # (code, message) for a malformed row
    extra_fields: list[str] = field(default_factory=list)


@dataclass
class IngestionResult:
    path: Path
    file_format: str
    sha256: str
    records: list[RawRecord]

    @property
    def is_empty(self) -> bool:
        return not self.records


def file_sha256(path: Path) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as fh:
        for chunk in iter(lambda: fh.read(65536), b""):
            h.update(chunk)
    return h.hexdigest()


def _normalise(row: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
    """Keep the known order fields (missing ones become None); report extra keys."""
    data = {name: row.get(name) for name in ORDER_FIELDS}
    extras = sorted(k for k in row if k not in ORDER_FIELDS and k is not None)
    return data, extras


def _read_text(path: Path) -> str:
    try:
        raw = path.read_bytes()
    except FileNotFoundError:
        raise IngestionError("E_FILE_NOT_FOUND", f"Input file not found: {path}") from None
    if len(raw) > MAX_FILE_BYTES:
        raise IngestionError("E_FILE_TOO_LARGE", f"Input file is larger than {MAX_FILE_BYTES} bytes")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise IngestionError("E_ENCODING", f"Input file is not valid UTF-8: {exc}") from None


def _parse_csv(text: str) -> list[RawRecord]:
    if not text.strip():
        return []
    reader = csv.DictReader(io.StringIO(text, newline=""))
    header = [h.strip() if h else h for h in (reader.fieldnames or [])]
    reader.fieldnames = header
    missing = [c for c in ORDER_FIELDS if c not in header]
    if missing:
        raise IngestionError("E_MISSING_COLUMNS", f"CSV header is missing required columns: {', '.join(missing)}")
    if len(set(header)) != len(header):
        raise IngestionError("E_DUPLICATE_COLUMNS", "CSV header contains duplicate column names")

    records: list[RawRecord] = []
    try:
        for i, row in enumerate(reader, start=1):
            overflow = row.pop(None, None)  # values beyond the header
            short = any(v is None for v in row.values())  # fewer values than the header
            data, extras = _normalise(row)
            if all((v is None or str(v).strip() == "") for v in data.values()) and not overflow:
                continue  # skip completely blank lines
            rec = RawRecord(row_number=i, data=data, extra_fields=extras)
            if overflow:
                rec.row_error = ("E_MALFORMED_ROW", f"Row has {len(overflow)} more value(s) than the header")
            elif short:
                rec.row_error = ("E_MALFORMED_ROW", "Row has fewer values than the header")
            records.append(rec)
    except csv.Error as exc:
        raise IngestionError("E_MALFORMED_CSV", f"CSV could not be parsed: {exc}") from None
    return records


def _parse_json(text: str) -> list[RawRecord]:
    if not text.strip():
        return []
    try:
        payload = json.loads(text, parse_constant=lambda c: c)  # keep NaN/Infinity as text so validation rejects them
    except json.JSONDecodeError as exc:
        raise IngestionError("E_MALFORMED_JSON", f"JSON could not be parsed: {exc.msg} (line {exc.lineno})") from None
    if isinstance(payload, dict) and "orders" in payload:
        payload = payload["orders"]
    if not isinstance(payload, list):
        raise IngestionError("E_INVALID_JSON_STRUCTURE", "JSON must be a list of orders or an object with an 'orders' list")

    records: list[RawRecord] = []
    for i, item in enumerate(payload, start=1):
        if not isinstance(item, dict):
            records.append(
                RawRecord(row_number=i, data=dict.fromkeys(ORDER_FIELDS),
                          row_error=("E_MALFORMED_ROW", f"Element is a {type(item).__name__}, not an object"))
            )
            continue
        data, extras = _normalise(item)
        records.append(RawRecord(row_number=i, data=data, extra_fields=extras))
    return records


def ingest(path: str | Path) -> IngestionResult:
    """Read an input file. Raises IngestionError for unusable files."""
    path = Path(path)
    suffix = path.suffix.lower()
    if suffix not in (".csv", ".json"):
        raise IngestionError("E_UNSUPPORTED_FORMAT", f"Unsupported input format '{suffix or '(none)'}'; use .csv or .json")
    text = _read_text(path)
    records = _parse_csv(text) if suffix == ".csv" else _parse_json(text)
    return IngestionResult(path=path, file_format=suffix[1:], sha256=file_sha256(path), records=records)
