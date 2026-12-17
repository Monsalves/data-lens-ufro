"""Minimize diagnostic SDK payloads before they become reusable evidence."""

from datetime import date, datetime
from hashlib import sha256
import hmac
import json
import math
from pathlib import PurePosixPath
import re
from secrets import token_bytes
from urllib.parse import quote, unquote, urlsplit

from .e6_public_aws import IAM_OPERATORS, aws_regions, iam_action, iam_condition_key


def record(fields="", **nested):
    return {**dict.fromkeys(fields.split(), scalar), **nested}


def scalar(value):
    if value is None or type(value) in (bool, int, date, datetime):
        return value
    if type(value) is float:
        return value if math.isfinite(value) else None
    if isinstance(value, str) and len(value) <= 2048 and value.isprintable():
        if not re.search(r"(?:AKIA|ASIA|AIDA|AROA)[A-Z0-9]{16}|-----BEGIN |(?i:bearer\s+|secret.access.key\s*[:=]|session.token\s*[:=]|password\s*[:=])", value):
            return value
    return None


def project(value, schema):
    if isinstance(schema, dict):
        return {key: project(value[key], spec) for key, spec in schema.items() if key in value} if isinstance(value, dict) else {}
    if isinstance(schema, list):
        return [project(row, schema[0]) for row in value] if isinstance(value, list) else []
    return schema(value)


def description(value):
    return "presente" if isinstance(value, str) and value.strip() else None


def display_status(value):
    return "observed" if isinstance(value, str) and value.strip() else None


def enum(*choices):
    return lambda value: value if isinstance(value, str) and value in choices else None


def region(value):
    return value if isinstance(value, str) and value in aws_regions() else None


def documented_policy(value):
    if isinstance(value, str):
        try:
            value = json.loads(unquote(value))
        except (ValueError, RecursionError):
            return None
    return value if isinstance(value, (dict, list)) else None


def _valid_list(value, allowed):
    if isinstance(value, list):
        return [row for row in value if allowed(row)]
    return value if allowed(value) else None


def _resource(value):
    return isinstance(value, str) and scalar(value) is not None and (
        value == "*" or value.startswith("arn:")
    )


def _principal(value):
    if value == "*":
        return value
    if not isinstance(value, dict):
        return None
    def aws(item):
        return _resource(item) or isinstance(item, str) and re.fullmatch(r"[0-9]{12}", item)
    def service(item):
        return isinstance(item, str) and re.fullmatch(r"(?:[a-z0-9-]+\.)+amazonaws\.com(?:\.cn)?", item)
    checks = {"AWS": aws, "Service": service, "Federated": aws}
    return {key: _valid_list(value[key], allowed) for key, allowed in checks.items() if key in value}


def _condition_value(key, value):
    def valid(item):
        if key == "aws:securetransport":
            return type(item) is bool or isinstance(item, str) and item.lower() in {"true", "false"}
        if key == "s3:tlsversion":
            return str(item) in {"1", "1.0", "1.1", "1.2", "1.3"}
        if key in {"aws:sourcearn", "aws:principalarn", "aws:agentcoreruntimesourcearn",
                   "lambda:sourcefunctionarn"}:
            return _resource(item)
        if key in {"aws:sourceaccount", "aws:principalaccount"}:
            return isinstance(item, str) and re.fullmatch(r"[0-9]{12}", item)
        if key in {"aws:principalorgid", "aws:sourcevpc", "aws:sourcevpce"}:
            return isinstance(item, str) and re.fullmatch(r"(?:o|vpc|vpce)-[a-z0-9]+", item)
        return False
    projected = _valid_list(value, valid)
    return projected if projected is not None else "omitted"


def _conditions(value):
    if not isinstance(value, dict):
        return {}
    # Unknown predicates still constrain statements. Keep a constant marker so
    # an unrecognized restriction never turns into an unconditional statement.
    result = {}
    for op, rows in value.items():
        target = result.setdefault(op if op in IAM_OPERATORS else "unrecognized", {})
        if isinstance(rows, dict):
            for key, item in rows.items():
                name = key if iam_condition_key(key) else "unrecognized"
                target[name] = _condition_value(name.lower(), item)
        if not target:
            target["unrecognized"] = "omitted"
    return result


def iam_policy(value):
    document = documented_policy(value)
    if not isinstance(document, dict):
        return None
    rows = document.get("Statement")
    rows = [rows] if isinstance(rows, dict) else rows
    if not isinstance(rows, list):
        return None
    actions = lambda entry: _valid_list(entry, lambda item: isinstance(item, str) and iam_action(item))
    refs = lambda entry: _valid_list(entry, _resource)
    spec = record(Effect=enum("Allow", "Deny"), Action=actions, NotAction=actions, Resource=refs,
                  NotResource=refs, Principal=_principal, NotPrincipal=_principal, Condition=_conditions)
    return {"Statement": [project(row, spec) for row in rows if isinstance(row, dict)]}


_AOSS_DATA_PERMISSIONS = frozenset({
    "aoss:*", "aoss:CreateCollectionItems", "aoss:DeleteCollectionItems",
    "aoss:UpdateCollectionItems", "aoss:DescribeCollectionItems",
    "aoss:CreateIndex", "aoss:DeleteIndex", "aoss:UpdateIndex",
    "aoss:DescribeIndex", "aoss:ReadDocument", "aoss:WriteDocument",
})


def aoss_policy(value):
    document = documented_policy(value)
    if document is None:
        return None
    ref = lambda value: value if isinstance(value, str) and (
        value.startswith(("collection/", "index/")) and scalar(value) is not None) else None
    permission = lambda value: value if isinstance(value, str) and (
        value in _AOSS_DATA_PERMISSIONS or iam_action(value)) else None
    spec = record("AllowFromPublic AWSOwnedKey KmsARN", SourceVPCEs=[scalar],
                  SourceServices=[scalar], Principal=[lambda item: item if _resource(item) else None],
                  Rules=[record(Resource=[ref], Permission=[permission])])
    return project(document, [spec] if isinstance(document, list) else spec)


def _aoss_mappings(value):
    if not isinstance(value, dict):
        return {}
    properties = value.get("properties")
    if not isinstance(properties, dict):
        return {}
    field_spec = record("type dimension data_type", method=record("name engine space_type"))
    projected = {
        name: project(defn, field_spec)
        for name, defn in properties.items()
        if isinstance(name, str) and scalar(name) is not None and isinstance(defn, dict)
    }
    return {"properties": projected} if projected else {}


def _aoss_index_schema(value):
    if not isinstance(value, dict):
        return {}
    mappings = _aoss_mappings(value.get("mappings"))
    return {"mappings": mappings} if mappings else {}


def filter_tag(value):
    # Retain the existence of a tag filter even after omitting its name/value.
    return {"Key": "present"} if isinstance(value, dict) and value else {}


_ENCRYPTION = record("kmsKeyArn sseType")
_MODEL = record("embeddingModelArn embeddingModelType",
                embeddingModelConfiguration=record(bedrockEmbeddingModelConfiguration=record("dimensions embeddingDataType")),
                serverSideEncryptionConfiguration=_ENCRYPTION)
_STORAGE = record("type", s3VectorsConfiguration=record("indexArn indexName vectorBucketArn vectorBucketName"),
                  opensearchServerlessConfiguration=record("collectionArn vectorIndexName",
                  fieldMapping=record("vectorField textField metadataField")))
_CHUNKING = record("chunkingStrategy", fixedSizeChunkingConfiguration=record("maxTokens overlapPercentage"),
                  hierarchicalChunkingConfiguration=record("overlapTokens", levelConfigurations=[record("maxTokens")]),
                  semanticChunkingConfiguration=record("maxTokens bufferSize breakpointPercentileThreshold"))
_INGESTION = record(chunkingConfiguration=_CHUNKING, parsingConfiguration=record("parsingStrategy",
    bedrockFoundationModelConfiguration=record("modelArn parsingModality"),
    bedrockDataAutomationConfiguration=record("parsingModality")),
    customTransformationConfiguration=record(transformations=[lambda item: {}],
                                             intermediateStorage=lambda item: {"configured": True} if item else {}))
def _managed_size(value):
    if type(value) is int or type(value) is float and math.isfinite(value):
        return value
    if isinstance(value, str) and re.fullmatch(r"[0-9]+(?:\.[0-9]+)?", value) and len(value) <= 32:
        return value
    return "invalid"


_CONNECTOR_FILTER = record(maxFileSizeInMegaBytes=_managed_size, inclusionPrefixes=[scalar], exclusionPrefixes=[scalar],
                           inclusionPatterns=[lambda item: "present"], exclusionPatterns=[lambda item: "present"])


def _connector_filter(value):
    if value is not None and not isinstance(value, dict):
        return None
    result = project(value, _CONNECTOR_FILTER)
    if isinstance(value, dict) and value.keys() - _CONNECTOR_FILTER.keys():
        result["additional_filter_present"] = True
    for key in ("inclusionPrefixes", "exclusionPrefixes"):
        if isinstance(value, dict) and key in value and (
                not isinstance(value[key], list) or any(not isinstance(item, str) or scalar(item) is None for item in value[key])):
            return None
    return result


def _managed_connection(value):
    if value is None:
        return {}
    if not isinstance(value, dict):
        return None
    owner = value.get("bucketOwnerAccountId")
    if owner is not None and (not isinstance(owner, str) or not re.fullmatch(r"[0-9]{12}", owner)):
        return None
    return project(value, record("bucketName bucketOwnerAccountId"))


_CONNECTOR_PARAMETERS = record("type metadataFilesPrefix",
    version=enum("1"), aclEnabled=lambda value: value if type(value) is bool else None,
    connectionConfiguration=_managed_connection,
    filterConfiguration=_connector_filter,
    aclConfiguration=record("globalAccessControlListS3Uri"))


def _connector_parameters(value):
    # The SDK may surface this JSON value as an object or as serialized text.
    # Decode first, then apply the same allowlist. None marks malformed input;
    # absent/null values contain no settings and are handled as incomplete.
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except (ValueError, RecursionError):
            return None
    if value is None:
        return {}
    if not isinstance(value, dict):
        return None
    # Other connectors are identifiable, but their connection settings aren't needed.
    spec = record("type") if value.get("type") and value.get("type") != "S3" else _CONNECTOR_PARAMETERS
    return project(value, spec)


_MANAGED_CONNECTOR = record(connectorParameters=_connector_parameters,
    mediaExtractionConfiguration=record(**{
        f"{kind}ExtractionConfiguration": record(f"{kind}ExtractionStatus")
        for kind in ("image", "audio", "video")
    }))


def _managed_connector(value):
    if value is not None and not isinstance(value, dict):
        return None
    return project(value, _MANAGED_CONNECTOR)


_DATA_SOURCE = record("type", s3Configuration=record("bucketArn bucketOwnerAccountId", inclusionPrefixes=[scalar]),
    managedKnowledgeBaseConnectorConfiguration=_managed_connector)
_STATISTICS = record("""numberOfDocumentsScanned numberOfMetadataDocumentsScanned numberOfNewDocumentsIndexed
numberOfModifiedDocumentsIndexed numberOfDocumentsDeleted numberOfDocumentsFailed
numberOfMetadataDocumentsModified numberOfMetadataDocumentsFailed""")
_JOB = record("ingestionJobId dataSourceId knowledgeBaseId status startedAt updatedAt",
              statistics=_STATISTICS, failureReasons=[lambda item: "MOTIVO_LIBRE_OMITIDO"])
_PUBLIC_ACCESS = record(PublicAccessBlockConfiguration=record(
    "BlockPublicAcls IgnorePublicAcls BlockPublicPolicy RestrictPublicBuckets"))
_FILTER = record("Prefix ObjectSizeGreaterThan ObjectSizeLessThan", Tag=filter_tag,
                 And=record("Prefix ObjectSizeGreaterThan ObjectSizeLessThan", Tags=[filter_tag]))
_LIFECYCLE_RULE = record("ID Status Prefix", Filter=_FILTER,
    Expiration=record("Days Date ExpiredObjectDeleteMarker"),
    Transitions=[record("Days Date StorageClass")], NoncurrentVersionTransitions=[record("NoncurrentDays NewerNoncurrentVersions StorageClass")],
    NoncurrentVersionExpiration=record("NoncurrentDays NewerNoncurrentVersions"), AbortIncompleteMultipartUpload=record("DaysAfterInitiation"))
_BACKUP_LIFECYCLE = record("MoveToColdStorageAfterDays DeleteAfterDays OptInToArchiveForSupportedResources")
_TRAIL = record("Name TrailARN HomeRegion S3BucketName CloudWatchLogsLogGroupArn IsMultiRegionTrail IsOrganizationTrail "
                "LogFileValidationEnabled HasCustomEventSelectors KmsKeyId")
_DIMENSIONS = [record("Name Value")]
_METRIC = record("MetricName Namespace", Dimensions=_DIMENSIONS)
_TRAIL_SELECTOR_FIELDS = {"eventCategory", "readOnly", "resources.type", "resources.ARN"}


def trail_predicate(value):
    field = value.get("Field") if isinstance(value, dict) else None
    result = project(value, record("Field", **{
        op: [scalar if field in _TRAIL_SELECTOR_FIELDS else lambda item: "present"]
        for op in ("Equals", "StartsWith", "EndsWith", "NotEquals", "NotStartsWith", "NotEndsWith")
    }))
    if field not in _TRAIL_SELECTOR_FIELDS:
        result["Field"] = "unsupported_predicate"
    return result


def display_group_uri(value):
    return value if value in {"http://acs.amazonaws.com/groups/global/AllUsers",
                             "http://acs.amazonaws.com/groups/global/AuthenticatedUsers",
                             "http://acs.amazonaws.com/groups/s3/LogDelivery"} else None


_GET_DATA_SOURCE = record(dataSource=record(
    "name status dataSourceId knowledgeBaseId dataDeletionPolicy", description=description,
    dataSourceConfiguration=_DATA_SOURCE, serverSideEncryptionConfiguration=_ENCRYPTION,
    vectorIngestionConfiguration=_INGESTION))


def project_data_source(payload):
    """Allowlisted GetDataSource response shared by E5 and E6."""
    return project(payload, _GET_DATA_SOURCE)


_SCHEMAS = {
    ("bedrock-agent", "get_knowledge_base"): record(knowledgeBase=record(
        "name status knowledgeBaseId knowledgeBaseArn roleArn", description=description,
        knowledgeBaseConfiguration=record("type", vectorKnowledgeBaseConfiguration=_MODEL, managedKnowledgeBaseConfiguration=_MODEL),
        storageConfiguration=_STORAGE)),
    ("bedrock-agent", "get_data_source"): project_data_source,
    ("bedrock-agent", "list_knowledge_bases"): record(knowledgeBaseSummaries=[record("knowledgeBaseId name status")]),
    ("bedrock-agent", "list_data_sources"): record(dataSourceSummaries=[record("knowledgeBaseId dataSourceId name status")]),
    ("bedrock-agent", "list_ingestion_jobs"): record(ingestionJobSummaries=[_JOB]),
    ("bedrock-agent", "get_ingestion_job"): record(ingestionJob=_JOB),
    ("bedrock-agent", "get_resource_policy"): record(policy=iam_policy),
    ("bedrock", "get_inference_profile"): record("inferenceProfileArn inferenceProfileId status type", models=[record("modelArn")]),
    ("s3", "head_bucket"): record(BucketRegion=region),
    ("s3", "get_bucket_location"): record(LocationConstraint=lambda value: "EU" if value == "EU" else region(value)),
    ("s3", "get_bucket_encryption"): record(ServerSideEncryptionConfiguration=record(
        Rules=[record("BucketKeyEnabled", ApplyServerSideEncryptionByDefault=record("SSEAlgorithm KMSMasterKeyID"))])),
    ("s3", "get_bucket_policy"): record(Policy=iam_policy),
    ("s3", "get_bucket_policy_status"): record(PolicyStatus=record("IsPublic")),
    ("s3", "get_bucket_acl"): record(Grants=[record("Permission", Grantee=record("Type", URI=display_group_uri))]),
    ("s3", "get_bucket_ownership_controls"): record(OwnershipControls=record(Rules=[record("ObjectOwnership")])),
    ("s3", "get_public_access_block"): _PUBLIC_ACCESS,
    ("s3control", "get_public_access_block"): _PUBLIC_ACCESS,
    ("s3", "get_bucket_replication"): record(ReplicationConfiguration=record(Rules=[record("ID Status Prefix Priority",
        Filter=_FILTER, Destination=record("Bucket Account StorageClass",
            EncryptionConfiguration=record("ReplicaKmsKeyID")), DeleteMarkerReplication=record("Status"))])),
    ("s3", "get_bucket_lifecycle_configuration"): record(Rules=[_LIFECYCLE_RULE]),
    ("s3", "get_bucket_versioning"): record("Status MFADelete"),
    ("s3", "get_object_lock_configuration"): record(ObjectLockConfiguration=record("ObjectLockEnabled",
        Rule=record(DefaultRetention=record("Mode Days Years")))),
    ("s3vectors", "get_vector_bucket"): record(vectorBucket=record("vectorBucketName vectorBucketArn creationTime",
        encryptionConfiguration=_ENCRYPTION)),
    ("s3vectors", "get_index"): record(index=record("indexName indexArn vectorBucketName dimension distanceMetric dataType creationTime",
        encryptionConfiguration=_ENCRYPTION, metadataConfiguration=record(nonFilterableMetadataKeys=[lambda item: "present"]))),
    ("s3vectors", "get_vector_bucket_policy"): record(policy=iam_policy),
    ("opensearchserverless", "batch_get_collection"): record(collectionDetails=[record(
        "id name arn status type collectionGroupName kmsKeyArn", description=description)]),
    ("opensearchserverless", "batch_get_collection_group"): record(collectionGroupDetails=[record("name arn generation")]),
    ("opensearchserverless", "list_security_policies"): record(securityPolicySummaries=[record("name type policyVersion")]),
    ("opensearchserverless", "list_access_policies"): record(accessPolicySummaries=[record("name type policyVersion")]),
    ("opensearchserverless", "get_security_policy"): record(securityPolicyDetail=record("name type policyVersion", policy=aoss_policy)),
    ("opensearchserverless", "get_access_policy"): record(accessPolicyDetail=record("name type policyVersion", policy=aoss_policy)),
    ("opensearchserverless", "get_index"): record(indexSchema=_aoss_index_schema, mappings=_aoss_mappings),
    ("opensearchserverless", "batch_get_vpc_endpoint"): record(vpcEndpointDetails=[record("id name vpcId status subnetIds")]),
    ("ec2", "describe_vpc_endpoints"): record(VpcEndpoints=[record("VpcEndpointId VpcId ServiceName State")]),
    ("iam", "get_role"): record(Role=record("Arn RoleName Path", PermissionsBoundary=record("PermissionsBoundaryArn PermissionsBoundaryType"),
        AssumeRolePolicyDocument=iam_policy)),
    ("iam", "list_roles"): record(Roles=[record("Arn RoleName Path")]),
    ("iam", "list_role_policies"): record(PolicyNames=[scalar]),
    ("iam", "list_attached_role_policies"): record(AttachedPolicies=[record("PolicyArn PolicyName")]),
    ("iam", "get_role_policy"): record("RoleName PolicyName", PolicyDocument=iam_policy),
    ("iam", "get_policy"): record(Policy=record("Arn PolicyName DefaultVersionId")),
    ("iam", "get_policy_version"): record(PolicyVersion=record("VersionId IsDefaultVersion", Document=iam_policy)),
    ("kms", "describe_key"): record(KeyMetadata=record(
        "Arn AWSAccountId KeyId KeyState Enabled Origin KeySpec CustomerMasterKeySpec KeyUsage KeyManager MultiRegion CreationDate")),
    ("kms", "get_key_rotation_status"): record("KeyRotationEnabled RotationPeriodInDays NextRotationDate"),
    ("kms", "get_key_policy"): record(Policy=iam_policy),
    ("kms", "list_grants"): record(Grants=[record("GrantId GranteePrincipal", Operations=[scalar],
        Constraints=lambda value: {"present": True} if isinstance(value, dict) and value else {})]),
    ("guardduty", "list_malware_protection_plans"): record(MalwareProtectionPlans=[record("MalwareProtectionPlanId")]),
    ("guardduty", "get_malware_protection_plan"): record("Arn Status Role CreatedAt",
        ProtectedResource=record(S3Bucket=record("BucketName", ObjectPrefixes=[scalar])),
        Actions=record(Tagging=record("Status")), StatusReasons=[record(Code=lambda value: "reported" if value else None)]),
    ("cloudtrail", "describe_trails"): record(trailList=[_TRAIL]),
    ("cloudtrail", "list_trails"): record(Trails=[_TRAIL]),
    ("cloudtrail", "get_trail"): record(Trail=_TRAIL),
    ("cloudtrail", "get_trail_status"): record("IsLogging LatestDeliveryTime LatestCloudWatchLogsDeliveryTime",
        LatestDeliveryError=display_status, LatestCloudWatchLogsDeliveryError=display_status),
    ("cloudtrail", "get_event_selectors"): record(EventSelectors=[record("ReadWriteType IncludeManagementEvents",
        ExcludeManagementEventSources=[lambda item: "present"], DataResources=[record("Type", Values=[scalar])])],
        AdvancedEventSelectors=[record(FieldSelectors=[trail_predicate])]),
    ("cloudtrail", "list_event_data_stores"): record(EventDataStores=[record("EventDataStoreArn Status RetentionPeriod")]),
    ("cloudtrail", "get_event_data_store"): record("EventDataStoreArn Status RetentionPeriod MultiRegionEnabled OrganizationEnabled"),
    ("logs", "describe_delivery_sources"): record(deliverySources=[record("name arn logType", resourceArns=[scalar])]),
    ("logs", "describe_deliveries"): record(deliveries=[record("id arn deliverySourceName deliveryDestinationArn")]),
    ("logs", "get_delivery_destination"): record(deliveryDestination=record("name arn outputFormat",
        deliveryDestinationConfiguration=record("destinationResourceArn"))),
    ("logs", "describe_log_groups"): record(logGroups=[record("logGroupName logGroupArn arn retentionInDays kmsKeyId logGroupClass")]),
    ("cloudwatch", "describe_alarms"): record(MetricAlarms=[record("AlarmName AlarmArn Namespace MetricName StateValue Period EvaluationPeriods",
        Dimensions=_DIMENSIONS, Metrics=[record("Id ReturnData", MetricStat=record("Period Stat", Metric=_METRIC))])]),
    ("cloudwatch", "list_metrics"): record(Metrics=[_METRIC]),
    ("cloudwatch", "get_metric_data"): record(MetricDataResults=[record("Id StatusCode", Timestamps=[scalar], Values=[scalar])]),
    ("cloudwatch", "get_metric_statistics"): record(Datapoints=[record("Timestamp SampleCount Average Sum Minimum Maximum Unit")]),
    ("macie2", "get_macie_session"): record("status"),
    ("macie2", "describe_buckets"): record(buckets=[record("bucketArn accountId region sensitivityScore")]),
    ("macie2", "get_resource_profile"): record("profileUpdatedAt", statistics=record("totalItemsClassified")),
    ("backup", "list_recovery_points_by_resource"): record(RecoveryPoints=[record(
        "RecoveryPointArn BackupVaultName BackupVaultArn CreationDate Status EncryptionKeyArn IsEncrypted")]),
    ("backup", "list_copy_jobs"): record(CopyJobs=[record("State DestinationBackupVaultArn ResourceArn CreationDate CompletionDate")]),
    ("backup", "describe_recovery_point"): record(
        "Status BackupVaultArn RecoveryPointArn EncryptionKeyArn IsEncrypted ResourceArn CreationDate",
        Lifecycle=_BACKUP_LIFECYCLE, CalculatedLifecycle=record("DeleteAt MoveToColdStorageAt"),
        CreatedBy=record("BackupPlanId BackupPlanArn BackupPlanVersion BackupRuleId")),
    ("backup", "get_backup_plan"): record("BackupPlanId BackupPlanArn VersionId", BackupPlan=record(
        Rules=[record("RuleId RuleName TargetBackupVaultName", Lifecycle=_BACKUP_LIFECYCLE,
                      CopyActions=[record("DestinationBackupVaultArn", Lifecycle=_BACKUP_LIFECYCLE)])])),
    ("config", "describe_retention_configurations"): record(RetentionConfigurations=[record("Name RetentionPeriodInDays")]),
    ("config", "describe_delivery_channels"): record(DeliveryChannels=[record("name s3BucketName snsTopicARN")]),
}

_PAGINATION = {"nextToken", "NextToken", "Marker", "NextMarker", "NextContinuationToken"}
_PRIVATE_COMPONENTS = {
    ".txt", ".md", ".html", ".doc", ".docx", ".csv", ".xls", ".xlsx", ".pdf",
    ".jpg", ".jpeg", ".png", ".jpe", ".tif", ".tiff", ".gif", ".bmp", ".webp", ".svg", ".jp2", ".heic",
    ".mp3", ".wav", ".m4a", ".flac", ".ogg", ".mp4", ".mov", ".m4v",
    ".zip", ".ppt", ".pptx", ".json", ".xml", ".eml", ".avro", ".parquet", ".gz", ".tar",
}
_TAG_KNOWN = {
    "owner", "dataowner", "team", "responsable", "propietario", "equipo", "steward",
    "classification", "dataclassification", "clasificacion", "sensitivity", "datasensitivity",
    "sensibilidad", "confidentiality", "confidencialidad", "pii", "dataclass",
}
_MACIE_FINDING_TYPES = enum(
    "SensitiveData:S3Object/Credentials", "SensitiveData:S3Object/CustomIdentifier",
    "SensitiveData:S3Object/Financial", "SensitiveData:S3Object/Multiple", "SensitiveData:S3Object/Personal",
)
# Macie types from the public vocabulary used by the export; mask custom identifiers.
_MACIE_DATA_TYPE = re.compile(
    r"(?:ADDRESS|AGE|BANK_ACCOUNT_NUMBER|CREDIT_CARD(?:_[A-Z]+)?|DATE_OF_BIRTH|DRIVERS_LICENSE|"
    r"EMAIL_ADDRESS|IP_ADDRESS|LATITUDE_LONGITUDE|NAME|NATIONAL_IDENTIFICATION_NUMBER|"
    r"PASSPORT_NUMBER|PHONE_NUMBER|AWS_CREDENTIALS|AWS_ACCESS_KEY|AWS_SECRET_KEY|HTTP_COOKIE|"
    r"PRIVATE_KEY|OPENSSH_PRIVATE_KEY|PGP_PRIVATE_KEY|PKCS_PRIVATE_KEY|SA_PASSPORT_NUMBER|"
    r"(?:AU|BR|CA|CL|CN|DE|ES|FR|GB|IN|IT|JP|KR|MX|NZ|PT|SG|UK|US)_(?:"
    r"BANK_ACCOUNT_NUMBER|DRIVERS_LICENSE|ELECTORAL_ROLL|HEALTH_ID|NATIONAL_ID(?:ENTIFICATION)?(?:_NUMBER)?|"
    r"PASSPORT_NUMBER|SOCIAL_INSURANCE_NUMBER|SOCIAL_SECURITY_NUMBER|SSN|TAX_ID(?:_NUMBER)?))"
)


def positive_count(value):
    return value if type(value) is int and value >= 0 else None

def _indexed_s3_uri(identifier):
    if not isinstance(identifier, dict):
        return None, None
    location = identifier.get("s3") or identifier.get("s3Location")
    uri = (location.get("uri") if isinstance(location, dict) else None) or identifier.get("uri")
    if not isinstance(uri, str) or not uri.startswith("s3://"):
        return None, None
    try:
        parsed = urlsplit(uri)
    except ValueError:
        return None, None
    return (parsed.netloc, unquote(parsed.path[1:])) if parsed.netloc and parsed.path[1:] else (None, None)


class ReadProjection:
    def __init__(self):
        self._key = token_bytes(32)
        self._pagination = {}
        self._object_names = {}
        self._finding_ids = {}

    def alias(self, context, value):
        return hmac.new(self._key, (context + "\0" + value).encode("utf-8"), sha256).hexdigest()[:32]

    def object_key(self, bucket, key):
        if not isinstance(bucket, str) or not isinstance(key, str) or not key:
            return None
        # A sidecar keeps its suffix so an exact document/sidecar join works
        # without retaining the storage path in the projected rows.
        if key.lower().endswith(".metadata.json"):
            suffix = key[-len(".metadata.json"):]
            base = self.object_key(bucket, key[:-len(suffix)])
            alias = base + suffix if base else "obj-" + self.alias(bucket, key) + suffix
        else:
            extension = PurePosixPath(key).suffix.lower()
            ending = "/" if key.endswith("/") else (
                extension if extension in _PRIVATE_COMPONENTS else ".other" if extension else ""
            )
            alias = "obj-" + self.alias(bucket, key) + ending
        self._object_names[(bucket, alias)] = key
        return alias

    def object_key_startswith(self, key, prefixes):
        # Aliases incorporate the bucket, so they are unique in this scan.
        return any(original.startswith(tuple(prefixes))
                   for (_, alias), original in self._object_names.items() if alias == key)

    def request(self, service, operation, params):
        args = {key: self._pagination.get(value, value) if key in _PAGINATION or key == "ContinuationToken" else value
                for key, value in params.items()}
        if (service, operation) == ("bedrock-agent", "get_knowledge_base_documents"):
            translated = []
            for identifier in args.get("documentIdentifiers", []):
                bucket, key = _indexed_s3_uri(identifier)
                original = self._object_names.get((bucket, key))
                if original is not None:
                    translated.append({"dataSourceType": "S3", "s3": {"uri": f"s3://{bucket}/{quote(original, safe='/')}"}})
            args["documentIdentifiers"] = translated
        if (service, operation) == ("macie2", "get_findings"):
            args["findingIds"] = [self._finding_ids[item] for item in args.get("findingIds", []) if item in self._finding_ids]
        return args

    def _tag_key(self, value):
        if not isinstance(value, str) or not value:
            return None
        folded = "".join(char for char in value.casefold() if char.isalnum())
        if folded in _TAG_KNOWN:
            return value
        prefix = "aws:" if value.casefold().startswith("aws:") else ""
        return prefix + "tag-" + self.alias("tag-key", value)

    def _tags(self, payload):
        result = {}
        for field in ("tags", "TagSet"):
            if field not in payload:
                continue
            tags = payload[field]
            if isinstance(tags, dict):
                result[field] = {alias: None for key in tags if (alias := self._tag_key(key))}
            elif isinstance(tags, list):
                result[field] = [{"Key": alias} for row in tags if isinstance(row, dict)
                                 and (alias := self._tag_key(row.get("Key") or row.get("key")))]
        return result

    def _document(self, item):
        result = project(item, record("knowledgeBaseId dataSourceId updatedAt",
            status=enum("INDEXED", "FAILED", "IN_PROGRESS", "PENDING", "NOT_FOUND", "METADATA_UPDATE_FAILED",
                        "IGNORED", "DELETING", "DELETE_IN_PROGRESS", "DELETED", "PARTIALLY_INDEXED",
                        "METADATA_UPDATE_IN_PROGRESS", "STARTING")))
        bucket, key = _indexed_s3_uri(item.get("identifier"))
        if bucket and (alias := self.object_key(bucket, key)):
            result["identifier"] = {"s3": {"uri": f"s3://{bucket}/{alias}"}}
        return result

    def _finding_ids_projection(self, values):
        result = []
        for value in values if isinstance(values, list) else []:
            if isinstance(value, str) and value:
                alias = self.alias("finding", value)
                self._finding_ids[alias] = value
                result.append(alias)
        return result

    def _finding(self, item):
        result = project(item, record(
            "updatedAt", category=enum("CLASSIFICATION", "POLICY"), type=_MACIE_FINDING_TYPES,
            severity=record(description=enum("Low", "Medium", "High", "LOW", "MEDIUM", "HIGH")),
            resourcesAffected=record(s3Bucket=record("name"), s3Object=record("key versionId")),
            classificationDetails=record(result=record(
                sensitiveData=[record(detections=[record(type=lambda item: item if isinstance(item, str)
                    and _MACIE_DATA_TYPE.fullmatch(item) else "OTHER", count=positive_count)])],
                customDataIdentifiers=record(detections=[record(count=positive_count)]),
            ))))
        original = item.get("id")
        if isinstance(original, str):
            result["id"] = self.alias("finding", original)
        resources = result.get("resourcesAffected", {})
        obj = resources.get("s3Object")
        if obj:
            obj["key"] = self.object_key((resources.get("s3Bucket") or {}).get("name"), obj.get("key"))
            if isinstance(obj.get("versionId"), str):
                obj["versionId"] = self.alias("object-version", obj["versionId"])
        detections = (((result.get("classificationDetails") or {}).get("result") or {})
                      .get("customDataIdentifiers") or {}).get("detections") or []
        for detection in detections:
            detection["type"] = "CUSTOM_IDENTIFIER"
        return result

    def response(self, service, operation, payload, params):
        if not isinstance(payload, dict):
            return {}
        route = service, operation
        if route == ("s3", "list_objects_v2"):
            result = project(payload, record("IsTruncated", Contents=[record("LastModified", Size=positive_count)]))
            rows = payload.get("Contents")
            if isinstance(rows, list):
                result["Contents"] = [
                    {**project(row, record("LastModified", Size=positive_count)), "Key": alias}
                    for row in rows if isinstance(row, dict) and (alias := self.object_key(params.get("Bucket"), row.get("Key")))
                ]
        elif route in {("bedrock-agent", "list_knowledge_base_documents"), ("bedrock-agent", "get_knowledge_base_documents")}:
            rows = payload.get("documentDetails")
            result = {"documentDetails": [self._document(row) for row in rows if isinstance(row, dict)]} if isinstance(rows, list) else {}
        elif route == ("macie2", "list_findings"):
            result = {"findingIds": self._finding_ids_projection(payload.get("findingIds"))}
        elif route == ("macie2", "get_findings"):
            rows = payload.get("findings")
            result = {"findings": [self._finding(row) for row in rows if isinstance(row, dict)]} if isinstance(rows, list) else {}
        elif route == ("s3vectors", "list_vectors"):
            rows = payload.get("vectors")
            result = {"vectors": ([{}] if rows else []) if isinstance(rows, list) else None}
            # A token only indicates truncation. ListVectors never accepts it.
            if payload.get("nextToken"):
                result["nextToken"] = True
            return result
        elif operation in {"list_tags_for_resource", "get_bucket_tagging"}:
            result = self._tags(payload)
        else:
            result = project(payload, _SCHEMAS.get(route, {}))
        for field in _PAGINATION:
            value = payload.get(field)
            if isinstance(value, str) and value:
                alias = self.alias("pagination", value)
                self._pagination[alias] = value
                result[field] = alias
        if "IsTruncated" in payload:
            result["IsTruncated"] = payload["IsTruncated"] is True
        if route == ("s3", "head_bucket"):
            headers = (payload.get("ResponseMetadata") or {}).get("HTTPHeaders") or {}
            result["BucketRegion"] = result.get("BucketRegion") or region(headers.get("x-amz-bucket-region"))
        return result
