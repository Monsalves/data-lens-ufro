"""Evidence-First orchestration over the existing Strands execution policy."""

from contextlib import ExitStack, closing, contextmanager
from dataclasses import replace
from os import getenv
from time import monotonic

from botocore.exceptions import ReadTimeoutError
from strands._async import run_async

from backend.recommendations.document_policy import check_credentials
from backend.recommendations.evidence_adapter import SensitiveLeakError, assert_no_report_literals
from backend.recommendations.evidence_preflight import (
    MAX_MODEL_READ_SECONDS, requested_settings, stage_effort, stage_output_tokens, stage_read_timeout,
)
from backend.recommendations.evidence_preparation import prepare_evidence
from backend.recommendations.execution import DEFAULT_VERIFIER_MODEL_ID
from backend.recommendations.inference import OperationError, _aws_error_code, _bedrock_error, _build_output_config
from backend.recommendations.mcp_capabilities import (
    STRUCTURED_OUTPUT_RECOMMENDED_READ_TIMEOUT_SECONDS, _base_model_id, public_model_limits,
    supports_mcp_structured_output,
)
from backend.recommendations.mcp_context import payload_text
from backend.recommendations.mcp_engine import BEDROCK_STOP_REASONS, Run, _client_config, _error
from backend.recommendations.mcp_output import OutputValidationError, _semantic_key, parse_output
from backend.recommendations.telemetry import (
    aggregate_attempt_telemetry, calculate_cost_estimate, calculate_tiered_cost_estimate, lookup_pricing_rate,
)


ENGINE_VERSION = "evidence-first-1.0"
LEDGER_VERSION = "evidence-ledger-1.0"
DEFAULT_SELECTOR_MODEL_ID = "us.amazon.nova-lite-v1:0"
STAGE_LABELS = {
    "evidence_preparation": "Preparación de evidencias",
    "evidence_research": "Investigación documental",
    "evidence_focused_research": "Investigación focalizada",
    "evidence_synthesis": "Síntesis fundamentada",
    "evidence_validation": "Validación de las referencias",
    "evidence_mechanical_repair": "Corrección de referencias y formato",
    "evidence_verification": "Verificación por afirmación",
    "evidence_semantic_repair": "Corrección técnica localizada",
    "evidence_reverification": "Reverificación de la propuesta corregida",
    "evidence_coverage": "Evaluación de cobertura y coherencia",
    "evidence_document_selection": "Selección de pasajes documentales",
}


def _configured_limit(name, default, maximum):
    value = int(getenv(name, str(default)))
    if not 1 <= value <= maximum:
        raise ValueError(f"{name} debe estar entre 1 y {maximum}.")
    return value


def _observation_values(candidate):
    observations = candidate["grounding"]["grounding"]["observations"]
    return {
        payload_text({key: row.get(key) for key in ("finding_ref", "indicator_key", "field", "ref", "path")}):
            (row.get("status"), row.get("value_json"))
        for row in observations
    }


class EvidenceFirstRun(Run):
    retry_validation = False

    def __init__(self, config, settings, *args, synthesizer_model_id=None, verifier_model_id=None,
                 documentation_mcp="knowledge", document_selector_enabled=False, document_selector_model_id=None,
                 documentation_client_factory=None):
        if _base_model_id(config.model_id) == "anthropic.claude-sonnet-5-5":
            config = replace(config, temperature=None)
        super().__init__(config, settings, *args)
        self.synthesizer_model_id = synthesizer_model_id or DEFAULT_VERIFIER_MODEL_ID
        self.verifier_model_id = verifier_model_id or DEFAULT_VERIFIER_MODEL_ID
        self.documentation_mcp = documentation_mcp or "knowledge"
        if self.documentation_mcp not in {"knowledge", "documentation", "both"}:
            raise ValueError("Selección documental MCP inválida")
        self.documentation_client_factory = documentation_client_factory
        self.documentation_stdio = None
        self.documentation_resolution = None
        self.requested_limits = requested_settings(settings)
        self.stage_limits = {}
        self.document_selector_enabled = document_selector_enabled
        self.document_selector_model_id = document_selector_model_id or DEFAULT_SELECTOR_MODEL_ID
        self.stage = None
        self.evidence_document_memo = {}
        self.verified_candidates = {}
        self.evidence_ledger = {
            "version": LEDGER_VERSION, "stages": [], "investigations": [],
            "models": {"investigator": config.model_id, "synthesizer": self.synthesizer_model_id,
                       "verifier": self.verifier_model_id},
            "documentation_mcp": self.documentation_mcp,
            "document_selection": {
                "enabled": bool(self.document_selector_enabled),
                "model_id": self.document_selector_model_id if self.document_selector_enabled else None,
                "status": "configured" if self.document_selector_enabled else "disabled",
                "calls": [],
            },
            "research_policy": {
                "max_rounds": _configured_limit("DATA_LENS_EVIDENCE_RESEARCH_ROUNDS", 16, 64),
                "max_queries": _configured_limit("DATA_LENS_EVIDENCE_RESEARCH_QUERIES", 24, 96),
                "max_focused_rounds": 5,
                "max_read_seconds": MAX_MODEL_READ_SECONDS,
            },
        }
        self.result["evidence_ledger"] = self.evidence_ledger
        self.result.update(investigator_model_id=config.model_id, synthesizer_model_id=self.synthesizer_model_id,
                           verifier_model_id=self.verifier_model_id)

    def emit(self, kind, label, **extra):
        if self.stage is not None:
            extra.setdefault("stage", self.stage)
        super().emit(kind, label, **extra)

    def retain(self, messages, buffered=0):
        super().retain(messages, buffered + self.size(self.evidence_ledger) + self.size(self.evidence_document_memo))

    def execution_cost(self, usage, *, projection=None):
        attempts_by_model = {}
        for attempt in self.attempts:
            attempts_by_model.setdefault(attempt.model_id, []).append(attempt)
        if projection is not None:
            attempts_by_model.setdefault(self.config.model_id, [])
        if not attempts_by_model:
            return self.cost(usage)
        amounts = []
        for model, attempts in attempts_by_model.items():
            model_usage = aggregate_attempt_telemetry(attempts)
            if projection is not None and model == self.config.model_id:
                model_usage["usage_status"] = "measured"
                for key in ("input_tokens", "output_tokens", "cache_write_input_tokens"):
                    model_usage[key] = (model_usage[key] or 0) + projection.get(key, 0)
            extra = projection if projection is not None and model == self.config.model_id else None
            amounts.append(calculate_tiered_cost_estimate(attempts, model_id=model, region=self.config.region,
                                                          projection=extra)
                           or calculate_cost_estimate(model_usage, model_id=model, region=self.config.region))
        if len(amounts) == 1:
            return amounts[0]
        unknown = next((amount for amount in amounts if amount["estimated_cost_usd"] is None), None)
        if unknown is not None:
            return unknown
        total = dict(amounts[0], rate_card=None, is_partial_usage=any(a["is_partial_usage"] for a in amounts))
        for key in ("estimated_cost_usd", "input_cost_usd", "output_cost_usd", "cache_read_cost_usd", "cache_write_cost_usd"):
            total[key] = round(sum(amount[key] for amount in amounts), 6)
        return total

    def budget(self, request_size=0):
        if (request_size and self.limits["max_estimated_cost_usd"] is not None
                and lookup_pricing_rate(self.config.model_id, self.config.region) is None):
            raise _error("EstimatedBudgetPricingUnavailable")
        return super().budget(request_size)

    @contextmanager
    def track_stage(self, stage):
        self.remaining()
        previous = self.stage
        self.stage = stage
        started = monotonic()
        start_attempt, start_queries = len(self.attempts), self.queries
        start_local = len(self.inference["local_evidence_calls"])
        start_passages = len(self.passages)
        label = STAGE_LABELS[stage]
        record = {"stage": stage, "status": "running", "model_id": None}
        self.evidence_ledger["stages"].append(record)
        failed = False
        try:
            self.emit("evidence_stage_started", label)
            yield record
            if record["status"] == "running":
                record["status"] = "completed"
        except Exception as exc:
            failed = True
            record["status"] = "failed"
            record["error_code"] = (exc.code if isinstance(exc, OperationError) else
                                    "SensitiveDataLeakBlocked" if isinstance(exc, SensitiveLeakError)
                                    else "EvidenceStageFailed")
            raise
        finally:
            record.update(
                self.usage_slice(start_attempt),
                duration_ms=round((monotonic() - started) * 1000),
                document_queries=self.queries - start_queries,
                local_queries=len(self.inference["local_evidence_calls"]) - start_local,
                passages_retrieved=len(self.passages) - start_passages,
            )
            self.stage = previous
            if failed:
                # Keep what a failed stage already paid for (passages, searches, accepted work). Never mask the
                # original error: the final archive and a later retry still carry their own writes.
                try:
                    self.save_checkpoint()
                except Exception:
                    pass
        self.emit("evidence_stage_finished", label, stage=stage, duration_ms=record["duration_ms"])
        self.save_checkpoint()

    def make_knowledge(self, factory):
        from backend.recommendations.evidence_research import EvidenceKnowledge

        if self.documentation_mcp == "knowledge":
            return EvidenceKnowledge(self, factory)
        from backend.recommendations.evidence_documentation import make_evidence_knowledge, resolve_documentation_stdio
        if self.documentation_client_factory is None:
            self.documentation_resolution = resolve_documentation_stdio()
            self.documentation_stdio = self.documentation_resolution["config"]
        return make_evidence_knowledge(self, factory)

    def discover_servers(self):
        """Negotiate every selected MCP server before the first paid call of the stage."""
        for adapter in getattr(self.docs, "adapters", [self.docs]):
            try:
                adapter.discover()
            except OperationError as exc:
                name = "AWS Documentation MCP" if hasattr(adapter, "doc_schemas") else "AWS Knowledge MCP"
                raise OperationError(
                    "MCPPreflightFailed",
                    f"{name} no está disponible o no expone las herramientas requeridas ({exc.code}). "
                    "La etapa se detuvo antes de invocar el modelo.", 409) from None

    def validate_response(self, text):
        from backend.recommendations.evidence_research import validate_research

        return validate_research(self, text, focus=self.research_focus)

    def before_send(self, params, context, **kwargs):
        if self.stage in {"evidence_research", "evidence_focused_research"}:
            if len(self.attempts) - self.research_round_start >= self.research_round_limit:
                raise _error("EvidenceResearchRoundLimit")
        super().before_send(params, context, **kwargs)

    def prepare_ledger(self):
        self.versions.update(
            engine_version=ENGINE_VERSION, experimental_configuration=ENGINE_VERSION,
            schema_version="evidence-synthesis-1.0", research_version="evidence-research-1.0",
            verification_version="evidence-verdict-1.0", ledger_version=LEDGER_VERSION,
        )
        with self.track_stage("evidence_preparation"):
            self.evidence_ledger.update(
                diagnostic_sha256=self.research["grounding_recovery"]["diagnostic_sha256"],
                input_sha256=(self.case.context_preparation or {}).get("sha256"),
                **prepare_evidence(self.local_evidence.diagnostic),
            )

    @contextmanager
    def direct_profile(self, stage, model_id, repairing, max_tokens=None):
        root_config, root_limits, root_repairing = self.config, self.limits, self.repairing
        provider = public_model_limits(model_id)
        requested = self.requested_limits["max_output_tokens"]
        if max_tokens is None:
            effective, source = stage_output_tokens(stage, requested, provider["max_output_tokens"])
        else:
            # Explicit programmatic ceiling: the user's value and the provider can only lower it.
            effective = min(value for value in (max_tokens, requested, provider["max_output_tokens"])
                            if value is not None)
            source = "caller"
        timeout, timeout_source = stage_read_timeout(self.requested_limits["read_timeout_seconds"],
                                                     provider["inference_timeout_seconds"])
        effort = stage_effort(stage, model_id)
        # InferenceConfig.max_tokens is bounded for the legacy single-call path; the stage ceiling lives in limits.
        self.config = replace(root_config, model_id=model_id, temperature=None, effort=effort)
        self.limits = {
            **root_limits, "provider": provider, "effective_max_output_tokens": effective,
            "effective_read_timeout_seconds": timeout,
            "prompt_caching": False,
        }
        self.stage_limits = {
            "requested_max_output_tokens": requested, "provider_max_output_tokens": provider["max_output_tokens"],
            "max_output_source": source, "read_timeout_seconds": timeout, "read_timeout_source": timeout_source,
        }
        self.repairing = repairing
        try:
            yield
        finally:
            self.config, self.limits, self.repairing = root_config, root_limits, root_repairing

    def direct(self, stage, system, payload, schema=None, *, model_id=None, max_tokens=None):
        """Issue one clean Converse request using the shared budgets and accounting."""
        selected = model_id or self.synthesizer_model_id
        with self.direct_profile(stage, selected, stage in {"evidence_mechanical_repair", "evidence_semantic_repair"},
                                 max_tokens):
            with self.track_stage(stage) as record:
                record["model_id"] = selected
                if self.attempts:
                    self.require_usage()
                request = self.direct_request(system, payload, schema, record)
                self.authorized = True
                client_config = _client_config(self.remaining(), self.limits["effective_read_timeout_seconds"], self.limits)
                with closing(self.session.client("bedrock-runtime", region_name=self.config.region,
                                                 config=client_config)) as client:
                    self.before_send(request, {})
                    try:
                        response = client.converse(**request)
                    except Exception as exc:
                        error = self.direct_error(exc)
                        self.record({}, None, error.code)
                        raise error from None
                return self.direct_response(response)

    def direct_request(self, system, payload, schema, record):
        text = payload_text(payload)
        assert_no_report_literals(payload, self.case.original_report, text)
        check_credentials(text, public_excerpt=True)
        timeout = self.limits["effective_read_timeout_seconds"]
        native_seconds = STRUCTURED_OUTPUT_RECOMMENDED_READ_TIMEOUT_SECONDS
        native = (schema is not None and supports_mcp_structured_output(self.config.model_id)
                  and (timeout is None or timeout >= native_seconds)
                  and self.remaining() >= native_seconds + self.limits["technical_guards"]["bedrock_connect_timeout_seconds"])
        output = _build_output_config(self.config, schema if native else None)
        record.update(output_format="bedrock_json_schema" if output and "textFormat" in output else "json_text",
                      max_output_tokens=self.limits["effective_max_output_tokens"], caching=False,
                      effort=self.config.effort,
                      caching_reason="single_request_stage", **self.stage_limits)
        request = {
            "modelId": self.config.model_id, "system": [{"text": system}],
            "messages": [{"role": "user", "content": [{"text": text}]}],
            "inferenceConfig": {"maxTokens": self.limits["effective_max_output_tokens"]},
        }
        if output:
            request["outputConfig"] = output
        return request

    @staticmethod
    def direct_error(exc):
        provider_code = _aws_error_code(exc)
        if isinstance(exc, OperationError):
            return exc
        if isinstance(exc, ReadTimeoutError) or provider_code == "ModelTimeoutException":
            return _error("RecommendationCallTimeout", "La llamada expiró y puede haber generado consumo.")
        if provider_code == "ValidationException":
            return _error("BedrockRequestRejected", "Bedrock rechazó la solicitud.")
        return _bedrock_error(exc)

    def truncation_message(self, stage, ceiling):
        source = self.stage_limits.get("max_output_source", "stage_default")
        return (f"La etapa {STAGE_LABELS.get(stage, stage)} agotó {ceiling} tokens de salida "
                f"(origen del tope: {source}). Se descartó la respuesta incompleta. "
                "Sube max_output_tokens o baja el esfuerzo de razonamiento antes de repetir.")

    def direct_response(self, response):
        stop = response.get("stopReason")
        if not isinstance(stop, str):
            stop = None
        usage = response.get("usage")
        incomplete = {
            "max_tokens": "RecommendationOutputTokenLimit",
            "model_context_window_exceeded": "RecommendationContextLimit",
        }
        error = None if stop == "end_turn" else incomplete.get(stop, "BedrockIncompleteOutput")
        self.record(usage if isinstance(usage, dict) else {}, stop if stop in BEDROCK_STOP_REASONS else None, error)
        self.budget()
        self.require_usage()
        if error == "RecommendationOutputTokenLimit":
            raise _error(error, self.truncation_message(self.stage, self.limits["effective_max_output_tokens"]))
        if error:
            raise _error(error)
        output = response.get("output")
        message = output.get("message") if isinstance(output, dict) else None
        if not isinstance(message, dict):
            message = {}
        blocks = message.get("content")
        if (message.get("role") != "assistant" or not isinstance(blocks, list)
                or self.size(blocks) > self.limits["max_output_bytes"]
                or any(not isinstance(block, dict) or len(block) != 1
                       or not (isinstance(block.get("text"), str) or "reasoningContent" in block) for block in blocks)):
            raise OutputValidationError("InvalidRecommendationOutput", "$.output.message",
                                        "La respuesta de Converse no cumple el contrato.")
        self.retain([], self.size(blocks))
        text = "".join(block.get("text", "") for block in blocks)
        parse_output(text, self.case, self.sources, self.case.original_report, grounding=self.grounding)
        if self.stage in {"evidence_synthesis", "evidence_mechanical_repair", "evidence_semantic_repair"}:
            self.original_model_responses.append(text)
        return text

    def investigate(self, session, factory, *, focus=None, prior=None):
        from backend.recommendations.evidence_research import RESEARCH_PROMPT, RESEARCH_SCHEMA, research_prompt

        stage = "evidence_focused_research" if focus is not None else "evidence_research"
        root_stack = self.stack
        with self.track_stage(stage) as record:
            record["model_id"] = self.config.model_id
            policy = self.evidence_ledger["research_policy"]
            self.research_focus = focus
            self.research_round_start = len(self.attempts)
            self.research_query_start = self.queries
            self.research_round_limit = policy["max_focused_rounds"] if focus is not None else policy["max_rounds"]
            self.research_query_limit = policy["max_queries"] - self.queries
            self.validated = None
            self.authorized = True
            self.pending.clear()
            self.seen_ids.clear()
            self.batch_ids.clear()
            maximum = self.limits["effective_max_output_tokens"]
            read_timeout = self.limits["effective_read_timeout_seconds"]
            root_config = self.config
            provider = public_model_limits(self.config.model_id)
            output, source = stage_output_tokens(stage, self.requested_limits["max_output_tokens"],
                                                 provider["max_output_tokens"])
            timeout, timeout_source = stage_read_timeout(self.requested_limits["read_timeout_seconds"],
                                                         provider["inference_timeout_seconds"])
            effort = root_config.effort if root_config.effort is not None else stage_effort(stage, self.config.model_id)
            self.config = replace(root_config, effort=effort)
            self.limits["effective_max_output_tokens"] = output
            self.limits["effective_read_timeout_seconds"] = timeout
            self.stage_limits = {
                "requested_max_output_tokens": self.requested_limits["max_output_tokens"],
                "provider_max_output_tokens": provider["max_output_tokens"], "max_output_source": source,
                "read_timeout_seconds": timeout, "read_timeout_source": timeout_source,
            }
            record.update(max_output_tokens=output, effort=effort, caching=bool(self.limits["prompt_caching"]),
                          **self.stage_limits)

            async def execute():
                with ExitStack() as self.stack:
                    system = [
                        {"text": RESEARCH_PROMPT},
                        {"text": (f"Esta etapa admite hasta {self.research_round_limit} rondas y "
                                  f"{max(0, self.research_query_limit)} consultas externas nuevas. "
                                  "Entrega el JSON de investigación antes de agotar las rondas.")},
                    ]
                    if self.documentation_mcp != "knowledge":
                        system.append({"text": (
                            "Usa documentation_search para acotar por servicio y guía. Lee secciones y tablas con "
                            "documentation_read_sections y documentation_search_table cuando necesites condiciones "
                            "o excepciones. Si también dispones de document_search, úsalo como complemento técnico "
                            "y para Well-Architected. Evita repetir la misma búsqueda en los dos servidores."
                        )})
                    self.make_agent(session, factory, schema=RESEARCH_SCHEMA, system=system)
                    self.discover_servers()
                    initial = research_prompt(self.diagnostic_index, self.evidence_ledger, focus=focus, prior=prior)
                    try:
                        await self.invoke_agent(payload_text(initial))
                    except OperationError as exc:
                        error = self.docs.transport_failure or exc
                        self.docs.record_failure(error)
                        if error.code == "RecommendationOutputTokenLimit":
                            error = _error(error.code, self.truncation_message(stage, output))
                        raise error from None

            try:
                run_async(execute)
            finally:
                self.limits["effective_max_output_tokens"] = maximum
                self.limits["effective_read_timeout_seconds"] = read_timeout
                self.config = root_config
                self.stack = root_stack
                self.agent = self.docs = None
            if focus is None and self.queries == self.research_query_start:
                raise _error("EvidenceResearchWithoutDocuments", (
                    "La investigación respondió sin consultar documentación. Se detuvo antes de la síntesis: "
                    "sin pasajes no hay recomendaciones fundamentadas y la síntesis es la etapa más cara."))
            investigation = self.validated
            record["status"] = "partial" if investigation["research_status"] == "partial" else "completed"
            record["passages_selected"] = len(investigation["passage_records"])
            self.evidence_ledger["investigations"].append(investigation)
            for finding in investigation["findings"]:
                self.evidence_ledger["coverage"][finding["finding_ref"]].update(finding)
            for passage in self.passages.values():
                source = self.sources.get(passage["source_id"], {})
                passage.setdefault("server", "aws_knowledge")
                passage.setdefault("url", source.get("url"))
                passage.setdefault("title", source.get("title"))
                passage.setdefault("retrieved_at", source.get("consulted_at") or self.utc())
            for family in investigation["families"]:
                for passage_id in family["passage_ids"]:
                    passage = self.passages[passage_id]
                    passage["questions"] = list(dict.fromkeys([
                        *passage.get("questions", []), *(" ".join(question.split()) for question in family["questions"]),
                    ]))
        return investigation

    def record_synthesis(self, batch):
        with self.track_stage("evidence_validation") as record:
            entry = {
                "proposals": batch["proposals"], "accepted_ids": list(batch["accepted"]),
                "rejected": batch["rejected"], "limitations": batch["limitations"],
                "research_needs": batch.get("research_needs", []), "reason": batch["reason"],
            }
            self.evidence_ledger.setdefault("synthesis_batches", []).append(entry)
            record.update(accepted=len(batch["accepted"]), rejected=len(batch["rejected"]))
            if batch["rejected"]:
                record["status"] = "partial"

    def synthesize_and_validate(self, research, **selection):
        from backend.recommendations.evidence_synthesis import repair_mechanical, synthesize

        batch = synthesize(self, research, **selection)
        self.record_synthesis(batch)
        if batch["rejected"]:
            batch = repair_mechanical(self, batch, research)
            self.evidence_ledger.setdefault("mechanical_repairs", []).extend(batch.get("repair_attempts", []))
            self.save_checkpoint()
        return batch

    def select_passages(self, research):
        if not self.document_selector_enabled:
            return research
        from backend.recommendations.evidence_selector import select_document_passages

        outcome = select_document_passages(self, research)
        record = outcome["selection_record"]
        selection = self.evidence_ledger["document_selection"]
        selection["calls"].append(record)
        selection["status"] = record["status"]
        self.save_checkpoint()
        return outcome["research_usable"]

    def synthesize_case(self, session, factory, research):
        batch = self.synthesize_and_validate(self.select_passages(research))
        focus = batch.get("research_needs") or []
        if not focus:
            return batch
        try:
            additional = self.investigate(session, factory, focus=focus, prior=research)
        except OperationError as exc:
            if exc.code not in {
                "MCPUnavailable", "MCPRecoveryLimit", "MCPQueryLimit", "MCPToolUnavailable",
                "InvalidEvidenceResearch", "InvalidRecommendationOutput", "EvidenceResearchRoundLimit",
                "RecommendationOutputTokenLimit",
            }:
                raise
            self.evidence_ledger["focused_research_error"] = exc.code
            return batch
        if not any(row["passage_ids"] for row in additional["findings"]):
            return batch
        follow_up = self.synthesize_and_validate(self.select_passages(additional), focus=focus,
                                                 accepted=batch["accepted"].values(),
                                                 reserved_ids=set(batch["proposals"]) | set(batch["rejected"]))
        addressed = {ref for row in follow_up["accepted"].values() for ref in row["item"]["finding_refs"]}
        return {
            "proposals": {**batch["proposals"], **follow_up["proposals"]},
            "accepted": {**batch["accepted"], **follow_up["accepted"]},
            "rejected": {**batch["rejected"], **follow_up["rejected"]},
            "limitations": list(dict.fromkeys([*batch["limitations"], *follow_up["limitations"]])),
            "reason": batch["reason"] or follow_up["reason"],
            "research_needs": list(dict.fromkeys([
                *(ref for ref in focus if ref not in addressed), *follow_up["research_needs"],
            ])),
        }

    def verification_progress(self, accepted, rejected, reviews, corrections):
        self.verified_candidates = dict(accepted)
        self.evidence_ledger["verification"] = {
            "accepted": self.verified_candidates,
            "excluded": rejected,
            "reviews": reviews,
            "corrections": corrections,
        }
        coverage = self.evidence_ledger["coverage"]
        for rec_id, candidate in accepted.items():
            for ref in candidate["item"]["finding_refs"]:
                row = coverage[ref]
                row["status"] = "recommendation_generated"
                ids = row.setdefault("recommendation_ids", [])
                if rec_id not in ids:
                    ids.append(rec_id)
        self.save_checkpoint()

    def publish_verified(self, verified, batch, research):
        with self.track_stage("evidence_coverage") as stage:
            accepted, excluded = {}, dict(verified["rejected"])
            keys = set()
            observations = {}
            for rec_id, candidate in verified["accepted"].items():
                key = _semantic_key(candidate["proposal"])
                values = _observation_values(candidate)
                if key in keys:
                    excluded[rec_id] = {"proposal": candidate["proposal"], "status": "duplicate_recommendation"}
                elif any(ref in observations and observations[ref] != value for ref, value in values.items()):
                    excluded[rec_id] = {"proposal": candidate["proposal"], "status": "diagnostic_conflict"}
                else:
                    keys.add(key)
                    observations.update(values)
                    accepted[rec_id] = candidate
            coverage = self.evidence_ledger["coverage"]
            for row in coverage.values():
                row["recommendation_ids"] = [rec_id for rec_id in row.get("recommendation_ids", []) if rec_id in accepted]
                if not row["recommendation_ids"] and row["status"] == "recommendation_generated":
                    row["status"] = "pending_correction"
                if row["status"] in {"no_improvement_identified", "not_observable", "excluded_justifiably"} and not row.get("gaps"):
                    row.update(status="pending", gaps=["La disposición del hallazgo requiere justificación."])
            for rec_id, row in excluded.items():
                proposal = row.get("proposal")
                if isinstance(proposal, dict):
                    for ref in self.available_refs(proposal, "finding_refs", coverage):
                        finding = coverage[ref]
                        finding.setdefault("excluded_recommendation_ids", []).append(rec_id)
                        if not finding["recommendation_ids"]:
                            finding["status"] = "pending_correction"
            for ref in batch.get("research_needs", []):
                row = coverage[ref]
                row["material_gap"] = True
                if not row["recommendation_ids"]:
                    row["status"] = "documentary_evidence_insufficient"
            resolved = {"recommendation_generated", "no_improvement_identified", "not_observable", "excluded_justifiably"}
            pending = [ref for ref, row in coverage.items() if row["status"] not in resolved or row.get("material_gap")]
            counts = {}
            for row in coverage.values():
                counts[row["status"]] = counts.get(row["status"], 0) + 1
            incomplete = bool(pending or excluded)
            self.verified_candidates = accepted
            self.evidence_ledger["verification"].update(accepted=accepted, excluded=excluded)
            self.evidence_ledger["outcome"] = {
                "findings": len(coverage), "coverage_counts": counts, "pending_finding_refs": pending,
                "accepted_recommendation_ids": list(accepted), "excluded_recommendation_ids": list(excluded),
                "coherence_checks": ["finding_refs_and_normalized_action", "canonical_observation_consistency"],
            }
            stage.update(status="partial" if incomplete else "completed", pending_findings=len(pending),
                         accepted=len(accepted), excluded=len(excluded))
            limitations = list(dict.fromkeys([*research["limitations"], *batch["limitations"]]))
            reason = batch["reason"] or "La evidencia revisada no justificó una recomendación."
            self.publish_grounded(accepted, limitations, reason, incomplete=incomplete)

    def fail(self, exc):
        super().fail(exc)
        code = self.result["error"]["code"]
        if not self.verified_candidates or code in {"RecommendationCancelled", "SensitiveDataLeakBlocked"}:
            return
        items = [candidate["item"] for candidate in self.verified_candidates.values()]
        self.research["grounding"] = [candidate["grounding"] for candidate in self.verified_candidates.values()]
        self.research["used_source_ids"] = list(dict.fromkeys(
            practice["id"] for item in items for practice in item["practices"]))
        self.result.pop("execution_status", None)
        self.result.update(status="partial", items=items, limitations=[
            "La ejecución se interrumpió con propuestas o hallazgos pendientes. Consulta el historial técnico.",
        ])

    def invoke(self, session, factory, initial):
        from backend.recommendations.evidence_verification import verify_recommendations

        self.session = session
        self.prepare_ledger()
        research = self.investigate(session, factory)
        self.synthesis_batch = self.synthesize_case(session, factory, research)
        verified = verify_recommendations(self, self.synthesis_batch, research)
        self.verification_progress(verified["accepted"], verified["rejected"], verified["reviews"],
                                   verified["corrections"])
        self.publish_verified(verified, self.synthesis_batch, research)
