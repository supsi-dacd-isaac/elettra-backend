#!/usr/bin/env python3
"""Run combined-release checks on disposable containers, never a deployment DB."""
from __future__ import annotations
import argparse
import importlib.metadata
import importlib.util
import json
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import tempfile
import time
import uuid
from urllib.request import urlopen
import yaml

ROOT = Path(__file__).resolve().parents[1]
LABEL = 'io.elettra.integration.run'


def command(args, *, data=None, output=None, check=True):
    result = subprocess.run([str(arg) for arg in args], input=data, stdout=output or subprocess.PIPE,
                            stderr=subprocess.STDOUT if output else subprocess.PIPE, check=False)
    if check and result.returncode:
        detail = (result.stderr or b'').decode(errors='replace')
        raise RuntimeError(f'Command failed ({result.returncode}): {args[0]}\n{detail}')
    return result


def cpu_list():
    return ','.join(str(cpu) for cpu in sorted(os.sched_getaffinity(0))[:8])


def runtime_dependencies():
    """Fail before Docker starts if the active virtualenv has drifted."""
    versions = {}
    for line in (ROOT / 'requirements.lock').read_text().splitlines():
        match = re.match(r'^([\w.-]+)(?:\[[^]]+\])?==([^\s;\\]+)', line)
        if match:
            name, expected = match.groups()
            actual = importlib.metadata.version(name)
            if actual != expected:
                raise RuntimeError(f'Synchronize the active virtualenv with requirements.lock: {name}')
            versions[name] = actual
    return versions


def source_copy(target):
    files = command(['git', '-C', ROOT, 'ls-files', '-z']).stdout.decode().split('\0')
    for name in filter(None, files):
        if Path(name).name in {'.env', 'test.env', '.env.test'}:
            continue
        original, copied = ROOT / name, target / name
        if not original.exists() and not original.is_symlink():
            continue
        copied.parent.mkdir(parents=True, exist_ok=True)
        if original.is_symlink():
            copied.symlink_to(os.readlink(original))
        else:
            shutil.copy2(original, copied)


class IsolatedChecks:
    def __init__(self, output, backend_image, frontend_image):
        versions = runtime_dependencies()
        self.run_id = uuid.uuid4().hex
        self.output = output
        self.output.mkdir(parents=True, exist_ok=False)
        self.temporary = tempfile.TemporaryDirectory(prefix='elettra-integration-')
        self.stage = Path(self.temporary.name)
        self.source = self.stage / 'backend'
        self.source.mkdir()
        source_copy(self.source)
        # New test support is also available before its first local commit.
        shutil.copy2(ROOT / 'test_support/integration_live.py', self.source / 'test_support/integration_live.py')
        shutil.copy2(ROOT / 'test_support/integration_guard.py', self.source / 'test_support/integration_guard.py')
        shutil.copy2(ROOT / 'test_support/integration_workspaces.py', self.source / 'test_support/integration_workspaces.py')
        (self.source / '.integration-run-id').write_text(self.run_id + '\n')
        # Use the active, requirements.lock-synchronized virtualenv, not the
        # older packages embedded in a previously built runtime image.
        self.dependencies = Path(importlib.util.find_spec('pytest').origin).parents[1]
        self.containers = []
        self.pg = f'elettra-integration-pg-{self.run_id[:12]}'
        self.backend_image = command(['docker', 'image', 'inspect', backend_image, '--format', '{{.Id}}']).stdout.decode().strip()
        self.frontend_image_ref = frontend_image
        self.cpus = cpu_list()
        os.sched_setaffinity(0, {int(cpu) for cpu in self.cpus.split(',')})
        versions.update({package: importlib.metadata.version(package) for package in ('pytest', 'pytest-asyncio')})
        (self.output / 'dependencies.json').write_text(json.dumps(versions, indent=2) + '\n')
        self.evidence = dict(run_id=self.run_id, backend_image=self.backend_image, cpus=self.cpus,
            backend_commit=command(['git', '-C', ROOT, 'rev-parse', 'HEAD']).stdout.decode().strip())
        self.save_evidence()

    def save_evidence(self):
        (self.output / 'run.json').write_text(json.dumps(self.evidence, indent=2) + '\n')

    def start(self, name, args):
        self.containers.append(name)
        command(['docker', 'run', '-d', '--pull=never', '--name', name, '--label', f'{LABEL}={self.run_id}',
                 '--cpuset-cpus', self.cpus, *args])

    def sql(self, statement, database='elettra'):
        return command(['docker', 'exec', '-i', self.pg, 'psql', '-U', 'admin', '-d', database, '-v', 'ON_ERROR_STOP=1', '-At'], data=statement.encode()).stdout.decode().strip()

    def database(self):
        self.start(self.pg, ['--tmpfs', '/var/lib/postgresql:rw,nosuid,nodev,size=1024m',
            '-p', '127.0.0.1::5432', '-p', '127.0.0.1::8000', '-p', '127.0.0.1::80', '-p', '127.0.0.1::8025',
            '-e', 'POSTGRES_USER=admin', '-e', 'POSTGRES_PASSWORD=admin', '-e', 'POSTGRES_DB=elettra', 'postgres:18-alpine', 'postgres',
            '-c','max_wal_size=128MB','-c','min_wal_size=32MB','-c','checkpoint_timeout=30s'])
        for _ in range(100):
            ready = command(['docker', 'exec', self.pg, 'pg_isready', '-h', '127.0.0.1', '-U', 'admin'], check=False)
            if ready.returncode == 0:
                break
            time.sleep(.1)
        else:
            raise RuntimeError('Disposable PostgreSQL did not start.')
        for database in ('elettra_auth_tests', 'elettra_supervision_tests', 'elettra_live_tests'):
            self.sql(f'CREATE DATABASE {database};')
        self.sql((self.source / 'db/elettra_schema_init.sql').read_text())
        self.sql((self.source / 'tests/ci_seed.sql').read_text())
        print('Isolated PostgreSQL 18 initialized; deployment databases are not mounted.', flush=True)

    def base_environment(self, database='elettra'):
        return {
            'ELETTRA_CONFIG_FILE': '/work/backend/config/elettra-config.image.yaml', 'ELETTRA_TEST_ENV_FILE': '/dev/null',
            'DATABASE_URL': f'postgresql+asyncpg://admin:admin@127.0.0.1:5432/{database}',
            'APP_SECRET_KEY': 'isolated-integration-jwt-key-over-32-characters',
            'AUDIT_HASH_KEY': 'separate-isolated-audit-key-over-32-characters', 'AUDIT_HASH_KEY_VERSION': 'integration-v1',
            'APP_LOG_LEVEL': 'WARNING', 'PYTHONPATH': '/test-deps:/work/backend:/home/elettra/.local/lib/python3.12/site-packages',
            'PYTHONDONTWRITEBYTECODE': '1', 'MINIO_ENDPOINT': '127.0.0.1:9000',
            'AWS_ACCESS_KEY_ID': 'integration-access', 'AWS_SECRET_ACCESS_KEY': 'integration-secret', 'MINIO_SECURE': 'false',
        }

    def python_args(self, name, environment):
        args = ['docker', 'run', '--pull=never', '--name', name, '--label', f'{LABEL}={self.run_id}',
                '--cpuset-cpus', self.cpus, '--no-healthcheck', '--network', f'container:{self.pg}', '--user', f'{os.getuid()}:{os.getgid()}',
                '-v', f'{self.source}:/work/backend', '-v', f'{self.dependencies}:/test-deps:ro',
                '-v', '/usr/bin/git:/usr/bin/git:ro', '-w', '/work/backend']
        for key, value in environment.items():
            args.extend(['-e', f'{key}={value}'])
        args.extend(['--entrypoint', 'python', self.backend_image])
        return args

    def backend_suite(self, tests=()):
        env = self.base_environment()
        env.update({'GITHUB_ACTIONS': 'true', 'ELETTRA_TESTING': '1', 'PYTEST_DISABLE_PLUGIN_AUTOLOAD': '1',
            'AUTH_COUNTER_TEST_DATABASE_URL': 'postgresql://admin:admin@127.0.0.1:5432/elettra_auth_tests',
            'SUPERVISION_TEST_DATABASE_URL': 'postgresql://admin:admin@127.0.0.1:5432/elettra_supervision_tests',
            'TEST_LOGIN_EMAIL': 'ci-release@example.com', 'TEST_LOGIN_PASSWORD': 'CI-release-gate_Str0ng!',
            'TEST_AGENCY_ID': '11111111-1111-4111-8111-111111111111'})
        name = f'elettra-integration-pytest-{self.run_id[:12]}'
        self.containers.append(name)
        with (self.output / 'backend-pytest.log').open('wb') as log:
            result = command([*self.python_args(name, env), '-m', 'pytest', '-p', 'pytest_asyncio.plugin', '-p', 'anyio.pytest_plugin', '-q', *tests], output=log, check=False)
        if result.returncode:
            raise RuntimeError(f'Backend suite failed; see {self.output / "backend-pytest.log"}')
        print(('Selected backend regressions' if tests else 'Complete backend suite') + ' passed on its isolated CI-equivalent database.', flush=True)

    def python(self, environment, arguments, log_name):
        name = f'elettra-integration-task-{uuid.uuid4().hex[:12]}'
        self.containers.append(name)
        with (self.output / log_name).open('wb') as log:
            result = command([*self.python_args(name, environment), *arguments], output=log, check=False)
        if result.returncode:
            raise RuntimeError(f'Isolated task failed; see {self.output / log_name}')

    def published_url(self, port):
        binding = command(['docker', 'port', self.pg, f'{port}/tcp']).stdout.decode().strip()
        if not binding.startswith('127.0.0.1:') or '\n' in binding:
            raise RuntimeError('Integration ports must be loopback-only.')
        return 'http://' + binding

    def live(self, frontend, *, recovery=False, workspaces=False):
        self.frontend_image = command(['docker', 'image', 'inspect', self.frontend_image_ref, '--format', '{{.Id}}']).stdout.decode().strip()
        self.evidence.update(frontend_image=self.frontend_image,
            frontend_commit=command(['git', '-C', frontend, 'rev-parse', 'HEAD']).stdout.decode().strip())
        self.save_evidence()
        self.sql((self.source / 'db/elettra_schema_init.sql').read_text(), 'elettra_live_tests')
        env = self.base_environment('elettra_live_tests')
        config = yaml.safe_load((self.source / 'config/elettra-config.image.yaml').read_text())
        # Browser scenarios share a proxy IP and run rapidly. Preserve the real
        # SQL limiter and three-failure challenge, but allow the fixture logins.
        config['personal_workspaces_enabled'] = workspaces
        config['auth_counters'] = {'login': {'ip_limit': 200, 'account_limit': 100, 'pair_limit': 100}}
        if recovery:
            import base64,secrets
            config['password_recovery'] = dict(enabled=True, mode='local',
                public_base_url=self.published_url(80)+'/elettra/',
                encryption_keys={'k1':base64.b64encode(secrets.token_bytes(32)).decode()},
                binding_keys={'b1':base64.b64encode(secrets.token_bytes(32)).decode()},
                active_encryption_key='k1',active_binding_key='b1',
                mail=dict(transport='mailpit',host='127.0.0.1',port=1025,tls='none'))
        (self.source / 'integration-config.json').write_text(json.dumps(config))
        env['ELETTRA_CONFIG_FILE'] = '/work/backend/integration-config.json'
        env.update({'ELETTRA_INTEGRATION_RUN_ID': self.run_id, 'TURNSTILE_MODE': 'local',
                    'TURNSTILE_SECRET_KEY': '1x0000000000000000000000000000000AA'})
        if recovery:env['ELETTRA_INTEGRATION_RECOVERY']='1'
        module = 'test_support.integration_workspaces' if workspaces else 'test_support.integration_live'
        self.python(env, ['-m', module], 'fixture.log')
        if recovery:
            mailpit=f'elettra-integration-mailpit-{self.run_id[:12]}'
            self.start(mailpit,['--network',f'container:{self.pg}','--read-only','--tmpfs','/tmp:rw,nosuid,nodev,size=32m',
                '--cap-drop','ALL','-e','MP_MAX_MESSAGES=100','-e','MP_MAX_AGE=1h',
                'axllent/mailpit:v1.34.0@sha256:23a2ef85bc50853ab3093645d1d64679afd8887e89da5e48a88940c172591a4e','--allowed-hosts','localhost,127.0.0.1'])
            for attempt in range(100):
                try:
                    with urlopen(self.published_url(8025)+'/api/v1/messages',timeout=1) as response:json.load(response)
                    break
                except OSError:
                    if attempt==99:raise RuntimeError('Disposable Mailpit did not become ready') from None
                    time.sleep(.1)
            worker=f'elettra-integration-recoveryworker-{self.run_id[:12]}'
            worker_env={**env,'DATABASE_URL':'postgresql+asyncpg://elettra_live_recovery_worker:integration-worker-password@127.0.0.1:5432/elettra_live_tests',
                'PASSWORD_RECOVERY_WORKER_DATABASE_URL':'postgresql+asyncpg://elettra_live_recovery_worker:integration-worker-password@127.0.0.1:5432/elettra_live_tests'}
            self.containers.append(worker)
            command([*self.python_args(worker,worker_env)[:2],'-d',*self.python_args(worker,worker_env)[2:],'-m','scripts.password_recovery_worker'])
        minio = f'elettra-integration-minio-{self.run_id[:12]}'
        self.start(minio, ['--network', f'container:{self.pg}', '--tmpfs', '/data:rw,nosuid,nodev,size=128m',
            '-e', 'MINIO_ROOT_USER=integration-access', '-e', 'MINIO_ROOT_PASSWORD=integration-secret',
            'minio/minio:RELEASE.2025-04-22T22-12-26Z-cpuv1', 'server', '/data'])
        self.python(env, ['-c', '''import time
from app.services.elevation_profiles import create_minio_client, elevation_profiles_bucket
client = create_minio_client()
for attempt in range(100):
    try:
        if not client.bucket_exists(elevation_profiles_bucket()): client.make_bucket(elevation_profiles_bucket())
        break
    except Exception:
        if attempt == 99: raise
        time.sleep(.1)
'''], 'minio-init.log')
        env['DATABASE_URL'] = 'postgresql+asyncpg://elettra_live_runtime:integration-runtime-password@127.0.0.1:5432/elettra_live_tests'
        api = f'elettra-integration-api-{self.run_id[:12]}'
        self.containers.append(api)
        command([*self.python_args(api, env)[:2], '-d', *self.python_args(api, env)[2:],
                 '-m', 'uvicorn', module + ':app', '--host', '0.0.0.0', '--port', '8000'])
        identity = self.published_url(8000) + '/api/v1/__integration__/identity'
        # Cold scientific-module imports can exceed ten seconds under the
        # shared eight-core browser budget. Keep a bounded readiness deadline.
        deadline = time.monotonic() + 60
        while time.monotonic() < deadline:
            try:
                with urlopen(identity, timeout=1) as response:
                    assert json.load(response)['run_id'] == self.run_id
                break
            except (OSError, AssertionError):
                time.sleep(.1)
        else:
            state = command(['docker', 'inspect', api, '--format', '{{json .State}}'], check=False)
            (self.output / 'api-startup-state.json').write_bytes(state.stdout)
            raise RuntimeError('Disposable API startup failed; see api.log and api-startup-state.json') from None
        dist = self.stage / 'frontend-dist'
        with (self.output / 'frontend-build.log').open('wb') as log:
            result = command(['npm', '--prefix', frontend, 'run', 'build:local', '--', '--outDir', dist, '--emptyOutDir'], output=log, check=False)
        if result.returncode:
            raise RuntimeError('Frontend build failed; see frontend-build.log')
        web = f'elettra-integration-web-{self.run_id[:12]}'
        runtime_script = self.stage / '40-write-runtime-config.sh'
        shutil.copy2(frontend / 'docker/40-write-runtime-config.sh', runtime_script)
        runtime_script.chmod(0o755)  # Match Dockerfile COPY --chmod=755.
        self.start(web, ['--network', f'container:{self.pg}', '-e', 'API_BACKEND_URL=http://127.0.0.1:8000', '-e', 'ESC=$',
            '-e', f'PERSONAL_WORKSPACES_ENABLED={str(workspaces).lower()}',
            '-e', 'CARTO_API_KEY=integration-public-placeholder', '-e', 'TURNSTILE_MODE=local', '-e', 'TURNSTILE_SITE_KEY=1x00000000000000000000AA',
            '-v', f'{dist}:/usr/share/nginx/html/elettra',
            '-v', f'{frontend / "docker/nginx.conf.template"}:/etc/nginx/templates/default.conf.template:ro',
            '-v', f'{runtime_script}:/docker-entrypoint.d/40-write-runtime-config.sh:ro', self.frontend_image])
        base_url = self.published_url(80)
        for attempt in range(100):
            try:
                with urlopen(base_url + '/api/v1/__integration__/identity', timeout=1) as response:
                    assert json.load(response)['run_id'] == self.run_id
                break
            except (OSError, AssertionError):
                if attempt == 99:
                    raise RuntimeError('Disposable frontend proxy startup failed; see web.log') from None
                time.sleep(.1)
        fixture = json.loads((self.source / 'integration-fixture.json').read_text())
        fixture.update(base_url=base_url, pg_container=self.pg)
        if recovery:fixture.update(recovery=True,mailpit_url=self.published_url(8025))
        manifest = self.stage / 'manifest.json'
        manifest.write_text(json.dumps(fixture, indent=2) + '\n')
        print('Real API startup, restricted DB role, MinIO and compiled frontend are ready.', flush=True)
        live_env = {**os.environ, 'ELETTRA_INTEGRATION_MANIFEST': str(manifest), 'ELETTRA_INTEGRATION_RUN_ID': self.run_id,
                    'ELETTRA_INTEGRATION_RESULTS': str(self.output / 'browser-results')}
        with (self.output / 'browser.log').open('wb') as log:
            result = subprocess.run(['npm', '--prefix', str(frontend), 'run', 'test:integration', *(['--','tests/integration/password-recovery.spec.js'] if recovery else ['--','tests/integration/workspace-removal.spec.js' if workspaces else 'tests/integration/combined-release.spec.js'])],
                                    env=live_env, stdout=log, stderr=subprocess.STDOUT, check=False)
        if result.returncode:
            raise RuntimeError(f'Live integration failed; see {self.output / "browser.log"}')
        if recovery:
            with urlopen(self.published_url(8025)+'/api/v1/messages',timeout=5) as response:
                messages=json.load(response)['messages']
            if len(messages)!=8 or not all(to['Address'].endswith('@integration.example.com') for row in messages for to in row['To']):
                raise RuntimeError('Unexpected disposable recovery mail count or recipient')
            self.evidence['recovery_mail']={'messages':len(messages),'synthetic_recipients_only':True,'transport':'mailpit','institutional_credentials_used':False}
            self.save_evidence()
        print('Desktop and mobile integration passed against real API and SQL storage.', flush=True)

    def close(self):
        for name in reversed(self.containers):
            try:
                owner = command(['docker', 'inspect', name, '--format', '{{index .Config.Labels "' + LABEL + '"}}'], check=False)
                if owner.stdout.decode().strip() == self.run_id:
                    with (self.output / (name.split('-')[2] + '.log')).open('wb') as log:
                        command(['docker', 'logs', name], output=log, check=False)
                    command(['docker', 'rm', '-f', '-v', name], check=False)
            except OSError:
                pass
        self.temporary.cleanup()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backend-image', default='ghcr.io/supsi-dacd-isaac/elettra-backend')
    parser.add_argument('--frontend-image', default='nginx:alpine')
    parser.add_argument('--frontend', type=Path, default=ROOT.parent / 'frontend')
    parser.add_argument('--suite', choices=('backend', 'live', 'recovery', 'workspaces', 'all'), default='all')
    parser.add_argument('--output', type=Path, default=Path('/tmp') / f'elettra-integration-results-{uuid.uuid4().hex[:12]}')
    parser.add_argument('--backend-test', action='append', default=[], help='Run selected repository tests in the same disposable CI database instead of the full backend suite.')
    args = parser.parse_args()
    if args.backend_test and args.suite != 'backend':
        parser.error('--backend-test requires --suite backend')
    for spec in args.backend_test:
        path = (ROOT / spec.split('::', 1)[0]).resolve()
        if not path.is_relative_to(ROOT / 'tests') or path.suffix != '.py' or not path.is_file():
            parser.error('--backend-test accepts existing Python files under tests/')
    checks = IsolatedChecks(args.output.resolve(), args.backend_image, args.frontend_image)
    print(f'Integration evidence: {checks.output}', flush=True)
    def interrupted(signum, frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    try:
        checks.database()
        if args.suite in ('backend', 'all'):
            checks.backend_suite(args.backend_test)
        if args.suite in ('live', 'recovery', 'workspaces', 'all'):
            checks.live(args.frontend.resolve(),recovery=args.suite=='recovery',workspaces=args.suite=='workspaces')
    finally:
        checks.close()


if __name__ == '__main__':
    main()
