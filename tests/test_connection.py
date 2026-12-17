"""E0: pruebas aisladas; Stubber valida el contrato STS sin usar una cuenta AWS."""
from contextlib import redirect_stdout
from io import StringIO
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

import boto3
from botocore.exceptions import EndpointConnectionError, UnauthorizedSSOTokenError
from botocore.stub import Stubber

from backend.main import main, ConfigError, Settings, load_settings, connect, create_session

ROOT = Path(__file__).resolve().parents[1]
IDENTITY = {"Account": "123456789012", "Arn": "arn:aws:iam::123456789012:user/test", "UserId": "test-user"}
SECRET = "SECRET_SENTINEL_MUST_NEVER_APPEAR"


class E0Tests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        self.config = self.root / "config.yaml"
        self.config.write_text("aws:\n  profile: null\n  region: null\n")
        self.envfile = self.root / ".env"
        self.envfile.write_text("")
        self.credentials = self.root / "credentials"
        self.credentials.write_text("")
        self.aws_config = self.root / "aws-config"
        self.aws_config.write_text("[default]\n")
        self.clean_env = {
            "AWS_CONFIG_FILE": str(self.aws_config),
            "AWS_SHARED_CREDENTIALS_FILE": str(self.credentials),
            "AWS_EC2_METADATA_DISABLED": "true",
        }
        self.environment = patch.dict(os.environ, self.clean_env, clear=True)
        self.environment.start()
        self.addCleanup(self.environment.stop)

    def settings(self, **kwargs):
        return load_settings(config_path=self.config, env_file=self.envfile, **kwargs)

    def session(self, region="us-east-1"):
        return boto3.Session(region_name=region, aws_access_key_id="FAKE_ACCESS_KEY",
                             aws_secret_access_key=SECRET, aws_session_token="FAKE_TOKEN")

    def cli(self, *args):
        output = StringIO()
        with redirect_stdout(output):
            exit_code = main(["connect", "--config", str(self.config), "--env-file", str(self.envfile), *args])
        return exit_code, json.loads(output.getvalue())

    def test_precedence_cli_environment_yaml(self):
        self.config.write_text("aws:\n  profile: yaml-profile\n  region: eu-west-1\n")
        self.assertEqual(self.settings(), Settings("yaml-profile", "eu-west-1", env_file=self.envfile))
        with patch.dict(os.environ, {"AWS_PROFILE": "env-profile", "AWS_REGION": "us-east-1"}):
            self.assertEqual(self.settings(), Settings("yaml-profile", "eu-west-1", env_file=self.envfile))
            self.assertEqual(self.settings(profile="cli-profile", region="us-west-2"),
                             Settings("cli-profile", "us-west-2", env_file=self.envfile))

    def test_dotenv_credentials_are_private_and_not_expanded(self):
        self.envfile.write_text('AWS_ACCESS_KEY_ID=TEST_KEY\nAWS_SECRET_ACCESS_KEY="${UNCHANGED}"\nAWS_SESSION_TOKEN=TEST_TOKEN\n')
        settings = self.settings(credential_source="env", region="us-east-1")
        before = dict(os.environ)
        session = create_session(settings)
        credentials = session.get_credentials().get_frozen_credentials()
        self.assertEqual(credentials.secret_key, "${UNCHANGED}")
        self.assertEqual(dict(os.environ), before)
        self.assertNotIn("${UNCHANGED}", repr(settings))

    def test_profile_mode_never_opens_private_dotenv(self):
        self.envfile.write_text("AWS_ACCESS_KEY_ID=IGNORED_TEST_KEY\n")
        settings = self.settings()
        self.assertEqual(settings.profile, "default")
        with patch('backend.main.dotenv_values', side_effect=AssertionError("Private file was read")):
            session = create_session(settings)
        self.assertIsNone(session.region_name)
        self.assertNotIn("AWS_PROFILE", os.environ)

    def test_yaml_rejects_secrets_types_and_malformed_input_without_echo(self):
        for text in (f"aws:\n  secret_access_key: {SECRET}\n", f"aws: [\n{SECRET}",
                     "aws: []", "aws:\n  region: 17", "aws:\n  profile: false", "[]", ""):
            with self.subTest(text_type=text[:4]):
                self.config.write_text(text)
                code, result = self.cli()
                self.assertEqual(code, 2)
                self.assertEqual(result["error"]["code"], "InvalidConfig")
                self.assertNotIn(SECRET, json.dumps(result))

    def test_missing_files_are_controlled(self):
        self.config.unlink()
        self.assertEqual(self.cli()[1]["error"]["code"], "InvalidConfig")
        self.envfile.unlink()
        self.config.write_text("aws:\n  credential_source: env\n  region: us-east-1\n")
        self.assertEqual(self.cli()[1]["error"]["code"], "EnvFileNotFound")

    def test_bad_region_format_before_session_or_network(self):
        with patch('backend.main.boto3.Session') as factory:
            code, result = self.cli("--region", SECRET)
            self.assertEqual(code, 2)
            self.assertEqual(result["error"]["code"], "InvalidRegion")
            self.assertNotIn(SECRET, json.dumps(result))
            factory.assert_not_called()

    def test_missing_region_does_not_create_a_client(self):
        session = boto3.Session()
        with patch('backend.main.boto3.Session', return_value=session), patch.object(session, "client") as client:
            result = connect(Settings())
        self.assertEqual(result["error"]["code"], "MissingRegion")
        client.assert_not_called()

    def test_unknown_sdk_region_does_not_create_a_client(self):
        session = self.session("us-fake-1")
        with patch('backend.main.boto3.Session', return_value=session), patch.object(session, "client") as client:
            result = connect(Settings(region="us-fake-1"))
        self.assertEqual(result["error"]["code"], "UnsupportedRegion")
        client.assert_not_called()

    def test_sts_success_from_cli(self):
        session = self.session()
        client = session.client("sts")
        with Stubber(client) as stub:
            stub.add_response("get_caller_identity", {**IDENTITY, "ResponseMetadata": {"HTTPStatusCode": 200, "RequestId": "test-request"}}, {})
            with patch('backend.main.boto3.Session', return_value=session), patch.object(session, "client", return_value=client) as make_client:
                code, result = self.cli("--region", "us-east-1")
            stub.assert_no_pending_responses()
        self.assertEqual(code, 0)
        self.assertEqual(result["identity"]["account_id"], IDENTITY["Account"])
        self.assertNotIn("UserId", result["identity"])
        self.assertEqual(result["region"], "us-east-1")
        self.assertEqual(len(result["evidence"]), 1)
        evidence = result["evidence"][0]
        self.assertEqual((evidence["service"], evidence["operation"], evidence["parameters"]),
                         ("sts", "get_caller_identity", {}))
        self.assertEqual(evidence["request_id"], "test-request")
        options = make_client.call_args.kwargs
        self.assertTrue(options["verify"])
        self.assertTrue(options["config"].ignore_configured_endpoint_urls)
        self.assertEqual(options["config"].retries["total_max_attempts"], 3)
        self.assertNotIn(SECRET, json.dumps(result))

    def test_sts_errors_preserve_code_but_omit_message(self):
        for aws_code, category in (("InvalidClientTokenId", "credentials"), ("ExpiredToken", "credentials"), ("AccessDenied", "access")):
            with self.subTest(code=aws_code):
                session = self.session()
                client = session.client("sts")
                with Stubber(client) as stub:
                    stub.add_client_error("get_caller_identity", service_error_code=aws_code,
                                          service_message=SECRET, http_status_code=403, expected_params={})
                    with patch('backend.main.boto3.Session', return_value=session), patch.object(session, "client", return_value=client):
                        code, result = self.cli("--region", "us-east-1")
                    stub.assert_no_pending_responses()
                self.assertEqual(code, 1)
                self.assertEqual(result["error"]["category"], category)
                self.assertEqual(result["evidence"][0]["code"], aws_code)
                self.assertNotIn(SECRET, json.dumps(result))

    def test_network_and_sso_errors_do_not_expose_details(self):
        for exc, category in ((EndpointConnectionError(endpoint_url=SECRET), "network"),
                              (UnauthorizedSSOTokenError(), "credentials")):
            session = self.session()
            with patch('backend.main.boto3.Session', return_value=session), patch.object(session, "client", side_effect=exc):
                code, result = self.cli("--region", "us-east-1")
            self.assertEqual(code, 1)
            self.assertEqual(result["error"]["category"], category)
            self.assertNotIn(SECRET, json.dumps(result))

    def test_missing_profile_does_not_fall_back_to_another_identity(self):
        code, result = self.cli("--profile", "does-not-exist", "--region", "us-east-1")
        self.assertEqual(code, 2)
        self.assertEqual(result["error"]["code"], "ProfileNotFound")
        self.assertIsNone(result["identity"])

    def test_no_credentials_is_controlled_offline(self):
        code, result = self.cli("--region", "us-east-1")
        self.assertEqual(code, 1)
        self.assertEqual(result["error"]["code"], "NoCredentialsError")

    def test_profile_provider_and_region_from_shared_config(self):
        self.aws_config.write_text("[profile e0-test]\nregion = eu-west-1\n")
        self.credentials.write_text(f"[e0-test]\naws_access_key_id = FAKE_ACCESS_KEY\naws_secret_access_key = {SECRET}\naws_session_token = FAKE_TOKEN\n")
        session = boto3.Session(profile_name="e0-test")
        self.assertEqual(session.get_credentials().method, "shared-credentials-file")
        client = session.client("sts")
        with Stubber(client) as stub:
            stub.add_response("get_caller_identity", IDENTITY, {})
            with patch('backend.main.boto3.Session', return_value=session) as factory, patch.object(session, "client", return_value=client):
                result = connect(Settings(profile="e0-test"))
            factory.assert_called_once()
            self.assertEqual(factory.call_args.kwargs["profile_name"], "e0-test")
            self.assertIsNone(factory.call_args.kwargs["region_name"])
        self.assertEqual(result["region"], "eu-west-1")
        self.assertEqual(result["status"], "connected")

    def test_env_mode_ignores_other_profiles_and_exported_keys(self):
        self.envfile.write_text(f"AWS_ACCESS_KEY_ID=FAKE_ACCESS_KEY\nAWS_SECRET_ACCESS_KEY={SECRET}\nAWS_SESSION_TOKEN=FAKE_TOKEN\n")
        with patch.dict(os.environ, {"AWS_PROFILE": "does-not-exist", "AWS_ACCESS_KEY_ID": "WRONG_KEY",
                                     "AWS_SECRET_ACCESS_KEY": "WRONG_SECRET"}):
            settings = self.settings(credential_source="env", region="us-east-1")
            session = create_session(settings)
            credentials = session.get_credentials().get_frozen_credentials()
            self.assertEqual(credentials.access_key, "FAKE_ACCESS_KEY")
            self.assertEqual(credentials.token, "FAKE_TOKEN")
            self.assertEqual(session.profile_name, "default")
            client = session.client("sts")
            with Stubber(client) as stub:
                stub.add_response("get_caller_identity", IDENTITY, {})
                with patch('backend.main.create_session', return_value=session), patch.object(session, "client", return_value=client):
                    code, result = self.cli("--credential-source", "env", "--region", "us-east-1")
            self.assertEqual(code, 0)
            self.assertEqual(result["status"], "connected")
            self.assertNotIn(SECRET, json.dumps(result))

    def test_partial_env_never_falls_back_to_saved_profile(self):
        for content in ("", "AWS_ACCESS_KEY_ID=ONLY_KEY\n", f"AWS_ACCESS_KEY_ID=TEST\nAWS_SECRET_ACCESS_KEY={SECRET}\n"):
            self.envfile.write_text(content)
            with patch('backend.main.boto3.Session') as factory:
                with self.assertRaises(ConfigError) as error:
                    create_session(self.settings(credential_source="env"))
                self.assertEqual(error.exception.code, "IncompleteTemporaryCredentials")
                self.assertNotIn(SECRET, str(error.exception))
                factory.assert_not_called()

    def test_profile_mode_ignores_exported_credentials(self):
        self.credentials.write_text(f"[e0-test]\naws_access_key_id = PROFILE_KEY\naws_secret_access_key = {SECRET}\n")
        with patch.dict(os.environ, {"AWS_ACCESS_KEY_ID": "OTHER_KEY", "AWS_SECRET_ACCESS_KEY": "OTHER_SECRET"}):
            session = create_session(self.settings(profile="e0-test"))
            self.assertEqual(session.get_credentials().access_key, "PROFILE_KEY")

    def test_empty_explicit_profile_excludes_machine_credentials(self):
        self.aws_config.write_text("[profile e0-test]\nregion=us-east-1\n", encoding="utf-8")
        self.credentials.write_text("[default]\naws_access_key_id=OTHER_KEY\n"
                                    "aws_secret_access_key=OTHER_SECRET\n", encoding="utf-8")
        session = create_session(self.settings(profile="e0-test"))
        providers = session._session.get_component("credential_provider").providers
        self.assertFalse({"env", "container-role", "iam-role"} & {provider.METHOD for provider in providers})
        self.assertIsNone(session.get_credentials())

    def test_source_selector_from_yaml_and_cli(self):
        self.config.write_text("aws:\n  credential_source: env\n  profile: e0-test\n  region: us-east-1\n")
        self.assertEqual(self.settings().credential_source, "env")
        self.assertIsNone(self.settings().profile)
        self.assertEqual(self.settings(credential_source="profile").profile, "e0-test")
        self.assertEqual(self.settings(profile="override").credential_source, "profile")
        with self.assertRaises(ConfigError):
            self.settings(profile="override", credential_source="env")
        self.config.write_text("aws:\n  credential_source: typo\n")
        with self.assertRaises(ConfigError):
            self.settings()

    def test_endpoints_are_regional_and_ignore_environment_override(self):
        with patch.dict(os.environ, {"AWS_ENDPOINT_URL_STS": "http://127.0.0.1:9"}):
            session = self.session("eu-west-1")
            from backend.main import CLIENT_CONFIG
            client = session.client("sts", region_name="eu-west-1", config=CLIENT_CONFIG)
            self.assertEqual(client.meta.endpoint_url, "https://sts.eu-west-1.amazonaws.com")

    def test_terminal_runs_outside_project_without_fastapi(self):
        env = {**self.clean_env, "PATH": os.defpath}
        result = subprocess.run([sys.executable, str(ROOT / 'backend/main.py'), "connect", "--env-file", str(self.envfile), "--config", str(self.config),
                                 "--region", "us-east-1"], cwd=self.root, env=env, capture_output=True, text=True)
        self.assertEqual(result.returncode, 1, result.stderr)
        self.assertEqual(json.loads(result.stdout)["error"]["code"], "NoCredentialsError")
        self.assertNotIn("Traceback", result.stderr)


if __name__ == "__main__":
    unittest.main()
