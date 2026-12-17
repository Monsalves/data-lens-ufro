from unittest import TestCase

from backend.api.integration_schemas import Recommendation, Recommendations
from backend.recommendations.presentation import present_recommendations, recommendation_display_map, resource_names


class RecommendationPresentationTests(TestCase):
    def test_prose_resolution_preserves_original_and_structured_references(self):
        resources = [{"resource_id": str(index), "name": None} for index in range(10)]
        resources[0]["name"] = "kb-atencion-clientes"
        resources[1]["resource_id"] = "recurso-sin-nombre"
        resources[9]["name"] = "bucket-documentos"
        before = "Revisar R-001 y R-010. Conservar R-999, R-0010, R-011, E-008 y M-014."
        after = "Revisar kb-atencion-clientes y bucket-documentos. Conservar R-999, R-0010, R-011, E-008 y M-014."
        evidence = {"indicator_key": "R-001", "value": "R-010", "evidence_refs": ["E-008"]}
        source = {"id": "src_R-001", "title": "Referencia R-001", "url": "https://docs.aws.amazon.com/R-001"}
        quote = {"passage_id": "psg_R-010", "text": "R-001"}
        item = Recommendation(
            id="rec-test", origin="ai", priority="medium", action=before, title=before, finding=before,
            reason=before, rationale=before, expected_benefit=before, measurement_refs=["M-014"], unit_refs=["U-001"],
            evidence_refs=["E-008"], resource_refs=["R-001"], practices=[source], limitations=[before],
            conditions=[before], prerequisites=[before], tradeoffs=[before], missing_context=[before],
            validation_steps=[before], alternatives=[{"action": before, "condition": before, "tradeoff": before}],
            claims=[{"text": before, "observation": evidence, "evidence_refs": ["E-008"]}],
            grounding={"observations": [evidence], "technical_claims": [{"statement": before, "quote": quote}],
                       "interpretations": [before], "conditions": [before], "limitations": [before]},
        )
        result = Recommendations(enabled=True, status="completed", items=[item],
                                 limitations=[before], no_recommendations_reason=source["url"] + " R-001 y R-002")
        original = result.model_dump()
        display = present_recommendations(result, resource_names(resources))
        self.assertEqual(result.model_dump(), original)
        self.assertEqual(display.limitations, [after])
        self.assertEqual(display.no_recommendations_reason, source["url"] + " kb-atencion-clientes y recurso-sin-nombre")
        shown = display.items[0].model_dump()
        for field in ("action", "title", "finding", "reason", "rationale", "expected_benefit"):
            self.assertEqual(shown[field], after, field)
        for field in ("limitations", "conditions", "prerequisites", "tradeoffs", "missing_context", "validation_steps"):
            self.assertEqual(shown[field], [after], field)
        self.assertEqual(shown["alternatives"], [{"action": after, "condition": after, "tradeoff": after}])
        self.assertEqual(shown["claims"], [{"text": after, "observation": evidence, "evidence_refs": ["E-008"]}])
        self.assertEqual(shown["grounding"]["technical_claims"], [{"statement": after, "quote": quote}])
        self.assertEqual(shown["grounding"]["observations"], [evidence])
        for field in ("interpretations", "conditions", "limitations"):
            self.assertEqual(shown["grounding"][field], [after], field)
        for field in ("evidence_refs", "resource_refs", "measurement_refs", "unit_refs", "practices"):
            self.assertEqual(shown[field], original["items"][0][field], field)

    def test_replacement_is_single_pass_and_requires_a_complete_token(self):
        names = {"R-001": "name-with-R-010", "R-010": "other-name"}
        result = Recommendations(enabled=True, status="completed_empty",
                                 no_recommendations_reason="(R-001), R-010 y src_R-001. R-001-suffix.")
        self.assertEqual(present_recommendations(result, names).no_recommendations_reason,
                         "(name-with-R-010), other-name y src_R-001. R-001-suffix.")

    def test_full_display_map_resolves_measurements_opaque_refs_and_sanitizer_aliases(self):
        report = {
            "schema_version": "1.1",
            "catalog_version": "2026-12-04",
            "scan_id": "scan-display-01",
            "started_at": "2026-12-15T14:00:00Z",
            "finished_at": "2026-12-15T14:02:00Z",
            "scan_status": "partial",
            "summary": {"measured": 2, "partially_measured": 0, "not_measured": 0, "not_applicable": 0},
            "limitations": [],
            "scope": {
                "account_ref": "123456789012",
                "regions": ["us-east-1"],
                "selected_cases": ["kb-1"],
                "selection": ["RES-01-M01", "SEG-04"],
            },
            "resources": [
                {
                    "resource_id": "kb-1",
                    "type": "knowledge_base",
                    "service": "bedrock-agent",
                    "name": "kb-soporte-prod",
                    "arn": "arn:aws:bedrock:us-east-1:123456789012:knowledge-base/KB123",
                    "region": "us-east-1",
                    "account_ref": "123456789012",
                    "attributes": {},
                    "evidence_refs": ["ev-1"],
                },
                {
                    "resource_id": "role-1",
                    "type": "iam_role",
                    "service": "iam",
                    "name": "BedrockKBRoleProd",
                    "arn": "arn:aws:iam::123456789012:role/BedrockKBRoleProd",
                    "region": None,
                    "account_ref": "123456789012",
                    "attributes": {},
                    "evidence_refs": ["ev-2"],
                },
            ],
            "relationships": [
                {
                    "relationship_id": "rel-1",
                    "from_resource_id": "kb-1",
                    "to_resource_id": "role-1",
                    "relation_type": "uses_role",
                    "provenance": "aws_api",
                    "certainty": "verified",
                    "reason": None,
                    "evidence_refs": ["ev-1"],
                },
            ],
            "evidence": [
                {
                    "evidence_id": "ev-1",
                    "service": "bedrock-agent",
                    "operation": "ListTagsForResource",
                    "outcome": "success",
                    "scope_refs": ["kb-1"],
                },
                {
                    "evidence_id": "ev-2",
                    "service": "iam",
                    "operation": "GetRolePolicy",
                    "outcome": "success",
                    "scope_refs": ["role-1"],
                },
            ],
            "measurements": [
                {
                    "measurement_id": "RES-01-M01",
                    "pillar": "responsibility",
                    "title": "Existencia de etiquetado e indicios de responsabilidad",
                    "status": "MEASURED",
                    "summary": {},
                    "reason_codes": [],
                    "limitations": [],
                    "evidence_refs": ["ev-1"],
                    "units": [
                        {
                            "unit_id": "u-tag-1",
                            "status": "MEASURED",
                            "scope_refs": ["kb-1"],
                            "evidence_refs": ["ev-1"],
                            "reason_codes": [],
                            "limitations": [],
                            "facts": {"observed_tag_keys": ["OwnerTeam"]},
                            "indicators": [],
                        }
                    ],
                },
                {
                    "measurement_id": "SEG-04",
                    "pillar": "security",
                    "title": "Gestión de permisos e identidades",
                    "status": "MEASURED",
                    "summary": {},
                    "reason_codes": [],
                    "limitations": [],
                    "evidence_refs": ["ev-2"],
                    "units": [
                        {
                            "unit_id": "u-iam-1",
                            "status": "MEASURED",
                            "scope_refs": ["role-1"],
                            "evidence_refs": ["ev-2"],
                            "reason_codes": [],
                            "limitations": [],
                            "facts": {
                                "permissions_boundary_ref": "arn:aws:iam::123456789012:policy/CorpBoundary",
                                "wildcard_statements": [
                                    {"policy_ref": "InlineAdminPolicy", "statement_ref": "AllowAllS3", "actions": ["s3:*"]}
                                ],
                            },
                            "indicators": [],
                        }
                    ],
                },
            ],
            "enrichments": [],
        }
        names = recommendation_display_map(report)
        self.assertEqual(names["RES-01-M01"], "Etiquetado de recursos")
        self.assertEqual(names["SEG-01-06"], "Cifrado en reposo y claves")
        self.assertEqual(names["SEG-04"], "Identidades y permisos")
        self.assertEqual(names["R-001"], "kb-soporte-prod")
        self.assertEqual(names["R-002"], "BedrockKBRoleProd")
        self.assertEqual(names["C-001"], "kb-soporte-prod")
        self.assertEqual(names["REL-001"], "kb-soporte-prod → BedrockKBRoleProd")
        self.assertEqual(names["E-001"], "bedrock-agent:ListTagsForResource")
        self.assertEqual(names["E-002"], "iam:GetRolePolicy")
        self.assertEqual(names["F-001"], "Etiquetado de recursos (kb-soporte-prod)")
        self.assertEqual(names["PB-001"], "arn:aws:iam::123456789012:policy/CorpBoundary")
        policy_aliases = [k for k, v in names.items() if k.startswith("politica-") and v == "InlineAdminPolicy"]
        sid_aliases = [k for k, v in names.items() if k.startswith("sentencia-") and v == "AllowAllS3"]
        self.assertTrue(policy_aliases)
        self.assertTrue(sid_aliases)

        prose = (
            f"En RES-01-M01 y SEG-04 (hallazgo F-001, consulta E-002), revisar R-002, "
            f"la política {policy_aliases[0]} sentencia {sid_aliases[0]} y el límite PB-001. "
            "Ver https://docs.aws.amazon.com/SEG-04/R-001"
        )
        item = Recommendation(
            id="rec-full", origin="ai", priority="high",
            action=prose, title="Revisar SEG-04 en R-002", finding=prose, reason=prose,
            measurement_refs=["RES-01-M01", "SEG-04"], unit_refs=["u-tag-1", "u-iam-1"],
            evidence_refs=["ev-2"], resource_refs=["role-1"], practices=[],
        )
        display = present_recommendations(
            Recommendations(enabled=True, status="completed", items=[item]),
            names,
        )
        shown = display.items[0]
        self.assertEqual(shown.title, "Revisar Identidades y permisos en BedrockKBRoleProd")
        self.assertIn("En Etiquetado de recursos y Identidades y permisos", shown.action)
        self.assertIn("Etiquetado de recursos (kb-soporte-prod)", shown.action)
        self.assertIn("iam:GetRolePolicy", shown.action)
        self.assertIn("InlineAdminPolicy", shown.action)
        self.assertIn("AllowAllS3", shown.action)
        self.assertIn("arn:aws:iam::123456789012:policy/CorpBoundary", shown.action)
        self.assertIn("https://docs.aws.amazon.com/SEG-04/R-001", shown.action)
        self.assertEqual(shown.measurement_refs, ["RES-01-M01", "SEG-04"])
        self.assertEqual(shown.resource_refs, ["role-1"])
