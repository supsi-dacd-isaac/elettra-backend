#!/usr/bin/env python3
"""Restore an explicit backup and prove migration 016 preserves all typed rows.

Never connects to a deployment DB: the only target is an owned disposable Docker
container created here. Private data stays in its volume; evidence contains hashes.
"""
import argparse
import asyncio
import json
from hashlib import sha256
import os
from pathlib import Path
import secrets
import signal
import subprocess
import sys
import time
import traceback
from uuid import UUID, uuid4

import asyncpg

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from test_support.database_preservation import database_snapshot, assert_database_preserved

LABEL = 'io.elettra.global-schema-copy'
DATABASE = 'elettra_global_supervisor_copy'


def command(args, *, data=None, output=None):
    result = subprocess.run(args, input=data, stdout=output or subprocess.PIPE, stderr=subprocess.PIPE)
    if result.returncode:
        raise RuntimeError('Isolated copy command failed; source database was not modified: ' + args[0])
    return result.stdout


def postgres_data_path(image):
    paths = {'postgres:16-alpine': '/var/lib/postgresql/data',
             'postgres:18-alpine': '/var/lib/postgresql'}
    if image not in paths:
        raise ValueError('Use the reviewed cached PostgreSQL image.')
    return paths[image]


def require_owned_container(inspected, run_id):
    if (inspected.get('Config', {}).get('Labels', {}).get(LABEL) != run_id
            or inspected.get('Name') != '/elettra-global-copy-' + run_id):
        raise ValueError('Copy verification accepts only its own disposable container.')


def require_owned_target(inspected, run_id):
    require_owned_container(inspected, run_id)
    bindings = inspected['NetworkSettings']['Ports']['5432/tcp']
    if len(bindings) != 1 or bindings[0]['HostIp'] != '127.0.0.1':
        raise ValueError('The disposable target must expose one loopback-only port.')
    return int(bindings[0]['HostPort'])


async def compare(port, password, output, convert_user=None, enforce_global=False):
    migration_sql = (ROOT/'db/migrations/016_global_supervisor_storage.sql').read_text()
    c = await asyncpg.connect(host='127.0.0.1', port=port, user='copy_owner', password=password, database=DATABASE)
    try:
        if await c.fetchval('SELECT current_database()') != DATABASE:
            raise ValueError('Unexpected target database.')
        print('Restored copy ready; hashing every original table.', flush=True)
        async with c.transaction(isolation='repeatable_read', readonly=True):
            before = await database_snapshot(c, progress=lambda name, rows: print(f'Baseline {name}: {rows} rows', flush=True))
        (output/'before.json').write_text(json.dumps(before, indent=2, default=str)+'\n')
        await c.execute(migration_sql)
        async with c.transaction(isolation='repeatable_read', readonly=True):
            after = await database_snapshot(c, projection=before)
        added = {'public.supervision_agency_provenance'} - set(before['tables'])
        (output/'after.json').write_text(json.dumps(after, indent=2, default=str)+'\n')
        assert_database_preserved(before, after, new_empty_tables=added)
        role_added = all(column['name'] != 'role_at_login' for column in before['tables']['public.auth_sessions']['columns'])
        if role_added and await c.fetchval('SELECT count(*) FROM public.auth_sessions WHERE role_at_login IS NOT NULL'):
            raise AssertionError('Historical session roles were backfilled.')
        print('All original typed rows, foreign keys, sequences and large objects preserved; checking repeatability.', flush=True)
        await c.execute(migration_sql)
        async with c.transaction(isolation='repeatable_read', readonly=True):
            repeated = await database_snapshot(c, projection=after)
        assert_database_preserved(after, repeated)
        if role_added and await c.fetchval('SELECT count(*) FROM public.auth_sessions WHERE role_at_login IS NOT NULL'):
            raise AssertionError('Repeated migration backfilled historical session roles.')
        report={'migration':'016_global_supervisor_storage.sql','migration_sha256':sha256(migration_sql.encode()).hexdigest(),'tables_preserved':len(before['tables']),
                'rows_preserved':sum(t['rows'] for t in before['tables'].values()),'all_typed_contents_match':True,
                'foreign_keys_sequences_large_objects_match':True,'provenance_backfill':False,'idempotent':True,
                'deployment_database_modified':False}
        (output/'verification.json').write_text(json.dumps(report,indent=2)+'\n')
        print(json.dumps(report), flush=True)
        if convert_user is not None:
            from sqlalchemy.engine import URL
            from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine
            from test_support.supervisor_transition_preservation import prove_conversion
            engine = create_async_engine(URL.create('postgresql+asyncpg', username='copy_owner',
                password=password, host='127.0.0.1', port=port, database=DATABASE), echo=False)
            try:
                result = await prove_conversion(c, async_sessionmaker(engine, expire_on_commit=False), convert_user, output)
                print(json.dumps(result), flush=True)
                if enforce_global:
                    baseline = json.loads((output/'conversion-after.json').read_text())
                    final_sql = "SET elettra.global_supervisors_ack='enforce-global-supervisors';\n" + (ROOT/'ops/enforce_global_supervisors.sql').read_text()
                    await c.execute(final_sql)
                    await c.execute(final_sql)
                    assert_database_preserved(baseline, await database_snapshot(c))
                    if not await c.fetchval("SELECT convalidated FROM pg_constraint WHERE conrelid='public.users'::regclass AND conname='users_global_supervisor_check'"):
                        raise AssertionError('Final supervisor constraint is not validated.')
                    final_report = {'all_tables_preserved': True, 'final_constraint_validated': True,
                                    'idempotent': True, 'deployment_database_modified': False}
                    (output/'finalization-verification.json').write_text(json.dumps(final_report, indent=2)+'\n')
                    print(json.dumps(final_report), flush=True)
            finally:
                await engine.dispose()
    finally:
        await c.close()


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--backup', type=Path, required=True)
    parser.add_argument('--output', type=Path, required=True)
    parser.add_argument('--postgres-image', choices=['postgres:16-alpine','postgres:18-alpine'], default='postgres:18-alpine')
    parser.add_argument('--convert-user', type=UUID, help='Also prove the operator conversion of this exact user in the isolated copy only.')
    parser.add_argument('--enforce-global', action='store_true', help='After copied-user conversion, prove final constraint enforcement and repeatability.')
    args=parser.parse_args()
    if args.enforce_global and args.convert_user is None:
        parser.error('--enforce-global requires an explicit --convert-user in the isolated copy.')
    if not args.backup.is_file(): parser.error('An existing protected PostgreSQL custom backup is required.')
    args.output.mkdir(parents=True,mode=0o700,exist_ok=False)
    os.umask(0o077)
    cpus=','.join(map(str,sorted(os.sched_getaffinity(0))[:8])); os.sched_setaffinity(0,{int(c) for c in cpus.split(',')})
    def interrupted(_signal, _frame):
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, interrupted)
    signal.signal(signal.SIGINT, interrupted)
    run_id=uuid4().hex[:12]; name='elettra-global-copy-'+run_id; volume=name+'-data'; password=secrets.token_urlsafe(32)
    volume_created=False; container_attempted=False
    try:
        command(['docker','volume','create','--label',LABEL+'='+run_id,volume]); volume_created=True
        container_attempted=True
        command(['docker','run','-d','--pull=never','--name',name,'--label',LABEL+'='+run_id,'--cpuset-cpus',cpus,
                 '-p','127.0.0.1::5432','-v',volume+':'+postgres_data_path(args.postgres_image),
                 '-e','POSTGRES_USER=copy_owner','-e','POSTGRES_PASSWORD='+password,'-e','POSTGRES_DB='+DATABASE,args.postgres_image]);
        for _ in range(100):
            result=subprocess.run(['docker','exec',name,'pg_isready','-h','127.0.0.1','-U','copy_owner','-d',DATABASE],capture_output=True)
            if result.returncode==0: break
            time.sleep(.1)
        else: raise RuntimeError('Isolated PostgreSQL did not start.')
        inspected=json.loads(command(['docker','inspect',name]))[0]; port=require_owned_target(inspected,run_id)
        command(['docker','exec',name,'psql','-U','copy_owner','-d',DATABASE,'-v','ON_ERROR_STOP=1','-c',
                 'CREATE ROLE elettra_audit_writer NOLOGIN; CREATE ROLE elettra_audit_maintainer NOLOGIN;'])
        print('Restoring protected backup into owned isolated PostgreSQL; no source connection is used.',flush=True)
        with args.backup.open('rb') as backup, (args.output/'restore.log').open('wb') as log:
            result=subprocess.run(['docker','exec','-i',name,'pg_restore','--exit-on-error','--no-owner','--no-acl','-U','copy_owner','-d',DATABASE],stdin=backup,stdout=log,stderr=log)
        if result.returncode: raise RuntimeError('Backup restore failed; inspect protected restore.log. No migration was applied.')
        asyncio.run(compare(port,password,args.output,args.convert_user,args.enforce_global))
    except Exception:
        # Driver/CHECK errors can contain private row values. Keep diagnostics
        # only in the newly owned protected evidence directory.
        (args.output/'failure.private.log').write_text(traceback.format_exc())
        raise
    finally:
        if container_attempted:
            inspected=subprocess.run(['docker','inspect',name],capture_output=True)
            if inspected.returncode==0:
                require_owned_container(json.loads(inspected.stdout)[0],run_id)
                command(['docker','rm','-f','-v',name])
        if volume_created:
            inspected=json.loads(command(['docker','volume','inspect',volume]))[0]
            if inspected.get('Labels',{}).get(LABEL)!=run_id: raise RuntimeError('Refusing to remove an unowned volume.')
            command(['docker','volume','rm',volume])


if __name__=='__main__':
    try:
        main()
    except Exception:
        print('Isolated migration proof failed; inspect protected evidence. No deployment database was modified.', file=sys.stderr)
        raise SystemExit(1) from None
