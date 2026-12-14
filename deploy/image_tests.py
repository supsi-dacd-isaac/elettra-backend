"""Offline two-image regression. See deploy/README.md for the invocation."""
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

import release

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from test_support.release_environment import environment


def docker(*args, env=None):
    return subprocess.run(["docker", *args], env=env, check=True, capture_output=True, text=True).stdout.strip()


class CandidateImages(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.frontend = os.environ["ELETTRA_TEST_FRONTEND_IMAGE"]
        cls.backend = os.environ["ELETTRA_TEST_BACKEND_IMAGE"]
        cls.cpus = ",".join(map(str, sorted(os.sched_getaffinity(0))[:6]))

    def test_all_three_environments_in_candidate_images(self):
        for mode in ("development", "staging", "production"):
            for role in ("frontend", "api", "worker"):
                with self.subTest(mode=mode, role=role):
                    if role == "frontend":
                        values = {"ELETTRA_DEPLOYMENT_ENV": mode, "TURNSTILE_MODE": mode, "CARTO_API_KEY": "test",
                                  "TURNSTILE_SITE_KEY": "1x00000000000000000000AA" if mode == "development" else "synthetic-public"}
                        command = ["--entrypoint", "/docker-entrypoint.d/40-write-runtime-config.sh", self.frontend, "--check"]
                    else:
                        values = environment(mode, role)
                        command = ["--entrypoint", "python", self.backend, "-m", "scripts.check_release_config", role]
                    names = [arg for name in values for arg in ("-e", name)]
                    output = docker("run", "--rm", "--pull", "never", "--network", "none", "--cpuset-cpus", self.cpus, *names,
                                    *command, env={**os.environ, **values})
                    if role == "frontend":
                        self.assertEqual(output, "Frontend deployment configuration valid.")

    def test_normal_startup_refuses_missing_widget_configuration(self):
        api = environment("production", "api")
        del api["TURNSTILE_MODE"]
        for image, values, error in [
            (self.frontend, {"ELETTRA_DEPLOYMENT_ENV": "production", "TURNSTILE_MODE": "production",
                             "CARTO_API_KEY": "test", "API_BACKEND_URL": "http://127.0.0.1"}, "TURNSTILE_SITE_KEY"),
            (self.backend, api, "TURNSTILE_MODE is required"),
        ]:
            with self.subTest(image=image):
                names = [arg for name in values for arg in ("-e", name)]
                name = "elettra-startup-test-" + uuid4().hex[:12]
                try:
                    result = subprocess.run(["docker", "run", "--rm", "--pull", "never", "--name", name,
                                             "--network", "none", "--cpuset-cpus", self.cpus, *names, image],
                                            env={**os.environ, **values}, capture_output=True, text=True, timeout=60)
                except subprocess.TimeoutExpired:
                    docker("rm", "-f", name)
                    self.fail("The invalid configuration did not stop startup")
                self.assertNotEqual(result.returncode, 0)
                self.assertIn(error, result.stderr + result.stdout)

    def test_invalid_updates_preserve_the_serving_container(self):
        project = "elettra-config-test-" + uuid4().hex[:12]
        with tempfile.TemporaryDirectory() as temporary, patch.object(Path, "home", return_value=Path(temporary)):
            directory = Path(temporary) / ".config/elettra/development"
            directory.mkdir(parents=True)
            site = Path(temporary) / "compose.json"
            worker_login = {"PASSWORD_RECOVERY_WORKER_DATABASE_URL": "postgresql://worker@db/test"}
            services = {"web": {"image": self.frontend}, "api": {"image": self.backend},
                        "mail": {"image": self.backend, "environment": worker_login}}
            for service in services.values():
                service.update(cpuset=self.cpus, network_mode="none")
            site.write_text(json.dumps({"services": services}))
            compose = ["compose", "-p", project, "-f", str(site)]
            args = SimpleNamespace(project=project, file=[site], environment="development", frontend="web",
                                   api="api", worker="mail", frontend_image=self.frontend, backend_image=self.backend)
            frontend = {"CARTO_API_KEY": "test", "API_BACKEND_URL": "http://127.0.0.1:9005",
                        "TURNSTILE_MODE": "development", "TURNSTILE_SITE_KEY": "1x00000000000000000000AA"}
            api, worker = environment("development", "api"), environment("development", "worker")
            def write_file(name, values):
                (directory / name).write_text("".join(f"{key}='{value}'\n" for key, value in values.items()))
            write_file("frontend.env", frontend)
            write_file("backend.env", {k: v for k, v in api.items() if k.startswith(("TURNSTILE_", "APP_", "AUDIT_"))})
            write_file("recovery.env", {k: v for k, v in api.items() if k.startswith("PASSWORD_RECOVERY_")})
            smtp = {k: v for k, v in worker.items() if k.startswith("RECOVERY_")}
            write_file("smtp.env", smtp)
            try:
                args.action = "check"
                release.deploy(args)
                args.action, args.api, args.worker = "apply", None, None
                release.deploy(args)
                serving = docker(*compose, "ps", "-q", "web")
                self.assertTrue(serving)
                args.api, args.worker = "api", "mail"
                for file, values in [("smtp.env", {**smtp, "RECOVERY_SMTP_TLS": "starttls"}),
                                     ("frontend.env", {**frontend, "TURNSTILE_MODE": "staging"}),
                                     ("frontend.env", None)]:
                    with self.subTest(file=file, missing=values is None):
                        if values is None:
                            (directory / file).unlink()
                        else:
                            write_file(file, values)
                        with self.assertRaisesRegex(ValueError, file):
                            release.deploy(args)
                        self.assertEqual(docker(*compose, "ps", "-q", "web"), serving)
                        docker("exec", serving, "wget", "-q", "--spider", "http://127.0.0.1/health")
                        write_file("smtp.env", smtp)
            finally:
                docker(*compose, "down", "--remove-orphans")


if __name__ == "__main__":
    unittest.main()
