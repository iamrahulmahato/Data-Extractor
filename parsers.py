"""Page parsing logic and centralized selectors."""

from __future__ import annotations

import json
import logging
import re
from typing import Any
from urllib.parse import urljoin

from playwright.sync_api import Error as PlaywrightError
from playwright.sync_api import Page

from normalizers import (
    clean_text,
    format_about_project_text,
    flatten_text_to_csv_sentence,
    format_optional_number,
    parse_price_to_number,
    parse_sqft_range,
    split_sqft_text,
)
from utils import dedupe_keep_order


LOGGER = logging.getLogger(__name__)


FIELD_GROUPS: dict[str, list[str]] = {
    "Basic Info": [
        "project_name",
        "developer",
        "launch_price",
        "delivery_date",
        "location",
        "property_type",
        "ownership_type",
    ],
    "Unit Details": [
        "1_bed_price",
        "1_bed_sqft_min",
        "1_bed_sqft_max",
        "2_bed_price",
        "2_bed_sqft_min",
        "2_bed_sqft_max",
        "3_bed_price",
        "3_bed_sqft_min",
        "3_bed_sqft_max",
        "4_bed_price",
        "4_bed_sqft_min",
        "4_bed_sqft_max",
    ],
    "Property-Type Rows": [
        "area",
        "price",
        "size",
    ],
    "Extra Details": [
        "about_the_project",
        "amenities",
        "payment_plan",
        "brochure_url",
    ],
    "Media": [
        "masterplan_image_url",
        "gallery_image_urls",
        "floorplan_image_urls",
    ],
}

ALL_FIELDS = [field for fields in FIELD_GROUPS.values() for field in fields]


# Edit these selector lists first if the source layout changes.
SCALAR_SELECTORS: dict[str, list[str]] = {
    "project_name": [
        "h1",
        "[data-testid*='project-name']",
        "[class*='project'][class*='title']",
        "main h1",
    ],
    "developer": [
        "[data-testid*='developer']",
        "[class*='developer']",
        "text=/Developer/i",
    ],
    "launch_price": [
        "[data-testid*='price']",
        "[class*='price']",
        "text=/Price/i",
        "text=/Starting/i",
    ],
    "delivery_date": [
        "[data-testid*='handover']",
        "[data-testid*='delivery']",
        "[class*='handover']",
        "[class*='delivery']",
        "text=/Handover/i",
        "text=/Delivery/i",
    ],
    "location": [
        "[data-testid*='location']",
        "[class*='location']",
        "text=/Location/i",
        "text=/Area/i",
    ],
    "property_type": [
        "[data-testid*='property-type']",
        "[class*='property-type']",
        "text=/Property Type/i",
    ],
    "ownership_type": [
        "[data-testid*='ownership']",
        "[class*='ownership']",
        "text=/Ownership/i",
        "text=/Freehold/i",
    ],
}

LIST_SELECTORS: dict[str, list[str]] = {
    "amenities": [
        "[data-testid*='amenit'] li",
        "[class*='amenit'] li",
        "[class*='amenit'] [class*='item']",
    ],
    "gallery_image_urls": [
        "[data-testid*='gallery'] img",
        "[class*='gallery'] img",
        "img[alt*='gallery' i]",
    ],
    "masterplan_image_url": [
        "section:has-text('Masterplan') img",
        "section:has-text('masterplan') img",
        "section:has-text('Master plan') img",
        "div:has-text('Masterplan') img",
        "div:has-text('masterplan') img",
        "img[alt*='masterplan' i]",
        "img[src*='master_plan' i]",
        "img[src*='masterplan' i]",
    ],
    "floorplan_image_urls": [
        "[data-testid*='floorplan'] img",
        "[class*='floorplan'] img",
        "img[alt*='floorplan' i]",
        "img[src*='floorplan' i]",
    ],
}

LINK_SELECTORS: dict[str, list[str]] = {
    "brochure_url": [
        "a[href$='.pdf']",
        "a[href*='brochure' i]",
        "a:has-text('Brochure')",
        "a:has-text('Download brochure')",
    ],
}

DESCRIPTION_SECTION_SELECTORS = [
    "section:has(h2:has-text('About the project'))",
    "section:has(h3:has-text('About the project'))",
    "div:has(h2:has-text('About the project'))",
    "div:has(h3:has-text('About the project'))",
    "[data-testid*='description']",
    "[class*='description']",
]

DESCRIPTION_EXPAND_SELECTORS = [
    "button:has-text('Show full description')",
    "a:has-text('Show full description')",
    "button:has-text('Read more')",
    "a:has-text('Read more')",
    "button:has-text('Show more')",
    "a:has-text('Show more')",
]

DESCRIPTION_MODAL_SELECTORS = [
    "[role='dialog']",
    "[data-testid*='modal']",
    "[class*='modal']",
]

UNIT_SECTION_SELECTORS = [
    "[data-testid*='unit']",
    "[data-testid*='bed']",
    "[class*='unit']",
    "[class*='bedroom']",
    "[class*='floorplan']",
    "table tr",
]

SCRIPT_TEXT_SELECTORS = [
    "script[type='application/ld+json']",
    "script#__NEXT_DATA__",
    "script[type='application/json']",
]

LINE_PATTERNS: dict[str, list[str]] = {
    "developer": [
        r"(?im)^developer\s*[:\-]\s*(.+)$",
        r"(?im)^by\s+(.+)$",
    ],
    "launch_price": [
        r"(?im)^(?:launch price|starting price|price from|starting from)\s*[:\-]?\s*(.+)$",
        r"(?im)\b(?:price from|starting from)\s*[:\-]?\s*(AED[^\n]+)$",
    ],
    "delivery_date": [
        r"(?im)^(?:handover|delivery date|completion)\s*[:\-]\s*(.+)$",
    ],
    "location": [
        r"(?im)^location\s*[:\-]\s*(.+)$",
        r"(?im)^area\s*[:\-]\s*(.+)$",
    ],
    "property_type": [
        r"(?im)^property type\s*[:\-]\s*(.+)$",
    ],
    "ownership_type": [
        r"(?im)^ownership(?: type)?\s*[:\-]\s*(.+)$",
    ],
}

PRICE_TEXT_PATTERN = re.compile(
    r"(?i)(?:from\s*)?(?:AED|د\.?\s*إ\.?)\s*[\d,]+(?:\.\d+)?\s*[MBK]?|[\d,]+(?:\.\d+)?\s*[MBK]?\s*AED"
)
SQFT_TEXT_PATTERN = re.compile(
    r"(?i)\d[\d,]*(?:\.\d+)?(?:\s*(?:-|to|–|—)\s*\d[\d,]*(?:\.\d+)?)?\s*(?:sq\.?\s*ft|sqft|ft2|ft²)"
)
BEDROOM_PATTERNS: dict[int, re.Pattern[str]] = {
    1: re.compile(r"(?i)\b(?:1\s*(?:bed(?:room)?|br)|one\s*bed(?:room)?)\b"),
    2: re.compile(r"(?i)\b(?:2\s*(?:bed(?:room)?|br)|two\s*bed(?:room)?)\b"),
    3: re.compile(r"(?i)\b(?:3\s*(?:bed(?:room)?|br)|three\s*bed(?:room)?)\b"),
    4: re.compile(r"(?i)\b(?:4\s*(?:bed(?:room)?|br)|four\s*bed(?:room)?)\b"),
}

HEADING_STOP_WORDS = {
    "payment plan",
    "about",
    "about the project",
    "location",
    "brochure",
    "gallery",
    "floor plans",
    "units",
    "amenities",
    "contact",
    "faq",
}

KEY_INFORMATION_STOP_WORDS = {
    "similar projects like this",
    "project timeline",
    "project announcement",
    "amenities",
    "about the project",
    "brochure",
}

PROPERTY_TYPE_HEADINGS = {
    "apartment",
    "apartments",
    "townhouse",
    "townhouses",
    "villa",
    "villas",
    "penthouse",
    "penthouses",
    "duplex",
    "duplexes",
    "studio",
    "studios",
    "loft",
    "lofts",
    "mansion",
    "mansions",
    "hotel apartment",
    "hotel apartments",
    "serviced apartment",
    "serviced apartments",
}

PROPERTY_TYPE_SECTION_STOP_WORDS = {
    "payment plan",
    "project timeline",
    "project announcement",
    "amenities",
    "about the project",
    "location",
    "developer",
    "similar projects like this",
    "brochure",
    "gallery",
    "contact",
}

PLACEHOLDER_LABELS: dict[str, set[str]] = {
    "developer": {"developer"},
    "launch_price": {"price", "launch price", "starting price", "starting from", "price from"},
    "delivery_date": {"handover", "delivery", "delivery date", "completion"},
    "location": {"location", "area"},
    "property_type": {"property type"},
    "ownership_type": {"ownership", "ownership type"},
}


def _safe_inner_text(page: Page, selector: str, limit: int = 5) -> list[str]:
    values: list[str] = []
    try:
        locator = page.locator(selector)
        count = min(locator.count(), limit)
    except PlaywrightError:
        return values

    for index in range(count):
        try:
            text = clean_text(locator.nth(index).inner_text(timeout=900))
        except PlaywrightError:
            continue
        if text:
            values.append(text)
    return values


def _first_non_empty_text(page: Page, selectors: list[str]) -> str:
    for selector in selectors:
        texts = _safe_inner_text(page, selector, limit=3)
        for text in texts:
            if text:
                return text
    return ""


def _safe_attr_values(page: Page, selectors: list[str], attrs: list[str], limit: int = 30) -> list[str]:
    values: list[str] = []
    for selector in selectors:
        try:
            locator = page.locator(selector)
            count = min(locator.count(), limit)
        except PlaywrightError:
            continue

        for index in range(count):
            current = locator.nth(index)
            for attr in attrs:
                try:
                    value = current.get_attribute(attr, timeout=900)
                except PlaywrightError:
                    value = None
                if value:
                    values.append(value)
    return values


def _safe_inner_html(page: Page, selector: str, limit: int = 5) -> list[str]:
    values: list[str] = []
    try:
        locator = page.locator(selector)
        count = min(locator.count(), limit)
    except PlaywrightError:
        return values

    for index in range(count):
        try:
            value = locator.nth(index).inner_html(timeout=900)
        except PlaywrightError:
            continue
        if value:
            values.append(value)
    return values


def _safe_block_text(page: Page, selector: str, limit: int = 60) -> list[str]:
    values: list[str] = []
    descendants = [f"{selector} p", f"{selector} li"]
    for descendant in descendants:
        values.extend(_safe_inner_text(page, descendant, limit=limit))
    if values:
        return values
    return _safe_inner_text(page, selector, limit=3)


def _absolute_url(base_url: str, value: str) -> str:
    cleaned = clean_text(value)
    if not cleaned or cleaned.startswith("data:"):
        return ""
    if cleaned.startswith("//"):
        return f"https:{cleaned}"
    return urljoin(base_url, cleaned)


def _extract_first_src_url(value: str) -> str:
    cleaned = clean_text(value)
    if not cleaned:
        return ""

    first_entry = cleaned.split(",")[0].strip()
    return first_entry.split(" ")[0].strip()


def _extract_masterplan_from_detail(detail_result: dict[str, Any], base_url: str) -> str:
    masterplan = detail_result.get("masterPlan") or detail_result.get("master_plan") or {}
    if isinstance(masterplan, dict):
        image = _extract_first_src_url(str(masterplan.get("image", "")))
        if image:
            return _absolute_url(base_url, image)

    for image in detail_result.get("images") or []:
        if not isinstance(image, dict):
            continue
        image_type = clean_text(image.get("type", "")).lower()
        if image_type not in {"master-plan", "masterplan", "master_plan"}:
            continue
        source = _extract_first_src_url(str(image.get("source", "")))
        if source:
            return _absolute_url(base_url, source)

    return ""


def extract_masterplan_image_url(
    *,
    base_url: str,
    detail_result: dict[str, Any],
    html: str = "",
    page: Page | None = None,
) -> str:
    structured_value = _extract_masterplan_from_detail(detail_result, base_url)
    if structured_value:
        return structured_value

    if page is not None:
        for value in _safe_attr_values(page, LIST_SELECTORS["masterplan_image_url"], ["src", "data-src", "srcset"], limit=10):
            absolute = _absolute_url(base_url, _extract_first_src_url(value))
            if absolute:
                return absolute

    if html:
        match = re.search(
            r"(?is)(?:masterplan|master\s*plan).*?<img[^>]+src=[\"']([^\"']+)[\"']",
            html,
        )
        if match:
            return _absolute_url(base_url, _extract_first_src_url(match.group(1)))

        match = re.search(r"(?is)master_plan[^\"']*[\"']([^\"']+)[\"']", html)
        if match:
            return _absolute_url(base_url, _extract_first_src_url(match.group(1)))

    return ""


def _extract_meta(page: Page) -> dict[str, str]:
    try:
        entries = page.locator("meta").evaluate_all(
            """
            elements => elements
              .map(el => ({
                key: el.getAttribute('name') || el.getAttribute('property') || '',
                value: el.getAttribute('content') || ''
              }))
              .filter(item => item.key && item.value)
            """
        )
    except PlaywrightError:
        return {}

    meta: dict[str, str] = {}
    for entry in entries:
        key = clean_text(entry.get("key", "")).lower()
        value = clean_text(entry.get("value", ""))
        if key and value and key not in meta:
            meta[key] = value
    return meta


def _safe_json_loads(text: str) -> Any:
    raw = text.strip()
    if not raw:
        return None
    try:
        return json.loads(raw)
    except json.JSONDecodeError:
        return None


def _extract_json_documents(page: Page) -> list[Any]:
    documents: list[Any] = []
    for selector in SCRIPT_TEXT_SELECTORS:
        try:
            locator = page.locator(selector)
            count = min(locator.count(), 20)
        except PlaywrightError:
            continue

        for index in range(count):
            try:
                text = locator.nth(index).text_content(timeout=900) or ""
            except PlaywrightError:
                continue
            loaded = _safe_json_loads(text)
            if loaded is not None:
                documents.append(loaded)
    return documents


def _deep_find_all(data: Any, keys: set[str]) -> list[Any]:
    matches: list[Any] = []
    if isinstance(data, dict):
        for key, value in data.items():
            if key.lower() in keys:
                matches.append(value)
            matches.extend(_deep_find_all(value, keys))
    elif isinstance(data, list):
        for item in data:
            matches.extend(_deep_find_all(item, keys))
    return matches


def _flatten_to_strings(value: Any) -> list[str]:
    if value is None:
        return []
    if isinstance(value, (str, int, float)):
        return [clean_text(value)]
    if isinstance(value, list):
        output: list[str] = []
        for item in value:
            output.extend(_flatten_to_strings(item))
        return output
    if isinstance(value, dict):
        if "name" in value:
            return _flatten_to_strings(value["name"])
        if "url" in value:
            return _flatten_to_strings(value["url"])
    return []


def _structured_candidates(json_docs: list[Any], meta: dict[str, str]) -> dict[str, list[str]]:
    candidates: dict[str, list[str]] = {
        "project_name": [],
        "developer": [],
        "location": [],
        "property_type": [],
        "brochure_url": [],
    "gallery_image_urls": [],
        "masterplan_image_url": [],
    }

    name_keys = {"name", "headline", "title"}
    developer_keys = {"developer", "brand", "builder", "seller"}
    location_keys = {"address", "location", "area", "addresslocality"}
    property_keys = {"propertytype", "category", "@type"}
    brochure_keys = {"brochure", "brochureurl", "pdf"}
    image_keys = {"image", "images", "photo"}

    for value in _deep_find_all(json_docs, name_keys):
        candidates["project_name"].extend(_flatten_to_strings(value))
    for value in _deep_find_all(json_docs, developer_keys):
        candidates["developer"].extend(_flatten_to_strings(value))
    for value in _deep_find_all(json_docs, location_keys):
        candidates["location"].extend(_flatten_to_strings(value))
    for value in _deep_find_all(json_docs, property_keys):
        candidates["property_type"].extend(_flatten_to_strings(value))
    for value in _deep_find_all(json_docs, brochure_keys):
        candidates["brochure_url"].extend(_flatten_to_strings(value))
    for value in _deep_find_all(json_docs, image_keys):
        candidates["gallery_image_urls"].extend(_flatten_to_strings(value))
    for value in _deep_find_all(json_docs, {"masterplan", "masterplanimageurl"}):
        candidates["masterplan_image_url"].extend(_flatten_to_strings(value))

    for meta_key in ("og:title", "twitter:title"):
        if meta.get(meta_key):
            candidates["project_name"].append(meta[meta_key])
    if meta.get("og:image"):
        candidates["gallery_image_urls"].append(meta["og:image"])

    return {key: dedupe_keep_order(values) for key, values in candidates.items()}


def _extract_line_value(text: str, patterns: list[str]) -> str:
    for pattern in patterns:
        match = re.search(pattern, text)
        if not match:
            continue
        candidate = clean_text(match.group(1))
        if candidate:
            return candidate
    return ""


def _extract_section_lines(text: str, heading: str, limit: int = 12) -> list[str]:
    lines = [clean_text(line) for line in text.splitlines() if clean_text(line)]
    if not lines:
        return []

    heading_index = -1
    for index, line in enumerate(lines):
        if heading in line.lower():
            heading_index = index
            break

    if heading_index == -1:
        return []

    items: list[str] = []
    for line in lines[heading_index + 1 : heading_index + 1 + limit]:
        lowered = line.lower()
        if lowered in HEADING_STOP_WORDS or lowered.endswith(":"):
            break
        if len(line) > 80:
            break
        items.append(line)
    return dedupe_keep_order(items)


def _extract_long_section_text(text: str, heading: str, limit: int = 24) -> list[str]:
    lines = [clean_text(line) for line in text.splitlines() if clean_text(line)]
    if not lines:
        return []

    heading_index = -1
    for index, line in enumerate(lines):
        lowered = line.lower()
        if lowered == heading or lowered.startswith(f"{heading}:") or heading in lowered:
            heading_index = index
            break

    if heading_index == -1:
        return []

    items: list[str] = []
    for line in lines[heading_index + 1 : heading_index + 1 + limit]:
        lowered = line.lower()
        if lowered in HEADING_STOP_WORDS:
            break
        if re.fullmatch(r"[A-Z][A-Za-z\s&/]{2,40}", line):
            break
        items.append(line)

    return dedupe_keep_order(items)


def _extract_meta_from_html(html: str) -> dict[str, str]:
    entries: dict[str, str] = {}
    for match in re.finditer(
        r"<meta[^>]+(?:name|property)=['\"]([^'\"]+)['\"][^>]+content=['\"](.*?)['\"][^>]*>",
        html,
        re.IGNORECASE | re.DOTALL,
    ):
        key = clean_text(match.group(1)).lower()
        value = clean_text(match.group(2))
        if key and value and key not in entries:
            entries[key] = value
    return entries


def _visible_lines_from_text(text: str) -> list[str]:
    return [clean_text(line) for line in text.splitlines() if clean_text(line)]


def _extract_next_data(html: str) -> dict[str, Any]:
    match = re.search(r'<script id="__NEXT_DATA__" type="application/json">(.*?)</script>', html, re.DOTALL)
    if not match:
        return {}

    try:
        data = json.loads(match.group(1))
    except json.JSONDecodeError:
        return {}

    page_props = data.get("props", {}).get("pageProps", {})
    detail_result = page_props.get("detailResult", {})
    return detail_result if isinstance(detail_result, dict) else {}


def _extract_detail_result(json_docs: list[Any]) -> dict[str, Any]:
    for document in json_docs:
        if not isinstance(document, dict):
            continue
        detail_result = document.get("props", {}).get("pageProps", {}).get("detailResult", {})
        if isinstance(detail_result, dict) and detail_result:
            return detail_result
    return {}


def _format_delivery_date(value: str) -> str:
    cleaned = clean_text(value)
    if not cleaned:
        return ""

    match = re.match(r"(\d{4})-(\d{2})-(\d{2})", cleaned)
    if not match:
        return cleaned

    year = int(match.group(1))
    month = int(match.group(2))
    quarter = ((month - 1) // 3) + 1
    return f"Q{quarter} {year}"


def extract_key_information_value(label_name: str, lines: list[str]) -> str:
    key_heading = "key information"
    target_label = clean_text(label_name).lower()

    for index, line in enumerate(lines):
        if line.lower() != key_heading:
            continue

        for offset in range(index + 1, min(index + 30, len(lines) - 1)):
            current = lines[offset].lower()
            if current == target_label:
                return clean_text(lines[offset + 1])
            if current in KEY_INFORMATION_STOP_WORDS:
                break

    return ""


def _title_property_type(value: str) -> str:
    cleaned = clean_text(value).lower()
    if not cleaned:
        return ""
    return " ".join(part.capitalize() for part in cleaned.split())


def _split_property_type_values(value: Any) -> list[str]:
    if value is None:
        return []

    if isinstance(value, (list, tuple, set)):
        items = [clean_text(item) for item in value if clean_text(item)]
    else:
        items = [clean_text(part) for part in re.split(r"\s*(?:,|\||/)\s*", str(value)) if clean_text(part)]

    return dedupe_keep_order(_title_property_type(item) for item in items if item)


def parse_bed_count(text: str) -> int | None:
    cleaned = clean_text(text)
    if not cleaned:
        return None
    if re.search(r"(?i)\bstudio\b", cleaned):
        return 0

    match = re.search(r"(?i)\b(\d+)\s*(?:beds?|bedrooms?|bhk|br)\b", cleaned)
    if not match:
        return None
    return int(match.group(1))


def parse_million_price(text: Any) -> float | None:
    if text in (None, "", 0):
        return None

    if isinstance(text, (int, float)):
        value = float(text)
        return round(value / 1_000_000, 3) if value > 0 else None

    cleaned = clean_text(text)
    price_match = PRICE_TEXT_PATTERN.search(cleaned)
    if not price_match:
        return None

    numeric_value = parse_price_to_number(price_match.group(0))
    if numeric_value is None or numeric_value <= 0:
        return None
    return round(numeric_value / 1_000_000, 3)


def parse_sqft_value(text: Any) -> int | None:
    if text in (None, "", 0):
        return None

    if isinstance(text, (int, float)):
        value = int(text)
        return value if value > 0 else None

    minimum, _ = parse_sqft_range(clean_text(text))
    if minimum in (None, 0):
        return None
    return int(minimum)


def _line_has_sqft_value(text: str) -> bool:
    return bool(re.search(r"(?i)sq\.?\s*ft|sqft|ft2|ft²", clean_text(text)))


def _new_property_type_group(label: str) -> dict[str, Any]:
    return {
        "property_type": _title_property_type(label),
        "bed_counts": set(),
        "prices": [],
        "areas": [],
    }


def _group_has_values(group: dict[str, Any]) -> bool:
    return bool(group.get("bed_counts") or group.get("prices") or group.get("areas"))


def _append_group_values(group: dict[str, Any], text: str) -> None:
    bed_count = parse_bed_count(text)
    if bed_count is not None:
        group["bed_counts"].add(bed_count)

    price_value = parse_million_price(text)
    if price_value is not None:
        group["prices"].append(price_value)

    if _line_has_sqft_value(text):
        sqft_match = SQFT_TEXT_PATTERN.search(clean_text(text))
        area_minimum, area_maximum = parse_sqft_range(sqft_match.group(0) if sqft_match else text)
        for value in (area_minimum, area_maximum):
            if value in (None, 0):
                continue
            group["areas"].append(int(value))


def _format_range(values: list[int | float]) -> str:
    if not values:
        return ""

    minimum = min(values)
    maximum = max(values)
    if minimum == maximum:
        single_value = format_optional_number(minimum) if isinstance(minimum, float) else minimum
        return str(single_value)

    formatted_minimum = format_optional_number(minimum) if isinstance(minimum, float) else minimum
    formatted_maximum = format_optional_number(maximum) if isinstance(maximum, float) else maximum
    return f"{formatted_minimum}-{formatted_maximum}"


def _format_size_values(bed_counts: set[int]) -> str:
    if not bed_counts:
        return ""

    ordered = sorted(bed_counts)
    if ordered == [0]:
        return "Studio"

    labels = ["Studio" if value == 0 else str(value) for value in ordered]
    if all(value == 0 for value in ordered):
        return ", ".join(labels)

    non_studio_labels = [label for label in labels if label != "Studio"]
    studio_prefix = "Studio, " if "Studio" in labels else ""
    if not non_studio_labels:
        return "Studio"
    return f"{studio_prefix}{','.join(non_studio_labels)} BHK"


def aggregate_property_type_group(group: dict[str, Any]) -> dict[str, str]:
    return {
        "property_type": _title_property_type(str(group.get("property_type", ""))),
        "area": _format_range([int(value) for value in group.get("areas", []) if value]),
        "price": _format_range([float(value) for value in group.get("prices", []) if value is not None]),
        "size": _format_size_values(set(group.get("bed_counts", set()))),
    }


def _looks_like_property_type_heading(text: str, allowed_labels: set[str]) -> bool:
    cleaned = clean_text(text).lower()
    if not cleaned:
        return False
    singular = cleaned[:-1] if cleaned.endswith("s") else cleaned
    return cleaned in allowed_labels or singular in allowed_labels


def _merge_property_type_groups(groups: list[dict[str, Any]]) -> list[dict[str, str]]:
    merged: dict[str, dict[str, Any]] = {}
    for group in groups:
        label = _title_property_type(str(group.get("property_type", "")))
        if not label:
            continue

        current = merged.setdefault(label, _new_property_type_group(label))
        current["bed_counts"].update(group.get("bed_counts", set()))
        current["prices"].extend(group.get("prices", []))
        current["areas"].extend(group.get("areas", []))

    return [aggregate_property_type_group(group) for group in merged.values() if _group_has_values(group)]


def _extract_property_type_groups_from_lines(lines: list[str], fallback_property_types: list[str]) -> list[dict[str, str]]:
    if not lines:
        return []

    allowed_labels = {label.lower() for label in PROPERTY_TYPE_HEADINGS}
    allowed_labels.update(label.lower() for label in fallback_property_types if label)

    start_index = 0
    for index, line in enumerate(lines):
        cleaned = clean_text(line).lower()
        if cleaned == "units" or cleaned.startswith("units "):
            start_index = index + 1
            break

    groups: list[dict[str, Any]] = []
    current_group: dict[str, Any] | None = None
    default_label = fallback_property_types[0] if fallback_property_types else ""

    for line in lines[start_index:]:
        cleaned = clean_text(line)
        lowered = cleaned.lower()
        if not cleaned:
            continue

        if current_group and lowered in PROPERTY_TYPE_SECTION_STOP_WORDS:
            if _group_has_values(current_group):
                groups.append(current_group)
            current_group = None
            break

        if _looks_like_property_type_heading(cleaned, allowed_labels):
            if current_group and _group_has_values(current_group):
                groups.append(current_group)
            current_group = _new_property_type_group(cleaned)
            continue

        if current_group is None:
            if parse_bed_count(cleaned) is None and parse_million_price(cleaned) is None and not _line_has_sqft_value(cleaned):
                continue
            current_group = _new_property_type_group(default_label)

        _append_group_values(current_group, cleaned)

    if current_group and _group_has_values(current_group):
        groups.append(current_group)

    return _merge_property_type_groups(groups)


def _extract_property_type_groups_from_detail(detail_result: dict[str, Any]) -> list[dict[str, str]]:
    raw_groups: list[dict[str, Any]] = []
    fallback_types = _split_property_type_values(detail_result.get("propertyTypes") or [])

    for building_group in detail_result.get("units") or []:
        if not isinstance(building_group, dict):
            continue
        for unit_group in building_group.get("units") or []:
            if not isinstance(unit_group, dict):
                continue
            label = _title_property_type(str(unit_group.get("propertyType") or "")) or (fallback_types[0] if fallback_types else "")
            raw_group = _new_property_type_group(label)

            for unit in unit_group.get("list") or []:
                if not isinstance(unit, dict):
                    continue

                bedrooms = unit.get("bedrooms")
                if isinstance(bedrooms, int):
                    raw_group["bed_counts"].add(bedrooms)

                price_value = parse_million_price(unit.get("startingPrice"))
                if price_value is not None:
                    raw_group["prices"].append(price_value)

                area_values = [
                    parse_sqft_value(unit.get("areaFrom")),
                    parse_sqft_value(unit.get("areaTo")),
                ]
                if not any(area_values):
                    for layout in unit.get("layouts") or []:
                        if not isinstance(layout, dict):
                            continue
                        layout_area = parse_sqft_value(layout.get("area"))
                        if layout_area is not None:
                            area_values.append(layout_area)

                raw_group["areas"].extend(value for value in area_values if value is not None)

            if _group_has_values(raw_group):
                raw_groups.append(raw_group)

    return _merge_property_type_groups(raw_groups)


def _fallback_property_type_groups(property_types: list[str]) -> list[dict[str, str]]:
    return [
        {
            "property_type": _title_property_type(label),
            "area": "",
            "price": "",
            "size": "",
        }
        for label in property_types
        if label
    ]


def extract_property_type_groups(lines: list[str], detail_result: dict[str, Any]) -> list[dict[str, str]]:
    fallback_property_types = _split_property_type_values(detail_result.get("propertyTypes") or [])
    grouped_rows = _extract_property_type_groups_from_lines(lines, fallback_property_types)
    if grouped_rows:
        return grouped_rows

    grouped_rows = _extract_property_type_groups_from_detail(detail_result)
    if grouped_rows:
        return grouped_rows

    return _fallback_property_type_groups(fallback_property_types)


def _humanize_payment_label(label: str) -> str:
    mapping = {
        "down_payment": "Down payment",
        "during_construction": "During construction",
        "handover": "On handover",
        "post_handover": "Post handover",
    }
    cleaned = clean_text(label).lower()
    if cleaned in mapping:
        return mapping[cleaned]
    return clean_text(cleaned.replace("_", " ").title())


def _select_active_payment_plan(payment_plans: list[dict[str, Any]]) -> dict[str, Any]:
    if not payment_plans:
        return {}

    preferred_flags = ("isDefault", "default", "selected", "isSelected", "active", "isActive")
    for plan in payment_plans:
        if not isinstance(plan, dict):
            continue
        if any(plan.get(flag) for flag in preferred_flags):
            return plan

    return payment_plans[0] if isinstance(payment_plans[0], dict) else {}


def parse_payment_plan_cards(payment_plans: list[dict[str, Any]]) -> str:
    if not payment_plans:
        return ""

    active_plan = _select_active_payment_plan(payment_plans)
    phases = active_plan.get("phases") or []
    parts: list[str] = []

    for phase in phases:
        if not isinstance(phase, dict):
            continue
        value = phase.get("value")
        label = _humanize_payment_label(str(phase.get("label", "")))
        if value in (None, "") or not label:
            continue

        try:
            percentage = int(str(value).replace("%", "").strip())
        except (TypeError, ValueError):
            percentage = clean_text(value)
        parts.append(f"{percentage}% {label}")

    return flatten_text_to_csv_sentence(parts)


def _extract_payment_plan_from_lines(lines: list[str]) -> str:
    section_indices = [idx for idx, line in enumerate(lines) if line.lower() == "payment plan"]
    if not section_indices:
        return ""

    start_index = section_indices[-1] + 1
    parts: list[str] = []
    index = start_index

    while index < len(lines):
        current = lines[index]
        lowered = current.lower()
        if lowered in {"project timeline", "amenities", "about the project", "location"}:
            break
        if re.fullmatch(r"\d+%", current) and index + 1 < len(lines):
            label = lines[index + 1]
            if label.lower() not in {"at sales launch", "within 30 days from purchase date", "7 installments"}:
                parts.append(f"{current} {label}")
            index += 2
            continue
        index += 1

    return flatten_text_to_csv_sentence(parts)


def _normalize_price_value(value: Any, numeric_only: bool) -> Any:
    if value in (None, "", 0):
        return ""

    try:
        amount = int(value)
    except (TypeError, ValueError):
        return _normalize_price(str(value), numeric_only)

    if numeric_only:
        return amount
    return f"AED {amount:,}"


def _normalize_sqft_value(value: Any, numeric_only: bool) -> Any:
    if value in (None, "", 0):
        return ""

    try:
        amount = int(value)
    except (TypeError, ValueError):
        return ""

    if numeric_only:
        return amount
    return f"{amount} sqft"


def parse_project_html(html: str, url: str, *, convert_prices_numeric: bool, convert_sqft_numeric: bool) -> dict[str, Any]:
    visible_html = re.sub(r"<script\b[^>]*>.*?</script>", " ", html, flags=re.IGNORECASE | re.DOTALL)
    visible_html = re.sub(r"<style\b[^>]*>.*?</style>", " ", visible_html, flags=re.IGNORECASE | re.DOTALL)
    page_text = clean_text(re.sub(r"<[^>]+>", " ", visible_html))
    visible_lines = _visible_lines_from_text(re.sub(r"<[^>]+>", "\n", visible_html))
    meta = _extract_meta_from_html(html)
    detail = _extract_next_data(html)

    blocked_markers = (
        "403 error",
        "access denied",
        "forbidden",
        "request blocked",
        "verify you are human",
    )
    combined_text = f"{meta.get('og:title', '')}\n{page_text}".lower()
    if any(marker in combined_text for marker in blocked_markers):
        raise ValueError(f"Source page appears blocked or inaccessible for {url}")

    if not detail:
        raise ValueError(f"Could not find structured project data in HTML for {url}")

    record: dict[str, Any] = {field: "" for field in ALL_FIELDS}
    record["url"] = url

    location = detail.get("location") or {}
    developer = detail.get("developer") or {}
    amenities = detail.get("amenities") or []
    images = detail.get("images") or []
    property_types = detail.get("propertyTypes") or []

    record["project_name"] = clean_text(location.get("name") or meta.get("og:title", ""))
    record["developer"] = clean_text(developer.get("name"))
    record["launch_price"] = _normalize_price_value(detail.get("startingPrice"), convert_prices_numeric)
    record["location"] = clean_text(location.get("fullName"))
    key_info_property_types = extract_key_information_value("Property types", visible_lines)
    record["property_type"] = flatten_text_to_csv_sentence(
        _split_property_type_values(key_info_property_types or property_types)
    )
    key_info_ownership_type = extract_key_information_value("Ownership type", visible_lines)
    record["ownership_type"] = clean_text(key_info_ownership_type) or _extract_line_value(
        page_text,
        LINE_PATTERNS["ownership_type"],
    )
    record["about_the_project"] = format_about_project_text(detail.get("description"))
    record["amenities"] = flatten_text_to_csv_sentence(
        [item.get("name", "") for item in amenities if isinstance(item, dict)]
    )
    try:
        key_info_delivery_date = extract_key_information_value("Delivery date", visible_lines)
        record["delivery_date"] = key_info_delivery_date or _format_delivery_date(str(detail.get("deliveryDate", "")))
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract key information delivery date for %s: %s", url, exc)
        record["delivery_date"] = _format_delivery_date(str(detail.get("deliveryDate", "")))

    try:
        key_info_payment_plan = extract_key_information_value("Payment plan", visible_lines)
        record["payment_plan"] = parse_payment_plan_cards(detail.get("paymentPlans") or [])
        if not record["payment_plan"]:
            record["payment_plan"] = _extract_payment_plan_from_lines(visible_lines)
        if not record["payment_plan"]:
            record["payment_plan"] = clean_text(key_info_payment_plan)
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract payment plan for %s: %s", url, exc)
        record["payment_plan"] = ""

    try:
        record["property_type_groups"] = extract_property_type_groups(visible_lines, detail)
        if not record["property_type"] and record["property_type_groups"]:
            record["property_type"] = flatten_text_to_csv_sentence(
                [group["property_type"] for group in record["property_type_groups"]]
            )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract property_type_groups for %s: %s", url, exc)
        record["property_type_groups"] = _fallback_property_type_groups(
            _split_property_type_values(key_info_property_types or property_types)
        )

    try:
        record["masterplan_image_url"] = extract_masterplan_image_url(
            base_url=url,
            detail_result=detail,
            html=html,
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract masterplan_image_url for %s: %s", url, exc)
        record["masterplan_image_url"] = ""

    record["brochure_url"] = clean_text(detail.get("brochureUrl"))
    record["gallery_image_urls"] = dedupe_keep_order(
        item.get("source", "") for item in images if isinstance(item, dict)
    )

    floorplan_urls: list[str] = []
    unit_groups = detail.get("units") or []
    for group in unit_groups:
        if not isinstance(group, dict):
            continue
        for unit_bucket in group.get("units") or []:
            if not isinstance(unit_bucket, dict):
                continue
            for unit in unit_bucket.get("list") or []:
                if not isinstance(unit, dict):
                    continue
                bedrooms = unit.get("bedrooms")
                if bedrooms not in {1, 2, 3, 4}:
                    continue

                record[f"{bedrooms}_bed_price"] = _normalize_price_value(
                    unit.get("startingPrice"),
                    convert_prices_numeric,
                )
                record[f"{bedrooms}_bed_sqft_min"] = _normalize_sqft_value(
                    unit.get("areaFrom"),
                    convert_sqft_numeric,
                )
                record[f"{bedrooms}_bed_sqft_max"] = _normalize_sqft_value(
                    unit.get("areaTo"),
                    convert_sqft_numeric,
                )

                for layout in unit.get("layouts") or []:
                    if not isinstance(layout, dict):
                        continue
                    floorplan_urls.extend(layout.get("floorPlans") or [])

    record["floorplan_image_urls"] = dedupe_keep_order(floorplan_urls)
    return record


def _collect_candidate_blocks(page: Page, page_text: str) -> list[str]:
    blocks: list[str] = []
    for selector in UNIT_SECTION_SELECTORS:
        blocks.extend(_safe_inner_text(page, selector, limit=30))

    lines = [clean_text(line) for line in page_text.splitlines() if clean_text(line)]
    for index, line in enumerate(lines):
        if not re.search(r"(?i)\b(?:bed|bedroom|br)\b", line):
            continue
        window = " ".join(lines[index : index + 4])
        if window:
            blocks.append(window)

    return dedupe_keep_order(blocks)


def _extract_unit_text(blocks: list[str], bedroom_count: int) -> tuple[str, str]:
    price_text = ""
    sqft_text = ""
    pattern = BEDROOM_PATTERNS[bedroom_count]

    for block in blocks:
        if not pattern.search(block):
            continue
        if not price_text:
            match = PRICE_TEXT_PATTERN.search(block)
            if match:
                price_text = clean_text(match.group(0))
        if not sqft_text:
            match = SQFT_TEXT_PATTERN.search(block)
            if match:
                sqft_text = clean_text(match.group(0))
        if price_text and sqft_text:
            break

    return price_text, sqft_text


def _normalize_price(text: str, numeric_only: bool) -> Any:
    cleaned = clean_text(text)
    if not cleaned:
        return ""
    if not numeric_only:
        return cleaned
    value = parse_price_to_number(cleaned)
    return value if value is not None else ""


def _normalize_sqft_parts(text: str, numeric_only: bool) -> tuple[Any, Any]:
    cleaned = clean_text(text)
    if not cleaned:
        return "", ""

    if numeric_only:
        minimum, maximum = parse_sqft_range(cleaned)
        minimum = format_optional_number(minimum)
        maximum = format_optional_number(maximum)
        return minimum if minimum is not None else "", maximum if maximum is not None else ""

    raw_minimum, raw_maximum = split_sqft_text(cleaned)
    return raw_minimum, raw_maximum


def _is_placeholder_value(field_name: str, value: str) -> bool:
    normalized = re.sub(r"[^a-z0-9]+", " ", clean_text(value).lower()).strip()
    return normalized in PLACEHOLDER_LABELS.get(field_name, set())


def _choose_scalar_value(
    field_name: str,
    dom_value: str,
    structured_values: dict[str, list[str]],
    page_text: str,
) -> str:
    if dom_value and not _is_placeholder_value(field_name, dom_value):
        return dom_value

    structured = structured_values.get(field_name, [])
    if structured:
        return structured[0]

    if field_name in LINE_PATTERNS:
        return _extract_line_value(page_text, LINE_PATTERNS[field_name])

    return ""


def _click_first_visible(page: Page, selectors: list[str]) -> bool:
    for selector in selectors:
        try:
            locator = page.locator(selector)
            count = min(locator.count(), 3)
        except PlaywrightError:
            continue

        for index in range(count):
            current = locator.nth(index)
            try:
                if not current.is_visible():
                    continue
                current.click(timeout=1_500)
                page.wait_for_timeout(400)
                return True
            except PlaywrightError:
                continue

    return False


def _extract_about_project(page: Page, page_text: str, detail_result: dict[str, Any]) -> str:
    expanded_blocks: list[str] = []
    inline_blocks: list[str] = []
    expanded_html_blocks: list[str] = []
    inline_html_blocks: list[str] = []

    for selector in DESCRIPTION_SECTION_SELECTORS:
        inline_blocks.extend(_safe_block_text(page, selector, limit=80))
        inline_html_blocks.extend(_safe_inner_html(page, selector, limit=3))
        if inline_blocks:
            break

    if _click_first_visible(page, DESCRIPTION_EXPAND_SELECTORS):
        for selector in DESCRIPTION_MODAL_SELECTORS + DESCRIPTION_SECTION_SELECTORS:
            expanded_blocks.extend(_safe_block_text(page, selector, limit=120))
            expanded_html_blocks.extend(_safe_inner_html(page, selector, limit=3))
            if expanded_blocks:
                break

    if detail_result.get("description"):
        inline_html_blocks.append(str(detail_result["description"]))

    if not inline_blocks and not expanded_blocks and not inline_html_blocks and not expanded_html_blocks:
        inline_blocks.extend(_extract_long_section_text(page_text, "about the project"))

    about_text = format_about_project_text(
        expanded_html_blocks or expanded_blocks or inline_html_blocks or inline_blocks
    )
    about_text = re.sub(r"(?i)^about the project[:\s-]*", "", about_text).strip(" |;,-")
    return about_text


def _extract_key_information_value_from_page(page: Page, label_name: str, page_text: str) -> str:
    try:
        blocks = _safe_block_text(page, "section:has(h2:has-text('Key information'))", limit=80)
        if not blocks:
            blocks = _safe_block_text(page, "div:has(h2:has-text('Key information'))", limit=80)
        if blocks:
            lines = _visible_lines_from_text("\n".join(blocks))
            value = extract_key_information_value(label_name, ["Key information", *lines])
            if value:
                return value
    except Exception:  # noqa: BLE001
        pass

    return extract_key_information_value(label_name, _visible_lines_from_text(page_text))


def parse_project_page(page: Page, url: str, *, convert_prices_numeric: bool, convert_sqft_numeric: bool) -> dict[str, Any]:
    """Return a normalized project record with blank-safe fields."""
    try:
        page_text = page.locator("body").inner_text(timeout=1_500)
    except PlaywrightError:
        page_text = ""
    page_text = page_text or ""
    page_title = clean_text(page.title())

    blocked_markers = (
        "403 error",
        "access denied",
        "forbidden",
        "request blocked",
        "verify you are human",
        "captcha",
    )
    combined_text = f"{page_title}\n{page_text}".lower()
    if any(marker in combined_text for marker in blocked_markers):
        raise ValueError(f"Source page appears blocked or inaccessible for {url}")

    meta = _extract_meta(page)
    json_docs = _extract_json_documents(page)
    structured_values = _structured_candidates(json_docs, meta)
    detail_result = _extract_detail_result(json_docs)

    record: dict[str, Any] = {field: "" for field in ALL_FIELDS}
    record["url"] = url

    for field_name, selectors in SCALAR_SELECTORS.items():
        dom_value = _first_non_empty_text(page, selectors)
        record[field_name] = _choose_scalar_value(field_name, dom_value, structured_values, page_text)

    record["project_name"] = record["project_name"] or clean_text(meta.get("og:title", "")) or page_title
    record["launch_price"] = _normalize_price(record["launch_price"], convert_prices_numeric)
    try:
        key_info_property_types = _extract_key_information_value_from_page(page, "Property types", page_text)
        record["property_type"] = flatten_text_to_csv_sentence(
            _split_property_type_values(key_info_property_types or detail_result.get("propertyTypes") or record["property_type"])
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract property_type for %s: %s", url, exc)

    try:
        key_info_ownership_type = _extract_key_information_value_from_page(page, "Ownership type", page_text)
        record["ownership_type"] = clean_text(key_info_ownership_type) or record["ownership_type"]
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract ownership_type for %s: %s", url, exc)

    try:
        key_info_delivery_date = _extract_key_information_value_from_page(page, "Delivery date", page_text)
        record["delivery_date"] = key_info_delivery_date or record["delivery_date"]
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract key information delivery date for %s: %s", url, exc)

    try:
        record["about_the_project"] = _extract_about_project(page, page_text, detail_result)
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract about_the_project for %s: %s", url, exc)
        record["about_the_project"] = format_about_project_text(detail_result.get("description"))

    brochure_candidates = _safe_attr_values(page, LINK_SELECTORS["brochure_url"], ["href"], limit=20)
    if not brochure_candidates:
        brochure_candidates = structured_values.get("brochure_url", [])
    record["brochure_url"] = _absolute_url(url, brochure_candidates[0]) if brochure_candidates else ""

    amenities = _safe_inner_text(page, LIST_SELECTORS["amenities"], limit=50)
    if not amenities:
        amenities = _extract_section_lines(page_text, "amenities")
    if not amenities and detail_result.get("amenities"):
        amenities = [item.get("name", "") for item in detail_result["amenities"] if isinstance(item, dict)]
    record["amenities"] = flatten_text_to_csv_sentence(amenities)

    try:
        key_info_payment_plan = _extract_key_information_value_from_page(page, "Payment plan", page_text)
        record["payment_plan"] = parse_payment_plan_cards(detail_result.get("paymentPlans") or [])
        if not record["payment_plan"]:
            record["payment_plan"] = _extract_payment_plan_from_lines(_visible_lines_from_text(page_text))
        if not record["payment_plan"]:
            record["payment_plan"] = clean_text(key_info_payment_plan)
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract payment_plan for %s: %s", url, exc)
        record["payment_plan"] = ""

    try:
        record["property_type_groups"] = extract_property_type_groups(_visible_lines_from_text(page_text), detail_result)
        if not record["property_type"] and record["property_type_groups"]:
            record["property_type"] = flatten_text_to_csv_sentence(
                [group["property_type"] for group in record["property_type_groups"]]
            )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract property_type_groups for %s: %s", url, exc)
        record["property_type_groups"] = _fallback_property_type_groups(
            _split_property_type_values(detail_result.get("propertyTypes") or record["property_type"])
        )

    try:
        record["masterplan_image_url"] = extract_masterplan_image_url(
            base_url=url,
            detail_result=detail_result,
            page=page,
        )
    except Exception as exc:  # noqa: BLE001
        LOGGER.warning("Failed to extract masterplan_image_url for %s: %s", url, exc)
        record["masterplan_image_url"] = ""

    gallery_urls = [
        _absolute_url(url, value)
        for value in _safe_attr_values(page, LIST_SELECTORS["gallery_image_urls"], ["src", "data-src", "srcset"], limit=60)
    ]
    floorplan_urls = [
        _absolute_url(url, value)
        for value in _safe_attr_values(page, LIST_SELECTORS["floorplan_image_urls"], ["src", "data-src", "srcset"], limit=60)
    ]

    if not any(gallery_urls):
        gallery_urls = [_absolute_url(url, value) for value in structured_values.get("gallery_image_urls", [])]

    record["gallery_image_urls"] = dedupe_keep_order([value for value in gallery_urls if value])
    record["floorplan_image_urls"] = dedupe_keep_order([value for value in floorplan_urls if value])

    unit_blocks = _collect_candidate_blocks(page, page_text)
    for bedroom_count in range(1, 5):
        price_text, sqft_text = _extract_unit_text(unit_blocks, bedroom_count)
        record[f"{bedroom_count}_bed_price"] = _normalize_price(price_text, convert_prices_numeric)
        sqft_minimum, sqft_maximum = _normalize_sqft_parts(sqft_text, convert_sqft_numeric)
        record[f"{bedroom_count}_bed_sqft_min"] = sqft_minimum
        record[f"{bedroom_count}_bed_sqft_max"] = sqft_maximum

    return record
