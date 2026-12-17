"""Controlled tests for document roles and Bedrock eligibility classification."""

from types import SimpleNamespace
from unittest import TestCase

from backend.assessment.e6_documents import classify_objects, eligibility_summary


BUCKET = {"bucket_arn": "arn:aws:s3:::fixture-bucket", "exclusions": ["private/"]}


def classify(objects, *, kb_type="VECTOR", parser=None, source_config=None):
    return classify_objects(SimpleNamespace(scan_id="fixture-scan"), BUCKET, objects,
                            kb_type=kb_type, source_config=source_config or {},
                            ingestion=parser or {})


class DocumentClassificationTests(TestCase):
    def test_custom_kb_classifies_standard_formats_case_insensitively(self):
        rows = classify({"guide.PDF": {"Size": 12}, "tables.xlsx": {"Size": 12},
                         "records.csv": {"Size": 12}, "notes.md": {"Size": 12}})
        self.assertEqual([row["eligibility"] for row in rows], ["eligible"] * 4)
        self.assertEqual([row["format"] for row in rows], ["PDF", "MD", "CSV", "XLSX"])
        self.assertTrue(all(row["document_ref"].startswith("doc-") for row in rows))

    def test_unknown_unsupported_and_auxiliary_objects_stay_distinct(self):
        rows = classify({"readme": {"Size": 8}, "archive.zip": {"Size": 9},
                         "guide.pdf.metadata.json": {"Size": 3}, "orphan.access.json": {"Size": 4}})
        by_format = {row["format"]: row for row in rows}
        self.assertEqual(by_format[None]["eligibility"], "unknown")
        self.assertEqual(by_format["ZIP"]["eligibility"], "unsupported")
        sidecars = [row for row in rows if row["object_role"] == "auxiliary"]
        self.assertEqual(len(sidecars), 1)
        self.assertFalse(sidecars[0]["sidecar_for_present_document"])
        self.assertEqual(by_format["JSON"]["eligibility"], "unsupported")

    def test_sidecar_is_linked_only_to_an_exact_present_document_key(self):
        rows = classify({"guide.pdf": {"Size": 12}, "guide.pdf.metadata.json": {"Size": 3}})
        sidecar, = [row for row in rows if row["object_role"] == "auxiliary"]
        self.assertTrue(sidecar["sidecar_for_present_document"])
        self.assertEqual(next(row for row in rows if row["format"] == "PDF")["eligibility"], "eligible")

    def test_images_require_observed_parser_for_custom_kb(self):
        plain = classify({"chart.png": {"Size": 12}})
        self.assertEqual(plain[0]["eligibility"], "unknown")
        for strategy in ("BEDROCK_DATA_AUTOMATION", "BEDROCK_FOUNDATION_MODEL"):
            with self.subTest(strategy=strategy):
                parsed = classify({"chart.png": {"Size": 12}}, parser={"parsingConfiguration": {
                    "parsingStrategy": strategy}})
                self.assertEqual(parsed[0]["eligibility"], "eligible")

    def test_managed_images_follow_observed_indexing_configuration(self):
        unknown = classify({"chart.png": {"Size": 12}}, kb_type="MANAGED")
        enabled = classify({"chart.png": {"Size": 12}}, kb_type="MANAGED",
                           source_config={"visual_content_indexing_enabled": True,
                                          "managed_source_config_observed": True, "max_file_size_mb": 500})
        disabled = classify({"chart.png": {"Size": 12}}, kb_type="MANAGED",
                            source_config={"visual_content_indexing_enabled": False})
        self.assertEqual(unknown[0]["eligibility"], "unknown")
        self.assertEqual(enabled[0]["eligibility"], "eligible")
        self.assertEqual(disabled[0]["eligibility"], "unsupported")

    def test_size_limit_distinguishes_zero_from_unobserved_size(self):
        rows = classify({"empty.pdf": {"Size": 0}, "missing-size.pdf": {},
                         "large.pdf": {"Size": 50 * 1024 * 1024 + 1}})
        self.assertEqual([row["eligibility"] for row in rows], ["eligible", "unsupported", "unknown"])
        self.assertEqual([row["reason_code"] for row in rows],
                         ["SUPPORTED_DOCUMENT_FORMAT", "FILE_SIZE_LIMIT_EXCEEDED", "FILE_SIZE_NOT_OBSERVED"])

    def test_excluded_prefix_is_not_counted_as_a_document(self):
        rows = classify({"private/secret.pdf": {"Size": 12}, "docs/open.pdf": {"Size": 12}})
        excluded = next(row for row in rows if row["format"] == "PDF" and row["object_role"] == "excluded")
        self.assertEqual(excluded["eligibility"], "excluded")
        summary = eligibility_summary(rows, listing_complete=True, filters_resolved=True)
        self.assertEqual(summary["eligible_document_count"], 1)
        self.assertEqual(summary["excluded_object_count"], 1)

    def test_incomplete_listing_and_unknown_eligibility_suppress_complete_coverage(self):
        rows = classify({"guide.pdf": {"Size": 12}, "without-extension": {"Size": 12}})
        partial = eligibility_summary(rows, listing_complete=False, filters_resolved=True)
        unresolved = eligibility_summary(rows, listing_complete=True, filters_resolved=False)
        unknown = eligibility_summary(rows, listing_complete=True, filters_resolved=True)
        self.assertFalse(partial["eligibility_complete"])
        self.assertFalse(unresolved["eligibility_complete"])
        self.assertFalse(unknown["eligibility_complete"])
        self.assertIsNone(partial["eligible_document_count"])
        self.assertEqual(unknown["unknown_eligibility_count"], 1)

    def test_document_count_is_zero_only_when_listing_is_complete(self):
        self.assertEqual(eligibility_summary([], listing_complete=True, filters_resolved=True)[
            "eligible_document_count"], 0)
        self.assertIsNone(eligibility_summary([], listing_complete=False, filters_resolved=True)[
            "eligible_document_count"])


if __name__ == "__main__":
    import unittest

    unittest.main()
