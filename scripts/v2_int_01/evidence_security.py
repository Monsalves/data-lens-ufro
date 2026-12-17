"""Synthetic source security, CloudTrail and observation responses for E6."""

from hashlib import sha256
import json
from uuid import NAMESPACE_URL, uuid5


PRIMARY_REGION = "us-east-1"
DELIVERY_NAME = "corpus-ingestion-x47"
TRAIL_NAME = "corpus-audit-y28"
PUBLIC_BLOCK = {"PublicAccessBlockConfiguration": {
    "BlockPublicAcls": True, "IgnorePublicAcls": True,
    "BlockPublicPolicy": True, "RestrictPublicBuckets": True,
}}


def _key_arn(account, region, purpose):
    key_id = uuid5(NAMESPACE_URL, f"data-lens/corpus/{account}/{region}/{purpose}")
    return f"arn:aws:kms:{region}:{account}:key/{key_id}"


def source_key_arn(account, region):
    return _key_arn(account, region, "source")


def managed_key_arn(account, region):
    return _key_arn(account, region, "managed")


def _s3(operation, params, account, region, bucket_arn_b):
    bucket_arn = f"arn:aws:s3:::{params['Bucket']}"
    protected_source = bucket_arn == bucket_arn_b or region != PRIMARY_REGION
    if operation == "get_bucket_encryption":
        default = ({"SSEAlgorithm": "aws:kms", "KMSMasterKeyID": source_key_arn(account, region)}
                   if protected_source else {"SSEAlgorithm": "AES256"})
        return {"ServerSideEncryptionConfiguration": {"Rules": [{"ApplyServerSideEncryptionByDefault": default}]}}
    if operation == "get_bucket_policy":
        statements = [{
            "Effect": "Allow",
            "Principal": {"AWS": f"arn:aws:iam::{account}:root"},
            "Action": "s3:GetObject", "Resource": bucket_arn + "/corpus/*",
        }]
        if protected_source:
            statements.append({
                "Effect": "Deny", "Principal": "*", "Action": "s3:*",
                "Resource": [bucket_arn, bucket_arn + "/*"],
                "Condition": {"Bool": {"aws:SecureTransport": "false"}},
            })
        return {"Policy": json.dumps({"Version": "2012-10-17", "Statement": statements})}
    if operation == "get_bucket_acl":
        owner = {"ID": sha256(f"corpus-owner:{account}".encode()).hexdigest()}
        return {"Owner": owner, "Grants": [{"Grantee": {**owner, "Type": "CanonicalUser"},
                                           "Permission": "FULL_CONTROL"}]}
    return {
        "get_public_access_block": PUBLIC_BLOCK,
        "get_bucket_policy_status": {"PolicyStatus": {"IsPublic": False}},
        "get_bucket_ownership_controls": {"OwnershipControls": {"Rules": [{"ObjectOwnership": "BucketOwnerEnforced"}]}},
    }.get(operation)


def _kms(operation, params, account):
    if operation == "describe_key":
        key_arn = params["KeyId"]
        return {"KeyMetadata": {
            "Arn": key_arn, "KeyId": key_arn.rsplit("/", 1)[-1], "AWSAccountId": account,
            "KeyState": "Enabled", "Enabled": True, "KeyManager": "CUSTOMER",
            "KeySpec": "SYMMETRIC_DEFAULT", "KeyUsage": "ENCRYPT_DECRYPT", "Origin": "AWS_KMS", "MultiRegion": False,
        }}
    if operation == "get_key_policy":
        return {"Policy": json.dumps({"Version": "2012-10-17", "Statement": [{
            "Effect": "Allow", "Principal": {"AWS": f"arn:aws:iam::{account}:root"},
            "Action": "kms:*", "Resource": "*",
        }]})}
    if operation == "list_grants":
        key_arn = params["KeyId"]
        grants = []
        if key_arn == managed_key_arn(account, PRIMARY_REGION):
            grants.append({"KeyId": key_arn, "GrantId": sha256(key_arn.encode()).hexdigest(),
                           "GranteePrincipal": "bedrock.amazonaws.com", "RetiringPrincipal": "bedrock.amazonaws.com",
                           "Operations": ["Decrypt", "GenerateDataKey"]})
        return {"Grants": grants, "Truncated": False}
    if operation == "get_key_rotation_status":
        return {"KeyRotationEnabled": True, "RotationPeriodInDays": 365}
    return None


def _trail(operation, account, region, kb_arn_b, bucket_arn_b):
    trail_arn = f"arn:aws:cloudtrail:{PRIMARY_REGION}:{account}:trail/{TRAIL_NAME}"
    trail = {"Name": TRAIL_NAME, "TrailARN": trail_arn, "HomeRegion": PRIMARY_REGION,
             "S3BucketName": f"corpus-evidence-y28-{account}", "IsMultiRegionTrail": False,
             "LogFileValidationEnabled": True, "IsOrganizationTrail": False}
    return {
        "list_trails": {"Trails": [{"TrailARN": trail_arn, "Name": TRAIL_NAME,
                                    "HomeRegion": PRIMARY_REGION}] if region == PRIMARY_REGION else []},
        "get_trail": {"Trail": trail},
        "get_trail_status": {"IsLogging": True},
        "get_event_selectors": {"TrailARN": trail_arn, "AdvancedEventSelectors": [
            {"Name": "Control-plane", "FieldSelectors": [{"Field": "eventCategory", "Equals": ["Management"]}]},
            {"Name": "Corpus objects", "FieldSelectors": [
                {"Field": "eventCategory", "Equals": ["Data"]},
                {"Field": "resources.type", "Equals": ["AWS::S3::Object"]},
                {"Field": "resources.ARN", "StartsWith": [bucket_arn_b + "/corpus/"]},
            ]},
            {"Name": "Knowledge base events", "FieldSelectors": [
                {"Field": "eventCategory", "Equals": ["Data"]},
                {"Field": "resources.type", "Equals": ["AWS::Bedrock::KnowledgeBase"]},
                {"Field": "resources.ARN", "Equals": [kb_arn_b]},
            ]},
        ]},
    }.get(operation)


def _logs(operation, params, account, region, kb_arn_b):
    base = f"arn:aws:logs:{region}:{account}"
    destination = f"{base}:delivery-destination:{DELIVERY_NAME}"
    group_name = f"/corpus/{DELIVERY_NAME}"
    log_group = f"{base}:log-group:{group_name}"
    if operation == "describe_delivery_sources":
        return {"deliverySources": [{"name": DELIVERY_NAME, "arn": f"{base}:delivery-source:{DELIVERY_NAME}",
                                     "resourceArns": [kb_arn_b], "logType": "APPLICATION_LOGS"}]
                if kb_arn_b in params.get("resourceArns", [kb_arn_b]) else []}
    return {
        "describe_deliveries": {"deliveries": [{"id": "z84g8yp2", "arn": f"{base}:delivery:z84g8yp2",
                                 "deliverySourceName": DELIVERY_NAME, "deliveryDestinationArn": destination,
                                 "deliveryDestinationType": "CWL"}]
                                if DELIVERY_NAME in params.get("deliverySourceNames", [DELIVERY_NAME]) else []},
        "get_delivery_destination": {"deliveryDestination": {
            "name": DELIVERY_NAME, "arn": destination, "deliveryDestinationType": "CWL", "outputFormat": "json",
            "deliveryDestinationConfiguration": {"destinationResourceArn": log_group},
        }},
        "describe_log_groups": {"logGroups": [{"logGroupName": group_name, "logGroupArn": log_group,
                                               "arn": log_group + ":*", "retentionInDays": 90}]
                                if log_group in params.get("logGroupIdentifiers", [log_group]) else []},
    }.get(operation)


def answer_security(service, operation, params, *, account, region, kb_arn_b, bucket_arn_b):
    if service == "s3" and operation in {"get_bucket_encryption", "get_bucket_policy", "get_public_access_block",
                                          "get_bucket_policy_status", "get_bucket_ownership_controls", "get_bucket_acl"}:
        return _s3(operation, params, account, region, bucket_arn_b)
    if service == "s3control" and operation == "get_public_access_block":
        return PUBLIC_BLOCK
    if service == "kms":
        return _kms(operation, params, account)
    if service == "cloudtrail":
        return _trail(operation, account, region, kb_arn_b, bucket_arn_b)
    if service == "logs":
        return _logs(operation, params, account, region, kb_arn_b)
    if service == "cloudwatch" and operation == "describe_alarms":
        name = "corpus-ingestion-threshold-x47"
        return {"MetricAlarms": [{
            "AlarmName": name, "AlarmArn": f"arn:aws:cloudwatch:{region}:{account}:alarm:{name}",
            "Namespace": "CorpusOps/Ingestion", "MetricName": "IngestionErrors",
            "Dimensions": [{"Name": "KnowledgeBaseId", "Value": kb_arn_b.rsplit("/", 1)[-1]}],
            "Period": 300, "EvaluationPeriods": 1, "ComparisonOperator": "GreaterThanOrEqualToThreshold",
            "Threshold": 1.0, "Statistic": "Sum", "ActionsEnabled": False, "StateValue": "INSUFFICIENT_DATA",
        }] if region == PRIMARY_REGION else []}
    if service == "cloudwatch" and operation == "get_metric_data":
        return {"MetricDataResults": [{"Id": query["Id"], "Timestamps": [], "Values": [], "StatusCode": "Complete"}
                                      for query in params["MetricDataQueries"]]}
    return None
