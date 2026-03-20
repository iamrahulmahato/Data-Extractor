
# Property Finder UAE New-Project Extractor

Local Streamlit app for extracting selected fields from multiple Property Finder UAE new-project URLs that the user is authorized to process.

The app is intentionally modular:

- `app.py`: Streamlit UI
- `extractor.py`: Playwright loading and retry flow
- `parsers.py`: selectors and parsing logic
- `normalizers.py`: text, price, and sqft helpers
- `exporters.py`: DataFrame shaping, export, and optional image downloads
- `utils.py`: shared helpers and URL validation
- `tests/test_normalizers.py`: sample parser test

## Compliance Notes

- Paste only URLs you are authorized to access and process.
- This app accepts only user-supplied Property Finder UAE new-project URLs.
- The code does not implement bypasses for logins, rate limits, CAPTCHAs, anti-bot protections, or access controls.
- If the source layout or terms change, update the selectors and continue only in a compliant way.

## Setup

1. Create and activate a Python 3.11 virtual environment.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
```

2. Install the dependencies.

```powershell
pip install -r requirements.txt
```

3. Install the Playwright browser used by the extractor.

```powershell
python -m playwright install chromium
```

4. Run the Streamlit app.

```powershell
streamlit run app.py
```

5. Open the local Streamlit URL shown in your terminal, paste one URL per line, choose fields, and click `Extract Data`.

## Example Input

```text
https://www.propertyfinder.ae/en/new-projects/example-project-1
https://www.propertyfinder.ae/en/new-projects/example-project-2
```

## Example Output Shapes

One row per project:

```text
url,project_name,developer,launch_price,1_bed_price,1_bed_sqft_min,1_bed_sqft_max,amenities
https://...,Example Project,Example Dev,1600000,1900000,781,945,Pool|Gym|Kids Play Area
```

One row per unit type:

```text
url,project_name,unit_type,price,sqft_min,sqft_max,developer,amenities
https://...,Example Project,1 bed,1900000,781,945,Example Dev,Pool|Gym|Kids Play Area
https://...,Example Project,2 bed,2600000,1210,1480,Example Dev,Pool|Gym|Kids Play Area
```

## Where To Edit Selectors

If the site layout changes, update the centralized selector lists in [parsers.py](/C:/Users/iamra/Desktop/tool/parsers.py):

- `SCALAR_SELECTORS`
- `LIST_SELECTORS`
- `LINK_SELECTORS`
- `UNIT_SECTION_SELECTORS`
- `LINE_PATTERNS`

Those constants are near the top of the file and are the first place to edit before changing extraction logic.

## Notes On Extraction Behavior

- Missing values stay blank by default.
- Prices can optionally be converted from text like `1.6M AED` to `1600000`.
- Sqft ranges can optionally be converted from text like `781 - 945 sqft` to numeric min/max values.
- Multi-value fields such as amenities and image URLs can be joined with `|`.
- If image download is enabled, files are saved under `outputs/downloaded_images/<project-slug>/`.

## Running The Sample Test

```powershell
pytest tests/test_normalizers.py -q
```

## Sample Test Function

The sample test lives in [tests/test_normalizers.py](/C:/Users/iamra/Desktop/tool/tests/test_normalizers.py) and checks both price and sqft parsing helpers.
