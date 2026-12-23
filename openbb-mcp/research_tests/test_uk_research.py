# The pinned OpenBB image uses the standard-library unittest runner.

from __future__ import annotations

import hashlib
import json
import unittest
from datetime import date
from io import BytesIO
from unittest.mock import patch
from zipfile import ZIP_DEFLATED, ZipFile

from fastapi import HTTPException
from fastapi.testclient import TestClient
from integration import app
from openpyxl import Workbook
from uk_research import (
    BOE_FAILURE,
    BOE_LATEST_URL,
    ISHARES_FAILURE,
    ISHARES_PRODUCTS,
    parse_boe_latest_zip,
    parse_ishares_profile_html,
)


def _workbook(first_date: date | str = date(2026, 10, 9), second_date: date | str = date(2026, 10, 12)) -> bytes:
    workbook = Workbook()
    forward = workbook.create_sheet("2. fwd curve")
    forward.append(("Years:", 1, 5))
    forward.append((first_date, 0, -0.1))
    forward.append((second_date, 0.1, -0.2))
    spot = workbook.create_sheet("4. spot curve")
    spot.append(("Years:", 1, 5))
    spot.append((first_date, 0, -0.05))
    spot.append((second_date, 0.2, -0.15))
    output = BytesIO()
    workbook.save(output)
    workbook.close()
    return output.getvalue()


def _boe_archive(workbook: bytes | None = None) -> bytes:
    output = BytesIO()
    with ZipFile(output, "w", ZIP_DEFLATED) as archive:
        for curve_type in ("nominal", "real"):
            archive.writestr(f"{curve_type}_curve.xlsx", workbook or _workbook())
    return output.getvalue()


def _ishares_html(ticker: str = "IGLT") -> bytes:
    isin = ISHARES_PRODUCTS[ticker]["isin"]
    objects = [
        {"label": "ISIN", "value": isin},
        {"label": "ISIN", "value": ["US0378331005"]},
        {
            "label": "Total Expense Ratio",
            "asOfLabel": "Total Expense Ratio as of",
            "value": 0.07,
            "formattedValue": "0.07",
            "formattedAsOfDate": None,
        },
        {"label": "Total Expense Ratio", "value": 0.07, "formattedValue": "0.07%", "formattedAsOfDate": None},
        {"label": "Effective Duration", "value": 7.01, "formattedValue": "7.01", "formattedAsOfDate": "12/Oct/2026"},
        {
            "label": "Weighted Avg Maturity",
            "value": 10.2,
            "formattedValue": "10.20",
            "formattedAsOfDate": "12/Oct/2026",
        },
        {
            "label": "Average Yield to Maturity",
            "value": 5.2,
            "formattedValue": "5.20%",
            "formattedAsOfDate": "12/Oct/2026",
        },
        {
            "label": "12 Month Trailing Dividend Distribution Yield",
            "value": 4.5,
            "formattedValue": "4.50%",
            "formattedAsOfDate": "12/Oct/2026",
        },
        {"label": "Number of Holdings", "value": 71, "formattedValue": "71", "formattedAsOfDate": "12/Oct/2026"},
        {
            "label": "",
            "asOfLabel": "NAV as of",
            "value": 9.46,
            "prefix": "GBP ",
            "formattedValue": "9.46",
            "formattedAsOfDate": "12/Oct/2026",
        },
    ]
    html = "<title>iShares gilt fund</title>" + "".join(f"<script>{json.dumps(item)}</script>" for item in objects)
    return html.encode()


class BoeResearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)
        self.source = {**parse_boe_latest_zip(_boe_archive()), "retrieved_at_utc": "2026-10-13T10:00:00Z"}

    def test_curve_defaults_to_latest_actual_date(self) -> None:
        with patch("uk_research.fetch_boe_data", return_value=self.source):
            response = self.client.get(
                "/research/boe_curve", params={"curve_type": "nominal", "metric": "fitted_zero_coupon_spot_rate"}
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["metadata"]["observation_date"], "2026-10-12")
        self.assertEqual(body["metadata"]["source_url"], BOE_LATEST_URL)
        self.assertEqual(body["metadata"]["source_hash"], self.source["source_hash"])
        self.assertEqual(body["metadata"]["retrieved_at_utc"], "2026-10-13T10:00:00Z")
        self.assertEqual(body["metadata"]["conventions"]["normalized_rate_unit"], "decimal_per_annum")
        self.assertEqual(
            [(row["rate_percent"], row["rate_decimal"]) for row in body["rows"]], [(0.2, 0.002), (-0.15, -0.0015)]
        )
        self.assertNotIn("raw_bytes", body)

    def test_explicit_actual_date_preserves_zero_and_negative_rates(self) -> None:
        with patch("uk_research.fetch_boe_data", return_value=self.source):
            response = self.client.get(
                "/research/boe_curve",
                params={
                    "curve_type": "nominal",
                    "metric": "fitted_zero_coupon_spot_rate",
                    "observation_date": "2026-10-09",
                },
            )

        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["metadata"]["observation_date"], "2026-10-09")
        self.assertEqual(
            [(row["rate_percent"], row["rate_decimal"]) for row in body["rows"]], [(0.0, 0.0), (-0.05, -0.0005)]
        )

    def test_explicit_missing_date_is_not_nearest_matched(self) -> None:
        with patch("uk_research.fetch_boe_data", return_value=self.source):
            response = self.client.get(
                "/research/boe_curve",
                params={
                    "curve_type": "nominal",
                    "metric": "fitted_zero_coupon_spot_rate",
                    "observation_date": "2026-10-11",
                },
            )

        self.assertEqual(response.status_code, 404)
        self.assertEqual(response.json()["detail"]["requested_date"], "2026-10-11")
        self.assertEqual(response.json()["detail"]["available_observation_dates"], ["2026-10-09", "2026-10-12"])

    def test_malformed_boe_archive_is_rejected_as_upstream_error(self) -> None:
        with self.assertRaises(HTTPException) as caught:
            parse_boe_latest_zip(b"not a zip")
        self.assertEqual(caught.exception.status_code, 502)

    def test_workbook_without_declared_dimensions_is_rejected_as_upstream_error(self) -> None:
        workbook = Workbook(write_only=True)
        for title in ("2. fwd curve", "4. spot curve"):
            workbook.create_sheet(title).append(("Years:", 1, 5))
        output = BytesIO()
        workbook.save(output)
        with self.assertRaises(HTTPException) as caught:
            parse_boe_latest_zip(_boe_archive(output.getvalue()))
        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(caught.exception.detail, BOE_FAILURE)

    def test_date_prefix_in_malformed_text_is_not_an_observation_date(self) -> None:
        raw = _boe_archive(_workbook("2026-10-09-not-a-date", "2026-10-12-not-a-date"))
        with self.assertRaises(HTTPException) as caught:
            parse_boe_latest_zip(raw)
        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(caught.exception.detail, BOE_FAILURE)


class IsharesResearchTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(app)

    def test_profile_keeps_metric_dates_and_unknown_ter_date_separate(self) -> None:
        raw = _ishares_html("IGLS")
        result = parse_ishares_profile_html(raw, "IGLS")
        ter = next(item for item in result["metrics"] if item["metric"] == "total_expense_ratio")
        ytm = next(item for item in result["metrics"] if item["metric"] == "weighted_average_ytm")

        self.assertEqual(result["instrument_id"], {"type": "ISIN", "value": "IE00B4WXJK79"})
        self.assertIsNone(ter["observation_date"])
        self.assertEqual(ytm["observation_date"], "2026-10-12")
        self.assertEqual(result["observation_dates"], ["2026-10-12"])
        self.assertEqual(result["source_hash"], hashlib.sha256(raw).hexdigest())
        self.assertEqual(result["source_url"], ISHARES_PRODUCTS["IGLS"]["url"])
        self.assertNotIn("raw_bytes", result)

        with patch(
            "uk_research.fetch_ishares_data", return_value={**result, "retrieved_at_utc": "2026-10-13T10:00:00Z"}
        ):
            response = self.client.get("/research/ishares_profile", params={"ticker": "IGLS"})

        self.assertEqual(response.status_code, 200)
        metadata = response.json()["metadata"]
        self.assertEqual(metadata["source_url"], result["source_url"])
        self.assertEqual(metadata["source_hash"], result["source_hash"])
        self.assertEqual(metadata["retrieved_at_utc"], "2026-10-13T10:00:00Z")
        self.assertIsNone(
            next(item for item in response.json()["metrics"] if item["metric"] == "total_expense_ratio")[
                "observation_date"
            ]
        )

    def test_issuer_isin_mismatch_and_malformed_page_are_rejected(self) -> None:
        wrong_isin = _ishares_html().replace(ISHARES_PRODUCTS["IGLT"]["isin"].encode(), b"IE00B4WXJK79")
        with self.assertRaises(HTTPException) as caught:
            parse_ishares_profile_html(wrong_isin, "IGLT")
        self.assertEqual(caught.exception.status_code, 502)
        self.assertEqual(caught.exception.detail, ISHARES_FAILURE)
        with self.assertRaises(HTTPException) as caught:
            parse_ishares_profile_html(b"<html>not an issuer profile</html>", "IGLT")
        self.assertEqual(caught.exception.status_code, 502)
        malformed_value = _ishares_html().replace(b'"value": 0.07', b'"value": true')
        with self.assertRaises(HTTPException):
            parse_ishares_profile_html(malformed_value, "IGLT")

    def test_repeated_fact_keeps_the_copy_with_its_unit(self) -> None:
        result = parse_ishares_profile_html(_ishares_html(), "IGLT")
        ter = next(item for item in result["metrics"] if item["metric"] == "total_expense_ratio")
        self.assertEqual(ter["upstream_formatted_value"], "0.07%")

    def test_repeated_facts_that_disagree_are_rejected(self) -> None:
        conflicting = _ishares_html().replace(b'"value": 0.07', b'"value": 0.08', 1)
        with self.assertRaises(HTTPException) as caught:
            parse_ishares_profile_html(conflicting, "IGLT")
        self.assertEqual(caught.exception.status_code, 502)

    def test_profile_route_has_stable_openapi_and_mcp_names(self) -> None:
        paths = app.openapi()["paths"]
        for route, name in (
            ("/research/boe_curve", "research_boe_curve"),
            ("/research/ishares_profile", "research_ishares_profile"),
        ):
            operation = paths[route]["get"]
            self.assertEqual(operation["operationId"], name)
            self.assertEqual(operation["mcp_config"]["name"], name)

    def test_source_failure_is_visible_as_bad_gateway(self) -> None:
        with patch(
            "uk_research.fetch_ishares_data", side_effect=HTTPException(status_code=502, detail=ISHARES_FAILURE)
        ):
            response = self.client.get("/research/ishares_profile", params={"ticker": "IGLT"})

        self.assertEqual(response.status_code, 502)
        self.assertEqual(response.json()["detail"], ISHARES_FAILURE)


if __name__ == "__main__":
    unittest.main()
