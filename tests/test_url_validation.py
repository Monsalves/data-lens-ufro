"""Exercise URL policy through the public output contract with synthetic E6 evidence."""

import json
from urllib.parse import quote

from backend.recommendations.mcp_output import validate_output
from test_mcp_output_validation import SOURCES, SOURCE_ID, SOURCE_URL, _Base


class OutputUrlTests(_Base):
    def test_technical_prose_and_service_principals_survive_hydration(self):
        for text in (
            "El principal es bedrock.amazonaws.com.",
            "Principal de servicio: `s3.amazonaws.com`, con acceso restringido.",
            "Revisar (logs.amazonaws.com) y bedrock.amazonaws.com antes de delegar.",
            "¿Usa logs.amazonaws.com?",
            "Revisar **s3.amazonaws.com** y el principal\u00a0bedrock.amazonaws.com.",
            "Usar aws:SourceArn, aws:SourceAccount y aws:ResourceAccount.",
            "Revisar s3:GetObject, logs:PutLogEvents y bedrock:StartIngestionJob.",
            "Exigir HTTPS en vez de HTTP, incluso con HTTP/2 y TLS 1.2.",
            "Comprueba policy.json, AWS::IAM::Role y com.amazonaws.us-east-1.s3.",
        ):
            with self.subTest(text=text):
                items, _, _ = validate_output(self.payload(self.item(finding=text)),
                                              self.adapted, SOURCES, self.report)
                self.assertEqual(items[0]["finding"], text)
                self.assertEqual(items[0]["practices"], [SOURCES[SOURCE_ID]])

    def test_service_principal_does_not_exempt_the_rest_of_a_link_or_field(self):
        for value in (
            "https://bedrock.amazonaws.com", "//s3.amazonaws.com", "logs.amazonaws.com/api",
            "s3.amazonaws.com:443", "s3.amazonaws.com?item=1", "s3.amazonaws.com#section",
            "prefix.s3.amazonaws.com", "s3.amazonaws.com.example.org", "unknown-service.amazonaws.com",
            "[guía](bedrock.amazonaws.com)", "bedrock.amazonaws.com y " + SOURCE_URL,
            "[documento]:\n s3.amazonaws.com", "<logs.amazonaws.com>",
            "docs.aws.amazon.com y s3.amazonaws.com",
            "s3%2Eamazonaws%2Ecom", "s3.amazon\u200baws.com", "ｓ３．ａｍａｚｏｎａｗｓ．ｃｏｍ",
        ):
            with self.subTest(value=value):
                error = self.reject(self.payload(self.item(), self.item(finding=value)))
                self.assertEqual(error.field, "$.recommendations[1].finding")
                self.assertNotIn(value, json.dumps(error.detail()))

    def test_links_in_prose_are_rejected_even_with_valid_source_ids(self):
        for value in (
            SOURCE_URL, "docs.aws.amazon.com/s3/latest/userguide/Welcome.html",
            "www.example.org", "example.org", "example.org/guide", "//example.org/path", "https://localhost/private",
            "[fuente](https://example.org/guide)", "[fuente](//example.org/guide)",
            "[fuente](example.org)", "[fuente](guide.html)", "docs.aws.amazon.com",
            "example.xyz", "https:\\\\example.invalid\\guia", "https://docs。aws。amazon。com",
            "<https://example.org/guide>", "![esquema](https://example.org/image.png)",
        ):
            with self.subTest(value=value):
                error = self.reject(self.payload(self.item(action=value)))
                self.assertEqual(error.field, "$.recommendations[0].action")
                self.assertNotIn(value, json.dumps(error.detail()))

    def test_normalization_for_detection_does_not_echo_encoded_values(self):
        url = "https://example.org/hidden-probe"
        encoded = quote(url, safe="")
        for value in (
            encoded, quote(encoded, safe=""), "https：／／example.org/hidden-probe",
            "[fuente](https&#58;&#47;&#47;example.org/hidden-probe)",
            "https:\u200b//example.org/hidden-probe", "s3.amazonaws.com%2Fhidden-probe",
        ):
            with self.subTest(value=value):
                error = self.reject(self.payload(self.item(reason=value)))
                self.assertEqual(error.field, "$.recommendations[0].reason")
                self.assertNotIn("hidden-probe", json.dumps(error.detail()))

    def test_privacy_remains_terminal_even_when_a_service_principal_is_present(self):
        for value in ("https://10.0.0.1/private-probe", "s3://private-probe/object",
                      "file:/etc/private-probe", "http://10.0.0.1.", "http://[fd12::42]/private-probe",
                      "169.254.169.254./latest/meta-data/", "10.0.0.1./private-probe",
                      "http%253A%252F%252Fhost.internal%252Fprivate-probe",
                      "https://s3.amazonaws.com/?password=private-probe"):
            with self.subTest(value=value):
                error = self.reject(self.payload(self.item(finding="s3.amazonaws.com y " + value)))
                self.assertEqual((error.code, error.field, error.retryable),
                                 ("SensitiveDataLeakBlocked", "$.recommendations[0].finding", False))
                self.assertNotIn("private-probe", json.dumps(error.detail()))

    def test_oversized_numeric_entity_does_not_escape_validation(self):
        error = self.reject(self.payload(self.item(reason="&#" + "9" * 5000 + ";")))
        self.assertEqual((error.code, error.field), ("InvalidRecommendationOutput", "$.recommendations[0].reason"))

    def test_bare_principal_cannot_replace_or_authorize_a_source(self):
        principal = "bedrock.amazonaws.com"
        for ids in ([], [principal], [SOURCE_ID, SOURCE_ID], ["src_unknown"]):
            with self.subTest(ids=ids):
                error = self.reject(self.payload(self.item(finding=principal, source_ids=ids)))
                self.assertEqual((error.code, error.field),
                                 ("InvalidRecommendationReferences", "$.recommendations[0].source_ids"))
        for url in (principal, "https://" + principal, "https://example.org/doc"):
            with self.subTest(url=url):
                invalid = {SOURCE_ID: {**SOURCES[SOURCE_ID], "url": url}}
                error = self.reject(self.payload(self.item(finding=principal)), invalid)
                self.assertEqual((error.code, error.field),
                                 ("InvalidRecommendationSources", "$.recommendations[0].source_ids"))
