
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from integration import app
from openbb_core.provider.utils.errors import EmptyDataError


class ProviderErrorTests(unittest.TestCase):
    def test_native_provider_empty_data_retains_failure_reason(self) -> None:
        path = next(path for path in app.openapi()["paths"] if path.endswith("/sec/risk_factors"))
        with (
            patch(
                "openbb_sec.models.sec_risk_factors.SecRiskFactorsFetcher.extract_data",
                side_effect=EmptyDataError("No Risk Factors section found for UL."),
            ) as extract_data,
            TestClient(app) as client,
        ):
            response = client.get(path, params={"symbol": "UL"})

        extract_data.assert_awaited_once()
        self.assertEqual(response.status_code, 404)
        self.assertIn("No Risk Factors section found for UL.", response.json()["detail"])
