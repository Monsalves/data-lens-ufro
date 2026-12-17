"""SDK operations authorized by the diagnostic contract, enforced before dispatch."""

import re

from botocore import xform_name
from botocore.exceptions import ClientError
from botocore.loaders import create_loader


# The API names correspond to the approved matrix. SDK names are derived as botocore does.
_API_OPERATIONS = {
    "sts": ("sts", (
        "GetCallerIdentity",
    )),
    "bedrock-agent": ("bedrock", (
        "ListAgents", "ListAgentAliases", "ListAgentVersions",
        "GetAgentAlias", "ListAgentKnowledgeBases", "ListKnowledgeBases",
        "GetKnowledgeBase", "ListDataSources", "GetDataSource",
        "ListTagsForResource", "ListIngestionJobs", "GetIngestionJob",
        "ListKnowledgeBaseDocuments", "GetKnowledgeBaseDocuments", "GetResourcePolicy",
    )),
    "bedrock": ("bedrock", (
        "GetInferenceProfile",
    )),
    "bedrock-agentcore-control": ("bedrock-agentcore", (
        "ListHarnesses", "ListHarnessVersions", "ListHarnessEndpoints",
        "ListAgentRuntimes", "ListAgentRuntimeVersions", "ListAgentRuntimeEndpoints",
        "GetHarnessEndpoint", "GetAgentRuntimeEndpoint", "ListGateways",
        "GetGateway", "ListGatewayTargets", "GetGatewayTarget",
    )),
    "s3": ("s3", (
        "HeadBucket", "ListObjectsV2", "GetBucketLocation",
        "GetBucketTagging", "GetBucketEncryption", "GetBucketPolicy",
        "GetBucketPolicyStatus", "GetBucketAcl", "GetBucketOwnershipControls",
        "GetPublicAccessBlock", "GetBucketReplication", "GetBucketLifecycleConfiguration",
        "GetBucketVersioning", "GetObjectLockConfiguration",
    )),
    "s3control": ("s3", (
        "GetPublicAccessBlock",
    )),
    "opensearchserverless": ("aoss", (
        "BatchGetCollection", "BatchGetCollectionGroup", "GetIndex",
        "ListTagsForResource", "ListSecurityPolicies", "GetSecurityPolicy",
        "ListAccessPolicies", "GetAccessPolicy", "BatchGetVpcEndpoint",
    )),
    "s3vectors": ("s3vectors", (
        "GetVectorBucket", "GetIndex", "GetVectorBucketPolicy",
        "ListTagsForResource", "ListVectors",
    )),
    "ec2": ("ec2", (
        "DescribeVpcEndpoints",
    )),
    "iam": ("iam", (
        "GetRole", "ListRolePolicies", "GetRolePolicy",
        "ListAttachedRolePolicies", "GetPolicy", "GetPolicyVersion",
        "ListRoles",
    )),
    "kms": ("kms", (
        "DescribeKey", "GetKeyRotationStatus", "GetKeyPolicy",
        "ListGrants",
    )),
    "cloudtrail": ("cloudtrail", (
        "DescribeTrails", "ListTrails", "GetTrail",
        "GetTrailStatus", "GetEventSelectors", "ListEventDataStores",
        "GetEventDataStore",
    )),
    "logs": ("logs", (
        "DescribeDeliverySources", "DescribeDeliveries", "GetDeliveryDestination",
        "DescribeLogGroups",
    )),
    "cloudwatch": ("cloudwatch", (
        "DescribeAlarms", "GetMetricData", "GetMetricStatistics",
        "ListMetrics",
    )),
    "macie2": ("macie2", (
        "GetMacieSession", "DescribeBuckets", "ListFindings",
        "GetFindings", "GetResourceProfile",
    )),
    "backup": ("backup", (
        "ListRecoveryPointsByResource", "DescribeRecoveryPoint", "ListCopyJobs",
        "GetBackupPlan",
    )),
    "config": ("config", (
        "DescribeRetentionConfigurations", "DescribeDeliveryChannels",
    )),
    "guardduty": ("guardduty", (
        "ListMalwareProtectionPlans", "GetMalwareProtectionPlan",
    )),
}

# AWS authorizes these APIs with an action that differs from the API name.
_IAM_NAMES = {
    ("s3", "HeadBucket"): "ListBucket",
    ("s3", "ListObjectsV2"): "ListBucket",
    ("s3", "GetBucketEncryption"): "GetEncryptionConfiguration",
    ("s3", "GetPublicAccessBlock"): "GetBucketPublicAccessBlock",
    ("s3", "GetBucketReplication"): "GetReplicationConfiguration",
    ("s3", "GetBucketLifecycleConfiguration"): "GetLifecycleConfiguration",
    ("s3", "GetObjectLockConfiguration"): "GetBucketObjectLockConfiguration",
    ("s3control", "GetPublicAccessBlock"): "GetAccountPublicAccessBlock",
}

OPERATION_ACTIONS = {
    (service, xform_name(api)): f"{prefix}:{_IAM_NAMES.get((service, api), api)}"
    for service, (prefix, apis) in _API_OPERATIONS.items()
    for api in apis
}
OPERATIONS = {
    service: frozenset(xform_name(api) for api in apis)
    for service, (_, apis) in _API_OPERATIONS.items()
}

_ACCOUNT = re.compile(r"[0-9]{12}")
_VECTOR_PRESENCE = {"maxResults": 1, "returnData": False, "returnMetadata": False}
_RESOURCE_FIELDS = {"name", "trailnamelist", "eventdatastore"}
_S3_LIST_PARAMETERS = {"Bucket", "ExpectedBucketOwner", "Prefix", "ContinuationToken", "MaxKeys", "FetchOwner"}
_COMMERCIAL_REGIONS = frozenset(
    region
    for partition in create_loader().load_data("endpoints")["partitions"]
    if partition.get("partition") == "aws"
    for region in partition.get("regions", {})
)


class DiagnosticOperationError(ValueError):
    """The backend rejected a service, operation, or parameter before contacting AWS."""


class DiagnosticScopeError(ClientError):
    """Route a local scope exclusion through the reader's normal evidence path."""

    def __init__(self, operation):
        super().__init__({"Error": {"Code": "DiagnosticResourceOutOfScope",
                                   "Message": "El recurso está fuera del alcance del diagnóstico."}}, operation)


def _check_resource_arn(value, account, region, partition, operation, *, aws_policy=False):
    parts = value.split(":", 5)
    if aws_policy and len(parts) == 6 and parts[1:5] == [partition, "iam", "", "aws"]:
        if parts[5].startswith("policy/"):
            return
    if (len(parts) != 6 or parts[1] != partition or parts[3] not in {"", region}
            or parts[4] not in {"", account} or not parts[5]):
        raise DiagnosticScopeError(operation)
    if parts[2] in {"iam", "s3vectors"} and parts[4] != account:
        raise DiagnosticScopeError(operation)


class _DiagnosticClient:
    def __init__(self, session, service, account, region, partition, options):
        self._service, self._account, self._region, self._partition = service, account, region, partition
        self._session, self._options = session, options
        self._client = None

    def __getattr__(self, operation):
        if operation not in OPERATIONS[self._service]:
            raise DiagnosticOperationError(f"Operación SDK no autorizada para diagnóstico: {self._service}.{operation}")

        def call(**params):
            self._check_parameters(operation, params)
            if self._client is None:
                self._client = self._session.client(self._service, **self._options)
            return getattr(self._client, operation)(**params)

        return call

    def _check_parameters(self, operation, params):
        service, account, region = self._service, self._account, self._region
        if service == "s3":
            bucket = params.get("Bucket")
            if (not isinstance(bucket, str) or bucket.startswith("arn:")
                    or bucket.endswith(("--x-s3", "-s3alias", ".mrap"))
                    or params.get("ExpectedBucketOwner", account) != account):
                raise DiagnosticScopeError(operation)
            if operation == "list_objects_v2" and (params.get("FetchOwner", False) is not False
                                                   or set(params) - _S3_LIST_PARAMETERS):
                raise DiagnosticOperationError("ListObjectsV2 solo admite el listado de metadatos básicos de objetos.")
            params["ExpectedBucketOwner"] = account
        elif service == "s3control" and params.get("AccountId") != account:
            raise DiagnosticScopeError(operation)
        elif service == "s3vectors" and operation == "list_vectors" and (
                set(params) != {*_VECTOR_PRESENCE, "indexArn"}
                or any(type(params[key]) is not type(value) or params[key] != value
                       for key, value in _VECTOR_PRESENCE.items())):
            raise DiagnosticOperationError("ListVectors solo permite comprobar presencia sin datos, metadatos ni paginación.")

        for name, value in params.items():
            name = name.lower()
            if not (name.endswith(("arn", "arns", "id", "ids", "identifier")) or name in _RESOURCE_FIELDS):
                continue
            values = value if isinstance(value, (tuple, list)) else (value,)
            for item in values:
                if isinstance(item, str) and item.startswith("arn:"):
                    _check_resource_arn(item, account, region, self._partition, operation,
                                        aws_policy=service == "iam" and name == "policyarn")
                elif service in {"iam", "s3vectors"} and name.endswith("arn"):
                    raise DiagnosticScopeError(operation)


class DiagnosticSession:
    """Expose only approved SDK methods for the STS-verified account."""

    def __init__(self, session, account_id, partition="aws"):
        if not (isinstance(account_id, str) and _ACCOUNT.fullmatch(account_id) and partition == "aws"):
            raise DiagnosticOperationError("El diagnóstico requiere una cuenta verificada en la partición comercial de AWS.")
        self._session, self._account, self._partition = session, account_id, partition
        self.region_name = session.region_name

    def client(self, service, **kwargs):
        if service not in OPERATIONS:
            raise DiagnosticOperationError(f"Servicio SDK no autorizado para diagnóstico: {service}")
        if set(kwargs) - {"config", "region_name", "verify"} or kwargs.get("verify") is False:
            raise DiagnosticOperationError("El cliente de diagnóstico usa la sesión STS y los endpoints AWS verificados.")
        explicit_region = kwargs.get("region_name")
        if "region_name" in kwargs and explicit_region is not None and (
            not isinstance(explicit_region, str) or explicit_region not in _COMMERCIAL_REGIONS
        ):
            raise DiagnosticOperationError(
                f"La región de diagnóstico debe pertenecer a la partición comercial aws: {explicit_region}"
            )
        region = explicit_region or self.region_name
        if region is not None and (not isinstance(region, str) or region not in _COMMERCIAL_REGIONS):
            raise DiagnosticOperationError(
                f"La región de diagnóstico debe pertenecer a la partición comercial aws: {region}"
            )
        return _DiagnosticClient(self._session, service, self._account, region, self._partition, kwargs)
