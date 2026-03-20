from normalizers import (
    clean_mojibake_text,
    flatten_text_to_csv_sentence,
    format_about_project_text,
    parse_price_to_number,
    parse_sqft_range,
)


def test_parse_price_and_sqft_helpers() -> None:
    assert parse_price_to_number("1.6M AED") == 1_600_000
    assert parse_price_to_number("AED 850,000") == 850_000
    assert parse_sqft_range("781 - 945 sqft") == (781.0, 945.0)
    assert parse_sqft_range("781 sqft") == (781.0, 781.0)


def test_flatten_text_to_csv_sentence() -> None:
    assert (
        flatten_text_to_csv_sentence(["Line one", "Line two", "Bullet A", "Bullet B"])
        == "Line one, Line two, Bullet A, Bullet B"
    )


def test_flatten_text_to_csv_sentence_normalizes_html_and_punctuation() -> None:
    value = "<p>Paragraph one.</p><ul><li>Bullet A</li><li>Bullet B</li></ul>\nParagraph two"

    assert flatten_text_to_csv_sentence(value) == "Paragraph one, Bullet A, Bullet B, Paragraph two"


def test_clean_mojibake_text_normalizes_common_artifacts() -> None:
    assert clean_mojibake_text("Damacâ€™s masterplan Â image") == "Damac's masterplan  image"


def test_format_about_project_text_keeps_sections_readable() -> None:
    value = """
    <h3>Damac Islands Prime Location</h3>
    <p>Damacâ€™s waterfront setting offers calm, connected living.</p>
    <ul>
      <li>Major Road Proximity: Easy access to Emirates Road</li>
      <li>Strategic Positioning: Near key Dubai destinations</li>
    </ul>
    <h3>Amenities</h3>
    <p>Residents enjoy premium leisure facilities.</p>
    """

    assert format_about_project_text(value) == (
        "Damac Islands Prime Location:\n"
        "Damac's waterfront setting offers calm, connected living.\n"
        "- Major Road Proximity: Easy access to Emirates Road\n"
        "- Strategic Positioning: Near key Dubai destinations\n\n"
        "Amenities:\n"
        "Residents enjoy premium leisure facilities."
    )


def test_format_about_project_text_attaches_heading_to_bullets() -> None:
    value = """
    <h3>Key Features</h3>
    <ul>
      <li>Waterfront Restaurants</li>
      <li>Swimming Pools</li>
    </ul>
    """

    assert format_about_project_text(value) == "Key Features:\n- Waterfront Restaurants\n- Swimming Pools"


def test_format_about_project_text_preserves_plain_text_paragraph_breaks() -> None:
    value = """
    Aurea is perfectly positioned along the scenic waterfront.

    Prime Location:
    - Close to marina promenade
    - Easy access to Downtown Dubai

    Amenities and Facilities:
    Infinity pools and wellness spaces.
    """

    assert format_about_project_text(value) == (
        "Aurea is perfectly positioned along the scenic waterfront.\n\n"
        "Prime Location:\n"
        "- Close to marina promenade\n"
        "- Easy access to Downtown Dubai\n\n"
        "Amenities and Facilities:\n"
        "Infinity pools and wellness spaces."
    )
