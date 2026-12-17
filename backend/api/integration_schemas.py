"""Wire models for the local Data Lens API."""

from typing import Annotated, Any, Literal

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr, StringConstraints, field_validator, model_validator

from backend.recommendations.autonomous_settings import DEFAULTS as AUTONOMOUS_DEFAULTS, Effort, ORIENTATION
from backend.recommendations.execution import ExecutionSettings, Orientation, resolve_orientation

from backend.assessment.e6_catalog import SUPPORTED_VERSIONS
from backend.assessment.e6_model import safe


def _public_text(value: str) -> str:
    if safe(value) != value or not value.isprintable():
        raise ValueError("Invalid public text")
    return value


Identifier = Annotated[str, StringConstraints(min_length=1, max_length=256,
                                             pattern=r"^[A-Za-z0-9_-]+$")]
AccountId = Annotated[str, StringConstraints(pattern=r"^[0-9]{12}$")]
Region = Annotated[str, StringConstraints(pattern=r"^[a-z]{2}(?:-[a-z]+)+-[0-9]+$", max_length=40)]
Label = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128),
                  AfterValidator(_public_text)]
Reason = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=1024),
                   AfterValidator(_public_text)]
Stage = Literal["queued", "identity", "evaluation", "snapshot", "recommendations", "completed", "failed"]
ScanStatus = Literal["completed", "partial", "failed"]
RunState = Literal["queued", "running", "completed", "partial", "failed"]
EvidenceStatus = Literal["MEASURED", "PARTIALLY_MEASURED", "NOT_MEASURED", "NOT_APPLICABLE"]
Facts = dict[str, Any]


class Input(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class ErrorDetail(BaseModel):
    code: str
    message: str


class ErrorEnvelope(BaseModel):
    error: ErrorDetail


class ConnectionRequest(Input):
    profile: Label
    region: Region
    alias: Label | None = None


class TemporaryConnectionRequest(Input):
    access_key_id: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    secret_access_key: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    session_token: Annotated[SecretStr, Field(min_length=1, max_length=16384)]
    region: Region
    alias: Label | None = None


class Connection(BaseModel):
    id: Identifier
    account_id: AccountId
    name: str
    region: Region
    identity_arn: str
    verified_at: str
    state: Literal["verified", "expired", "unverified"]


class DiscoveryRequest(Input):
    pass


class Decision(Input):
    action: Literal["confirm", "reject", "manual", "no_rag", "reopen"]
    reason: Reason
    link_id: Identifier | None = None
    agent_scope_id: Identifier | None = None
    knowledge_base_id: Identifier | None = None

    @model_validator(mode="after")
    def match_action(self):
        expected = {
            "confirm": {"link_id"}, "reject": {"link_id"},
            "manual": {"agent_scope_id", "knowledge_base_id"},
            "no_rag": {"agent_scope_id"}, "reopen": {"agent_scope_id"},
        }
        present = {field for field in ("link_id", "agent_scope_id", "knowledge_base_id")
                   if getattr(self, field) is not None}
        if present != expected[self.action]:
            raise ValueError("Invalid decision fields")
        return self


class ReviewRequest(Input):
    revision: Annotated[int, Field(ge=1)]
    decisions: Annotated[list[Decision], Field(min_length=1, max_length=100)]


class KnowledgeBase(BaseModel):
    id: Identifier
    name: str | None = None
    type: str | None = None
    status: str | None = None


class AgentScope(BaseModel):
    id: Identifier
    family: str
    agent_id: str
    agent_name: str | None = None
    alias_name: str | None = None
    endpoint: str | None = None
    version: str | None = None
    review_status: str


class Confirmation(BaseModel):
    status: Literal["PENDING", "CONFIRMED", "REJECTED"]
    reason: str | None = None


class Link(BaseModel):
    id: Identifier
    agent_scope_id: Identifier
    knowledge_base_id: Identifier
    discovery_status: str
    user_confirmation: Confirmation
    eligibility_for_scan: bool
    findings: list[Facts] | None = None
    contradictions: list[Facts] | None = None
    evidence_indices: list[int] | None = None


class ReviewEvent(BaseModel):
    action: Literal["confirm", "reject", "manual", "no_rag", "reopen"]
    reason: str
    actor: str
    source: Literal["operator"]
    timestamp_utc: str
    link_id: Identifier | None = None
    agent_scope_id: Identifier | None = None
    knowledge_base_id: Identifier | None = None


class Discovery(BaseModel):
    id: Identifier
    revision: int
    status: str
    region: Region
    knowledge_bases: list[KnowledgeBase]
    agents: list[AgentScope]
    links: list[Link]
    independent_knowledge_base_ids: list[Identifier]
    review_events: list[ReviewEvent]
    evidence: list[Facts]
    coverage: Facts
    limitations: list[str]


class TopologyRequest(Input):
    revision: Annotated[int, Field(ge=1)]
    knowledge_base_ids: Annotated[list[Identifier], Field(max_length=100)]
    link_ids: Annotated[list[Identifier], Field(max_length=100)]

    @model_validator(mode="after")
    def check_selection(self):
        if not self.knowledge_base_ids and not self.link_ids:
            raise ValueError("Empty scope")
        if (len(set(self.knowledge_base_ids)) != len(self.knowledge_base_ids)
                or len(set(self.link_ids)) != len(self.link_ids)):
            raise ValueError("Duplicated selection")
        return self


class TopologyItem(BaseModel):
    knowledge_base_id: Identifier
    name: str | None = None
    resolution_status: str
    data_sources: Facts | None = None
    storage: Facts | None = None


class Topology(BaseModel):
    id: Identifier
    status: str
    items: list[TopologyItem]
    knowledge_base_ids: list[Identifier]
    link_ids: list[Identifier]
    limitations: list[str]


class AgentOrientation(Input):
    orientation: Orientation = "autonomous"
    guidance_enabled: Annotated[bool, Field(strict=True)] = False

    @model_validator(mode="after")
    def compatible_orientation(self):
        self.orientation = resolve_orientation(
            self.orientation if "orientation" in self.model_fields_set else None,
            self.guidance_enabled if "guidance_enabled" in self.model_fields_set else None,
        )
        self.guidance_enabled = self.orientation == "guides"
        return self


ModelId = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]


class RecommendationModels(AgentOrientation):
    reasoning_effort: Effort | None = None
    review_enabled: Annotated[bool, Field(strict=True)] = False
    verifier_effort: Effort | None = None
    investigator_model_id: ModelId | None = None
    synthesizer_model_id: ModelId | None = None
    verifier_model_id: ModelId | None = None
    documentation_mcp: Literal["knowledge", "documentation", "both"] | None = None
    document_selector_enabled: Annotated[bool, Field(strict=True)] | None = None
    document_selector_model_id: ModelId | None = None

    @field_validator("investigator_model_id", "synthesizer_model_id", "verifier_model_id", "document_selector_model_id")
    @classmethod
    def stage_model_identifier(cls, value):
        if value and any(ch.isspace() for ch in value):
            raise ValueError("Model IDs must not contain whitespace")
        return value

    @model_validator(mode="after")
    def stage_model_orientation(self):
        if self.orientation == ORIENTATION:
            if any(value is not None for value in (self.investigator_model_id, self.synthesizer_model_id,
                    self.document_selector_enabled, self.document_selector_model_id)):
                raise ValueError("Opciones de etapas incompatibles con el motor autónomo")
            if not self.review_enabled and (self.verifier_model_id or self.verifier_effort):
                raise ValueError("Para configurar el revisor, activa la revisión técnica")
            if "prompt_caching" not in self.execution_settings.model_fields_set:
                self.execution_settings = self.execution_settings.model_copy(
                    update={"prompt_caching": AUTONOMOUS_DEFAULTS["prompt_caching"]})
            return self
        if self.reasoning_effort or self.review_enabled or self.verifier_effort:
            raise ValueError("Las opciones de razonamiento requieren el motor autónomo optimizado")
        if self.verifier_model_id and self.orientation not in {"independent_verifier", "evidence_first"}:
            raise ValueError("verifier_model_id requires a verification orientation")
        if (self.investigator_model_id or self.synthesizer_model_id) and self.orientation != "evidence_first":
            raise ValueError("Stage model overrides require evidence_first")
        if self.orientation != "evidence_first" and any(value is not None for value in (
            self.documentation_mcp, self.document_selector_enabled, self.document_selector_model_id,
        )):
            raise ValueError("Document selection and MCP options require evidence_first")
        if self.document_selector_model_id and not self.document_selector_enabled:
            raise ValueError("document_selector_model_id requires the document selector to be enabled")
        return self


class RunRecommendation(RecommendationModels):
    execution_settings: ExecutionSettings = Field(default_factory=ExecutionSettings)
    inference_connection_id: Identifier
    model_id: ModelId
    confirm: Annotated[bool, Field(strict=True)]

    @field_validator("confirm")
    @classmethod
    def confirm_inference(cls, value):
        if value is not True:
            raise ValueError("Explicit consent is required")
        return value

    @field_validator("model_id")
    @classmethod
    def model_identifier(cls, value):
        if any(ch.isspace() for ch in value):
            raise ValueError("model_id must not contain whitespace")
        return value

class RunRequest(Input):
    topology_id: Identifier
    name: Label
    history_days: Annotated[int, Field(ge=1, le=365)] = 30
    opt_in: bool = False
    recommendation: RunRecommendation | None = None


class Run(BaseModel):
    id: Identifier
    state: RunState
    stage: Stage
    scan_id: Identifier | None = None
    recommendation_run_id: Identifier | None = None
    recommendation_error: ErrorDetail | None = None
    error: ErrorDetail | None = None


class ScanSummary(BaseModel):
    id: Identifier
    name: str
    account_id: AccountId
    region: Region
    started_at: str
    finished_at: str
    status: ScanStatus
    provenance: "DiagnosticProvenanceInfo | None" = None


class DiagnosticProvenanceInfo(BaseModel):
    source: Literal["aws_live", "historical_import", "sanitized_import", "synthetic_scenario", "legacy_unknown"]
    verified: bool
    reported_account_ref: str | None = None
    reported_regions: list[str] = Field(default_factory=list)


class ImportScanRequest(Input):
    report: dict[str, Any]
    name: Label | None = None


class EvidenceModel(BaseModel):
    model_config = ConfigDict(extra="allow")


class E6Scope(EvidenceModel):
    account_ref: AccountId | None
    regions: list[Region]
    selected_cases: list[str]
    selection: list[str]


class E6Resource(EvidenceModel):
    resource_id: str
    type: str
    service: str
    name: str | None
    arn: str | None
    region: str | None
    account_ref: str | None
    attributes: Facts
    evidence_refs: list[str]


class E6Relationship(EvidenceModel):
    relationship_id: str
    from_resource_id: str
    to_resource_id: str | None
    relation_type: str
    provenance: str
    certainty: str
    reason: str | None
    evidence_refs: list[str]


class E6Unit(EvidenceModel):
    unit_id: str
    scope_refs: list[str]
    status: EvidenceStatus
    facts: Facts
    indicators: list[Facts]
    reason_codes: list[str]
    evidence_refs: list[str]
    limitations: list[str]


class E6Measurement(EvidenceModel):
    measurement_id: str
    pillar: Literal["responsibility", "visibility", "quality", "security", "compliance"]
    title: str
    status: EvidenceStatus
    units: list[E6Unit]
    summary: Facts
    reason_codes: list[str]
    evidence_refs: list[str]
    limitations: list[str]


class E6Report(EvidenceModel):
    schema_version: Literal["1.0", "1.1"]
    catalog_version: Literal["2026-11-28", "2026-12-03", "2026-12-04"]
    scan_id: Identifier
    started_at: str
    finished_at: str
    scan_status: ScanStatus
    scope: E6Scope
    resources: list[E6Resource]
    relationships: list[E6Relationship]
    measurements: Annotated[list[E6Measurement], Field(min_length=1)]
    enrichments: list[Facts]
    evidence: list[Facts]
    summary: Facts
    limitations: list[str]


    @model_validator(mode="after")
    def compatible_versions(self):
        if (self.schema_version, self.catalog_version) not in SUPPORTED_VERSIONS:
            raise ValueError("Unsupported E6 schema and catalog combination")
        return self


class ScanSnapshot(BaseModel):
    diagnostic_identity_arn: str | None = Field(default=None, exclude=True)
    name: str
    report: E6Report
    provenance: DiagnosticProvenanceInfo | None = None
    review_events: list[ReviewEvent] | None = None
    recommendations: list[Facts] | None = None


class RecommendationRequest(RecommendationModels):
    execution_settings: ExecutionSettings = Field(default_factory=ExecutionSettings)
    connection_id: Identifier | None = None
    inference_connection_id: Identifier | None = None
    model_id: ModelId | None = None

    @model_validator(mode="after")
    def selection_complete(self):
        if self.orientation == ORIENTATION and self.inference_connection_id and self.model_id is None:
            self.model_id = AUTONOMOUS_DEFAULTS["model_id"]
        if bool(self.inference_connection_id) != bool(self.model_id):
            raise ValueError("inference_connection_id and model_id are required together")
        if self.model_id and any(ch.isspace() for ch in self.model_id):
            raise ValueError("model_id must not contain whitespace")
        return self

    confirm: Annotated[bool, Field(strict=True)]

    @field_validator("confirm")
    @classmethod
    def confirm_inference(cls, value):
        if value is not True:
            raise ValueError("Explicit consent is required")
        return value


class RecommendationUsage(BaseModel):
    input_tokens: Annotated[int, Field(ge=0, strict=True)]
    output_tokens: Annotated[int, Field(ge=0, strict=True)]


class RecommendationPractice(BaseModel):
    id: str
    title: str
    url: str


class RecommendationAlternative(BaseModel):
    action: str
    condition: str
    tradeoff: str


class Recommendation(BaseModel):
    id: Identifier
    finding: str
    action: str
    reason: str
    priority: Literal["high", "medium", "low", "undetermined"]
    measurement_refs: list[str]
    unit_refs: list[str]
    resource_refs: list[str]
    evidence_refs: list[str]
    practices: list[RecommendationPractice]
    origin: Literal["ai"]
    type: Literal["SUPPORTED_OPPORTUNITY", "CONDITIONAL_IMPROVEMENT", "EVIDENCE_CHECK"] | None = None
    title: str | None = None
    rationale: str | None = None
    evidence_confidence: Literal["HIGH", "LIMITED", "UNKNOWN"] | None = None
    pillar: str | None = None
    pillars: list[str] = Field(default_factory=list)
    alternatives: list[RecommendationAlternative] = Field(default_factory=list)
    prerequisites: list[str] = Field(default_factory=list)
    tradeoffs: list[str] = Field(default_factory=list)
    missing_context: list[str] = Field(default_factory=list)
    validation_steps: list[str] = Field(default_factory=list)
    finding_refs: list[str] = Field(default_factory=list)
    knowledge_ids: list[str] = Field(default_factory=list)
    expected_benefit: str | None = None
    conditions: list[str] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    claims: list[dict[str, Any]] | None = None
    grounding: dict[str, Any] | None = None
    verification_status: Literal["supported", "questioned", "unverified"] | None = None


class Recommendations(BaseModel):
    rounds: int | None = None
    queries: int | None = None
    requested_settings: dict[str, Any] | None = None
    effective_limits: dict[str, Any] | None = None
    requested_configuration: dict[str, Any] | None = None
    effective_configuration: dict[str, Any] | None = None
    execution_status: str | None = None
    run_id: Identifier | None = None
    orientation: Orientation | None = None
    guidance_enabled: bool | None = None
    sources: list[dict[str, Any]] = Field(default_factory=list)
    limits: dict[str, Any] | None = None
    enabled: bool
    status: Literal["not_generated", "in_progress", "completed", "completed_empty", "partial", "no_findings", "failed", "cancelled", "limit_reached"]
    model_id: str | None = None
    investigator_model_id: str | None = None
    synthesizer_model_id: str | None = None
    verifier_model_id: str | None = None
    verification_trace: dict[str, Any] | None = None
    evidence_ledger: dict[str, Any] | None = None
    generated_at: str | None = None
    usage: RecommendationUsage | None = None
    items: list[Recommendation] = Field(default_factory=list)
    limitations: list[str] = Field(default_factory=list)
    no_recommendations_reason: str = ""
    latency_ms: int | None = None
    stop_reason: str | None = None
    retries: int | None = None
    versions: dict[str, Any] | None = None
    inference_config: dict[str, Any] | None = None
    retrieval_summary: dict[str, Any] | None = None
    error: ErrorDetail | None = None
    estimated_input_tokens: int | None = None
    usage_status: str | None = None
    usage_detail: dict[str, Any] | None = None
    attempts: list[dict[str, Any]] = Field(default_factory=list)
    cost_estimate: dict[str, Any] | None = None
    uses_unapproved_artifacts: bool = False
    research_trace: dict[str, Any] | None = None
    context_breakdown: dict[str, Any] | None = None


class LabTemporaryInferenceSessionRequest(Input):
    access_key_id: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    secret_access_key: Annotated[SecretStr, Field(min_length=1, max_length=128)]
    session_token: Annotated[SecretStr, Field(min_length=1, max_length=16384)]
    region: Region
    alias: Label | None = None


class LabTemporaryInferenceSession(BaseModel):
    id: Identifier
    account_id: AccountId
    name: str
    region: Region
    identity_arn: str
    principal: str
    verified_at: str
    state: Literal["verified", "expired"]


class LabDiscoverModelsRequest(Input):
    credential_source: Literal["profile", "default_chain", "temporary"] = "profile"
    profile: Label | None = None
    temporary_session_id: Identifier | None = None
    region: Region

    @model_validator(mode="after")
    def validate_discover_fields(self):
        if self.credential_source == "profile" and not self.profile:
            raise ValueError("profile is required when credential_source is 'profile'")
        if self.credential_source == "temporary" and not self.temporary_session_id:
            raise ValueError("temporary_session_id is required when credential_source is 'temporary'")
        return self


class LabInferenceInput(Input):
    credential_source: Literal["profile", "default_chain", "temporary"] = "profile"
    profile: Label | None = None
    temporary_session_id: Identifier | None = None
    access_key_id: Annotated[SecretStr, Field(min_length=1, max_length=128)] | None = None
    secret_access_key: Annotated[SecretStr, Field(min_length=1, max_length=128)] | None = None
    session_token: Annotated[SecretStr, Field(min_length=1, max_length=16384)] | None = None
    region: Region
    model_id: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=512)]
    allow_same_account_local: bool = False
    max_tokens: Annotated[int, Field(ge=256, le=16384)] = 4096
    effort: Literal["low", "medium", "high", "xhigh", "max"] | None = None
    temperature: Annotated[float, Field(ge=0.0, le=1.0)] | None = None
    read_timeout: Annotated[int, Field(ge=5, le=600)] = 120

    @model_validator(mode="after")
    def validate_inference_fields(self):
        if self.credential_source == "profile" and not self.profile:
            raise ValueError("profile is required when credential_source is 'profile'")
        if self.credential_source == "temporary":
            inline = (self.access_key_id, self.secret_access_key, self.session_token)
            if any(inline) and not all(inline):
                raise ValueError("access_key_id, secret_access_key and session_token must all be provided together")
            if not self.temporary_session_id and not all(inline):
                raise ValueError("temporary_session_id or temporary credentials are required when credential_source is 'temporary'")
        if any(ch.isspace() for ch in self.model_id):
            raise ValueError("model_id must not contain whitespace")
        return self


class LabLimitsInput(Input):
    max_context_tokens: Annotated[int, Field(ge=1000, le=500000)] = 180000
    max_output_tokens: Annotated[int, Field(ge=256, le=16384)] | None = None
    max_invocations: Annotated[int, Field(ge=1, le=5)] | None = None
    max_estimated_cost_usd: Annotated[float, Field(gt=0.0, le=100.0)] | None = None


class LabPreflightRequest(Input):
    inference: LabInferenceInput
    source_type: Literal["stored_scan", "imported_e6", "synthetic_scenario"] | None = None
    account_id: AccountId | None = None
    scan_id: Identifier | None = None
    scenario_id: str | None = None
    report: dict[str, Any] | None = None
    diagnostic_identity_arn: str | None = None
    evaluated_account_id: AccountId | None = None
    verified_test_config: bool = False



class InferenceConnectionRequest(Input):
    credential_source: Literal["profile", "default_chain", "temporary"]
    profile: Label | None = None
    region: Region
    alias: Label | None = None
    access_key_id: Annotated[SecretStr, Field(min_length=1, max_length=128)] | None = None
    secret_access_key: Annotated[SecretStr, Field(min_length=1, max_length=128)] | None = None
    session_token: Annotated[SecretStr, Field(min_length=1, max_length=16384)] | None = None
    expires_at: str | None = None

    @model_validator(mode="after")
    def credentials_complete(self):
        values = (self.access_key_id, self.secret_access_key, self.session_token)
        if self.credential_source == "profile" and not self.profile:
            raise ValueError("profile is required")
        if self.credential_source != "profile" and self.profile is not None:
            raise ValueError("profile does not belong to this credential source")
        if self.credential_source == "temporary" and not all(values):
            raise ValueError("all three temporary credentials are required")
        if self.credential_source != "temporary" and any(values):
            raise ValueError("temporary credentials do not belong to this source")
        return self


class InferenceConnection(BaseModel):
    id: Identifier
    account_id: AccountId
    name: str
    region: Region
    identity_arn: str
    verified_at: str
    state: Literal["verified", "expired"]
    expires_at: str | None = None


class RecommendationEvent(BaseModel):
    sequence: int
    kind: str
    label: str
    agent_role: Literal["recommender", "verifier"] | None = None
    stage: Literal[
        "investigation", "technical_verification", "recommendation_revision", "final_verification",
        "evidence_preparation", "evidence_research", "evidence_focused_research", "evidence_synthesis",
        "evidence_validation", "evidence_mechanical_repair", "evidence_verification", "evidence_semantic_repair",
        "evidence_reverification", "evidence_coverage",
        "evidence_document_selection",
    ] | None = None
    elapsed_seconds: float
    rounds: int = 0
    queries: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage_status: Literal["measured", "partial", "unknown"] | None = None
    estimated_cost_usd: float | None = None
    measurement_id: str | None = None
    topic: str | None = None
    title: str | None = None
    url: str | None = None
    query: str | None = None
    finding_ref: str | None = None
    source_id: str | None = None
    search_params: dict[str, Any] | None = None
    read_params: dict[str, Any] | None = None
    duration_ms: int | None = None
    results_count: int | None = None
    round_input_tokens: int | None = None
    round_output_tokens: int | None = None

class LocalRecommendationExport(BaseModel):
    status: Literal["pending", "completed", "partial", "failed"]
    path: str | None = None


class RecommendationRun(BaseModel):
    run_id: Identifier
    scan_id: Identifier
    account_id: AccountId
    status: Literal["queued", "running", "cancelling", "cancelled", "completed", "completed_empty", "partial", "failed", "limit_reached"]
    generated_at: str
    model_id: str | None = None
    investigator_model_id: str | None = None
    synthesizer_model_id: str | None = None
    verifier_model_id: str | None = None
    orientation: Orientation | None = None
    guidance_enabled: bool | None = None
    requested_settings: dict[str, Any] = Field(default_factory=dict)
    effective_limits: dict[str, Any] = Field(default_factory=dict)
    requested_configuration: dict[str, Any] | None = None
    effective_configuration: dict[str, Any] | None = None
    events: list[RecommendationEvent] = Field(default_factory=list)
    last_sequence: int = 0
    next_after: int = 0
    has_more: bool = False
    elapsed_seconds: float = 0
    rounds: int = 0
    queries: int = 0
    input_tokens: int | None = None
    output_tokens: int | None = None
    usage_status: Literal["measured", "partial", "unknown"] | None = None
    estimated_cost_usd: float | None = None
    error: ErrorDetail | None = None
    items: list[Recommendation] = Field(default_factory=list)
    result: Recommendations | None = None
    local_export: LocalRecommendationExport | None = None
