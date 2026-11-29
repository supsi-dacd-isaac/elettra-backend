"""Bounded retention maintenance, separate from application audit writers."""
from dataclasses import dataclass
from datetime import timedelta

from sqlalchemy import text

from app.core.supervision_config import SupervisionSettings
from app.core.supervision_schema import validate_supervision_storage

# Transaction-scoped: only one operator can delete a batch at a time.
LOCK_KEYS = (1162626388, 1096107092)


class CleanupError(ValueError):
    pass


@dataclass(frozen=True)
class CleanupOptions:
    apply: bool = False
    batch_size: int = 1000
    max_batches: int = 10

    def __post_init__(self):
        if type(self.apply) is not bool:
            raise CleanupError('Apply must be a boolean.')
        for name, maximum in [('batch_size', 5000), ('max_batches', 100)]:
            value = getattr(self, name)
            if type(value) is not int or not 1 <= value <= maximum:
                raise CleanupError(f'{name} must be between 1 and {maximum}.')


_PRIVILEGES = text("""
SELECT
  EXISTS(SELECT 1 FROM pg_roles WHERE rolname IN (current_user,session_user)
         AND (rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)) AS elevated,
  pg_has_role(current_user,'elettra_audit_maintainer','MEMBER')
      AND pg_has_role(session_user,'elettra_audit_maintainer','MEMBER') AS maintainer,
  pg_has_role(current_user,'elettra_audit_writer','MEMBER')
      OR pg_has_role(session_user,'elettra_audit_writer','MEMBER') AS writer,
  (SELECT pg_has_role(current_user,datdba,'MEMBER') OR pg_has_role(session_user,datdba,'MEMBER')
   FROM pg_database WHERE datname=current_database()) AS database_owner,
  EXISTS(SELECT 1 FROM pg_namespace WHERE nspname='public'
         AND (pg_has_role(current_user,nspowner,'MEMBER') OR pg_has_role(session_user,nspowner,'MEMBER'))) AS schema_owner,
  has_schema_privilege(current_user,'public','CREATE')
      OR has_database_privilege(current_user,current_database(),'CREATE') AS ddl_grants,
  EXISTS(SELECT 1 FROM pg_class WHERE oid IN ('public.audit_events'::regclass,'public.auth_sessions'::regclass)
         AND (pg_has_role(current_user,relowner,'MEMBER') OR pg_has_role(session_user,relowner,'MEMBER'))) AS table_owner,
  has_table_privilege(current_user,'public.audit_events','SELECT')
      AND has_table_privilege(current_user,'public.audit_events','DELETE')
      AND has_table_privilege(current_user,'public.auth_sessions','SELECT')
      AND has_table_privilege(current_user,'public.auth_sessions','DELETE')
      AND has_column_privilege(current_user,'public.supervision_state','activity_history_from','UPDATE')
      AND has_column_privilege(current_user,'public.supervision_state','security_history_from','UPDATE')
      AND has_column_privilege(current_user,'public.supervision_state','sessions_history_from','UPDATE') AS required_grants,
  has_table_privilege(current_user,'public.audit_events','INSERT,UPDATE,TRUNCATE,TRIGGER,REFERENCES')
      OR has_any_column_privilege(current_user,'public.audit_events','UPDATE')
      OR has_table_privilege(current_user,'public.auth_sessions','INSERT,UPDATE,TRUNCATE,TRIGGER,REFERENCES')
      OR has_any_column_privilege(current_user,'public.auth_sessions','UPDATE') AS unsafe_grants,
  EXISTS(SELECT 1 FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
         WHERE n.nspname='public' AND c.relkind IN ('r','p') AND c.relname NOT IN ('audit_events','auth_sessions','supervision_state')
         AND (has_table_privilege(current_user,c.oid,'INSERT,UPDATE,DELETE,TRUNCATE,REFERENCES,TRIGGER')
              OR has_any_column_privilege(current_user,c.oid,'INSERT,UPDATE,REFERENCES'))) AS business_write
""")


async def validate_maintenance_identity(db):
    await validate_supervision_storage(db)
    privileges = (await db.execute(_PRIVILEGES)).mappings().one()
    if (privileges['maintainer'] is not True or privileges['required_grants'] is not True
            or any(privileges[key] is not False for key in (
                'elevated', 'writer', 'database_owner', 'schema_owner', 'ddl_grants', 'table_owner', 'unsafe_grants', 'business_write'))):
        raise CleanupError('Use a dedicated restricted login belonging only to the audit maintenance group; application/operator credentials are refused.')


def selections():
    # Fixed identifiers/predicates only; all caller-controlled values are bound.
    return {
        'activity': ('audit_events', "category='activity' AND occurred_at < :activity_cutoff", 'occurred_at'),
        'security': ('audit_events', "category='security' AND occurred_at < :security_cutoff", 'occurred_at'),
        'sessions': ('auth_sessions', '(ended_at IS NOT NULL OR expires_at <= :as_of) '
                     'AND LEAST(expires_at,ended_at) < :session_cutoff', 'LEAST(expires_at,ended_at)'),
    }


async def cleanup_batch(db, policy: SupervisionSettings, options: CleanupOptions):
    """Use an existing transaction; the caller acknowledges counts after commit."""
    await db.execute(text("SET LOCAL statement_timeout = '5s'"))
    await db.execute(text("SET LOCAL lock_timeout = '1s'"))
    await validate_maintenance_identity(db)
    locked = (await db.execute(text('SELECT pg_try_advisory_xact_lock(:first,:second)'),
                               dict(first=LOCK_KEYS[0], second=LOCK_KEYS[1]))).scalar_one()
    if not locked:
        return {'busy': True, 'as_of': None, 'counts': dict(activity=0, security=0, sessions=0), 'more_possible': True}
    as_of = (await db.execute(text('SELECT transaction_timestamp()'))).scalar_one()
    params = dict(as_of=as_of, activity_cutoff=as_of-timedelta(days=policy.activity_retention_days),
                  security_cutoff=as_of-timedelta(days=policy.security_retention_days),
                  session_cutoff=as_of-timedelta(days=policy.ended_session_retention_days), limit=options.batch_size)
    counts, more = {}, False
    for kind, (table, predicate, order) in selections().items():
        if options.apply:
            # Do not skip locked rows and falsely report an exhausted backlog.
            # A contended row instead hits the bounded lock timeout and rolls
            # back this batch. Other writers cannot change event/session expiry.
            query = f'''WITH candidates AS MATERIALIZED (
                SELECT id FROM public.{table} WHERE {predicate}
                ORDER BY {order},id LIMIT :limit
            ), deleted AS (
                DELETE FROM public.{table} target USING candidates
                WHERE target.id=candidates.id RETURNING target.id
            ) SELECT count(*) FROM deleted'''
            count = (await db.execute(text(query), params)).scalar_one()
            if count:
                field = kind + '_history_from'
                cutoff = params[{'activity': 'activity_cutoff', 'security': 'security_cutoff', 'sessions': 'session_cutoff'}[kind]]
                await db.execute(text(f'UPDATE public.supervision_state SET {field}=GREATEST({field},:cutoff) WHERE id=true'), {'cutoff': cutoff})
            more = more or count == options.batch_size
        else:
            preview = {**params, 'limit': options.batch_size + 1}
            count = (await db.execute(text(f'SELECT count(*) FROM (SELECT id FROM public.{table} WHERE {predicate} '
                                          f'ORDER BY {order},id LIMIT :limit) candidates'), preview)).scalar_one()
            more = more or count > options.batch_size
        counts[kind] = min(count, options.batch_size)
    return {'busy': False, 'as_of': as_of.isoformat(), 'counts': counts, 'more_possible': more}


async def cleanup_supervision(sessions, policy: SupervisionSettings, options: CleanupOptions):
    totals = dict(activity=0, security=0, sessions=0)
    report = {'apply': options.apply, 'policy': policy.model_dump(), 'batch_size': options.batch_size,
              'max_batches': options.max_batches, 'batches': 0, 'busy': False, 'more_possible': False, 'as_of': None, 'counts': totals}
    for _ in range(options.max_batches if options.apply else 1):
        async with sessions() as db:
            async with db.begin():
                batch = await cleanup_batch(db, policy, options)
        # Counts describe acknowledged commits, never tentative deletes.
        report.update(busy=batch['busy'], more_possible=batch['more_possible'])
        if batch['as_of'] is not None:
            report['as_of'] = batch['as_of']
        if batch['busy']:
            break
        report['batches'] += 1
        for kind, count in batch['counts'].items():
            totals[kind] += count
        if not batch['more_possible']:
            break
    return report
