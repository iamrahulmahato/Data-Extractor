from io import BytesIO

import pandas as pd
from openpyxl import load_workbook

from app import _normalize_column_order, _requires_property_type_row_mode, _status_markdown
from exporters import dataframe_to_file, records_to_dataframe, reorder_columns, resolve_export_columns


def test_status_markdown_limits_to_recent_rows() -> None:
    rows = [
        {"url": "https://example.com/1", "status": "running", "detail": "Loading"},
        {"url": "https://example.com/2", "status": "success", "detail": "Done"},
    ]

    markdown = _status_markdown(rows, limit=1)

    assert "example.com/1" not in markdown
    assert "**Success**" in markdown
    assert "example.com/2" in markdown


def test_requires_property_type_row_mode_for_grouped_fields() -> None:
    assert _requires_property_type_row_mode(["project_name", "area"]) is True
    assert _requires_property_type_row_mode(["project_name", "payment_plan"]) is False


def test_normalize_column_order_deduplicates_and_appends_missing_fields() -> None:
    normalized = _normalize_column_order(
        ["delivery_date", "project_name", "project_name"],
        ["project_name", "delivery_date", "payment_plan"],
        keep_url_first=True,
    )

    assert normalized == ["delivery_date", "project_name", "payment_plan"]


def test_reorder_columns_adds_missing_columns_as_blank() -> None:
    dataframe = pd.DataFrame([{"project_name": "Aurea", "delivery_date": "June 2030"}])

    reordered = reorder_columns(dataframe, ["url", "project_name", "delivery_date", "payment_plan"])

    assert list(reordered.columns) == ["url", "project_name", "delivery_date", "payment_plan"]
    assert reordered.loc[0, "url"] == ""
    assert reordered.loc[0, "payment_plan"] == ""


def test_resolve_export_columns_for_unit_rows_uses_requested_order() -> None:
    columns = resolve_export_columns(
        ["project_name", "delivery_date", "1_bed_sqft_min", "1_bed_price"],
        ["project_name", "1_bed_sqft_min", "delivery_date", "url", "1_bed_price"],
        row_format="one row per unit type",
        keep_url_first=False,
    )

    assert columns == ["project_name", "unit_type", "sqft_min", "price", "delivery_date", "url"]


def test_records_to_dataframe_respects_custom_column_order() -> None:
    records = [
        {
            "url": "https://example.com/aurea",
            "project_name": "Aurea",
            "delivery_date": "June 2030",
            "payment_plan": "10% Down payment, 70% During construction, 20% On handover",
            "amenities": "Gym, Swimming Pool",
            "gallery_image_urls": [
                " https://example.com/gallery-1.webp ",
                "https://example.com/gallery-2.webp",
                "https://example.com/gallery-1.webp",
            ],
        }
    ]

    dataframe = records_to_dataframe(
        records,
        selected_fields=["project_name", "delivery_date", "payment_plan", "amenities", "gallery_image_urls"],
        ordered_fields=["delivery_date", "project_name", "amenities", "payment_plan"],
        row_format="one row per project",
        keep_url_first=True,
        join_multi_value_fields=True,
        leave_missing_blank=True,
    )

    assert list(dataframe.columns[:6]) == [
        "url",
        "delivery_date",
        "project_name",
        "amenities",
        "payment_plan",
        "gallery_image_urls",
    ]
    assert dataframe.loc[0, "gallery_image_urls"] == (
        "https://example.com/gallery-1.webp\n\nhttps://example.com/gallery-2.webp"
    )


def test_records_to_dataframe_supports_property_type_rows() -> None:
    records = [
        {
            "url": "https://example.com/project",
            "project_name": "Example Project",
            "payment_plan": "10% Down payment, 70% During construction, 20% On handover",
            "property_type": "Townhouse, Villa",
            "property_type_groups": [
                {
                    "property_type": "Townhouse",
                    "area": "2282-3388",
                    "price": "2.5-4.4",
                    "size": "4,5 BHK",
                },
                {
                    "property_type": "Villa",
                    "area": "11000-17591",
                    "price": "15-24",
                    "size": "6,7 BHK",
                },
            ],
        }
    ]

    dataframe = records_to_dataframe(
        records,
        selected_fields=["project_name", "property_type", "area", "price", "size", "payment_plan"],
        ordered_fields=["project_name", "property_type", "size", "area", "price", "payment_plan"],
        row_format="one row per property type",
        keep_url_first=True,
        join_multi_value_fields=True,
        leave_missing_blank=True,
    )

    assert list(dataframe.columns[:7]) == [
        "url",
        "project_name",
        "property_type",
        "size",
        "area",
        "price",
        "payment_plan",
    ]
    assert dataframe.to_dict("records") == [
        {
            "url": "https://example.com/project",
            "project_name": "Example Project",
            "property_type": "Townhouse",
            "size": "4,5 BHK",
            "area": "2282-3388",
            "price": "2.5-4.4",
            "payment_plan": "10% Down payment, 70% During construction, 20% On handover",
        },
        {
            "url": "https://example.com/project",
            "project_name": "Example Project",
            "property_type": "Villa",
            "size": "6,7 BHK",
            "area": "11000-17591",
            "price": "15-24",
            "payment_plan": "10% Down payment, 70% During construction, 20% On handover",
        },
    ]


def test_excel_export_wraps_about_project_cells() -> None:
    dataframe = pd.DataFrame(
        [
            {
                "url": "https://example.com/aurea",
                "about_the_project": "Paragraph one | Section heading: Bullet A; Bullet B",
                "payment_plan": "10% Down payment, 70% During construction, 20% On handover",
            }
        ]
    )

    content, mime_type, extension = dataframe_to_file(dataframe, "Excel")

    workbook = load_workbook(BytesIO(content))
    worksheet = workbook["extract"]
    headers = {cell.value: cell.column_letter for cell in worksheet[1]}

    assert mime_type == "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"
    assert extension == "xlsx"
    assert worksheet.freeze_panes == "A2"
    assert worksheet[f"{headers['about_the_project']}2"].alignment.wrap_text is True
    assert worksheet.column_dimensions[headers["about_the_project"]].width == 80
