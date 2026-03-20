import json

import pytest

import extractor as extractor_module
from extractor import ExtractionOptions, PropertyFinderExtractor


VALID_URL = "https://www.propertyfinder.ae/en/new-projects/example-project"


class BlankLaunchError(Exception):
    pass


class CloseError(Exception):
    pass


class _FakePage:
    status_code = 200

    def goto(self, url: str, *, wait_until: str, timeout: int) -> None:
        class _Response:
            def __init__(self, status: int) -> None:
                self.status = status

        return _Response(self.status_code)

    def wait_for_load_state(self, state: str, *, timeout: int) -> None:
        return None

    def wait_for_timeout(self, timeout: int) -> None:
        return None

    def close(self) -> None:
        raise CloseError()


class _FakeContext:
    def new_page(self) -> _FakePage:
        return _FakePage()

    def close(self) -> None:
        raise CloseError()


class _FakeBrowser:
    def new_context(self) -> _FakeContext:
        return _FakeContext()

    def close(self) -> None:
        raise CloseError()


class _FakeChromium:
    def launch(self, *, headless: bool) -> _FakeBrowser:
        return _FakeBrowser()


class _FakePlaywright:
    chromium = _FakeChromium()


class _FakeSyncPlaywright:
    def __enter__(self) -> _FakePlaywright:
        return _FakePlaywright()

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class _FailingChromium:
    def launch(self, *, headless: bool) -> _FakeBrowser:
        raise BlankLaunchError()


class _FailingPlaywright:
    chromium = _FailingChromium()


class _FailingSyncPlaywright:
    def __enter__(self) -> _FailingPlaywright:
        return _FailingPlaywright()

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


class _ForbiddenContext:
    def new_page(self) -> _FakePage:
        page = _FakePage()
        page.status_code = 403
        return page

    def close(self) -> None:
        return None


class _ForbiddenBrowser:
    def new_context(self) -> _ForbiddenContext:
        return _ForbiddenContext()

    def close(self) -> None:
        return None


class _ForbiddenChromium:
    def launch(self, *, headless: bool) -> _ForbiddenBrowser:
        return _ForbiddenBrowser()


class _ForbiddenPlaywright:
    chromium = _ForbiddenChromium()


class _ForbiddenSyncPlaywright:
    def __enter__(self) -> _ForbiddenPlaywright:
        return _ForbiddenPlaywright()

    def __exit__(self, exc_type, exc, tb) -> bool:
        return False


def test_extract_many_keeps_results_when_close_operations_fail(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extractor_module, "sync_playwright", lambda: _FakeSyncPlaywright())
    monkeypatch.setattr(
        extractor_module,
        "parse_project_page",
        lambda page, url, **kwargs: {"url": url, "project_name": "Example Project"},
    )

    extractor = PropertyFinderExtractor(ExtractionOptions(polite_delay_seconds=0))
    results, failures = extractor.extract_many([VALID_URL])

    assert failures == []
    assert results == [{"url": VALID_URL, "project_name": "Example Project"}]


def test_extract_one_surfaces_blank_browser_launch_errors(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extractor_module, "sync_playwright", lambda: _FailingSyncPlaywright())

    extractor = PropertyFinderExtractor()

    with pytest.raises(RuntimeError, match=r"Failed to initialize browser: BlankLaunchError"):
        extractor.extract_one(VALID_URL)


def test_extract_many_marks_http_error_pages_as_failures(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(extractor_module, "sync_playwright", lambda: _ForbiddenSyncPlaywright())

    extractor = PropertyFinderExtractor(ExtractionOptions(polite_delay_seconds=0))
    results, failures = extractor.extract_many([VALID_URL])

    assert results == []
    assert len(failures) == 1
    assert "HTTP 403" in failures[0]["error"]


def test_extract_one_prefers_http_page_data(monkeypatch: pytest.MonkeyPatch) -> None:
    detail_result = {
        "location": {"name": "Greencrest", "fullName": "Dubai, Dubai Hills Estate, Greencrest"},
        "developer": {"name": "Emaar Properties"},
        "startingPrice": 1584888,
        "deliveryDate": "2029-06-30T11:32:00Z",
        "description": "<p>Line one.</p><p>Line two</p><ul><li>Bullet A</li><li>Bullet B</li></ul>",
        "propertyTypes": ["apartment"],
        "amenities": [{"name": "Indoor Swimming Pool"}, {"name": "Gymnasium"}],
        "masterPlan": {"image": "https://example.com/masterplan.webp"},
        "paymentPlans": [
            {
                "name": "Option 2",
                "phases": [
                    {"label": "down_payment", "value": 20},
                    {"label": "during_construction", "value": 40},
                    {"label": "handover", "value": 40},
                ],
            },
            {
                "name": "Option 1",
                "isDefault": True,
                "phases": [
                    {"label": "down_payment", "value": 10},
                    {"label": "during_construction", "value": 70},
                    {"label": "handover", "value": 20},
                ],
            }
        ],
        "brochureUrl": "https://example.com/brochure.pdf",
        "images": [{"source": "https://example.com/gallery.webp"}],
        "units": [
            {
                "units": [
                    {
                        "list": [
                            {
                                "bedrooms": 1,
                                "startingPrice": 1584888,
                                "areaFrom": 781,
                                "areaTo": 847,
                                "layouts": [{"floorPlans": ["https://example.com/floorplan.webp"]}],
                            }
                        ]
                    }
                ]
            }
        ],
    }
    html = (
        "<html><head>"
        "<meta property=\"og:title\" content=\"Greencrest\"/>"
        f"<script id=\"__NEXT_DATA__\" type=\"application/json\">{json.dumps({'props': {'pageProps': {'detailResult': detail_result}}})}</script>"
        "</head><body>"
        "<section>"
        "<h2>Key information</h2>"
        "<div>Delivery date</div>"
        "<div>June 2030</div>"
        "<div>Ownership type</div>"
        "<div>Freehold</div>"
        "</section>"
        "<section>"
        "<h2>Payment plan</h2>"
        "<div>10%</div>"
        "<div>Down payment</div>"
        "<div>At sales launch</div>"
        "<div>70%</div>"
        "<div>During construction</div>"
        "<div>20%</div>"
        "<div>On handover</div>"
        "</section>"
        "</body></html>"
    )

    class _Response:
        text = html

        def raise_for_status(self) -> None:
            return None

    def _fake_get(url: str, headers: dict[str, str], timeout: float) -> _Response:
        return _Response()

    def _unexpected_playwright() -> None:
        raise AssertionError("Playwright should not be used when HTTP data is available")

    monkeypatch.setattr(extractor_module.requests, "get", _fake_get)
    monkeypatch.setattr(extractor_module, "sync_playwright", _unexpected_playwright)

    extractor = PropertyFinderExtractor()
    record = extractor.extract_one(VALID_URL)

    assert record["project_name"] == "Greencrest"
    assert record["developer"] == "Emaar Properties"
    assert record["launch_price"] == "AED 1,584,888"
    assert record["delivery_date"] == "June 2030"
    assert record["ownership_type"] == "Freehold"
    assert record["about_the_project"] == "Line one.\n\nLine two\n\n- Bullet A\n- Bullet B"
    assert record["amenities"] == "Indoor Swimming Pool, Gymnasium"
    assert record["payment_plan"] == "10% Down payment, 70% During construction, 20% On handover"
    assert record["masterplan_image_url"] == "https://example.com/masterplan.webp"
    assert record["1_bed_sqft_min"] == "781 sqft"
    assert record["gallery_image_urls"] == ["https://example.com/gallery.webp"]


def test_extract_one_uses_http_payment_plan_text_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    detail_result = {
        "location": {"name": "Serro", "fullName": "Dubai, The Heights Country Club & Wellness, Serro"},
        "developer": {"name": "Emaar Properties"},
        "startingPrice": 6850000,
        "deliveryDate": "2030-03-31T00:00:00Z",
        "description": "<p>Serro description</p>",
        "propertyTypes": ["villa"],
        "amenities": [],
        "paymentPlans": [],
        "images": [],
        "units": [],
    }
    html = (
        "<html><head>"
        "<meta property=\"og:title\" content=\"Serro\"/>"
        f"<script id=\"__NEXT_DATA__\" type=\"application/json\">{json.dumps({'props': {'pageProps': {'detailResult': detail_result}}})}</script>"
        "</head><body>"
        "<section>"
        "<h2>Payment plan</h2>"
        "<div>10%</div>"
        "<div>Down payment</div>"
        "<div>At sales launch</div>"
        "<div>70%</div>"
        "<div>During construction</div>"
        "<div>20%</div>"
        "<div>On handover</div>"
        "</section>"
        "</body></html>"
    )

    class _Response:
        text = html

        def raise_for_status(self) -> None:
            return None

    def _fake_get(url: str, headers: dict[str, str], timeout: float) -> _Response:
        return _Response()

    monkeypatch.setattr(extractor_module.requests, "get", _fake_get)
    monkeypatch.setattr(
        extractor_module,
        "sync_playwright",
        lambda: (_ for _ in ()).throw(AssertionError("Playwright should not be used when HTTP data is available")),
    )

    extractor = PropertyFinderExtractor()
    record = extractor.extract_one(VALID_URL)

    assert record["payment_plan"] == "10% Down payment, 70% During construction, 20% On handover"


def test_extract_one_uses_http_masterplan_section_fallback(monkeypatch: pytest.MonkeyPatch) -> None:
    detail_result = {
        "location": {"name": "Serro", "fullName": "Dubai, The Heights Country Club & Wellness, Serro"},
        "developer": {"name": "Emaar Properties"},
        "startingPrice": 6850000,
        "deliveryDate": "2030-03-31T00:00:00Z",
        "description": "<p>Serro description</p>",
        "propertyTypes": ["villa"],
        "amenities": [],
        "paymentPlans": [],
        "images": [],
        "units": [],
    }
    html = (
        "<html><head>"
        "<meta property=\"og:title\" content=\"Serro\"/>"
        f"<script id=\"__NEXT_DATA__\" type=\"application/json\">{json.dumps({'props': {'pageProps': {'detailResult': detail_result}}})}</script>"
        "</head><body>"
        "<section>"
        "<h2>Masterplan</h2>"
        "<img src=\"https://example.com/masterplan-section.webp\" />"
        "</section>"
        "</body></html>"
    )

    class _Response:
        text = html

        def raise_for_status(self) -> None:
            return None

    def _fake_get(url: str, headers: dict[str, str], timeout: float) -> _Response:
        return _Response()

    monkeypatch.setattr(extractor_module.requests, "get", _fake_get)
    monkeypatch.setattr(
        extractor_module,
        "sync_playwright",
        lambda: (_ for _ in ()).throw(AssertionError("Playwright should not be used when HTTP data is available")),
    )

    extractor = PropertyFinderExtractor()
    record = extractor.extract_one(VALID_URL)

    assert record["masterplan_image_url"] == "https://example.com/masterplan-section.webp"


def test_extract_one_builds_property_type_groups_from_grouped_units(monkeypatch: pytest.MonkeyPatch) -> None:
    detail_result = {
        "location": {"name": "Example Heights", "fullName": "Dubai, Example Heights"},
        "developer": {"name": "Example Developer"},
        "startingPrice": 2500000,
        "deliveryDate": "2030-06-30T00:00:00Z",
        "description": "<p>Example description</p>",
        "propertyTypes": ["townhouse", "villa"],
        "amenities": [],
        "paymentPlans": [],
        "images": [],
        "units": [
            {
                "units": [
                    {
                        "propertyType": "townhouse",
                        "list": [
                            {"bedrooms": 4, "startingPrice": 2500000, "areaFrom": 2282, "areaTo": 2282, "layouts": []},
                            {"bedrooms": 5, "startingPrice": 4400000, "areaFrom": 3388, "areaTo": 3388, "layouts": []},
                        ],
                    },
                    {
                        "propertyType": "villa",
                        "list": [
                            {"bedrooms": 6, "startingPrice": 15000000, "areaFrom": 11000, "areaTo": 11000, "layouts": []},
                            {"bedrooms": 7, "startingPrice": 24000000, "areaFrom": 17591, "areaTo": 17591, "layouts": []},
                        ],
                    },
                ]
            }
        ],
    }
    html = (
        "<html><head>"
        "<meta property=\"og:title\" content=\"Example Heights\"/>"
        f"<script id=\"__NEXT_DATA__\" type=\"application/json\">{json.dumps({'props': {'pageProps': {'detailResult': detail_result}}})}</script>"
        "</head><body>"
        "<section>"
        "<h2>Key information</h2>"
        "<div>Delivery date</div>"
        "<div>June 2030</div>"
        "<div>Payment plan</div>"
        "<div>20/40/40</div>"
        "<div>Property types</div>"
        "<div>Townhouse, Villa</div>"
        "</section>"
        "<section>"
        "<h2>Units</h2>"
        "<div>from developer</div>"
        "<div>TOWNHOUSE</div>"
        "<div>4 Beds | from 2.5M AED | 2282-2282 sqft</div>"
        "<div>5 Beds | from 4.4M AED | 3388-3388 sqft</div>"
        "<div>VILLA</div>"
        "<div>6 Beds | from 15M AED | 11000-11000 sqft</div>"
        "<div>7 Beds | from 24M AED | 17591-17591 sqft</div>"
        "</section>"
        "</body></html>"
    )

    class _Response:
        text = html

        def raise_for_status(self) -> None:
            return None

    def _fake_get(url: str, headers: dict[str, str], timeout: float) -> _Response:
        return _Response()

    monkeypatch.setattr(extractor_module.requests, "get", _fake_get)
    monkeypatch.setattr(
        extractor_module,
        "sync_playwright",
        lambda: (_ for _ in ()).throw(AssertionError("Playwright should not be used when HTTP data is available")),
    )

    extractor = PropertyFinderExtractor()
    record = extractor.extract_one(VALID_URL)

    assert record["delivery_date"] == "June 2030"
    assert record["payment_plan"] == "20/40/40"
    assert record["property_type"] == "Townhouse, Villa"
    assert record["property_type_groups"] == [
        {"property_type": "Townhouse", "area": "2282-3388", "price": "2.5-4.4", "size": "4,5 BHK"},
        {"property_type": "Villa", "area": "11000-17591", "price": "15-24", "size": "6,7 BHK"},
    ]
