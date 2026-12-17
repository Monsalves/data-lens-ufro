"""Offline contract checks for the optional AWS Documentation MCP adapter."""

from contextlib import ExitStack
from types import SimpleNamespace
from unittest import TestCase

from backend.recommendations.evidence_documentation import (
    LICENSE, PACKAGE, SERVER, TOOLS, UPSTREAM_VERSION, DocumentationKnowledge,
    _doc_url, documentation_stdio_factory, make_evidence_knowledge,
)
from backend.recommendations.evidence_research import EvidenceKnowledge
from backend.recommendations.inference import OperationError


class EvidenceDocumentationTests(TestCase):
    def adapter(self):
        adapter = DocumentationKnowledge.__new__(DocumentationKnowledge)
        adapter.run = SimpleNamespace(
            sources={}, passages={}, research={"passages": [], "searches": [], "reads": []},
            evidence_document_memo={}, attempts=[], queries=0, document_bytes=0,
            utc=lambda: "2026-12-12T00:00:00Z",
            size=lambda value: len(str(value).encode()),
        )
        adapter.report = {}
        adapter.check_private = lambda _value: None
        adapter.check_url = lambda _url: None
        return adapter

    def test_upstream_contract_metadata_and_live_parameters(self):
        self.assertEqual((PACKAGE, UPSTREAM_VERSION, LICENSE),
                         ("awslabs.aws-documentation-mcp-server", "1.2.8", "Apache-2.0"))
        self.assertEqual(SERVER, PACKAGE)
        self.assertEqual(TOOLS["documentation_read_sections"]["remote"], "read_sections")
        self.assertEqual(TOOLS["documentation_search_table"]["remote"], "search_table")
        new_schema = {"properties": {"url": {}, "section_titles": {}}}
        old_schema = {"properties": {"url": {}, "section": {}}}
        self.assertEqual(DocumentationKnowledge._wire_params(
            "documentation_read_sections", {"url": "https://docs.aws.amazon.com/a.html",
                                             "section_titles": ["Encryption"]}, new_schema),
            {"url": "https://docs.aws.amazon.com/a.html", "section_titles": ["Encryption"]})
        self.assertEqual(DocumentationKnowledge._wire_params(
            "documentation_read_sections", {"url": "https://docs.aws.amazon.com/a.html",
                                             "section_titles": ["Encryption"]}, old_schema),
            {"url": "https://docs.aws.amazon.com/a.html", "section": ["Encryption"]})
        read_schema = {"properties": {"url": {}}, "required": ["url"]}
        self.assertEqual(DocumentationKnowledge._wire_params(
            "documentation_read", {"url": "https://docs.aws.amazon.com/a.html",
                                   "max_length": 6000, "start_index": 0}, read_schema),
            {"url": "https://docs.aws.amazon.com/a.html"})

    def test_stdio_configuration_is_explicit_pinned_and_allowlisted(self):
        factory = documentation_stdio_factory({
            "command": "uvx", "args": [f"{PACKAGE}@{UPSTREAM_VERSION}"],
            "env": {"FASTMCP_LOG_LEVEL": "ERROR", "AWS_DOCUMENTATION_PARTITION": "aws"},
        })
        self.assertTrue(callable(factory))
        for config in (
            {}, {"command": "bash", "args": ["-c", "echo unsafe"]},
            {"command": "uvx", "args": [f"{PACKAGE}@{UPSTREAM_VERSION}", "--unsafe"]},
            {"command": "uvx", "args": [f"{PACKAGE}@{UPSTREAM_VERSION}"],
             "env": {"AWS_PROFILE": "default"}},
        ):
            with self.subTest(config=config), self.assertRaises(ValueError):
                documentation_stdio_factory(config)

    def test_only_trusted_aws_documentation_hosts_are_passed_to_read_tools(self):
        self.assertTrue(_doc_url("https://docs.aws.amazon.com/s3/latest/userguide/example.html"))
        self.assertFalse(_doc_url("https://aws.amazon.com/s3/example.html"))
        self.assertFalse(_doc_url("https://docs.aws.amazon.com.evil.example/s3.html"))
        self.assertFalse(_doc_url("https://docs.aws.amazon.com/s3/example.html?account=1"))

    def test_search_normalization_preserves_source_server_and_exact_original_excerpt(self):
        adapter = self.adapter()
        result = adapter._normalize("documentation_search", {
            "search_results": [{
                "url": "https://docs.aws.amazon.com/s3/latest/userguide/encryption.html",
                "title": "S3 encryption", "snippet": "Exact search excerpt.\nSecond line.",
                "product_type": "Amazon Simple Storage Service", "guide_type": "User Guide",
            }],
        }, {"search_phrase": "S3 encryption", "limit": 10}, 12)

        source_id = result["returned_source_ids"][0]
        passage_id = result["returned_passage_ids"][0]
        self.assertTrue(source_id.startswith("src_doc_"))
        self.assertEqual(adapter.run.sources[source_id]["server"], "documentation")
        self.assertEqual(adapter.run.passages[passage_id]["text"], "Exact search excerpt.\nSecond line.")
        self.assertEqual(adapter.run.passages[passage_id]["server"], "documentation")
        self.assertEqual(adapter.run.research["searches"][0]["server"], "documentation")

    def test_sections_and_table_results_become_traceable_original_passages(self):
        adapter = self.adapter()
        source = adapter._source("https://docs.aws.amazon.com/bedrock/latest/userguide/kb.html",
                                 "Knowledge bases", "")
        sections = adapter._normalize("documentation_read_sections",
                                      "## Encryption\nOriginal section with the condition.",
                                      {"source_id": source["id"], "section_titles": ["Encryption"]}, 7)
        table = adapter._normalize("documentation_search_table",
                                   {"rows": [{"model": "example", "supported": True}]},
                                   {"source_id": source["id"], "section_title": "Supported models",
                                    "query": "example"}, 9)

        self.assertIn("Original section with the condition.", sections["document"])
        self.assertEqual(adapter.run.passages[sections["passage_id"]]["origin"], "read_sections")
        self.assertIn('"supported":true', table["document"])
        self.assertEqual(adapter.run.passages[table["passage_id"]]["origin"], "search_table")
        self.assertEqual(adapter.run.research["reads"][0]["section_titles"], ["Encryption"])

    def test_mode_both_blocks_instead_of_substituting_knowledge_for_invalid_stdio_config(self):
        run = SimpleNamespace(
            documentation_mcp="both", documentation_stdio={},
            evidence_ledger={}, case=SimpleNamespace(original_report={}),
            limits={"mcp_request_timeout_seconds": 30, "max_retained_bytes": 500_000},
            stack=ExitStack(), sources={}, attempts=[], pending=set(), research={},
            passages={}, inference={"document_calls": []}, remaining=lambda: 30,
        )

        with self.assertRaises(OperationError) as error:
            make_evidence_knowledge(run, None)

        self.assertEqual(error.exception.code, "MCPDocumentationNotConfigured")
        state = run.evidence_ledger["document_servers"]["documentation"]
        self.assertEqual(state["status"], "configuration_invalid")
        self.assertIsNone(state["fallback"])

    def test_documentation_only_without_factory_fails_before_inference(self):
        run = SimpleNamespace(documentation_mcp="documentation", evidence_ledger={})
        with self.assertRaises(OperationError) as error:
            make_evidence_knowledge(run, None)
        self.assertEqual(error.exception.code, "MCPDocumentationNotConfigured")
        self.assertEqual(run.evidence_ledger["document_servers"]["documentation"]["status"],
                         "not_configured")

    def test_live_tool_hooks_reuse_results_and_keep_cross_family_attribution_local(self):
        adapter = self.adapter()
        adapter.tools = []
        selected = SimpleNamespace(timeout=None)
        adapter.doc_tools = {"documentation_search": selected}
        adapter.doc_schemas = {"documentation_search": {
            "required": ["search_phrase"],
            "properties": {"search_phrase": {"type": "string"}, "limit": {"type": "integer"}},
        }}
        adapter.run.inference = {"document_calls": []}
        adapter.run.pending = {"tool-1", "tool-2"}
        adapter.run.limits = {"max_queries": 10}
        adapter.run.stage = "evidence_research"
        adapter.run.research_query_start = 0
        adapter.run.research_query_limit = 10
        adapter.run.limit = lambda *_args: None
        adapter.run.remaining = lambda: 30
        adapter.run.retain = lambda *_args: None
        adapter.run.utc = lambda: "2026-12-12T00:00:00Z"
        adapter.run.attempts = []
        adapter.run.emit = lambda *_args, **_kwargs: None
        adapter.run.document_bytes = 0
        adapter.run.sources = {}
        adapter.run.passages = {}
        adapter.run.research.update(memo_reuses=[])
        adapter.report = {}
        adapter.timeout = 10
        adapter.buffered = 0
        adapter.errors = 0
        adapter.transport_failure = None
        adapter.check_private = lambda _value: None
        adapter.check_url = lambda _value: None
        first_call = {"name": "documentation_search", "toolUseId": "tool-1",
                      "input": {"search_phrase": "S3 encryption", "finding_ref": "F-001"}}
        first = SimpleNamespace(tool_use=first_call, selected_tool=selected, cancel_tool=None)
        adapter.before(first)
        self.assertEqual(adapter.run.queries, 1)
        self.assertEqual(first.tool_use["input"]["search_phrase"], "S3 encryption")

        first_after = SimpleNamespace(
            tool_use=first.tool_use, exception=None, duration=0.01,
            result={"structuredContent": {"search_results": [{
                "url": "https://docs.aws.amazon.com/s3/latest/userguide/encryption.html",
                "title": "Encryption", "snippet": "Public section",
            }]}},
            agent=SimpleNamespace(messages=[]),
        )
        adapter.after(first_after)
        self.assertEqual(first_after.result["status"], "success")

        second_call = {"name": "documentation_search", "toolUseId": "tool-2",
                       "input": {"search_phrase": "S3 encryption", "finding_ref": "F-002"}}
        second = SimpleNamespace(tool_use=second_call, selected_tool=selected, cancel_tool=None)
        adapter.before(second)
        self.assertEqual(second.cancel_tool, "EvidenceDocumentReuse")
        self.assertEqual(adapter.run.queries, 1)
        second_after = SimpleNamespace(
            tool_use=second.tool_use, exception=None, duration=0,
            result={"cancelled": "EvidenceDocumentReuse"}, agent=SimpleNamespace(messages=[]),
        )
        adapter.after(second_after)
        self.assertEqual(second_after.result["status"], "success")
        self.assertTrue(second_after.result["content"][0]["json"]["reused"])
        self.assertEqual(adapter.run.research["memo_reuses"][0]["finding_ref"], "F-002")

    def test_missing_optional_live_tool_returns_explicit_fallback_error(self):
        adapter = self.adapter()
        selected = SimpleNamespace(timeout=None)
        adapter.doc_tools = {"documentation_read_sections": selected}
        adapter.doc_schemas = {"documentation_search": {
            "required": ["search_phrase"], "properties": {"search_phrase": {"type": "string"}},
        }}
        adapter.run.inference = {"document_calls": []}
        adapter.run.pending = {"tool-1"}
        adapter.run.limits = {"max_queries": 10}
        adapter.run.stage = None
        adapter.run.queries = 0
        adapter.run.limit = lambda *_args: None
        adapter.run.remaining = lambda: 30
        adapter.run.retain = lambda *_args: None
        adapter.run.attempts = []
        adapter.run.emit = lambda *_args, **_kwargs: None
        adapter.run.evidence_document_memo = {}
        adapter.run.sources = {"src_doc_1": {
            "id": "src_doc_1", "url": "https://docs.aws.amazon.com/s3/page.html",
            "title": "S3", "server": "documentation",
        }}
        adapter.run.document_bytes = 0
        adapter.run.research.update(rejections=[])
        adapter.report = {}
        adapter.timeout = 10
        adapter.buffered = 0
        adapter.check_private = lambda _value: None
        adapter.check_url = lambda _value: None
        adapter.doc_current = None
        call = {"name": "documentation_read_sections", "toolUseId": "tool-1",
                "input": {"source_id": "src_doc_1", "section_titles": ["Encryption"]}}
        event = SimpleNamespace(tool_use=call, selected_tool=selected, cancel_tool=None)
        adapter.before(event)
        self.assertEqual(event.cancel_tool, "MCPToolUnavailable")
        after = SimpleNamespace(tool_use=event.tool_use, exception=None, duration=0,
                                result={"cancelled": "MCPToolUnavailable"},
                                agent=SimpleNamespace(messages=[]))
        adapter.after(after)
        self.assertEqual(after.result["status"], "error")
        self.assertIn("Knowledge MCP", after.result["content"][0]["json"]["message"])
