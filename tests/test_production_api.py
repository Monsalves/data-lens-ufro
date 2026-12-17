"""Focused DEP-001 block A tests using signed fixture tokens and synthetic AWS calls."""

import asyncio
import json
import os
import time
from dataclasses import replace
from unittest import IsolatedAsyncioTestCase, TestCase
from unittest.mock import AsyncMock, patch
from uuid import uuid4

import httpx
import jwt
from cryptography.hazmat.primitives.asymmetric import rsa
from pymongo import MongoClient

import backend.main as main
from backend.api.integration_api import _configured_store, create_app, Workflow
from backend.security.integration_security import CognitoAccessTokens, ProductionSettings
from backend.storage.integration_storage import MemoryStore, MongoStore
from test_integration_api import ACCOUNT_B, KB2, REGION, SyntheticSession, TERMINAL


SETTINGS = ProductionSettings("origin.example.test", "https://app.example.test",
                              "us-east-1_Fixture", "publicclient", "data-lens-users")
PREFIX = "/api/v1"
CREDENTIALS = {"region": REGION, "access_key_id": "FIXTURE_ACCESS_ID",
               "secret_access_key": "FIXTURE_PRIVATE_KEY", "session_token": "FIXTURE_SESSION_TOKEN"}


class MongoDouble(MemoryStore, MongoStore):
    """In-memory storage implementing the MongoStore interface for HTTP tests."""


class ProductionConfigTests(TestCase):
    def test_production_requires_explicit_settings_and_mongo(self):
        with patch.dict(os.environ, {}, clear=True):
            self.assertIsNone(ProductionSettings.from_environment())
            self.assertIsInstance(_configured_store(), MemoryStore)
            with self.assertRaisesRegex(ValueError, "DATA_LENS_MONGO_URI"):
                _configured_store(SETTINGS)
        with patch.dict(os.environ, {"DATA_LENS_MODE": "production"}, clear=True):
            with self.assertRaisesRegex(ValueError, "DATA_LENS_ORIGIN_HOST"):
                ProductionSettings.from_environment()
        with patch.dict(os.environ, {"DATA_LENS_MODE": "unknown"}, clear=True):
            with self.assertRaisesRegex(ValueError, "DATA_LENS_MODE"):
                ProductionSettings.from_environment()
        with self.assertRaisesRegex(ValueError, "requiere MongoDB"):
            create_app(store=MemoryStore(), production=SETTINGS)

    def test_ipv4_host_and_origin_are_accepted_in_canonical_form_only(self):
        pool = ("us-east-1_Fixture", "publicclient", "data-lens-users")
        accepted = ProductionSettings("203.0.113.10", "https://203.0.113.10", *pool)
        self.assertEqual((accepted.origin_host, accepted.public_origin), ("203.0.113.10", "https://203.0.113.10"))
        env = {"DATA_LENS_MODE": "production", "DATA_LENS_ORIGIN_HOST": "203.0.113.10",
               "DATA_LENS_PUBLIC_ORIGIN": "https://203.0.113.10", "DATA_LENS_COGNITO_USER_POOL_ID": pool[0],
               "DATA_LENS_COGNITO_CLIENT_ID": pool[1], "DATA_LENS_COGNITO_GROUP": pool[2]}
        with patch.dict(os.environ, env, clear=True):
            self.assertEqual(ProductionSettings.from_environment().origin_host, "203.0.113.10")
        for host in ("203.0.113.10:443", "203.0.113.010", "203.0.113", "203.0.113.256", "0.0.0.0",
                     "127.0.0.1", "169.254.169.254", "224.0.0.1", "255.255.255.255", "2001:db8::1",
                     "[2001:db8::1]", "203.0.113.10.", "1234567890", "203.0.113.10/32"):
            with self.subTest(host=host):
                with self.assertRaisesRegex(ValueError, "DATA_LENS_ORIGIN_HOST"):
                    ProductionSettings(host, "https://203.0.113.10", *pool)
                with self.assertRaisesRegex(ValueError, "DATA_LENS_PUBLIC_ORIGIN"):
                    ProductionSettings("203.0.113.10", "https://" + host, *pool)
        for origin in ("http://203.0.113.10", "https://203.0.113.10/", "https://203.0.113.10:8443"):
            with self.subTest(origin=origin):
                with self.assertRaisesRegex(ValueError, "DATA_LENS_PUBLIC_ORIGIN"):
                    ProductionSettings("203.0.113.10", origin, *pool)


class ProductionIpv4ApiTests(IsolatedAsyncioTestCase):
    """The single-host deployment is addressed by its public IPv4 instead of a DNS name."""

    IP_SETTINGS = ProductionSettings("203.0.113.10", "https://203.0.113.10",
                                     "us-east-1_Fixture", "publicclient", "data-lens-users")

    async def asyncSetUp(self):
        key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        jwk = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(key.public_key())),
               "kid": "fixture", "use": "sig", "alg": "RS256"}
        jwks_patch = patch.object(CognitoAccessTokens, "_fetch_keys", AsyncMock(return_value={"keys": [jwk]}))
        jwks_patch.start()
        self.addCleanup(jwks_patch.stop)
        claims = {"iss": self.IP_SETTINGS.issuer, "exp": int(time.time()) + 120, "sub": "alice",
                  "token_use": "access", "client_id": self.IP_SETTINGS.client_id,
                  "cognito:groups": [self.IP_SETTINGS.group]}
        self.headers = {"Authorization": "Bearer " + jwt.encode(claims, key, algorithm="RS256",
                                                                 headers={"kid": "fixture"})}
        app = create_app(store=MongoDouble(), production=self.IP_SETTINGS)
        self.client = httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12000)),
                                        base_url="http://203.0.113.10")
        self.addAsyncCleanup(self.client.aclose)

    async def test_matching_ipv4_host_and_origin_reach_the_api(self):
        response = await self.client.get(PREFIX + "/scans",
                                         headers=self.headers | {"Origin": "https://203.0.113.10"})
        self.assertEqual((response.status_code, response.json()), (200, []))
        response = await self.client.get(PREFIX + "/scans", headers=self.headers)
        self.assertEqual(response.status_code, 200)

    async def test_other_hosts_and_origins_are_rejected_before_authentication(self):
        path = PREFIX + "/scans"
        for invalid in ({"Host": "203.0.113.11"}, {"Host": "203.0.113.10:443"}, {"Host": "origin.example.test"},
                        {"Origin": "https://203.0.113.11"}, {"Origin": "http://203.0.113.10"},
                        {"Origin": "https://203.0.113.10:8443"},
                        {"Host": "203.0.113.11", "X-Forwarded-Host": "203.0.113.10"}):
            with self.subTest(invalid=invalid):
                response = await self.client.get(path, headers=self.headers | invalid)
                self.assertEqual(response.status_code, 403)
        unauthenticated = await self.client.get(path)
        self.assertEqual(unauthenticated.status_code, 401)
        self.assertEqual(unauthenticated.json()["error"]["code"], "AuthenticationRequired")


class ProductionApiTests(IsolatedAsyncioTestCase):
    @classmethod
    def setUpClass(cls):
        cls.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        cls.other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)

    def open_client(self, app):
        return httpx.AsyncClient(transport=httpx.ASGITransport(app=app, client=("127.0.0.1", 12000)),
                                 base_url=f"http://{SETTINGS.origin_host}")

    async def asyncSetUp(self):
        self.jwk = {**json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(self.key.public_key())),
                    "kid": "fixture", "use": "sig", "alg": "RS256"}
        self.jwks = AsyncMock(return_value={"keys": [self.jwk]})
        jwks_patch = patch.object(CognitoAccessTokens, "_fetch_keys", self.jwks)
        jwks_patch.start()
        self.addCleanup(jwks_patch.stop)
        self.store = MongoDouble()
        self.app = create_app(store=self.store, production=SETTINGS, local_profiles=True, local_lab=True)
        self.client = self.open_client(self.app)
        self.addAsyncCleanup(self.client.aclose)

    def auth(self, sub="alice", *, key=None, kid="fixture", **overrides):
        claims = {"iss": SETTINGS.issuer, "exp": int(time.time()) + 120, "sub": sub,
                  "token_use": "access", "client_id": SETTINGS.client_id,
                  "cognito:groups": [SETTINGS.group], **overrides}
        return {"Authorization": "Bearer " + jwt.encode(claims, key or self.key, algorithm="RS256",
                                                         headers={"kid": kid})}

    async def request(self, method, path, *, sub="alice", status=200, body=None, client=None):
        headers = self.auth(sub) | {"Origin": SETTINGS.public_origin}
        response = await (client or self.client).request(method, PREFIX + path, headers=headers, json=body)
        self.assertEqual(response.status_code, status, f"{method} {path}: {response.text}")
        return response.json()

    async def test_jwt_claims_signature_and_authorization(self):
        path = PREFIX + "/scans"
        for headers in ({}, self.auth(key=self.other_key), self.auth(exp=int(time.time()) - 1),
                        self.auth(iss="https://issuer.example.test"), self.auth(client_id="other"),
                        self.auth(token_use="id", aud=SETTINGS.client_id), self.auth(""),
                        self.auth(kid="unknown"), list(self.auth().items()) * 2):
            response = await self.client.get(path, headers=headers)
            self.assertEqual(response.status_code, 401, response.text)
            self.assertEqual(response.json()["error"]["code"], "AuthenticationRequired")
            self.assertEqual(response.headers["www-authenticate"], "Bearer")
            self.assertEqual(response.headers["cache-control"], "no-store")
        denied = await self.client.get(path, headers=self.auth(**{"cognito:groups": ["other"]}))
        self.assertEqual((denied.status_code, denied.json()["error"]["code"]), (403, "AccessDenied"))
        self.assertEqual(await self.request("GET", "/scans"), [])
        self.jwks.assert_awaited_once()

    async def test_key_rotation_and_jwks_failure(self):
        verifier = CognitoAccessTokens(SETTINGS)
        self.jwks.side_effect = [
            httpx.ConnectError("FIXTURE_PRIVATE_ERROR"), {"keys": [self.jwk]},
            {"keys": [self.jwk, {**self.jwk, **json.loads(jwt.algorithms.RSAAlgorithm.to_jwk(
                self.other_key.public_key())), "kid": "rotated"}]},
        ]
        headers = self.auth()
        for _ in range(2):
            response = await self.client.get(PREFIX + "/scans", headers=headers)
            self.assertEqual(response.status_code, 503)
            self.assertEqual(response.json()["error"]["code"], "AuthenticationUnavailable")
            self.assertNotIn("FIXTURE_PRIVATE_ERROR", response.text)
        self.jwks.assert_awaited_once()
        self.assertEqual(await verifier.subject(headers["Authorization"]), "alice")
        self.assertEqual(await verifier.subject(headers["Authorization"]), "alice")
        with patch('backend.security.integration_security.monotonic', return_value=time.monotonic() + 31):
            self.assertEqual(await verifier.subject(self.auth(key=self.other_key, kid="rotated")["Authorization"]),
                             "alice")
        self.assertEqual(self.jwks.await_count, 3)

    async def test_origin_headers_payload_policy_and_disabled_routes(self):
        headers = self.auth()
        path = PREFIX + "/scans"
        for invalid in ({"Host": "app.example.test"}, {"Origin": "https://other.example.test"},
                        {"Host": "other.example.test", "X-Forwarded-Host": SETTINGS.origin_host}):
            response = await self.client.get(path, headers=headers | invalid)
            self.assertEqual(response.status_code, 403)
        for route in ("/", "/openapi.json", "/assets/app.js"):
            self.assertEqual((await self.client.get(route, headers=headers)).status_code, 404)
        response = await self.client.post(PREFIX + "/connections/temporary", data=CREDENTIALS, headers=headers)
        self.assertEqual(response.status_code, 415)
        self.assertEqual(response.headers["x-content-type-options"], "nosniff")
        self.assertEqual(response.headers["cache-control"], "no-store")
        for route, size, status in (("/scans/import", 256 * 1024 + 1, 413),
                                    ("/scans/sanitize", 256 * 1024 + 1, 422),
                                    ("/scans/sanitize", 16 * 1024 * 1024 + 1, 413)):
            response = await self.client.post(PREFIX + route, content=b" " * size,
                                              headers=headers | {"Content-Type": "application/json"})
            self.assertEqual(response.status_code, status)
        for route in ("/lab/status", "/lab/catalog", "/connections/profiles"):
            await self.request("GET", route, status=403)
        await self.request("POST", "/connections", status=403, body={"profile": "fixture", "region": REGION})
        await self.request("POST", "/inference/connections", status=403,
                           body={"credential_source": "default_chain", "region": REGION})
        await self.request("DELETE", "/inference/connections/fixture", status=403, body={})
        for suffix in ("recommendations", "recommendation-runs"):
            await self.request("POST", f"/accounts/{ACCOUNT_B}/scans/fixture/{suffix}", status=503,
                               body={"confirm": True})

    async def diagnose(self, client=None):
        session = SyntheticSession(ACCOUNT_B)
        with patch.object(main, "temporary_session", return_value=session):
            connection = await self.request("POST", "/connections/temporary", body=CREDENTIALS, client=client,
                                            status=201)
            path = f"/connections/{connection['id']}"
            discovery = await self.request("POST", f"{path}/discoveries", body={}, client=client, status=201)
            discovery_path = f"{path}/discoveries/{discovery['id']}"
            selection = {"revision": discovery["revision"], "knowledge_base_ids": [KB2], "link_ids": []}
            topology = await self.request("POST", f"{discovery_path}/topologies", body=selection,
                                          client=client, status=201)
            run_request = {"topology_id": topology["id"], "name": "Caso sintético"}
            review = {"revision": discovery["revision"], "decisions": [
                {"action": "confirm", "link_id": "fixture-link", "reason": "Evidencia sintética"},
            ]}
            awscalls = len(session.calls)
            for route, payload in ((f"{path}/discoveries", {}), (f"{discovery_path}/topologies", selection),
                                   (f"{discovery_path}/review", review),
                                   (f"{path}/runs", run_request)):
                await self.request("POST", route, sub="bob", body=payload, client=client, status=404)
            self.assertEqual(len(session.calls), awscalls)
            result = await self.request("POST", f"{path}/runs", body=run_request, client=client, status=202)
            poll = f"{path}/runs/{result['id']}"
            await self.request("GET", poll, sub="bob", client=client, status=404)
            for _ in range(150):
                result = await self.request("GET", poll, client=client)
                if result["state"] in TERMINAL:
                    break
                await asyncio.sleep(.02)
            self.assertIn(result["state"], {"completed", "partial"}, result)
        return connection, result["scan_id"]

    async def test_connection_isolation_and_shared_reports(self):
        async with self.app.router.lifespan_context(self.app):
            connection, scan_id = await self.diagnose()
            self.assertEqual(await self.request("GET", "/connections"), [connection])
            self.assertEqual(await self.request("GET", "/connections", sub="bob"), [])
            self.assertEqual(self.store.list_connections(), [])
            path = f"/accounts/{ACCOUNT_B}/scans/{scan_id}"
            report = await self.request("GET", path, sub="bob")
            self.assertEqual(len(report["report"]["measurements"]), 18)
            for secret in (CREDENTIALS[key] for key in ("access_key_id", "secret_access_key", "session_token")):
                self.assertNotIn(secret, json.dumps([connection, report]))

    async def test_expiry_purges_credentials_in_the_background(self):
        app = create_app(store=self.store, production=replace(SETTINGS, connection_ttl_seconds=1))
        purge = Workflow.purge_expired_connections
        purged = asyncio.Event()
        loop = asyncio.get_running_loop()

        def observe_purge(workflow):
            purge(workflow)
            if any(entry.view.state == "expired" and entry.source is None for entry in workflow.connections.values()):
                loop.call_soon_threadsafe(purged.set)

        with patch.object(Workflow, "purge_expired_connections", observe_purge):
            async with app.router.lifespan_context(app), self.open_client(app) as client:
                with patch.object(main, "temporary_session", return_value=SyntheticSession(ACCOUNT_B)) as factory:
                    con = await self.request("POST", "/connections/temporary", body=CREDENTIALS, client=client,
                                             status=201)
                    await asyncio.wait_for(purged.wait(), 4)
                    error = await self.request("POST", f"/connections/{con['id']}/discoveries", body={},
                                               client=client, status=401)
                    self.assertEqual(error["error"]["code"], "AwsCredentialsUnavailable")
                    self.assertEqual((await self.request("GET", "/connections", client=client))[0]["state"], "expired")
                    factory.assert_called_once()

    async def test_mongo_startup_failure_is_sanitized(self):
        app = create_app(store=MongoStore("FIXTURE_INVALID_PRIVATE_URI", "deployment"), production=SETTINGS)
        with self.assertRaisesRegex(Exception, "No se pudo acceder al almacenamiento local") as caught:
            async with app.router.lifespan_context(app):
                self.fail("La API inició con almacenamiento inválido")
        self.assertNotIn("FIXTURE_INVALID_PRIVATE_URI", str(caught.exception))

    async def test_mongo_report_survives_api_restart(self):
        uri = os.getenv("DATA_LENS_BLOCK_A_TEST_MONGO_URI")
        if not uri:
            self.skipTest("Requiere la URI de MongoDB desechable del bloque A")
        db = f"deployment_test_{uuid4().hex}"
        try:
            app = create_app(store=MongoStore(uri, db), production=SETTINGS)
            async with app.router.lifespan_context(app), self.open_client(app) as client:
                _, scan_id = await self.diagnose(client)
            restarted = create_app(store=MongoStore(uri, db), production=SETTINGS)
            async with restarted.router.lifespan_context(restarted), self.open_client(restarted) as client:
                self.assertEqual(await self.request("GET", "/connections", client=client), [])
                report = await self.request("GET", f"/accounts/{ACCOUNT_B}/scans/{scan_id}", sub="bob", client=client)
                self.assertEqual(report["report"]["scan_id"], scan_id)
        finally:
            with MongoClient(uri, serverSelectionTimeoutMS=3000) as client:
                client.drop_database(db)
