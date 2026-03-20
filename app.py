"""Streamlit UI for authorized Property Finder UAE new-project extraction."""

from __future__ import annotations

from datetime import datetime
from pathlib import Path

import pandas as pd
import streamlit as st

from exporters import (
    dataframe_to_file,
    download_images_for_record,
    records_to_dataframe,
    resolve_export_columns,
)
from extractor import ExtractionOptions, PropertyFinderExtractor
from parsers import ALL_FIELDS, FIELD_GROUPS
from utils import describe_exception, ensure_directory, is_allowed_propertyfinder_url, split_urls


OUTPUT_DIR = Path("outputs")
IMAGE_DIR = OUTPUT_DIR / "downloaded_images"
PROPERTY_TYPE_ROW_FIELDS = {"area", "price", "size"}


def _initialize_field_state() -> None:
    for field in ALL_FIELDS:
        st.session_state.setdefault(f"field_{field}", True)
    st.session_state.setdefault("column_order", [])
    st.session_state.setdefault("keep_url_first", True)


def _selected_fields() -> list[str]:
    return [field for field in ALL_FIELDS if st.session_state.get(f"field_{field}", False)]


def _set_all_fields(value: bool) -> None:
    for field in ALL_FIELDS:
        st.session_state[f"field_{field}"] = value


def _default_column_order(selected_fields: list[str], *, keep_url_first: bool) -> list[str]:
    if not selected_fields:
        return []

    order = list(selected_fields)
    if not keep_url_first:
        order = ["url", *order]
    return order


def _normalize_column_order(
    requested_order: list[str],
    selected_fields: list[str],
    *,
    keep_url_first: bool,
) -> list[str]:
    default_order = _default_column_order(selected_fields, keep_url_first=keep_url_first)
    normalized: list[str] = []
    seen: set[str] = set()

    for field in requested_order:
        if field not in default_order or field in seen:
            continue
        normalized.append(field)
        seen.add(field)

    for field in default_order:
        if field not in seen:
            normalized.append(field)
    return normalized


def _sync_column_order_state(selected_fields: list[str], *, keep_url_first: bool) -> list[str]:
    current_order = st.session_state.get("column_order", [])
    normalized = _normalize_column_order(current_order, selected_fields, keep_url_first=keep_url_first)
    st.session_state["column_order"] = normalized
    return normalized


def _move_column(field_name: str, direction: int, *, selected_fields: list[str], keep_url_first: bool) -> None:
    order = _sync_column_order_state(selected_fields, keep_url_first=keep_url_first)
    index = order.index(field_name)
    target_index = index + direction
    if target_index < 0 or target_index >= len(order):
        return

    order[index], order[target_index] = order[target_index], order[index]
    st.session_state["column_order"] = order


def _alphabetical_column_order(selected_fields: list[str], *, keep_url_first: bool) -> list[str]:
    if not selected_fields:
        return []

    ordered_fields = sorted(selected_fields)
    if not keep_url_first and ordered_fields:
        return sorted(["url", *ordered_fields])
    return ordered_fields


def _render_field_group(title: str, fields: list[str]) -> None:
    st.markdown(f"**{title}**")
    columns = st.columns(3)
    for index, field in enumerate(fields):
        columns[index % 3].checkbox(field, key=f"field_{field}")


def _requires_property_type_row_mode(selected_fields: list[str]) -> bool:
    return bool(PROPERTY_TYPE_ROW_FIELDS.intersection(selected_fields))


def _render_column_order(selected_fields: list[str], *, row_format: str) -> list[str]:
    st.markdown("**Column Order**")
    st.caption("Move selected fields up or down to control the preview and export sequence. URL appears in the list only when it is not pinned to the first column.")
    st.checkbox("Keep URL as first column", key="keep_url_first")

    keep_url_first = st.session_state.get("keep_url_first", True)
    column_order = _sync_column_order_state(selected_fields, keep_url_first=keep_url_first)

    action_cols = st.columns(2)
    if action_cols[0].button("Reset to default order", use_container_width=True):
        st.session_state["column_order"] = _default_column_order(selected_fields, keep_url_first=keep_url_first)
        st.rerun()
    if action_cols[1].button("Sort selected fields alphabetically", use_container_width=True):
        st.session_state["column_order"] = _alphabetical_column_order(
            selected_fields,
            keep_url_first=keep_url_first,
        )
        st.rerun()

    if not column_order:
        st.info("Select at least one field to configure column order.")
        return column_order

    for index, field_name in enumerate(column_order):
        columns = st.columns([0.16, 0.16, 0.68])
        if columns[0].button(
            "Up",
            key=f"move_up_{field_name}",
            use_container_width=True,
            disabled=index == 0,
        ):
            _move_column(
                field_name,
                -1,
                selected_fields=selected_fields,
                keep_url_first=keep_url_first,
            )
            st.rerun()

        if columns[1].button(
            "Down",
            key=f"move_down_{field_name}",
            use_container_width=True,
            disabled=index == len(column_order) - 1,
        ):
            _move_column(
                field_name,
                1,
                selected_fields=selected_fields,
                keep_url_first=keep_url_first,
            )
            st.rerun()

        columns[2].markdown(f"`{index + 1}.` `{field_name}`")

    final_columns = resolve_export_columns(
        selected_fields,
        column_order,
        row_format=row_format,
        keep_url_first=keep_url_first,
    )
    st.caption("Final export order:")
    st.code(" | ".join(final_columns), language="text")
    return column_order


def _build_options() -> ExtractionOptions:
    return ExtractionOptions(
        convert_prices_numeric=st.session_state.get("convert_prices_numeric", False),
        convert_sqft_numeric=st.session_state.get("convert_sqft_numeric", False),
        leave_missing_blank=st.session_state.get("leave_missing_blank", True),
        join_multi_value_fields=st.session_state.get("join_multi_value_fields", True),
    )


def _validate_urls(url_text: str) -> tuple[list[str], list[str]]:
    urls = split_urls(url_text)
    invalid = [url for url in urls if not is_allowed_propertyfinder_url(url)]
    return urls, invalid


def _render_summary(total: int, success: int, failed: int) -> None:
    col1, col2, col3 = st.columns(3)
    col1.metric("Total URLs", total)
    col2.metric("Success", success)
    col3.metric("Failed", failed)


def _status_markdown(rows: list[dict[str, str]], limit: int = 12) -> str:
    recent_rows = rows[-limit:]
    lines = [
        f"- **{row['status'].title()}** `{row['url']}`: {row['detail']}"
        for row in recent_rows
    ]
    return "\n".join(lines)


def _extract_preview(
    url: str,
    options: ExtractionOptions,
    selected_fields: list[str],
    ordered_fields: list[str],
    *,
    row_format: str,
    keep_url_first: bool,
) -> None:
    extractor = PropertyFinderExtractor(options)
    record = extractor.extract_one(url)
    st.subheader("Preview")
    preview_df = records_to_dataframe(
        [record],
        selected_fields=selected_fields,
        ordered_fields=ordered_fields,
        row_format=row_format,
        keep_url_first=keep_url_first,
        join_multi_value_fields=options.join_multi_value_fields,
        leave_missing_blank=options.leave_missing_blank,
    )
    st.dataframe(preview_df.head(100), width="stretch", hide_index=True)


def _extract_batch(
    urls: list[str],
    *,
    options: ExtractionOptions,
    selected_fields: list[str],
    ordered_fields: list[str],
    row_format: str,
    output_format: str,
    keep_url_first: bool,
    download_images: bool,
) -> None:
    progress_bar = st.progress(0.0, text="Starting extraction")
    status_placeholder = st.empty()
    status_rows: list[dict[str, str]] = []
    progress_updates_enabled = True
    status_updates_enabled = True

    def update_progress(current: int, total: int, url: str) -> None:
        nonlocal progress_updates_enabled
        if not progress_updates_enabled:
            return
        ratio = current / total if total else 0.0
        try:
            progress_bar.progress(min(ratio, 1.0), text=f"{current}/{total} processed: {url}")
        except Exception:  # noqa: BLE001
            progress_updates_enabled = False

    def update_status(url: str, state: str, detail: str) -> None:
        nonlocal status_updates_enabled
        existing = next((row for row in status_rows if row["url"] == url), None)
        if existing:
            existing["status"] = state
            existing["detail"] = detail
        else:
            status_rows.append({"url": url, "status": state, "detail": detail})

        if not status_updates_enabled:
            return

        try:
            status_placeholder.markdown(_status_markdown(status_rows))
        except Exception:  # noqa: BLE001
            status_updates_enabled = False

    extractor = PropertyFinderExtractor(options)
    try:
        results, failures = extractor.extract_many(
            urls,
            progress_callback=update_progress,
            status_callback=update_status,
        )
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Batch extraction step failed: {describe_exception(exc)}") from exc

    if download_images and results:
        try:
            image_progress = st.progress(0.0, text="Downloading images")
            ensure_directory(IMAGE_DIR)
            for index, record in enumerate(results, start=1):
                download_images_for_record(record, IMAGE_DIR)
                label = record.get("project_name") or record["url"]
                image_progress.progress(index / len(results), text=f"Downloaded images for {label}")
        except Exception as exc:  # noqa: BLE001
            raise RuntimeError(f"Image download step failed: {describe_exception(exc)}") from exc

    try:
        dataframe = records_to_dataframe(
            results,
            selected_fields=selected_fields,
            ordered_fields=ordered_fields,
            row_format=row_format,
            keep_url_first=keep_url_first,
            join_multi_value_fields=options.join_multi_value_fields,
            leave_missing_blank=options.leave_missing_blank,
        )
        file_bytes, mime_type, extension = dataframe_to_file(dataframe, output_format)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"Export build step failed: {describe_exception(exc)}") from exc

    timestamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    file_name = f"propertyfinder_extract_{timestamp}.{extension}"
    try:
        ensure_directory(OUTPUT_DIR)
        output_path = OUTPUT_DIR / file_name
        output_path.write_bytes(file_bytes)
    except Exception as exc:  # noqa: BLE001
        raise RuntimeError(f"File save step failed: {describe_exception(exc)}") from exc

    st.session_state["results_df"] = dataframe
    st.session_state["download_bytes"] = file_bytes
    st.session_state["download_name"] = file_name
    st.session_state["download_mime"] = mime_type
    st.session_state["failures"] = failures
    st.session_state["summary"] = {
        "total": len(urls),
        "success": len(results),
        "failed": len(failures),
        "output_path": str(output_path.resolve()),
    }

    progress_bar.progress(1.0, text="Extraction complete")


def main() -> None:
    st.set_page_config(page_title="Property Finder UAE Extractor", layout="wide")
    st.title("Property Finder UAE New-Project Extractor")
    st.caption("Use only for URLs and sources you are authorized to process, and stay within the source terms.")

    _initialize_field_state()

    st.session_state.setdefault("urls_input", "")
    st.session_state.setdefault("convert_prices_numeric", False)
    st.session_state.setdefault("convert_sqft_numeric", False)
    st.session_state.setdefault("leave_missing_blank", True)
    st.session_state.setdefault("join_multi_value_fields", True)
    st.session_state.setdefault("download_images", False)
    st.session_state.setdefault("output_format", "CSV")
    st.session_state.setdefault("row_format", "one row per project")
    st.session_state.setdefault("authorized_confirm", False)

    left, right = st.columns([1.3, 1.0], gap="large")

    with left:
        url_text = st.text_area(
            "Project URLs (one per line)",
            key="urls_input",
            height=260,
            placeholder="https://www.propertyfinder.ae/en/new-projects/...\nhttps://www.propertyfinder.ae/en/new-projects/...",
        )
        st.checkbox(
            "I confirm I am authorized to access and process the pasted URLs.",
            key="authorized_confirm",
        )

        st.markdown("**Field Selection**")
        action_cols = st.columns(2)
        if action_cols[0].button("Select All", use_container_width=True):
            _set_all_fields(True)
            st.rerun()
        if action_cols[1].button("Clear All", use_container_width=True):
            _set_all_fields(False)
            st.rerun()

        for title, fields in FIELD_GROUPS.items():
            _render_field_group(title, fields)

        selected_fields = _selected_fields()
        if (
            _requires_property_type_row_mode(selected_fields)
            and st.session_state.get("row_format") != "one row per property type"
        ):
            st.session_state["row_format"] = "one row per property type"
            st.info("Switched row format to `one row per property type` because `area`, `price`, or `size` is selected.")

        ordered_fields = _render_column_order(
            selected_fields,
            row_format=st.session_state["row_format"],
        )

    with right:
        st.markdown("**Options**")
        st.checkbox("Convert prices to numeric only", key="convert_prices_numeric")
        st.checkbox("Convert sqft to numeric only", key="convert_sqft_numeric")
        st.checkbox("Leave missing values blank", key="leave_missing_blank")
        st.checkbox("Join multi-value fields with |", key="join_multi_value_fields")
        st.checkbox("Download images locally", key="download_images")
        st.radio("Output format", ["CSV", "Excel"], key="output_format")
        st.radio(
            "Row format",
            ["one row per project", "one row per unit type", "one row per property type"],
            key="row_format",
        )

        selected_fields = _selected_fields()
        st.info(f"{len(selected_fields)} field(s) selected")

        button_cols = st.columns(2)
        preview_clicked = button_cols[0].button("Preview first URL", use_container_width=True)
        extract_clicked = button_cols[1].button("Extract Data", type="primary", use_container_width=True)

    urls, invalid_urls = _validate_urls(url_text)
    valid_urls = [url for url in urls if is_allowed_propertyfinder_url(url)]
    selected_fields = _selected_fields()
    ordered_fields = _sync_column_order_state(
        selected_fields,
        keep_url_first=st.session_state.get("keep_url_first", True),
    )
    options = _build_options()

    if invalid_urls:
        st.warning("Some URLs are not allowed. Only Property Finder UAE new-project URLs will be processed.")

    if preview_clicked:
        if not st.session_state["authorized_confirm"]:
            st.error("Please confirm you are authorized to process the pasted URLs.")
        elif not valid_urls:
            st.error("Paste at least one valid URL first.")
        elif not selected_fields:
            st.error("Select at least one field before previewing.")
        else:
            try:
                _extract_preview(
                    valid_urls[0],
                    options,
                    selected_fields,
                    ordered_fields,
                    row_format=st.session_state["row_format"],
                    keep_url_first=st.session_state.get("keep_url_first", True),
                )
            except Exception as exc:  # noqa: BLE001
                st.error(f"Preview failed: {describe_exception(exc)}")

    if extract_clicked:
        if not st.session_state["authorized_confirm"]:
            st.error("Please confirm you are authorized to process the pasted URLs.")
        elif not valid_urls:
            st.error("Paste at least one valid URL first.")
        elif not selected_fields:
            st.error("Select at least one field before extracting.")
        else:
            try:
                _extract_batch(
                    valid_urls,
                    options=options,
                    selected_fields=selected_fields,
                    ordered_fields=ordered_fields,
                    row_format=st.session_state["row_format"],
                    output_format=st.session_state["output_format"],
                    keep_url_first=st.session_state.get("keep_url_first", True),
                    download_images=st.session_state["download_images"],
                )
            except Exception as exc:  # noqa: BLE001
                st.error(f"Extraction failed before completion: {describe_exception(exc)}")

    if st.session_state.get("summary"):
        summary = st.session_state["summary"]
        _render_summary(summary["total"], summary["success"], summary["failed"])
        st.caption(f"Saved latest export to `{summary['output_path']}`")

    failures = st.session_state.get("failures", [])
    if failures:
        st.error("Some URLs failed to extract.")
        st.dataframe(pd.DataFrame(failures), width="stretch", hide_index=True)

    dataframe = st.session_state.get("results_df")
    if isinstance(dataframe, pd.DataFrame) and not dataframe.empty:
        st.subheader("Results Preview")
        st.dataframe(dataframe.head(100), width="stretch", hide_index=True)
    elif isinstance(dataframe, pd.DataFrame):
        st.info("No rows were extracted for the selected URLs.")

    if st.session_state.get("download_bytes"):
        st.download_button(
            "Download output",
            data=st.session_state["download_bytes"],
            file_name=st.session_state["download_name"],
            mime=st.session_state["download_mime"],
            width="stretch",
        )


if __name__ == "__main__":
    main()
