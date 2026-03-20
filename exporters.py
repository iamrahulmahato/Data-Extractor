"""Data shaping, image download, and file export helpers."""

from __future__ import annotations

import io
from pathlib import Path
from typing import Any

import pandas as pd
from openpyxl.styles import Alignment, Font
from openpyxl.utils import get_column_letter

from parsers import ALL_FIELDS
from utils import coerce_blank, dedupe_keep_order, ensure_directory, safe_slug


UNIT_FIELD_SUFFIX_TO_EXPORT = {
    "_price": "price",
    "_sqft_min": "sqft_min",
    "_sqft_max": "sqft_max",
}

PROPERTY_TYPE_ROW_FIELDS = {"property_type", "area", "price", "size"}
WRAPPED_EXPORT_COLUMNS = {
    "about_the_project",
    "amenities",
    "payment_plan",
    "gallery_image_urls",
    "floorplan_image_urls",
    "masterplan_image_url",
    "gallery_image_paths",
    "floorplan_image_paths",
}
PREFERRED_COLUMN_WIDTHS = {
    "url": 48,
    "project_name": 24,
    "developer": 24,
    "launch_price": 16,
    "delivery_date": 16,
    "location": 34,
    "property_type": 20,
    "ownership_type": 16,
    "area": 14,
    "price": 12,
    "size": 12,
    "payment_plan": 36,
    "about_the_project": 80,
    "amenities": 42,
    "brochure_url": 52,
    "masterplan_image_url": 52,
    "gallery_image_urls": 52,
    "floorplan_image_urls": 52,
    "gallery_image_paths": 52,
    "floorplan_image_paths": 52,
}


def _stringify_value(value: Any, join_multi_value_fields: bool) -> Any:
    if isinstance(value, list):
        cleaned = [
            str(item).strip()
            for item in dedupe_keep_order(value)
            if str(item).strip()
        ]
        if join_multi_value_fields:
            return "\n\n".join(cleaned)
        return cleaned
    return value


def download_images_for_record(record: dict[str, Any], image_root: str | Path) -> dict[str, Any]:
    """Download gallery/floorplan images when the user explicitly enables it."""
    import requests

    project_name = record.get("project_name") or "project"
    project_dir = ensure_directory(Path(image_root) / safe_slug(str(project_name)))

    image_fields = {
        "gallery_image_urls": "gallery",
        "floorplan_image_urls": "floorplans",
    }

    for field_name, prefix in image_fields.items():
        urls = record.get(field_name) or []
        if not isinstance(urls, list):
            continue

        local_paths: list[str] = []
        for index, url in enumerate(urls, start=1):
            try:
                response = requests.get(url, timeout=20)
                response.raise_for_status()
            except requests.RequestException:
                continue

            suffix = Path(url.split("?")[0]).suffix or ".jpg"
            file_path = project_dir / f"{prefix}_{index}{suffix}"
            file_path.write_bytes(response.content)
            local_paths.append(str(file_path))

        if local_paths:
            extra_field = field_name.replace("_urls", "_paths")
            record[extra_field] = local_paths

    return record


def records_to_dataframe(
    records: list[dict[str, Any]],
    *,
    selected_fields: list[str],
    ordered_fields: list[str] | None,
    row_format: str,
    keep_url_first: bool,
    join_multi_value_fields: bool,
    leave_missing_blank: bool,
) -> pd.DataFrame:
    extra_columns = _extra_image_columns(records)
    preferred_columns = resolve_export_columns(
        selected_fields,
        ordered_fields,
        row_format=row_format,
        keep_url_first=keep_url_first,
        extra_columns=extra_columns,
    )

    if not records:
        return reorder_columns(pd.DataFrame(), preferred_columns)

    if row_format == "one row per unit type":
        rows = _records_to_unit_rows(
            records,
            selected_fields=selected_fields,
            join_multi_value_fields=join_multi_value_fields,
            leave_missing_blank=leave_missing_blank,
        )
    elif row_format == "one row per property type":
        rows = _records_to_property_type_rows(
            records,
            selected_fields=selected_fields,
            join_multi_value_fields=join_multi_value_fields,
            leave_missing_blank=leave_missing_blank,
        )
    else:
        rows = _records_to_project_rows(
            records,
            selected_fields=selected_fields,
            join_multi_value_fields=join_multi_value_fields,
            leave_missing_blank=leave_missing_blank,
        )

    dataframe = pd.DataFrame(rows)
    return reorder_columns(dataframe, preferred_columns)


def dataframe_to_file(dataframe: pd.DataFrame, output_format: str) -> tuple[bytes, str, str]:
    if output_format == "Excel":
        buffer = io.BytesIO()
        with pd.ExcelWriter(buffer, engine="openpyxl") as writer:
            dataframe.to_excel(writer, index=False, sheet_name="extract")
            _format_excel_worksheet(writer.sheets["extract"], dataframe)
        return (
            buffer.getvalue(),
            "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
            "xlsx",
        )

    csv_bytes = dataframe.to_csv(index=False).encode("utf-8")
    return csv_bytes, "text/csv", "csv"


def _records_to_project_rows(
    records: list[dict[str, Any]],
    *,
    selected_fields: list[str],
    join_multi_value_fields: bool,
    leave_missing_blank: bool,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    extra_columns = _extra_image_columns(records)

    for record in records:
        row: dict[str, Any] = {"url": record.get("url", "")}
        for field in selected_fields + extra_columns:
            if field not in ALL_FIELDS and field not in extra_columns:
                continue
            row[field] = coerce_blank(
                _stringify_value(record.get(field, ""), join_multi_value_fields),
                keep_blank=leave_missing_blank,
            )
        rows.append(row)

    return rows


def _records_to_unit_rows(
    records: list[dict[str, Any]],
    *,
    selected_fields: list[str],
    join_multi_value_fields: bool,
    leave_missing_blank: bool,
) -> list[dict[str, Any]]:
    unit_fields_requested = any(field.endswith(("_price", "_sqft_min", "_sqft_max")) for field in selected_fields)
    base_fields = [field for field in selected_fields if not field[0:1].isdigit()]
    extra_columns = _extra_image_columns(records)
    rows: list[dict[str, Any]] = []

    for record in records:
        if not unit_fields_requested:
            row = {"url": record.get("url", "")}
            for field in base_fields + extra_columns:
                row[field] = coerce_blank(
                    _stringify_value(record.get(field, ""), join_multi_value_fields),
                    keep_blank=leave_missing_blank,
                )
            rows.append(row)
            continue

        for bedroom_count in range(1, 5):
            price_value = record.get(f"{bedroom_count}_bed_price", "")
            sqft_min_value = record.get(f"{bedroom_count}_bed_sqft_min", "")
            sqft_max_value = record.get(f"{bedroom_count}_bed_sqft_max", "")
            if not any([price_value, sqft_min_value, sqft_max_value]):
                continue

            row: dict[str, Any] = {
                "url": record.get("url", ""),
                "unit_type": f"{bedroom_count} bed",
                "price": coerce_blank(price_value, keep_blank=leave_missing_blank),
                "sqft_min": coerce_blank(sqft_min_value, keep_blank=leave_missing_blank),
                "sqft_max": coerce_blank(sqft_max_value, keep_blank=leave_missing_blank),
            }

            for field in base_fields + extra_columns:
                row[field] = coerce_blank(
                    _stringify_value(record.get(field, ""), join_multi_value_fields),
                    keep_blank=leave_missing_blank,
                )
            rows.append(row)

    return rows


def _records_to_property_type_rows(
    records: list[dict[str, Any]],
    *,
    selected_fields: list[str],
    join_multi_value_fields: bool,
    leave_missing_blank: bool,
) -> list[dict[str, Any]]:
    rows: list[dict[str, Any]] = []
    extra_columns = _extra_image_columns(records)

    for record in records:
        property_type_groups = record.get("property_type_groups")
        if not isinstance(property_type_groups, list) or not property_type_groups:
            property_type_groups = _fallback_property_type_rows(record)

        for group in property_type_groups:
            row: dict[str, Any] = {"url": record.get("url", "")}
            for field in selected_fields + extra_columns:
                if field in PROPERTY_TYPE_ROW_FIELDS and field not in extra_columns:
                    value = group.get(field, "")
                else:
                    value = record.get(field, "")
                row[field] = coerce_blank(
                    _stringify_value(value, join_multi_value_fields),
                    keep_blank=leave_missing_blank,
                )
            rows.append(row)

    return rows


def resolve_export_columns(
    selected_fields: list[str],
    ordered_fields: list[str] | None,
    *,
    row_format: str,
    keep_url_first: bool,
    extra_columns: list[str] | None = None,
) -> list[str]:
    field_order = _normalize_ordered_fields(
        selected_fields,
        ordered_fields,
        keep_url_first=keep_url_first,
    )
    if row_format == "one row per unit type":
        ordered_columns = _ordered_unit_columns(field_order)
    else:
        ordered_columns = field_order

    for extra_column in dedupe_keep_order(extra_columns or []):
        if extra_column not in ordered_columns:
            ordered_columns.append(extra_column)
    return ordered_columns


def reorder_columns(dataframe: pd.DataFrame, ordered_columns: list[str]) -> pd.DataFrame:
    reordered = dataframe.copy()
    normalized_order: list[str] = []
    seen: set[str] = set()

    for column in ordered_columns:
        if not column or column in seen:
            continue
        seen.add(column)
        normalized_order.append(column)
        if column not in reordered.columns:
            reordered[column] = ""

    remaining_columns = [column for column in reordered.columns if column not in seen]
    return reordered[normalized_order + remaining_columns]


def _format_excel_worksheet(worksheet: Any, dataframe: pd.DataFrame) -> None:
    # Keep the header visible and contain long text within its own cell.
    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = worksheet.dimensions

    header_font = Font(bold=True)
    top_alignment = Alignment(vertical="top")
    wrapped_alignment = Alignment(vertical="top", wrap_text=True)

    column_names = list(dataframe.columns)
    for column_index, column_name in enumerate(column_names, start=1):
        column_letter = get_column_letter(column_index)
        header_cell = worksheet.cell(row=1, column=column_index)
        header_cell.font = header_font
        header_cell.alignment = wrapped_alignment if column_name in WRAPPED_EXPORT_COLUMNS else top_alignment

        preferred_width = PREFERRED_COLUMN_WIDTHS.get(column_name)
        if preferred_width is None:
            sample_values = [str(value) for value in dataframe[column_name].head(20).tolist() if value not in (None, "")]
            longest_value = max((len(value) for value in sample_values), default=len(str(column_name)))
            preferred_width = min(max(longest_value + 2, 12), 28)
        worksheet.column_dimensions[column_letter].width = preferred_width

        alignment = wrapped_alignment if column_name in WRAPPED_EXPORT_COLUMNS else top_alignment
        for row_index in range(2, worksheet.max_row + 1):
            worksheet.cell(row=row_index, column=column_index).alignment = alignment


def _normalize_ordered_fields(
    selected_fields: list[str],
    ordered_fields: list[str] | None,
    *,
    keep_url_first: bool,
) -> list[str]:
    default_order = list(selected_fields)
    if not keep_url_first:
        default_order = ["url", *default_order]

    normalized: list[str] = []
    seen: set[str] = set()
    for field in ordered_fields or []:
        if field not in default_order or field in seen:
            continue
        normalized.append(field)
        seen.add(field)

    for field in default_order:
        if field not in seen:
            normalized.append(field)
    return normalized if not keep_url_first else ["url", *normalized]


def _ordered_unit_columns(field_order: list[str]) -> list[str]:
    unit_metric_columns: list[str] = []
    seen_metrics: set[str] = set()
    for field in field_order:
        export_column = _unit_export_column(field)
        if export_column and export_column not in seen_metrics:
            unit_metric_columns.append(export_column)
            seen_metrics.add(export_column)

    ordered_columns: list[str] = []
    inserted_unit_group = False

    for field in field_order:
        export_column = _unit_export_column(field)
        if export_column:
            if not inserted_unit_group:
                ordered_columns.append("unit_type")
                ordered_columns.extend(column for column in unit_metric_columns if column not in ordered_columns)
                inserted_unit_group = True
            continue

        if field in seen_metrics:
            continue
        if field not in ordered_columns:
            ordered_columns.append(field)

    if unit_metric_columns and not inserted_unit_group:
        ordered_columns.append("unit_type")
        ordered_columns.extend(unit_metric_columns)

    return ordered_columns


def _unit_export_column(field_name: str) -> str:
    for suffix, export_column in UNIT_FIELD_SUFFIX_TO_EXPORT.items():
        if field_name.endswith(suffix) and field_name[0:1].isdigit():
            return export_column
    return ""


def _extra_image_columns(records: list[dict[str, Any]]) -> list[str]:
    columns: list[str] = []
    if any(record.get("gallery_image_paths") for record in records):
        columns.append("gallery_image_paths")
    if any(record.get("floorplan_image_paths") for record in records):
        columns.append("floorplan_image_paths")
    return columns


def _fallback_property_type_rows(record: dict[str, Any]) -> list[dict[str, str]]:
    property_types = [
        part.strip()
        for part in str(record.get("property_type", "")).split(",")
        if part.strip()
    ]
    if not property_types:
        property_types = [str(record.get("property_type", "")).strip()]

    return [
        {
            "property_type": property_type,
            "area": "",
            "price": "",
            "size": "",
        }
        for property_type in property_types
    ]
