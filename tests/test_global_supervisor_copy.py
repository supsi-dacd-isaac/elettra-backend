"""Offline target guards for the restore-only migration proof."""
from copy import deepcopy

import pytest

from scripts.test_global_supervisor_copy import LABEL, require_owned_container, require_owned_target, postgres_data_path
from test_support.database_preservation import assert_database_preserved, identifier


def target():
    return {'Name':'/elettra-global-copy-token','Config':{'Labels':{LABEL:'token'}},
            'NetworkSettings':{'Ports':{'5432/tcp':[{'HostIp':'127.0.0.1','HostPort':'12345'}]}}}


def test_copy_target_is_owned_and_loopback_only():
    assert require_owned_target(target(),'token')==12345


@pytest.mark.parametrize('damage', ['label','name','address','extra_port'])
def test_other_containers_or_nonloopback_bindings_are_refused(damage):
    state=target()
    if damage=='label':state['Config']['Labels'][LABEL]='someone-else'
    if damage=='name':state['Name']='/elettra-local-db'
    if damage=='address':state['NetworkSettings']['Ports']['5432/tcp'][0]['HostIp']='0.0.0.0'
    if damage=='extra_port':state['NetworkSettings']['Ports']['5432/tcp'].append({'HostIp':'127.0.0.1','HostPort':'5432'})
    with pytest.raises(ValueError):require_owned_target(state,'token')


def test_cleanup_ownership_does_not_depend_on_a_running_port():
    state=target();state['NetworkSettings']['Ports']={}
    require_owned_container(state,'token')


def test_identifier_quoting_is_not_sql_interpolation():
    assert identifier('schema"; secret')=='"schema""; secret"'


@pytest.mark.parametrize('change',['value','missing_table','new_table','sequence','foreign_key','large_object'])
def test_preservation_refuses_unexpected_changes_even_when_row_counts_match(change):
    before={'tables':{'public.work':{'columns':[],'rows':1,'bytes':20,'sha256':'original'}},
            'sequences':{},'foreign_keys':[],'large_object_metadata':{},'large_object_pages':{}}
    after=deepcopy(before)
    if change=='value':after['tables']['public.work']['sha256']='changed'
    if change=='missing_table':after['tables'].clear()
    if change=='new_table':after['tables']['public.unexplained']={'rows':0}
    if change=='sequence':after['sequences']['id']=2
    if change=='foreign_key':after['foreign_keys']=['changed']
    if change=='large_object':after['large_object_pages']['sha256']='changed'
    with pytest.raises(AssertionError):assert_database_preserved(before,after)


@pytest.mark.parametrize('image,path', [('postgres:16-alpine','/var/lib/postgresql/data'),('postgres:18-alpine','/var/lib/postgresql')])
def test_backup_copy_mounts_the_actual_image_volume_without_anonymous_data(image,path):
    assert postgres_data_path(image)==path


def test_unreviewed_backup_copy_image_is_refused():
    with pytest.raises(ValueError):postgres_data_path('postgres:latest')


def test_existing_evidence_directory_is_not_overwritten_and_errors_do_not_echo_private_paths(tmp_path):
    import os
    from pathlib import Path
    import subprocess
    import sys
    backup=tmp_path/'private-backup-canary.dump';backup.write_bytes(b'private-backup-data-canary')
    sentinel=tmp_path/'keep.txt';sentinel.write_text('preserve')
    env=os.environ.copy();env['DATABASE_URL']='postgresql://private-source-canary@remote.invalid/elettra'
    script=Path(__file__).resolve().parents[1]/'scripts/test_global_supervisor_copy.py'
    result=subprocess.run([sys.executable,str(script),'--backup',str(backup),'--output',str(tmp_path)],env=env,capture_output=True,text=True,timeout=20)
    assert result.returncode==1 and sentinel.read_text()=='preserve'
    assert 'private-backup' not in result.stdout+result.stderr
    assert 'private-source-canary' not in result.stdout+result.stderr


def test_finalization_requires_an_explicit_copied_target_before_creating_evidence(tmp_path):
    from pathlib import Path
    import subprocess
    import sys
    output = tmp_path/'new-evidence'
    script = Path(__file__).resolve().parents[1]/'scripts/test_global_supervisor_copy.py'
    result = subprocess.run([sys.executable, str(script), '--backup', str(tmp_path/'absent.dump'),
                             '--output', str(output), '--enforce-global'], capture_output=True, text=True, timeout=20)
    assert result.returncode == 2
    assert '--enforce-global requires an explicit --convert-user' in result.stderr
    assert not output.exists()
