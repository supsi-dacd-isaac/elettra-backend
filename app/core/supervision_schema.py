"""Read-only preflight for 013–016, optional 017–019 and effective runtime grants."""

import json
import re

from sqlalchemy import CheckConstraint, PrimaryKeyConstraint, UniqueConstraint, text
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateIndex

from app.models import AuditEvents, AuthSessions, SupervisionState, PredictionRuns, OptimizationRuns, YearlyAnalysis, Users, SupervisionAgencyProvenance
from app.core.supervision_definitions import GUARD_FUNCTION_BODIES, LEGACY_AUDIT_ACTIONS, LEGACY_SECURITY_ACTIONS, RECOVERY_SECURITY_ACTIONS, sql_text_array
from app.core.email_verification_definitions import VERIFICATION_TABLE_NAMES
from app.core.email_verification_storage import VERIFICATION_CATALOG_SQL, verification_schema_problems
from app.core.password_recovery_definitions import RECOVERY_TABLE_NAMES
from app.core.password_recovery_storage import RECOVERY_CATALOG_SQL, recovery_schema_problems
from app.core.workspace_definitions import WORKSPACE_TABLE_NAMES
from app.core.workspace_storage import WORKSPACE_CATALOG_SQL, workspace_schema_problems


MIGRATION = "db/migrations/013_supervision_schema.sql, 014_simulation_audit_operation.sql, 015_supervision_history_floors.sql and 016_global_supervisor_storage.sql; 017_password_recovery.sql for installed/enabled recovery; 018_email_verification.sql for installed/enabled email verification; 019_personal_workspaces.sql for installed workspace expansion"
NEW_TABLES = (SupervisionState.__table__, AuthSessions.__table__, AuditEvents.__table__, SupervisionAgencyProvenance.__table__)
WORK_TABLES = (PredictionRuns.__table__, OptimizationRuns.__table__, YearlyAnalysis.__table__)
TABLE_NAMES = [table.name for table in (*NEW_TABLES, *WORK_TABLES)] + ["users", *RECOVERY_TABLE_NAMES, *VERIFICATION_TABLE_NAMES, *WORKSPACE_TABLE_NAMES]
TRIGGERS = {
    'supervision_agency_provenance': ('agency_provenance_immutable', 'reject_agency_provenance_change'),
    "audit_events": ("audit_events_immutable", "reject_audit_event_update"),
    "auth_sessions": ("auth_sessions_guard", "guard_auth_session_update"),
    "supervision_state": ("supervision_state_guard", "guard_supervision_state_update"),
    **{table.name: (table.name + "_agency_context_guard", "guard_work_agency_context") for table in WORK_TABLES},
}

# One catalogue snapshot; no runtime DDL, writes, token inspection or dependence
# on deployment role names. to_regclass keeps missing-table errors actionable.
_CATALOG = text("""
/* supervision_schema_probe */
SELECT jsonb_build_object(
  'columns', (SELECT jsonb_agg(jsonb_build_object(
      'table', c.relname, 'name', a.attname,
      'type', format_type(a.atttypid, a.atttypmod), 'nullable', NOT a.attnotnull,
      'default', pg_get_expr(d.adbin, d.adrelid)))
    FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
    JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum>0 AND NOT a.attisdropped
    LEFT JOIN pg_attrdef d ON d.adrelid=c.oid AND d.adnum=a.attnum
    WHERE n.nspname='public' AND c.relname=ANY(:tables)),
  'constraints', (SELECT jsonb_agg(jsonb_build_object(
      'table', c.relname, 'name', k.conname, 'kind', k.contype,
      'validated', k.convalidated, 'enforced', COALESCE((to_jsonb(k)->>'conenforced')::boolean,true),
      'referenced_table', CASE WHEN k.contype='f' THEN k.confrelid::regclass::text END,
      'delete_action', k.confdeltype, 'update_action', k.confupdtype, 'expression', pg_get_expr(k.conbin, k.conrelid),
      'deferrable', k.condeferrable, 'initially_deferred', k.condeferred,
      'referenced_columns', (SELECT jsonb_agg(a.attname ORDER BY p.ordinality)
          FROM unnest(k.confkey) WITH ORDINALITY p(attnum, ordinality)
          JOIN pg_attribute a ON a.attrelid=k.confrelid AND a.attnum=p.attnum),
      'columns', (SELECT jsonb_agg(a.attname ORDER BY p.ordinality)
          FROM unnest(k.conkey) WITH ORDINALITY p(attnum, ordinality)
          JOIN pg_attribute a ON a.attrelid=c.oid AND a.attnum=p.attnum)))
    FROM pg_constraint k JOIN pg_class c ON c.oid=k.conrelid
    JOIN pg_namespace n ON n.oid=c.relnamespace
    WHERE n.nspname='public' AND c.relname=ANY(:tables)),
  'indexes', (SELECT jsonb_agg(jsonb_build_object(
      'table', c.relname, 'name', ic.relname, 'valid', i.indisvalid AND i.indisready,
      'definition', pg_get_indexdef(i.indexrelid)))
    FROM pg_index i JOIN pg_class c ON c.oid=i.indrelid
    JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_class ic ON ic.oid=i.indexrelid
    WHERE n.nspname='public' AND c.relname=ANY(:tables)),
  'triggers', (SELECT jsonb_agg(jsonb_build_object(
      'table', c.relname, 'name', t.tgname, 'enabled', t.tgenabled,
      'type', t.tgtype, 'function', p.proname, 'schema', pn.nspname,
      'definer', p.prosecdef, 'arguments', t.tgnargs, 'when', t.tgqual IS NOT NULL,
      'columns', t.tgattr::text, 'body', p.prosrc, 'config', p.proconfig,
      'constraint',t.tgconstraint<>0,'deferrable',t.tgdeferrable,'initially_deferred',t.tginitdeferred,
      'owner_reachable', pg_has_role(current_user, p.proowner, 'MEMBER') OR pg_has_role(session_user, p.proowner, 'MEMBER')))
    FROM pg_trigger t JOIN pg_class c ON c.oid=t.tgrelid
    JOIN pg_namespace n ON n.oid=c.relnamespace JOIN pg_proc p ON p.oid=t.tgfoid
    JOIN pg_namespace pn ON pn.oid=p.pronamespace
    WHERE n.nspname='public' AND c.relname=ANY(:tables) AND NOT t.tgisinternal),
  'roles', (SELECT jsonb_agg(jsonb_build_object('name', rolname,
      'unsafe', rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
    FROM pg_roles WHERE rolname IN ('elettra_audit_writer','elettra_audit_maintainer')),
  'permissions', jsonb_build_object(
    'unsafe_identity', (SELECT bool_or(rolsuper OR rolcreaterole OR rolbypassrls) FROM pg_roles WHERE rolname IN (current_user, session_user)),
    'database_owner', (SELECT pg_has_role(current_user, datdba, 'MEMBER') OR pg_has_role(session_user, datdba, 'MEMBER')
        FROM pg_database WHERE datname=current_database()),
    'schema_owner', (SELECT pg_has_role(current_user, nspowner, 'MEMBER') OR pg_has_role(session_user, nspowner, 'MEMBER')
        FROM pg_namespace WHERE nspname='public'),
    'audit_owner', pg_has_role(current_user, (SELECT relowner FROM pg_class WHERE oid=to_regclass('public.audit_events')), 'MEMBER')
        OR pg_has_role(session_user, (SELECT relowner FROM pg_class WHERE oid=to_regclass('public.audit_events')), 'MEMBER'),
    'maintenance_member', pg_has_role(current_user, (SELECT oid FROM pg_roles WHERE rolname='elettra_audit_maintainer'), 'MEMBER')
        OR pg_has_role(session_user, (SELECT oid FROM pg_roles WHERE rolname='elettra_audit_maintainer'), 'MEMBER'),
    'audit_read', has_table_privilege(current_user, to_regclass('public.audit_events'), 'SELECT'),
    'audit_insert', has_table_privilege(current_user, to_regclass('public.audit_events'), 'INSERT'),
    'audit_mutate', has_table_privilege(current_user, to_regclass('public.audit_events'), 'UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
    'audit_column_update', has_any_column_privilege(current_user, to_regclass('public.audit_events'), 'UPDATE'),
    'sessions_read', has_table_privilege(current_user, to_regclass('public.auth_sessions'), 'SELECT'),
    'sessions_insert', has_table_privilege(current_user, to_regclass('public.auth_sessions'), 'INSERT'),
    'sessions_delete', has_table_privilege(current_user, to_regclass('public.auth_sessions'), 'DELETE,TRUNCATE,REFERENCES,TRIGGER'),
    'session_updates', (SELECT jsonb_object_agg(a.attname, has_column_privilege(current_user, a.attrelid, a.attnum, 'UPDATE'))
        FROM pg_attribute a WHERE a.attrelid=to_regclass('public.auth_sessions') AND a.attnum>0 AND NOT a.attisdropped),
    'provenance_read', has_table_privilege(current_user, to_regclass('public.supervision_agency_provenance'), 'SELECT'),
    'provenance_write', has_table_privilege(current_user, to_regclass('public.supervision_agency_provenance'), 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
        OR has_any_column_privilege(current_user, to_regclass('public.supervision_agency_provenance'), 'INSERT,UPDATE,REFERENCES'),
    'state_read', has_table_privilege(current_user, to_regclass('public.supervision_state'), 'SELECT'),
    'state_mutate', has_table_privilege(current_user, to_regclass('public.supervision_state'), 'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER'),
    'state_column_update', has_any_column_privilege(current_user, to_regclass('public.supervision_state'), 'UPDATE')),
  'recovery', (
""" + RECOVERY_CATALOG_SQL + """
  ),
  'verification', (
""" + VERIFICATION_CATALOG_SQL + """
  ),
  'workspace', (
""" + WORKSPACE_CATALOG_SQL + """
  )
)
""")


def _normalize(expression) -> str:
    """Ignore PostgreSQL's harmless cast/parenthesis/schema formatting only."""
    value = str(expression if expression is not None else "").lower()
    value = re.sub(r"::(?:text|character varying|integer|boolean|jsonb)\b", "", value)
    value = value.replace("public.", "").replace("using btree", "")
    value = re.sub(r"\bif not exists\b", "", value)
    return re.sub(r'[\s()"]', '', value)


def schema_problems(catalog: dict, *, runtime_writer: bool = True, password_recovery_enabled: bool = False, email_verification_enabled: bool = False) -> list[str]:
    """Compare types, defaults, checks, indexes, guards and effective privileges."""
    problems = []
    dialect = postgresql.dialect()
    columns = {(r['table'], r['name']): r for r in catalog.get('columns') or []}
    constraints = {(r['table'], r['name']): r for r in catalog.get('constraints') or []}
    indexes = {(r['table'], r['name']): r for r in catalog.get('indexes') or []}
    recovery_installed = bool((catalog.get('recovery') or {}).get('relations'))
    for table in (*NEW_TABLES, *WORK_TABLES):
        expected_columns = table.columns if table in NEW_TABLES else [
            c for c in table.columns if c.name in {'agency_id_at_creation', 'agency_name_at_creation', 'started_at', 'audit_operation_id'}
        ]
        for column in expected_columns:
            actual = columns.get((table.name, column.name))
            expected_type = str(column.type.compile(dialect=dialect)).lower().replace('varchar', 'character varying')
            if (not actual or _normalize(actual['type']) != _normalize(expected_type)
                or actual['nullable'] != column.nullable
                or _normalize(actual['default']) != _normalize(column.server_default.arg if column.server_default else None)):
                problems.append(f"column {table.name}.{column.name}")
        for constraint in table.constraints:
            if table in WORK_TABLES and constraint.name != table.name + '_agency_context_check':
                continue
            if not isinstance(constraint, (CheckConstraint, PrimaryKeyConstraint, UniqueConstraint)):
                continue
            actual = constraints.get((table.name, constraint.name))
            kind = 'c' if isinstance(constraint, CheckConstraint) else 'p' if isinstance(constraint, PrimaryKeyConstraint) else 'u'
            if not actual or not actual['validated'] or not actual.get('enforced', True) or actual['kind'] != kind:
                problems.append(f"constraint {constraint.name}")
            elif kind == 'c':
                expression = constraint.sqltext
                extra = RECOVERY_SECURITY_ACTIONS if recovery_installed else ()
                transitioned = ('users','users_initial_agency_fkey') in constraints
                if not transitioned and constraint.name == 'audit_events_action_check':
                    expression = f'action = ANY ({sql_text_array(LEGACY_AUDIT_ACTIONS + extra)})'
                elif not transitioned and constraint.name == 'audit_events_action_category_check':
                    expression = f"(category = 'security') = (action = ANY ({sql_text_array(LEGACY_SECURITY_ACTIONS + extra)}))"
                if _normalize(actual['expression']) != _normalize(expression):
                    problems.append(f"constraint definition {constraint.name}")
            elif kind != 'c' and actual['columns'] != [c.name for c in constraint.columns]:
                problems.append(f"constraint keys {constraint.name}")
        for index in table.indexes:
            if table in WORK_TABLES and index.name not in {
                table.name + '_agency_created_idx', table.name + '_audit_operation_idx',
            }:
                continue
            actual = indexes.get((table.name, index.name))
            if not actual or not actual['valid'] or _normalize(actual['definition']) != _normalize(CreateIndex(index).compile(dialect=dialect)):
                problems.append(f"index {index.name}")
    for check in (c for c in Users.__table__.constraints if isinstance(c, CheckConstraint)):
        actual = constraints.get(('users', check.name))
        if not actual or not actual['validated'] or _normalize(actual['expression']) != _normalize(check.sqltext):
            problems.append(f'constraint {check.name}')
    company = columns.get(('users', 'company_id'))
    if not company or company['nullable'] is not True or _normalize(company['type']) != 'uuid':
        problems.append('column users.company_id')
    initial_agency = constraints.get(('users', 'users_initial_agency_fkey'))
    legacy_agency = constraints.get(('users', 'users_gtfs_agencies_id_fkey'))
    foreign_key = initial_agency or legacy_agency
    if (not foreign_key or not foreign_key['validated'] or foreign_key['kind'] != 'f'
            or foreign_key['columns'] != ['company_id']
            or _normalize(foreign_key['referenced_table']) != 'gtfs_agencies'
            or (initial_agency and legacy_agency) or foreign_key['delete_action'] != ('r' if initial_agency else 'c')
            or foreign_key.get('referenced_columns') != ['id'] or foreign_key['update_action'] != 'a'):
        problems.append('foreign key users_gtfs_agencies_id_fkey')
    # Expansion accepts the legacy affiliated identity. Once explicitly installed,
    # the final cutover constraint must be validated and have its exact meaning.
    final_check = constraints.get(('users', 'users_global_supervisor_check'))
    if final_check and (not final_check['validated'] or _normalize(final_check['expression']) != _normalize("role <> 'supervisor' OR company_id IS NULL")):
        problems.append('constraint users_global_supervisor_check')
    for row in catalog.get('constraints') or []:
        if row['kind'] == 'f' and row['table'] in {t.name for t in NEW_TABLES}:
            problems.append(f"unexpected history foreign key {row['name']}")
    triggers = {(r['table'], r['name']): r for r in catalog.get('triggers') or []}
    required_triggers = [(table, *spec) for table, spec in TRIGGERS.items()] + [
        (table, table + '_audit_operation_guard', 'guard_run_audit_operation')
        for table in ('prediction_runs', 'optimization_runs')
    ]
    for table, name, function in required_triggers:
        actual = triggers.get((table, name))
        if (not actual or actual['enabled'] not in {'O', 'A'} or actual['type'] != (27 if table == 'supervision_agency_provenance' else 19)
            or actual['function'] != function or actual['schema'] != 'public'
            or actual['definer'] or actual['arguments'] or actual['when'] or actual['columns'] or (runtime_writer and actual['owner_reachable'])
            or actual['config'] != ['search_path=pg_catalog']
            or re.sub(r'\s+', '', actual['body']) != re.sub(r'\s+', '', GUARD_FUNCTION_BODIES[function])):
            problems.append(f"trigger {name}")
    roles = {r['name']: r for r in catalog.get('roles') or []}
    for name in ('elettra_audit_writer', 'elettra_audit_maintainer'):
        if name not in roles or roles[name]['unsafe']:
            problems.append(f"unprivileged group {name}")
    problems += recovery_schema_problems(catalog, enabled=password_recovery_enabled,
                                        principal='api' if runtime_writer and password_recovery_enabled else None)
    problems += verification_schema_problems(catalog, enabled=email_verification_enabled, principal='api' if email_verification_enabled and runtime_writer else None)
    problems += workspace_schema_problems(catalog)
    if not runtime_writer:
        return problems
    permissions = catalog.get('permissions') or {}
    for name in ('audit_read', 'audit_insert', 'sessions_read', 'sessions_insert', 'state_read', 'provenance_read'):
        if permissions.get(name) is not True:
            problems.append(f"runtime missing {name}")
    for name in ('unsafe_identity', 'database_owner', 'schema_owner', 'audit_owner', 'maintenance_member', 'audit_mutate', 'audit_column_update',
                 'provenance_write', 'sessions_delete', 'state_mutate', 'state_column_update'):
        if permissions.get(name) is not False:
            problems.append(f"unsafe runtime {name}")
    updates = permissions.get('session_updates') or {}
    for column in AuthSessions.__table__.columns:
        if updates.get(column.name) is not (column.name in {'last_seen_at', 'ended_at', 'end_reason'}):
            problems.append(f"runtime session update {column.name}")
    return problems


async def _validate_supervision_schema(session, *, runtime_writer: bool, password_recovery_enabled: bool = False, email_verification_enabled: bool = False) -> None:
    try:
        catalog = (await session.execute(_CATALOG, {'tables': TABLE_NAMES})).scalar_one()
        if isinstance(catalog, str):
            catalog = json.loads(catalog)
        problems = schema_problems(catalog, runtime_writer=runtime_writer, password_recovery_enabled=password_recovery_enabled, email_verification_enabled=email_verification_enabled)
        if not problems:
            state = (await session.execute(text(
                "SELECT schema_version FROM public.supervision_state WHERE id = true"
            ))).scalar_one_or_none()
            if state != 1:
                problems.append('supervision_state singleton')
    except SQLAlchemyError:
        raise RuntimeError(f"Supervision storage is unavailable. Apply {MIGRATION} and configure a restricted runtime audit writer.") from None
    if problems:
        raise RuntimeError(
            f"Supervision schema or runtime grants are missing or incomplete: {', '.join(problems)}. "
            f"Apply {MIGRATION} and configure a restricted runtime audit writer."
        )


async def validate_supervision_schema(session, *, password_recovery_enabled: bool = False, email_verification_enabled: bool = False) -> None:
    """Application preflight always enforces restricted effective privileges."""
    await _validate_supervision_schema(session, runtime_writer=True, password_recovery_enabled=password_recovery_enabled, email_verification_enabled=email_verification_enabled)


async def validate_supervision_storage(session) -> None:
    """Operator-only tooling validates storage without requiring writer grants."""
    await _validate_supervision_schema(session, runtime_writer=False)
