"""Shared controls for live documentation, validated output and historical links."""
import re
from unicodedata import normalize
from urllib.parse import unquote, urlsplit

from backend.recommendations.evidence_adapter import (
    SensitiveLeakError, _ACCESS_KEY_ID, _BEARER_TOKEN, _CREDENTIAL_ASSIGNMENT, _SECRET_VALUE, decode_privacy_entities,
)

ALLOWED_DOCUMENT_RULES = {
    "docs.aws.amazon.com": {"allow_all": True},
    "aws.amazon.com": {"allow_all": True, "deny_prefixes": ("/marketplace",)},
    "repost.aws": {"allow_prefixes": ("/knowledge-center",)},
    "docs.amplify.aws": {"allow_all": True},
    "ui.docs.amplify.aws": {"allow_all": True},
    "constructs.dev": {
        "allow_prefixes": (
            "/packages/@aws-cdk",
            "/packages/@aws-cdk-containers",
            "/packages/cdk8s",
        ),
    },
    "github.com": {
        "allow_prefixes": (
            "/aws-cloudformation/aws-cloudformation-templates",
            "/aws-samples/",
            "/awsdocs/aws-cdk-guide",
            "/awslabs/aws-solutions-constructs",
            "/cdklabs/cdk-nag",
        ),
    },
    "strandsagents.com": {"allow_all": True},
}

def _prefix_matches(path, prefix):
    if prefix.endswith("/"):
        return path.startswith(prefix)
    return path == prefix or path.startswith(prefix + "/")


def valid_document_text(value):
    return isinstance(value, str) and not re.search(r"[\ud800-\udfff]", value)


def public_url(value):
    if not valid_document_text(value) or len(value) > 2048 or any(c.isspace() for c in value):
        return False
    if "?" in value or "#" in value or re.search(r"[\\\x00-\x20]", value):
        return False
    try:
        u = urlsplit(value)
        port = u.port
    except ValueError:
        return False
    host = (u.hostname or "").lower()
    rule = ALLOWED_DOCUMENT_RULES.get(host)
    if (
        rule is None
        or u.scheme != "https"
        or "@" in u.netloc
        or u.username is not None
        or u.password is not None
        or port not in (None, 443)
        or u.query
        or u.fragment
    ):
        return False
    raw_path = u.path or "/"
    decoded_path = unquote(raw_path)
    if unquote(decoded_path) != decoded_path:
        return False
    if re.search(r"[?#\\\x00-\x20\x7f]", decoded_path):
        return False
    if "//" in raw_path or "//" in decoded_path:
        return False
    if any(seg in (".", "..") for seg in raw_path.split("/")) or any(
        seg in (".", "..") for seg in decoded_path.split("/")
    ):
        return False
    lowered_path = decoded_path.lower()
    for denied in rule.get("deny_prefixes", ()):
        if _prefix_matches(lowered_path, denied):
            return False
    if rule.get("allow_all"):
        return True
    allowed_prefixes = rule.get("allow_prefixes", ())
    return any(_prefix_matches(decoded_path, prefix) for prefix in allowed_prefixes)


_DOCUMENT_SECRET = re.compile(_SECRET_VALUE)
_OUTPUT_SECRET = re.compile("|".join((_ACCESS_KEY_ID, _SECRET_VALUE, _BEARER_TOKEN)))


def check_credentials(text, *, public_excerpt=False):
    """Credentials that could authenticate are blocked even in public extracts."""
    pattern = _DOCUMENT_SECRET if public_excerpt else _OUTPUT_SECRET
    text = normalize("NFKC", text)
    for _ in range(3):
        if pattern.search(text):
            raise SensitiveLeakError("Se bloqueó una credencial.", rule="credential_pattern")
        if _CREDENTIAL_ASSIGNMENT.search(text):
            raise SensitiveLeakError("Se bloqueó una credencial.", rule="credential_assignment")
        decoded = decode_privacy_entities(unquote(text))
        if text == decoded:
            return
        text = normalize("NFKC", decoded)
    raise SensitiveLeakError("Codificación ambigua.", rule="ambiguous_encoding")
