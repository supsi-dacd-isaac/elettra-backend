"""Safety properties of the disposable runner, without starting Docker."""
import importlib.util
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

spec = importlib.util.spec_from_file_location('combined_release_runner', Path(__file__).resolve().parents[1] / 'scripts/test_combined_release.py')
runner = importlib.util.module_from_spec(spec)
spec.loader.exec_module(runner)


def test_cpu_budget_limits_all_child_processes_to_eight_allowed_cpus(monkeypatch):
    monkeypatch.setattr(runner.os, 'sched_getaffinity', lambda _: set(range(16, 40)))
    assert runner.cpu_list() == '16,17,18,19,20,21,22,23'


def test_source_snapshot_never_copies_deployment_dotenv(monkeypatch, tmp_path):
    source, target = tmp_path / 'source', tmp_path / 'target'
    source.mkdir()
    for name in ('main.py', '.env', '.env.test', 'test.env'):
        (source / name).write_text(name)
    monkeypatch.setattr(runner, 'ROOT', source)
    monkeypatch.setattr(runner, 'command', lambda *_: SimpleNamespace(stdout=b'main.py\x00.env\x00.env.test\x00test.env\x00'))
    runner.source_copy(target)
    assert [p.name for p in target.iterdir()] == ['main.py']


def test_cleanup_checks_ownership_and_preserves_foreign_containers(monkeypatch, tmp_path):
    checks = runner.IsolatedChecks.__new__(runner.IsolatedChecks)
    checks.run_id, checks.output = 'a' * 32, tmp_path
    checks.containers = ['elettra-integration-owned-abc', 'elettra-integration-foreign-def']
    checks.temporary = Mock()
    calls = []
    def command(args, **kwargs):
        calls.append(args)
        label = checks.run_id if args[1:3] == ['inspect', 'elettra-integration-owned-abc'] else 'another-run'
        return SimpleNamespace(stdout=label.encode())
    monkeypatch.setattr(runner, 'command', command)
    checks.close()
    assert ['docker', 'rm', '-f', '-v', 'elettra-integration-owned-abc'] in calls
    assert ['docker', 'rm', '-f', '-v', 'elettra-integration-foreign-def'] not in calls
    checks.temporary.cleanup.assert_called_once()


def test_containers_are_recorded_before_start_for_interrupt_cleanup(monkeypatch):
    checks = runner.IsolatedChecks.__new__(runner.IsolatedChecks)
    checks.run_id, checks.cpus, checks.containers = 'a' * 32, '16,17', []
    def command(args):
        assert checks.containers == ['elettra-integration-owned-abc']
        assert '--pull=never' in args and args[args.index('--cpuset-cpus') + 1] == '16,17'
        assert args[args.index('--label') + 1] == runner.LABEL + '=' + checks.run_id
    monkeypatch.setattr(runner, 'command', command)
    checks.start('elettra-integration-owned-abc', ['image'])
