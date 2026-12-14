"""Host configuration regressions. Run with python -m unittest discover -s deploy."""
import json
import os
from pathlib import Path
import subprocess
import tempfile
from types import SimpleNamespace
import unittest
from unittest.mock import patch

import release


class ReleaseTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        home = Path(self.temp.name)
        # Keep the operator process environment intact while testing the real
        # Compose dotenv parser in a private directory.
        patcher = patch.object(Path, "home", return_value=home)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.directory = home / ".config/elettra/staging"
        self.directory.mkdir(parents=True)
        self.site = home / "compose.json"
        self.site.write_text(json.dumps({"services": {
            "web": {"image": "old", "environment": {"TURNSTILE_MODE": "", "CARTO_API_KEY": "${CARTO_API_KEY:-}"}},
            "api": {"image": "old"},
            "mail": {"image": "old", "environment": {"PASSWORD_RECOVERY_WORKER_DATABASE_URL": "postgresql://worker@db/app"}},
        }}))
        self.args = SimpleNamespace(environment="staging", action="apply", project="isolated-release-config",
                                    frontend="web", api="api", worker="mail", file=[self.site],
                                    frontend_image="frontend@sha256:" + "a" * 64,
                                    backend_image="backend@sha256:" + "b" * 64)
        self.roles = {"api": "api", "worker": "mail", "frontend": "web"}
        self.write("frontend.env", "TURNSTILE_MODE=staging\nTURNSTILE_SITE_KEY=public\nCARTO_API_KEY=map\nAPI_BACKEND_URL=http://api:8000\n")
        self.write("backend.env", "TURNSTILE_MODE=staging\nTURNSTILE_SECRET_KEY=private\n")
        self.write("recovery.env", "PASSWORD_RECOVERY_ENABLED=true\n")
        self.write("smtp.env", "RECOVERY_SMTP_PASSWORD='private-$value'\n")

    def write(self, name, value):
        (self.directory / name).write_text(value)

    def test_per_host_scope(self):
        (self.directory / "smtp.env").unlink()
        overlay = release.prepare(self.args, {"frontend": "web"})
        self.assertEqual(set(overlay["services"]), {"web"})
        self.assertNotIn("private", json.dumps(overlay))
        with self.assertRaisesRegex(ValueError, "smtp.env"):
            release.prepare(self.args, self.roles)

    def test_each_missing_file_identifies_the_required_path(self):
        for name in ("frontend.env", "backend.env", "recovery.env", "smtp.env"):
            with self.subTest(name=name):
                path = self.directory / name
                contents = path.read_bytes()
                path.unlink()
                with self.assertRaisesRegex(ValueError, name):
                    release.prepare(self.args, self.roles)
                path.write_bytes(contents)

    def test_unreadable_file_prevents_compose_startup(self):
        with patch.object(release.os, "access", return_value=False), patch.object(release, "compose") as runner:
            with self.assertRaisesRegex(ValueError, "frontend.env"):
                release.prepare(self.args, {"frontend": "web"})
        runner.assert_not_called()

    def test_worker_alone_receives_smtp_and_dollar_survives_compose(self):
        (self.directory / "frontend.env").unlink()
        overlay = release.prepare(self.args, {"api": "api", "worker": "mail"})
        rendered = release.compose(self.args.file, self.args.project, overlay, "config", "--format", "json", capture=True)
        services = json.loads(rendered)["services"]
        self.assertNotIn("RECOVERY_SMTP_PASSWORD", services["api"]["environment"])
        self.assertEqual(services["mail"]["environment"]["RECOVERY_SMTP_PASSWORD"],
                         release.file_values(self.directory, ["smtp.env"])["smtp.env"]["RECOVERY_SMTP_PASSWORD"])
        self.assertNotIn("TURNSTILE_SECRET_KEY", services["mail"]["environment"])

    def test_missing_required_frontend_value_fails_before_run(self):
        self.write("frontend.env", "TURNSTILE_MODE=staging")
        with self.assertRaisesRegex(ValueError, "frontend.env"):
            release.deploy(self.args)

    def test_ambient_password_cannot_fill_an_incomplete_file(self):
        self.write("smtp.env", "RECOVERY_SMTP_PASSWORD\n")
        with patch.dict(os.environ, {"RECOVERY_SMTP_PASSWORD": "outside-file"}):
            parsed = release.file_values(self.directory, ["smtp.env"])
        self.assertFalse(parsed["smtp.env"].get("RECOVERY_SMTP_PASSWORD"))

    def test_site_default_cannot_fill_a_missing_widget_secret(self):
        self.write("backend.env", "TURNSTILE_MODE=staging\n")
        model = json.loads(self.site.read_text())
        model["services"]["api"]["environment"] = {"TURNSTILE_SECRET_KEY": "old-site-value"}
        self.site.write_text(json.dumps(model))
        with self.assertRaisesRegex(ValueError, "TURNSTILE_SECRET_KEY"):
            release.prepare(self.args, self.roles)

    def test_staging_http_exception_is_scoped_to_the_private_mail_configuration(self):
        key = "ELETTRA_STAGING_HTTP_BASE_URL"
        url = "http://frontend.example:55558/elettra/"
        self.write("recovery.env", f"PASSWORD_RECOVERY_ENABLED=true\n{key}={url}\n")
        services = release.prepare(self.args, self.roles)["services"]
        self.assertEqual(services["api"]["environment"][key], url)
        self.assertEqual(services["mail"]["environment"][key], url)
        self.assertNotIn(key, services["web"]["environment"])

        self.write("recovery.env", "PASSWORD_RECOVERY_ENABLED=true\n")
        site = json.loads(self.site.read_text())
        site["services"]["api"]["environment"] = {key: url}
        self.site.write_text(json.dumps(site))
        with self.assertRaisesRegex(ValueError, key):
            release.prepare(self.args, self.roles)

    def test_requires_an_existing_service_and_an_immutable_release_image(self):
        with self.assertRaisesRegex(ValueError, "owning project"):
            release.prepare(self.args, {"frontend": "typo"})
        self.args.frontend_image = "example:latest"
        with self.assertRaisesRegex(ValueError, "immutable digest"):
            release.prepare(self.args, {"frontend": "web"})

    def test_misplaced_private_value_fails_without_echo(self):
        self.write("recovery.env", "RECOVERY_SMTP_PASSWORD=never-display")
        with self.assertRaisesRegex(ValueError, "RECOVERY_SMTP_PASSWORD does not belong in recovery.env"):
            release.deploy(self.args)

    def test_failed_last_preflight_prevents_replacement(self):
        calls = []
        def simulate(files, project, overlay, *command, capture=False):
            calls.append(command[0])
            if command[-1] == "worker":
                raise ValueError("invalid worker")
            return "Frontend deployment configuration valid."

        with patch.object(release, "prepare", return_value={}), patch.object(release, "compose", side_effect=simulate):
            with self.assertRaisesRegex(ValueError, "invalid worker"):
                release.deploy(self.args)
        self.assertEqual(calls, ["pull", "run", "run", "run"])

    def test_second_host_failure_prevents_both_activations(self):
        log = Path(self.temp.name) / "calls"
        commands = []
        for role in ("web", "api"):
            script = log.parent / role
            script.write_text(f'#!/bin/sh\necho "{role} $1" >> "{log}"\n' +
                              ("exit 1\n" if role == "api" else ""))
            script.chmod(0o700)
            commands.append(str(script))
        result = subprocess.run([Path(__file__).with_name("release-pair.sh"), *commands])
        self.assertNotEqual(result.returncode, 0)
        self.assertEqual(log.read_text().splitlines(), ["web check", "api check"])

    def test_success_checks_all_candidates_before_up(self):
        with patch.object(release, "prepare", return_value={}), patch.object(
            release, "compose", return_value="Frontend deployment configuration valid."
        ) as runner:
            release.deploy(self.args)
        self.assertEqual([call.args[3] for call in runner.call_args_list], ["pull", "run", "run", "run", "up"])


if __name__ == "__main__":
    unittest.main()
