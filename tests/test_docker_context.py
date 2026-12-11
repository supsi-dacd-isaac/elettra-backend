from pathlib import Path

from elettra_core.vecto_templates import VECTO_TEMPLATE_RELEASE


def test_docker_context_includes_locked_runtime_dependencies() -> None:
    """The image build must receive the dependency file copied by Dockerfile."""

    repository = Path(__file__).resolve().parents[1]
    rules = {
        line.strip()
        for line in (repository / ".dockerignore").read_text(encoding="utf-8").splitlines()
    }
    dockerfile = (repository / "Dockerfile").read_text(encoding="utf-8")

    assert "COPY requirements.lock" in dockerfile
    assert "!requirements.lock" in rules


def test_docker_context_includes_active_vecto_template() -> None:
    """Keep the runtime data asset in the API image allow-list."""

    repository = Path(__file__).resolve().parents[1]
    rules = {
        line.strip()
        for line in (repository / ".dockerignore").read_text(encoding="utf-8").splitlines()
    }
    filename = VECTO_TEMPLATE_RELEASE.replace("-", "_").replace(".", "_")
    relative_template = Path("elettra_core") / "data" / f"{filename}.json"

    assert f"!{relative_template.as_posix()}" in rules


def test_clean_docker_context_contains_a_non_secret_runtime_config() -> None:
    """The API image must not depend on an ignored operator config file."""

    repository = Path(__file__).resolve().parents[1]
    image_config = repository / "config" / "elettra-config.image.yaml"
    dockerfile = (repository / "Dockerfile").read_text(encoding="utf-8")
    dockerignore = (repository / ".dockerignore").read_text(encoding="utf-8")

    assert image_config.is_file()
    assert "CHANGE_ME__runtime_environment_must_override" in image_config.read_text(
        encoding="utf-8"
    )
    assert "!config/elettra-config.image.yaml" in dockerignore
    assert (
        "cp /app/config/elettra-config.image.yaml "
        "/app/config/elettra-config.docker.yaml"
    ) in dockerfile


def test_operator_commands_and_incremental_migrations_ship_without_dev_scripts():
    repository = Path(__file__).resolve().parents[1]
    rules = set((repository/'.dockerignore').read_text().splitlines())
    for directory in ('scripts', 'db', 'db/migrations', 'ops'):
        assert '!'+directory+'/' in rules
        assert directory+'/**' in rules
    for name in ('scripts/manage_supervisor.py', 'scripts/activate_session_auth.py', 'scripts/cleanup_supervision.py',
                 'scripts/password_recovery_worker.py','scripts/send_recovery_mail.py', 'scripts/email_verification_worker.py', 'scripts/workspace_preflight.py', 'scripts/workspace_backfill.py', 'scripts/workspace_visibility.py',
                 'db/migrations/012_auth_attempt_counters.sql', 'db/migrations/013_supervision_schema.sql',
                 'db/migrations/014_simulation_audit_operation.sql', 'db/migrations/015_supervision_history_floors.sql', 'db/migrations/016_global_supervisor_storage.sql',
                 'db/migrations/017_password_recovery.sql', 'db/migrations/018_email_verification.sql', 'db/migrations/019_personal_workspaces.sql', 'db/migrations/020_workspace_backfill_decisions.sql', 'db/migrations/021_workspace_operations.sql', 'db/migrations/022_workspace_simulations.sql', 'db/migrations/023_workspace_account_transition.sql', 'db/migrations/024_workspace_historical_access.sql', 'db/migrations/025_workspace_elevation_outbox.sql',
                 'db/migrations/026_gtfs_trips_route_index.sql',
                 'db/migrations/027_workspace_removal.sql', 'db/migrations/028_workspace_removal_api.sql',
                 'ops/revoke_restored_sessions.sql', 'ops/enforce_global_supervisors.sql'):
        assert (repository/name).is_file()
        assert '!'+name in rules
    assert '!scripts/**' not in rules and '!ops/**' not in rules
    assert '!ops/supervision-cleanup.env.example' not in rules


def test_compose_separates_maintenance_credentials_and_previews_by_default():
    import yaml
    repository = Path(__file__).resolve().parents[1]
    services = yaml.safe_load((repository/'docker-compose.supervision.yml').read_text())['services']
    app, maintenance = services['app'], services['supervision-maintenance']
    assert 'SUPERVISION_MAINTENANCE_DATABASE_URL' not in app['environment']
    assert 'AUDIT_HASH_KEY' in app['environment'] and 'AUDIT_HASH_KEY_VERSION' in app['environment']
    assert maintenance['profiles'] == ['supervision-maintenance']
    assert maintenance['entrypoint'] == ['python','-m','scripts.cleanup_supervision'] and maintenance['command'] == []
    assert set(maintenance['environment']) == {'SUPERVISION_MAINTENANCE_DATABASE_URL','ELETTRA_CONFIG_FILE','PYTHONDONTWRITEBYTECODE'}
    assert maintenance['read_only'] and maintenance['restart'] == 'no'
    assert all(volume.endswith(':ro') for volume in maintenance['volumes'])


def test_nonrecursive_context_directories_exclude_unlisted_children():
    repository = Path(__file__).resolve().parents[1]
    rules = (repository / ".dockerignore").read_text().splitlines()
    for directory in ("LICENSES", "docs", "simulation", "elettra_core",
                      "elettra_core/data", "config", "scripts", "db", "db/migrations", "ops"):
        parent = rules.index("!" + directory + "/")
        exclusion = rules.index(directory + "/**")
        assert exclusion == parent + 1
        assert any(rule.startswith("!" + directory + "/") for rule in rules[exclusion + 1:])
