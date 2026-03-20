"""Helpers for cleaning and normalizing scraped values."""

from __future__ import annotations

import html
import re
from html.parser import HTMLParser
from typing import Any, Optional


PRICE_NUMBER_PATTERN = re.compile(r"(?i)(\d[\d,]*(?:\.\d+)?)\s*([KMB])?")
SQFT_NUMBER_PATTERN = re.compile(r"(\d[\d,]*(?:\.\d+)?)")

MOJIBAKE_REPLACEMENTS = {
    "â€™": "'",
    "â€˜": "'",
    "â€œ": '"',
    "â€\x9d": '"',
    "â€\x93": "-",
    "â€“": "-",
    "â€”": "-",
    "â€¦": "...",
    "Â ": " ",
    "Â": "",
}


def clean_text(value: object) -> str:
    """Collapse whitespace and decode HTML entities."""
    if value is None:
        return ""

    text = html.unescape(str(value))
    text = clean_mojibake_text(text)
    text = text.replace("\xa0", " ")
    text = re.sub(r"[\u200b-\u200d\ufeff]", "", text)
    text = re.sub(r"\s+", " ", text)
    return text.strip()


def clean_mojibake_text(value: object) -> str:
    if value is None:
        return ""

    text = str(value)
    for source, target in MOJIBAKE_REPLACEMENTS.items():
        text = text.replace(source, target)
    return text


def flatten_text_to_csv_sentence(text_or_list: Any) -> str:
    """Flatten mixed text/list/html content into one comma-separated sentence."""
    parts = _flatten_sentence_parts(text_or_list)
    if not parts:
        return ""

    joined = ", ".join(parts)
    joined = re.sub(r"\s*,\s*", ", ", joined)
    joined = re.sub(r"(,\s*){2,}", ", ", joined)
    joined = re.sub(r"\s{2,}", " ", joined)
    joined = re.sub(r"[,:;.\s]+$", "", joined)
    return joined.strip()


def format_about_project_text(blocks: Any) -> str:
    sections = _about_sections_from_value(blocks)
    if not sections:
        return ""

    formatted_sections: list[str] = []
    seen: set[str] = set()
    for section in sections:
        heading = _normalize_about_heading(section.get("heading", ""))
        paragraphs = [
            normalized
            for part in section.get("paragraphs", [])
            if (normalized := _normalize_about_paragraph(part))
        ]
        bullets = [
            normalized
            for part in section.get("bullets", [])
            if (normalized := _normalize_about_bullet(part))
        ]

        body_parts: list[str] = []
        if paragraphs:
            body_parts.append("\n\n".join(paragraphs))
        if bullets:
            body_parts.append("\n".join(f"- {bullet}" for bullet in bullets))

        if heading and body_parts:
            section_text = f"{heading}\n" + "\n".join(body_parts)
        elif heading:
            section_text = heading
        else:
            section_text = "\n\n".join(body_parts)

        section_text = re.sub(r"\n{3,}", "\n\n", section_text).strip()
        if not section_text:
            continue

        lowered = section_text.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        formatted_sections.append(section_text)

    return "\n\n".join(formatted_sections)


def _flatten_sentence_parts(value: Any) -> list[str]:
    if value is None:
        return []

    if isinstance(value, dict):
        if "name" in value:
            return _flatten_sentence_parts(value["name"])
        if "text" in value:
            return _flatten_sentence_parts(value["text"])
        return []

    if isinstance(value, (list, tuple, set)):
        output: list[str] = []
        for item in value:
            output.extend(_flatten_sentence_parts(item))
        return output

    raw_text = html.unescape(str(value))
    if not raw_text.strip():
        return []

    text = re.sub(r"(?i)<br\s*/?>", "\n", raw_text)
    text = re.sub(r"(?i)</?(?:p|div|section|article|ul|ol|li|h[1-6])[^>]*>", "\n", text)
    text = re.sub(r"<[^>]+>", " ", text)
    text = text.replace("\r", "\n").replace("\t", "\n")
    text = re.sub(r"[•▪◦●·]", "\n", text)

    normalized_lines: list[str] = []
    for line in text.split("\n"):
        cleaned_line = clean_text(line)
        cleaned_line = re.sub(r"^[\-\*\u2022\u2023\u25e6\u2043\u2219]+\s*", "", cleaned_line)
        cleaned_line = re.sub(r"\s*[,;:]\s*", ", ", cleaned_line)
        sentence_parts = re.split(r"(?<=[.!?])\s+(?=[A-Z0-9])", cleaned_line)
        for sentence_part in sentence_parts:
            sentence_part = re.sub(r"(,\s*){2,}", ", ", sentence_part)
            sentence_part = re.sub(r"[,:;.\s]+$", "", sentence_part).strip()
            if sentence_part:
                normalized_lines.append(sentence_part)

    deduped_lines: list[str] = []
    seen: set[str] = set()
    for line in normalized_lines:
        lowered = line.lower()
        if lowered in seen:
            continue
        seen.add(lowered)
        deduped_lines.append(line)

    return deduped_lines


def _about_sections_from_value(value: Any) -> list[dict[str, list[str] | str]]:
    if value is None:
        return []

    if isinstance(value, dict):
        if "description" in value:
            return _about_sections_from_value(value["description"])
        if "text" in value:
            return _about_sections_from_value(value["text"])
        return []

    if isinstance(value, (list, tuple, set)):
        sections: list[dict[str, list[str] | str]] = []
        for item in value:
            sections.extend(_about_sections_from_value(item))
        return sections

    raw_text = html.unescape(str(value))
    if not raw_text.strip():
        return []

    if "<" in raw_text and ">" in raw_text:
        parser = _AboutProjectFormatter()
        parser.feed(raw_text)
        parser.close()
        return parser.sections

    return _plain_text_about_sections(raw_text)


def _plain_text_about_sections(text: str) -> list[dict[str, list[str] | str]]:
    normalized = clean_mojibake_text(text).replace("\r", "\n")
    normalized = re.sub(r"\s*\|\s*", "\n\n", normalized)
    normalized = re.sub(r"[•▪◦●·]", "\n- ", normalized)
    sections: list[dict[str, list[str] | str]] = []
    current: dict[str, list[str] | str] = {"heading": "", "paragraphs": [], "bullets": []}

    for raw_line in normalized.split("\n"):
        line = clean_text(raw_line)
        if not line:
            continue

        if re.match(r"^[\-\*\u2022]\s*", line):
            current["bullets"].append(re.sub(r"^[\-\*\u2022]\s*", "", line))
            continue

        if _is_about_heading_candidate(line):
            if current["heading"] or current["paragraphs"] or current["bullets"]:
                sections.append(current)
            current = {"heading": re.sub(r":+\s*$", "", line), "paragraphs": [], "bullets": []}
            continue

        current["paragraphs"].append(line)

    if current["heading"] or current["paragraphs"] or current["bullets"]:
        sections.append(current)
    return sections


class _AboutProjectFormatter(HTMLParser):
    def __init__(self) -> None:
        super().__init__()
        self.sections: list[dict[str, list[str] | str]] = []
        self.current = {"heading": "", "paragraphs": [], "bullets": []}
        self._buffer: list[str] = []
        self._mode = "paragraph"

    def handle_starttag(self, tag: str, attrs: list[tuple[str, str | None]]) -> None:
        lowered = tag.lower()
        if lowered == "br":
            self._flush_buffer()
            return

        if lowered in {"h1", "h2", "h3", "h4", "h5", "h6"}:
            self._flush_buffer()
            if self._has_current_content():
                self._push_current()
            self.current = {"heading": "", "paragraphs": [], "bullets": []}
            self._mode = "heading"
            return

        if lowered == "li":
            self._flush_buffer()
            self._mode = "bullet"
            return

        if lowered in {"p", "div", "section", "article", "ul", "ol"}:
            self._flush_buffer()
            self._mode = "paragraph"

    def handle_endtag(self, tag: str) -> None:
        lowered = tag.lower()
        if lowered in {"h1", "h2", "h3", "h4", "h5", "h6", "li", "p", "div", "section", "article"}:
            self._flush_buffer()
        if lowered in {"ul", "ol"} and self._has_current_content():
            self._flush_buffer()

    def handle_data(self, data: str) -> None:
        cleaned = clean_mojibake_text(data)
        if cleaned:
            self._buffer.append(cleaned)

    def close(self) -> None:
        self._flush_buffer()
        if self._has_current_content():
            self._push_current()
        super().close()

    def _flush_buffer(self) -> None:
        text = clean_text(" ".join(self._buffer))
        self._buffer = []
        if not text:
            return

        if self._mode == "heading":
            self.current["heading"] = text
            self._mode = "paragraph"
            return

        if self._mode == "bullet":
            self.current["bullets"].append(text)
            self._mode = "paragraph"
            return

        self.current["paragraphs"].append(text)

    def _has_current_content(self) -> bool:
        return bool(self.current["heading"] or self.current["paragraphs"] or self.current["bullets"])

    def _push_current(self) -> None:
        self.sections.append(
            {
                "heading": str(self.current["heading"]),
                "paragraphs": list(self.current["paragraphs"]),
                "bullets": list(self.current["bullets"]),
            }
        )


ABOUT_SECTION_KEYWORDS = {
    "prime location",
    "location highlights",
    "location",
    "amenities",
    "amenities and facilities",
    "community amenities",
    "community highlights",
    "investment potential",
    "connectivity",
    "nearby attractions",
    "architectural design and interiors",
    "design features",
    "housing options",
    "unique features",
    "delivery date and starting price",
    "services & amenities in the community",
    "benefits of living",
    "benefits of damac islands living",
    "lifestyle and community living",
    "transport links",
}


def _normalize_about_heading(value: object) -> str:
    heading = clean_text(value)
    if not heading:
        return ""
    heading = re.sub(r"[|,;.\-\s]+$", "", heading)
    if not heading.endswith(":"):
        heading = f"{heading}:"
    return heading


def _normalize_about_paragraph(value: object) -> str:
    paragraph = clean_text(value)
    if not paragraph:
        return ""
    paragraph = re.sub(r"\s*,\s*", ", ", paragraph)
    paragraph = re.sub(r"(,\s*){2,}", ", ", paragraph)
    paragraph = re.sub(r"\s{2,}", " ", paragraph)
    paragraph = re.sub(r"[|,;\s]+$", "", paragraph)
    return paragraph.strip()


def _normalize_about_bullet(value: object) -> str:
    bullet = clean_text(value)
    if not bullet:
        return ""
    bullet = re.sub(r"^[\-\*\u2022\u2023\u25e6\u2043\u2219]+\s*", "", bullet)
    bullet = re.sub(r"\s*,\s*", ", ", bullet)
    bullet = re.sub(r"(,\s*){2,}", ", ", bullet)
    bullet = re.sub(r"\s{2,}", " ", bullet)
    bullet = re.sub(r"[|,;\s]+$", "", bullet)
    return bullet.strip()


def _is_about_heading_candidate(line: str) -> bool:
    normalized = clean_text(line)
    if not normalized:
        return False

    if normalized.endswith(":"):
        return True

    lowered = re.sub(r":+\s*$", "", normalized).lower()
    if lowered in ABOUT_SECTION_KEYWORDS:
        return True

    if len(normalized) > 60 or len(normalized.split()) > 8:
        return False
    if re.search(r"[.!?]$", normalized):
        return False

    words = re.findall(r"[A-Za-z][A-Za-z&'/\-]*", normalized)
    if not words:
        return False
    title_like_count = sum(1 for word in words if word[:1].isupper())
    return title_like_count >= max(1, len(words) - 1)


def parse_price_to_number(text: str) -> Optional[int]:
    """Convert values like '1.6M AED' into an integer."""
    cleaned = clean_text(text)
    if not cleaned:
        return None

    match = PRICE_NUMBER_PATTERN.search(cleaned)
    if not match:
        return None

    raw_number = match.group(1).replace(",", "")
    suffix = (match.group(2) or "").upper()
    try:
        value = float(raw_number)
    except ValueError:
        return None

    has_currency = bool(re.search(r"(?i)\bAED\b|د\.?\s*إ\.?", cleaned))

    multiplier = 1
    if suffix == "B":
        multiplier = 1_000_000_000
    elif suffix == "M":
        multiplier = 1_000_000
    elif suffix == "K":
        multiplier = 1_000

    if not has_currency and not suffix and value < 1000:
        return None

    return int(round(value * multiplier))


def parse_sqft_range(text: str) -> tuple[Optional[float], Optional[float]]:
    """Extract a min/max sqft range from a free-text string."""
    cleaned = clean_text(text)
    if not cleaned:
        return None, None

    matches = [m.replace(",", "") for m in SQFT_NUMBER_PATTERN.findall(cleaned)]
    if not matches:
        return None, None

    values: list[float] = []
    for raw in matches:
        try:
            values.append(float(raw))
        except ValueError:
            continue

    if not values:
        return None, None

    if len(values) == 1:
        return values[0], values[0]

    return min(values), max(values)


def split_sqft_text(text: str) -> tuple[str, str]:
    """Return sqft range as text fragments while keeping units when possible."""
    cleaned = clean_text(text)
    if not cleaned:
        return "", ""

    matches = SQFT_NUMBER_PATTERN.findall(cleaned)
    if not matches:
        return "", ""

    suffix = " sqft" if re.search(r"sq\.?\s*ft|sqft|ft2|ft²", cleaned, re.IGNORECASE) else ""
    values = [match.replace(",", "") for match in matches]

    if len(values) == 1:
        value = f"{values[0]}{suffix}".strip()
        return value, value

    minimum = f"{values[0]}{suffix}".strip()
    maximum = f"{values[1]}{suffix}".strip()
    return minimum, maximum


def format_optional_number(value: Optional[float | int]) -> Optional[int | float]:
    """Cast whole-number floats to ints for cleaner exports."""
    if value is None:
        return None
    if isinstance(value, float) and value.is_integer():
        return int(value)
    return value
