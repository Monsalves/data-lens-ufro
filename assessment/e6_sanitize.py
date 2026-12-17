"""Project E6 evidence into a shareable report using only local, deterministic rules."""

from collections import Counter
from datetime import datetime
from hashlib import sha256
import json
import math
import re

from collections.abc import Mapping

from .e6_catalog import CATALOG, ENRICHMENTS, SUPPORTED_VERSIONS
from .e6_export_schema import FIELDS, INDICATORS, LIMITATIONS, PUBLIC_TOKENS
from .e6_html import validate
from .e6_model import STATES
from .e6_public_aws import (
    IAM_OPERATORS, SDK_SERVICES, aws_error_codes, aws_operations, aws_regions,
    iam_action, iam_condition_key, public_models,
)


ACCOUNT = re.compile(r"[0-9]{12}")
ISO_TIME = re.compile(r"\d{4}-\d{2}-\d{2}(?:T\d{2}:\d{2}:\d{2}(?:\.\d{1,9})?(?:Z|[+-]\d{2}:\d{2})?)?")
NUMERIC_INDICATOR = re.compile(
    r"(?:replica_region|log_destination_region|backup_rule_observed|log_retention_mode)_\d{1,6}"
)
PRIVATE_FIELD = re.compile(
    r"credential|password|authorization|secret|accesskey|apikey|token(?!s$)|cookie|"
    r"(?:ssostart|endpoint|url|hostname|ipaddress)",
    re.IGNORECASE,
)
# Some known technical options contain the word token. They carry counts, not credentials.
TOKEN_COUNTS = {"maxTokens", "overlapTokens", "approximate_max_tokens"}
UNIT_REFERENCE_LISTS = {"unit_ids", "unit_refs"}
REFERENCE_LISTS = UNIT_REFERENCE_LISTS | {
    "evidence_refs", "scope_refs", "selected_cases",
    "resource_refs", "destination_refs", "possible_orphans_sample", "active_trail_refs",
    "policy_refs", "resources_queried", "action_refs", "model_refs",
}
IDENTIFIERS = {
    "scan_id", "resource_id", "relationship_id", "evidence_id", "unit_id",
    "from_resource_id", "to_resource_id", "discovery_report_id", "native_id",
    "job_id", "request_id", "document_ref", "pdf_key", "pdf", "source_key",
    "document_key", "sidecar_key", "metadata_key", "metadata_json",
}
ACCOUNT_FIELDS = {"account", "account_ref", "account_id", "AccountId", "ExpectedBucketOwner",
                  "owner_account_ref", "external_account_refs", "evaluated_account_id"}
IDENTIFYING_TEXT = {
    "name", "key", "namespace", "jurisdiction_label", "prefix", "prefix_filter", "index_scope",
    "prefixes", "object_prefixes", "objectPrefixes", "Prefix",
    "prefix_filters", "source_prefixes", "resource_patterns", "declared_resource_patterns",
    "matched_resource_patterns", "not_resources", "not_principals", "principals",
    "key_id", "ownership_candidates", "custom_tag_keys", "custom_metadata_keys",
    "aws_generated_tag_keys",
}
DROP_VALUES = {
    "value_preview", "tags", "custom_metadata_values", "error_message", "status_reason",
    "failure_reasons", "last_delivery_error", "last_cloudwatch_delivery_error",
    "scope_condition_values", "request_summary", "tags_read_values",
    "description", "display_name", "metadata", "sid",
}
CODE_KEYS = {"reason", "reason_code", "reason_codes", "coverage_reason_codes", "error_code", "identifier_fallback_reason"}
COUNT_MAPS = {
    "status_counts", "units_status_counts", "enrichments_status_counts",
    "algorithms_counts", "bedrock_status_counts", "by_severity", "counts_by_type",
    "occurrences_by_data_type", "by_compliance_status",
    "identities_examined_by_type", "keys_counts",
}
ARN_KINDS = {
    "aoss": {"collection", "index"},
    "backup": {"backup-vault", "recovery-point", "backup-plan"},
    "bedrock": {"knowledge-base", "agent", "agent-alias", "data-source", "foundation-model", "custom-model",
                "provisioned-model", "imported-model", "inference-profile", "application-inference-profile",
                "guardrail", "prompt"},
    "bedrock-agentcore": {"runtime", "runtime-endpoint", "gateway", "memory"},
    "cloudtrail": {"trail", "eventdatastore"},
    "cloudwatch": {"alarm"},
    "dynamodb": {"table"},
    "ec2": {"vpc", "vpc-endpoint"},
    "guardduty": {"detector", "malware-protection-plan"},
    "iam": {"role", "user", "policy", "group", "instance-profile", "oidc-provider", "saml-provider"},
    "kms": {"key", "alias"},
    "lambda": {"function", "layer", "event-source-mapping"},
    "logs": {"log-group", "delivery", "delivery-source", "delivery-destination"},
    "opensearchserverless": {"collection", "index"},
    "s3": {"accesspoint"},
    "s3vectors": {"bucket", "index", "vector-bucket"},
    "sts": {"assumed-role", "federated-user"},
}
ARN_PARTITIONS = {"aws", "aws-cn", "aws-us-gov", "aws-iso", "aws-iso-b", "aws-iso-e", "aws-iso-f"}
WITHHELD = "Detalle omitido para compartir el diagnóstico."
EXPORT_NOTE = ("Exportación saneada. Las referencias privadas se sustituyen con identificadores ficticios. "
               "La extensión sanitization registra las omisiones.")
EXPORT_LIMITATIONS = (
    "Los alias solo se pueden comparar dentro de esta exportación.",
    "Los patrones ARN representan la forma y los comodines, con segmentos privados ficticios.",
    "El vocabulario se limita a los catálogos públicos empaquetados y al modelo local del SDK.",
    "Los parámetros de consulta y los valores sensibles de condiciones se omiten.",
)
CONTROLLED_LIMITATIONS = LIMITATIONS | frozenset(EXPORT_LIMITATIONS) | frozenset({EXPORT_NOTE})
CONTROLLED_LIMITATION_PATTERNS = (
    re.compile(r"^Hasta \d{1,4} páginas por listado\. Las muestras no se extrapolan\.$"),
    re.compile(r"^Escaneo detenido: [A-Z0-9_]+\.$"),
)
AWS_METRIC_NAMESPACES = frozenset({
    "AWS/Bedrock/KnowledgeBases",
    "AWS/AOSS",
    "AWS/S3",
    "AWS/Bedrock",
    "AWS/Lambda",
    "AWS/KMS",
    "AWS/CloudTrail",
    "AWS/Backup",
    "AWS/GuardDuty",
})
AWS_OFFICIAL_METRICS_BY_NAMESPACE = {
    "AWS/Bedrock/KnowledgeBases": frozenset({
        "Invocations", "ClientErrors", "ServerErrors", "Throttles",
        "InvocationLatency", "RawDataSize", "IngestionJobSuccess", "IngestionJobFailed",
    }),
    "AWS/AOSS": frozenset({
        "SearchableDocuments", "SearchRequestErrors", "SearchRequestLatency", "SearchRequestRate",
        "IngestionRequestErrors", "IngestionRequestLatency", "StorageUsedInS3", "StorageUsedInHot",
        "2xx", "4xx", "5xx", "IndexingOCU", "SearchOCU",
    }),
    "AWS/S3": frozenset({
        "BucketSizeBytes", "NumberOfObjects", "AllRequests", "GetRequests", "PutRequests",
        "DeleteRequests", "HeadRequests", "ListRequests", "4xxErrors", "5xxErrors",
        "BytesDownloaded", "BytesUploaded", "FirstByteLatency", "TotalRequestLatency",
    }),
    "AWS/Bedrock": frozenset({
        "Invocations", "InvocationLatency", "InvocationClientErrors", "InvocationServerErrors",
        "InvocationThrottles", "InputTokenCount", "OutputTokenCount",
    }),
    "AWS/Lambda": frozenset({
        "Invocations", "Errors", "Duration", "Throttles", "ConcurrentExecutions",
    }),
    "AWS/KMS": frozenset({
        "SecondsUntilKeyMaterialExpiration",
    }),
    "AWS/CloudTrail": frozenset({
        "ErrorCount", "EventCount",
    }),
    "AWS/Backup": frozenset({
        "NumberOfBackupJobsCompleted", "NumberOfBackupJobsFailed", "NumberOfCopyJobsCompleted",
        "NumberOfCopyJobsFailed", "NumberOfRestoreJobsCompleted", "NumberOfRestoreJobsFailed",
    }),
    "AWS/GuardDuty": frozenset({
        "FindingCount",
    }),
}
ALL_OFFICIAL_AWS_METRICS = frozenset().union(*AWS_OFFICIAL_METRICS_BY_NAMESPACE.values())
OFFICIAL_METRIC_OPERATIONS = frozenset({"Retrieve", "RetrieveAndGenerate", "Ingest"})
ACTION_FIELDS = set("""
actions not_actions declared_actions actions_declared actions_after_unconditional_deny_and_boundary
effective_actions account_wide_actions kb_scoped_actions scope_derived_actions
""".split())
CONDITION_FIELDS = set("""
condition_keys deny_condition_keys trust_condition_keys perimeter_condition_keys identity_source_conditions exceptions
""".split())
PATTERN_FIELDS = {
    "resource_patterns", "declared_resource_patterns", "matched_resource_patterns", "not_resources",
    "other_writers", "patterns", "grantee", "destination_vault",
}
PREFIX_FIELDS = {
    "prefix", "prefix_filter", "prefix_filters", "source_prefixes", "prefixes",
    "object_prefixes", "objectPrefixes", "Prefix",
}
MODEL_FIELDS = {"model_arn", "embedding_model_arn", "embedding_model", "model_id", "embedding_model_id", "parsing_model_arn"}
REGION_FIELDS = set("""
region regions arn_region home_region destination_region evaluated_region possible_regions
embedding_possible_regions parsing_possible_regions
""".split())
METADATA_FIELD_KEYS = {"description"}
LOCATION_BASES = {
    "ARN o configuración E5",
    "S3 GetBucketLocation o cabecera de HeadBucket",
    "GetBucketReplication y GetBucketLocation",
    "AWS Backup",
    "GetInferenceProfile",
    "CloudWatch Logs delivery",
}
ACL_TYPES = {"CanonicalUser", "AmazonCustomerByEmail", "Group"}
ACL_PERMISSIONS = {"FULL_CONTROL", "WRITE", "WRITE_ACP", "READ", "READ_ACP"}
ALARM_STATES = frozenset({"ALARM", "OK", "INSUFFICIENT_DATA"})
KMS_KEY_STATES = frozenset({
    "Enabled", "Disabled", "PendingDeletion", "PendingImport",
    "PendingReplicaDeletion", "Unavailable", "Updating", "Creating",
})
KMS_GRANT_OPERATIONS = frozenset({
    "Decrypt", "Encrypt", "GenerateDataKey", "GenerateDataKeyWithoutPlaintext",
    "ReEncryptFrom", "ReEncryptTo", "Sign", "Verify", "GetPublicKey",
    "CreateGrant", "RetireGrant", "DescribeKey", "GenerateDataKeyPair",
    "GenerateDataKeyPairWithoutPlaintext", "GenerateMac", "VerifyMac", "DeriveSharedSecret",
})
LOGGING_DESTINATION_TYPES = frozenset({"S3", "CWL", "FH", "XRAY"})
GUARDDUTY_PLAN_STATUSES = frozenset({"ACTIVE", "WARNING", "ERROR"})
FIELD_TOKENS = {
    "object_ownership": {"BucketOwnerEnforced", "BucketOwnerPreferred", "ObjectWriter"},
    "distance_metric": {"cosine", "euclidean", "l2", "innerproduct", "hamming"},
    "data_deletion_policy": {"DELETE", "RETAIN"},
    "kb_deletion_policy": {"DELETE", "RETAIN"},
    "effect": {"Allow", "Deny"},
    "permissions_categories": {"read", "write", "delete", "wildcard"},
    "versioning_status": {"Enabled", "Suspended", "Disabled", "unversioned", "not_configured", "unknown"},
    "data_type": {"float32", "float16", "float", "binary", "FLOAT32", "FLOAT16", "BINARY", "byte", "long", "integer", "double", "keyword"},
    "permission": ACL_PERMISSIONS,
    "grantee_type": ACL_TYPES,
    "encryption_scope": {"storage", "managed_storage", "ingestion_transient", "key", "source_and_managed_storage"},
    "linked_functions": {"knowledge_base", "agent", "gateway", "gateway_lambda"},
    "default_mode": {"GOVERNANCE", "COMPLIANCE"},
    "profile_type": {"SYSTEM_DEFINED", "APPLICATION"},
    "stage": {"POST_CHUNKING"},
    "comparison_operator": {
        "GreaterThanOrEqualToThreshold", "GreaterThanThreshold",
        "LessThanThreshold", "LessThanOrEqualToThreshold",
        "LessThanLowerOrGreaterThanUpperThreshold", "LessThanLowerThreshold",
        "GreaterThanUpperThreshold",
    },
}
FIELD_TOKENS["distanceMetric"] = FIELD_TOKENS["distance_metric"]
FIELD_TOKENS["dataType"] = FIELD_TOKENS["data_type"]
FIELD_TOKENS["expected_data_type"] = FIELD_TOKENS["data_type"]
FIELD_TOKENS["observed_data_type"] = FIELD_TOKENS["data_type"]
FIELD_TOKENS["dataDeletionPolicy"] = FIELD_TOKENS["data_deletion_policy"]
EXTRA_FIELDS = MODEL_FIELDS | FIELD_TOKENS.keys() | UNIT_REFERENCE_LISTS | {"embeddingModelArn", "dataDeletionPolicy"}
ROOT_FIELDS = set("""
schema_version catalog_version scan_id started_at finished_at scan_status scope resources relationships
measurements enrichments evidence summary limitations omitted_operations
""".split())
AOSS_DATA_ACCESS_PERMISSIONS = frozenset({
    "aoss:*",
    "aoss:CreateCollectionItems",
    "aoss:DeleteCollectionItems",
    "aoss:UpdateCollectionItems",
    "aoss:DescribeCollectionItems",
    "aoss:CreateIndex",
    "aoss:DeleteIndex",
    "aoss:UpdateIndex",
    "aoss:DescribeIndex",
    "aoss:ReadDocument",
    "aoss:WriteDocument",
})
PRIVATE_SPELLING = re.compile(
    r"(?:AKIA|ASIA|AIDA|AROA)[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?i:bearer) [A-Za-z0-9._~+/=-]{8,}|"
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}|"
    r"(?<![\d.])(?:\d{1,3}\.){3}\d{1,3}(?![\d.])"
)
_S3_URI_RE = re.compile(r"s3://", re.IGNORECASE)
_PRIVATE_ARN_RE = re.compile(r"arn:aws[a-z0-9-]*:[a-z0-9-]+:[a-z0-9-]*:[0-9*]*:[^\s\"',}\]]+")
_PUBLIC_FOUNDATION_MODEL_ARN_RE = re.compile(
    r"^arn:aws:bedrock:[a-z0-9-]+::foundation-model/[A-Za-z0-9._:-]+$"
)
ERROR_CODES = frozenset("""
AccessDenied AccessDeniedException UnauthorizedOperation UnauthorizedException Forbidden ForbiddenException
ExpiredToken ExpiredTokenException InvalidAccessKeyId InvalidClientTokenId SignatureDoesNotMatch
UnrecognizedClientException ValidationException ValidationError BadRequestException UnknownOperationException
ResourceNotFoundException NotFound NotFoundException NoSuchEntity NoSuchPolicy NoSuchBucket NoSuchKey
NoSuchBucketPolicy NoSuchOwnershipControls NoSuchPublicAccessBlockConfiguration NoSuchLifecycleConfiguration
NoSuchTagSet NoSuchTagSetError NoSuchVectorBucketPolicy BucketNotFoundException NoSuchReplicationConfiguration
ReplicationConfigurationNotFoundError ObjectLockConfigurationNotFoundError OwnershipControlsNotFoundError
ServerSideEncryptionConfigurationNotFoundError NoSuchConfiguration InvalidAccessException InvalidRequest
InternalError InternalFailure InternalServerException InternalServiceException LimitExceededException
OperationNotSupported Exception Throttling ThrottlingException TooManyRequestsException SlowDown
ServiceUnavailable ServiceUnavailableException ConflictException RequestTimeout RequestTimeoutException
UnsupportedOperation UnsupportedOperationException NotImplemented ServiceQuotaExceededException
MalformedPolicyDocument InvalidParameterValue InvalidParameterException
""".split())
MAPPING_FIELDS = COUNT_MAPS | {
    "scope", "attributes", "resources", "relationships", "evidence", "measurements", "units",
    "indicators", "enrichments", "summary", "facts", "by_pillar", "history_window", "window",
    "locations_by_role", "conditions", "principals", "principals_summary", "not_principals",
    "count", "ownership_candidates", "detections", "replication_delete_marker_status",
    "plan_copy_actions", "DataResources", "FieldSelectors", "EventSelectors",
    "AdvancedEventSelectors", "omitted_operations", "recurring_reasons", "And", "Filter", "Filters",
} | set("""
account_public_access_block acl_grants alarms allow_statements backup_destinations backup_retention
account basic_fields bedrock block_public_access boundary_statements bucket bucket_policy bucket_public_access_block calculated_lifecycle
candidate_sample chunking classification_tags documented_default cloudtrail cloudwatch combined compatibility condition_summary
config configuration configured_rules coverage data_access_rules datapoints default_retention deny_statements
dimensions document_metadata document_status_sample documents embeddings encryption event_coverage
expiration field_support filters findings fixedSizeChunkingConfiguration geo_edges grants grants_summary
guardduty hierarchicalChunkingConfiguration identities ingestion_stats jobs key_details latest_complete_job
levelConfigurations lifecycle linked_ingestion_window_ref locations log_destinations logging_destinations
logs_retention macie managed_configuration metrics missing_fields native_public_block network_rules
noncurrent_expiration noncurrent_transitions object_lock object_sample observations occurrence_details optional_fields
pairs_sample parsing plan_rule_lifecycle plans policy_statements policies policy_summary processing_profiles public_access_block
replication_rules required_observations retention rules s3_lifecycle scope_resolution secure_transport_deny_statements
selectors semanticChunkingConfiguration sidecar_coverage source_bucket_plans source_listing_complete
statements statistics storage tls_version_restrictions model_refs write_delete_grants trails transformations transitions trust_statements
value_sources vector_index wildcard_statements
""".split())
SCALAR_FIELDS = (ACCOUNT_FIELDS - {"external_account_refs"}) | MODEL_FIELDS | {
    "error_code", "error_message", "operation", "outcome", "service", "value", "Value",
    "resource_id", "relationship_id", "evidence_id", "unit_id", "statement_ref", "policy_ref",
    "region", "arn", "status", "name", "numerator", "denominator", "scan_id",
}
PATTERN_PARTS = re.compile(r"([*?/:])")
ARN_SERVICES = SDK_SERVICES | {"aws-marketplace", "aoss", "monitoring", "execute-api"}

def _timestamp(value):
    if not isinstance(value, str) or not ISO_TIME.fullmatch(value):
        return None
    try:
        datetime.fromisoformat(value)
    except ValueError:
        return None
    return value


def _text_atoms(value):
    if isinstance(value, dict):
        for key, child in value.items():
            yield key
            yield from _text_atoms(child)
    elif isinstance(value, list):
        for child in value:
            yield from _text_atoms(child)
    elif isinstance(value, str):
        yield value


def _unselected_ingestion_link(link, measurements):
    # The collector emits the CAL-07 hint even in a VIS-only scan.
    return (isinstance(link, Mapping) and link.get("measurement_id") == "CAL-07" and
            "CAL-07" not in measurements and link.get("unit_id") is None and
            all(link.get(field) in (None, []) for field in UNIT_REFERENCE_LISTS))


def _append(path, item):
    return path + (str(item),)


SANITIZER_VERSION = "2.3"

MACIE_FINDING_TYPE_RE = re.compile(
    r"^SensitiveData:S3Object/(?:Personal|Financial|Credentials|CustomIdentifier|Multiple)$"
)
MACIE_DETECTION_TYPES = frozenset({
    "PERSONAL_INFORMATION",
    "FINANCIAL_INFORMATION",
    "CREDENTIALS",
    "CUSTOM_IDENTIFIER",
    "EMAIL_ADDRESS",
    "PHONE_NUMBER",
    "NAME",
    "ADDRESS",
    "DATE_OF_BIRTH",
    "IP_ADDRESS",
    "MAC_ADDRESS",
    "CREDIT_CARD_NUMBER",
    "CREDIT_CARD_EXPIRATION",
    "CREDIT_CARD_SECURITY_CODE",
    "BANK_ACCOUNT_NUMBER",
    "AWS_CREDENTIALS",
    "OPENSSH_PRIVATE_KEY",
    "PGP_PRIVATE_KEY",
    "PKCS",
    "PUTTY_PRIVATE_KEY",
    "USA_SOCIAL_SECURITY_NUMBER",
    "USA_PASSPORT_NUMBER",
    "USA_DRIVERS_LICENSE",
    "USA_HEALTHCARE_NPI",
    "USA_MEDICARE_BENEFICIARY_ID",
    "USA_INDIVIDUAL_TAXPAYER_IDENTIFICATION_NUMBER",
    "USA_DEA_NUMBER",
    "LATIN_AMERICA_TAX_ID",
    "CL_NATIONAL_IDENTIFICATION_NUMBER",
    "ES_NATIONAL_IDENTIFICATION_NUMBER",
    "UK_NATIONAL_INSURANCE_NUMBER",
    "CA_SOCIAL_INSURANCE_NUMBER",
    "DRIVER_ID",
    "PASSPORT_NUMBER",
    "TAX_ID",
    "NATIONAL_IDENTIFICATION_NUMBER",
    "HEALTH_INSURANCE_CLAIM_NUMBER",
})


def is_public_macie_type(value):
    return isinstance(value, str) and (
        bool(MACIE_FINDING_TYPE_RE.fullmatch(value)) or value in MACIE_DETECTION_TYPES
    )


NORMALIZED_FAILURE_REASON_CATEGORIES = frozenset({
    "ACCESS_DENIED",
    "THROTTLING",
    "VALIDATION_ERROR",
    "RESOURCE_NOT_FOUND",
    "SERVICE_UNAVAILABLE",
    "TRANSIENT_ERROR",
    "TIMEOUT",
    "QUOTA_EXCEEDED",
    "INTERNAL_ERROR",
    "UNSUPPORTED_FORMAT",
    "FILE_SIZE_LIMIT_EXCEEDED",
    "ENCRYPTION_ERROR",
    "MOTIVO_LIBRE_OMITIDO",
    "UNKNOWN_REASON",
})

_FAILURE_REASON_CODE_MAP = {
    "ACCESSDENIED": "ACCESS_DENIED",
    "ACCESSDENIEDEXCEPTION": "ACCESS_DENIED",
    "UNAUTHORIZEDOPERATION": "ACCESS_DENIED",
    "UNAUTHORIZEDEXCEPTION": "ACCESS_DENIED",
    "FORBIDDEN": "ACCESS_DENIED",
    "FORBIDDENEXCEPTION": "ACCESS_DENIED",
    "INVALIDACCESSEXCEPTION": "ACCESS_DENIED",
    "THROTTLING": "THROTTLING",
    "THROTTLINGEXCEPTION": "THROTTLING",
    "TOOMANYREQUESTSEXCEPTION": "THROTTLING",
    "SLOWDOWN": "THROTTLING",
    "LIMITEXCEEDEDEXCEPTION": "THROTTLING",
    "VALIDATIONEXCEPTION": "VALIDATION_ERROR",
    "VALIDATIONERROR": "VALIDATION_ERROR",
    "BADREQUESTEXCEPTION": "VALIDATION_ERROR",
    "INVALIDPARAMETERVALUE": "VALIDATION_ERROR",
    "INVALIDPARAMETEREXCEPTION": "VALIDATION_ERROR",
    "INVALIDREQUEST": "VALIDATION_ERROR",
    "RESOURCENOTFOUNDEXCEPTION": "RESOURCE_NOT_FOUND",
    "NOTFOUND": "RESOURCE_NOT_FOUND",
    "NOTFOUNDEXCEPTION": "RESOURCE_NOT_FOUND",
    "NOSUCHBUCKET": "RESOURCE_NOT_FOUND",
    "NOSUCHKEY": "RESOURCE_NOT_FOUND",
    "NOSUCHENTITY": "RESOURCE_NOT_FOUND",
    "SERVICEUNAVAILABLE": "SERVICE_UNAVAILABLE",
    "SERVICEUNAVAILABLEEXCEPTION": "SERVICE_UNAVAILABLE",
    "REQUESTTIMEOUT": "TIMEOUT",
    "REQUESTTIMEOUTEXCEPTION": "TIMEOUT",
    "SERVICEQUOTAEXCEEDEDEXCEPTION": "QUOTA_EXCEEDED",
    "INTERNALERROR": "INTERNAL_ERROR",
    "INTERNALFAILURE": "INTERNAL_ERROR",
    "INTERNALSERVEREXCEPTION": "INTERNAL_ERROR",
    "INTERNALSERVICEEXCEPTION": "INTERNAL_ERROR",
}
_FAILURE_CODE_PREFIX_RE = re.compile(r"^([A-Za-z][A-Za-z0-9_]{2,79})(?=[:\s]|$)")


def normalize_failure_reason(raw_reason):
    """Project an ingestion failure reason strictly into a closed public category.

    Returns ``(category, is_exact_preserved, is_safe_code)``. Never returns free text.
    """
    if not isinstance(raw_reason, str) or not raw_reason.strip():
        return "UNKNOWN_REASON", False, False
    stripped = raw_reason.strip()
    if stripped in NORMALIZED_FAILURE_REASON_CATEGORIES:
        return stripped, True, True
    upper_compact = re.sub(r"[^A-Za-z0-9]", "", stripped).upper()
    if stripped in ERROR_CODES and upper_compact in _FAILURE_REASON_CODE_MAP:
        return _FAILURE_REASON_CODE_MAP[upper_compact], False, True
    match = _FAILURE_CODE_PREFIX_RE.match(stripped)
    if match:
        prefix = match.group(1)
        if prefix in NORMALIZED_FAILURE_REASON_CATEGORIES:
            return prefix, False, False
        prefix_compact = re.sub(r"[^A-Za-z0-9]", "", prefix).upper()
        if prefix_compact in _FAILURE_REASON_CODE_MAP:
            return _FAILURE_REASON_CODE_MAP[prefix_compact], False, False
    return "UNKNOWN_REASON", False, False


AUDIT_BY_TYPE_KEYS = (
    "preserved",
    "pseudonymized",
    "sensitive_removed",
    "redundant_removed",
    "dropped_missing_rule",
    "technical_value_transformed",
    "potential_semantic_loss",
    "confirmed_semantic_loss",
    "adapter_omitted",
)

AUDIT_R14_CATEGORIES = (
    "preserved",
    "semantic_normalization",
    "pseudonymized_identifier",
    "deliberate_omission",
    "potential_loss",
    "confirmed_loss",
)


def classify_audit_category(record):
    """Map a transformation record into one of the 6 R1.4 audit categories."""
    explicit = record.get("audit_category")
    if explicit in AUDIT_R14_CATEGORIES:
        return explicit
    ttype = record.get("transformation_type")
    rule = record.get("rule") or ""
    if ttype == "preserved":
        return "preserved"
    if ttype == "confirmed_semantic_loss":
        return "confirmed_loss"
    if ttype in {"potential_semantic_loss", "potential_technical_loss"}:
        return "potential_loss"
    if ttype == "dropped_missing_rule":
        return "deliberate_omission" if record.get("sensitivity_class") == "C" else "potential_loss"
    if ttype == "pseudonymized":
        return "pseudonymized_identifier"
    if ttype == "technical_value_transformed":
        if rule in {"OPAQUE_REFERENCE_MAP", "OPAQUE_EXTERNAL_ACCOUNT_MAP", "OPAQUE_BOUNDARY_REF_MAP"}:
            return "pseudonymized_identifier"
        return "semantic_normalization"
    if ttype in {"sensitive_removed", "redundant_removed", "adapter_omitted"}:
        return "deliberate_omission"
    return "potential_loss"

_AUDIT_SECRET_RE = re.compile(
    r"(?:AKIA|ASIA|AIDA|AROA)[A-Z0-9]{16}|-----BEGIN [A-Z ]*PRIVATE KEY-----|"
    r"(?i:bearer\s+\S+)|"
    r"(?i:(?:secret[_ -]?access[_ -]?key|session[_ -]?token|password|client[_ -]?secret|api[_ -]?key)\s*[:=]\s*\S+)"
)


def _format_json_path(path):
    if not path:
        return "$"
    parts = ["$"]
    for segment in path:
        seg = str(segment)
        if seg.isdigit():
            parts.append(f"[{seg}]")
        else:
            parts.append(f".{seg}")
    return "".join(parts)


def _normalize_json_path(path):
    if not path:
        return "$"
    parts = ["$"]
    for segment in path:
        seg = str(segment)
        if seg.isdigit():
            parts.append("[]")
        else:
            parts.append(f".{seg}")
    return "".join(parts)


def _has_private_text(value, reserved_accounts=()):
    if not isinstance(value, str):
        return False
    if PRIVATE_SPELLING.search(value) or _AUDIT_SECRET_RE.search(value) or _S3_URI_RE.search(value):
        return True
    for arn_match in _PRIVATE_ARN_RE.finditer(value):
        if not _PUBLIC_FOUNDATION_MODEL_ARN_RE.fullmatch(arn_match.group()):
            return True
    for acct_match in re.finditer(r"(?<![0-9])[0-9]{12}(?![0-9])", value):
        if not reserved_accounts or acct_match.group() in reserved_accounts:
            return True
    return False


def _is_safe_technical_original_value(value, reserved_accounts):
    if value is None or isinstance(value, bool):
        return True
    if isinstance(value, (int, float)):
        if isinstance(value, float) and not math.isfinite(value):
            return False
        if type(value) is int and str(value) in reserved_accounts and ACCOUNT.fullmatch(str(value)):
            return False
        return True
    if isinstance(value, str):
        if len(value) > 200:
            return False
        if _has_private_text(value, reserved_accounts):
            return False
        return True
    return False


class _Projection:
    def __init__(self, report, *, capture_audit=False, allow_original_values=False):
        self.aliases = {}
        self.accounts = {}
        self.arns = {}
        self.interventions = Counter()
        self.omissions = Counter()
        self.capture_audit = bool(capture_audit)
        self.allow_original_values = bool(allow_original_values)
        self.audit_transformations = []
        self.preserved_count = 0
        self.reserved = set(_text_atoms(report))
        self.reserved_accounts = {
            match.group() for text in self.reserved
            for match in re.finditer(r"(?<![0-9])[0-9]{12}(?![0-9])", text)
        }
        self.next_account = 900_000_000_001
        self.next_alias = 1
        self.account(report["scope"].get("account_ref"))
        self.measurement_ids_by_index = [row["measurement_id"] for row in report["measurements"]]
        self.measurement_ids = set(self.measurement_ids_by_index)
        self.primary = {}
        for rows, key, kind in (
            (report["resources"], "resource_id", "recurso"),
            (report["relationships"], "relationship_id", "relacion"),
            (report["evidence"], "evidence_id", "consulta"),
            ([unit for m in report["measurements"] for unit in m["units"]], "unit_id", "unidad"),
        ):
            originals = [row[key] for row in rows]
            if any(not isinstance(value, str) or not value for value in originals) or len(set(originals)) != len(originals):
                raise SanitizationError("Hay identificadores primarios duplicados o inválidos.")
            for value in originals:
                if value in self.primary:
                    raise SanitizationError("Un identificador primario designa entidades de tipos distintos.")
                self.primary[value] = kind
                self.alias(value, kind)

    def _measurement_id_for_path(self, path):
        if len(path) >= 2 and path[0] == "measurements" and str(path[1]).isdigit():
            idx = int(path[1])
            if 0 <= idx < len(self.measurement_ids_by_index):
                return self.measurement_ids_by_index[idx]
        return None

    def _mark_preserved(self):
        if self.capture_audit:
            self.preserved_count += 1

    def intervene(self, category, path, *, omit=False):
        self.interventions[category] += 1
        if omit:
            self.omissions[(path, category)] += 1

    def _record_transformation(
        self,
        path,
        *,
        transformation_type,
        reason,
        rule,
        data_classification,
        sensitivity_class=None,
        original_value=None,
        result_value=None,
        field=None,
        missing_rule_category=None,
    ):
        if not self.capture_audit:
            return
        if sensitivity_class is None:
            sensitivity_class = {
                "technical_public_or_synthetic": "A",
                "identifying_private": "B",
                "sensitive": "C",
                "redundant_metadata": "A",
            }.get(data_classification, "D")
        exposed_original = None
        omitted_reason = None
        if data_classification == "technical_public_or_synthetic":
            if self.allow_original_values:
                if _is_safe_technical_original_value(original_value, self.reserved_accounts):
                    exposed_original = original_value
                else:
                    omitted_reason = "unsafe_or_complex_value_omitted"
            else:
                omitted_reason = "original_values_disabled_by_policy"
        elif data_classification == "sensitive":
            omitted_reason = "sensitive_or_private_data_never_exported"
        elif data_classification == "identifying_private":
            omitted_reason = "identifying_private_data_omitted"
        elif data_classification == "redundant_metadata":
            if self.allow_original_values and _is_safe_technical_original_value(original_value, self.reserved_accounts):
                exposed_original = original_value
            else:
                omitted_reason = "original_values_disabled_by_policy" if not self.allow_original_values else "complex_value_omitted"
        else:
            omitted_reason = "unclassified_value_omitted"

        entry = {
            "stage": "sanitizer",
            "path": _format_json_path(path),
            "normalized_path": _normalize_json_path(path),
            "measurement_id": self._measurement_id_for_path(path),
            "field": field if field is not None else (str(path[-1]) if path else None),
            "transformation_type": transformation_type,
            "sensitivity_class": sensitivity_class,
            "reason": reason,
            "rule": rule,
            "data_classification": data_classification,
            "original_value": exposed_original,
            "result_value": result_value,
        }
        entry["audit_category"] = classify_audit_category(entry)
        if omitted_reason is not None:
            entry["original_value_omitted_reason"] = omitted_reason
        if missing_rule_category is not None:
            entry["missing_rule_category"] = missing_rule_category
        self.audit_transformations.append(entry)

    def alias(self, value, kind="referencia"):
        if value not in self.aliases:
            alias = f"{kind}-{self.next_alias:04d}"
            while alias in self.reserved:
                self.next_alias += 1
                alias = f"{kind}-{self.next_alias:04d}"
            self.next_alias += 1
            self.aliases[value] = alias
        return self.aliases[value]

    def account(self, value):
        if not isinstance(value, str) or not ACCOUNT.fullmatch(value):
            return None
        if value not in self.accounts:
            while str(self.next_account) in self.reserved_accounts:
                self.next_account += 1
            self.accounts[value] = str(self.next_account)
            self.next_account += 1
        return self.accounts[value]

    def pattern(self, value, namespace, kind=None):
        parts = PATTERN_PARTS.split(value)
        projected = []
        if kind is not None:
            projected.append(parts[0])
            parts[0] = ""
        for index, part in enumerate(parts):
            if not part or PATTERN_PARTS.fullmatch(part):
                projected.append(part)
            else:
                projected.append(self.alias((namespace, "".join(parts[:index + 1])), "segmento"))
        return "".join(projected)

    def arn(self, value):
        if value in self.arns:
            return self.arns[value]
        parts = value.split(":", 5)
        if len(parts) != 6 or parts[1] not in ARN_PARTITIONS | {"*"} or (
                parts[2] not in ARN_SERVICES | {"*"} or parts[3] not in aws_regions() | {"", "*"}):
            return self.alias(value, "arn")
        _, partition, service, region, account, resource = parts
        kind = re.split(r"[:/]", resource, maxsplit=1)[0]
        if service == "bedrock" and kind == "foundation-model" and not account and (
                resource.removeprefix("foundation-model/") in public_models()):
            return value
        if account not in {"", "*"} and not (account == "aws" and service == "iam"):
            if not re.fullmatch(r"[0-9?*]+", account):
                return self.alias(value, "arn")
            account = self.account(account) or "".join(
                part if set(part) <= {"*", "?"} else self.account(part.zfill(12))
                for part in re.findall(r"[0-9]+|[*?]+", account)
            )
        prefix = f"arn:{partition}:{service}:{region}:{account}:"
        typed = kind if kind in ARN_KINDS.get(service, ()) and kind != resource else None
        item = self.pattern(resource, prefix + (typed or ""), typed)
        result = prefix + item
        self.arns[value] = result
        return result

    def reference(self, value, path, kind="referencia", *, pattern=False, rule=None, field=None):
        if value in {"", "*"} and pattern:
            self._mark_preserved()
            return value
        if value in self.primary:
            projected = self.alias(value)
            applied_rule = rule or "IDENTIFIERS"
        elif value.startswith("arn:"):
            projected = self.arn(value)
            applied_rule = rule or "ARN_PROJECTION"
        elif pattern:
            projected = self.pattern(value, "patron")
            applied_rule = rule or "PATTERN_PROJECTION"
        else:
            projected = self.alias(value, kind)
            applied_rule = rule or "IDENTIFIERS"
        if projected != value:
            self.intervene("identificadores_anonimizados", path)
            eff_field = field if field is not None else (str(path[-1]) if path else None)
            if (
                applied_rule == "IDENTIFYING_TEXT"
                and eff_field not in PREFIX_FIELDS
                and value in (AWS_METRIC_NAMESPACES | ALL_OFFICIAL_AWS_METRICS | aws_regions())
            ):
                self._record_transformation(
                    path,
                    transformation_type="confirmed_semantic_loss",
                    reason="Token técnico público AWS/Data Lens sobrescrito por alias opaco.",
                    rule=applied_rule,
                    data_classification="technical_public_or_synthetic",
                    sensitivity_class="A",
                    original_value=value,
                    result_value=projected,
                    field=eff_field,
                )
            else:
                self._record_transformation(
                    path,
                    transformation_type="pseudonymized",
                    reason="Identificador o referencia privada sustituida por alias determinístico.",
                    rule=applied_rule,
                    data_classification="identifying_private",
                    sensitivity_class="B",
                    original_value=None,
                    result_value=projected,
                    field=eff_field,
                )
        else:
            self._mark_preserved()
        return projected

    def omit(
        self,
        path,
        category="valor_sin_regla",
        replacement=None,
        *,
        original_value=None,
        rule=None,
        field=None,
        reason=None,
        potential_technical_loss=False,
        transformation_type=None,
        sensitivity_class=None,
    ):
        self.intervene(category, path, omit=True)
        if self.capture_audit:
            eff_field = field if field is not None else (str(path[-1]) if path else None)
            if transformation_type is not None:
                data_cls = (
                    "technical_public_or_synthetic"
                    if transformation_type in {"potential_semantic_loss", "confirmed_semantic_loss", "technical_value_transformed"}
                    else ("sensitive" if transformation_type == "sensitive_removed" else "unknown_unclassified")
                )
                self._record_transformation(
                    path,
                    transformation_type=transformation_type,
                    reason=reason or f"Valor omitido o reemplazado ({category}).",
                    rule=rule or category.upper(),
                    data_classification=data_cls,
                    sensitivity_class=sensitivity_class or ("C" if data_cls == "sensitive" else "D"),
                    original_value=original_value if data_cls == "technical_public_or_synthetic" else None,
                    result_value=replacement,
                    field=eff_field,
                    missing_rule_category="dropped_missing_rule" if transformation_type in {"potential_semantic_loss", "dropped_missing_rule"} else None,
                )
            elif category in {"contenido_privado", "valores_de_condicion_privados", "texto_libre"}:
                self._record_transformation(
                    path,
                    transformation_type="sensitive_removed",
                    reason=reason or f"Valor omitido por regla de privacidad ({category}).",
                    rule=rule or category.upper(),
                    data_classification="sensitive",
                    sensitivity_class="C",
                    original_value=None,
                    result_value=replacement,
                    field=eff_field,
                )
            elif category == "medicion_fuera_del_alcance":
                self._record_transformation(
                    path,
                    transformation_type="redundant_removed",
                    reason=reason or "Referencia a medición fuera del alcance de selección omitida.",
                    rule=rule or "OUT_OF_SCOPE_MEASUREMENT",
                    data_classification="redundant_metadata",
                    sensitivity_class="A",
                    original_value=original_value,
                    result_value=replacement,
                    field=eff_field,
                )
            elif potential_technical_loss and _is_safe_technical_original_value(original_value, self.reserved_accounts):
                self._record_transformation(
                    path,
                    transformation_type="potential_semantic_loss",
                    reason=reason or (
                        f"El valor del campo técnico '{eff_field}' no tiene regla de proyección "
                        f"y fue reemplazado por {replacement!r} (posible pérdida semántica)."
                    ),
                    rule=rule or "PUBLIC_TOKENS_MISSING_RULE",
                    data_classification="technical_public_or_synthetic",
                    sensitivity_class=sensitivity_class or "D",
                    original_value=original_value,
                    result_value=replacement,
                    field=eff_field,
                    missing_rule_category="dropped_missing_rule",
                )
            else:
                self._record_transformation(
                    path,
                    transformation_type="dropped_missing_rule",
                    reason=reason or f"Valor o campo omitido por ausencia de regla reconocida ({category}).",
                    rule=rule or category.upper(),
                    data_classification="unknown_unclassified",
                    sensitivity_class=sensitivity_class or "D",
                    original_value=None,
                    result_value=replacement,
                    field=eff_field,
                    missing_rule_category="dropped_missing_rule",
                )
        return replacement

    def required_token(self, value, path, tokens=PUBLIC_TOKENS):
        if isinstance(value, str) and value in tokens:
            self._mark_preserved()
            return value
        return self.omit(
            path,
            replacement="unknown",
            original_value=value,
            rule="REQUIRED_TOKEN_MISSING_RULE",
            potential_technical_loss=isinstance(value, str) and bool(value.strip()),
        )

    def policy(self, value, scope):
        role, policy, policy_type = scope
        if isinstance(value, str) and (value.startswith("arn:") or policy_type == "managed"):
            return self.arn(value) if value.startswith("arn:") else self.alias(value, "politica")
        return self.alias(("politica-por-entidad", role, value or policy), "politica")

    def condition_key(self, value, path):
        if isinstance(value, str):
            if iam_condition_key(value):
                return value
            prefix, sep, suffix = value.partition("/")
            if sep and suffix and (iam_condition_key(prefix + "/${TagKey}") or
                                   iam_condition_key(prefix + "/<key>")):
                self.intervene("claves_de_condicion_anonimizadas", path)
                projected = f"{prefix}/{self.alias(suffix, 'etiqueta')}"
                self._record_transformation(
                    path,
                    transformation_type="pseudonymized",
                    reason="Clave de etiqueta en condición IAM seudonimizada.",
                    rule="CONDITION_TAG_KEY_ALIAS",
                    data_classification="identifying_private",
                    original_value=None,
                    result_value=projected,
                )
                return projected
        return self.omit(path, "condiciones_no_reconocidas", rule="CONDITION_KEY_UNRECOGNIZED")

    def conditions(self, value, path):
        result = {}
        for op, keys in sorted(value.items()):
            if op not in IAM_OPERATORS or not isinstance(keys, list):
                self.omit(path, "condiciones_no_reconocidas")
                continue
            result[op] = [safe for key in keys if (safe := self.condition_key(key, _append(path, op))) is not None]
        return result

    def principals(self, value, path):
        result = {}
        for key, raw in sorted(value.items()):
            if key not in {"AWS", "Service", "Federated", "CanonicalUser"}:
                self.omit(path, "campos_desconocidos")
                continue
            principal_path = _append(path, key)
            entries = raw if isinstance(raw, list) else [raw]
            safe = []
            for index, entry in enumerate(entries):
                item_path = _append(principal_path, index) if isinstance(raw, list) else principal_path
                if isinstance(entry, str) and key == "Service" and entry.endswith(".amazonaws.com") and (
                        entry.removesuffix(".amazonaws.com") in ARN_SERVICES):
                    safe.append(entry)
                elif isinstance(entry, str):
                    safe.append(self.reference(entry, item_path, pattern=True))
                else:
                    safe.append(self.omit(item_path))
            result[key] = safe if isinstance(raw, list) else safe[0]
        return result

    def value(self, value, path, field, scope, row=None):
        if value is None:
            return None
        if field in {"last_delivery_error", "last_cloudwatch_delivery_error"} and isinstance(value, bool):
            self._mark_preserved()
            return value
        if field == "failure_reasons" and "jobs" in path and isinstance(value, list):
            normalized_reasons = []
            for index, raw_reason in enumerate(value):
                item_path = _append(path, index)
                category, is_exact, is_safe_code = normalize_failure_reason(raw_reason)
                if is_exact:
                    self._mark_preserved()
                elif is_safe_code:
                    self._record_transformation(
                        item_path,
                        transformation_type="technical_value_transformed",
                        reason="Código de motivo de fallo normalizado a categoría técnica controlada.",
                        rule="FAILURE_REASON_NORMALIZED",
                        data_classification="technical_public_or_synthetic",
                        sensitivity_class="A",
                        original_value=raw_reason,
                        result_value=category,
                        field=field,
                    )
                else:
                    self.intervene("texto_libre", item_path)
                    self._record_transformation(
                        item_path,
                        transformation_type="technical_value_transformed",
                        reason="Mensaje libre de motivo de fallo normalizado a categoría segura sin conservar texto libre.",
                        rule="FAILURE_REASON_FREE_TEXT_NORMALIZED",
                        data_classification="sensitive",
                        sensitivity_class="C",
                        original_value=None,
                        result_value=category,
                        field=field,
                    )
                normalized_reasons.append(category)
            return normalized_reasons
        if field in DROP_VALUES:
            return self.omit(path, "contenido_privado", rule="DROP_VALUES", field=field)
        if field == "measurement_id":
            if isinstance(value, str) and value in CATALOG:
                self._mark_preserved()
                return value
            return self.omit(
                path, original_value=value, rule="MEASUREMENT_ID_MISSING_RULE", field=field,
                potential_technical_loss=isinstance(value, str),
            )
        if field == "linked_ingestion_window_ref" and _unselected_ingestion_link(value, self.measurement_ids):
            return self.omit(path, "medicion_fuera_del_alcance", rule="UNSELECTED_INGESTION_LINK", field=field)
        if field == "links_to_freshness" and isinstance(value, list):
            links = []
            for index, target in enumerate(value):
                if isinstance(target, str) and target in self.measurement_ids:
                    self._mark_preserved()
                    links.append(target)
                else:
                    self.omit(
                        _append(path, index),
                        "medicion_fuera_del_alcance",
                        original_value=target,
                        rule="OUT_OF_SCOPE_FRESHNESS_LINK",
                        field=field,
                    )
            return links
        if field == "location_basis":
            if isinstance(value, str) and value in LOCATION_BASES:
                self._mark_preserved()
                return value
            return self.omit(
                path, "texto_libre", WITHHELD, rule="FREE_TEXT_WITHHELD", field=field
            )
        if field == "parameters":
            return self.processing_parameters(value, path, scope)
        if isinstance(value, (dict, list)) and field in SCALAR_FIELDS and (
                not isinstance(value, dict) or field not in {"account", "bucket"} or "public_access_block" not in path):
            return self.omit(path, rule="SCALAR_FIELD_COMPLEX_VALUE", field=field)
        if field == "Name" and "dimensions" in path and isinstance(value, str):
            if value in PUBLIC_TOKENS:
                self._mark_preserved()
                return value
            return self.reference(value, path, "dimension", rule="CUSTOM_DIMENSION_NAME_ALIAS", field=field)
        if field == "Value" and "dimensions" in path and isinstance(value, str):
            if isinstance(row, Mapping) and row.get("Name") == "Operation" and value in OFFICIAL_METRIC_OPERATIONS:
                self._mark_preserved()
                return value
            return self.reference(value, path, rule="DIMENSION_VALUE_ALIAS", field=field)
        if field in {"Value", "value"} and not (
                (field == "value" and "datapoints" in path and type(value) in {int, float})
                or (field == "value" and "count" in path and type(value) is int and value >= 0)):
            return self.omit(path, "contenido_privado", rule="PRIVATE_VALUE_FIELD", field=field)
        if field in ACTION_FIELDS | CONDITION_FIELDS | FIELD_TOKENS.keys() | MODEL_FIELDS and not isinstance(value, (str, list)):
            return self.omit(path, rule="UNEXPECTED_NON_STRING_VALUE", field=field)
        if isinstance(value, dict):
            if field not in MAPPING_FIELDS:
                return self.omit(path, rule="UNMAPPED_DICT_FIELD", field=field)
            return self.mapping(value, path, field, scope)
        if isinstance(value, list):
            return [self.value(item, _append(path, index), field, scope, row=row) for index, item in enumerate(value)]
        if field in ACCOUNT_FIELDS:
            account = self.account(str(value))
            if account is None:
                return self.omit(path, "contenido_privado", rule="ACCOUNT_FIELDS_INVALID", field=field)
            self.intervene("cuentas_anonimizadas", path)
            self._record_transformation(
                path,
                transformation_type="pseudonymized",
                reason="Identificador de cuenta AWS sustituido por cuenta ficticia determinística.",
                rule="ACCOUNT_FIELDS",
                data_classification="identifying_private",
                sensitivity_class="B",
                original_value=None,
                result_value=account,
                field=field,
            )
            return account
        if isinstance(value, str):
            if field == "statement_ref":
                self.intervene("sentencias_anonimizadas", path)
                projected = self.alias(("sentencia", *scope, value), "sentencia")
                self._record_transformation(
                    path,
                    transformation_type="pseudonymized",
                    reason="Referencia de sentencia IAM sustituida por alias determinístico.",
                    rule="STATEMENT_REF_ALIAS",
                    data_classification="identifying_private",
                    sensitivity_class="B",
                    original_value=None,
                    result_value=projected,
                    field=field,
                )
                return projected
            if field == "policy_ref":
                self.intervene("identificadores_anonimizados", path)
                projected = self.policy(value, scope)
                self._record_transformation(
                    path,
                    transformation_type="pseudonymized",
                    reason="Referencia de política IAM sustituida por alias o ARN proyectado.",
                    rule="POLICY_REF_ALIAS",
                    data_classification="identifying_private",
                    sensitivity_class="B",
                    original_value=None,
                    result_value=projected,
                    field=field,
                )
                return projected
            if field == "retrieval_enrichment_ref" and value in ENRICHMENTS:
                self._mark_preserved()
                return value
            if field in MODEL_FIELDS or field == "embeddingModelArn":
                if value in public_models():
                    self._mark_preserved()
                    return value
                return self.reference(value, path, "modelo", rule="MODEL_FIELDS", field=field)
            if field in ACTION_FIELDS or (field == "permissions" and "data_access_rules" in path):
                if iam_action(value) or (
                    field == "permissions"
                    and "data_access_rules" in path
                    and value in AOSS_DATA_ACCESS_PERMISSIONS
                ):
                    self._mark_preserved()
                    return value
                return self.omit(path, "acciones_no_reconocidas", rule="IAM_ACTION_UNRECOGNIZED", field=field)
            if field in CONDITION_FIELDS or (field == "key" and "condition_summary" in path):
                return self.condition_key(value, path)
            if field == "key" and path[-3:-2] == ("optional_fields",) and value in METADATA_FIELD_KEYS:
                self._mark_preserved()
                return value
            if field == "operator" and any(key in path for key in ("condition_summary", "tls_version_restrictions")):
                if value in IAM_OPERATORS:
                    self._mark_preserved()
                    return value
                return self.omit(path, "condiciones_no_reconocidas", rule="IAM_OPERATOR_UNRECOGNIZED", field=field)
            # Contextual AWS CloudWatch metrics & alarms rules (H03, H16)
            in_metrics_row = len(path) >= 3 and path[-3] == "metrics"
            in_alarms_row = len(path) >= 3 and path[-3] == "alarms"
            if field == "namespace" and (in_metrics_row or in_alarms_row):
                if value in AWS_METRIC_NAMESPACES:
                    self._mark_preserved()
                    return value
                return self.reference(value, path, kind="namespace", rule="CUSTOM_METRIC_NAMESPACE_ALIAS", field=field)
            if (field == "name" and in_metrics_row) or (field == "metric_name" and in_alarms_row):
                ns = row.get("namespace") if isinstance(row, Mapping) else None
                if ns in AWS_METRIC_NAMESPACES and value in AWS_OFFICIAL_METRICS_BY_NAMESPACE.get(ns, ALL_OFFICIAL_AWS_METRICS):
                    self._mark_preserved()
                    return value
                return self.reference(value, path, kind="metrica", rule="CUSTOM_METRIC_NAME_ALIAS", field=field)
            if field in {"from", "to"} and in_metrics_row:
                ts = _timestamp(value)
                if ts is not None:
                    self._mark_preserved()
                    return ts
                return self.omit(path, rule="INVALID_TIMESTAMP", field=field)
            if field == "type" and "macie" in path and ("findings" in path or "detections" in path):
                if is_public_macie_type(value):
                    self._mark_preserved()
                    return value
                if value.startswith("arn:"):
                    self.intervene("identificadores_anonimizados", path)
                    projected = self.alias(value, "macie_custom")
                    self._record_transformation(
                        path,
                        transformation_type="pseudonymized",
                        reason="Identificador personalizado de Macie sustituido por alias opaco.",
                        rule="MACIE_CUSTOM_IDENTIFIER_ALIAS",
                        data_classification="identifying_private",
                        sensitivity_class="B",
                        original_value=None,
                        result_value=projected,
                        field=field,
                    )
                    return projected
                return self.omit(
                    path,
                    "contenido_privado",
                    rule="MACIE_TYPE_UNRECOGNIZED",
                    field=field,
                )
            if field == "state" and in_alarms_row:
                if value in ALARM_STATES:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="ALARM_STATE_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field == "type" and "logging_destinations" in path:
                if value in LOGGING_DESTINATION_TYPES:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="LOGGING_DEST_TYPE_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field == "state" and "key_details" in path:
                if value in KMS_KEY_STATES:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="KMS_KEY_STATE_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field == "operations" and "grants_summary" in path:
                if value in KMS_GRANT_OPERATIONS:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="KMS_GRANT_OP_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field == "status" and "plans" in path:
                if value in GUARDDUTY_PLAN_STATUSES:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="GUARDDUTY_PLAN_STATUS_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field == "operation" and "omitted_operations" in path:
                svc = row.get("service") if isinstance(row, Mapping) else None
                if isinstance(svc, str) and value in aws_operations(svc):
                    self._mark_preserved()
                    return value
                if value in PUBLIC_TOKENS:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, replacement="unknown", original_value=value,
                    rule="OMITTED_OPERATION_MISSING_RULE", field=field, potential_technical_loss=True,
                )
            if field in {"Values", "Equals", "NotEquals", "StartsWith", "NotStartsWith"} and (
                "selectors" in path or "DataResources" in path or "FieldSelectors" in path
            ):
                if value in PUBLIC_TOKENS:
                    self._mark_preserved()
                    return value
                return self.reference(value, path, pattern=True, rule="SELECTOR_VALUE_PATTERN", field=field)
            if field == "source_vpce":
                return self.reference(value, path, kind="vpce", rule="SOURCE_VPCE_ALIAS", field=field)
            if field == "association_evidence":
                return self.reference(value, path, kind="evidencia", rule="ASSOCIATION_EVIDENCE_ALIAS", field=field)
            if field in REGION_FIELDS:
                if value in aws_regions():
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="REGION_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field == "type" and "acl_grants" in path:
                if value in ACL_TYPES:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="ACL_TYPE_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field in FIELD_TOKENS:
                if value in FIELD_TOKENS[field]:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, original_value=value, rule="FIELD_TOKENS_MISSING_RULE", field=field,
                    potential_technical_loss=True,
                )
            if field in {"limitations", "coverage_reason", "interpretation", "match_reason", "basis",
                         "method", "meaning"}:
                if _has_private_text(value, self.reserved_accounts):
                    return self.omit(
                        path, "texto_libre", WITHHELD, rule="FREE_TEXT_WITHHELD",
                        field=field, sensitivity_class="C",
                    )
                if (
                    value in CONTROLLED_LIMITATIONS
                    or value in PUBLIC_TOKENS
                    or any(pat.fullmatch(value) for pat in CONTROLLED_LIMITATION_PATTERNS)
                ):
                    self._mark_preserved()
                    return value
                return self.omit(
                    path,
                    "texto_controlado_no_catalogado",
                    WITHHELD,
                    original_value=value,
                    rule="CONTROLLED_TEXT_WITHHELD",
                    field=field,
                    transformation_type="potential_semantic_loss",
                    sensitivity_class="D",
                    reason=(
                        f"El texto en el campo controlado '{field}' no coincide con el catálogo "
                        "de limitaciones controladas y fue reemplazado por WITHHELD."
                    ),
                )
            if field in CODE_KEYS:
                if value in PUBLIC_TOKENS or value in ERROR_CODES:
                    self._mark_preserved()
                    return value
                return self.omit(
                    path, replacement="UNRECOGNIZED_CODE", original_value=value,
                    rule="CODE_KEYS_MISSING_RULE", field=field, potential_technical_loss=True,
                )
            if field in {"principals", "principals_summary", "not_principals"} and ACCOUNT.fullmatch(value):
                self.intervene("cuentas_anonimizadas", path)
                projected = self.account(value)
                self._record_transformation(
                    path,
                    transformation_type="pseudonymized",
                    reason="Cuenta AWS en principal sustituida por cuenta ficticia determinística.",
                    rule="ACCOUNT_FIELDS",
                    data_classification="identifying_private",
                    sensitivity_class="B",
                    original_value=None,
                    result_value=projected,
                    field=field,
                )
                return projected
            if field in PATTERN_FIELDS or field in {"principals", "principals_summary", "not_principals"} or (
                    field == "resource_refs" and "secure_transport_deny_statements" in path):
                return self.reference(value, path, pattern=True, rule="PATTERN_FIELDS", field=field)
            if field in IDENTIFIERS or field in REFERENCE_LISTS or field.endswith(("_id", "_ref", "_arn")) or field in {"arn", "KMSMasterKeyID"}:
                return self.reference(value, path, rule="IDENTIFIERS", field=field)
            if field in IDENTIFYING_TEXT:
                return self.reference(value, path, pattern=field in PREFIX_FIELDS, rule="IDENTIFYING_TEXT", field=field)
            if field == "group_uri" and value in {
                "http://acs.amazonaws.com/groups/global/AllUsers",
                "http://acs.amazonaws.com/groups/global/AuthenticatedUsers",
                "http://acs.amazonaws.com/groups/s3/LogDelivery",
            }:
                self._mark_preserved()
                return value
            if field == "parameter" and "observations" in path and value in {"parsing", "chunking", "embeddings"}:
                self._mark_preserved()
                return value
            if field == "coverage_scope" and value in {
                "ver condiciones y recursos de la sentencia", "CloudTrail trails observables en la región",
            }:
                self._mark_preserved()
                return value
            if field in {"Value", "value", "parameter", "group_uri", "version", "identifier"}:
                return self.omit(path, "contenido_privado", rule="PRIVATE_SCALAR_FIELD", field=field)
            if _timestamp(value) is not None and (field.endswith(("_at", "_time", "_utc")) or field in {"timestamp", "last_modified", "updatedAt", "Date"}):
                self._mark_preserved()
                return value
            if value in PUBLIC_TOKENS:
                self._mark_preserved()
                return value
            return self.omit(
                path,
                original_value=value,
                rule="PUBLIC_TOKENS_MISSING_RULE",
                field=field,
                reason=(
                    f"El valor del campo técnico '{field}' no está en PUBLIC_TOKENS y fue "
                    "reemplazado por null por ausencia de regla (posible pérdida semántica)."
                ),
                potential_technical_loss=True,
            )
        if type(value) is float and not math.isfinite(value):
            return self.omit(path, rule="NON_FINITE_FLOAT", field=field)
        if field in IDENTIFIERS | IDENTIFYING_TEXT | REFERENCE_LISTS or field.endswith(("_id", "_arn", "_ref")) or field in {"arn", "KMSMasterKeyID"}:
            return self.omit(path, "contenido_privado", rule="NON_STRING_IDENTIFIER", field=field)
        if type(value) is int and str(value) in self.reserved_accounts and ACCOUNT.fullmatch(str(value)):
            return self.omit(path, "contenido_privado", rule="RESERVED_ACCOUNT_INT", field=field)
        self._mark_preserved()
        return value

    def mapping(self, row, path=(), parent=None, scope=(None, None, None)):
        if parent == "conditions":
            return self.conditions(row, path)
        if parent in {"principals", "principals_summary", "not_principals"}:
            return self.principals(row, path)
        if parent in COUNT_MAPS:
            result = {}
            for key, count in sorted(row.items()):
                if count is not None and (type(count) is not int or count < 0):
                    self.omit(path, "valores_de_conteo_invalidos", rule="INVALID_COUNT_VALUE", field=key)
                    continue
                is_public_macie_count_key = (
                    parent in {"counts_by_type", "occurrences_by_data_type"}
                    and "macie" in path
                    and is_public_macie_type(key)
                )
                if (key not in PUBLIC_TOKENS and not is_public_macie_count_key) or parent == "keys_counts":
                    self.intervene("claves_de_diccionario_anonimizadas", path)
                    projected_key = self.alias(key, "categoria")
                    self._record_transformation(
                        _append(path, key),
                        transformation_type="pseudonymized",
                        reason="Clave de mapa de conteos sustituida por alias determinístico.",
                        rule="COUNT_MAP_KEY_ALIAS",
                        data_classification="identifying_private",
                        sensitivity_class="B",
                        original_value=None,
                        result_value=projected_key,
                        field=parent,
                    )
                    key = projected_key
                else:
                    self._mark_preserved()
                result[key] = count
            return result
        if parent in {"history_window", "window"}:
            result = {}
            for key, value in sorted(row.items()):
                if key not in {"from", "to"}:
                    self.omit(path, "campos_desconocidos", rule="UNKNOWN_WINDOW_FIELD", field=key)
                else:
                    ts = _timestamp(value)
                    if ts is not None:
                        self._mark_preserved()
                        result[key] = ts
                    elif value is None:
                        result[key] = None
                    else:
                        result[key] = self.omit(_append(path, key), rule="INVALID_TIMESTAMP", field=key)
            return result
        if parent == "locations_by_role":
            result = {}
            for key, item in sorted(row.items()):
                if key in PUBLIC_TOKENS and isinstance(item, dict):
                    result[key] = self.mapping(item, _append(path, key), scope=scope)
                else:
                    self.omit(path, "campos_desconocidos", rule="UNKNOWN_LOCATION_ROLE", field=key)
            return result
        if parent == "indicators":
            return self.indicator(row, path, scope)
        if parent == "units":
            refs = row.get("scope_refs") or []
            scope = (refs[-1] if refs else row["unit_id"], None, None)
        if parent == "facts" and len(path) == 5 and path[0] == "measurements":
            scope = (row.get("role_ref") or scope[0], None, None)
        if parent in {"policies", "wildcard_statements"} and isinstance(row.get("policy_ref"), str):
            policy = row["policy_ref"]
            kind = "managed" if policy.startswith("arn:") or row.get("type") == "managed" else "inline"
            scope = (scope[0], policy, kind)
        condition_slot = parent in {"condition_summary", "tls_version_restrictions"}
        result = {}
        fields = ROOT_FIELDS if not path else FIELDS | EXTRA_FIELDS | MAPPING_FIELDS | DROP_VALUES
        for key, value in sorted(row.items()):
            if not path and key == "sanitization":
                continue
            if key not in fields:
                is_safe_tech = (
                    isinstance(value, (bool, int, float))
                    or (isinstance(value, str) and not _has_private_text(value, self.reserved_accounts))
                ) and _is_safe_technical_original_value(value, self.reserved_accounts)
                self.omit(
                    _append(path, key),
                    "campos_desconocidos",
                    original_value=value if is_safe_tech else None,
                    rule="UNKNOWN_FIELD",
                    field=key,
                    potential_technical_loss=is_safe_tech,
                    sensitivity_class="D",
                )
                continue
            field_path = _append(path, key)
            if key not in TOKEN_COUNTS and PRIVATE_FIELD.search(key):
                if value is not None:
                    self.omit(field_path, "contenido_privado", rule="PRIVATE_FIELD", field=key)
                continue
            if parent == "evidence" and key in {"operation", "service", "outcome", "error_code"}:
                continue
            if (not path and key in {"schema_version", "catalog_version", "scan_id"}) or (
                    parent == "measurements" and key == "title"):
                continue
            if key == "value" and condition_slot:
                result[key] = self.condition_value(value, row, parent, field_path)
                continue
            child_scope = scope
            policy_families = {
                "policy_statements": "resource_policy", "write_delete_grants": "resource_policy",
                "secure_transport_deny_statements": "resource_policy", "tls_version_restrictions": "resource_policy",
                "trust_statements": "trust_policy", "policy_summary": "key_policy",
                "allow_statements": "allow_statements", "deny_statements": "deny_statements",
                "boundary_statements": "boundary_policy",
            }
            if key in policy_families:
                family = policy_families[key]
                child_scope = (scope[0], row.get("permissions_boundary_ref") if key == "boundary_statements" else family, family)
            result[key] = self.value(value, field_path, key, child_scope, row=row)
        if parent == "evidence":
            self.evidence(row, result, path)
        return result

    def processing_parameters(self, value, path, scope):
        if len(path) != 7 or path[:1] != ("measurements",) or path[-3] != "facts" or not isinstance(value, dict):
            return self.omit(path, "contenido_privado", rule="PROCESSING_PARAMETERS_SCOPE", field="parameters")
        fields = {
            "chunking": {
                "fixedSizeChunkingConfiguration": {"maxTokens", "overlapPercentage"},
                "hierarchicalChunkingConfiguration": {"overlapTokens", "levelConfigurations"},
                "semanticChunkingConfiguration": {"maxTokens", "bufferSize", "breakpointPercentileThreshold"},
                "documented_default": {"approximate_max_tokens"},
            },
            "parsing": {
                "bedrockFoundationModelConfiguration": {"parsing_modality"},
                "bedrockDataAutomationConfiguration": {"parsing_modality"},
            },
        }.get(path[-2], {})
        result = {}
        for key, item in sorted(value.items()):
            if key not in fields or not isinstance(item, dict):
                self.omit(path, "campos_desconocidos", rule="UNKNOWN_PROCESSING_PARAM_GROUP", field=key)
                continue
            slot = _append(path, key)
            result[key] = {}
            for field, raw in sorted(item.items()):
                if field in fields[key]:
                    result[key][field] = self.value(raw, _append(slot, field), field, scope, row=item)
                else:
                    self.omit(slot, "campos_desconocidos", rule="UNKNOWN_PROCESSING_PARAM_FIELD", field=field)
        return result

    def condition_value(self, value, row, parent, path):
        if isinstance(value, list):
            return [self.condition_value(item, row, parent, _append(path, index)) for index, item in enumerate(value)]
        if value is None or (
                parent == "condition_summary" and isinstance(row.get("key"), str) and
                row["key"].casefold() == "aws:securetransport" and
                (isinstance(value, bool) or isinstance(value, str) and value.casefold() in {"true", "false"})):
            if value is not None:
                self._mark_preserved()
            return value
        if parent == "tls_version_restrictions" and isinstance(value, (str, int, float)) and str(value) in {
                "1.0", "1.1", "1.2", "1.3"}:
            self._mark_preserved()
            return value
        return self.omit(path, "valores_de_condicion_privados", rule="PRIVATE_CONDITION_VALUE", field="value")

    def indicator(self, row, path, scope):
        fields = {"key", "status", "value", "unit", "numerator", "denominator", "reason_codes", "evidence_refs", "coverage", "observed_at"}
        key = row.get("key")
        known = isinstance(key, str) and (key in INDICATORS or NUMERIC_INDICATOR.fullmatch(key))
        result = {}
        for field, value in sorted(row.items()):
            if field not in fields:
                self.omit(path, "campos_desconocidos", rule="UNKNOWN_INDICATOR_FIELD", field=field)
                continue
            slot = _append(path, field)
            if field == "key":
                if known:
                    self._mark_preserved()
                    result[field] = key
                else:
                    result[field] = self.reference(str(key), slot, "indicador", rule="UNKNOWN_INDICATOR_KEY", field=field)
            elif field == "value":
                if value is None:
                    result[field] = None
                elif known:
                    result[field] = self.value(value, slot, key, scope, row=row)
                else:
                    result[field] = self.omit(slot, "indicador_desconocido", rule="UNKNOWN_INDICATOR_VALUE", field=str(key))
            elif field in {"numerator", "denominator"}:
                if value is None or (type(value) is int and value >= 0):
                    if value is not None:
                        self._mark_preserved()
                    result[field] = value
                else:
                    result[field] = self.omit(slot, rule="INVALID_INDICATOR_COUNT", field=field)
            else:
                result[field] = self.value(value, slot, field, scope, row=row)
        return result

    def evidence(self, raw, result, path):
        service = self.required_token(raw.get("service"), _append(path, "service"),
                                      SDK_SERVICES | {"bedrock-agentcore-control", "unknown"})
        operation = raw.get("operation")
        canonical = aws_operations(service).get(operation) if isinstance(operation, str) else None
        result["service"] = service
        if canonical:
            self._mark_preserved()
            result["operation"] = canonical
        else:
            result["operation"] = self.omit(
                _append(path, "operation"),
                replacement="unknown",
                original_value=operation,
                rule="AWS_OPERATION_MISSING_RULE",
                field="operation",
                potential_technical_loss=isinstance(operation, str) and bool(operation.strip()),
            )
        result["outcome"] = self.required_token(raw.get("outcome"), _append(path, "outcome"),
                                                {"success", "access_denied", "not_found", "unsupported", "error", "unknown"})
        code = raw.get("error_code")
        result["error_code"] = None if code is None else self.required_token(
            code, _append(path, "error_code"), ERROR_CODES | aws_error_codes(service)
        )
        result["request_summary"] = {}
        result["error_message"] = None

    def metadata(self):
        return {
            "version": SANITIZER_VERSION,
            "interventions": dict(sorted(self.interventions.items())),
            "omissions": [{"path": "/" + "/".join(path) if path else "", "category": category, "count": count}
                          for (path, category), count in sorted(self.omissions.items())],
            "limitations": list(EXPORT_LIMITATIONS),
        }

    def build_audit(self):
        return build_audit_envelope(
            self.audit_transformations,
            sanitizer_version=SANITIZER_VERSION,
            allow_original_values=self.allow_original_values,
            preserved_count=self.preserved_count,
        )


def build_audit_envelope(
    transformations,
    *,
    sanitizer_version=SANITIZER_VERSION,
    allow_original_values=False,
    preserved_count=0,
):
    """Build the standardized S5 transformation audit summary and envelope."""
    by_type = {key: 0 for key in AUDIT_BY_TYPE_KEYS}
    by_type["preserved"] = int(preserved_count)
    by_category = {key: 0 for key in AUDIT_R14_CATEGORIES}
    by_category["preserved"] = int(preserved_count)
    by_stage = {"sanitizer": 0, "evidence_adapter": 0}
    potential_technical_losses = []
    unique_fields_seen = set()
    affected_unique_fields = []
    normalized_transformations = []

    for record in transformations:
        stage = record.get("stage") or "sanitizer"
        if stage in by_stage:
            by_stage[stage] += 1
        else:
            by_stage[stage] = 1
        ttype = record.get("transformation_type")
        if ttype in by_type:
            by_type[ttype] += 1
        elif ttype == "potential_technical_loss":
            by_type["potential_semantic_loss"] += 1

        category = classify_audit_category(record)
        by_category[category] += 1
        if record.get("audit_category") != category:
            record = {**record, "audit_category": category}
        normalized_transformations.append(record)

        norm_path = record.get("normalized_path") or record.get("path")
        field_name = record.get("field")
        uf_key = (stage, norm_path, field_name)
        if uf_key not in unique_fields_seen:
            unique_fields_seen.add(uf_key)
            affected_unique_fields.append({
                "stage": stage,
                "normalized_path": norm_path,
                "field": field_name,
            })

        is_loss = (
            ttype in {"potential_semantic_loss", "confirmed_semantic_loss", "potential_technical_loss"}
            or (ttype == "dropped_missing_rule" and record.get("sensitivity_class") != "C")
        )
        if is_loss:
            loss_item = {
                "stage": stage,
                "path": record.get("path"),
                "normalized_path": norm_path,
                "measurement_id": record.get("measurement_id"),
                "field": field_name,
                "transformation_type": ttype,
                "audit_category": category,
                "sensitivity_class": record.get("sensitivity_class"),
                "rule": record.get("rule"),
                "reason": record.get("reason"),
                "result_value": record.get("result_value"),
                "original_value": record.get("original_value"),
            }
            if "original_value_omitted_reason" in record:
                loss_item["original_value_omitted_reason"] = record["original_value_omitted_reason"]
            potential_technical_losses.append(loss_item)

    # Compatibility alias synchronized with semantic losses
    by_type["potential_technical_loss"] = (
        by_type["potential_semantic_loss"] + by_type["confirmed_semantic_loss"]
    )

    return {
        "sanitizer_version": sanitizer_version,
        "allow_original_values": bool(allow_original_values),
        "summary": {
            "total_transformations": len(normalized_transformations),
            "total_transformation_events": len(normalized_transformations),
            "affected_unique_fields_count": len(affected_unique_fields),
            "affected_unique_fields": affected_unique_fields,
            "by_stage": by_stage,
            "by_type": by_type,
            "by_category": by_category,
            "potential_technical_losses_count": len(potential_technical_losses),
            "potential_technical_losses": potential_technical_losses,
        },
        "transformations": normalized_transformations,
    }


class SanitizationError(ValueError):
    """An export failed a check, with a fixed diagnostic safe for API clients."""


def _verify_integrity(original, export, projection):
    if len(set(projection.aliases.values())) != len(projection.aliases) or (
            len(set(projection.arns.values())) != len(projection.arns)):
        raise SanitizationError("La proyección produjo referencias ficticias duplicadas.")

    units_by_measurement = {
        row["measurement_id"]: {unit["unit_id"] for unit in row["units"]}
        for row in export["measurements"]
    }

    def compare(before, after, key=None):
        if key == "linked_ingestion_window_ref" and before is not None:
            if after is None and _unselected_ingestion_link(before, units_by_measurement):
                return
            if not isinstance(before, Mapping) or not isinstance(after, Mapping):
                raise SanitizationError("La ventana de ingesta perdió su referencia a una medición.")
        if key == "links_to_freshness" and before is not None:
            if (not isinstance(before, list) or not all(isinstance(mid, str) and mid in CATALOG for mid in before)
                    or after != [mid for mid in before if mid in units_by_measurement]):
                raise SanitizationError("La exportación alteró un vínculo de frescura.")
            return
        if isinstance(before, str) and before in projection.primary and (
                key in IDENTIFIERS | REFERENCE_LISTS or key and key.endswith("_ref")) and (
                after != projection.aliases[before]):
            raise SanitizationError("La exportación alteró una referencia a una entidad inventariada.")
        if key in {"status", "outcome", "numerator", "denominator"} and (
                key not in {"status", "outcome"} or isinstance(before, str) and
                (before in STATES or key == "outcome")) and before != after:
            raise SanitizationError("La exportación alteró un estado o un valor de cobertura.")
        if key in {"evidence_refs", "scope_refs", "selected_cases", "unit_refs", "unit_ids"} and isinstance(before, list):
            if not all(isinstance(x, str) for x in before) or [
                projection.aliases.get(x) for x in before
            ] != after or None in after:
                raise SanitizationError("La exportación alteró referencias de evidencia o alcance.")
            if key == "selected_cases" and any(projection.primary.get(x) != "recurso" for x in before):
                raise SanitizationError("Hay casos seleccionados que no existen en el inventario.")
            if key in {"unit_refs", "unit_ids"} and any(projection.primary.get(x) != "unidad" for x in before):
                raise SanitizationError("Hay referencias a unidades que no existen.")
        if isinstance(before, Mapping) and isinstance(after, Mapping):
            if "measurement_id" in before or "measurement_id" in after:
                mid = after.get("measurement_id")
                if not isinstance(mid, str) or mid not in units_by_measurement or mid != before.get("measurement_id"):
                    raise SanitizationError("Hay una referencia a una medición que no resuelve.")
                unit_ids = [after["unit_id"]] if "unit_id" in after else []
                for field in UNIT_REFERENCE_LISTS & after.keys():
                    refs = after[field]
                    if not isinstance(refs, list):
                        raise SanitizationError("La medición referenciada tiene una lista de unidades inválida.")
                    unit_ids.extend(refs)
                if any(not isinstance(ref, str) or ref not in units_by_measurement[mid] for ref in unit_ids):
                    raise SanitizationError("Una unidad referenciada no pertenece a la medición indicada.")
            references = UNIT_REFERENCE_LISTS | {"unit_id", "linked_ingestion_window_ref", "links_to_freshness"}
            for field in (before.keys() & after.keys()) | (before.keys() & references):
                compare(before[field], after.get(field), field)
        if isinstance(before, list) and isinstance(after, list):
            for left, right in zip(before, after, strict=False):
                compare(left, right, key)

    for section in ("resources", "relationships", "measurements", "evidence", "enrichments"):
        if len(original[section]) != len(export[section]):
            raise SanitizationError("La exportación alteró la cantidad de filas del contrato.")
    for before, after in zip(original["measurements"], export["measurements"], strict=True):
        if (before["measurement_id"] != after["measurement_id"] or before["summary"] != after["summary"] or
                len(before["units"]) != len(after["units"])):
            raise SanitizationError("La exportación alteró el resumen o las unidades de una medición.")
        for left, right in zip(before["units"], after["units"], strict=True):
            if len(left["indicators"]) != len(right["indicators"]):
                raise SanitizationError("La exportación alteró la cantidad de indicadores.")
            for old, new in zip(left["indicators"], right["indicators"], strict=True):
                if any(old.get(field) != new.get(field) for field in ("numerator", "denominator", "status")):
                    raise SanitizationError("La exportación alteró un indicador o su denominador.")
    if original["summary"] != export["summary"]:
        raise SanitizationError("La exportación alteró el resumen del diagnóstico.")
    compare(original, export)

    for value in _text_atoms(export):
        if PRIVATE_SPELLING.search(value):
            raise SanitizationError("La comprobación de privacidad detectó un valor protegido.")
        for match in re.finditer(r"(?<![0-9])[0-9]{12}(?![0-9])", value):
            if match.group() in projection.reserved_accounts:
                raise SanitizationError("La comprobación de privacidad detectó una cuenta original.")
    validate(export)


def _sanitize_report_core(report, *, capture_audit=False, allow_original_values=False):
    versions = report["schema_version"], report["catalog_version"]
    selection = report["scope"]["selection"]
    ids = [row["measurement_id"] for row in report["measurements"]]
    if (versions not in SUPPORTED_VERSIONS or report["scan_status"] not in {"completed", "partial", "failed"}
            or any(_timestamp(report[key]) is None for key in ("started_at", "finished_at"))
            or not all(mid in CATALOG for mid in selection) or sorted(selection) != sorted(set(ids))
            or len(ids) != len(set(ids))):
        raise SanitizationError("La fotografía no corresponde a un contrato E6 compatible.")
    validate(report)
    projection = _Projection(
        report,
        capture_audit=capture_audit,
        allow_original_values=allow_original_values,
    )
    sanitized = projection.mapping(report)
    for key in ("schema_version", "catalog_version", "scan_status", "started_at", "finished_at"):
        sanitized[key] = report[key]
    sanitized["scope"]["selection"] = list(selection)
    for index, item in enumerate(sanitized["measurements"]):
        mid = ids[index]
        item["measurement_id"] = mid
        item["title"] = CATALOG[mid][1]
    for index, (item, raw) in enumerate(zip(sanitized["resources"], report["resources"], strict=True)):
        item["name"] = f"Recurso {item['resource_id'].split('-')[-1]}" if raw["name"] is not None else None
        if capture_audit and raw["name"] is not None and item["name"] != raw["name"]:
            projection._record_transformation(
                ("resources", str(index), "name"),
                transformation_type="pseudonymized",
                reason="Nombre de recurso sustituido por etiqueta ficticia derivada del alias.",
                rule="RESOURCE_NAME_ALIAS",
                data_classification="identifying_private",
                original_value=None,
                result_value=item["name"],
                field="name",
            )
        for key in ("type", "service"):
            item[key] = projection.required_token(raw[key], ("resources", str(index), key),
                                                  PUBLIC_TOKENS | SDK_SERVICES if key == "service" else PUBLIC_TOKENS)
    for index, (item, raw) in enumerate(zip(sanitized["relationships"], report["relationships"], strict=True)):
        for key in ("relation_type", "certainty", "provenance"):
            item[key] = projection.required_token(raw[key], ("relationships", str(index), key))
    for index, (item, raw) in enumerate(zip(sanitized["enrichments"], report["enrichments"], strict=True)):
        eid = raw["enrichment_id"]
        if eid in ENRICHMENTS:
            item["enrichment_id"] = eid
        else:
            projected_eid = projection.alias(eid, "enriquecimiento")
            item["enrichment_id"] = projected_eid
            if capture_audit:
                projection._record_transformation(
                    ("enrichments", str(index), "enrichment_id"),
                    transformation_type="pseudonymized",
                    reason="Identificador de enriquecimiento no catalogado sustituido por alias.",
                    rule="ENRICHMENT_ID_ALIAS",
                    data_classification="identifying_private",
                    original_value=None,
                    result_value=projected_eid,
                    field="enrichment_id",
                )
    sanitized["limitations"] = list(dict.fromkeys([*sanitized["limitations"], EXPORT_NOTE]))
    sanitized["sanitization"] = projection.metadata()
    # The public identifier is derived solely from content already projected.
    sanitized["scan_id"] = "diagnostico-" + sha256(json.dumps(
        sanitized, sort_keys=True, ensure_ascii=False, allow_nan=False
    ).encode("utf-8")).hexdigest()[:20]
    if capture_audit and report.get("scan_id") != sanitized["scan_id"]:
        projection._record_transformation(
            ("scan_id",),
            transformation_type="pseudonymized",
            reason="Identificador de escaneo reemplazado por hash determinístico del contenido ya proyectado.",
            rule="SCAN_ID_HASH",
            data_classification="identifying_private",
            original_value=None,
            result_value=sanitized["scan_id"],
            field="scan_id",
        )
    _verify_integrity(report, sanitized, projection)
    if capture_audit:
        return sanitized, projection.build_audit()
    return sanitized, projection


def sanitize_report(report):
    """Return a validated, shareable copy without mutating the E6 snapshot."""
    sanitized, _ = _sanitize_report_core(report, capture_audit=False, allow_original_values=False)
    return sanitized


def _reverse_alias_label(original_key):
    if isinstance(original_key, str):
        return original_key
    if isinstance(original_key, tuple) and original_key:
        if original_key[0] == "politica-por-entidad" and len(original_key) >= 3 and isinstance(original_key[2], str):
            return original_key[2]
        if original_key[0] == "sentencia" and isinstance(original_key[-1], str):
            return original_key[-1]
        if len(original_key) == 2 and isinstance(original_key[1], str):
            return original_key[1].rsplit("/", 1)[-1] or original_key[1]
    return None


def sanitization_reverse_map(report):
    """Return a local-only alias -> original label map from deterministic E6 sanitization."""
    _, projection = _sanitize_report_core(report, capture_audit=False, allow_original_values=False)
    reverse = {}
    for original_key, alias in projection.aliases.items():
        label = _reverse_alias_label(original_key)
        if label:
            reverse[alias] = label
    for real_account, synthetic_account in projection.accounts.items():
        reverse[synthetic_account] = real_account
    return reverse


def sanitize_report_with_audit(report, *, allow_original_values=False):
    """Return (sanitized_report, audit) with passive sanitization traceability.

    ``sanitized_report`` is strictly identical to ``sanitize_report(report)``.
    Original values are only included when ``allow_original_values=True`` AND the
    field is classified as safe technical/synthetic metadata (never private or
    sensitive values).
    """
    return _sanitize_report_core(
        report,
        capture_audit=True,
        allow_original_values=bool(allow_original_values),
    )

