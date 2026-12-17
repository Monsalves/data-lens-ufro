"""I2 HTTP and engine contract, using only synthetic AWS SDK responses."""

import asyncio
import os
from pathlib import Path
import subprocess
import sys
from threading import Event
from unittest import IsolatedAsyncioTestCase
from unittest.mock import patch

from botocore.exceptions import ClientError, EndpointConnectionError, ProfileNotFound
from httpx import ASGITransport, AsyncClient

import backend.main as main
from backend.assessment.e6_html import validate
from backend.api.integration_api import create_app
from backend.api.integration_schemas import E6Report
from backend.storage.integration_storage import MemoryStore
from test_assessment import ACCOUNT, KB1, REGION, SOURCE
from test_e6_evidence import EvidenceSession
from test_topology import KB2


ACCOUNT_B = '210987654321'
AGENT = 'AGENT00001'
ALIAS = 'ALIAS00001'
RUNTIME = 'runtime-0000000001'
PREFIX = '/api/v1'
ORIGIN = 'http://127.0.0.1:8830'
TERMINAL = {'completed', 'partial', 'failed'}


class SyntheticSession(EvidenceSession):
    """Add E0–E5 responses to the existing SDK-validated E6 fixture."""

    def __init__(self, account=ACCOUNT):
        super().__init__(bedrock_listing_denied=True)
        self.account = account
        self.expired = False
        self.knowledge_base_listing = 'normal'
        self.partial_source_listing = False
        self.deny_bucket_location = False
        self.evaluation_started = Event()
        self.evaluation_release = Event()
        self.evaluation_release.set()

    def get_available_partitions(self):
        return ['aws']

    def get_available_regions(self, service, partition_name):
        return [REGION]

    def base_arn(self, base):
        return f'arn:aws:bedrock:{REGION}:{self.account}:knowledge-base/{base}'

    def answer(self, service, operation, params):
        denied = (
            self.deny_bucket_location and service == 's3' and operation in {'get_bucket_location', 'head_bucket'}
            or self.knowledge_base_listing == 'denied' and operation == 'list_knowledge_bases'
            or self.partial_source_listing and operation == 'list_data_sources' and params.get('nextToken')
        )
        if denied:
            self.calls.append((service, operation, params))
            raise ClientError({'Error': {'Code': 'AccessDeniedException', 'Message': 'DO_NOT_EXPORT_AWS_ERROR'},
                               'ResponseMetadata': {'HTTPStatusCode': 403}}, operation)
        if operation == 'get_caller_identity':
            self.calls.append((service, operation, params))
            if self.expired:
                raise ClientError({'Error': {'Code': 'ExpiredToken', 'Message': 'DO_NOT_EXPORT_STS_ERROR'}}, operation)
            return {'Account': self.account, 'Arn': f'arn:aws:iam::{self.account}:user/fixture',
                    'ResponseMetadata': {'HTTPStatusCode': 200}}
        if operation == 'get_knowledge_base':
            self.evaluation_started.set()
            if not self.evaluation_release.wait(timeout=8):
                raise AssertionError('La prueba no liberó la consulta sintética')
            if params['knowledgeBaseId'] == KB1 and self.account == ACCOUNT:
                return super().answer(service, operation, params)
            self.calls.append((service, operation, params))
            return {'knowledgeBase': {'knowledgeBaseId': KB2, 'knowledgeBaseArn': self.base_arn(KB2),
                    'name': 'KB independiente (sintética)', 'status': 'ACTIVE',
                    'knowledgeBaseConfiguration': {'type': 'MANAGED'}}}
        stub = self.discovery_answer(operation, params)
        if stub is not None:
            self.calls.append((service, operation, params))
            return stub
        return super().answer(service, operation, params)

    def discovery_answer(self, operation, params):
        if operation == 'list_agents':
            return {'agentSummaries': [{'agentId': AGENT, 'agentName': 'Agente RAG sintético'}] if self.account == ACCOUNT else []}
        if operation in {'list_agent_aliases', 'get_agent_alias'}:
            alias = {'agentId': AGENT, 'agentAliasId': ALIAS, 'agentAliasName': 'productivo',
                     'agentAliasStatus': 'PREPARED', 'routingConfiguration': [{'agentVersion': '1'}]}
            return {'agentAliasSummaries': [alias]} if operation == 'list_agent_aliases' else {'agentAlias': alias}
        if operation == 'list_agent_versions':
            return {'agentVersionSummaries': [{'agentVersion': '1', 'agentStatus': 'PREPARED'}]}
        if operation == 'list_agent_knowledge_bases':
            return {'agentKnowledgeBaseSummaries': [{'knowledgeBaseId': KB1, 'knowledgeBaseState': 'ENABLED'}]}
        if operation == 'list_harnesses':
            return {}
        runtime_arn = f'arn:aws:bedrock-agentcore:{REGION}:{self.account}:runtime/{RUNTIME}'
        if operation == 'list_agent_runtimes':
            runtime = {'agentRuntimeArn': runtime_arn, 'agentRuntimeId': RUNTIME, 'agentRuntimeName': 'Runtime sugerido'}
            return {'agentRuntimes': [runtime] if self.account == ACCOUNT else []}
        if operation == 'list_agent_runtime_versions':
            return {'agentRuntimes': [{'agentRuntimeVersion': '2'}]}
        if operation == 'list_agent_runtime_endpoints':
            return {'runtimeEndpoints': [{'name': 'DEFAULT', 'liveVersion': '2'}]}
        if operation == 'get_agent_runtime_endpoint':
            return {'name': 'DEFAULT', 'agentRuntimeArn': runtime_arn, 'liveVersion': '2', 'status': 'READY'}
        role_doc = {
            'RoleName': 'RuntimeSuggestedRole',
            'Arn': f'arn:aws:iam::{self.account}:role/RuntimeSuggestedRole',
            'AssumeRolePolicyDocument': {
                'Version': '2012-10-17',
                'Statement': [{
                    'Effect': 'Allow',
                    'Principal': {'Service': 'bedrock-agentcore.amazonaws.com'},
                    'Action': 'sts:AssumeRole',
                    'Condition': {'ArnEquals': {'aws:SourceArn': runtime_arn}},
                }],
            },
        }
        if operation == 'list_roles':
            return {'Roles': [role_doc] if self.account == ACCOUNT else []}
        if operation == 'get_role' and params.get('RoleName') == 'RuntimeSuggestedRole':
            return {'Role': role_doc}
        if operation == 'list_role_policies' and params.get('RoleName') == 'RuntimeSuggestedRole':
            return {'PolicyNames': ['RetrieveKb1']}
        if operation == 'list_attached_role_policies' and params.get('RoleName') == 'RuntimeSuggestedRole':
            return {'AttachedPolicies': []}
        if operation == 'get_role_policy' and params.get('RoleName') == 'RuntimeSuggestedRole':
            return {'RoleName': 'RuntimeSuggestedRole', 'PolicyName': 'RetrieveKb1', 'PolicyDocument': {
                'Version': '2012-10-17',
                'Statement': [{
                    'Effect': 'Allow',
                    'Action': 'bedrock:Retrieve',
                    'Resource': self.base_arn(KB1),
                }],
            }}
        if operation == 'list_knowledge_bases':
            if self.knowledge_base_listing == 'empty':
                return {'knowledgeBaseSummaries': []}
            bases = [{'knowledgeBaseId': KB2, 'name': 'KB independiente (sintética)', 'status': 'ACTIVE'}]
            if self.account == ACCOUNT:
                bases.insert(0, {'knowledgeBaseId': KB1, 'name': 'KB de documentación (sintética)', 'status': 'ACTIVE'})
            return {'knowledgeBaseSummaries': bases}
        if operation == 'list_data_sources':
            sources = [{'knowledgeBaseId': KB1, 'dataSourceId': SOURCE, 'name': 'Fuente sintética',
                        'status': 'AVAILABLE'}] if params['knowledgeBaseId'] == KB1 else []
            listing = {'dataSourceSummaries': sources}
            if self.partial_source_listing:
                listing['nextToken'] = 'SYNTHETIC_NEXT_PAGE'
            return listing
        return None


def synthetic_profiles():
    return {'qa-principal': SyntheticSession(), 'qa-secundaria': SyntheticSession(ACCOUNT_B)}


def synthetic_factory(profiles):
    def create(settings):
        if settings.credential_source != 'profile' or settings.region != REGION or settings.profile not in profiles:
            raise AssertionError('El ensayo solo admite perfiles y región sintéticos')
        return profiles[settings.profile]
    return create


class IntegrationApiTests(IsolatedAsyncioTestCase):
    async def asyncSetUp(self):
        self.profiles = synthetic_profiles()
        self.addCleanup(self.profiles['qa-principal'].evaluation_release.set)
        mocks = patch.object(main, 'create_session', side_effect=synthetic_factory(self.profiles))
        self.session_factory = mocks.start()
        self.addCleanup(mocks.stop)
        app = create_app(local_profiles=True)
        self.lifespan = app.router.lifespan_context(app)
        await self.lifespan.__aenter__()
        self.addAsyncCleanup(self.lifespan.__aexit__, None, None, None)
        self.client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=ORIGIN)
        self.addAsyncCleanup(self.client.aclose)

    async def post(self, path, body, code=None):
        result = await self.client.post(PREFIX + path, json=body, headers={'Origin': ORIGIN})
        if code is None:
            self.assertTrue(result.is_success, result.text)
        else:
            self.assertEqual(result.status_code, code, result.text)
        return result.json()

    async def get(self, path, code=200):
        result = await self.client.get(PREFIX + path)
        self.assertEqual(result.status_code, code, result.text)
        return result.json()

    async def connect(self, profile='qa-principal'):
        return await self.post('/connections', {'profile': profile, 'alias': profile, 'region': REGION})

    async def discover(self, cid):
        return await self.post(f'/connections/{cid}/discoveries', {})

    async def resolve(self, cid, discovery, bases, links=()):
        return await self.post(f"/connections/{cid}/discoveries/{discovery['id']}/topologies", {
            'revision': discovery['revision'], 'knowledge_base_ids': list(bases), 'link_ids': list(links),
        })

    async def finish(self, cid, rid):
        for _ in range(160):
            run = await self.get(f'/connections/{cid}/runs/{rid}')
            if run['state'] in TERMINAL:
                return run
            await asyncio.sleep(.025)
        self.fail('La evaluación sintética quedó sin estado terminal')

    async def test_profiles_list_and_select_explicit_default(self):
        self.profiles["default"] = self.profiles["qa-principal"]
        with patch('backend.infrastructure.integration_aws.Operations.local_profiles',
                   return_value=["default", "qa-principal", "qa-secundaria"]):
            self.assertEqual(await self.get("/connections/profiles"), ["default", "qa-principal", "qa-secundaria"])
        self.session_factory.assert_not_called()
        connection = await self.connect("default")
        self.assertEqual(connection["account_id"], ACCOUNT)
        self.assertEqual(connection["state"], "verified")
        self.assertEqual(self.session_factory.call_args.args[0].profile, "default")

    async def test_profiles_require_enabled_app_and_loopback_peer(self):
        body = {"profile": "qa-principal", "region": REGION}
        with patch('backend.infrastructure.integration_aws.Operations.local_profiles') as detect:
            for enabled, peer in ((False, "127.0.0.1"), (True, "192.0.2.99")):
                app = create_app(local_profiles=enabled)
                async with AsyncClient(transport=ASGITransport(app=app, client=(peer, 1234)),
                                       base_url=ORIGIN) as client:
                    for response in (
                        await client.get(PREFIX + "/connections/profiles"),
                        await client.post(PREFIX + "/connections", json=body),
                    ):
                        self.assertEqual(response.status_code, 403)
                        self.assertEqual(response.json()["error"]["code"], "LocalProfilesDisabled")
            detect.assert_not_called()
        self.session_factory.assert_not_called()

    def test_corpus_generation_routes_are_not_registered(self):
        app = create_app(local_profiles=False, local_lab=True)
        paths = set(app.openapi()["paths"])
        self.assertIn("/api/v1/lab/catalog", paths)
        self.assertNotIn("/api/v1/lab/dry-run", paths)
        self.assertNotIn("/api/v1/lab/invoke", paths)

    async def test_profile_errors_never_fall_back(self):
        cases = (
            (ProfileNotFound(profile="missing"), 422, "AwsProfileNotFound"),
            (EndpointConnectionError(endpoint_url="https://private.example"), 503, "AwsUnavailable"),
        )
        for failure, status, code in cases:
            self.session_factory.reset_mock(side_effect=True)
            self.session_factory.side_effect = failure
            result = await self.post("/connections", {"profile": "missing", "region": REGION}, status)
            self.assertEqual(result["error"]["code"], code)
            self.assertEqual(self.session_factory.call_count, 1)
            self.assertEqual(self.session_factory.call_args.args[0].profile, "missing")
            self.assertNotIn("private.example", str(result))

    async def test_mixed_run_tracks_real_stages_and_preserves_e6_and_history(self):
        with patch('backend.infrastructure.integration_aws.Operations.local_profiles', return_value=["qa-principal"]):
            profile, = await self.get("/connections/profiles")
        connection = await self.connect(profile)
        cid = connection['id']
        self.assertEqual(connection['account_id'], ACCOUNT)
        discovery = await self.discover(cid)
        self.assertEqual({base['id'] for base in discovery['knowledge_bases']}, {KB1, KB2})
        by_status = {link['discovery_status']: link for link in discovery['links']}
        link = by_status['VERIFIED_CONFIG']
        suggested = by_status['SUGGESTED']
        self.assertFalse(link['eligibility_for_scan'])
        review_url = f"/connections/{cid}/discoveries/{discovery['id']}/review"
        request = {'revision': discovery['revision'], 'decisions': [
            {'action': 'confirm', 'reason': 'Evidencia de prueba', 'link_id': link['id']},
            {'action': 'reject', 'reason': 'No es el caso de uso seleccionado', 'link_id': suggested['id']},
        ]}
        reviewed = await self.post(review_url, request)
        reviewed_by_id = {item['id']: item for item in reviewed['links']}
        self.assertTrue(reviewed_by_id[link['id']]['eligibility_for_scan'])
        self.assertEqual(reviewed_by_id[suggested['id']]['user_confirmation']['status'], 'REJECTED')
        await self.post(review_url, request, 409)
        topology = await self.resolve(cid, reviewed, [KB2], [link['id']])
        self.assertEqual({item['knowledge_base_id'] for item in topology['items']}, {KB1, KB2})

        session = self.profiles['qa-principal']
        session.evaluation_started.clear()
        session.evaluation_release.clear()
        try:
            launched = await self.post(f'/connections/{cid}/runs', {'topology_id': topology['id'], 'name': 'Caso mixto'})
            entered = await asyncio.to_thread(session.evaluation_started.wait, 3)
            self.assertTrue(entered)
            progress = await self.get(f"/connections/{cid}/runs/{launched['id']}")
            self.assertEqual((progress['state'], progress['stage']), ('running', 'evaluation'))
            self.assertNotIn('percent', progress)
        finally:
            session.evaluation_release.set()
        run = await self.finish(cid, launched['id'])
        self.assertIn(run['state'], {'completed', 'partial'}, run)
        scans_path = f'/accounts/{ACCOUNT}/scans'
        summary, = await self.get(scans_path)
        self.assertEqual(summary['id'], run['scan_id'])
        saved = await self.get(f"{scans_path}/{summary['id']}")
        report = saved['report']
        validate(report)
        self.assertEqual(len(report['measurements']), 18)
        resources = {asset['resource_id']: asset for asset in report['resources']}
        self.assertEqual({resources[case]['type'] for case in report['scope']['selected_cases']}, {'agent_alias', 'knowledge_base'})
        self.assertEqual(sum(asset['type'] == 'knowledge_base' for asset in resources.values()), 2)
        self.assertTrue(any(row['outcome'] == 'access_denied' for row in report['evidence']))
        self.assertTrue(any(r['certainty'] == 'verified' and r['relation_type'] == 'references_knowledge_base' for r in report['relationships']))
        self.assertEqual(report['enrichments'], [])
        self.assertNotIn('DO_NOT_EXPORT', str(saved))

        other = await self.connect('qa-secundaria')
        self.assertEqual(await self.get(f'/accounts/{ACCOUNT_B}/scans'), [])
        await self.get(f"/accounts/{ACCOUNT_B}/scans/{summary['id']}", 404)
        await self.get(f"/connections/{other['id']}/runs/{launched['id']}", 404)
        self.session_factory.reset_mock()
        original_path = f"{scans_path}/{summary['id']}"
        sanitized = await self.get(original_path + "/sanitized")
        E6Report.model_validate(sanitized)
        validate(sanitized)
        self.assertEqual(len(sanitized["measurements"]), 18)
        self.assertNotEqual(sanitized["scope"]["account_ref"], ACCOUNT)
        self.assertEqual((sanitized["schema_version"], sanitized["catalog_version"]),
                         (report["schema_version"], report["catalog_version"]))
        self.assertEqual(await self.post("/scans/sanitize", report), sanitized)
        invalid = {**report, "relationships": [*report["relationships"], report["relationships"][0]]}
        blocked = await self.post("/scans/sanitize", invalid, 422)
        self.assertEqual(blocked["error"]["code"], "InvalidScanExport")
        self.assertNotIn(ACCOUNT, str(blocked))
        self.assertEqual(await self.get(original_path), saved)
        self.assertFalse((await self.get(original_path + "/recommendations"))["enabled"])
        unavailable = await self.post(
            f"/accounts/{ACCOUNT}/scans/{summary['id']}/recommendations",
            {"connection_id": cid, "confirm": True},
            503,
        )
        self.assertEqual(unavailable["error"]["code"], "RecommendationsUnavailable")
        await self.get(f"/accounts/{ACCOUNT_B}/scans/{summary['id']}/sanitized", 404)
        self.session_factory.assert_not_called()

    def test_fresh_process_diagnostic_does_not_load_legacy_recommender(self):
        script = """
import sys
import unittest
sys.path.insert(0, 'tests')
suite = unittest.defaultTestLoader.loadTestsFromName(
    'test_integration_api.IntegrationApiTests.test_mixed_run_tracks_real_stages_and_preserves_e6_and_history'
)
result = unittest.TextTestRunner(verbosity=0).run(suite)
if not result.wasSuccessful():
    raise SystemExit(1)
legacy = (
    'recommendations.engine',
    'recommendations.retriever',
    'recommendations.retriever_v2',
    'recommendations.prompt_builder',
    'recommendations.condition_evaluator',
    'recommendations.validator',
    'recommendations.analysis_export',
)
loaded = [name for name in legacy if name in sys.modules]
if loaded:
    raise AssertionError('El diagnóstico cargó módulos legados: ' + ', '.join(loaded))
"""
        env = {
            "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
            "LANG": "C.UTF-8",
            "AWS_CONFIG_FILE": "/dev/null",
            "AWS_SHARED_CREDENTIALS_FILE": "/dev/null",
            "AWS_EC2_METADATA_DISABLED": "true",
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        result = subprocess.run(
            [sys.executable, "-c", script],
            cwd=Path(__file__).resolve().parents[1],
            env=env,
            capture_output=True,
            text=True,
            timeout=60,
        )
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)

    async def test_expired_credentials_fail_without_creating_a_snapshot(self):
        connection = await self.connect('qa-secundaria')
        cid = connection['id']
        topology = await self.resolve(cid, await self.discover(cid), [KB2])
        self.profiles['qa-secundaria'].expired = True
        launched = await self.post(f'/connections/{cid}/runs', {'topology_id': topology['id'], 'name': 'Expirado'})
        run = await self.finish(cid, launched['id'])
        self.assertEqual(run['state'], 'failed')
        self.assertIsNone(run.get('scan_id'))
        self.assertIn('expiró', run['error']['message'])
        self.assertNotIn('DO_NOT_EXPORT_STS_ERROR', str(run))
        self.assertEqual(await self.get(f'/accounts/{ACCOUNT_B}/scans'), [])
        connection, = await self.get('/connections')
        self.assertEqual(connection['state'], 'expired')

    async def test_temporary_connection_runs_e6_and_discards_expired_credentials(self):
        secrets = {'access_key_id': 'SYNTHETIC_ACCESS_ID',
                   'secret_access_key': 'SYNTHETIC_PRIVATE_KEY', 'session_token': 'SYNTHETIC_SESSION_TOKEN'}
        request = {**secrets, 'region': REGION}
        session = self.profiles['qa-secundaria']
        with patch.object(main, 'temporary_session', return_value=session) as provider:
            incomplete = await self.post('/connections/temporary', {**request, 'session_token': ''}, 422)
            provider.assert_not_called()
            connection = await self.post('/connections/temporary', request, 201)
            provider.assert_called_once_with(REGION, *secrets.values())
            cid = connection['id']
            topology = await self.resolve(cid, await self.discover(cid), [KB2])
            run = await self.post(f'/connections/{cid}/runs', {'topology_id': topology['id'], 'name': 'Sesión temporal'})
            finished = await self.finish(cid, run['id'])
            self.assertIn(finished['state'], {'completed', 'partial'})
            snapshot = await self.get(f"/accounts/{ACCOUNT_B}/scans/{finished['scan_id']}")
            validate(snapshot['report'])
            for secret in secrets.values():
                self.assertNotIn(secret, str((incomplete, connection, finished, snapshot)))

            session.expired = True
            error = await self.post(f'/connections/{cid}/discoveries', {}, 401)
            self.assertEqual(error['error']['code'], 'AwsCredentialsUnavailable')
            provider.reset_mock()
            await self.post(f'/connections/{cid}/discoveries', {}, 401)
            provider.assert_not_called()
            self.session_factory.assert_not_called()

    async def test_opt_in_inference_failure_keeps_completed_e6_and_archives_failed_recommendation(self):
        model_id = "anthropic.claude-sonnet-fixture-v1"
        entered, release = Event(), Event()
        store = MemoryStore()
        seen = []

        def recommendation_runner(report, config, *, evaluated_account, provenance, guidance_enabled=False, **kwargs):
            seen.append((report, config, evaluated_account, provenance, guidance_enabled, kwargs))
            seen.append(store.get_scan(report["scope"]["account_ref"], report["scan_id"]))
            entered.set()
            if not release.wait(timeout=8):
                raise AssertionError("La prueba no liberó la inferencia sintética")
            raise RuntimeError("SYNTHETIC_MCP_FAILURE")

        app = create_app(local_profiles=True, store=store, recommendation_runner=recommendation_runner,
            inference_verifier=lambda **_kwargs: {"account_id": ACCOUNT_B,
                "arn": f"arn:aws:iam::{ACCOUNT_B}:role/InferenceFixture"})
        lifespan = app.router.lifespan_context(app)
        await lifespan.__aenter__()
        self.addAsyncCleanup(lifespan.__aexit__, None, None, None)
        client = AsyncClient(transport=ASGITransport(app=app, raise_app_exceptions=False), base_url=ORIGIN)
        self.addAsyncCleanup(client.aclose)
        previous_client, self.client = self.client, client

        inference = await self.post("/inference/connections", {"credential_source": "profile",
            "profile": "qa-inferencia", "region": REGION}, 201)
        connection = await self.connect("qa-principal")
        discovery = await self.discover(connection["id"])
        topology = await self.resolve(connection["id"], discovery, [KB1])
        try:
            launch = await self.post(f"/connections/{connection['id']}/runs", {
                "topology_id": topology["id"], "name": "E6 con inferencia optativa",
                "recommendation": {"inference_connection_id": inference["id"], "model_id": model_id,
                    "confirm": True, "guidance_enabled": False},
            })
            self.assertTrue(await asyncio.to_thread(entered.wait, 4))
            progress = await self.get(f"/connections/{connection['id']}/runs/{launch['id']}")
            self.assertEqual((progress["state"], progress["stage"]), ("running", "recommendations"))
            self.assertIsNotNone(progress["scan_id"])
            snapshot = await self.get(f"/accounts/{ACCOUNT}/scans/{progress['scan_id']}")
            validate(snapshot["report"])
            self.assertEqual(seen[1], store.get_scan(ACCOUNT, progress["scan_id"]))
        finally:
            release.set()
        run = await self.finish(connection["id"], launch["id"])
        self.assertIn(run["state"], {"completed", "partial"}, run)
        self.assertEqual(run["stage"], "completed")
        self.assertIsNotNone(run["recommendation_run_id"])
        self.assertEqual(run["recommendation_error"]["code"], "RecommendationExecutionFailed")
        report, config, account, provenance, guidance, kwargs = seen[0]
        self.assertEqual(report["scan_id"], run["scan_id"])
        self.assertEqual((config.model_id, account, guidance), (model_id, ACCOUNT, False))
        self.assertEqual(provenance.provenance_source, "stored_scan")
        self.assertEqual(kwargs["expected_inference_principal"], inference["identity_arn"])
        failed = await self.get(f"/accounts/{ACCOUNT}/scans/{run['scan_id']}/recommendations")
        self.assertEqual((failed["status"], failed["error"]["code"]),
                         ("failed", "RecommendationExecutionFailed"))
        self.assertNotIn("SYNTHETIC_MCP_FAILURE", str((run, failed, snapshot)))
        self.client = previous_client

    async def test_empty_knowledge_base_inventory_is_distinct_from_access_denied(self):
        session = self.profiles['qa-secundaria']
        session.knowledge_base_listing = 'empty'
        connection = await self.connect('qa-secundaria')
        empty = await self.discover(connection['id'])
        self.assertEqual(empty['knowledge_bases'], [])
        self.assertEqual(empty['coverage']['inventory']['knowledge_bases']['status'], 'complete')
        list_call, = [row for row in empty['evidence'] if row['operation'] == 'list_knowledge_bases']
        self.assertTrue(list_call['ok'])

        session.knowledge_base_listing = 'denied'
        denied = await self.discover(connection['id'])
        self.assertEqual(denied['knowledge_bases'], [])
        self.assertEqual(denied['coverage']['inventory']['knowledge_bases']['status'], 'unavailable')
        list_call, = [row for row in denied['evidence'] if row['operation'] == 'list_knowledge_bases']
        self.assertEqual((list_call['ok'], list_call['category']), (False, 'access'))
        self.assertNotIn('DO_NOT_EXPORT_AWS_ERROR', str(denied))

    async def test_partial_source_listing_and_unresolved_region_reach_the_snapshot(self):
        session = self.profiles['qa-principal']
        session.partial_source_listing = True
        connection = await self.connect()
        cid = connection['id']
        topology = await self.resolve(cid, await self.discover(cid), [KB1])
        item, = topology['items']
        self.assertEqual((topology['status'], item['data_sources']['status']), ('partial', 'partial'))
        source, = item['data_sources']['items']
        self.assertEqual((source['id'], source['resolution_status']), (SOURCE, 'configured'))

        session.deny_bucket_location = True
        launch = await self.post(f'/connections/{cid}/runs', {
            'topology_id': topology['id'], 'name': 'Fuente sin región verificable',
        })
        run = await self.finish(cid, launch['id'])
        self.assertEqual(run['state'], 'partial', run)
        snapshot = await self.get(f"/accounts/{ACCOUNT}/scans/{run['scan_id']}")
        report = snapshot['report']
        validate(report)
        bucket, = [row for row in report['resources'] if row['type'] == 's3_bucket']
        self.assertIsNone(bucket['region'])
        sovereignty = next(row for row in report['measurements'] if row['measurement_id'] == 'CUM-02')
        location, = [loc for unit in sovereignty['units'] for loc in (unit['facts'].get('locations') or [])
                     if loc['resource_ref'] == bucket['resource_id'] and loc['role'] == 'source']
        self.assertEqual((location['region'], location['certainty']), (None, 'unresolved'))
        failures = {row['operation'] for row in report['evidence'] if row['outcome'] == 'access_denied'}
        self.assertIn('get_bucket_location', failures)

    async def test_loopback_json_errors_and_openapi(self):
        bad_origin = await self.client.post(PREFIX + '/connections', json={}, headers={'Origin': 'https://invalid.example'})
        self.assertEqual(bad_origin.status_code, 403)
        bad_host = await self.client.get(PREFIX + '/connections', headers={'Host': 'invalid.example'})
        self.assertIn(bad_host.status_code, {400, 403})
        bad_content = await self.client.post(PREFIX + '/connections', data={'profile': 'qa-principal'})
        self.assertEqual(bad_content.status_code, 415)
        secret = 'SYNTHETIC_SECRET_SHOULD_NOT_BE_ECHOED'
        invalid = await self.client.post(PREFIX + '/connections', json={'profile': 'qa-principal', 'region': REGION,
                                                                        'secretAccessKey': secret})
        self.assertIn(invalid.status_code, {400, 422})
        self.assertIn('error', invalid.json())
        self.assertNotIn(secret, invalid.text)
        self.session_factory.assert_not_called()
        specification = await self.client.get('/openapi.json')
        self.assertEqual(specification.status_code, 200)
        self.assertIn(PREFIX + '/connections/{connection_id}/runs', specification.json()['paths'])
