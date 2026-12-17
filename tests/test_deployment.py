"""Pruebas del despliegue monolítico sobre Linux (GitHub Actions + SSH + Compose).

No necesitan Docker, red ni AWS: los scripts reales de deploy/remote se ejecutan en
un directorio temporal con un `docker` y un `curl` simulados (tests/deploy_fakes).
El comportamiento sobre una instancia real (apt/dnf, demonio Docker, Let's Encrypt)
no se cubre aquí y debe comprobarse en la primera ejecución.
"""

import fcntl
import gzip
import hashlib
import os
import re
import shutil
import subprocess
import sys
import tarfile
import tempfile
import time
import unittest
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[1]
DEPLOY = ROOT / "deploy"
REMOTE = DEPLOY / "remote"
FAKES = Path(__file__).resolve().parent / "deploy_fakes"
sys.path.insert(0, str(DEPLOY))
import render_env  # noqa: E402

IP = "54.10.20.30"
SHA1, SHA2, SHA3 = ("1" * 40, "2" * 40, "3" * 40)
RID = {sha: sha[:12] for sha in (SHA1, SHA2, SHA3)}
VALID = {
    "DATA_LENS_PUBLIC_IPV4": IP,
    "DATA_LENS_COGNITO_USER_POOL_ID": "us-east-1_AbCdEf123",
    "DATA_LENS_COGNITO_CLIENT_ID": "publicclient123",
    "DATA_LENS_COGNITO_DOMAIN": "https://data-lens-example.auth.us-east-1.amazoncognito.com",
    "DATA_LENS_COGNITO_GROUP": "data-lens-users",
    "DATA_LENS_BEDROCK_INFERENCE_REGION": "us-east-1",
    "DATA_LENS_BEDROCK_MODEL_ID": "global.anthropic.claude-sonnet-5-5",
    "DATA_LENS_BEDROCK_ROLE_ARN": "arn:aws:iam::123456789012:role/data-lens-instance-role",
    "DATA_LENS_BEDROCK_ALLOWED_MODELS": "global.anthropic.claude-sonnet-5-5,us.amazon.nova-lite-v1:0",
}


def env_text(values):
    return "".join(f"{name}={value}\n" for name, value in values.items())


class RenderEnvTests(unittest.TestCase):
    def test_valid_settings_get_defaults_and_stay_plain_lines(self):
        text, problems = render_env.render(VALID)
        self.assertEqual(problems, [])
        lines = dict(line.split("=", 1) for line in text.splitlines())
        self.assertEqual(lines["DATA_LENS_PUBLIC_IPV4"], IP)
        self.assertEqual(lines["DATA_LENS_COGNITO_SCOPE"], "openid profile email")
        self.assertEqual(lines["DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS"], "2")
        self.assertEqual(lines["DATA_LENS_INFERENCE_LIMITS_JSON"], "{}")
        self.assertEqual(lines["DATA_LENS_LETSENCRYPT_STAGING"], "false")
        self.assertNotIn("DATA_LENS_LETSENCRYPT_EMAIL", lines)

    def test_missing_settings_are_reported_by_name_without_values(self):
        text, problems = render_env.render({**VALID, "DATA_LENS_COGNITO_CLIENT_ID": "  "})
        self.assertEqual(len(problems), 1)
        self.assertIn("DATA_LENS_COGNITO_CLIENT_ID", problems[0])
        self.assertEqual(len(render_env.render({})[1]), 9)

    def test_injection_and_malformed_values_are_rejected(self):
        for name, value in (("DATA_LENS_COGNITO_GROUP", "users'; touch /tmp/x; echo '"),
                            ("DATA_LENS_COGNITO_GROUP", "users\nDATA_LENS_MONGO_APP_PASSWORD=x"),
                            ("DATA_LENS_COGNITO_DOMAIN", "http://insecure.example.com"),
                            ("DATA_LENS_COGNITO_DOMAIN", "https://evil.example.com/path"),
                            ("DATA_LENS_COGNITO_DOMAIN", "https://evil.example.com:8443"),
                            ("DATA_LENS_COGNITO_USER_POOL_ID", "pool-without-region"),
                            ("DATA_LENS_BEDROCK_ROLE_ARN", "arn:aws:iam::123:role/short-account"),
                            ("DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS", "9"),
                            ("DATA_LENS_INFERENCE_LIMITS_JSON", "{$(id)}"),
                            ("DATA_LENS_LETSENCRYPT_STAGING", "yes"),
                            ("DATA_LENS_LETSENCRYPT_EMAIL", "not-an-email")):
            with self.subTest(name=name, value=value):
                _, problems = render_env.render({**VALID, name: value})
                self.assertEqual([p.split(":")[0] for p in problems], [name])
                self.assertNotIn(value, " ".join(problems))

    def test_only_public_canonical_ipv4_is_accepted(self):
        for value in ("10.0.0.5", "172.16.0.1", "192.168.1.1", "127.0.0.1", "169.254.169.254", "203.0.113.10",
                      "0.0.0.0", "255.255.255.255", "054.10.20.30", "54.10.20", "54.10.20.256", "2001:db8::1",
                      "example.com"):
            with self.subTest(value=value):
                self.assertTrue(render_env.render({**VALID, "DATA_LENS_PUBLIC_IPV4": value})[1])

    def test_cli_writes_a_private_file_and_fails_without_writing_on_errors(self):
        with tempfile.TemporaryDirectory() as tmp:
            target = Path(tmp) / "deploy.env"
            ok = subprocess.run([sys.executable, str(DEPLOY / "render_env.py"), "--output", str(target)],
                                env={**VALID, "PATH": os.environ["PATH"]}, capture_output=True, text=True)
            self.assertEqual(ok.returncode, 0, ok.stderr)
            self.assertEqual(oct(target.stat().st_mode & 0o777), "0o600")
            bad = Path(tmp) / "bad.env"
            failed = subprocess.run([sys.executable, str(DEPLOY / "render_env.py"), "--output", str(bad)],
                                    env={"PATH": os.environ["PATH"]}, capture_output=True, text=True)
            self.assertEqual(failed.returncode, 1)
            self.assertFalse(bad.exists())
            self.assertIn("::error::DATA_LENS_PUBLIC_IPV4", failed.stderr)


class DeploymentContractTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.compose = yaml.safe_load((ROOT / "docker-compose.yml").read_text())
        cls.workflow_text = (ROOT / ".github/workflows/deploy-linux.yml").read_text()
        cls.workflow = yaml.safe_load(cls.workflow_text)
        cls.schema = render_env.load_schema()

    def test_only_nginx_publishes_ports_and_mongo_is_authenticated_and_internal(self):
        services = self.compose["services"]
        self.assertEqual(set(services), {"mongo", "backend", "nginx"})
        self.assertEqual(sorted(p.rsplit(":", 2)[-2] + ":" + p.rsplit(":", 2)[-1] for p in services["nginx"]["ports"]),
                         ["443:443", "80:80"])
        for name in ("mongo", "backend"):
            self.assertNotIn("ports", services[name])
        self.assertIn("--auth", services["mongo"]["command"])
        command = services["mongo"]["command"]
        self.assertEqual(command[command.index("--wiredTigerCacheSizeGB") + 1], "0.25",
                         "la caché de MongoDB debe acotarse con 2 GB de RAM")
        self.assertEqual(services["mongo"]["networks"], ["internal"])
        self.assertTrue(self.compose["networks"]["internal"]["internal"])
        self.assertEqual(services["backend"]["environment"][0], "DATA_LENS_MODE=production")
        self.assertIn("DATA_LENS_BEDROCK_CREDENTIAL_SOURCE=default_chain", services["backend"]["environment"])
        self.assertTrue(services["backend"]["read_only"])

    def test_mongo_data_and_init_use_stable_paths_so_updates_never_recreate_it(self):
        mongo = self.compose["services"]["mongo"]
        self.assertNotIn("DATA_LENS_RELEASE", yaml.safe_dump(mongo))
        self.assertTrue(all(v.startswith("${DATA_LENS_MONGO_") for v in mongo["volumes"]))
        self.assertEqual(mongo["volumes"][0].rsplit(":", 1)[-1], "/data/db")
        self.assertNotIn("volumes", self.compose)

    def test_images_are_tagged_per_release_for_rollback(self):
        for name, image in (("backend", "data-lens-backend"), ("nginx", "data-lens-nginx")):
            service = self.compose["services"][name]
            self.assertTrue(service["image"].startswith(image + ":${DATA_LENS_RELEASE"))
            self.assertEqual(service["pull_policy"], "never", "las imágenes se cargan, no se descargan")
        self.assertTrue(all("build" not in service for service in self.compose["services"].values()),
                        "docker-compose.yml no debe construir imágenes")

    def test_every_required_compose_variable_has_a_source(self):
        text = (ROOT / "docker-compose.yml").read_text()
        required = set(re.findall(r"\$\{([A-Z0-9_]+):\?", text))
        provided = {s.name for s in self.schema} | {
            "DATA_LENS_RELEASE", "DATA_LENS_MONGO_ROOT_USER", "DATA_LENS_MONGO_ROOT_PASSWORD",
            "DATA_LENS_MONGO_APP_USER", "DATA_LENS_MONGO_APP_PASSWORD"}
        self.assertEqual(required - provided, set())
        for setting in self.schema:
            if setting.name in {"DATA_LENS_LETSENCRYPT_EMAIL", "DATA_LENS_LETSENCRYPT_STAGING",
                                "DATA_LENS_REQUIRE_DATA_MOUNT", "DATA_LENS_COGNITO_SCOPE"}:
                continue  # los consumen certs.sh/apply.sh o build_images.sh (compilación del frontend), no Compose
            self.assertIn(setting.name, text)

    def test_workflow_passes_every_setting_and_never_uses_aws_provisioning_or_credentials(self):
        job = self.workflow["jobs"]["deploy"]
        validate = next(step for step in job["steps"] if step.get("name", "").startswith("Validar"))
        self.assertEqual({s.name for s in self.schema}, set(validate["env"]))
        for setting in self.schema:
            self.assertEqual(validate["env"][setting.name], "${{ vars.%s }}" % setting.name)
        self.assertIsNone(re.search(r"aws-actions|id-token|cloudformation|cloudfront|\bssm\b|aws s3|AWS_ACCESS",
                                    self.workflow_text, re.IGNORECASE))
        self.assertEqual(self.workflow["permissions"], {"contents": "read"})

    def test_workflow_triggers_serialization_and_ssh_hardening(self):
        triggers = self.workflow.get("on", self.workflow.get(True))
        self.assertEqual(set(triggers), {"workflow_dispatch", "push"})
        self.assertEqual(triggers["push"]["branches"], ["main", "feature/deployment-aws"])
        gate = self.workflow["jobs"]["test"]["if"]
        self.assertIn("refs/heads/feature/deployment-aws", gate)
        self.assertIn("github.ref == 'refs/heads/main' && vars.DATA_LENS_AUTO_DEPLOY == 'true'", gate)
        self.assertIn("github.ref == 'refs/heads/feature/deployment-aws' && vars.DATA_LENS_TEST_DEPLOY == 'true'", gate)
        deploy = self.workflow["jobs"]["deploy"]
        self.assertEqual(deploy["needs"], "test")
        self.assertEqual(deploy["environment"], "production")
        self.assertFalse(deploy["concurrency"]["cancel-in-progress"])
        self.assertIn("StrictHostKeyChecking yes", self.workflow_text)
        self.assertIn("IdentitiesOnly yes", self.workflow_text)
        self.assertNotIn("ssh-keyscan", self.workflow_text)
        self.assertNotIn("StrictHostKeyChecking no", self.workflow_text)
        self.assertIn("git archive", self.workflow_text)
        self.assertIn("deploy/remote/stage.sh", self.workflow_text)

    def test_nginx_serves_frontend_proxies_api_and_answers_acme_without_origin_secret(self):
        conf = (DEPLOY / "nginx/default.conf.template").read_text()
        headers = (DEPLOY / "nginx/security-headers.inc.template").read_text()
        self.assertIn("proxy_pass http://backend:8000;", conf)
        self.assertIn("location ^~ /.well-known/acme-challenge/", conf)
        self.assertIn("server_name ${DATA_LENS_PUBLIC_IPV4};", conf)
        self.assertIn("proxy_set_header Host $http_host;", conf)
        self.assertIn("try_files $uri $uri/ /index.html;", conf)
        self.assertNotIn("ORIGIN_SECRET", conf + headers)
        self.assertIn("connect-src 'self' ${DATA_LENS_COGNITO_DOMAIN}", headers)
        self.assertIn("frame-ancestors 'none'", headers)
        self.assertEqual(conf.count("include /etc/nginx/conf.d/security-headers.inc;"), 3)
        # Las llaves de Nginx sin sustituir deben ser solo las dos variables permitidas.
        self.assertEqual(set(re.findall(r"\$\{(\w+)\}", conf + headers)),
                         {"DATA_LENS_PUBLIC_IPV4", "DATA_LENS_COGNITO_DOMAIN"})

    def test_instance_scripts_never_build_and_the_runner_builds_and_ships_the_images(self):
        for script in sorted(REMOTE.glob("*.sh")):
            text = script.read_text()
            self.assertIsNone(re.search(r"docker\s+(build|buildx)|compose[^\n]*\sbuild\b|builder prune|docker-buildx", text),
                              f"{script.name} compila en la instancia")
        self.assertIn("docker load", (REMOTE / "apply.sh").read_text())
        text = self.workflow_text
        self.assertIn("bash deploy/build_images.sh", text)
        self.assertIn("images.tar.gz", text)
        self.assertIn("sha256sum release.tar.gz images.tar.gz", text)
        steps = [step.get("name", "") for step in self.workflow["jobs"]["deploy"]["steps"]]
        self.assertLess(next(i for i, n in enumerate(steps) if n.startswith("Construir")),
                        next(i for i, n in enumerate(steps) if n.startswith("Preparar SSH")),
                        "las imágenes se compilan antes de abrir ninguna conexión con la instancia")
        self.assertIn("pull_policy: never", (ROOT / "docker-compose.yml").read_text())

    def test_scripts_parse_and_never_touch_volumes_data_or_stop_the_stack(self):
        for script in sorted(REMOTE.glob("*.sh")):
            with self.subTest(script=script.name):
                self.assertEqual(subprocess.run(["bash", "-n", str(script)]).returncode, 0)
                self.assertTrue(os.access(script, os.X_OK), "falta el bit de ejecución")
                text = script.read_text()
                self.assertIsNone(re.search(r"docker\s+(volume|system\s+prune)|compose[^\n]*\sdown\b|rm -rf[^\n]*DL_DATA",
                                            text), "operación destructiva no permitida")
        self.assertEqual(subprocess.run(["bash", "-n", str(DEPLOY / "nginx/15-validate-config.envsh")]).returncode, 0)
        self.assertEqual(subprocess.run(["bash", "-n", str(DEPLOY / "build_images.sh")]).returncode, 0)
        self.assertTrue(os.access(DEPLOY / "build_images.sh", os.X_OK))

    def test_systemd_units_check_at_boot_and_every_six_hours(self):
        service = (DEPLOY / "systemd/data-lens-certs.service").read_text()
        timer = (DEPLOY / "systemd/data-lens-certs.timer").read_text()
        self.assertIn("certs.sh check", service)
        self.assertIn("WantedBy=multi-user.target", service)
        self.assertIn("OnCalendar=*-*-* 00/6:00:00", timer)
        self.assertIn("Persistent=true", timer)


def run_bash(code, env=None, cwd=None):
    return subprocess.run(["bash", "-c", code], env=env or os.environ, cwd=cwd, capture_output=True, text=True)


class SettingsLoaderTests(unittest.TestCase):
    """deploy/remote/lib.sh debe aceptar y rechazar lo mismo que deploy/render_env.py."""

    def bash_accepts(self, values):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "settings.env"
            path.write_text(env_text(values))
            result = run_bash(f'source "{REMOTE}/lib.sh"; DL_ROOT="{tmp}"; load_settings "{path}" "{DEPLOY}/settings.list"')
            return result.returncode == 0, result

    def test_bash_and_python_agree_on_valid_and_invalid_values(self):
        cases = [
            ("DATA_LENS_COGNITO_DOMAIN", "https://a1.auth.us-east-1.amazoncognito.com", True),
            ("DATA_LENS_COGNITO_DOMAIN", "https://login.example.com", True),
            ("DATA_LENS_COGNITO_DOMAIN", "http://login.example.com", False),
            ("DATA_LENS_COGNITO_DOMAIN", "https://login.example.com/", False),
            ("DATA_LENS_COGNITO_USER_POOL_ID", "eu-west-1_Ab1", True),
            ("DATA_LENS_COGNITO_USER_POOL_ID", "eu-west-1-Ab1", False),
            ("DATA_LENS_COGNITO_CLIENT_ID", "abc_DEF+123", True),
            ("DATA_LENS_COGNITO_CLIENT_ID", "abc def", False),
            ("DATA_LENS_COGNITO_GROUP", "grupo.admin@x", True),
            ("DATA_LENS_COGNITO_GROUP", "grupo;rm", False),
            ("DATA_LENS_BEDROCK_ROLE_ARN", "arn:aws:iam::123456789012:role/path/role-1", True),
            ("DATA_LENS_BEDROCK_ROLE_ARN", "arn:aws:iam::12345:role/x", False),
            ("DATA_LENS_BEDROCK_ALLOWED_MODELS", "a.b:1,arn:aws:bedrock:us-east-1:123456789012:inference-profile/x", True),
            ("DATA_LENS_BEDROCK_ALLOWED_MODELS", "a b", False),
            ("DATA_LENS_COGNITO_SCOPE", "openid profile", True),
            ("DATA_LENS_COGNITO_SCOPE", "openid;profile", False),
            ("DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS", "4", True),
            ("DATA_LENS_INFERENCE_MAX_ACTIVE_RUNS", "5", False),
            ("DATA_LENS_INFERENCE_LIMITS_JSON", '{"max_rounds": 12}', True),
            ("DATA_LENS_INFERENCE_LIMITS_JSON", "[1]", False),
            ("DATA_LENS_CONNECTION_TTL_SECONDS", "43200", True),
            ("DATA_LENS_CONNECTION_TTL_SECONDS", "1h", False),
            ("DATA_LENS_LETSENCRYPT_EMAIL", "ops@example.com", True),
            ("DATA_LENS_LETSENCRYPT_EMAIL", "ops@example", False),
            ("DATA_LENS_LETSENCRYPT_STAGING", "true", True),
            ("DATA_LENS_LETSENCRYPT_STAGING", "True", False),
            ("DATA_LENS_REQUIRE_DATA_MOUNT", "false", True),
            ("DATA_LENS_PUBLIC_IPV4", "34.200.10.4", True),
            ("DATA_LENS_PUBLIC_IPV4", "10.1.2.3", False),
            ("DATA_LENS_PUBLIC_IPV4", "100.64.0.1", False),
            ("DATA_LENS_PUBLIC_IPV4", "34.200.10.04", False),
        ]
        for name, value, expected in cases:
            with self.subTest(name=name, value=value):
                values = {**VALID, name: value}
                python_ok = not render_env.render(values)[1]
                bash_ok, result = self.bash_accepts(values)
                self.assertEqual(python_ok, expected, "render_env.py")
                self.assertEqual(bash_ok, expected, result.stderr)

    def test_bash_rejects_unknown_repeated_missing_and_quoted_settings(self):
        base = env_text(VALID)
        with tempfile.TemporaryDirectory() as tmp:
            for label, text in (("desconocido", base + "DATA_LENS_MONGO_APP_PASSWORD=x\n"),
                                ("repetido", base + f"DATA_LENS_PUBLIC_IPV4={IP}\n"),
                                ("faltante", base.replace("DATA_LENS_COGNITO_GROUP=data-lens-users\n", "")),
                                ("comilla", base + "DATA_LENS_COGNITO_SCOPE=a'b\n"),
                                ("sin signo", base + "basura\n")):
                with self.subTest(label):
                    path = Path(tmp) / f"{label.replace(' ', '_')}.env"
                    path.write_text(text)
                    result = run_bash(f'source "{REMOTE}/lib.sh"; DL_ROOT="{tmp}"; '
                                      f'load_settings "{path}" "{DEPLOY}/settings.list"')
                    self.assertNotEqual(result.returncode, 0)

    def test_secrets_are_generated_once_and_never_leave_the_instance_config(self):
        with tempfile.TemporaryDirectory() as tmp:
            code = (f'source "{REMOTE}/lib.sh"; DL_ROOT="{tmp}"; dl_paths; mkdir -p "$DL_CONFIG"; '
                    'ensure_secrets >/dev/null; cat "$DL_CONFIG/secrets.env"; ensure_secrets >/dev/null; '
                    'echo ---; cat "$DL_CONFIG/secrets.env"; stat -c %a "$DL_CONFIG/secrets.env"')
            first, _, second = run_bash(code).stdout.partition("---\n")
            self.assertEqual(second.strip().splitlines()[:-1], first.strip().splitlines())
            self.assertEqual(second.strip().splitlines()[-1], "600")
            passwords = re.findall(r"PASSWORD='([0-9a-f]{48})'", first)
            self.assertEqual(len(passwords), 2)
            self.assertNotEqual(*passwords)


class Sandbox:
    """Instancia simulada: DL_ROOT temporal, docker/curl falsos y versiones copiadas del repositorio."""

    def __init__(self, tmp):
        self.tmp = Path(tmp)
        self.root = self.tmp / "dl"
        self.fake = self.tmp / "fake"
        self.env = {
            **os.environ, "DL_ROOT": str(self.root), "DL_ALLOW_NONROOT": "1", "DL_MIN_FREE_KB": "1",
            "DL_VERIFY_TIMEOUT": "0", "DL_WAIT_NGINX": "3", "FAKE_DIR": str(self.fake), "FAKE_IP": IP,
            "PATH": f"{FAKES}:{os.environ['PATH']}",
            # Aunque algo ejecutara el bootstrap real, no podría salir del directorio temporal.
            "DL_SKIP_SYSTEMD": "1", "DL_SWAPFILE": str(self.tmp / "swapfile"), "DL_FSTAB": str(self.tmp / "fstab"),
            "DL_PROC_SWAPS": str(self.tmp / "proc-swaps"), "DL_SYSCTL_DIR": str(self.tmp / "sysctl.d"),
        }
        self.settings = self.tmp / "settings.env"
        self.settings.write_text(env_text(VALID))

    def initialize(self):
        (self.root / "state").mkdir(parents=True, exist_ok=True)
        version = re.search(r"^DL_BOOTSTRAP_VERSION=(\d+)$", (REMOTE / "lib.sh").read_text(), re.MULTILINE).group(1)
        (self.root / "state/initialized").write_text(f"bootstrap_version={version}\n")

    def release(self, sha, *, stub_bootstrap=True):
        target = self.root / "releases" / sha
        (target / "deploy").mkdir(parents=True)
        shutil.copytree(DEPLOY, target / "deploy", dirs_exist_ok=True,
                        ignore=shutil.ignore_patterns("__pycache__", "tls", "*.env"))
        shutil.copy(ROOT / "docker-compose.yml", target / "docker-compose.yml")
        if stub_bootstrap:
            (target / "deploy/remote/bootstrap.sh").write_text(
                '#!/usr/bin/env bash\nset -e\nsource "$(dirname "$0")/lib.sh"\n'
                'echo called >>"$DL_ROOT/bootstrap.called"\nmkdir -p "$DL_STATE" "$DL_DATA/mongo"\n'
                'printf "bootstrap_version=%s\\n" "$DL_BOOTSTRAP_VERSION" >"$DL_STATE/initialized"\n')
        return target

    def run(self, script, *args, extra=None, stdin=None):
        return subprocess.run(["bash", str(script), *args], env={**self.env, **(extra or {})},
                              capture_output=True, text=True, timeout=120, stdin=stdin)

    def images_tar(self, sha):
        """Paquete que construiría el runner: aquí, la lista de etiquetas que `docker load` simulado registra."""
        path = self.tmp / f"images-{time.monotonic_ns()}.tar.gz"
        with gzip.open(path, "wt") as handle:
            handle.write(f"data-lens-backend:{sha[:12]}\ndata-lens-nginx:{sha[:12]}\n")
        return path

    def apply(self, sha, *, images=True, **extra):
        if not (self.root / "releases" / sha).exists():
            self.release(sha)
        env = {"DL_INCOMING_ENV": str(self.settings_copy()), **extra}
        self.last_images = self.images_tar(sha) if images else None
        if images:
            env["DL_INCOMING_IMAGES"] = str(self.last_images)
        return self.run(self.root / "releases" / sha / "deploy/remote/apply.sh", sha, extra=env)

    def settings_copy(self):
        copy = self.tmp / f"incoming-{time.monotonic_ns()}.env"
        shutil.copy(self.settings, copy)
        return copy

    def link(self, name):
        path = self.root / name
        return os.readlink(path).rsplit("/", 1)[-1] if path.is_symlink() else None

    def calls(self):
        log = self.fake / "calls.log"
        return log.read_text().splitlines() if log.exists() else []

    def images(self):
        path = self.fake / "images.txt"
        return set(path.read_text().split()) if path.exists() else set()

    def running(self):
        return (self.fake / "running_release").read_text().strip()


class DeployFlowTests(unittest.TestCase):
    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = Sandbox(self._tmp.name)

    def ok(self, result):
        self.assertEqual(result.returncode, 0, f"stdout:\n{result.stdout}\nstderr:\n{result.stderr}")
        return result

    def test_first_run_bootstraps_configures_issues_certificate_and_switches(self):
        box = self.box
        result = self.ok(box.apply(SHA1))
        self.assertIn("Instancia no inicializada", result.stdout)
        self.assertEqual((box.root / "bootstrap.called").read_text().split(), ["called"])
        self.assertEqual((box.link("current"), box.link("previous")), (SHA1, None))
        self.assertEqual(box.images(), {f"data-lens-backend:{RID[SHA1]}", f"data-lens-nginx:{RID[SHA1]}"})
        self.assertEqual(box.running(), RID[SHA1])
        config = box.root / "config"
        for name in ("secrets.env", "compose.env"):
            self.assertEqual(oct((config / name).stat().st_mode & 0o777), "0o600", name)
        compose_env = (config / "compose.env").read_text()
        self.assertFalse(box.last_images.exists(), "el paquete de imágenes se elimina tras `docker load`")
        self.assertTrue(any(call.startswith("load") for call in box.calls()))
        self.assertEqual([c for c in box.calls() if re.search(r"(?<![-\w])build(?![-\w])|builder|buildx", c)], [],
                         "la instancia no debe compilar nada")
        for expected in (f"DATA_LENS_PUBLIC_IPV4='{IP}'",
                         "DATA_LENS_COGNITO_SCOPE='openid profile email'", "DATA_LENS_MONGO_DATABASE='data_lens'",
                         f"DATA_LENS_MONGO_DATA_DIR='{box.root}/data/mongo'", "DATA_LENS_MONGO_APP_USER='datalens_app'"):
            self.assertIn(expected, compose_env)
        self.assertNotIn("ORIGIN_SECRET", compose_env)
        self.assertTrue((config / "mongo-init/init-app-user.js").is_file())
        self.assertFalse((box.root / "tls/.placeholder").exists(), "el certificado provisional debe reemplazarse")
        self.assertEqual((box.root / "letsencrypt/data-lens-issuer").read_text().strip(), f"ip={IP} env=production")
        self.assertEqual(oct((box.root / "tls/privkey.pem").stat().st_mode & 0o777), "0o600")
        self.assertIn("ok", (box.root / "state/history.log").read_text())
        self.assertEqual(list((box.root / "state").glob("incoming-*.env")), [])
        self.assertTrue(any(call.startswith("exec cid-nginx nginx -s reload") for call in box.calls()))
        self.assertTrue(any("--ip-address " + IP in call and "--preferred-profile shortlived" in call
                            and "--webroot" in call for call in box.calls()))

    def test_update_preserves_data_secrets_certificates_and_keeps_one_previous_version(self):
        box = self.box
        self.ok(box.apply(SHA1))
        secrets = (box.root / "config/secrets.env").read_text()
        cert = (box.root / "tls/fullchain.pem").read_bytes()
        (box.root / "data/mongo").mkdir(parents=True, exist_ok=True)
        (box.root / "data/mongo/WiredTiger").write_text("datos de MongoDB")
        result = self.ok(box.apply(SHA2))
        self.assertIn("Instancia inicializada", result.stdout)
        self.assertNotIn("Instancia no inicializada", result.stdout)
        self.assertEqual((box.root / "bootstrap.called").read_text().split(), ["called"], "bootstrap repetido")
        self.assertEqual((box.link("current"), box.link("previous")), (SHA2, SHA1))
        self.assertEqual((box.root / "config/secrets.env").read_text(), secrets)
        self.assertEqual((box.root / "tls/fullchain.pem").read_bytes(), cert)
        self.assertEqual((box.root / "data/mongo/WiredTiger").read_text(), "datos de MongoDB")
        self.assertEqual(sum("certonly" in call for call in box.calls()), 1, "no debe volver a emitir")
        self.assertEqual(box.images(), {f"{n}:{RID[s]}" for n in ("data-lens-backend", "data-lens-nginx")
                                       for s in (SHA1, SHA2)})
        # Tercera versión: la primera se limpia (versión, imágenes), la segunda queda para rollback.
        (box.fake / "exited").write_text("deadbeef")
        self.ok(box.apply(SHA3))
        self.assertEqual((box.link("current"), box.link("previous")), (SHA3, SHA2))
        self.assertEqual({p.name for p in (box.root / "releases").iterdir()}, {SHA2, SHA3})
        self.assertEqual(box.images(), {f"{n}:{RID[s]}" for n in ("data-lens-backend", "data-lens-nginx")
                                       for s in (SHA2, SHA3)})
        self.assertEqual((box.fake / "exited").read_text().strip(), "")
        self.assertTrue(any(call.startswith("image prune") for call in box.calls()))
        self.assertEqual((box.root / "data/mongo/WiredTiger").read_text(), "datos de MongoDB")
        forbidden = [c for c in box.calls() if re.search(r"\bvolume\b|system prune|\bdown\b|rm -f data-lens-mongo|(?<![-\w])build(?![-\w])", c)]
        self.assertEqual(forbidden, [])

    def test_failed_verification_restores_previous_version_and_keeps_links(self):
        box = self.box
        self.ok(box.apply(SHA1))
        result = box.apply(SHA2, FAKE_BAD_RELEASE=RID[SHA2])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Volviendo a la versión anterior", result.stderr)
        self.assertIn("Se restauró la versión anterior", result.stderr)
        self.assertEqual((box.link("current"), box.link("previous")), (SHA1, None))
        self.assertEqual(box.running(), RID[SHA1])
        self.assertIn(f"failed-rolled-back-to-{SHA1}", (box.root / "state/history.log").read_text())
        self.assertTrue((box.root / "releases" / SHA1).is_dir(), "la versión activa se conserva")
        self.assertEqual(box.images(), {f"data-lens-backend:{RID[SHA1]}", f"data-lens-nginx:{RID[SHA1]}"},
                         "las imágenes de la versión fallida se liberan")
        self.assertFalse((box.root / "releases" / SHA2).exists())

    def test_each_verification_check_can_fail_the_deploy(self):
        for broken in ("frontend", "api", "host", "redirect"):
            with self.subTest(broken=broken), tempfile.TemporaryDirectory() as tmp:
                box = Sandbox(tmp)
                result = box.apply(SHA1, FAKE_CURL_BREAK=broken)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn("Verificación fallida", result.stderr)
                self.assertIsNone(box.link("current"), "no se confirma una versión no verificada")

    def test_first_deploy_failure_does_not_confirm_a_release(self):
        result = self.box.apply(SHA1, FAKE_BAD_RELEASE=RID[SHA1])
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("sin versión anterior", result.stderr)
        self.assertIsNone(self.box.link("current"))

    def test_image_load_failure_leaves_the_running_version_untouched(self):
        box = self.box
        self.ok(box.apply(SHA1))
        before = len(box.calls())
        result = box.apply(SHA2, FAKE_FAIL_LOAD="1")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("La versión en servicio no se modificó", result.stderr)
        new_calls = box.calls()[before:]
        self.assertFalse(any(" up " in f" {c} " for c in new_calls), new_calls)
        self.assertEqual((box.link("current"), box.running()), (SHA1, RID[SHA1]))

    def test_missing_images_or_wrong_architecture_stop_before_touching_containers(self):
        box = self.box
        self.ok(box.apply(SHA1))
        for label, kwargs, message in (("sin paquete", {"images": False}, "Faltan las imágenes"),
                                       ("arquitectura", {"FAKE_ARCH": "arm64"}, "La versión en servicio no se modificó")):
            with self.subTest(label):
                before = len(box.calls())
                result = box.apply(SHA2, **kwargs)
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(message, result.stderr)
                self.assertFalse(any(" up " in f" {c} " for c in box.calls()[before:]))
                self.assertEqual((box.link("current"), box.running()), (SHA1, RID[SHA1]))

    def test_not_enough_disk_space_blocks_the_load(self):
        box = self.box
        self.ok(box.apply(SHA1))
        before = len(box.calls())
        result = box.apply(SHA2, DL_MIN_FREE_KB=str(10 ** 12))
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Espacio insuficiente", result.stderr)
        self.assertFalse(any(c.startswith("load") for c in box.calls()[before:]))

    def test_leftovers_from_failed_deploys_are_removed_before_loading_new_images(self):
        box = self.box
        self.ok(box.apply(SHA1))
        stale = {"data-lens-backend:abcdef000000", "data-lens-nginx:abcdef000000"}
        (box.fake / "images.txt").write_text("\n".join(sorted(box.images() | stale)) + "\n")
        self.ok(box.apply(SHA2))
        self.assertTrue(stale.isdisjoint(box.images()))
        self.assertEqual({r for r in box.images() if ":" in r},
                         {f"{n}:{RID[x]}" for n in ("data-lens-backend", "data-lens-nginx") for x in (SHA1, SHA2)})

    def test_certificate_for_another_environment_is_replaced(self):
        box = self.box
        self.ok(box.apply(SHA1))
        box.settings.write_text(env_text({**VALID, "DATA_LENS_LETSENCRYPT_STAGING": "true"}))
        self.ok(box.apply(SHA2))
        self.assertTrue(any("delete --cert-name " + IP in call for call in box.calls()))
        self.assertTrue(any("certonly" in call and "--staging" in call for call in box.calls()))
        self.assertEqual((box.root / "letsencrypt/data-lens-issuer").read_text().strip(), f"ip={IP} env=staging")

    def test_manual_rollback_swaps_versions_and_is_repeatable(self):
        box = self.box
        self.ok(box.apply(SHA1))
        self.ok(box.apply(SHA2))
        script = box.root / "releases" / SHA2 / "deploy/remote/rollback.sh"
        self.ok(box.run(script))
        self.assertEqual((box.link("current"), box.link("previous"), box.running()), (SHA1, SHA2, RID[SHA1]))
        self.ok(box.run(box.root / "releases" / SHA1 / "deploy/remote/rollback.sh"))
        self.assertEqual((box.link("current"), box.link("previous"), box.running()), (SHA2, SHA1, RID[SHA2]))

    def test_rollback_without_previous_version_fails_cleanly(self):
        self.ok(self.box.apply(SHA1))
        result = self.box.run(self.box.root / "releases" / SHA1 / "deploy/remote/rollback.sh")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No hay una versión anterior", result.stderr)

    def test_required_data_mount_blocks_deploys_on_a_plain_directory(self):
        box = self.box
        box.settings.write_text(env_text({**VALID, "DATA_LENS_REQUIRE_DATA_MOUNT": "true"}))
        result = box.apply(SHA1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("no es un punto de montaje", result.stderr)
        self.assertEqual(sum(" up " in f" {c} " for c in box.calls() if c.startswith("compose")), 0)

    def test_invalid_settings_fail_before_anything_is_installed(self):
        box = self.box
        box.settings.write_text(env_text({**VALID, "DATA_LENS_PUBLIC_IPV4": "10.0.0.8"}))
        result = box.apply(SHA1)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("IPv4 pública", result.stderr)
        self.assertFalse((box.root / "bootstrap.called").exists())
        self.assertFalse((box.root / "config").exists())


class StageTests(unittest.TestCase):
    """stage.sh: paquete por SCP -> suma -> extracción -> apply.sh de esa versión."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.box = Sandbox(self._tmp.name)
        self.box.initialize()
        self.home = Path(self._tmp.name) / "home"
        self.incoming = self.home / "data-lens-incoming" / SHA1
        self.incoming.mkdir(parents=True)
        self.tarball = self.incoming / "release.tar.gz"
        with tarfile.open(self.tarball, "w:gz") as archive:
            archive.add(DEPLOY, arcname="deploy", filter=lambda i: None if "__pycache__" in i.name else i)
            archive.add(ROOT / "docker-compose.yml", arcname="docker-compose.yml")
        self.images = self.incoming / "images.tar.gz"
        with gzip.open(self.images, "wt") as handle:
            handle.write(f"data-lens-backend:{RID[SHA1]}\ndata-lens-nginx:{RID[SHA1]}\n")
        self.seal()
        (self.incoming / "deploy.env").write_text(env_text(VALID))

    def seal(self):
        lines = [f"{hashlib.sha256(path.read_bytes()).hexdigest()}  {path.name}\n" for path in (self.tarball, self.images)]
        (self.incoming / "release.sha256").write_text("".join(lines))

    def stage(self, **extra):
        env = {**self.box.env, "SUDO_USER": os.environ.get("USER", "root"),
               "DL_INCOMING_DIR_OVERRIDE": str(self.incoming), **extra}
        process = subprocess.Popen(["bash", "-s", "--", SHA1], env=env, stdin=subprocess.PIPE,
                                   stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
        process.stdin.write((REMOTE / "stage.sh").read_text())  # como `ssh ... bash -s < stage.sh`
        process.stdin.close()
        return process

    def test_stage_extracts_the_exact_release_and_runs_its_own_apply(self):
        out, err = self.stage().communicate(timeout=120)
        self.assertEqual(self.box.link("current"), SHA1, f"{out}\n{err}")
        self.assertEqual((self.box.root / "releases" / SHA1 / ".release-sha").read_text().strip(), SHA1)
        self.assertEqual(self.box.running(), RID[SHA1])
        self.assertFalse(self.incoming.exists(), "el paquete recibido se elimina tras confirmar el despliegue")
        self.assertEqual(list((self.box.root / "state").glob("images-*.tar.gz")), [], "el paquete de imágenes se elimina")
        self.assertEqual(self.box.images(), {f"data-lens-backend:{RID[SHA1]}", f"data-lens-nginx:{RID[SHA1]}"})
        self.assertEqual([c for c in self.box.calls() if re.search(r"(?<![-\w])build(?![-\w])", c)], [])

    def test_stage_rejects_a_package_whose_checksum_does_not_match(self):
        self.tarball.write_bytes(self.tarball.read_bytes() + b"manipulado")
        process = self.stage()
        _, err = process.communicate(timeout=60)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("suma SHA-256", err)
        self.assertFalse((self.box.root / "releases" / SHA1).exists())
        self.assertFalse((self.box.fake / "calls.log").exists())

    def test_stage_rejects_images_that_do_not_match_the_checksum(self):
        with gzip.open(self.images, "wt") as handle:
            handle.write("data-lens-backend:evil\n")
        process = self.stage()
        _, err = process.communicate(timeout=60)
        self.assertNotEqual(process.returncode, 0)
        self.assertIn("suma SHA-256", err)
        self.assertFalse((self.box.root / "releases" / SHA1).exists())
        self.assertEqual(list((self.box.root / "state").glob("images-*.tar.gz")), [], "no deja el paquete rechazado")

    def test_stage_rejects_missing_files_and_malformed_commit_ids(self):
        for name in ("images.tar.gz", "deploy.env"):
            backup = self.incoming / (name + ".bak")
            (self.incoming / name).rename(backup)
            process = self.stage()
            _, err = process.communicate(timeout=60)
            self.assertNotEqual(process.returncode, 0, name)
            self.assertIn("Falta", err)
            backup.rename(self.incoming / name)
        bad = subprocess.run(["bash", "-s", "--", "../../etc"], env=self.box.env,
                             input=(REMOTE / "stage.sh").read_text(), capture_output=True, text=True)
        self.assertNotEqual(bad.returncode, 0)

    def test_second_deployment_waits_for_the_lock_instead_of_running_concurrently(self):
        lock_path = self.box.root / ".deploy.lock"
        lock_path.parent.mkdir(parents=True, exist_ok=True)
        with lock_path.open("w") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            process = self.stage()
            time.sleep(1.5)
            self.assertIsNone(process.poll(), "el despliegue debe esperar mientras otro tiene el bloqueo")
            self.assertFalse((self.box.root / "releases" / SHA1).exists())
        out, err = process.communicate(timeout=120)
        self.assertEqual(process.returncode, 0, f"{out}\n{err}")
        self.assertIn("otro despliegue en curso", out)
        self.assertEqual(self.box.link("current"), SHA1)


class BuildImagesTests(unittest.TestCase):
    """deploy/build_images.sh corre en el runner de GitHub Actions, nunca en la instancia."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        self.out = self.tmp / "out"
        self.out.mkdir()
        self.env_file = self.tmp / "deploy.env"
        self.env_file.write_text(render_env.render(VALID)[0])
        self.env = {**os.environ, "FAKE_DIR": str(self.tmp / "fake"), "PATH": f"{FAKES}:{os.environ['PATH']}"}

    def build(self, sha=SHA1, env_file=None, **extra):
        return subprocess.run(["bash", str(DEPLOY / "build_images.sh"), sha, str(env_file or self.env_file), str(self.out)],
                              env={**self.env, **extra}, capture_output=True, text=True, timeout=60)

    def calls(self):
        return (self.tmp / "fake/calls.log").read_text().splitlines()

    def test_builds_both_images_tagged_for_the_release_and_saves_one_compressed_package(self):
        result = self.build()
        self.assertEqual(result.returncode, 0, result.stderr)
        with gzip.open(self.out / "images.tar.gz", "rt") as handle:
            self.assertEqual(handle.read().split(), [f"data-lens-backend:{RID[SHA1]}", f"data-lens-nginx:{RID[SHA1]}"])
        builds = [c for c in self.calls() if c.startswith("build")]
        self.assertEqual(len(builds), 2)
        backend, nginx = builds
        self.assertIn("--file deploy/backend.Dockerfile", backend)
        self.assertIn(f"--tag data-lens-backend:{RID[SHA1]}", backend)
        self.assertIn("--file deploy/frontend.Dockerfile --target web", nginx)
        self.assertIn(f"--tag data-lens-nginx:{RID[SHA1]}", nginx)
        for build in builds:
            self.assertIn("--platform linux/amd64", build)
            self.assertNotIn("--push", build)
        for argument in ("VITE_DATA_LENS_MODE=production", f"VITE_DATA_LENS_COGNITO_DOMAIN={VALID['DATA_LENS_COGNITO_DOMAIN']}",
                         f"VITE_DATA_LENS_COGNITO_CLIENT_ID={VALID['DATA_LENS_COGNITO_CLIENT_ID']}",
                         f"VITE_DATA_LENS_COGNITO_USER_POOL_ID={VALID['DATA_LENS_COGNITO_USER_POOL_ID']}",
                         "VITE_DATA_LENS_COGNITO_REGION=us-east-1", "VITE_DATA_LENS_COGNITO_SCOPE=openid profile email"):
            self.assertIn(f"--build-arg {argument}", nginx)
        self.assertNotIn("PASSWORD", " ".join(self.calls()), "las contraseñas de MongoDB nunca llegan al runner")
        self.assertIn("MiB sin comprimir", result.stdout)
        self.assertIn("images.tar.gz:", result.stdout)

    def test_platform_can_follow_the_instance_architecture(self):
        self.assertEqual(self.build(DL_IMAGE_PLATFORM="linux/arm64").returncode, 0)
        self.assertTrue(all("--platform linux/arm64" in c for c in self.calls() if c.startswith("build")))

    def test_rejects_bad_arguments_without_building(self):
        self.assertNotEqual(self.build(sha="../etc").returncode, 0)
        incomplete = self.tmp / "incomplete.env"
        incomplete.write_text("DATA_LENS_PUBLIC_IPV4=54.10.20.30\n")
        result = self.build(env_file=incomplete)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("Cognito", result.stderr)
        self.assertFalse((self.tmp / "fake/calls.log").exists())


class SwapTests(unittest.TestCase):
    """deploy/remote/swap.sh: 2 GiB persistentes e idempotentes (aquí 4 MiB y herramientas simuladas)."""

    def setUp(self):
        self._tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self._tmp.cleanup)
        self.tmp = Path(self._tmp.name)
        (self.tmp / "fake").mkdir()
        self.swapfile = self.tmp / "swapfile"
        self.fstab = self.tmp / "fstab"
        self.swaps = self.tmp / "proc-swaps"
        self.env = {**os.environ, "DL_ALLOW_NONROOT": "1", "DL_SWAPFILE": str(self.swapfile), "DL_SWAP_MB": "4",
                    "DL_FSTAB": str(self.fstab), "DL_PROC_SWAPS": str(self.swaps), "DL_SYSCTL_DIR": str(self.tmp / "sysctl.d"),
                    "FAKE_DIR": str(self.tmp / "fake"), "PATH": f"{FAKES}:{os.environ['PATH']}"}
        self.swaps.write_text("Filename\tType\tSize\tUsed\tPriority\n")
        self.fstab.write_text("UUID=abcd / ext4 defaults 0 1\n")

    def run_swap(self):
        result = subprocess.run(["bash", str(REMOTE / "swap.sh")], env=self.env, capture_output=True, text=True, timeout=60)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        return result

    def log(self):
        path = self.tmp / "fake/swap.log"
        return path.read_text().splitlines() if path.exists() else []

    def fstab_entries(self):
        return [line for line in self.fstab.read_text().splitlines() if str(self.swapfile) in line]

    def test_creates_activates_and_persists_the_swap_file(self):
        self.run_swap()
        self.assertEqual(self.swapfile.stat().st_size, 4 * 1048576)
        self.assertEqual(oct(self.swapfile.stat().st_mode & 0o777), "0o600")
        self.assertEqual([c.split()[0] for c in self.log() if c.startswith(("mkswap", "swapon"))], ["mkswap", "swapon"])
        self.assertEqual(self.fstab_entries(), [f"{self.swapfile} none swap sw 0 0"])
        self.assertIn("UUID=abcd / ext4 defaults 0 1", self.fstab.read_text(), "no se pierden las entradas existentes")
        self.assertEqual((self.tmp / "sysctl.d/99-data-lens.conf").read_text(), "vm.swappiness=10\n")

    def test_repeating_it_changes_nothing(self):
        self.run_swap()
        inode, calls = self.swapfile.stat().st_ino, self.log()
        self.run_swap()
        self.assertEqual(self.swapfile.stat().st_ino, inode)
        self.assertEqual([c for c in self.log() if c.startswith(("mkswap", "swapon"))],
                         [c for c in calls if c.startswith(("mkswap", "swapon"))])
        self.assertEqual(len(self.fstab_entries()), 1)

    def test_after_a_reboot_the_existing_file_is_reactivated_without_recreating_it(self):
        self.run_swap()
        inode = self.swapfile.stat().st_ino
        self.swaps.write_text("Filename\tType\tSize\tUsed\tPriority\n")  # el kernel arranca sin swap activo
        self.run_swap()
        self.assertEqual(self.swapfile.stat().st_ino, inode)
        self.assertEqual(sum(c.startswith("mkswap") for c in self.log()), 1)
        self.assertEqual(sum(c.startswith("swapon") for c in self.log()), 2)
        self.assertEqual(len(self.fstab_entries()), 1)

    def test_enough_swap_from_another_device_is_respected(self):
        self.swaps.write_text("Filename\tType\tSize\tUsed\tPriority\n/dev/zram0\tpartition\t8192\t0\t100\n")
        self.fstab.unlink()
        self.run_swap()
        self.assertFalse(self.swapfile.exists())
        self.assertFalse(self.fstab.exists())

    def test_a_too_small_leftover_file_is_recreated(self):
        self.swapfile.write_bytes(b"\0" * 1048576)
        self.run_swap()
        self.assertEqual(self.swapfile.stat().st_size, 4 * 1048576)
        self.assertEqual(sum(c.startswith("mkswap") for c in self.log()), 1)


if __name__ == "__main__":
    unittest.main()
