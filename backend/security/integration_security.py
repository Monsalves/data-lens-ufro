"""Production settings and Cognito access-token verification."""

from asyncio import Lock
from dataclasses import dataclass
import ipaddress
from os import environ
import re
from time import monotonic

import httpx
import jwt


_DNS_NAME = re.compile(r"(?:[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.)+[a-z](?:[a-z0-9-]{0,61}[a-z0-9])?")
_POOL_ID = re.compile(r"([a-z]{2}(?:-[a-z0-9]+)+-\d+)_[A-Za-z0-9]+")
_CLIENT_ID = re.compile(r"[A-Za-z0-9_+]{1,128}")
_JWKS_TTL_SECONDS = 300
_JWKS_RETRY_SECONDS = 30


def _is_public_host(value):
    """Accept a DNS name or a canonical dotted-quad IPv4 address, never a port."""
    if len(value) > 253:
        return False
    if _DNS_NAME.fullmatch(value):
        return True
    try:
        address = ipaddress.IPv4Address(value)
    except ValueError:
        return False
    return (str(address) == value and not (address.is_unspecified or address.is_loopback
                                           or address.is_multicast or address.is_link_local
                                           or address.is_reserved))


@dataclass(frozen=True)
class ProductionSettings:
    origin_host: str
    public_origin: str
    user_pool_id: str
    client_id: str
    group: str
    connection_ttl_seconds: int = 3600

    def __post_init__(self):
        if not _is_public_host(self.origin_host):
            raise ValueError("DATA_LENS_ORIGIN_HOST requiere un nombre DNS o una IPv4 sin puerto.")
        if (not self.public_origin.startswith("https://") or len(self.public_origin) > 261
                or not _is_public_host(self.public_origin[8:])):
            raise ValueError("DATA_LENS_PUBLIC_ORIGIN requiere un origen HTTPS sin ruta ni puerto.")
        if not _POOL_ID.fullmatch(self.user_pool_id) or len(self.user_pool_id) > 55:
            raise ValueError("DATA_LENS_COGNITO_USER_POOL_ID requiere un identificador de User Pool.")
        if not _CLIENT_ID.fullmatch(self.client_id):
            raise ValueError("DATA_LENS_COGNITO_CLIENT_ID requiere un identificador de cliente.")
        if not self.group.strip() or len(self.group) > 128 or not self.group.isprintable():
            raise ValueError("DATA_LENS_COGNITO_GROUP requiere un grupo autorizado.")
        if not 1 <= self.connection_ttl_seconds <= 43200:
            raise ValueError("DATA_LENS_CONNECTION_TTL_SECONDS debe estar entre 1 y 43200.")

    @classmethod
    def from_environment(cls):
        mode = environ.get("DATA_LENS_MODE", "local")
        if mode == "local":
            return None
        if mode != "production":
            raise ValueError("DATA_LENS_MODE debe ser local o production.")
        ttl = environ.get("DATA_LENS_CONNECTION_TTL_SECONDS", "3600")
        if not re.fullmatch(r"[0-9]{1,5}", ttl):
            raise ValueError("DATA_LENS_CONNECTION_TTL_SECONDS debe ser un entero.")
        return cls(
            origin_host=environ.get("DATA_LENS_ORIGIN_HOST", "").lower(),
            public_origin=environ.get("DATA_LENS_PUBLIC_ORIGIN", "").lower(),
            user_pool_id=environ.get("DATA_LENS_COGNITO_USER_POOL_ID", ""),
            client_id=environ.get("DATA_LENS_COGNITO_CLIENT_ID", ""),
            group=environ.get("DATA_LENS_COGNITO_GROUP", ""),
            connection_ttl_seconds=int(ttl),
        )

    @property
    def issuer(self):
        region = self.user_pool_id.split("_", 1)[0]
        suffix = "amazonaws.com.cn" if region.startswith("cn-") else "amazonaws.com"
        return f"https://cognito-idp.{region}.{suffix}/{self.user_pool_id}"


class InvalidAccessToken(Exception):
    pass


class AccessForbidden(Exception):
    pass


class SigningKeysUnavailable(Exception):
    pass


class CognitoAccessTokens:
    def __init__(self, settings):
        self.settings = settings
        self._keys = {}
        self._expires = 0.0
        self._retry_at = 0.0
        self._refresh_failed = False
        self._lock = Lock()

    async def _fetch_keys(self):
        url = f"{self.settings.issuer}/.well-known/jwks.json"
        async with httpx.AsyncClient(timeout=3.0, trust_env=False) as client:
            response = await client.get(url)
            response.raise_for_status()
            return response.json()

    async def _signing_key(self, kid):
        async with self._lock:
            now = monotonic()
            if now >= self._expires:
                self._keys.clear()
            if kid in self._keys:
                return self._keys[kid]
            if now >= self._retry_at:
                self._retry_at = now + _JWKS_RETRY_SECONDS
                try:
                    document = await self._fetch_keys()
                    keys = {}
                    for entry in document["keys"]:
                        if entry["kty"] == "RSA" and entry.get("use") == "sig" and entry.get("alg") == "RS256":
                            key = jwt.PyJWK.from_dict(entry, algorithm="RS256")
                            if not key.key_id or key.key_id in keys:
                                raise ValueError("Invalid key ID")
                            keys[key.key_id] = key
                    if not keys:
                        raise ValueError("Empty JWKS")
                except (httpx.HTTPError, jwt.PyJWTError, KeyError, TypeError, ValueError, AttributeError):
                    self._refresh_failed = True
                    raise SigningKeysUnavailable from None
                self._keys = keys
                self._expires = monotonic() + _JWKS_TTL_SECONDS
                self._refresh_failed = False
            if self._refresh_failed or not self._keys:
                raise SigningKeysUnavailable
            if kid not in self._keys:
                raise InvalidAccessToken
            return self._keys[kid]

    async def subject(self, authorization):
        scheme, _, token = authorization.partition(" ")
        if scheme.lower() != "bearer" or not token or len(token) > 16384 or not token.isascii():
            raise InvalidAccessToken
        try:
            header = jwt.get_unverified_header(token)
            kid = header.get("kid")
            if header.get("alg") != "RS256" or not isinstance(kid, str) or not 0 < len(kid) <= 128:
                raise InvalidAccessToken
            key = await self._signing_key(kid)
            claims = jwt.decode(token, key, algorithms=["RS256"], issuer=self.settings.issuer,
                                options={"verify_aud": False,
                                         "require": ["iss", "exp", "sub", "token_use", "client_id"]})
        except (jwt.PyJWTError, TypeError, ValueError, OverflowError):
            raise InvalidAccessToken from None
        sub = claims["sub"]
        if (claims["token_use"] != "access" or claims["client_id"] != self.settings.client_id
                or not isinstance(sub, str) or not 0 < len(sub) <= 128 or not sub.isprintable()
                or not sub.strip() or type(claims["exp"]) is not int):
            raise InvalidAccessToken
        groups = claims.get("cognito:groups")
        if not isinstance(groups, list) or self.settings.group not in groups:
            raise AccessForbidden
        return sub
