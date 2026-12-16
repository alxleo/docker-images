from __future__ import annotations

import math
import re
from datetime import UTC, date, datetime
from hashlib import sha256
from html import unescape
from io import BytesIO
from typing import TYPE_CHECKING, Any, Literal, NoReturn, cast
from zipfile import BadZipFile, ZipFile

import httpx
from fastapi import APIRouter, HTTPException
from openpyxl import load_workbook
from pydantic import BaseModel, ConfigDict, JsonValue, StrictFloat, StrictInt, TypeAdapter, ValidationError

if TYPE_CHECKING:
    from openpyxl.worksheet._read_only import ReadOnlyWorksheet

BOE_LATEST_URL ="https://www.bankofengland.co.uk/-/media/boe/files/statistics/yield-curves/latest-yield-curve-data.zip"
ISHARES_PRODUCTS = {
    "IGLT": {
        "url": "https://www.ishares.com/uk/individual/en/products/251806/iglt?siteEntryPassthrough=true&switchLocale=y",
        "isin": "IE00B1FZSB30",
    },
    "IGLS": {
        "url": "https://www.ishares.com/uk/individual/en/products/251804/"
        "ishares-uk-gilts-05yr-ucits-etf?siteEntryPassthrough=true&switchLocale=y",
        "isin": "IE00B4WXJK79",
    },
}

MAX_BOE_DOWNLOAD_BYTES = 25_000_000
MAX_BOE_ARCHIVE_MEMBERS = 8
MAX_BOE_MEMBER_BYTES = 5_000_000
MAX_BOE_UNCOMPRESSED_BYTES = 12_000_000
MAX_BOE_XLSX_MEMBERS = 100
MAX_BOE_XLSX_MEMBER_BYTES = 5_000_000
MAX_BOE_XLSX_UNCOMPRESSED_BYTES = 12_000_000
MAX_BOE_ROWS = 10_000
MAX_BOE_SHEET_COLUMNS = 300
MAX_BOE_SHEET_ROWS = 2_000
BOE_HEADER_ROWS = 12
MAX_ISHARES_DOWNLOAD_BYTES = 5_000_000
BOE_FAILURE = "Bank of England data was unavailable or malformed"
ISHARES_FAILURE = "iShares data was unavailable or malformed"

CurveType = Literal["nominal", "real"]
CurveMetric = Literal["fitted_zero_coupon_spot_rate", "instantaneous_forward_rate"]

router = APIRouter()


class IssuerLeaf(BaseModel):
    model_config = ConfigDict(extra="ignore", strict=True)

    label: str | None = None
    value: JsonValue
    formattedAsOfDate: str | None = None
    formattedValue: JsonValue = None
    asOfLabel: str | None = None
    prefix: str | None = None


_BOE_NUMBER_ADAPTER = TypeAdapter(StrictInt | StrictFloat)
_BOE_DATE_ADAPTER = TypeAdapter(date | datetime | None)
_JSON_OBJECT_ADAPTER = TypeAdapter(dict[str, JsonValue])
_ISSUER_LEAF_ADAPTER = TypeAdapter(list[IssuerLeaf])
_ISSUER_NUMBER_ADAPTER = TypeAdapter(StrictInt | StrictFloat)
_ISSUER_INTEGER_ADAPTER = TypeAdapter(StrictInt)


def _boe_failure() -> NoReturn:
    raise HTTPException(status_code=502, detail=BOE_FAILURE)


def _ishares_failure() -> NoReturn:
    raise HTTPException(status_code=502, detail=ISHARES_FAILURE)


@router.get(
    "/boe_curve",
    operation_id="research_boe_curve",
    openapi_extra={"mcp_config": {"name": "research_boe_curve"}},
    summary="Read one Bank of England fitted gilt curve",
)
def research_boe_curve(
    curve_type: CurveType, metric: CurveMetric, observation_date: date | None = None
) -> dict[str, Any]:
    source = fetch_boe_data()

    matching = [row for row in source["rows"] if row["curve_type"] == curve_type and row["metric"] == metric]
    available_dates = sorted({row["observation_date"] for row in matching})
    if not available_dates:
        raise HTTPException(status_code=502, detail="Bank of England response contains no observations for this curve")

    requested = observation_date.isoformat() if observation_date else available_dates[-1]
    if requested not in available_dates:
        raise HTTPException(
            status_code=404,
            detail={
                "message": "No exact Bank of England observation exists for the requested date",
                "requested_date": requested,
                "available_observation_dates": available_dates,
            },
        )

    rows = [row for row in matching if row["observation_date"] == requested]
    return {
        "rows": rows,
        "metadata": {
            "provider": source["provider"],
            "dataset": source["dataset"],
            "source_url": source["source_url"],
            "source_hash": source["source_hash"],
            "retrieved_at_utc": source["retrieved_at_utc"],
            "curve_type": curve_type,
            "metric": metric,
            "observation_date": requested,
            "workbook": source["workbooks"][curve_type],
            "conventions": source["conventions"],
        },
    }


@router.get(
    "/ishares_profile",
    operation_id="research_ishares_profile",
    openapi_extra={"mcp_config": {"name": "research_ishares_profile"}},
    summary="Read dated issuer-reported IGLT or IGLS characteristics",
)
def research_ishares_profile(ticker: Literal["IGLT", "IGLS"]) -> dict[str, Any]:
    source = fetch_ishares_data(ticker)

    return {
        "ticker": source["ticker"],
        "instrument_id": source["instrument_id"],
        "fund_name": source["fund_name"],
        "metrics": source["metrics"],
        "metadata": {
            "provider": source["provider"],
            "dataset": source["dataset"],
            "source_url": source["source_url"],
            "source_hash": source["source_hash"],
            "retrieved_at_utc": source["retrieved_at_utc"],
            "observation_dates": source["observation_dates"],
            "conventions": source["conventions"],
        },
    }


def fetch_boe_data() -> dict[str, Any]:
    try:
        with (
            httpx.Client(
                timeout=httpx.Timeout(20.0, connect=10.0),
                follow_redirects=True,
                max_redirects=5,
                headers={"User-Agent": "mcp-openbb/uk-public-research"},
            ) as client,
            client.stream("GET", BOE_LATEST_URL) as response,
        ):
            response.raise_for_status()
            raw = _read_limited_response(response, MAX_BOE_DOWNLOAD_BYTES, BOE_FAILURE)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=BOE_FAILURE) from exc

    retrieved_at = _retrieved_at_utc()
    return {**parse_boe_latest_zip(raw), "retrieved_at_utc": retrieved_at}


def fetch_ishares_data(ticker: str) -> dict[str, Any]:
    configured = ISHARES_PRODUCTS.get(ticker)
    if configured is None:
        raise HTTPException(status_code=422, detail="ticker must be IGLT or IGLS")

    try:
        with (
            httpx.Client(
                timeout=httpx.Timeout(20.0, connect=10.0),
                follow_redirects=True,
                max_redirects=5,
                headers={"User-Agent": "mcp-openbb/uk-public-research"},
            ) as client,
            client.stream("GET", configured["url"]) as response,
        ):
            response.raise_for_status()
            raw = _read_limited_response(response, MAX_ISHARES_DOWNLOAD_BYTES, ISHARES_FAILURE)
    except httpx.HTTPError as exc:
        raise HTTPException(status_code=502, detail=ISHARES_FAILURE) from exc

    retrieved_at = _retrieved_at_utc()
    return {**parse_ishares_profile_html(raw, ticker), "retrieved_at_utc": retrieved_at}


def _read_limited_response(response: httpx.Response, max_bytes: int, failure_detail: str) -> bytes:
    content_length = response.headers.get("content-length")
    if content_length is not None:
        try:
            if int(content_length) > max_bytes:
                raise HTTPException(status_code=502, detail=failure_detail)
        except ValueError as exc:
            raise HTTPException(status_code=502, detail=failure_detail) from exc

    chunks: list[bytes] = []
    size = 0
    for chunk in response.iter_bytes():
        size += len(chunk)
        if size > max_bytes:
            raise HTTPException(status_code=502, detail=failure_detail)
        chunks.append(chunk)
    return b"".join(chunks)


def parse_boe_latest_zip(raw: bytes) -> dict[str, Any]:
    if len(raw) > MAX_BOE_DOWNLOAD_BYTES:
        _boe_failure()
    try:
        archive = ZipFile(BytesIO(raw))
    except BadZipFile as exc:
        raise HTTPException(status_code=502, detail=BOE_FAILURE) from exc

    with archive:
        members = [item for item in archive.infolist() if not item.is_dir()]
        if len(members) > MAX_BOE_ARCHIVE_MEMBERS:
            _boe_failure()
        if sum(item.file_size for item in members) > MAX_BOE_UNCOMPRESSED_BYTES:
            _boe_failure()
        for item in members:
            if item.flag_bits & 0x1:
                _boe_failure()
            if item.file_size > MAX_BOE_MEMBER_BYTES:
                _boe_failure()
            if "/" in item.filename or "\\" in item.filename:
                _boe_failure()

        selected: dict[str, bytes] = {}
        selected_size = 0
        for curve_type in ("nominal", "real"):
            matches = [
                item
                for item in members
                if curve_type in item.filename.casefold() and item.filename.casefold().endswith(".xlsx")
            ]
            if len(matches) != 1:
                _boe_failure()
            workbook_raw = archive.read(matches[0])
            selected_size += _check_xlsx_archive(workbook_raw)
            if selected_size > MAX_BOE_XLSX_UNCOMPRESSED_BYTES:
                _boe_failure()
            selected[curve_type] = workbook_raw

    rows: list[dict[str, Any]] = []
    workbook_names: dict[str, str] = {}
    for curve_type, workbook_raw in selected.items():
        workbook_names[curve_type] = next(
            item.filename
            for item in members
            if curve_type in item.filename.casefold() and item.filename.casefold().endswith(".xlsx")
        )
        rows.extend(_parse_boe_workbook(workbook_raw, curve_type, max_rows=MAX_BOE_ROWS - len(rows)))

    if not rows:
        _boe_failure()
    return {
        "source_url": BOE_LATEST_URL,
        "source_hash": sha256(raw).hexdigest(),
        "provider": "Bank of England",
        "dataset": "UK yield curves: current-month nominal and real gilt curves",
        "observation_dates": sorted({row["observation_date"] for row in rows}),
        "publication_time": None,
        "workbooks": workbook_names,
        "rows": rows,
        "conventions": {
            "upstream_rate_unit": "percent_per_annum",
            "normalized_rate_unit": "decimal_per_annum",
            "compounding": "continuous",
            "forward_rate_definition": "instantaneous_forward_rate",
            "spot_rate_definition": "fitted_zero_coupon_spot_rate",
            "maturity_unit": "years",
            "individual_gilt_terms_included": False,
        },
    }


def _check_xlsx_archive(raw: bytes) -> int:
    try:
        with ZipFile(BytesIO(raw)) as archive:
            members = [item for item in archive.infolist() if not item.is_dir()]
            if len(members) > MAX_BOE_XLSX_MEMBERS:
                _boe_failure()
            total = 0
            for item in members:
                if item.flag_bits & 0x1:
                    _boe_failure()
                if item.file_size > MAX_BOE_XLSX_MEMBER_BYTES:
                    _boe_failure()
                total += item.file_size
                if total > MAX_BOE_XLSX_UNCOMPRESSED_BYTES:
                    _boe_failure()
            return total
    except BadZipFile as exc:
        raise HTTPException(status_code=502, detail=BOE_FAILURE) from exc


def _parse_boe_workbook(raw: bytes, curve_type: str, *, max_rows: int) -> list[dict[str, Any]]:
    try:
        workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True, keep_links=False)
    except Exception as exc:
        raise HTTPException(status_code=502, detail=BOE_FAILURE) from exc

    try:
        sheet_map = {"2. fwd curve": "instantaneous_forward_rate", "4. spot curve": "fitted_zero_coupon_spot_rate"}
        missing = set(sheet_map) - set(workbook.sheetnames)
        if missing:
            _boe_failure()

        output: list[dict[str, Any]] = []
        for sheet_name, metric in sheet_map.items():
            sheet = cast("ReadOnlyWorksheet", workbook[sheet_name])
            declared_rows, declared_columns = sheet.max_row, sheet.max_column
            sheet.reset_dimensions()
            sheet.calculate_dimension(force=True)
            rows, columns = sheet.max_row, sheet.max_column
            if declared_rows is None or declared_columns is None or rows is None or columns is None:
                _boe_failure()
            if rows > declared_rows or columns > declared_columns:
                _boe_failure()
            if columns > MAX_BOE_SHEET_COLUMNS or rows > MAX_BOE_SHEET_ROWS:
                _boe_failure()

            values = list(sheet.iter_rows(min_row=1, max_row=rows, min_col=1, max_col=columns, values_only=True))
            header_index = next(
                (
                    index
                    for index, row in enumerate(values[:BOE_HEADER_ROWS])
                    if row and str(row[0]).strip().casefold() == "years:"
                ),
                None,
            )
            if header_index is None:
                _boe_failure()
            maturities = [_boe_number(value) for value in values[header_index][1:]]
            if not any(value is not None for value in maturities):
                _boe_failure()

            dated_rows = 0
            for row in values[header_index + 1 :]:
                observation_date = _iso_date(row[0] if row else None)
                if observation_date is None:
                    continue
                dated_rows += 1
                for maturity, raw_rate in zip(maturities, row[1:], strict=False):
                    rate = _boe_number(raw_rate)
                    if maturity is None or rate is None:
                        continue
                    if not math.isfinite(maturity) or maturity <= 0 or not math.isfinite(rate):
                        _boe_failure()
                    if len(output) >= max_rows:
                        _boe_failure()
                    rate_percent = float(rate)
                    output.append(
                        {
                            "observation_date": observation_date,
                            "curve_type": curve_type,
                            "metric": metric,
                            "maturity_years": float(maturity),
                            "rate_percent": rate_percent,
                            "rate_decimal": rate_percent / 100.0,
                        }
                    )
            if not dated_rows:
                _boe_failure()
        return output
    finally:
        workbook.close()


def parse_ishares_profile_html(raw: bytes, ticker: str) -> dict[str, Any]:
    configured = ISHARES_PRODUCTS.get(ticker)
    if configured is None:
        raise HTTPException(status_code=422, detail="ticker must be IGLT or IGLS")
    if len(raw) > MAX_ISHARES_DOWNLOAD_BYTES:
        _ishares_failure()
    try:
        decoded = unescape(raw.decode("utf-8"))
    except UnicodeDecodeError as exc:
        raise HTTPException(status_code=502, detail=ISHARES_FAILURE) from exc

    definitions: list[tuple[str, str, str, Any]] = [
        ("total_expense_ratio", "Total Expense Ratio", "decimal_ratio", _percent_decimal),
        ("effective_duration", "Effective Duration", "years", _issuer_number),
        ("weighted_average_maturity", "Weighted Avg Maturity", "years", _issuer_number),
        ("weighted_average_ytm", "Average Yield to Maturity", "decimal_rate", _percent_decimal),
        (
            "trailing_12m_distribution_yield",
            "12 Month Trailing Dividend Distribution Yield",
            "decimal_rate",
            _percent_decimal,
        ),
        ("number_of_holdings", "Number of Holdings", "count", _issuer_integer),
    ]
    relevant_labels = ("ISIN", *(item[1] for item in definitions))
    raw_objects = _json_leaf_objects(decoded)
    selected_objects = [
        item for item in raw_objects if item.get("label") in relevant_labels or item.get("asOfLabel") == "NAV as of"
    ]
    try:
        objects = _ISSUER_LEAF_ADAPTER.validate_python(selected_objects, strict=True)
    except ValidationError as exc:
        raise HTTPException(status_code=502, detail=ISHARES_FAILURE) from exc

    expected_isin = configured["isin"]
    isin_objects = [item for item in objects if item.label == "ISIN" and item.value == expected_isin]
    if len(isin_objects) != 1:
        _ishares_failure()

    metrics: list[dict[str, Any]] = []
    for metric, label, unit, convert in definitions:
        item = _one_labelled_object(objects, label)
        value = convert(item.value)
        metrics.append(
            {
                "metric": metric,
                "value": value,
                "unit": unit,
                "observation_date": _ishares_date(item.formattedAsOfDate),
                "upstream_formatted_value": item.formattedValue,
            }
        )

    nav_candidates = [item for item in objects if item.asOfLabel == "NAV as of"]
    if len(nav_candidates) != 1:
        _ishares_failure()
    nav = nav_candidates[0]
    currency = (nav.prefix or "").strip()
    if not re.fullmatch(r"[A-Z]{3}", currency):
        _ishares_failure()
    nav_value = _issuer_number(nav.value)
    metrics.append(
        {
            "metric": "nav",
            "value": nav_value,
            "unit": currency,
            "observation_date": _ishares_date(nav.formattedAsOfDate),
            "upstream_formatted_value": nav.formattedValue,
        }
    )

    title_match = re.search(r"<title[^>]*>(.*?)</title>", decoded, re.IGNORECASE | re.DOTALL)
    return {
        "ticker": ticker,
        "source_url": configured["url"],
        "source_hash": sha256(raw).hexdigest(),
        "provider": "iShares by BlackRock",
        "dataset": "issuer fund profile",
        "instrument_id": {"type": "ISIN", "value": expected_isin},
        "fund_name": re.sub(r"\s+", " ", title_match.group(1)).strip() if title_match else None,
        "observation_dates": sorted(
            {item["observation_date"] for item in metrics if item["observation_date"] is not None}
        ),
        "publication_time": None,
        "metrics": metrics,
        "conventions": {
            "issuer_reported_characteristics": True,
            "normalized_percentage_unit": "decimal_ratio",
            "nav_is_not_market_price": True,
            "yield_metric": "weighted_average_portfolio_ytm",
            "duration_metric": "effective_duration",
        },
    }


def _json_leaf_objects(text: str) -> list[dict[str, JsonValue]]:
    objects: list[dict[str, JsonValue]] = []
    for match in re.finditer(r"\{[^{}]{1,20000}\}", text):
        candidate = match.group(0)
        if '"value"' not in candidate:
            continue
        try:
            item = _JSON_OBJECT_ADAPTER.validate_json(candidate)
        except ValidationError:
            continue
        objects.append(item)
    return objects


def _one_labelled_object(objects: list[IssuerLeaf], label: str) -> IssuerLeaf:
    # The page header repeats some facts without their unit; every copy must agree.
    matches = sorted((item for item in objects if item.label == label), key=lambda item: bool(item.asOfLabel))
    if not matches or any(
        (item.value, item.formattedAsOfDate) != (matches[0].value, matches[0].formattedAsOfDate) for item in matches
    ):
        _ishares_failure()
    return matches[0]


def _iso_date(value: Any) -> str | None:
    try:
        parsed = _BOE_DATE_ADAPTER.validate_python(value, strict=True)
    except ValidationError:
        return None
    if parsed is None:
        return None
    return parsed.strftime("%Y-%m-%d")


def _ishares_date(value: Any) -> str | None:
    if value in (None, ""):
        return None
    text = str(value).replace("/Sept/", "/Sep/")
    try:
        return datetime.strptime(text, "%d/%b/%Y").date().isoformat()
    except ValueError as exc:
        raise HTTPException(status_code=502, detail=ISHARES_FAILURE) from exc


def _boe_number(value: Any) -> int | float | None:
    try:
        return _BOE_NUMBER_ADAPTER.validate_python(value, strict=True)
    except ValidationError:
        return None


def _issuer_number(value: Any) -> float:
    try:
        number = _ISSUER_NUMBER_ADAPTER.validate_python(value, strict=True)
    except ValidationError as exc:
        raise HTTPException(status_code=502, detail=ISHARES_FAILURE) from exc
    if not math.isfinite(number):
        _ishares_failure()
    return float(number)


def _issuer_integer(value: Any) -> int:
    try:
        return _ISSUER_INTEGER_ADAPTER.validate_python(value, strict=True)
    except ValidationError as exc:
        raise HTTPException(status_code=502, detail=ISHARES_FAILURE) from exc


def _percent_decimal(value: Any) -> float:
    return _issuer_number(value) / 100.0


def _retrieved_at_utc() -> str:
    return datetime.now(UTC).isoformat(timespec="microseconds").replace("+00:00", "Z")
