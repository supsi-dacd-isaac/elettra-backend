"""Reject deployment configuration before importing the live test application."""
from pathlib import Path
import re
from urllib.parse import urlparse


def validate_context(environment, marker: Path):
    run_id = environment.get('ELETTRA_INTEGRATION_RUN_ID', '')
    if not re.fullmatch('[0-9a-f]{32}', run_id) or not marker.is_file() or marker.read_text().strip() != run_id:
        raise RuntimeError('A matching disposable integration marker is required.')
    url = urlparse(environment.get('DATABASE_URL', ''))
    allowed = {('admin', 'admin'), ('elettra_live_runtime', 'integration-runtime-password')}
    if (url.scheme != 'postgresql+asyncpg' or url.hostname != '127.0.0.1' or url.port != 5432
            or url.path != '/elettra_live_tests' or (url.username, url.password) not in allowed or url.query or url.fragment):
        raise RuntimeError('Live test support accepts only its isolated loopback database.')
    return run_id
