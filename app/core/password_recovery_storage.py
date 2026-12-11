"""Read-only migration-017 catalogue/grant validation, including disabled mode."""

import json
import re

from sqlalchemy import CheckConstraint, ForeignKeyConstraint, PrimaryKeyConstraint, UniqueConstraint
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateIndex

from app.models import PasswordRecoveryJobs, PasswordResetTokens
from app.core.password_recovery_definitions import (
    GENERATION_GUARD_BODY, GUARD_BODIES, RECOVERY_ROLES, RECOVERY_TABLE_NAMES, ROLE_PERMISSIONS,
)

TABLES = (PasswordRecoveryJobs.__table__, PasswordResetTokens.__table__)
MIGRATION = 'db/migrations/017_password_recovery.sql'

# Embedded in the supervision probe: columns/checks/guards and effective grants
# are read in one SQL snapshot. Never select ciphertext, token digests or rows.
RECOVERY_CATALOG_SQL = """
WITH subjects AS (
  SELECT rolname AS scope,oid,rolname,rolcanlogin,rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls
    FROM pg_roles WHERE rolname IN ('elettra_recovery_api','elettra_recovery_worker','elettra_recovery_maintainer')
  UNION ALL
  SELECT 'current',oid,rolname,rolcanlogin,rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls
    FROM pg_roles WHERE rolname=current_user
  UNION ALL
  SELECT 'session',oid,rolname,rolcanlogin,rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls
    FROM pg_roles WHERE rolname=session_user
), relations AS (
  SELECT c.* FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relkind IN ('r','p','v','m','f')
), installed AS (
  SELECT * FROM relations WHERE relname IN ('password_recovery_jobs','password_reset_tokens')
)
SELECT jsonb_build_object(
  'relations', (SELECT jsonb_agg(jsonb_build_object('name',relname,'kind',relkind,
      'persistence',relpersistence,'rls',relrowsecurity,'force_rls',relforcerowsecurity,'rules',relhasrules)) FROM installed),
  'subjects', (SELECT jsonb_agg(jsonb_build_object('scope',s.scope,
      'unsafe',s.rolsuper OR s.rolcreatedb OR s.rolcreaterole OR s.rolreplication OR s.rolbypassrls OR
        EXISTS(SELECT 1 FROM pg_roles inherited WHERE
          (inherited.rolsuper OR inherited.rolcreatedb OR inherited.rolcreaterole OR inherited.rolreplication OR inherited.rolbypassrls)
          AND pg_has_role(s.oid,inherited.oid,'MEMBER')),
      'login',s.rolcanlogin,
      'inherits',EXISTS(SELECT 1 FROM pg_auth_members m WHERE m.member=s.oid),
      'database_owner',(SELECT pg_has_role(s.oid,datdba,'MEMBER') FROM pg_database WHERE datname=current_database()),
      'schema_owner',(SELECT pg_has_role(s.oid,nspowner,'MEMBER') FROM pg_namespace WHERE nspname='public'),
      'schema_create',has_schema_privilege(s.oid,'public','CREATE'),
      'replication_control',has_parameter_privilege(s.oid,'session_replication_role','SET'),
      'guard_owner',EXISTS(SELECT 1 FROM pg_proc p JOIN pg_namespace n ON n.oid=p.pronamespace
        WHERE n.nspname='public' AND p.proname IN ('guard_password_reset_token','guard_password_recovery_job','guard_password_recovery_generation')
          AND pg_has_role(s.oid,p.proowner,'MEMBER')),
      'schema_usage',has_schema_privilege(s.oid,'public','USAGE'))) FROM subjects s),
  'grants', (SELECT jsonb_agg(jsonb_build_object('scope',s.scope,'table',c.relname,
      'owner',pg_has_role(s.oid,c.relowner,'MEMBER'),
      'delete',has_table_privilege(s.oid,c.oid,'DELETE'),
      'unsafe',has_table_privilege(s.oid,c.oid,'TRUNCATE,REFERENCES,TRIGGER'),
      'columns',(SELECT jsonb_object_agg(a.attname,jsonb_build_object(
          'select',has_column_privilege(s.oid,c.oid,a.attnum,'SELECT'),
          'insert',has_column_privilege(s.oid,c.oid,a.attnum,'INSERT'),
          'update',has_column_privilege(s.oid,c.oid,a.attnum,'UPDATE'),
          'references',has_column_privilege(s.oid,c.oid,a.attnum,'REFERENCES')))
          FROM pg_attribute a WHERE a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped)))
    FROM subjects s CROSS JOIN relations c WHERE EXISTS(SELECT 1 FROM installed))
)
"""


def _format(value):
    """Ignore whitespace outside SQL literals, preserving boolean parentheses."""
    parts = re.split(r"('(?:[^']|'')*')", str(value if value is not None else ''))
    return ''.join(part if i % 2 else re.sub(r'\s+', '', part).lower() for i, part in enumerate(parts))


def _definition(value):
    # Type/index rendering only; checks use _format and canonical expressions.
    value = str(value if value is not None else '').replace('public.', '').replace(' USING btree ', ' ').replace(' IF NOT EXISTS ', ' ')
    return _format(value).replace('"', '')


def recovery_schema_problems(catalog, *, enabled=False, principal=None):
    """Absent 017 is valid only when disabled; partial/drifted 017 always fails."""
    recovery = catalog.get('recovery') or {}
    relations = {r['name']: r for r in recovery.get('relations') or []}
    columns = {(r['table'], r['name']): r for r in catalog.get('columns') or []}
    observed = set(relations) | {table for table, _ in columns if table in RECOVERY_TABLE_NAMES}
    if not observed:
        return ['password recovery migration 017 is required when enabled'] if enabled else []
    problems = []
    dialect = postgresql.dialect()
    constraints = {(r['table'], r['name']): r for r in catalog.get('constraints') or []}
    indexes = {(r['table'], r['name']): r for r in catalog.get('indexes') or []}
    triggers = {(r['table'], r['name']): r for r in catalog.get('triggers') or []}
    generation=columns.get(('users','password_recovery_generation'))
    guard=triggers.get(('users','users_password_recovery_generation_guard'))
    if (not generation or generation['type']!='bigint' or generation['nullable']
            or _format(generation['default'])!='0'):
        problems.append('recovery credential generation column')
    if (not guard or guard['enabled']!='O' or guard['type']!=19
            or guard['function']!='guard_password_recovery_generation' or guard['schema']!='public'
            or guard['definer'] or guard['arguments'] or guard['when'] or guard['columns']
            or guard['config']!=['search_path=pg_catalog']
            or _format(guard['body'])!=_format(GENERATION_GUARD_BODY)
            or (principal and guard['owner_reachable'])):
        problems.append('recovery credential generation trigger')
    for table in TABLES:
        relation = relations.get(table.name)
        if (not relation or relation['kind'] != 'r' or relation['persistence'] != 'p'
                or relation['rls'] or relation['force_rls'] or relation['rules']):
            problems.append(f'recovery relation {table.name}')
        if {name for parent, name in columns if parent == table.name} != set(table.columns.keys()):
            problems.append(f'recovery columns {table.name}')
        for column in table.columns:
            actual = columns.get((table.name, column.name))
            expected_type = str(column.type.compile(dialect=dialect)).lower().replace('varchar', 'character varying')
            if (not actual or _format(actual['type']) != _format(expected_type)
                    or actual['nullable'] != column.nullable
                    or _format(actual['default']) != _format(column.server_default.arg if column.server_default else None)):
                problems.append(f'recovery column {table.name}.{column.name}')
        # PG18 exposes column NOT NULL entries as contype='n'; PG16 stores
        # these in pg_attribute only. Validate their meaning, not generated names.
        declared = {name for (parent, name), row in constraints.items() if parent == table.name and row['kind'] != 'n'}
        if declared != {c.name for c in table.constraints}:
            problems.append(f'recovery constraints {table.name}')
        for (parent, name), row in constraints.items():
            if parent == table.name and row['kind'] == 'n':
                if (not row['validated'] or not row.get('enforced', True) or len(row['columns'] or []) != 1
                        or row['columns'][0] not in table.columns or table.columns[row['columns'][0]].nullable):
                    problems.append(f'recovery not-null constraint {table.name}.{name}')
        for check in table.constraints:
            actual = constraints.get((table.name, check.name))
            kind = ('c' if isinstance(check, CheckConstraint) else 'p' if isinstance(check, PrimaryKeyConstraint)
                    else 'u' if isinstance(check, UniqueConstraint) else 'f' if isinstance(check, ForeignKeyConstraint) else None)
            if not actual or not actual['validated'] or not actual.get('enforced', True) or actual['kind'] != kind:
                problems.append(f'recovery constraint {check.name}')
            elif kind == 'c':
                if _format(actual['expression']) != _format(check.sqltext):
                    problems.append(f'recovery constraint definition {check.name}')
            elif actual.get('deferrable') or actual.get('initially_deferred'):
                problems.append(f'recovery constraint timing {check.name}')
            elif actual['columns'] != [c.name for c in check.columns]:
                problems.append(f'recovery constraint keys {check.name}')
            elif kind == 'f':
                elements = list(check.elements)
                if (actual['referenced_table'].removeprefix('public.') != elements[0].column.table.name
                        or actual.get('referenced_columns') != [e.column.name for e in elements]
                        or actual['delete_action'] != 'c' or actual['update_action'] != 'a'
                        or actual.get('deferrable') or actual.get('initially_deferred')):
                    problems.append(f'recovery foreign key {check.name}')
        expected_indexes = {i.name for i in table.indexes} | {
            c.name for c in table.constraints if isinstance(c, (PrimaryKeyConstraint, UniqueConstraint))
        }
        if {name for parent, name in indexes if parent == table.name} != expected_indexes:
            problems.append(f'recovery indexes {table.name}')
        for index in table.indexes:
            actual = indexes.get((table.name, index.name))
            if (not actual or not actual['valid']
                    or _definition(actual['definition']) != _definition(CreateIndex(index).compile(dialect=dialect))):
                problems.append(f'recovery index {index.name}')
        function = 'guard_password_recovery_job' if table.name == 'password_recovery_jobs' else 'guard_password_reset_token'
        name = table.name + '_guard'
        actual = triggers.get((table.name, name))
        if (not actual or actual['enabled'] != 'O' or actual['type'] != 27 or actual['function'] != function
                or actual['schema'] != 'public' or actual['definer'] or actual['arguments'] or actual['when']
                or actual['columns'] or actual['config'] != ['search_path=pg_catalog']
                or _format(actual['body']) != _format(GUARD_BODIES[function])
                or (principal and actual['owner_reachable'])):
            problems.append(f'recovery trigger {name}')
        if {key for key in triggers if key[0] == table.name} != {(table.name, name)}:
            problems.append(f'recovery triggers {table.name}')

    subjects = {r['scope']: r for r in recovery.get('subjects') or []}
    scopes = list(RECOVERY_ROLES)
    if principal:
        if principal not in {'api', 'worker', 'maintainer'}:
            raise ValueError('Unknown password recovery database principal')
        scopes += ['current', 'session']
    grants = {(r['scope'], r['table']): r for r in recovery.get('grants') or []}
    for scope in scopes:
        subject = subjects.get(scope)
        group = scope if scope in RECOVERY_ROLES else 'elettra_recovery_' + principal
        if (not subject or subject['unsafe'] or subject['database_owner'] or subject['schema_owner']
                or subject['replication_control'] or subject['guard_owner']
                or subject['schema_create'] or not subject['schema_usage']
                or (scope in RECOVERY_ROLES and (subject['login'] or subject['inherits']))):
            problems.append(f'unsafe recovery role {scope}')
        profile = ROLE_PERMISSIONS[group]
        rows = [row for (subject_scope, _), row in grants.items() if subject_scope == scope]
        if not rows:
            problems.append(f'recovery grants {scope}')
        for row in rows:
            # The API also has existing business/audit grants, checked by the
            # supervision preflight. Worker/cleanup identities have no such need.
            if scope in {'current', 'session'} and principal == 'api' and row['table'] not in RECOVERY_TABLE_NAMES:
                continue
            expected = profile.get(row['table'], {})
            if row['owner'] or row['unsafe'] or row['delete'] is not expected.get('delete', False):
                problems.append(f'recovery grant {scope}.{row["table"]}')
            for column, privileges in (row['columns'] or {}).items():
                for operation in ('select', 'insert', 'update', 'references'):
                    allowed = expected.get(operation, ())
                    if privileges[operation] is not (allowed == '*' or column in allowed):
                        problems.append(f'recovery {operation} {scope}.{row["table"]}.{column}')
        for table in RECOVERY_TABLE_NAMES:
            if (scope, table) not in grants:
                problems.append(f'recovery grants {scope}.{table}')
    return problems


async def validate_password_recovery_storage(session, *, enabled=True, principal='worker'):
    """Worker/cleanup preflight; never create storage, grants, accounts or mail."""
    from app.core.supervision_schema import _CATALOG, TABLE_NAMES, schema_problems

    try:
        catalog = (await session.execute(_CATALOG, {'tables': TABLE_NAMES})).scalar_one()
        if isinstance(catalog, str):
            catalog = json.loads(catalog)
        problems = schema_problems(catalog, runtime_writer=False, password_recovery_enabled=enabled)
        problems += recovery_schema_problems(catalog, enabled=enabled, principal=principal if enabled else None)
    except SQLAlchemyError:
        raise RuntimeError(f'Password recovery storage is unavailable. Apply {MIGRATION} and restricted service grants.') from None
    if problems:
        raise RuntimeError(f'Password recovery storage/grants are incomplete: {", ".join(dict.fromkeys(problems))}. Apply {MIGRATION}.')

    if enabled and principal in {'api', 'worker'}:
        from app.core.workspace_removal_storage import validate_workspace_removal_storage
        await validate_workspace_removal_storage(session)
