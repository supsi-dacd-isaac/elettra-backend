"""Read-only readiness checks for removal functions and their narrow grants."""
from functools import lru_cache
from pathlib import Path
import re

from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.core.account_security import workspace_security_installed


@lru_cache(maxsize=1)
def removal_function_bodies():
    migration = Path(__file__).resolve().parents[2] / 'db/migrations/027_workspace_removal.sql'
    source = migration.read_text()
    bodies = dict(re.findall(
        r'CREATE OR REPLACE FUNCTION public\.(\w+)\(.*?AS \$body\$(.*?)\$body\$;',
        source, re.DOTALL))
    if set(bodies) != {'ws_track_account_security', 'ws_account_security', 'ws_initial_name_scope',
                       'ws_stamp', 'ws_lock_cleanup_workspace', 'ws_removal_blockers', 'ws_remove_empty_workspace'}:
        raise RuntimeError('Workspace removal migration definitions are unavailable')
    return bodies


async def validate_workspace_removal_storage(db):
    try:
        if not await workspace_security_installed(db):
            return
        expected = removal_function_bodies()
        rows = (await db.execute(text("""
            SELECT p.proname,p.prosrc,p.prosecdef,p.proconfig,
                pg_has_role(current_user,p.proowner,'MEMBER') AS owner_reachable,
                EXISTS(SELECT FROM aclexplode(coalesce(p.proacl,acldefault('f',p.proowner))) a
                       WHERE a.grantee=0 AND a.privilege_type='EXECUTE') AS public_execute
            FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
            WHERE n.nspname='public' AND p.proname=ANY(CAST(:names AS text[]))
        """), {'names': list(expected)})).mappings().all()
        if len(rows) != len(expected) or any(
            row['prosrc'].strip() != expected[row['proname']].strip()
            or row['prosecdef'] != (row['proname'] != 'ws_stamp')
            or row['proconfig'] != ['search_path=pg_catalog']
            or row['owner_reachable'] or row['public_execute']
            for row in rows
        ):
            raise RuntimeError('Workspace removal function definitions are incomplete')
        privileges = (await db.execute(text("""
            SELECT has_function_privilege(current_user,'public.ws_account_security(uuid)','EXECUTE') AS snapshot,
                has_function_privilege(current_user,'public.ws_removal_blockers(uuid,uuid)','EXECUTE') AS eligibility,
                has_function_privilege(current_user,'public.ws_remove_empty_workspace(uuid,uuid)','EXECUTE') AS removal,
                pg_has_role(current_user,'elettra_workspace_api','MEMBER') AS api,
                has_table_privilege(current_user,'public.workspace_account_security',
                    'SELECT,INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
                OR has_any_column_privilege(current_user,'public.workspace_account_security',
                    'SELECT,INSERT,UPDATE,REFERENCES') AS direct_access
        """))).mappings().one()
        if (not privileges['snapshot'] or privileges['direct_access']
                or privileges['eligibility'] != privileges['api']
                or privileges['removal'] != privileges['api']):
            raise RuntimeError('Workspace removal service privileges are incomplete. Apply migration 028.')
    except SQLAlchemyError:
        raise RuntimeError('Workspace removal storage is unavailable. Apply migrations 027 and 028.') from None
