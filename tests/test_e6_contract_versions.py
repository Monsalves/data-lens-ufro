"""Compatibility checks for the exact E6 contract versions."""

from copy import deepcopy
from unittest import TestCase

from pydantic import ValidationError

from backend.api.integration_schemas import E6Report
from backend.recommendations.evidence_adapter import adapt_e6_report
from test_e6_evidence import fixture_scan


class E6ContractVersionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        current, _ = fixture_scan("MANAGED")
        cls.current_report = deepcopy(current)
        cls.historical_report = deepcopy(current)
        cls.historical_report["schema_version"] = "1.0"
        cls.historical_report["catalog_version"] = "2026-11-28"
        cls.historical_report["scope"]["source_format"] = "PDF"

    def test_accepts_the_exact_historical_and_multiformat_pairs(self):
        historical = deepcopy(self.historical_report)
        self.assertEqual((historical["schema_version"], historical["catalog_version"]),
                         ("1.0", "2026-11-28"))
        E6Report.model_validate(historical)

        multiformat = deepcopy(historical)
        multiformat["schema_version"] = "1.1"
        multiformat["catalog_version"] = "2026-12-03"
        multiformat["scope"]["source_format"] = "MULTIFORMAT"
        E6Report.model_validate(multiformat)

    def test_rejects_mixed_or_unknown_version_pairs(self):
        invalid_pairs = (("1.0", "2026-12-03"), ("1.1", "2026-11-28"),
                         ("1.2", "2026-12-03"), ("1.1", "2099-01-01"))
        for schema, catalog in invalid_pairs:
            with self.subTest(schema=schema, catalog=catalog):
                report = deepcopy(self.historical_report)
                report["schema_version"] = schema
                report["catalog_version"] = catalog
                with self.assertRaises(ValidationError):
                    E6Report.model_validate(report)

    def test_recommendations_reject_legacy_e7_contract(self):
        legacy = {"schema_version": "6.1", "stage": "E7", "assessment": {"measurements": []}}
        with self.assertRaises(ValueError):
            adapt_e6_report(legacy)

    def test_recommendations_keep_historical_scope_and_accept_new_version(self):
        historical = deepcopy(self.historical_report)
        new = deepcopy(historical)
        new["schema_version"] = "1.1"
        new["catalog_version"] = "2026-12-03"
        new["scope"]["source_format"] = "MULTIFORMAT"

        old_case = adapt_e6_report(historical)
        new_case = adapt_e6_report(new)
        self.assertEqual(old_case.payload["source_contract"], "E6 v1.0")
        self.assertEqual(new_case.payload["source_contract"], "E6 v1.1")


if __name__ == "__main__":
    import unittest

    unittest.main()
