"""Offline classifiers for public AWS vocabulary in the E6 export."""

from functools import lru_cache
from fnmatch import fnmatchcase
import json
from pathlib import Path
import re

from botocore import xform_name
from botocore.loaders import create_loader
from botocore.exceptions import UnknownServiceError


# Concrete EncryptionContext keys documented by AgentCore. The upstream IAM
# catalog supplies only the generic context-key placeholder.
_AGENTCORE_KMS_CONDITION_KEYS = {
    "kms:encryptioncontext:aws:bedrock-agentcore-gateway:arn",
    "kms:encryptioncontext:aws:bedrock-agentcore-policy:policy-engine-arn",
}


@lru_cache(maxsize=1)
def iam_catalog():
    data = json.loads(Path(__file__).with_name("e6_iam_catalog.json").read_text(encoding="utf-8"))
    actions = {name: frozenset(a.casefold() for a in service["actions"])
               for name, service in data["services"].items()}
    keys = {key.casefold() for service in data["services"].values() for key in service["conditions"]}
    keys.update(key.casefold() for key in data["global_conditions"])
    return actions, frozenset(keys | _AGENTCORE_KMS_CONDITION_KEYS)


@lru_cache(maxsize=4096)
def iam_action(value):
    if value == "*":
        return True
    if not re.fullmatch(r"[a-zA-Z0-9-]+:[a-zA-Z0-9*?]+", value):
        return False
    service, pattern = value.casefold().split(":")
    candidates = iam_catalog()[0].get(service, ())
    return pattern in candidates or (
        ("*" in pattern or "?" in pattern) and any(fnmatchcase(action, pattern) for action in candidates)
    )


def iam_condition_key(value):
    # Catalog entries with dynamic suffixes use literal documentation placeholders.
    # An actual tag name or a provider hostname is never copied.
    return value.casefold() in iam_catalog()[1]


_OPERATORS = frozenset("""
StringEquals StringNotEquals StringEqualsIgnoreCase StringNotEqualsIgnoreCase StringLike StringNotLike
NumericEquals NumericNotEquals NumericLessThan NumericLessThanEquals NumericGreaterThan NumericGreaterThanEquals
DateEquals DateNotEquals DateLessThan DateLessThanEquals DateGreaterThan DateGreaterThanEquals
Bool BinaryEquals IpAddress NotIpAddress ArnEquals ArnLike ArnNotEquals ArnNotLike
""".split())
IAM_OPERATORS = _OPERATORS | {"Null"} | frozenset(
    prefix + operator + suffix
    for prefix in ("", "ForAllValues:", "ForAnyValue:")
    for operator in _OPERATORS
    for suffix in ("", "IfExists")
)

_LOADER = create_loader()


@lru_cache(maxsize=128)
def _service_model(service):
    if not isinstance(service, str) or service not in SDK_SERVICES:
        return {}
    try:
        return _LOADER.load_service_model(service, "service-2")
    except UnknownServiceError:
        return {}


SDK_SERVICES = frozenset(_LOADER.list_available_services("service-2"))


@lru_cache(maxsize=128)
def aws_operations(service):
    return {label: operation for operation in _service_model(service).get("operations", {})
            for label in (operation, xform_name(operation))}


@lru_cache(maxsize=128)
def aws_error_codes(service):
    return frozenset(
        shape.get("error", {}).get("code", name)
        for name, shape in _service_model(service).get("shapes", {}).items() if shape.get("exception")
    )


@lru_cache(maxsize=1)
def aws_regions():
    return frozenset(
        region for partition in _LOADER.load_data("endpoints")["partitions"]
        for region in partition["regions"]
    )


@lru_cache(maxsize=1)
def public_models():
    return frozenset(Path(__file__).with_name("e6_bedrock_models.txt").read_text(encoding="utf-8").split())
