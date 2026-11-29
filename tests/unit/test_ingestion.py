"""Unit tests: CSV and JSON ingestion, including empty and malformed files."""

from __future__ import annotations

import pytest

from src.ingestion import ORDER_FIELDS, IngestionError, file_sha256, ingest
from tests.conftest import ROOT, make_order

EDGE = ROOT / "data" / "input" / "edge_cases"


def test_reads_csv_rows_in_order(csv_file):
    res = ingest(csv_file([make_order(1), make_order(2)]))
    assert res.file_format == "csv"
    assert [r.data["order_id"] for r in res.records] == ["ORD-000001", "ORD-000002"]
    assert [r.row_number for r in res.records] == [1, 2]
    assert all(r.row_error is None for r in res.records)


def test_csv_with_utf8_bom_and_accents(tmp_path):
    p = tmp_path / "bom.csv"
    header = ",".join(ORDER_FIELDS)
    p.write_bytes(("﻿" + header + "\nORD-000001,Zoé Müller,z@example.com,KBD-1001,1,10.00,EUR,2026-01-02,FR\n")
                  .encode("utf-8"))
    rec = ingest(p).records[0]
    assert rec.data["order_id"] == "ORD-000001" and rec.data["customer_name"] == "Zoé Müller"


def test_csv_column_order_does_not_matter(csv_file):
    fields = list(reversed(ORDER_FIELDS))
    res = ingest(csv_file([make_order(1)], fields=fields))
    assert res.records[0].data == make_order(1)


def test_csv_extra_columns_are_noted_not_rejected(csv_file):
    fields = [*ORDER_FIELDS, "notes"]
    res = ingest(csv_file([dict(make_order(1), notes="gift")], fields=fields))
    assert res.records[0].extra_fields == ["notes"] and res.records[0].row_error is None


def test_blank_csv_lines_are_skipped(tmp_path):
    p = tmp_path / "blank.csv"
    header = ",".join(ORDER_FIELDS)
    row = ",".join(make_order(1).values())
    p.write_text(f"{header}\n\n{row}\n,,,,,,,,\n", encoding="utf-8")
    assert len(ingest(p).records) == 1


def test_reads_json_list(json_file):
    res = ingest(json_file([make_order(1), make_order(2)]))
    assert res.file_format == "json" and len(res.records) == 2


def test_reads_json_object_with_orders_key(json_file):
    assert len(ingest(json_file({"orders": [make_order(1)]})).records) == 1


@pytest.mark.parametrize("name", ["empty.csv", "header_only.csv", "empty.json"])
def test_empty_inputs_give_no_records(name):
    res = ingest(EDGE / name)
    assert res.is_empty


def test_whitespace_only_json_is_empty(tmp_path):
    p = tmp_path / "ws.json"
    p.write_text("  \n", encoding="utf-8")
    assert ingest(p).is_empty


@pytest.mark.parametrize("name,code", [
    ("missing_columns.csv", "E_MISSING_COLUMNS"),
    ("malformed.json", "E_MALFORMED_JSON"),
    ("wrong_structure.json", "E_INVALID_JSON_STRUCTURE"),
])
def test_unusable_files_raise(name, code):
    with pytest.raises(IngestionError) as exc:
        ingest(EDGE / name)
    assert exc.value.code == code


def test_duplicate_csv_columns_raise(tmp_path):
    p = tmp_path / "dup.csv"
    p.write_text(",".join([*ORDER_FIELDS, "quantity"]) + "\n", encoding="utf-8")
    with pytest.raises(IngestionError) as exc:
        ingest(p)
    assert exc.value.code == "E_DUPLICATE_COLUMNS"


def test_ragged_csv_rows_are_flagged_per_row():
    recs = ingest(EDGE / "ragged_rows.csv").records
    assert [r.row_error[0] if r.row_error else None for r in recs] == [None, "E_MALFORMED_ROW", "E_MALFORMED_ROW"]
    assert "more value" in recs[1].row_error[1] and "fewer values" in recs[2].row_error[1]


def test_json_elements_that_are_not_objects_are_flagged():
    recs = ingest(EDGE / "not_objects.json").records
    assert len(recs) == 3 and all(r.row_error[0] == "E_MALFORMED_ROW" for r in recs)


def test_json_nan_is_kept_as_text_for_validation(tmp_path):
    p = tmp_path / "nan.json"
    p.write_text('[{"order_id": "ORD-000001", "unit_price": NaN}]', encoding="utf-8")
    assert ingest(p).records[0].data["unit_price"] == "NaN"


def test_missing_file(tmp_path):
    with pytest.raises(IngestionError) as exc:
        ingest(tmp_path / "nope.csv")
    assert exc.value.code == "E_FILE_NOT_FOUND"


@pytest.mark.parametrize("name", ["orders.xlsx", "orders.txt", "orders"])
def test_unsupported_format(tmp_path, name):
    p = tmp_path / name
    p.write_text("x", encoding="utf-8")
    with pytest.raises(IngestionError) as exc:
        ingest(p)
    assert exc.value.code == "E_UNSUPPORTED_FORMAT"


def test_non_utf8_file(tmp_path):
    p = tmp_path / "latin1.csv"
    p.write_bytes(",".join(ORDER_FIELDS).encode() + b"\nORD-000001,Zo\xe9,z@example.com\n")
    with pytest.raises(IngestionError) as exc:
        ingest(p)
    assert exc.value.code == "E_ENCODING"


def test_sha256_identifies_content(csv_file, tmp_path):
    a = csv_file([make_order(1)], name="a.csv")
    b = csv_file([make_order(1)], name="b.csv")
    c = csv_file([make_order(2)], name="c.csv")
    assert file_sha256(a) == file_sha256(b) != file_sha256(c)
    assert len(ingest(a).sha256) == 64
