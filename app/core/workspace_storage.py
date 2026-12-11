"""Optional expansion catalogue/roles; no runtime DDL or workspace activation."""
import json
from sqlalchemy import CheckConstraint, ForeignKeyConstraint, PrimaryKeyConstraint, UniqueConstraint, select
from sqlalchemy.dialects import postgresql
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.schema import CreateIndex
from app.models import PersonalWorkspaces, WorkspaceResourceLinks, PersonalWorkspacePreferences, WorkspaceSchemaState
from app.core.workspace_definitions import WORKSPACE_TABLE_NAMES, WORKSPACE_ROLES, ROLE_PERMISSIONS, GUARDS, TRIGGERS, CHECKS
from app.core.password_recovery_storage import _format, _definition
TABLES=tuple(m.__table__ for m in (PersonalWorkspaces,WorkspaceResourceLinks,PersonalWorkspacePreferences,WorkspaceSchemaState))
MIGRATION='db/migrations/019_personal_workspaces.sql'

WORKSPACE_CATALOG_SQL = """


WITH subjects AS (
  SELECT rolname AS scope,oid,rolname,rolcanlogin,rolsuper,rolcreatedb,rolcreaterole,rolreplication,rolbypassrls
    FROM pg_roles WHERE rolname IN ('elettra_workspace_api','elettra_workspace_mapper')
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
  SELECT * FROM relations WHERE relname IN ('personal_workspaces','workspace_resource_links','personal_workspace_preferences','workspace_schema_state')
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
        WHERE n.nspname='public' AND p.proname IN ('guard_personal_workspace','guard_workspace_link','guard_workspace_neighbours','guard_workspace_preference','guard_workspace_schema_state')
          AND pg_has_role(s.oid,p.proowner,'MEMBER')),
      'grant_options',EXISTS(SELECT 1 FROM relations r CROSS JOIN LATERAL aclexplode(r.relacl) acl
          WHERE acl.is_grantable AND acl.grantee<>0 AND pg_has_role(s.oid,acl.grantee,'MEMBER')) OR
          EXISTS(SELECT 1 FROM pg_attribute a JOIN relations r ON r.oid=a.attrelid
            CROSS JOIN LATERAL aclexplode(a.attacl) acl
            WHERE acl.is_grantable AND acl.grantee<>0 AND pg_has_role(s.oid,acl.grantee,'MEMBER')),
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

def workspace_schema_problems(catalog, *, enabled=False, principal=None):
    """Absent 019 is valid only when disabled; partial/drifted 019 always fails."""
    workspace = catalog.get('workspace') or {}
    relations = {r['name']: r for r in workspace.get('relations') or []}
    columns = {(r['table'], r['name']): r for r in catalog.get('columns') or []}
    observed = set(relations) | {table for table, _ in columns if table in WORKSPACE_TABLE_NAMES}
    if not observed:
        return ['workspace migration 019 is required when enabled'] if enabled else []
    problems = []
    dialect = postgresql.dialect()
    constraints = {(r['table'], r['name']): r for r in catalog.get('constraints') or []}
    indexes = {(r['table'], r['name']): r for r in catalog.get('indexes') or []}
    triggers = {(r['table'], r['name']): r for r in catalog.get('triggers') or []}
    for table in TABLES:
        relation = relations.get(table.name)
        if (not relation or relation['kind'] != 'r' or relation['persistence'] != 'p'
                or relation['rls'] or relation['force_rls'] or relation['rules']):
            problems.append(f'workspace relation {table.name}')
        if {name for parent, name in columns if parent == table.name} != set(table.columns.keys()):
            problems.append(f'workspace columns {table.name}')
        for column in table.columns:
            actual = columns.get((table.name, column.name))
            expected_type = str(column.type.compile(dialect=dialect)).lower().replace('varchar', 'character varying')
            if (not actual or _format(actual['type']) != _format(expected_type)
                    or actual['nullable'] != column.nullable
                    or _format(actual['default']) != _format(column.server_default.arg if column.server_default else None)):
                problems.append(f'workspace column {table.name}.{column.name}')
        # PG18 exposes column NOT NULL entries as contype='n'; PG16 stores
        # these in pg_attribute only. Validate their meaning, not generated names.
        declared = {name for (parent, name), row in constraints.items() if parent == table.name and row['kind'] not in {'n','t'}}
        if declared != {c.name for c in table.constraints}:
            problems.append(f'workspace constraints {table.name}')
        for (parent, name), row in constraints.items():
            if parent == table.name and row['kind'] == 'n':
                if (not row['validated'] or not row.get('enforced', True) or len(row['columns'] or []) != 1
                        or row['columns'][0] not in table.columns or table.columns[row['columns'][0]].nullable):
                    problems.append(f'workspace not-null constraint {table.name}.{name}')
        for check in table.constraints:
            actual = constraints.get((table.name, check.name))
            kind = ('c' if isinstance(check, CheckConstraint) else 'p' if isinstance(check, PrimaryKeyConstraint)
                    else 'u' if isinstance(check, UniqueConstraint) else 'f' if isinstance(check, ForeignKeyConstraint) else None)
            if not actual or not actual['validated'] or not actual.get('enforced', True) or actual['kind'] != kind:
                problems.append(f'workspace constraint {check.name}')
            elif kind == 'c':
                if _format(actual['expression']) != _format(CHECKS[check.name]):
                    problems.append(f'workspace constraint definition {check.name}')
            elif actual.get('deferrable') or actual.get('initially_deferred'):
                problems.append(f'workspace constraint timing {check.name}')
            elif actual['columns'] != [c.name for c in check.columns]:
                problems.append(f'workspace constraint keys {check.name}')
            elif kind == 'f':
                elements = list(check.elements)
                if (actual['referenced_table'].removeprefix('public.') != elements[0].column.table.name
                        or actual.get('referenced_columns') != [e.column.name for e in elements]
                        or actual['delete_action'] != {'CASCADE':'c','RESTRICT':'r','NO ACTION':'a'}.get(check.ondelete or 'NO ACTION') or actual['update_action'] != 'a'
                        or actual.get('deferrable') or actual.get('initially_deferred')):
                    problems.append(f'workspace foreign key {check.name}')
        expected_indexes = {i.name for i in table.indexes} | {
            c.name for c in table.constraints if isinstance(c, (PrimaryKeyConstraint, UniqueConstraint))
        }
        if {name for parent, name in indexes if parent == table.name} != expected_indexes:
            problems.append(f'workspace indexes {table.name}')
        for index in table.indexes:
            actual = indexes.get((table.name, index.name))
            if (not actual or not actual['valid']
                    or _definition(actual['definition']) != _definition(CreateIndex(index).compile(dialect=dialect))):
                problems.append(f'workspace index {index.name}')
        expected_triggers = TRIGGERS[table.name]
        for name, function, trigger_type, deferred in expected_triggers:
            actual = triggers.get((table.name,name))
            if (not actual or actual['enabled']!='O' or actual['type']!=trigger_type or actual['function']!=function
                or actual['schema']!='public' or actual['definer'] or actual['arguments'] or actual['when']
                or actual['columns'] or actual['config']!=['search_path=pg_catalog']
                or actual.get('constraint',False)!=deferred or actual.get('deferrable',False)!=deferred
                or actual.get('initially_deferred',False)!=deferred
                or str(actual['body']).strip()!=GUARDS[function].strip() or (principal and actual['owner_reachable'])):
                problems.append(f'workspace trigger {name}')
        if {key for key in triggers if key[0]==table.name}!={(table.name,t[0]) for t in expected_triggers}:
            problems.append(f'workspace triggers {table.name}')
        expected_deferred={t[0] for t in expected_triggers if t[3]}
        observed_deferred={name for (parent,name),row in constraints.items() if parent==table.name and row['kind']=='t'}
        if expected_deferred!=observed_deferred:
            problems.append(f'workspace deferred constraints {table.name}')

    subjects = {r['scope']: r for r in workspace.get('subjects') or []}
    scopes = list(WORKSPACE_ROLES)
    if principal:
        if principal not in {'api', 'mapper'}:
            raise ValueError('Unknown workspace database principal')
        scopes += ['current', 'session']
    grants = {(r['scope'], r['table']): r for r in workspace.get('grants') or []}
    for scope in scopes:
        subject = subjects.get(scope)
        group = scope if scope in WORKSPACE_ROLES else 'elettra_workspace_' + principal
        if (not subject or subject['unsafe'] or subject['database_owner'] or subject['schema_owner']
                or subject['replication_control'] or subject['guard_owner']
                or subject['schema_create'] or subject.get('grant_options',False) or not subject['schema_usage']
                or (scope in WORKSPACE_ROLES and (subject['login'] or subject['inherits']))):
            problems.append(f'unsafe workspace role {scope}')
        profile = ROLE_PERMISSIONS[group]
        rows = [row for (subject_scope, _), row in grants.items() if subject_scope == scope]
        if not rows:
            problems.append(f'workspace grants {scope}')
        for row in rows:
            # The API also has existing business/audit grants, checked by the
            # supervision preflight. The operator mapper has no such need.
            if scope in {'current', 'session'} and principal == 'api' and row['table'] not in WORKSPACE_TABLE_NAMES:
                continue
            expected = profile.get(row['table'], {})
            if row['owner'] or row['unsafe'] or row['delete'] is not expected.get('delete', False):
                problems.append(f'workspace grant {scope}.{row["table"]}')
            for column, privileges in (row['columns'] or {}).items():
                for operation in ('select', 'insert', 'update', 'references'):
                    allowed = expected.get(operation, ())
                    if privileges[operation] is not (allowed == '*' or column in allowed):
                        problems.append(f'workspace {operation} {scope}.{row["table"]}.{column}')
        for table in WORKSPACE_TABLE_NAMES:
            if (scope, table) not in grants:
                problems.append(f'workspace grants {scope}.{table}')
    return problems


async def validate_workspace_storage(session, *, enabled=True, principal='mapper'):
    from app.core.supervision_schema import _CATALOG,TABLE_NAMES,schema_problems
    if principal not in {'api','mapper',None}:
        raise ValueError('Unknown workspace database principal')
    try:
        catalog=(await session.execute(_CATALOG,{'tables':TABLE_NAMES})).scalar_one()
        if isinstance(catalog,str):catalog=json.loads(catalog)
        problems=schema_problems(catalog,runtime_writer=False)
        problems+=workspace_schema_problems(catalog,enabled=enabled,principal=principal if enabled else None)
        if (catalog.get('workspace') or {}).get('relations'):
            state=(await session.execute(select(WorkspaceSchemaState))).scalar_one_or_none()
            if state is None or not state.id or state.schema_version!=1 or state.phase!='expansion':
                problems.append('workspace expansion state')
    except SQLAlchemyError:
        raise RuntimeError('Workspace storage is unavailable. Apply '+MIGRATION+' and restricted grants.') from None
    if problems:
        raise RuntimeError('Workspace storage/grants are incomplete: '+', '.join(dict.fromkeys(problems))+'. Apply '+MIGRATION+'.')

    if enabled and principal == 'api':
        from app.core.workspace_removal_storage import validate_workspace_removal_storage
        await validate_workspace_removal_storage(session)
