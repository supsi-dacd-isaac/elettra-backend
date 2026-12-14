#!/usr/bin/env python3
"""Validate and activate pinned ELETTRA images in the site's owning Compose project."""
import argparse
import json
import os
from pathlib import Path
import re
import subprocess
import sys


ROLE_FILES = {"frontend": ("frontend.env",), "api": ("backend.env", "recovery.env"),
              "worker": ("recovery.env", "smtp.env")}
MANAGED_PREFIXES = ("TURNSTILE_", "RECOVERY_SMTP_", "PASSWORD_RECOVERY_")
# The restricted database login belongs to the site's worker service.
SERVICE_DATABASES = {"PASSWORD_RECOVERY_WORKER_DATABASE_URL", "PASSWORD_RECOVERY_MAINTENANCE_DATABASE_URL"}


def compose(files, project, overlay, *command, capture=False, base_only=False):
    args = ["docker", "compose", "-p", project]
    for path in files:
        args.extend(["-f", str(path)])
    if not base_only:
        args.extend(["-f", "-"])
    if command[0] == "config":
        args.extend(["--profile", "*"])
    args.extend(command)
    # The existing frontend Compose files also interpolate this required public
    # value while parsing the base file, before applying our runtime overrides.
    if files:
        process_env = os.environ.copy()
    else:
        # A bare name in a private file must never inherit an operator's exported
        # credential or the working directory's project .env.
        process_env = {k: os.environ[k] for k in ("HOME", "PATH", "DOCKER_CONFIG") if k in os.environ}
        args[2:2] = ["--env-file", os.devnull]
    for service in overlay["services"].values():
        public_key = service.get("environment", {}).get("CARTO_API_KEY")
        if public_key:
            process_env["CARTO_API_KEY"] = public_key
    # A malformed private dotenv file may appear verbatim in Compose errors.
    # Never stream diagnostics from parsing the model or dump expanded JSON.
    result = subprocess.run(args, input=json.dumps(overlay), capture_output=True, text=True, env=process_env)
    if result.returncode:
        detail = ""
        if command[0] == "run":
            variables = sorted(set(re.findall(r"\b(?:TURNSTILE|RECOVERY|PASSWORD_RECOVERY|AUDIT|APP|CARTO|ELETTRA)_[A-Z_]+\b", result.stderr)))
            detail = " (check " + ", ".join(variables) + ")" if variables else ""
        raise ValueError(f"Compose {command[0]} failed for project {project}{detail}")
    return result.stdout if capture else None


def file_values(directory, names):
    values = {}
    for name in names:
        path = directory / name
        if not path.is_file() or not os.access(path, os.R_OK):
            raise ValueError(f"{path} must be a readable file")
        model = {"services": {"settings": {"image": "unused", "env_file": [str(path)]}}}
        try:
            rendered = compose([], "elettra-config-check", model, "config", "--format", "json", capture=True)
        except ValueError:
            raise ValueError(f"Cannot read Compose variables from {path}") from None
        values[name] = json.loads(rendered)["services"]["settings"].get("environment", {})
    return values


def belongs_to(name, file):
    if name == "ELETTRA_STAGING_HTTP_BASE_URL":
        return file == "recovery.env"
    if name in SERVICE_DATABASES or name == "ELETTRA_DEPLOYMENT_ENV":
        return False
    if file == "frontend.env":
        return name in {"TURNSTILE_MODE", "TURNSTILE_SITE_KEY", "CARTO_API_KEY", "API_BACKEND_URL",
                        "PERSONAL_WORKSPACES_ENABLED"}
    if file == "backend.env":
        return not name.startswith(("PASSWORD_RECOVERY_", "RECOVERY_SMTP_")) and name not in {
            "TURNSTILE_SITE_KEY", "RECOVERY_MAIL_TRANSPORT"}
    if file == "smtp.env":
        return name.startswith("RECOVERY_SMTP_") or name == "RECOVERY_MAIL_TRANSPORT"
    return name.startswith("PASSWORD_RECOVERY_")


def prepare(args, roles):
    directory = Path.home() / ".config" / "elettra" / args.environment
    files = file_values(directory, dict.fromkeys(name for role in roles for name in ROLE_FILES[role]))
    services = {}
    expected = {}
    for role, service in roles.items():
        selected = ROLE_FILES[role]
        env = {}
        for name in selected:
            for key, value in files[name].items():
                if not belongs_to(key, name):
                    raise ValueError(f"{key} does not belong in {name}")
                env[key] = value
        if role == "frontend":
            for key in ("CARTO_API_KEY", "API_BACKEND_URL", "TURNSTILE_MODE", "TURNSTILE_SITE_KEY"):
                if not (env.get(key) or "").strip():
                    raise ValueError(f"{key} is required in frontend.env")
        image = args.frontend_image if role == "frontend" else args.backend_image
        if not image or (args.environment != "development" and not re.fullmatch(r"[^\s@]+@sha256:[a-f0-9]{64}", image)):
            raise ValueError(f"Specify the candidate {role} image (immutable digest in staging/production)")
        services[service] = {"image": image,
                             "environment": {"ELETTRA_DEPLOYMENT_ENV": args.environment}}
        if role == "worker":
            services[service].update(entrypoint=["python", "-m", "scripts.password_recovery_worker"],
                                     command=[], healthcheck={"disable": True})
        expected[service] = env
        # Pin the parsed file contents for both check and activation. Environment
        # also takes precedence over older values in the owning service.
        # Compose config has already escaped literal dollars for reuse as Compose input.
        for key, value in env.items():
            if value is None:
                raise ValueError(f"Assign an explicit value to {key} in {', '.join(selected)}")
            services[service]["environment"][key] = value
    overlay = {"services": services}
    owned = compose(args.file, args.project, overlay, "config", "--services", capture=True, base_only=True)
    for service in services:
        if service not in owned.splitlines():
            raise ValueError(f"{service} must be defined in the owning project {args.project}")
    rendered = compose(args.file, args.project, overlay, "config", "--format", "json", capture=True)
    actual = json.loads(rendered)["services"]
    for role, service in roles.items():
        env = actual[service].get("environment", {})
        if role == "worker" and not env.get("PASSWORD_RECOVERY_WORKER_DATABASE_URL"):
            raise ValueError("Set PASSWORD_RECOVERY_WORKER_DATABASE_URL on the worker service")

        for key in set(env) | set(expected[service]):
            if key in SERVICE_DATABASES:
                if role != "worker" or key != "PASSWORD_RECOVERY_WORKER_DATABASE_URL":
                    raise ValueError(f"{key} must be scoped to its dedicated service")
            elif (key in expected[service] or key.startswith(MANAGED_PREFIXES)
                  or key in {"RECOVERY_MAIL_TRANSPORT", "ELETTRA_STAGING_HTTP_BASE_URL"}):
                if key not in expected[service] or env.get(key) != expected[service][key]:
                    raise ValueError(f"{service}: set {key} only through the private configuration files")
    return overlay


def deploy(args):
    roles = {key: getattr(args, key) for key in ROLE_FILES if getattr(args, key)}
    if not roles or ("api" in roles) != ("worker" in roles) or len(set(roles.values())) != len(roles):
        raise ValueError("Select --frontend and/or both --api and --worker with distinct service names")
    overlay = prepare(args, roles)

    def run(*command, capture=False):
        return compose(args.file, args.project, overlay, *command, capture=capture)

    if args.environment != "development":
        run("pull", *roles.values())
    for role, service in roles.items():
        command = ["run", "-T", "--rm", "--no-deps"]
        try:
            if role == "frontend":
                output = run(*command, "-e", "RUNTIME_CONFIG_PATH=/dev/null", "--entrypoint",
                             "/docker-entrypoint.d/40-write-runtime-config.sh", service, "--check", capture=True)
                if output.strip() != "Frontend deployment configuration valid.":
                    raise ValueError("The candidate frontend lacks the release configuration check")
            else:
                run(*command, "--entrypoint", "python", service, "-m", "scripts.check_release_config", role)
        except ValueError as error:
            raise ValueError(f"{service} ({', '.join(ROLE_FILES[role])}): {error}") from None
    print(f"Configuration verified for {', '.join(roles.values())} ({args.environment}).", flush=True)
    if args.action == "apply":
        run("up", "-d", "--wait", "--no-deps", "--no-build", "--pull", "never", *roles.values())


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=("check", "apply"))
    parser.add_argument("environment", choices=("development", "local", "staging", "production"))
    parser.add_argument("-f", "--file", action="append", required=True, help="Owning Compose file, in merge order")
    parser.add_argument("-p", "--project", required=True, help="Existing Compose project name")
    for role in ROLE_FILES:
        parser.add_argument("--" + role, metavar="SERVICE", help=f"Owning {role} service name")
    parser.add_argument("--frontend-image")
    parser.add_argument("--backend-image")
    args = parser.parse_args()
    if args.environment == "local":
        args.environment = "development"
    # Also satisfy image references interpolated by the site's own Compose files.
    if args.frontend_image:
        os.environ["ELETTRA_FRONTEND_IMAGE"] = args.frontend_image
    if args.backend_image:
        os.environ["ELETTRA_BACKEND_IMAGE"] = args.backend_image
    try:
        deploy(args)
    except (OSError, ValueError) as error:
        sys.exit(str(error))


if __name__ == "__main__":
    main()
