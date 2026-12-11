"""Optional expansion storage; resource links grant no runtime workspace access."""
RESOURCE_TARGETS = {
    'model': 'buses_models', 'bus': 'buses', 'depot': 'depots', 'shift': 'shifts',
    'prediction': 'prediction_runs', 'optimization': 'optimization_runs',
    'analysis': 'yearly_analysis', 'revision': 'yearly_analysis_weather_revisions',
    'auxiliary_trip': 'gtfs_trips', 'private_stop': 'gtfs_stops',
}
WORKSPACE_TABLE_NAMES = ('personal_workspaces','workspace_resource_links','personal_workspace_preferences','workspace_schema_state')
WORKSPACE_ROLES = ('elettra_workspace_api','elettra_workspace_mapper')
LINK_IDENTITY_CHECK = ('num_nonnulls('+','.join(k+'_id' for k in RESOURCE_TARGETS)+') = 1 AND CASE resource_kind '+
    ' '.join(f"WHEN '{k}' THEN {k}_id IS NOT NULL AND resource_id = {k}_id" for k in RESOURCE_TARGETS)+' ELSE false END')

GUARDS = {
    'guard_personal_workspace': """
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Workspace identity is immutable' USING ERRCODE='23514';
    END IF;
    IF NOT EXISTS(SELECT 1 FROM public.users WHERE id=NEW.owner_user_id AND role IN ('admin','analyst','viewer')) THEN
        RAISE EXCEPTION 'Workspace requires an ordinary owner' USING ERRCODE='23514';
    END IF;
    IF NOT isfinite(NEW.created_at) OR NEW.created_at < transaction_timestamp() OR NEW.created_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Invalid workspace creation clock' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_workspace_link': """
DECLARE original_owner uuid; recorded_agency uuid; selected_agency uuid;
BEGIN
    IF TG_OP = 'UPDATE' THEN
        RAISE EXCEPTION 'Workspace resource mapping is immutable' USING ERRCODE='23514';
    END IF;
    -- Serialize mapping transactions so deferred neighbour checks see the
    -- preceding committed mapping; no locks or writes on original business rows.
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Workspace mapping requires read committed isolation' USING ERRCODE='23514';
    END IF;
    PERFORM pg_advisory_xact_lock(573916420199::bigint);
    SELECT agency_id INTO selected_agency FROM public.personal_workspaces
      WHERE id=NEW.workspace_id AND owner_user_id=NEW.owner_user_id;
    IF selected_agency IS NULL OR NOT EXISTS(SELECT 1 FROM public.users
      WHERE id=NEW.owner_user_id AND role IN ('admin','analyst','viewer')) THEN
        RAISE EXCEPTION 'Invalid workspace resource owner' USING ERRCODE='23514';
    END IF;
    CASE NEW.resource_kind
      WHEN 'model' THEN SELECT user_id INTO original_owner FROM public.buses_models WHERE id=NEW.resource_id;
      WHEN 'bus' THEN SELECT user_id INTO original_owner FROM public.buses WHERE id=NEW.resource_id;
      WHEN 'depot' THEN SELECT user_id INTO original_owner FROM public.depots WHERE id=NEW.resource_id;
      WHEN 'prediction' THEN SELECT user_id,agency_id_at_creation INTO original_owner,recorded_agency FROM public.prediction_runs WHERE id=NEW.resource_id;
      WHEN 'optimization' THEN SELECT user_id,agency_id_at_creation INTO original_owner,recorded_agency FROM public.optimization_runs WHERE id=NEW.resource_id;
      WHEN 'analysis' THEN SELECT agency_id_at_creation INTO recorded_agency FROM public.yearly_analysis WHERE id=NEW.resource_id;
      WHEN 'auxiliary_trip' THEN
        IF EXISTS(SELECT 1 FROM public.gtfs_trips WHERE id=NEW.resource_id AND status='gtfs') THEN
            RAISE EXCEPTION 'Official GTFS is not private workspace data' USING ERRCODE='23514';
        END IF;
        SELECT r.agency_id INTO recorded_agency FROM public.gtfs_trips t JOIN public.gtfs_routes r ON r.id=t.route_id WHERE t.id=NEW.resource_id;
      WHEN 'private_stop' THEN
        IF EXISTS(SELECT 1 FROM public.gtfs_stops_times s JOIN public.gtfs_trips t ON t.id=s.trip_id
          WHERE s.stop_id=NEW.resource_id AND t.status='gtfs') THEN
            RAISE EXCEPTION 'Official GTFS is not private workspace data' USING ERRCODE='23514';
        END IF;
      ELSE NULL;
    END CASE;
    IF original_owner IS NOT NULL AND original_owner <> NEW.owner_user_id THEN
        RAISE EXCEPTION 'Resource belongs to a different owner' USING ERRCODE='23514';
    END IF;
    IF recorded_agency IS NOT NULL AND recorded_agency <> selected_agency THEN
        RAISE EXCEPTION 'Resource company does not match workspace' USING ERRCODE='23514';
    END IF;
    IF NOT isfinite(NEW.linked_at) OR NEW.linked_at < transaction_timestamp() OR NEW.linked_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Invalid workspace mapping clock' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_workspace_neighbours': """
BEGIN
    IF EXISTS(
      WITH edges AS (
        SELECT 'bus'::text kind,id id,'model'::text parent_kind,bus_model_id parent_id FROM public.buses WHERE (NEW.resource_kind='bus' AND id=NEW.resource_id) OR (NEW.resource_kind='model' AND bus_model_id=NEW.resource_id)
        UNION ALL SELECT 'shift'::text kind,id id,'bus'::text parent_kind,bus_id parent_id FROM public.shifts WHERE (NEW.resource_kind='shift' AND id=NEW.resource_id) OR (NEW.resource_kind='bus' AND bus_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,id id,'model'::text parent_kind,bus_model_id parent_id FROM public.prediction_runs WHERE (NEW.resource_kind='prediction' AND id=NEW.resource_id) OR (NEW.resource_kind='model' AND bus_model_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,id id,'shift'::text parent_kind,shift_id parent_id FROM public.prediction_runs WHERE (NEW.resource_kind='prediction' AND id=NEW.resource_id) OR (NEW.resource_kind='shift' AND shift_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,id id,'analysis'::text parent_kind,yearly_analysis_id parent_id FROM public.prediction_runs WHERE (NEW.resource_kind='prediction' AND id=NEW.resource_id) OR (NEW.resource_kind='analysis' AND yearly_analysis_id=NEW.resource_id)
        UNION ALL SELECT 'optimization'::text kind,id id,'model'::text parent_kind,bus_model_id parent_id FROM public.optimization_runs WHERE (NEW.resource_kind='optimization' AND id=NEW.resource_id) OR (NEW.resource_kind='model' AND bus_model_id=NEW.resource_id)
        UNION ALL SELECT 'analysis'::text kind,id id,'optimization'::text parent_kind,optimization_run_id parent_id FROM public.yearly_analysis WHERE (NEW.resource_kind='analysis' AND id=NEW.resource_id) OR (NEW.resource_kind='optimization' AND optimization_run_id=NEW.resource_id)
        UNION ALL SELECT 'revision'::text kind,id id,'analysis'::text parent_kind,yearly_analysis_id parent_id FROM public.yearly_analysis_weather_revisions WHERE (NEW.resource_kind='revision' AND id=NEW.resource_id) OR (NEW.resource_kind='analysis' AND yearly_analysis_id=NEW.resource_id)
        UNION ALL SELECT 'depot'::text kind,id id,'private_stop'::text parent_kind,stop_id parent_id FROM public.depots WHERE (NEW.resource_kind='depot' AND id=NEW.resource_id) OR (NEW.resource_kind='private_stop' AND stop_id=NEW.resource_id)
        UNION ALL SELECT 'shift'::text kind,shift_id id,'auxiliary_trip'::text parent_kind,trip_id parent_id FROM public.shifts_structures WHERE (NEW.resource_kind='shift' AND shift_id=NEW.resource_id) OR (NEW.resource_kind='auxiliary_trip' AND trip_id=NEW.resource_id)
        UNION ALL SELECT 'prediction'::text kind,prediction_run_id id,'auxiliary_trip'::text parent_kind,trip_id parent_id FROM public.trip_predictions WHERE (NEW.resource_kind='prediction' AND prediction_run_id=NEW.resource_id) OR (NEW.resource_kind='auxiliary_trip' AND trip_id=NEW.resource_id)
        UNION ALL SELECT 'auxiliary_trip'::text kind,trip_id id,'private_stop'::text parent_kind,stop_id parent_id FROM public.gtfs_stops_times WHERE (NEW.resource_kind='auxiliary_trip' AND trip_id=NEW.resource_id) OR (NEW.resource_kind='private_stop' AND stop_id=NEW.resource_id)
      )
      SELECT 1 FROM edges e JOIN public.workspace_resource_links c ON c.resource_kind=e.kind AND c.resource_id=e.id
        JOIN public.workspace_resource_links p ON p.resource_kind=e.parent_kind AND p.resource_id=e.parent_id
      WHERE (c.resource_kind=NEW.resource_kind AND c.resource_id=NEW.resource_id
          OR p.resource_kind=NEW.resource_kind AND p.resource_id=NEW.resource_id)
        AND c.workspace_id<>p.workspace_id
    ) THEN
        RAISE EXCEPTION 'Linked private resources require the same workspace' USING ERRCODE='23514';
    END IF;
    RETURN NULL;
END;
""",
    'guard_workspace_preference': """
BEGIN
    IF NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'Workspace preference owner is immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
""",
    'guard_workspace_schema_state': """
BEGIN
    RAISE EXCEPTION 'Workspace expansion state is immutable' USING ERRCODE='23514';
END;
""",
}

TRIGGERS = {
    'personal_workspaces': [('personal_workspaces_guard','guard_personal_workspace',23,False)],
    'workspace_resource_links': [('workspace_resource_links_guard','guard_workspace_link',23,False),
                               ('workspace_resource_neighbours_guard','guard_workspace_neighbours',5,True)],
    'personal_workspace_preferences': [('personal_workspace_preferences_guard','guard_workspace_preference',19,False)],
    'workspace_schema_state': [('workspace_schema_state_guard','guard_workspace_schema_state',27,False)],
}

# SQL checks are pinned to PostgreSQL catalogue expressions after SQL validation.
CHECKS = {'personal_workspaces_clock_check': 'isfinite(created_at)',
 'workspace_resource_links_clock_check': 'isfinite(linked_at)',
 'workspace_resource_links_identity_check': '((num_nonnulls(model_id, bus_id, depot_id, shift_id, '
                                            'prediction_id, optimization_id, analysis_id, revision_id, '
                                            'auxiliary_trip_id, private_stop_id) = 1) AND\n'
                                            'CASE resource_kind\n'
                                            "    WHEN 'model'::text THEN ((model_id IS NOT NULL) AND "
                                            '(resource_id = model_id))\n'
                                            "    WHEN 'bus'::text THEN ((bus_id IS NOT NULL) AND "
                                            '(resource_id = bus_id))\n'
                                            "    WHEN 'depot'::text THEN ((depot_id IS NOT NULL) AND "
                                            '(resource_id = depot_id))\n'
                                            "    WHEN 'shift'::text THEN ((shift_id IS NOT NULL) AND "
                                            '(resource_id = shift_id))\n'
                                            "    WHEN 'prediction'::text THEN ((prediction_id IS NOT NULL) "
                                            'AND (resource_id = prediction_id))\n'
                                            "    WHEN 'optimization'::text THEN ((optimization_id IS NOT "
                                            'NULL) AND (resource_id = optimization_id))\n'
                                            "    WHEN 'analysis'::text THEN ((analysis_id IS NOT NULL) AND "
                                            '(resource_id = analysis_id))\n'
                                            "    WHEN 'revision'::text THEN ((revision_id IS NOT NULL) AND "
                                            '(resource_id = revision_id))\n'
                                            "    WHEN 'auxiliary_trip'::text THEN ((auxiliary_trip_id IS NOT "
                                            'NULL) AND (resource_id = auxiliary_trip_id))\n'
                                            "    WHEN 'private_stop'::text THEN ((private_stop_id IS NOT "
                                            'NULL) AND (resource_id = private_stop_id))\n'
                                            '    ELSE false\n'
                                            'END)',
 'workspace_schema_state_clock_check': 'isfinite(installed_at)',
 'workspace_schema_state_singleton_check': 'id',
 'workspace_schema_state_version_check': "((schema_version = 1) AND (phase = 'expansion'::text))"}

ROLE_PERMISSIONS = {
    'elettra_workspace_api': {
        'personal_workspaces': {'select':'*','insert':('id','owner_user_id','agency_id')},
        'workspace_resource_links': {'select':'*'},
        'personal_workspace_preferences': {'select':'*','insert':('user_id','workspace_id'),'update':('workspace_id',)},
        'workspace_schema_state': {'select':'*'},
        'users': {'select':('id','role')},'gtfs_agencies': {'select':('id',)},
    },
    'elettra_workspace_mapper': {
        'personal_workspaces': {'select':'*','insert':('id','owner_user_id','agency_id')},
        'workspace_resource_links': {'select':'*','insert':('workspace_id','owner_user_id','resource_kind','resource_id',*(k+'_id' for k in RESOURCE_TARGETS))},
        'personal_workspace_preferences': {'select':'*'},
        'workspace_schema_state': {'select':'*'},
        'users': {'select':('id','role')},'gtfs_agencies': {'select':('id',)},
        'buses_models': {'select':('id','user_id')},'buses': {'select':('id','user_id','bus_model_id')},
        'depots': {'select':('id','user_id','stop_id')},'shifts': {'select':('id','bus_id')},
        'prediction_runs': {'select':('id','user_id','shift_id','bus_model_id','yearly_analysis_id','agency_id_at_creation')},
        'optimization_runs': {'select':('id','user_id','bus_model_id','agency_id_at_creation')},
        'yearly_analysis': {'select':('id','optimization_run_id','agency_id_at_creation')},
        'yearly_analysis_weather_revisions': {'select':('id','yearly_analysis_id')},
        'gtfs_trips': {'select':('id','status','route_id')},'gtfs_routes': {'select':('id','agency_id')},
        'gtfs_stops': {'select':('id',)},'gtfs_stops_times': {'select':('trip_id','stop_id')},
        'shifts_structures': {'select':('shift_id','trip_id')},'trip_predictions': {'select':('prediction_run_id','trip_id')},
    },
}
