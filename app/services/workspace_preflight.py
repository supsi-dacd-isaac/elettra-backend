"""Bounded metadata-only workspace assessment. No application/settings imports."""
from collections import Counter, defaultdict, deque
from dataclasses import dataclass, field
import hashlib
import json
from uuid import UUID

POLICY_VERSION = 'personal-workspaces-v1'
STATES = ('resolved', 'missing', 'conflicting', 'invalid')
KINDS = ('model', 'bus', 'depot', 'shift', 'prediction', 'optimization',
         'analysis', 'revision', 'auxiliary_trip', 'private_stop')


class PreflightIncomplete(Exception):
    """Never carry source/provider diagnostics into public output."""


def identifier(value):
    if not isinstance(value, (str, UUID)):
        raise ValueError()
    return str(UUID(str(value)))


@dataclass
class Resource:
    kind: str
    id: str
    owners: set = field(default_factory=set)
    agencies: set = field(default_factory=set)
    dependencies: set = field(default_factory=set)
    reasons: set = field(default_factory=set)
    invalid: bool = False
    direct_owner: bool = False


class Assessment:
    def __init__(self, *, max_resources=250_000, max_links=1_000_000):
        self.resources = {}
        self.users = {}
        self.agencies = set()
        self.limits = (max_resources, max_links)
        self.links = 0
        self.examined_rows = 0
        self.relations = Counter()

    def node(self, kind, id):
        key = kind, identifier(id)
        if key not in self.resources:
            if len(self.resources) >= self.limits[0]:
                raise PreflightIncomplete()
            self.resources[key] = Resource(*key)
        return self.resources[key]

    def owner(self, node, value, *, direct=False):
        if value is None:
            return
        try:
            node.owners.add(identifier(value))
            node.direct_owner |= direct
        except ValueError:
            node.invalid = True
            node.reasons.add('invalid_owner_identifier')

    def agency(self, node, value):
        if value is None:
            return
        try:
            node.agencies.add(identifier(value))
        except ValueError:
            node.invalid = True
            node.reasons.add('invalid_agency_identifier')

    def link(self, node, kind, value, *, required=False):
        if value is None:
            if required:
                node.invalid = True
                node.reasons.add('missing_required_reference')
            return
        try:
            target = kind, identifier(value)
        except ValueError:
            node.invalid = True
            node.reasons.add('invalid_reference_identifier')
            return
        if target not in node.dependencies:
            self.links += 1
            if self.links > self.limits[1]:
                raise PreflightIncomplete()
            node.dependencies.add(target)

    def references(self, node, kind, value, *, mapping=False):
        if value is None:
            return
        if not isinstance(value, dict if mapping else list):
            node.invalid = True
            node.reasons.add('invalid_reference_shape')
            return
        for id in value.values() if mapping else value:
            self.link(node, kind, id, required=True)

    def evaluate(self):
        """Propagate conservative evidence with a work queue, including cycles."""
        reverse = defaultdict(set)
        for key, node in self.resources.items():
            for target in node.dependencies:
                if target not in self.resources:
                    node.invalid = True
                    node.reasons.add('dangling_reference')
                else:
                    reverse[target].add(key)
            for owner in list(node.owners):
                user = self.users.get(owner)
                if user is None:
                    node.invalid = True
                    node.reasons.add('owner_not_present')
                elif user['role'] not in {'analyst', 'admin', 'viewer'}:
                    node.invalid = True
                    node.reasons.add('owner_not_ordinary')
                elif user['agency'] is None:
                    node.reasons.add('owner_company_missing')
                else:
                    # A disagreement is reported, never overwritten by affiliation.
                    node.agencies.add(user['agency'])
            if not node.direct_owner:
                node.reasons.add('derived_owner_requires_policy')
            if node.agencies - self.agencies:
                node.invalid = True
                node.reasons.add('agency_not_present')

        sources={key:(sorted(n.owners),sorted(n.agencies)) for key,n in self.resources.items()}

        queue = deque(self.resources)
        queued = set(queue)
        work = 0
        # Evidence is capped at two witnesses: sufficient to prove conflict,
        # prevents dense/cyclic legacy graphs accumulating all user identifiers.
        while queue:
            key = queue.popleft()
            queued.discard(key)
            child = self.resources[key]
            for parent_key in sorted(reverse[key]):
                work += 1
                if work > 8*(self.limits[0]+self.limits[1]):
                    raise PreflightIncomplete()
                parent = self.resources[parent_key]
                before = (frozenset(parent.owners), frozenset(parent.agencies), parent.invalid)
                parent.owners = set(sorted(parent.owners | child.owners)[:2])
                parent.agencies = set(sorted(parent.agencies | child.agencies)[:2])
                if child.invalid:
                    parent.invalid = True
                    parent.reasons.add('invalid_dependency')
                after = (frozenset(parent.owners), frozenset(parent.agencies), parent.invalid)
                if before != after and parent_key not in queued:
                    queue.append(parent_key)
                    queued.add(parent_key)

        details = []
        for key in sorted(self.resources):
            node = self.resources[key]
            reasons = set(node.reasons)
            if node.agencies - self.agencies:
                node.invalid = True
                reasons.add('agency_not_present')
            if len(node.owners) > 1:
                reasons.add('owner_conflict')
            if len(node.agencies) > 1:
                reasons.add('agency_conflict')
            if not node.owners:
                reasons.add('owner_missing')
            if not node.agencies:
                reasons.add('agency_missing')
            state = ('invalid' if node.invalid else 'conflicting' if len(node.owners)>1 or len(node.agencies)>1
                     else 'missing' if not node.owners or not node.agencies else 'resolved')
            details.append({'kind': node.kind, 'id': node.id, 'classification': state,
                            'source_owners':sources[key][0], 'source_agencies':sources[key][1],
                            'owner_witnesses':sorted(node.owners), 'agency_witnesses':sorted(node.agencies),
                            'candidate_owner': next(iter(node.owners)) if len(node.owners)==1 else None,
                            'candidate_agency': next(iter(node.agencies)) if len(node.agencies)==1 else None,
                            'reasons': sorted(reasons), 'dependencies': [list(k) for k in sorted(node.dependencies)]})
        return details

    def report(self, schema):
        details = self.evaluate()
        counts = {kind: {state: 0 for state in STATES} for kind in KINDS}
        reasons = Counter()
        for row in details:
            counts[row['kind']][row['classification']] += 1
            reasons.update(row['reasons'])
        summary = {'complete': True, 'policy_version': POLICY_VERSION, 'source_schema': schema,
                   'scope': 'database_metadata_only', 'artifact_contents_checked': False,
                   'automatic_assignment': False, 'migration_ready': False,
                   'counts': counts, 'reason_counts': dict(sorted(reasons.items())),
                   'users': dict(sorted(Counter(u['role'] if u['role'] in {'admin','analyst','viewer','supervisor'} else 'invalid'
                                               for u in self.users.values()).items())),
                   'relations_examined': dict(sorted(self.relations.items())),
                   'resources_examined': len(details), 'rows_examined': self.examined_rows}
        # Fingerprint is private: it includes UUID mappings and is not a metric.
        private = {'summary': summary, 'resources': details}
        private['metadata_sha256'] = hashlib.sha256(json.dumps(private, sort_keys=True, separators=(',',':')).encode()).hexdigest()
        return summary, private


# Only identifiers and ownership/reference metadata; no email, credentials,
# names, business payloads, result blobs or unbounded user-authored text.
QUERIES = {
    'agencies': 'SELECT id FROM public.gtfs_agencies ORDER BY id',
    'users': 'SELECT id,company_id,CASE WHEN role IN (\'admin\',\'analyst\',\'viewer\',\'supervisor\') THEN role ELSE \'invalid\' END role FROM public.users ORDER BY id',
    'model': 'SELECT id,user_id FROM public.buses_models ORDER BY id',
    'bus': 'SELECT id,user_id,bus_model_id FROM public.buses ORDER BY id',
    'depot': 'SELECT id,user_id,stop_id FROM public.depots ORDER BY id',
    'shift': 'SELECT id,bus_id FROM public.shifts ORDER BY id',
    'prediction': 'SELECT id,user_id,shift_id,bus_model_id,yearly_analysis_id,agency_id_at_creation FROM public.prediction_runs ORDER BY id',
    'optimization': """SELECT id,user_id,bus_model_id,agency_id_at_creation,
      jsonb_build_object('shifts',input_params->'shift_ids','predictions',prediction_run_ids,
        'input_predictions',input_params->'prediction_run_ids','reference_predictions',input_params->'reference_prediction_run_ids')::text refs,
      jsonb_typeof(input_params)='object' valid_shape FROM public.optimization_runs ORDER BY id""",
    'analysis': """SELECT id,optimization_run_id,agency_id_at_creation,
      jsonb_build_object('owner',features->'_owner_user_id','shifts',features->'config'->'shift_ids',
        'model',features->'config'->'bus_model_id')::text refs,
      features IS NULL OR (jsonb_typeof(features)='object' AND
        (features->'config' IS NULL OR jsonb_typeof(features->'config')='object')) valid_shape FROM public.yearly_analysis ORDER BY id""",
    'revision': """SELECT id,yearly_analysis_id,jsonb_build_object('previous',previous_prediction_run_ids,'new',new_prediction_run_ids)::text refs
      FROM public.yearly_analysis_weather_revisions ORDER BY id""",
    'trips': """WITH referenced AS MATERIALIZED (
      SELECT trip_id id FROM public.shifts_structures UNION SELECT trip_id FROM public.trip_predictions
      UNION SELECT id FROM public.gtfs_trips WHERE status<>'gtfs')
      SELECT t.id,t.status::text,r.agency_id,t.route_id IS NOT NULL AND r.id IS NULL broken_route,
      jsonb_build_object('owner',j.payload->'owner_user_id')::text refs,
      j.id IS NULL OR jsonb_typeof(j.payload)='object' valid_shape
      FROM referenced ref JOIN public.gtfs_trips t ON t.id=ref.id LEFT JOIN public.gtfs_routes r ON r.id=t.route_id
      LEFT JOIN public.elevation_profile_jobs j ON j.trip_id=t.id
      ORDER BY t.id""",
    'stops': """WITH candidates AS MATERIALIZED (
      SELECT stop_id id FROM public.depots WHERE stop_id IS NOT NULL UNION
      SELECT st.stop_id FROM public.gtfs_stops_times st JOIN public.gtfs_trips t ON t.id=st.trip_id WHERE t.status<>'gtfs'),
      candidate_calls AS MATERIALIZED (SELECT st.stop_id,st.trip_id FROM public.gtfs_stops_times st
        WHERE EXISTS (SELECT FROM candidates c WHERE c.id=st.stop_id)),
      shared AS MATERIALIZED (SELECT DISTINCT st.stop_id FROM candidate_calls st
        JOIN public.gtfs_trips t ON t.id=st.trip_id WHERE t.status='gtfs')
      SELECT s.id,shared.stop_id IS NOT NULL shared FROM candidates c JOIN public.gtfs_stops s ON s.id=c.id
        LEFT JOIN shared ON shared.stop_id=s.id ORDER BY s.id""",
    'shift_links': 'SELECT id,shift_id,trip_id FROM public.shifts_structures ORDER BY id',
    'prediction_links': 'SELECT id,prediction_run_id,trip_id FROM public.trip_predictions ORDER BY id',
    'stop_links': """SELECT st.id,st.trip_id,st.stop_id FROM public.gtfs_stops_times st JOIN public.gtfs_trips t ON t.id=st.trip_id
      WHERE t.status<>'gtfs' ORDER BY st.id""",
    'provenance': 'SELECT resource_kind,resource_id,owner_user_id,agency_id FROM public.supervision_agency_provenance ORDER BY resource_kind,resource_id',
}


def reference_payload(row):
    value = row.get('refs')
    if value is None:
        return {}
    if len(value.encode()) > 65_536:
        raise PreflightIncomplete()
    return json.loads(value)


def bounded_query(name, sql):
    columns = {
        'optimization': ('id','user_id','bus_model_id','agency_id_at_creation','refs','valid_shape'),
        'analysis': ('id','optimization_run_id','agency_id_at_creation','refs','valid_shape'),
        'revision': ('id','yearly_analysis_id','refs'),
        'trips': ('id','status','agency_id','broken_route','refs','valid_shape'),
    }.get(name)
    if columns is None:
        return sql
    projection = ','.join('CASE WHEN octet_length(q.refs)<=65536 THEN q.refs ELSE NULL END AS refs'
                          if col=='refs' else 'q.'+col for col in columns)
    return f'SELECT {projection},octet_length(q.refs)>65536 AS oversized FROM ({sql}) q'


SOURCE_TABLES = ('gtfs_agencies','users','buses_models','buses','depots','shifts','prediction_runs',
              'optimization_runs','yearly_analysis','yearly_analysis_weather_revisions','gtfs_trips',
              'gtfs_routes','gtfs_stops','gtfs_stops_times','elevation_profile_jobs','shifts_structures',
              'trip_predictions','supervision_agency_provenance')


async def collect(connection, *, max_resources=250_000, max_rows=1_000_000):
    """Caller must own a fresh REPEATABLE READ READ ONLY transaction."""
    if not connection.is_in_transaction() or await connection.fetchval('SHOW transaction_read_only') != 'on':
        raise PreflightIncomplete()
    if await connection.fetchval('SHOW transaction_isolation') != 'repeatable read':
        raise PreflightIncomplete()
    data, schema = await _read_inventory(connection, max_resources, max_rows)
    return data.report(schema)


async def _read_inventory(connection, max_resources, max_rows, *, replay_v1=False):
    """Internal shared scan. Callers establish a read-only snapshot or lock all sources."""
    if not 1 <= max_resources <= 1_000_000 or not 1 <= max_rows <= 5_000_000:
        raise PreflightIncomplete()
    # A complete legacy inventory requires the unscoped PUBLIC read policy.
    # Reject unknown RLS even for the schema owner, and never scan a scoped session.
    if await connection.fetchval("SELECT nullif(current_setting('elettra.workspace_id', true), '') IS NOT NULL"):
        raise PreflightIncomplete()
    relations = await connection.fetch("""
        SELECT c.relname, c.relkind::text AS relkind, c.relrowsecurity AND (
            NOT EXISTS (SELECT FROM pg_policy p WHERE p.polrelid=c.oid AND p.polname='ws_unscoped'
                AND p.polpermissive AND p.polcmd='*' AND p.polroles=ARRAY[0::oid]
                AND replace(pg_get_expr(p.polqual,p.polrelid),'public.','')='(ws_id() IS NULL)')
            OR EXISTS (SELECT FROM pg_policy p WHERE p.polrelid=c.oid AND NOT p.polpermissive)
        ) AS relrowsecurity
        FROM pg_catalog.pg_class c JOIN pg_catalog.pg_namespace n ON n.oid=c.relnamespace
        WHERE n.nspname='public' AND c.relname=ANY($1::text[])""", list(SOURCE_TABLES))
    if len(relations)!=len(SOURCE_TABLES) or any(r['relkind']!='r' or r['relrowsecurity'] for r in relations):
        raise PreflightIncomplete()
    data = Assessment(max_resources=max_resources, max_links=max_rows)
    trips, stops = {}, {}
    provenance_kinds = {'bus-models':'model','buses':'bus','depots':'depot','shifts':'shift',
                        'prediction':'prediction','optimization':'optimization','analysis':'analysis','auxiliary-trips':'auxiliary_trip'}
    for name, sql in QUERIES.items():
        async for record in connection.cursor(bounded_query(name,sql), prefetch=100):
            data.examined_rows += 1
            data.relations[name] += 1
            if data.examined_rows > max_rows:
                raise PreflightIncomplete()
            row = dict(record)
            if row.get('oversized'):
                raise PreflightIncomplete()
            if name=='agencies':
                data.agencies.add(identifier(row['id'])); continue
            if name=='users':
                data.users[identifier(row['id'])]={'role':row['role'],'agency':identifier(row['company_id']) if row['company_id'] else None}; continue
            if name=='stops':
                stops[row['id']]=row['shared']
                if not row['shared']:data.node('private_stop',row['id'])
                continue
            if name=='trips':
                trips[row['id']]=row
                if row['status']=='gtfs':continue
                node=data.node('auxiliary_trip',row['id'])
                data.owner(node,reference_payload(row).get('owner'))
                data.agency(node,row['agency_id'])
                if not row['valid_shape'] or row['broken_route']:node.invalid=True;node.reasons.add('invalid_trip_metadata')
                continue
            if name=='provenance':
                key=provenance_kinds.get(row['resource_kind']),identifier(row['resource_id'])
                node=data.resources.get(key)
                if node:
                    data.owner(node,row['owner_user_id']);data.agency(node,row['agency_id'])
                continue
            if name in {'shift_links','prediction_links','stop_links'}:
                if name=='stop_links':
                    if row['stop_id'] not in stops:
                        trip=data.resources.get(('auxiliary_trip',identifier(row['trip_id'])))
                        if trip:trip.invalid=True;trip.reasons.add('dangling_stop')
                    node=data.resources.get(('private_stop',identifier(row['stop_id'])))
                    if node:data.link(node,'auxiliary_trip',row['trip_id'],required=True)
                    continue
                kind, parent_field = ('shift','shift_id') if name=='shift_links' else ('prediction','prediction_run_id')
                node=data.resources.get((kind,identifier(row[parent_field])))
                if node is None:raise PreflightIncomplete()
                trip=trips.get(row['trip_id'])
                if trip is None:node.invalid=True;node.reasons.add('dangling_trip');continue
                data.agency(node,trip['agency_id'])
                if trip['status']!='gtfs':
                    auxiliary=data.node('auxiliary_trip',row['trip_id'])
                    data.link(node,'auxiliary_trip',auxiliary.id)
                    if name=='shift_links':data.link(auxiliary,'shift',node.id)
                continue

            node=data.node(name,row['id'])
            refs=reference_payload(row)
            data.owner(node,row.get('user_id'),direct=row.get('user_id') is not None)
            data.agency(node,row.get('agency_id_at_creation'))
            if row.get('valid_shape') is False:node.invalid=True;node.reasons.add('invalid_metadata_shape')
            if name == 'bus':
                data.link(node, 'model', row['bus_model_id'], required=replay_v1)
            if name=='depot' and row['stop_id'] is not None:
                # Stops are loaded later; link in the postprocessing pass.
                node._stop=row['stop_id']
            if name=='shift':data.link(node,'bus',row['bus_id'])
            if name=='prediction':
                data.link(node,'model',row['bus_model_id'],required=True)
                data.link(node,'shift',row['shift_id'],required=True)
                data.link(node,'analysis',row['yearly_analysis_id'])
            if name=='optimization':
                data.link(node,'model',row['bus_model_id'])
                data.references(node,'shift',refs.get('shifts'))
                for field in ('predictions','input_predictions'):data.references(node,'prediction',refs.get(field))
                data.references(node,'prediction',refs.get('reference_predictions'),mapping=True)
            if name=='analysis':
                data.owner(node,refs.get('owner'),direct=refs.get('owner') is not None)
                data.link(node,'optimization',row['optimization_run_id'])
                data.references(node,'shift',refs.get('shifts'))
                data.link(node,'model',refs.get('model'))
            if name=='revision':
                data.link(node,'analysis',row['yearly_analysis_id'],required=True)
                data.references(node,'prediction',refs.get('previous'))
                data.references(node,'prediction',refs.get('new'))

    # Reverse *direct* evidence supports bus-less shifts without importing the
    # owner of a mismatched model. It remains a candidate, never an access grant.
    for node in list(data.resources.values()):
        if node.kind in {'prediction','optimization'}:
            for kind,id in list(node.dependencies):
                if kind=='shift' and (kind,id) in data.resources:
                    shift = data.resources[kind, id]
                    if replay_v1 or not any(parent == 'bus' for parent, _ in shift.dependencies):
                        shift.owners.update(node.owners)
        if node.kind=='prediction':
            for kind,id in list(node.dependencies):
                if kind=='analysis' and (kind,id) in data.resources:data.link(data.resources[(kind,id)],'prediction',node.id)
        if node.kind=='depot' and hasattr(node,'_stop'):
            if node._stop not in stops:node.invalid=True;node.reasons.add('dangling_stop')
            elif not stops[node._stop]:
                stop=data.node('private_stop',node._stop)
                data.link(stop,'depot',node.id)
                data.link(node,'private_stop',stop.id)
    schema = {'email_verification': bool(await connection.fetchval("SELECT to_regclass('public.email_verification_requests')")),
              'workspaces': bool(await connection.fetchval("SELECT to_regclass('public.personal_workspaces')"))}
    return data, schema
