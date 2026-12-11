--
-- PostgreSQL database dump
--


-- Dumped from database version 16.10
-- Dumped by pg_dump version 16.10 (Ubuntu 16.10-0ubuntu0.24.04.1)

SET statement_timeout = 0;
SET lock_timeout = 0;
SET idle_in_transaction_session_timeout = 0;
SET client_encoding = 'UTF8';
SET standard_conforming_strings = on;
SELECT pg_catalog.set_config('search_path', '', false);
SET check_function_bodies = false;
SET xmloption = content;
SET client_min_messages = warning;
SET row_security = off;

--
-- Name: pgcrypto; Type: EXTENSION; Schema: -; Owner: -
--

CREATE EXTENSION IF NOT EXISTS pgcrypto WITH SCHEMA public;


--
-- Name: EXTENSION pgcrypto; Type: COMMENT; Schema: -; Owner:
--

COMMENT ON EXTENSION pgcrypto IS 'cryptographic functions';


--
-- Name: sim_status; Type: TYPE; Schema: public; Owner: admin
--

CREATE TYPE public.sim_status AS ENUM (
    'pending',
    'running',
    'completed',
    'failed'
);


-- Owner will be set automatically for type sim_status

--
-- Name: simstatus; Type: TYPE; Schema: public; Owner: admin
--

CREATE TYPE public.simstatus AS ENUM (
    'pending',
    'running',
    'completed',
    'failed'
);


-- Owner will be set automatically for type simstatus

--
-- Name: trip_status; Type: TYPE; Schema: public; Owner: admin
--

CREATE TYPE public.trip_status AS ENUM (
    'gtfs',
    'depot',
    'school',
    'service',
    'other',
    'transfer'
);


-- Owner will be set automatically for type trip_status

SET default_tablespace = '';

SET default_table_access_method = heap;

--
-- Name: buses; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.buses (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    name text NOT NULL,
    specs jsonb DEFAULT '{}'::jsonb NOT NULL,
    bus_model_id uuid
);


-- Owner will be set automatically for table buses

--
-- Name: buses_models; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.buses_models (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    manufacturer text,
    specs jsonb DEFAULT '{}'::jsonb NOT NULL,
    description character varying,
    user_id uuid NOT NULL
);


-- Owner will be set automatically for table buses_models

--
-- Name: depots; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.depots (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    name text NOT NULL,
    address text,
    features jsonb,
    stop_id uuid
);


-- Owner will be set automatically for table depots

--
-- Name: elevation_profile_cleanup_jobs; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.elevation_profile_cleanup_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    trip_id uuid NOT NULL,
    payload jsonb NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    lease_expires_at timestamp with time zone,
    worker_id text,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT elevation_profile_cleanup_jobs_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT elevation_profile_cleanup_jobs_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'processing'::text, 'succeeded'::text, 'failed'::text])))
);


-- Owner will be set automatically for table elevation_profile_cleanup_jobs

--
-- Name: elevation_profile_jobs; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.elevation_profile_jobs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    trip_id uuid NOT NULL,
    payload jsonb NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    attempts integer DEFAULT 0 NOT NULL,
    available_at timestamp with time zone DEFAULT now() NOT NULL,
    lease_expires_at timestamp with time zone,
    worker_id text,
    last_error text,
    algorithm_version text,
    roads_release text,
    output_object_name text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    updated_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    CONSTRAINT elevation_profile_jobs_attempts_check CHECK ((attempts >= 0)),
    CONSTRAINT elevation_profile_jobs_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'processing'::text, 'succeeded'::text, 'failed'::text])))
);


-- Owner will be set automatically for table elevation_profile_jobs

--
-- Name: gtfs_agencies; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.gtfs_agencies (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    gtfs_agency_id text NOT NULL,
    agency_name text NOT NULL,
    agency_url text NOT NULL,
    agency_timezone text NOT NULL,
    agency_lang text,
    agency_phone text,
    agency_fare_url text,
    agency_email text
);


-- Owner will be set automatically for table gtfs_agencies

--
-- Name: gtfs_calendar; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.gtfs_calendar (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    service_id text NOT NULL,
    monday integer NOT NULL,
    tuesday integer NOT NULL,
    wednesday integer NOT NULL,
    thursday integer NOT NULL,
    friday integer NOT NULL,
    saturday integer NOT NULL,
    sunday integer NOT NULL,
    start_date date NOT NULL,
    end_date date NOT NULL
);


-- Owner will be set automatically for table gtfs_calendar

--
-- Name: gtfs_routes; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.gtfs_routes (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    route_id text NOT NULL,
    agency_id uuid NOT NULL,
    route_short_name text,
    route_long_name text,
    route_desc text,
    route_type integer,
    route_url text,
    route_color text,
    route_text_color text,
    route_sort_order integer,
    continuous_pickup integer,
    continuous_drop_off integer,
    gtfs_file_date date DEFAULT '2025-04-14'::date NOT NULL,
    gtfs_year integer DEFAULT 2025 NOT NULL
);


-- Owner will be set automatically for table gtfs_routes

--
-- Name: gtfs_stops; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.gtfs_stops (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    stop_id text NOT NULL,
    stop_code text,
    stop_name text,
    stop_desc text,
    stop_lat double precision,
    stop_lon double precision,
    zone_id text,
    stop_url text,
    location_type integer,
    parent_station text,
    stop_timezone text,
    wheelchair_boarding integer,
    platform_code text,
    level_id text,
    CONSTRAINT stop_lat_check CHECK (((stop_lat IS NULL) OR ((stop_lat >= ('-90'::integer)::double precision) AND (stop_lat <= (90)::double precision)))),
    CONSTRAINT stop_lon_check CHECK (((stop_lon IS NULL) OR ((stop_lon >= ('-180'::integer)::double precision) AND (stop_lon <= (180)::double precision))))
);


-- Owner will be set automatically for table gtfs_stops

--
-- Name: gtfs_stops_times; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.gtfs_stops_times (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    trip_id uuid NOT NULL,
    arrival_time text,
    departure_time text,
    stop_id uuid NOT NULL,
    stop_sequence integer,
    stop_headsign text,
    pickup_type integer,
    drop_off_type integer,
    shape_dist_traveled double precision,
    timepoint integer,
    continuous_pickup integer,
    continuous_drop_off integer
);


-- Owner will be set automatically for table gtfs_stops_times

--
-- Name: gtfs_trips; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.gtfs_trips (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    route_id uuid NOT NULL,
    service_id uuid NOT NULL,
    gtfs_service_id text NOT NULL,
    trip_id text NOT NULL,
    trip_headsign text,
    trip_short_name text,
    direction_id integer,
    block_id text,
    shape_id text,
    wheelchair_accessible integer,
    bikes_allowed integer,
    start_stop_name character varying,
    end_stop_name character varying,
    departure_time character varying,
    arrival_time character varying,
    status public.trip_status DEFAULT 'gtfs'::public.trip_status NOT NULL
);


-- Owner will be set automatically for table gtfs_trips

--
-- Name: shifts; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.shifts (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    bus_id uuid,
    service_weekday text,
    programme jsonb
);


-- Owner will be set automatically for table shifts

--
-- Name: shifts_structures; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.shifts_structures (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    trip_id uuid NOT NULL,
    shift_id uuid NOT NULL,
    sequence_number integer NOT NULL
);


-- Owner will be set automatically for table shifts_structures

--
-- Name: prediction_runs; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.prediction_runs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    shift_id uuid NOT NULL,
    bus_model_id uuid NOT NULL,
    yearly_analysis_id uuid,
    model_name text NOT NULL,
    prediction_stack text DEFAULT 'legacy' NOT NULL,
    auxiliary_estimator_release text,
    external_temp_celsius numeric NOT NULL,
    auxiliary_heating_type text DEFAULT 'default' NOT NULL,
    occupancy_percent numeric DEFAULT 50 NOT NULL,
    contextual_parameters jsonb,
    summary jsonb,
    status text DEFAULT 'pending' NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone
);

-- Owner will be set automatically for table prediction_runs

--
-- Name: trip_predictions; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.trip_predictions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    prediction_run_id uuid NOT NULL,
    trip_id uuid NOT NULL,
    sequence_number integer NOT NULL,
    prediction_kwh numeric NOT NULL,
    prediction_median_kwh numeric,
    drivetrain_kwh numeric,
    auxiliary_kwh numeric,
    mass_sensitivity_kwh_per_kwh_batt numeric,
    quantiles jsonb,
    component_breakdown jsonb
);

-- Owner will be set automatically for table trip_predictions

--
-- Name: optimization_runs; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.optimization_runs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    user_id uuid NOT NULL,
    bus_model_id uuid,
    mode text NOT NULL,
    status text DEFAULT 'pending' NOT NULL,
    input_params jsonb NOT NULL,
    prediction_run_ids jsonb,
    results jsonb,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    name text,
    CONSTRAINT optimization_runs_mode_check CHECK ((mode = ANY (ARRAY['battery_only'::text, 'charging_only'::text, 'joint'::text])))
);

-- Owner will be set automatically for table optimization_runs

--
-- Name: users; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.users (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    company_id uuid NOT NULL,
    email text NOT NULL,
    full_name text NOT NULL,
    password_hash text NOT NULL,
    role text NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT users_role_check CHECK ((role = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text])))
);


-- Owner will be set automatically for table users

--
-- Name: variants; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.variants (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    route_id uuid NOT NULL,
    variant_num integer NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    shape_id character varying NOT NULL,
    CONSTRAINT variants_variant_num_check CHECK ((variant_num > 0))
);


-- Owner will be set automatically for table variants

--
-- Name: weather_temperature_series; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.weather_temperature_series (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    latitude numeric(8,5) NOT NULL,
    longitude numeric(9,5) NOT NULL,
    requested_latitude numeric(8,5) NOT NULL,
    requested_longitude numeric(9,5) NOT NULL,
    provider text NOT NULL,
    openmeteo_model text NOT NULL,
    processing_version text NOT NULL,
    status text NOT NULL,
    pvgis_months_selected jsonb NOT NULL,
    pvgis_metadata jsonb DEFAULT '{}'::jsonb NOT NULL,
    openmeteo_metadata jsonb DEFAULT '[]'::jsonb NOT NULL,
    row_count integer NOT NULL,
    generated_at timestamp with time zone DEFAULT now() NOT NULL,
    applied_at timestamp with time zone,
    rolled_back_at timestamp with time zone,
    CONSTRAINT weather_temperature_series_latitude_check CHECK (((latitude >= '-90'::integer) AND (latitude <= 90::integer))),
    CONSTRAINT weather_temperature_series_longitude_check CHECK (((longitude >= '-180'::integer) AND (longitude <= 180::integer))),
    CONSTRAINT weather_temperature_series_row_count_check CHECK ((row_count = 8760)),
    CONSTRAINT weather_temperature_series_status_check CHECK ((status = ANY (ARRAY['applied'::text, 'superseded'::text, 'rolled_back'::text])))
);


-- Owner will be set automatically for table weather_temperature_series

--
-- Name: weather_temperature_clusters; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.weather_temperature_clusters (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    latitude numeric(8,5) NOT NULL,
    longitude numeric(9,5) NOT NULL,
    k integer NOT NULL,
    start_time character varying(5) NOT NULL,
    end_time character varying(5) NOT NULL,
    cluster_id integer NOT NULL,
    centroid_daily_avg_temp real NOT NULL,
    occurrences integer NOT NULL,
    temperature_series_id uuid,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT ck_wtc_lat_range CHECK (((latitude >= ('-90'::integer)::numeric) AND (latitude <= (90)::numeric))),
    CONSTRAINT ck_wtc_lon_range CHECK (((longitude >= ('-180'::integer)::numeric) AND (longitude <= (180)::numeric)))
);


-- Owner will be set automatically for table weather_temperature_clusters

--
-- Name: weather_measurements; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.weather_measurements (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    time_utc timestamp with time zone NOT NULL,
    latitude numeric(8,5) NOT NULL,
    longitude numeric(9,5) NOT NULL,
    temp_air real,
    temp_air_original real,
    relative_humidity real,
    ghi real,
    dni real,
    dhi real,
    ir_h real,
    wind_speed real,
    wind_direction real,
    pressure integer,
    CONSTRAINT ck_lat_range CHECK (((latitude >= ('-90'::integer)::numeric) AND (latitude <= (90)::numeric))),
    CONSTRAINT ck_lon_range CHECK (((longitude >= ('-180'::integer)::numeric) AND (longitude <= (180)::numeric))),
    CONSTRAINT weather_measurements_pressure_check CHECK ((pressure > 0)),
    CONSTRAINT weather_measurements_relative_humidity_check CHECK (((relative_humidity >= (0)::double precision) AND (relative_humidity <= (100)::double precision))),
    CONSTRAINT weather_measurements_wind_direction_check CHECK (((wind_direction >= (0)::double precision) AND (wind_direction < (360)::double precision))),
    CONSTRAINT weather_measurements_wind_speed_check CHECK ((wind_speed >= (0)::double precision))
);


-- Owner will be set automatically for table weather_measurements

--
-- Name: yearly_analysis; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.yearly_analysis (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    optimization_run_id uuid,
    weather_temperature_series_id uuid,
    weather_cluster_k integer,
    weather_cluster_start_time character varying(5),
    weather_cluster_end_time character varying(5),
    name text NOT NULL,
    features jsonb DEFAULT '{}'::jsonb NOT NULL,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    CONSTRAINT yearly_analysis_weather_cluster_k_check CHECK (((weather_cluster_k IS NULL) OR (weather_cluster_k > 0)))
);


-- Owner will be set automatically for table yearly_analysis

--
-- Name: yearly_analysis_weather_revisions; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.yearly_analysis_weather_revisions (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    yearly_analysis_id uuid NOT NULL,
    previous_temperature_series_id uuid,
    new_temperature_series_id uuid,
    previous_cluster_k integer,
    previous_cluster_start_time character varying(5),
    previous_cluster_end_time character varying(5),
    previous_features jsonb NOT NULL,
    previous_prediction_run_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    new_prediction_run_ids jsonb DEFAULT '[]'::jsonb NOT NULL,
    status text DEFAULT 'pending'::text NOT NULL,
    last_error text,
    created_at timestamp with time zone DEFAULT now() NOT NULL,
    completed_at timestamp with time zone,
    rolled_back_at timestamp with time zone,
    CONSTRAINT yearly_analysis_weather_revisions_status_check CHECK ((status = ANY (ARRAY['pending'::text, 'completed'::text, 'failed'::text, 'rolled_back'::text])))
);


-- Owner will be set automatically for table yearly_analysis_weather_revisions

--
-- Name: buses_manufacturers; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.buses_manufacturers (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL
);


-- Owner will be set automatically for table buses_manufacturers

--
-- Name: buses_models_refs; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.buses_models_refs (
    id uuid DEFAULT gen_random_uuid() NOT NULL,
    name text NOT NULL,
    buses_manufacturer_id uuid NOT NULL
);


-- Owner will be set automatically for table buses_models_refs

--
-- Name: buses_lca_data; Type: TABLE; Schema: public; Owner: admin
--

CREATE TABLE public.buses_lca_data (
    id uuid NOT NULL,
    source_id integer NOT NULL,
    name text NOT NULL,
    description text,
    traffic_characteristics text,
    functional_unit character varying NOT NULL,
    size character varying,
    year integer NOT NULL,
    vehicle_subtype character varying,
    powertrain character varying,
    geography character varying,
    passenger_capacity numeric,
    active boolean NOT NULL
);


-- Owner will be set automatically for table buses_lca_data

--
-- Name: buses bus_name_user_id_unique; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses
    ADD CONSTRAINT bus_name_user_id_unique UNIQUE (user_id, name);


--
-- Name: buses_models buses_models_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses_models
    ADD CONSTRAINT buses_models_pkey PRIMARY KEY (id);


--
-- Name: buses buses_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses
    ADD CONSTRAINT buses_pkey PRIMARY KEY (id);


--
-- Name: depots depots_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.depots
    ADD CONSTRAINT depots_pkey PRIMARY KEY (id);


--
-- Name: elevation_profile_cleanup_jobs elevation_profile_cleanup_jobs_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.elevation_profile_cleanup_jobs
    ADD CONSTRAINT elevation_profile_cleanup_jobs_pkey PRIMARY KEY (id);


--
-- Name: elevation_profile_cleanup_jobs elevation_profile_cleanup_jobs_trip_id_key; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.elevation_profile_cleanup_jobs
    ADD CONSTRAINT elevation_profile_cleanup_jobs_trip_id_key UNIQUE (trip_id);


--
-- Name: elevation_profile_jobs elevation_profile_jobs_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.elevation_profile_jobs
    ADD CONSTRAINT elevation_profile_jobs_pkey PRIMARY KEY (id);


--
-- Name: elevation_profile_jobs elevation_profile_jobs_trip_id_key; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.elevation_profile_jobs
    ADD CONSTRAINT elevation_profile_jobs_trip_id_key UNIQUE (trip_id);


--
-- Name: gtfs_agencies gtfs_agency_gtfs_agency_id_key; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_agencies
    ADD CONSTRAINT gtfs_agency_gtfs_agency_id_key UNIQUE (gtfs_agency_id);


--
-- Name: gtfs_agencies gtfs_agency_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_agencies
    ADD CONSTRAINT gtfs_agency_pkey PRIMARY KEY (id);


--
-- Name: gtfs_calendar gtfs_calendar_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_calendar
    ADD CONSTRAINT gtfs_calendar_pkey PRIMARY KEY (id);


--
-- Name: gtfs_routes gtfs_routes_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_routes
    ADD CONSTRAINT gtfs_routes_pkey PRIMARY KEY (id);


--
-- Name: gtfs_stops gtfs_stops_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_stops
    ADD CONSTRAINT gtfs_stops_pkey PRIMARY KEY (id);


--
-- Name: gtfs_stops_times gtfs_stops_times_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_stops_times
    ADD CONSTRAINT gtfs_stops_times_pkey PRIMARY KEY (id);


--
-- Name: gtfs_trips gtfs_trips_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_trips
    ADD CONSTRAINT gtfs_trips_pkey PRIMARY KEY (id);


--
-- Name: shifts shifts_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.shifts
    ADD CONSTRAINT shifts_pkey PRIMARY KEY (id);


--
-- Name: shifts_structures shifts_structures_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.shifts_structures
    ADD CONSTRAINT shifts_structures_pkey PRIMARY KEY (id);


--
-- Name: shifts_structures shifts_structures_unique; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.shifts_structures
    ADD CONSTRAINT shifts_structures_unique UNIQUE (trip_id, shift_id, sequence_number);


--
-- Name: prediction_runs prediction_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.prediction_runs
    ADD CONSTRAINT prediction_runs_pkey PRIMARY KEY (id);

ALTER TABLE ONLY public.prediction_runs
    ADD CONSTRAINT prediction_runs_prediction_stack_check CHECK ((prediction_stack = ANY (ARRAY['legacy'::text, 'vecto-g2'::text, 'vecto-g3'::text, 'vecto-g0-transfer'::text])));


--
-- Name: optimization_runs optimization_runs_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.optimization_runs
    ADD CONSTRAINT optimization_runs_pkey PRIMARY KEY (id);


--
-- Name: trip_predictions trip_predictions_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.trip_predictions
    ADD CONSTRAINT trip_predictions_pkey PRIMARY KEY (id);


--
-- Name: weather_measurements uq_weather_time_lat_lon; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.weather_measurements
    ADD CONSTRAINT uq_weather_time_lat_lon UNIQUE (time_utc, latitude, longitude);


--
-- Name: buses_models user_buses_models_name_unique; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses_models
    ADD CONSTRAINT user_buses_models_name_unique UNIQUE (name, user_id);


--
-- Name: users users_email_key; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_email_key UNIQUE (email);


--
-- Name: users users_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_pkey PRIMARY KEY (id);


--
-- Name: variants variants_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.variants
    ADD CONSTRAINT variants_pkey PRIMARY KEY (id);


--
-- Name: variants variants_route_variant_key; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.variants
    ADD CONSTRAINT variants_route_variant_key UNIQUE (route_id, variant_num);

--
-- Name: weather_temperature_series weather_temperature_series_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.weather_temperature_series
    ADD CONSTRAINT weather_temperature_series_pkey PRIMARY KEY (id);


--
-- Name: weather_temperature_clusters weather_temperature_clusters_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.weather_temperature_clusters
    ADD CONSTRAINT weather_temperature_clusters_pkey PRIMARY KEY (id);


--
-- Name: weather_temperature_clusters uq_weather_temp_clusters_config_cluster; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.weather_temperature_clusters
    ADD CONSTRAINT uq_weather_temp_clusters_config_cluster UNIQUE (latitude, longitude, k, start_time, end_time, cluster_id);


--
-- Name: weather_measurements weather_measurements_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.weather_measurements
    ADD CONSTRAINT weather_measurements_pkey PRIMARY KEY (id);


--
-- Name: yearly_analysis yearly_analysis_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.yearly_analysis
    ADD CONSTRAINT yearly_analysis_pkey PRIMARY KEY (id);


--
-- Name: yearly_analysis_weather_revisions yearly_analysis_weather_revisions_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.yearly_analysis_weather_revisions
    ADD CONSTRAINT yearly_analysis_weather_revisions_pkey PRIMARY KEY (id);


--
-- Name: buses_manufacturers buses_manufacturers_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses_manufacturers
    ADD CONSTRAINT buses_manufacturers_pkey PRIMARY KEY (id);


--
-- Name: buses_models_refs buses_models_refs_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses_models_refs
    ADD CONSTRAINT buses_models_refs_pkey PRIMARY KEY (id);


--
-- Name: buses_lca_data buses_lca_data_pkey; Type: CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses_lca_data
    ADD CONSTRAINT buses_lca_data_pkey PRIMARY KEY (id);


--
-- Name: depots_agency_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX depots_agency_id_idx ON public.depots USING btree (user_id);


--
-- Name: elevation_profile_cleanup_jobs_status_available_at_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX elevation_profile_cleanup_jobs_status_available_at_idx ON public.elevation_profile_cleanup_jobs USING btree (status, available_at);


--
-- Name: elevation_profile_jobs_status_available_at_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX elevation_profile_jobs_status_available_at_idx ON public.elevation_profile_jobs USING btree (status, available_at);


--
-- Name: gtfs_stops_times_trip_seq_udx; Type: INDEX; Schema: public; Owner: admin
--

CREATE UNIQUE INDEX gtfs_stops_times_trip_seq_udx ON public.gtfs_stops_times USING btree (trip_id, stop_sequence);


--
-- Name: gtfs_trips_trip_id_udx; Type: INDEX; Schema: public; Owner: admin
--

CREATE UNIQUE INDEX gtfs_trips_trip_id_udx ON public.gtfs_trips USING btree (trip_id);


--
-- Name: idx_buses_bus_model_id; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX idx_buses_bus_model_id ON public.buses USING btree (bus_model_id);


--
-- Name: idx_shifts_bus_id; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX idx_shifts_bus_id ON public.shifts USING btree (bus_id);


--
-- Name: ix_weather_temp_clusters_config; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX ix_weather_temp_clusters_config ON public.weather_temperature_clusters USING btree (latitude, longitude, k, start_time, end_time);


--
-- Name: ix_weather_lat_lon; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX ix_weather_lat_lon ON public.weather_measurements USING btree (latitude, longitude);


--
-- Name: ix_weather_time_brin; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX ix_weather_time_brin ON public.weather_measurements USING brin (time_utc);


--
-- Name: weather_temperature_series_active_coordinate_udx; Type: INDEX; Schema: public; Owner: admin
--

CREATE UNIQUE INDEX weather_temperature_series_active_coordinate_udx ON public.weather_temperature_series USING btree (latitude, longitude) WHERE (status = 'applied'::text);


--
-- Name: weather_temperature_series_coordinate_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX weather_temperature_series_coordinate_idx ON public.weather_temperature_series USING btree (latitude, longitude, generated_at DESC);


--
-- Name: shifts_name_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX shifts_name_idx ON public.shifts USING btree (name);


--
-- Name: shifts_structures_seq_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX shifts_structures_seq_idx ON public.shifts_structures USING btree (sequence_number);


--
-- Name: shifts_structures_shift_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX shifts_structures_shift_idx ON public.shifts_structures USING btree (shift_id);


--
-- Name: shifts_structures_trip_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX shifts_structures_trip_idx ON public.shifts_structures USING btree (trip_id);


--
-- Name: prediction_runs_shift_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX prediction_runs_shift_id_idx ON public.prediction_runs USING btree (shift_id);


--
-- Name: prediction_runs_bus_model_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX prediction_runs_bus_model_id_idx ON public.prediction_runs USING btree (bus_model_id);


--
-- Name: prediction_runs_yearly_analysis_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX prediction_runs_yearly_analysis_id_idx ON public.prediction_runs USING btree (yearly_analysis_id);


--
-- Name: optimization_runs_user_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX optimization_runs_user_id_idx ON public.optimization_runs USING btree (user_id);


--
-- Name: optimization_runs_bus_model_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX optimization_runs_bus_model_id_idx ON public.optimization_runs USING btree (bus_model_id);


--
-- Name: trip_predictions_run_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX trip_predictions_run_id_idx ON public.trip_predictions USING btree (prediction_run_id);


--
-- Name: variants_route_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX variants_route_id_idx ON public.variants USING btree (route_id);


--
-- Name: yearly_analysis_optimization_run_id_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX yearly_analysis_optimization_run_id_idx ON public.yearly_analysis USING btree (optimization_run_id);


--
-- Name: yearly_analysis_weather_temperature_series_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX yearly_analysis_weather_temperature_series_idx ON public.yearly_analysis USING btree (weather_temperature_series_id);


--
-- Name: yearly_analysis_weather_revisions_analysis_created_idx; Type: INDEX; Schema: public; Owner: admin
--

CREATE INDEX yearly_analysis_weather_revisions_analysis_created_idx ON public.yearly_analysis_weather_revisions USING btree (yearly_analysis_id, created_at DESC);


--
-- Name: buses buses_bus_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses
    ADD CONSTRAINT buses_bus_model_id_fkey FOREIGN KEY (bus_model_id) REFERENCES public.buses_models(id) ON UPDATE CASCADE ON DELETE RESTRICT;


--
-- Name: buses_models buses_models_users_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses_models
    ADD CONSTRAINT buses_models_users_fk FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: buses buses_users_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses
    ADD CONSTRAINT buses_users_fk FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: depots depots_gtfs_stops_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.depots
    ADD CONSTRAINT depots_gtfs_stops_fk FOREIGN KEY (stop_id) REFERENCES public.gtfs_stops(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: depots depots_users_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.depots
    ADD CONSTRAINT depots_users_fk FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE CASCADE;


--
-- Name: elevation_profile_jobs elevation_profile_jobs_trip_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.elevation_profile_jobs
    ADD CONSTRAINT elevation_profile_jobs_trip_id_fkey FOREIGN KEY (trip_id) REFERENCES public.gtfs_trips(id) ON DELETE CASCADE;


--
-- Name: gtfs_routes gtfs_routes_agency_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_routes
    ADD CONSTRAINT gtfs_routes_agency_id_fkey FOREIGN KEY (agency_id) REFERENCES public.gtfs_agencies(id);


--
-- Name: gtfs_stops_times gtfs_stops_times_stop_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_stops_times
    ADD CONSTRAINT gtfs_stops_times_stop_id_fkey FOREIGN KEY (stop_id) REFERENCES public.gtfs_stops(id);


--
-- Name: gtfs_stops_times gtfs_stops_times_trip_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_stops_times
    ADD CONSTRAINT gtfs_stops_times_trip_id_fkey FOREIGN KEY (trip_id) REFERENCES public.gtfs_trips(id);


--
-- Name: gtfs_trips gtfs_trips_route_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_trips
    ADD CONSTRAINT gtfs_trips_route_id_fkey FOREIGN KEY (route_id) REFERENCES public.gtfs_routes(id);


--
-- Name: gtfs_trips gtfs_trips_service_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.gtfs_trips
    ADD CONSTRAINT gtfs_trips_service_fk FOREIGN KEY (service_id) REFERENCES public.gtfs_calendar(id);


--
-- Name: shifts shifts_bus_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.shifts
    ADD CONSTRAINT shifts_bus_id_fkey FOREIGN KEY (bus_id) REFERENCES public.buses(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: shifts_structures shifts_structures_shift_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.shifts_structures
    ADD CONSTRAINT shifts_structures_shift_fk FOREIGN KEY (shift_id) REFERENCES public.shifts(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: shifts_structures shifts_structures_trip_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.shifts_structures
    ADD CONSTRAINT shifts_structures_trip_fk FOREIGN KEY (trip_id) REFERENCES public.gtfs_trips(id) ON UPDATE CASCADE ON DELETE CASCADE;


--
-- Name: prediction_runs prediction_runs_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.prediction_runs
    ADD CONSTRAINT prediction_runs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: prediction_runs prediction_runs_shift_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.prediction_runs
    ADD CONSTRAINT prediction_runs_shift_id_fkey FOREIGN KEY (shift_id) REFERENCES public.shifts(id) ON DELETE CASCADE;


--
-- Name: prediction_runs prediction_runs_bus_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.prediction_runs
    ADD CONSTRAINT prediction_runs_bus_model_id_fkey FOREIGN KEY (bus_model_id) REFERENCES public.buses_models(id) ON DELETE RESTRICT;


--
-- Name: prediction_runs prediction_runs_yearly_analysis_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.prediction_runs
    ADD CONSTRAINT prediction_runs_yearly_analysis_id_fkey FOREIGN KEY (yearly_analysis_id) REFERENCES public.yearly_analysis(id) ON DELETE SET NULL;


--
-- Name: optimization_runs optimization_runs_user_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.optimization_runs
    ADD CONSTRAINT optimization_runs_user_id_fkey FOREIGN KEY (user_id) REFERENCES public.users(id) ON DELETE SET NULL;


--
-- Name: optimization_runs optimization_runs_bus_model_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.optimization_runs
    ADD CONSTRAINT optimization_runs_bus_model_id_fkey FOREIGN KEY (bus_model_id) REFERENCES public.buses_models(id) ON DELETE RESTRICT;


--
-- Name: trip_predictions trip_predictions_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.trip_predictions
    ADD CONSTRAINT trip_predictions_run_id_fkey FOREIGN KEY (prediction_run_id) REFERENCES public.prediction_runs(id) ON DELETE CASCADE;


--
-- Name: trip_predictions trip_predictions_trip_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.trip_predictions
    ADD CONSTRAINT trip_predictions_trip_id_fkey FOREIGN KEY (trip_id) REFERENCES public.gtfs_trips(id) ON DELETE CASCADE;


--
-- Name: users users_gtfs_agencies_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.users
    ADD CONSTRAINT users_gtfs_agencies_id_fkey FOREIGN KEY (company_id) REFERENCES public.gtfs_agencies(id) ON DELETE CASCADE;


--
-- Name: variants variants_gtfs_routes_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.variants
    ADD CONSTRAINT variants_gtfs_routes_id_fkey FOREIGN KEY (route_id) REFERENCES public.gtfs_routes(id) ON DELETE CASCADE;


--
-- Name: weather_temperature_clusters weather_temperature_clusters_series_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.weather_temperature_clusters
    ADD CONSTRAINT weather_temperature_clusters_series_id_fkey FOREIGN KEY (temperature_series_id) REFERENCES public.weather_temperature_series(id) ON DELETE SET NULL;


--
-- Name: yearly_analysis yearly_analysis_optimization_run_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.yearly_analysis
    ADD CONSTRAINT yearly_analysis_optimization_run_id_fkey FOREIGN KEY (optimization_run_id) REFERENCES public.optimization_runs(id) ON DELETE SET NULL;


--
-- Name: yearly_analysis yearly_analysis_weather_temperature_series_id_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.yearly_analysis
    ADD CONSTRAINT yearly_analysis_weather_temperature_series_id_fkey FOREIGN KEY (weather_temperature_series_id) REFERENCES public.weather_temperature_series(id) ON DELETE SET NULL;


--
-- Name: yearly_analysis_weather_revisions yearly_analysis_weather_revisions_analysis_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.yearly_analysis_weather_revisions
    ADD CONSTRAINT yearly_analysis_weather_revisions_analysis_fkey FOREIGN KEY (yearly_analysis_id) REFERENCES public.yearly_analysis(id) ON DELETE CASCADE;


--
-- Name: yearly_analysis_weather_revisions yearly_analysis_weather_revisions_previous_series_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.yearly_analysis_weather_revisions
    ADD CONSTRAINT yearly_analysis_weather_revisions_previous_series_fkey FOREIGN KEY (previous_temperature_series_id) REFERENCES public.weather_temperature_series(id) ON DELETE SET NULL;


--
-- Name: yearly_analysis_weather_revisions yearly_analysis_weather_revisions_new_series_fkey; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.yearly_analysis_weather_revisions
    ADD CONSTRAINT yearly_analysis_weather_revisions_new_series_fkey FOREIGN KEY (new_temperature_series_id) REFERENCES public.weather_temperature_series(id) ON DELETE SET NULL;


--
-- Name: buses_models_refs buses_models_refs_manufacturer_fk; Type: FK CONSTRAINT; Schema: public; Owner: admin
--

ALTER TABLE ONLY public.buses_models_refs
    ADD CONSTRAINT buses_models_refs_manufacturer_fk FOREIGN KEY (buses_manufacturer_id) REFERENCES public.buses_manufacturers(id);


--
-- PostgreSQL database dump complete
--


-- Content-addressed inputs used by operational HVAC policies. Existing runs
-- and mutable weather tables are not rewritten or backfilled.
CREATE TABLE IF NOT EXISTS public.hvac_weather_snapshots (
    sha256 varchar(64) PRIMARY KEY,
    payload jsonb NOT NULL,
    created_at timestamptz NOT NULL DEFAULT now(),
    CONSTRAINT hvac_weather_sha256_check CHECK (sha256 ~ '^[0-9a-f]{64}$')
);

CREATE OR REPLACE FUNCTION public.reject_hvac_weather_snapshot_update()
RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION 'HVAC weather snapshots are immutable';
END;
$$;
DROP TRIGGER IF EXISTS hvac_weather_snapshot_immutable ON public.hvac_weather_snapshots;
CREATE TRIGGER hvac_weather_snapshot_immutable
BEFORE UPDATE ON public.hvac_weather_snapshots
FOR EACH ROW EXECUTE FUNCTION public.reject_hvac_weather_snapshot_update();

-- Incremental schema foundation: 012_auth_attempt_counters.sql
-- Shared sliding windows for anonymous authentication requests and failures.
-- Identities are HMACs, not plaintext IPs, email addresses, passwords or tokens.
CREATE TABLE IF NOT EXISTS public.auth_attempt_counters (
    key_hash varchar(64) PRIMARY KEY,
    events timestamptz[] NOT NULL DEFAULT '{}'::timestamptz[],
    expires_at timestamptz NOT NULL,
    CONSTRAINT auth_attempt_counters_key_hash_check CHECK (key_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT auth_attempt_counters_events_check CHECK (cardinality(events) <= 1000)
);
CREATE INDEX IF NOT EXISTS auth_attempt_counters_expires_at_idx
    ON public.auth_attempt_counters (expires_at);

-- Incremental schema foundation: 013_supervision_schema.sql
-- Database foundations only: no role assignment, activation, session or event backfill.
-- Run as the migration owner with CREATEROLE, never as the application writer.
BEGIN;

DO $roles$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'elettra_audit_writer') THEN
        CREATE ROLE elettra_audit_writer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname = 'elettra_audit_maintainer') THEN
        CREATE ROLE elettra_audit_maintainer NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF EXISTS (
        SELECT 1 FROM pg_roles
        WHERE rolname IN ('elettra_audit_writer', 'elettra_audit_maintainer')
          AND (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls)
    ) THEN
        RAISE EXCEPTION 'Audit group roles must be unprivileged NOLOGIN roles';
    END IF;
END;
$roles$;

ALTER TABLE public.users DROP CONSTRAINT IF EXISTS users_role_check;
ALTER TABLE public.users ADD CONSTRAINT users_role_check
    CHECK (role = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text, 'supervisor'::text]));

CREATE TABLE IF NOT EXISTS public.supervision_state (
    id boolean NOT NULL DEFAULT true,
    schema_version integer NOT NULL DEFAULT 1,
    installed_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    activated_at timestamptz,
    CONSTRAINT supervision_state_pkey PRIMARY KEY (id),
    CONSTRAINT supervision_state_singleton_check CHECK (id),
    CONSTRAINT supervision_state_version_check CHECK (schema_version = 1),
    CONSTRAINT supervision_state_activation_check CHECK (activated_at IS NULL OR activated_at >= installed_at)
);
INSERT INTO public.supervision_state (id) VALUES (true) ON CONFLICT (id) DO NOTHING;

-- Snapshot IDs deliberately have no foreign keys: deleted accounts/agencies
-- must not erase the session history. Authentication still checks the live user.
CREATE TABLE IF NOT EXISTS public.auth_sessions (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    user_id uuid NOT NULL,
    agency_id_at_login uuid NOT NULL,
    agency_name_at_login varchar(500) NOT NULL,
    created_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    expires_at timestamptz NOT NULL,
    last_seen_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    ended_at timestamptz,
    end_reason varchar(32),
    CONSTRAINT auth_sessions_pkey PRIMARY KEY (id),
    CONSTRAINT auth_sessions_agency_name_check CHECK (char_length(btrim(agency_name_at_login)) > 0),
    CONSTRAINT auth_sessions_expiry_check CHECK (expires_at > created_at),
    CONSTRAINT auth_sessions_seen_check CHECK (last_seen_at >= created_at AND last_seen_at <= expires_at),
    CONSTRAINT auth_sessions_end_check CHECK (
        (ended_at IS NULL AND end_reason IS NULL) OR
        (ended_at IS NOT NULL AND ended_at >= created_at AND end_reason IS NOT NULL
         AND end_reason = ANY (ARRAY['logout'::text, 'password_changed'::text, 'identity_changed'::text,
             'role_changed'::text, 'agency_changed'::text, 'account_deleted'::text, 'operator_revoked'::text]))
    )
);
CREATE INDEX IF NOT EXISTS auth_sessions_user_created_idx ON public.auth_sessions (user_id, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS auth_sessions_agency_created_idx ON public.auth_sessions (agency_id_at_login, created_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS auth_sessions_active_seen_idx ON public.auth_sessions (user_id, last_seen_at DESC) WHERE ended_at IS NULL;
CREATE INDEX IF NOT EXISTS auth_sessions_expiry_idx ON public.auth_sessions (expires_at);
CREATE INDEX IF NOT EXISTS auth_sessions_retention_idx ON public.auth_sessions (LEAST(expires_at, ended_at));

CREATE TABLE IF NOT EXISTS public.audit_events (
    id uuid NOT NULL DEFAULT gen_random_uuid(),
    schema_version integer NOT NULL DEFAULT 1,
    occurred_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    category varchar(16) NOT NULL,
    action varchar(64) NOT NULL,
    outcome varchar(16) NOT NULL,
    actor_kind varchar(16) NOT NULL,
    actor_user_id uuid,
    actor_role varchar(16),
    actor_agency_id uuid,
    actor_agency_name varchar(500),
    owner_user_id uuid,
    resource_agency_id uuid,
    resource_agency_name varchar(500),
    resource_type varchar(64),
    resource_id uuid,
    session_id uuid,
    request_id uuid,
    operation_id uuid,
    reason_code varchar(100),
    metadata jsonb NOT NULL DEFAULT '{}'::jsonb,
    subject_hash varchar(64),
    ip_hash varchar(64),
    hash_key_version varchar(32),
    deduplication_key varchar(200) NOT NULL,
    CONSTRAINT audit_events_pkey PRIMARY KEY (id),
    CONSTRAINT audit_events_deduplication_key_key UNIQUE (deduplication_key),
    CONSTRAINT audit_events_version_check CHECK (schema_version = 1),
    CONSTRAINT audit_events_category_check CHECK (category = ANY (ARRAY['activity'::text, 'security'::text])),
    CONSTRAINT audit_events_action_check CHECK (action = ANY (ARRAY[
        'auth.login_succeeded'::text, 'auth.logout'::text, 'auth.login_failed'::text,
        'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text,
        'auth.authorization_denied'::text, 'auth.session_revoked'::text,
        'account.created'::text, 'account.updated'::text, 'account.deleted'::text,
        'account.password_changed'::text, 'account.role_changed'::text, 'account.agency_changed'::text,
        'work.created'::text, 'work.updated'::text, 'work.deleted'::text,
        'simulation.submitted'::text, 'simulation.started'::text, 'simulation.completed'::text,
        'simulation.failed'::text, 'supervision.detail_viewed'::text])),
    CONSTRAINT audit_events_action_category_check CHECK (
        (category = 'security') = (action = ANY (ARRAY['auth.login_failed'::text, 'auth.captcha_rejected'::text,
            'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text]))
    ),
    CONSTRAINT audit_events_outcome_check CHECK (outcome = ANY (ARRAY['succeeded'::text, 'failed'::text, 'denied'::text])),
    CONSTRAINT audit_events_actor_check CHECK (
        (actor_kind = 'user' AND actor_user_id IS NOT NULL AND actor_role IS NOT NULL
         AND actor_role = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text, 'supervisor'::text])) OR
        (actor_kind = ANY (ARRAY['anonymous'::text, 'system'::text]) AND actor_user_id IS NULL
         AND actor_role IS NULL AND actor_agency_id IS NULL AND actor_agency_name IS NULL AND session_id IS NULL)
    ),
    CONSTRAINT audit_events_actor_agency_check CHECK ((actor_agency_id IS NULL) = (actor_agency_name IS NULL)),
    CONSTRAINT audit_events_resource_agency_check CHECK ((resource_agency_id IS NULL) = (resource_agency_name IS NULL)),
    CONSTRAINT audit_events_metadata_check CHECK (jsonb_typeof(metadata) = 'object' AND octet_length(metadata::text) <= 8192),
    CONSTRAINT audit_events_subject_hash_check CHECK (subject_hash IS NULL OR subject_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT audit_events_ip_hash_check CHECK (ip_hash IS NULL OR ip_hash ~ '^[0-9a-f]{64}$'),
    CONSTRAINT audit_events_hash_version_check CHECK (
        ((subject_hash IS NOT NULL OR ip_hash IS NOT NULL) AND hash_key_version IS NOT NULL AND char_length(btrim(hash_key_version)) > 0)
        OR (subject_hash IS NULL AND ip_hash IS NULL AND hash_key_version IS NULL)
    ),
    CONSTRAINT audit_events_deduplication_check CHECK (char_length(btrim(deduplication_key)) > 0)
);
-- No event FK, including session_id: session cleanup cannot erase audit history.
CREATE INDEX IF NOT EXISTS audit_events_occurred_idx ON public.audit_events (occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_actor_idx ON public.audit_events (actor_user_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_owner_idx ON public.audit_events (owner_user_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_agency_idx ON public.audit_events (resource_agency_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_actor_agency_idx ON public.audit_events (actor_agency_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_resource_idx ON public.audit_events (resource_type, resource_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_session_idx ON public.audit_events (session_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_operation_idx ON public.audit_events (operation_id, occurred_at DESC, id DESC);
CREATE INDEX IF NOT EXISTS audit_events_retention_idx ON public.audit_events (category, occurred_at);

-- Null pairs identify historical/unrecorded context. No backfill is performed.
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS agency_id_at_creation uuid;
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS agency_name_at_creation varchar(500);
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS started_at timestamptz;
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS agency_id_at_creation uuid;
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS agency_name_at_creation varchar(500);
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS started_at timestamptz;
ALTER TABLE public.yearly_analysis ADD COLUMN IF NOT EXISTS agency_id_at_creation uuid;
ALTER TABLE public.yearly_analysis ADD COLUMN IF NOT EXISTS agency_name_at_creation varchar(500);
DO $contexts$
DECLARE target text;
BEGIN
    FOREACH target IN ARRAY ARRAY['prediction_runs', 'optimization_runs', 'yearly_analysis'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid = ('public.' || target)::regclass
                       AND conname = target || '_agency_context_check') THEN
            EXECUTE format('ALTER TABLE public.%I ADD CONSTRAINT %I CHECK '
                || '((agency_id_at_creation IS NULL AND agency_name_at_creation IS NULL) OR '
                || '(agency_id_at_creation IS NOT NULL AND agency_name_at_creation IS NOT NULL '
                || 'AND char_length(btrim(agency_name_at_creation)) > 0))', target, target || '_agency_context_check');
        END IF;
        EXECUTE format('CREATE INDEX IF NOT EXISTS %I ON public.%I (agency_id_at_creation, created_at DESC, id DESC)',
                       target || '_agency_created_idx', target);
    END LOOP;
END;
$contexts$;

CREATE OR REPLACE FUNCTION public.reject_audit_event_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    RAISE EXCEPTION 'Audit events are immutable' USING ERRCODE = '23514';
END;
$guard$;
DROP TRIGGER IF EXISTS audit_events_immutable ON public.audit_events;
CREATE TRIGGER audit_events_immutable BEFORE UPDATE ON public.audit_events
    FOR EACH ROW EXECUTE FUNCTION public.reject_audit_event_update();

CREATE OR REPLACE FUNCTION public.guard_auth_session_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.user_id, NEW.agency_id_at_login, NEW.agency_name_at_login, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.agency_id_at_login, OLD.agency_name_at_login, OLD.created_at, OLD.expires_at)
       OR NEW.last_seen_at < OLD.last_seen_at
       OR (OLD.ended_at IS NOT NULL AND ROW(NEW.ended_at, NEW.end_reason) IS DISTINCT FROM ROW(OLD.ended_at, OLD.end_reason)) THEN
        RAISE EXCEPTION 'Session identity, expiry and revocation are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
DROP TRIGGER IF EXISTS auth_sessions_guard ON public.auth_sessions;
CREATE TRIGGER auth_sessions_guard BEFORE UPDATE ON public.auth_sessions
    FOR EACH ROW EXECUTE FUNCTION public.guard_auth_session_update();

CREATE OR REPLACE FUNCTION public.guard_supervision_state_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.schema_version, NEW.installed_at) IS DISTINCT FROM ROW(OLD.id, OLD.schema_version, OLD.installed_at)
       OR (OLD.activated_at IS NOT NULL AND NEW.activated_at IS DISTINCT FROM OLD.activated_at) THEN
        RAISE EXCEPTION 'Supervision installation and activation history are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
DROP TRIGGER IF EXISTS supervision_state_guard ON public.supervision_state;
CREATE TRIGGER supervision_state_guard BEFORE UPDATE ON public.supervision_state
    FOR EACH ROW EXECUTE FUNCTION public.guard_supervision_state_update();

CREATE OR REPLACE FUNCTION public.guard_work_agency_context()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.agency_id_at_creation, NEW.agency_name_at_creation)
       IS DISTINCT FROM ROW(OLD.agency_id_at_creation, OLD.agency_name_at_creation) THEN
        RAISE EXCEPTION 'Work agency context is immutable, including legacy unknown context' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
DROP TRIGGER IF EXISTS prediction_runs_agency_context_guard ON public.prediction_runs;
CREATE TRIGGER prediction_runs_agency_context_guard BEFORE UPDATE ON public.prediction_runs
    FOR EACH ROW EXECUTE FUNCTION public.guard_work_agency_context();
DROP TRIGGER IF EXISTS optimization_runs_agency_context_guard ON public.optimization_runs;
CREATE TRIGGER optimization_runs_agency_context_guard BEFORE UPDATE ON public.optimization_runs
    FOR EACH ROW EXECUTE FUNCTION public.guard_work_agency_context();
DROP TRIGGER IF EXISTS yearly_analysis_agency_context_guard ON public.yearly_analysis;
CREATE TRIGGER yearly_analysis_agency_context_guard BEFORE UPDATE ON public.yearly_analysis
    FOR EACH ROW EXECUTE FUNCTION public.guard_work_agency_context();

REVOKE ALL ON public.audit_events, public.auth_sessions, public.supervision_state FROM PUBLIC;
REVOKE ALL ON public.audit_events, public.auth_sessions, public.supervision_state FROM elettra_audit_writer, elettra_audit_maintainer;
GRANT USAGE ON SCHEMA public TO elettra_audit_writer, elettra_audit_maintainer;
GRANT SELECT, INSERT ON public.audit_events, public.auth_sessions TO elettra_audit_writer;
GRANT UPDATE (last_seen_at, ended_at, end_reason) ON public.auth_sessions TO elettra_audit_writer;
GRANT SELECT ON public.supervision_state TO elettra_audit_writer;
GRANT SELECT, DELETE ON public.audit_events, public.auth_sessions TO elettra_audit_maintainer;
GRANT SELECT ON public.supervision_state TO elettra_audit_maintainer;
GRANT UPDATE (activated_at) ON public.supervision_state TO elettra_audit_maintainer;
REVOKE ALL ON FUNCTION public.reject_audit_event_update(), public.guard_auth_session_update(),
    public.guard_supervision_state_update(), public.guard_work_agency_context() FROM PUBLIC;

COMMIT;

-- Incremental simulation audit: 014_simulation_audit_operation.sql
-- Durable correlation for request batches and independent workers. No backfill.
BEGIN;
ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS audit_operation_id uuid;
ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS audit_operation_id uuid;
CREATE INDEX IF NOT EXISTS prediction_runs_audit_operation_idx ON public.prediction_runs(audit_operation_id);
CREATE INDEX IF NOT EXISTS optimization_runs_audit_operation_idx ON public.optimization_runs(audit_operation_id);

CREATE OR REPLACE FUNCTION public.guard_run_audit_operation() RETURNS trigger
LANGUAGE plpgsql SET search_path = pg_catalog AS $$
BEGIN
    IF NEW.audit_operation_id IS DISTINCT FROM OLD.audit_operation_id THEN
        RAISE EXCEPTION 'Simulation audit operation is immutable, including legacy unknown context' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$$;
DROP TRIGGER IF EXISTS prediction_runs_audit_operation_guard ON public.prediction_runs;
CREATE TRIGGER prediction_runs_audit_operation_guard BEFORE UPDATE ON public.prediction_runs
FOR EACH ROW EXECUTE FUNCTION public.guard_run_audit_operation();
DROP TRIGGER IF EXISTS optimization_runs_audit_operation_guard ON public.optimization_runs;
CREATE TRIGGER optimization_runs_audit_operation_guard BEFORE UPDATE ON public.optimization_runs
FOR EACH ROW EXECUTE FUNCTION public.guard_run_audit_operation();
COMMIT;

-- Incremental coverage foundation: 015_supervision_history_floors.sql
-- Durable coverage floors survive retention changes and database restores.
BEGIN;
ALTER TABLE public.supervision_state ADD COLUMN IF NOT EXISTS activity_history_from timestamptz;
ALTER TABLE public.supervision_state ADD COLUMN IF NOT EXISTS security_history_from timestamptz;
ALTER TABLE public.supervision_state ADD COLUMN IF NOT EXISTS sessions_history_from timestamptz;
CREATE OR REPLACE FUNCTION public.guard_supervision_state_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.schema_version, NEW.installed_at) IS DISTINCT FROM ROW(OLD.id, OLD.schema_version, OLD.installed_at)
       OR (OLD.activated_at IS NOT NULL AND NEW.activated_at IS DISTINCT FROM OLD.activated_at) THEN
        RAISE EXCEPTION 'Supervision installation and activation history are immutable' USING ERRCODE = '23514';
    END IF;
    IF (OLD.activity_history_from IS NOT NULL AND (NEW.activity_history_from IS NULL OR NEW.activity_history_from < OLD.activity_history_from))
       OR (OLD.security_history_from IS NOT NULL AND (NEW.security_history_from IS NULL OR NEW.security_history_from < OLD.security_history_from))
       OR (OLD.sessions_history_from IS NOT NULL AND (NEW.sessions_history_from IS NULL OR NEW.sessions_history_from < OLD.sessions_history_from)) THEN
        RAISE EXCEPTION 'Supervision coverage floors cannot move backwards' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_supervision_state_update() FROM PUBLIC;
GRANT UPDATE (activity_history_from,security_history_from,sessions_history_from)
    ON public.supervision_state TO elettra_audit_maintainer;
COMMIT;

-- Incremental schema expansion: 016_global_supervisor_storage.sql
-- Expand global-supervisor storage without changing any existing row.
-- Existing affiliated supervisors remain valid until the later coordinated cutover.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';

ALTER TABLE public.users ALTER COLUMN company_id DROP NOT NULL;
ALTER TABLE public.auth_sessions ALTER COLUMN agency_id_at_login DROP NOT NULL;
ALTER TABLE public.auth_sessions ALTER COLUMN agency_name_at_login DROP NOT NULL;
ALTER TABLE public.auth_sessions ADD COLUMN IF NOT EXISTS role_at_login text;

DO $checks$
BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.users'::regclass AND conname='users_agency_check') THEN
        ALTER TABLE public.users ADD CONSTRAINT users_agency_check CHECK (role = 'supervisor' OR company_id IS NOT NULL);
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.auth_sessions'::regclass AND conname='auth_sessions_role_check') THEN
        ALTER TABLE public.auth_sessions ADD CONSTRAINT auth_sessions_role_check CHECK (role_at_login IS NULL OR role_at_login = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text, 'supervisor'::text]));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conrelid='public.auth_sessions'::regclass AND conname='auth_sessions_agency_context_check') THEN
        ALTER TABLE public.auth_sessions ADD CONSTRAINT auth_sessions_agency_context_check CHECK (((role_at_login IS NULL OR role_at_login = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text])) AND agency_id_at_login IS NOT NULL AND agency_name_at_login IS NOT NULL) OR (role_at_login IS NOT NULL AND role_at_login = 'supervisor' AND agency_id_at_login IS NULL AND agency_name_at_login IS NULL));
    END IF;
END;
$checks$;
ALTER TABLE public.auth_sessions DROP CONSTRAINT IF EXISTS auth_sessions_agency_name_check;
ALTER TABLE public.auth_sessions ADD CONSTRAINT auth_sessions_agency_name_check
    CHECK (agency_name_at_login IS NULL OR char_length(btrim(agency_name_at_login)) > 0);

-- No backfill of login roles: the current role is not evidence of a past role.
CREATE OR REPLACE FUNCTION public.guard_auth_session_update()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF ROW(NEW.id, NEW.user_id, NEW.agency_id_at_login, NEW.agency_name_at_login, NEW.role_at_login, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.agency_id_at_login, OLD.agency_name_at_login, OLD.role_at_login, OLD.created_at, OLD.expires_at)
       OR NEW.last_seen_at < OLD.last_seen_at
       OR (OLD.ended_at IS NOT NULL AND ROW(NEW.ended_at, NEW.end_reason) IS DISTINCT FROM ROW(OLD.ended_at, OLD.end_reason)) THEN
        RAISE EXCEPTION 'Session identity, expiry and revocation are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_auth_session_update() FROM PUBLIC;

-- Filled only by the later explicit operator transition, never by migration or reads.
-- Per-resource evidence survives account/agency deletion and audit retention.
CREATE TABLE IF NOT EXISTS public.supervision_agency_provenance (
    resource_kind text NOT NULL,
    resource_id uuid NOT NULL,
    owner_user_id uuid NOT NULL,
    agency_id uuid NOT NULL,
    agency_name varchar(500) NOT NULL,
    operation_id uuid NOT NULL,
    captured_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    basis text NOT NULL DEFAULT 'owner_affiliation_before_global_scope',
    CONSTRAINT supervision_agency_provenance_pkey PRIMARY KEY (resource_kind,resource_id),
    CONSTRAINT supervision_agency_provenance_kind_check CHECK (resource_kind = ANY (ARRAY['prediction'::text, 'optimization'::text, 'analysis'::text, 'bus-models'::text, 'buses'::text, 'depots'::text, 'shifts'::text, 'auxiliary-trips'::text, 'gtfs-routes'::text])),
    CONSTRAINT supervision_agency_provenance_name_check CHECK (char_length(btrim(agency_name)) > 0),
    CONSTRAINT supervision_agency_provenance_basis_check CHECK (basis = 'owner_affiliation_before_global_scope')
);
CREATE INDEX IF NOT EXISTS supervision_agency_provenance_owner_idx
    ON public.supervision_agency_provenance(owner_user_id,resource_kind,resource_id);
CREATE INDEX IF NOT EXISTS supervision_agency_provenance_operation_idx
    ON public.supervision_agency_provenance(operation_id);
CREATE OR REPLACE FUNCTION public.reject_agency_provenance_change()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    RAISE EXCEPTION 'Agency provenance is immutable' USING ERRCODE = '23514';
END;
$guard$;
REVOKE ALL ON FUNCTION public.reject_agency_provenance_change() FROM PUBLIC;
DROP TRIGGER IF EXISTS agency_provenance_immutable ON public.supervision_agency_provenance;
CREATE TRIGGER agency_provenance_immutable BEFORE UPDATE OR DELETE ON public.supervision_agency_provenance
    FOR EACH ROW EXECUTE FUNCTION public.reject_agency_provenance_change();
REVOKE ALL ON public.supervision_agency_provenance FROM PUBLIC,elettra_audit_writer,elettra_audit_maintainer;
GRANT SELECT ON public.supervision_agency_provenance TO elettra_audit_writer,elettra_audit_maintainer;
COMMIT;

-- Incremental password recovery storage: 017_password_recovery.sql
-- Recovery storage only. No accounts, credentials, sessions, history or work are rewritten.
-- Apply as the migration owner; assign new NOLOGIN groups to service logins separately.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;

DO $prerequisites$
BEGIN
    IF to_regclass('public.supervision_agency_provenance') IS NULL OR
       to_regclass('public.audit_events') IS NULL OR to_regclass('public.users') IS NULL THEN
        RAISE EXCEPTION 'Apply migrations through 016 before password recovery storage';
    END IF;
    IF (to_regclass('public.password_recovery_jobs') IS NULL) <>
       (to_regclass('public.password_reset_tokens') IS NULL) THEN
        RAISE EXCEPTION 'Partial password recovery storage requires operator review';
    END IF;
END;
$prerequisites$;

DO $roles$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['elettra_recovery_api','elettra_recovery_worker','elettra_recovery_maintainer'] LOOP
        IF NOT EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', role_name);
        END IF;
        IF EXISTS (SELECT 1 FROM pg_roles WHERE rolname=role_name AND
                   (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
           OR EXISTS (SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=role_name) THEN
            RAISE EXCEPTION 'Recovery groups must be unprivileged NOLOGIN roles without inherited memberships';
        END IF;
    END LOOP;
END;
$roles$;


-- Additive, metadata-default column: existing application projections/INSERTs stay valid.
-- SECURITY INVOKER changes NEW only; no caller receives recovery-table rights.
ALTER TABLE public.users ADD COLUMN IF NOT EXISTS password_recovery_generation BIGINT NOT NULL DEFAULT 0;
CREATE OR REPLACE FUNCTION public.guard_password_recovery_generation()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $generation$
BEGIN
    IF ROW(NEW.email,NEW.password_hash,NEW.role,NEW.company_id)
       IS DISTINCT FROM ROW(OLD.email,OLD.password_hash,OLD.role,OLD.company_id) THEN
        NEW.password_recovery_generation := OLD.password_recovery_generation + 1;
    ELSE
        NEW.password_recovery_generation := OLD.password_recovery_generation;
    END IF;
    RETURN NEW;
END;
$generation$;
REVOKE ALL ON FUNCTION public.guard_password_recovery_generation() FROM PUBLIC;
DROP TRIGGER IF EXISTS users_password_recovery_generation_guard ON public.users;
CREATE TRIGGER users_password_recovery_generation_guard BEFORE UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION public.guard_password_recovery_generation();

CREATE TABLE IF NOT EXISTS public.password_recovery_jobs (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    user_id UUID,
    purpose TEXT NOT NULL,
    state TEXT DEFAULT 'queued'::text NOT NULL,
    payload_ciphertext BYTEA,
    payload_nonce BYTEA,
    encryption_key_version VARCHAR(32),
    attempt_count INTEGER DEFAULT 0 NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    next_attempt_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
    prepared_at TIMESTAMP WITH TIME ZONE,
    lease_id UUID,
    lease_started_at TIMESTAMP WITH TIME ZONE,
    lease_expires_at TIMESTAMP WITH TIME ZONE,
    completed_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT password_recovery_jobs_pkey PRIMARY KEY (id),
    CONSTRAINT password_recovery_jobs_purpose_check CHECK (purpose = ANY (ARRAY['reset_link'::text, 'password_changed_notice'::text])),
    CONSTRAINT password_recovery_jobs_state_check CHECK (state = ANY (ARRAY['queued'::text, 'processing'::text, 'retry'::text, 'sent'::text, 'discarded'::text, 'failed'::text, 'expired'::text])),
    CONSTRAINT password_recovery_jobs_lifetime_check CHECK (isfinite(created_at) AND isfinite(expires_at) AND expires_at = created_at + interval '15 minutes' AND isfinite(next_attempt_at) AND next_attempt_at >= created_at),
    CONSTRAINT password_recovery_jobs_attempts_check CHECK (attempt_count >= 0 AND attempt_count <= 3 AND (state <> ALL (ARRAY['queued'::text, 'retry'::text]) OR attempt_count < 3)),
    CONSTRAINT password_recovery_jobs_payload_check CHECK ((state = ANY (ARRAY['sent'::text, 'discarded'::text, 'failed'::text, 'expired'::text]) AND payload_ciphertext IS NULL AND payload_nonce IS NULL AND encryption_key_version IS NULL AND completed_at IS NOT NULL AND isfinite(completed_at) AND completed_at >= created_at) OR (state = ANY (ARRAY['queued'::text, 'processing'::text, 'retry'::text]) AND payload_ciphertext IS NOT NULL AND octet_length(payload_ciphertext) = 4112 AND payload_nonce IS NOT NULL AND octet_length(payload_nonce) = 12 AND encryption_key_version IS NOT NULL AND encryption_key_version ~ '^[A-Za-z0-9_-]{1,32}$'::text AND completed_at IS NULL)),
    CONSTRAINT password_recovery_jobs_lease_check CHECK ((state = 'processing'::text AND lease_id IS NOT NULL AND lease_started_at IS NOT NULL AND lease_expires_at IS NOT NULL AND isfinite(lease_started_at) AND isfinite(lease_expires_at) AND lease_started_at >= created_at AND lease_expires_at > lease_started_at AND lease_expires_at <= lease_started_at + interval '60 seconds' AND lease_expires_at <= expires_at AND attempt_count > 0) OR (state <> 'processing'::text AND lease_id IS NULL AND lease_started_at IS NULL AND lease_expires_at IS NULL)),
    CONSTRAINT password_recovery_jobs_prepared_check CHECK (prepared_at IS NULL OR (isfinite(prepared_at) AND prepared_at >= created_at AND prepared_at < expires_at)),
    CONSTRAINT password_recovery_jobs_owner_check CHECK (purpose = 'reset_link'::text OR user_id IS NOT NULL),
    CONSTRAINT password_recovery_jobs_user_fkey FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE,
    CONSTRAINT password_recovery_jobs_context_key UNIQUE (id, user_id, purpose, created_at, expires_at)
);


CREATE INDEX IF NOT EXISTS password_recovery_jobs_completed_idx ON public.password_recovery_jobs (completed_at, id) WHERE completed_at IS NOT NULL;

CREATE INDEX IF NOT EXISTS password_recovery_jobs_expiry_idx ON public.password_recovery_jobs (expires_at, id);

CREATE INDEX IF NOT EXISTS password_recovery_jobs_lease_idx ON public.password_recovery_jobs (lease_expires_at, id) WHERE state = 'processing'::text;

CREATE INDEX IF NOT EXISTS password_recovery_jobs_ready_idx ON public.password_recovery_jobs (next_attempt_at, created_at, id) WHERE state = ANY (ARRAY['queued'::text, 'retry'::text]);

CREATE INDEX IF NOT EXISTS password_recovery_jobs_user_idx ON public.password_recovery_jobs (user_id, id) WHERE completed_at IS NULL;

CREATE TABLE IF NOT EXISTS public.password_reset_tokens (
    id UUID DEFAULT gen_random_uuid() NOT NULL,
    user_id UUID NOT NULL,
    job_id UUID NOT NULL,
    purpose TEXT DEFAULT 'reset_link'::text NOT NULL,
    token_hash BYTEA NOT NULL,
    credential_binding BYTEA NOT NULL,
    binding_key_version VARCHAR(32) NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
    consumed_at TIMESTAMP WITH TIME ZONE,
    invalidated_at TIMESTAMP WITH TIME ZONE,
    CONSTRAINT password_reset_tokens_pkey PRIMARY KEY (id),
    CONSTRAINT password_reset_tokens_digest_check CHECK (octet_length(token_hash) = 32),
    CONSTRAINT password_reset_tokens_binding_check CHECK (octet_length(credential_binding) = 32),
    CONSTRAINT password_reset_tokens_key_check CHECK (binding_key_version ~ '^[A-Za-z0-9_-]{1,32}$'::text),
    CONSTRAINT password_reset_tokens_purpose_check CHECK (purpose = 'reset_link'::text),
    CONSTRAINT password_reset_tokens_lifetime_check CHECK (isfinite(created_at) AND isfinite(expires_at) AND expires_at = created_at + interval '15 minutes'),
    CONSTRAINT password_reset_tokens_end_check CHECK ((consumed_at IS NULL OR (isfinite(consumed_at) AND consumed_at >= created_at AND consumed_at < expires_at)) AND (invalidated_at IS NULL OR (isfinite(invalidated_at) AND invalidated_at >= created_at)) AND (consumed_at IS NULL OR invalidated_at IS NULL)),
    CONSTRAINT password_reset_tokens_hash_key UNIQUE (token_hash),
    CONSTRAINT password_reset_tokens_job_key UNIQUE (job_id),
    CONSTRAINT password_reset_tokens_user_fkey FOREIGN KEY(user_id) REFERENCES public.users (id) ON DELETE CASCADE,
    CONSTRAINT password_reset_tokens_job_context_fkey FOREIGN KEY(job_id, user_id, purpose, created_at, expires_at) REFERENCES public.password_recovery_jobs (id, user_id, purpose, created_at, expires_at) ON DELETE CASCADE
);


CREATE INDEX IF NOT EXISTS password_reset_tokens_expiry_idx ON public.password_reset_tokens (expires_at, id);

CREATE INDEX IF NOT EXISTS password_reset_tokens_retention_idx ON public.password_reset_tokens (LEAST(expires_at, consumed_at, invalidated_at), id);

CREATE INDEX IF NOT EXISTS password_reset_tokens_user_idx ON public.password_reset_tokens (user_id, id) WHERE consumed_at IS NULL AND invalidated_at IS NULL;

CREATE OR REPLACE FUNCTION public.guard_password_reset_token()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL AND OLD.expires_at > clock_timestamp()
           AND EXISTS (SELECT 1 FROM public.users WHERE id = OLD.user_id) THEN
            RAISE EXCEPTION 'Live recovery tokens cannot be deleted' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id, NEW.user_id, NEW.job_id, NEW.purpose, NEW.token_hash, NEW.credential_binding,
           NEW.binding_key_version, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.job_id, OLD.purpose, OLD.token_hash, OLD.credential_binding,
           OLD.binding_key_version, OLD.created_at, OLD.expires_at)
       OR (OLD.consumed_at IS NOT NULL AND NEW.consumed_at IS DISTINCT FROM OLD.consumed_at)
       OR (OLD.invalidated_at IS NOT NULL AND NEW.invalidated_at IS DISTINCT FROM OLD.invalidated_at)
       OR (NEW.consumed_at IS DISTINCT FROM OLD.consumed_at
           AND (clock_timestamp() >= OLD.expires_at OR NEW.consumed_at > clock_timestamp()))
       OR (NEW.invalidated_at IS DISTINCT FROM OLD.invalidated_at AND NEW.invalidated_at > clock_timestamp()) THEN
        RAISE EXCEPTION 'Recovery token identity and finalization are immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_password_reset_token() FROM PUBLIC;

CREATE OR REPLACE FUNCTION public.guard_password_recovery_job()
RETURNS trigger LANGUAGE plpgsql SET search_path = pg_catalog AS $guard$
BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.expires_at > clock_timestamp()
           AND (OLD.user_id IS NULL OR EXISTS (SELECT 1 FROM public.users WHERE id = OLD.user_id)) THEN
            RAISE EXCEPTION 'Unexpired recovery jobs cannot be deleted' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id, NEW.user_id, NEW.purpose, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.user_id, OLD.purpose, OLD.created_at, OLD.expires_at)
       OR (OLD.state IN ('sent','discarded','failed','expired') AND NEW IS DISTINCT FROM OLD)
       OR (OLD.prepared_at IS NOT NULL AND NEW.prepared_at IS DISTINCT FROM OLD.prepared_at)
       OR (OLD.prepared_at IS NOT NULL AND NEW.state IN ('queued','processing','retry') AND
           ROW(NEW.payload_ciphertext,NEW.payload_nonce,NEW.encryption_key_version)
           IS DISTINCT FROM ROW(OLD.payload_ciphertext,OLD.payload_nonce,OLD.encryption_key_version)) THEN
        RAISE EXCEPTION 'Recovery job identity, prepared payload and terminal state are immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.lease_id IS NOT NULL AND NEW.lease_id IS DISTINCT FROM OLD.lease_id THEN
        IF NEW.state <> 'processing' OR NEW.attempt_count <> OLD.attempt_count + 1
           OR OLD.state NOT IN ('queued','retry','processing')
           OR (OLD.state = 'processing' AND OLD.lease_expires_at > clock_timestamp())
           OR OLD.expires_at <= clock_timestamp() OR OLD.next_attempt_at > clock_timestamp()
           OR NEW.lease_started_at > clock_timestamp() OR NEW.lease_expires_at <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid recovery job claim' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.attempt_count <> OLD.attempt_count
           OR (NEW.lease_id IS NOT DISTINCT FROM OLD.lease_id AND
               ROW(NEW.lease_started_at,NEW.lease_expires_at) IS DISTINCT FROM ROW(OLD.lease_started_at,OLD.lease_expires_at))
           OR (NEW.state IN ('sent','failed','retry') AND NEW.state IS DISTINCT FROM OLD.state
               AND (OLD.state <> 'processing' OR (OLD.lease_expires_at <= clock_timestamp()
                   AND NOT (NEW.state = 'failed' AND OLD.attempt_count = 3))))
           OR (OLD.state IN ('queued','retry') AND NEW IS DISTINCT FROM OLD AND NEW.state NOT IN ('discarded','expired')) THEN
            RAISE EXCEPTION 'Invalid recovery job transition or lease' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF (NEW.prepared_at IS DISTINCT FROM OLD.prepared_at AND
           (NEW.state <> 'processing' OR NEW.lease_expires_at <= clock_timestamp() OR NEW.prepared_at > clock_timestamp()))
       OR (NEW.state = 'expired' AND NEW.expires_at > clock_timestamp()) THEN
        RAISE EXCEPTION 'Invalid recovery job preparation or expiry' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_password_recovery_job() FROM PUBLIC;

DROP TRIGGER IF EXISTS password_recovery_jobs_guard ON public.password_recovery_jobs;
CREATE TRIGGER password_recovery_jobs_guard BEFORE UPDATE OR DELETE ON public.password_recovery_jobs
    FOR EACH ROW EXECUTE FUNCTION public.guard_password_recovery_job();

DROP TRIGGER IF EXISTS password_reset_tokens_guard ON public.password_reset_tokens;
CREATE TRIGGER password_reset_tokens_guard BEFORE UPDATE OR DELETE ON public.password_reset_tokens
    FOR EACH ROW EXECUTE FUNCTION public.guard_password_reset_token();

-- Exact expansion; old action/category pairs remain valid, with no audit-row backfill.
ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_action_check;
ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_action_check CHECK (action = ANY (ARRAY['auth.login_succeeded'::text, 'auth.logout'::text, 'auth.login_failed'::text, 'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text, 'auth.session_revoked'::text, 'account.created'::text, 'account.updated'::text, 'account.deleted'::text, 'account.password_changed'::text, 'account.role_changed'::text, 'account.agency_changed'::text, 'work.created'::text, 'work.updated'::text, 'work.deleted'::text, 'simulation.submitted'::text, 'simulation.started'::text, 'simulation.completed'::text, 'simulation.failed'::text, 'supervision.detail_viewed'::text, 'auth.password_reset_requested'::text, 'auth.password_reset_rejected'::text]));
ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_action_category_check;
ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_action_category_check CHECK ((category = 'security') = (action = ANY (ARRAY['auth.login_failed'::text, 'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text, 'auth.password_reset_requested'::text, 'auth.password_reset_rejected'::text])));


REVOKE ALL ON public.password_recovery_jobs, public.password_reset_tokens FROM PUBLIC, elettra_audit_writer, elettra_audit_maintainer, elettra_recovery_api, elettra_recovery_worker, elettra_recovery_maintainer;
GRANT USAGE ON SCHEMA public TO elettra_recovery_api, elettra_recovery_worker, elettra_recovery_maintainer;

GRANT SELECT (id, email, password_hash, role, company_id, password_recovery_generation) ON public.users TO elettra_recovery_api;

GRANT UPDATE (password_hash) ON public.users TO elettra_recovery_api;

GRANT SELECT ON public.password_reset_tokens TO elettra_recovery_api;

GRANT UPDATE (consumed_at, invalidated_at) ON public.password_reset_tokens TO elettra_recovery_api;

GRANT SELECT (id, user_id, purpose, state, attempt_count, created_at, expires_at, next_attempt_at, prepared_at, lease_id, lease_started_at, lease_expires_at, completed_at) ON public.password_recovery_jobs TO elettra_recovery_api;

GRANT INSERT (id, user_id, purpose, payload_ciphertext, payload_nonce, encryption_key_version, created_at, expires_at) ON public.password_recovery_jobs TO elettra_recovery_api;

GRANT UPDATE (state, payload_ciphertext, payload_nonce, encryption_key_version, completed_at, lease_id, lease_started_at, lease_expires_at) ON public.password_recovery_jobs TO elettra_recovery_api;

GRANT SELECT (id, email, password_hash, role, company_id, password_recovery_generation) ON public.users TO elettra_recovery_worker;

GRANT SELECT ON public.password_reset_tokens TO elettra_recovery_worker;

GRANT INSERT (id, user_id, job_id, purpose, token_hash, credential_binding, binding_key_version, created_at, expires_at) ON public.password_reset_tokens TO elettra_recovery_worker;

GRANT UPDATE (invalidated_at) ON public.password_reset_tokens TO elettra_recovery_worker;

GRANT SELECT ON public.password_recovery_jobs TO elettra_recovery_worker;

GRANT UPDATE (state, payload_ciphertext, payload_nonce, encryption_key_version, completed_at, lease_id, lease_started_at, lease_expires_at, attempt_count, next_attempt_at, prepared_at) ON public.password_recovery_jobs TO elettra_recovery_worker;

GRANT SELECT (id) ON public.users TO elettra_recovery_maintainer;

GRANT SELECT (id, user_id, job_id, created_at, expires_at, consumed_at, invalidated_at) ON public.password_reset_tokens TO elettra_recovery_maintainer;

GRANT DELETE ON public.password_reset_tokens TO elettra_recovery_maintainer;

GRANT SELECT (id, user_id, purpose, state, created_at, expires_at, completed_at) ON public.password_recovery_jobs TO elettra_recovery_maintainer;

GRANT DELETE ON public.password_recovery_jobs TO elettra_recovery_maintainer;

COMMIT;

-- Incremental schema foundation: 018_email_verification.sql
-- Optional email-verification foundations. No live registration or mail is enabled.
-- Existing user values are preserved; only a new, one-time legacy snapshot is inserted.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;

DO $prerequisites$
DECLARE installed integer;
BEGIN
    IF to_regclass('public.password_reset_tokens') IS NULL OR
       to_regclass('public.password_recovery_jobs') IS NULL OR
       NOT EXISTS(SELECT 1 FROM pg_attribute WHERE attrelid='public.users'::regclass
                  AND attname='password_recovery_generation' AND NOT attisdropped) THEN
        RAISE EXCEPTION 'Apply migrations through 017 before email verification storage';
    END IF;
    SELECT count(*) INTO installed FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname IN ('email_verification_accounts','email_verification_requests',
                                               'email_verification_jobs','email_verification_tokens');
    IF installed NOT IN (0,4) THEN
        RAISE EXCEPTION 'Partial email verification storage requires operator review';
    END IF;
    PERFORM set_config('elettra.verification_first_install', (installed=0)::text, true);
END;
$prerequisites$;

DO $roles$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['elettra_verification_api','elettra_verification_worker','elettra_verification_maintainer'] LOOP
        IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS', role_name);
        END IF;
        IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name AND
           (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
           OR EXISTS(SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=role_name) THEN
            RAISE EXCEPTION 'Verification groups must be unprivileged NOLOGIN roles without inherited memberships';
        END IF;
    END LOOP;
END;
$roles$;

CREATE TABLE IF NOT EXISTS public.email_verification_accounts (
	user_id UUID NOT NULL,
	email TEXT NOT NULL,
	state TEXT NOT NULL,
	verified_at TIMESTAMP WITH TIME ZONE,
	recorded_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	CONSTRAINT email_verification_accounts_pkey PRIMARY KEY (user_id),
	CONSTRAINT email_verification_accounts_state_check CHECK ((state = ANY (ARRAY['legacy_active'::text, 'verified_active'::text, 'operator_exempt'::text]))),
	CONSTRAINT email_verification_accounts_time_check CHECK ((isfinite(recorded_at) AND (((state = 'verified_active'::text) AND (verified_at IS NOT NULL) AND isfinite(verified_at) AND (verified_at <= recorded_at)) OR ((state <> 'verified_active'::text) AND (verified_at IS NULL))))),
	CONSTRAINT email_verification_accounts_email_check CHECK (((state = 'legacy_active'::text) OR ((length(email) >= 3) AND (length(email) <= 320)))),
	CONSTRAINT email_verification_accounts_fkey_0 FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE
);

CREATE TABLE IF NOT EXISTS public.email_verification_requests (
	id UUID DEFAULT gen_random_uuid() NOT NULL,
	purpose TEXT NOT NULL,
	user_id UUID,
	inviter_id UUID,
	agency_id UUID,
	requested_role TEXT,
	email_hash BYTEA NOT NULL,
	credential_binding BYTEA,
	binding_key_version VARCHAR(32) NOT NULL,
	payload_ciphertext BYTEA,
	payload_nonce BYTEA,
	encryption_key_version VARCHAR(32),
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	consumed_at TIMESTAMP WITH TIME ZONE,
	invalidated_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT email_verification_requests_pkey PRIMARY KEY (id),
	CONSTRAINT email_verification_requests_purpose_check CHECK ((purpose = ANY (ARRAY['registration'::text, 'email_change'::text, 'invitation'::text]))),
	CONSTRAINT email_verification_requests_owner_check CHECK ((((purpose = 'registration'::text) AND (agency_id IS NOT NULL) AND (requested_role IS NOT NULL) AND (user_id IS NULL) AND (inviter_id IS NULL) AND (requested_role = 'analyst'::text)) OR ((purpose = 'email_change'::text) AND (user_id IS NOT NULL) AND (inviter_id IS NULL) AND (requested_role IS NULL) AND (credential_binding IS NOT NULL)) OR ((purpose = 'invitation'::text) AND (requested_role IS NOT NULL) AND (user_id IS NULL) AND (inviter_id IS NOT NULL) AND (agency_id IS NOT NULL) AND (requested_role = ANY (ARRAY['admin'::text, 'analyst'::text, 'viewer'::text])) AND (credential_binding IS NOT NULL)))),
	CONSTRAINT email_verification_requests_binding_check CHECK (((octet_length(email_hash) = 32) AND ((credential_binding IS NULL) OR (octet_length(credential_binding) = 32)) AND ((binding_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text))),
	CONSTRAINT email_verification_requests_lifetime_check CHECK ((isfinite(created_at) AND isfinite(expires_at) AND (expires_at = (created_at + '24:00:00'::interval)))),
	CONSTRAINT email_verification_requests_end_check CHECK ((((consumed_at IS NULL) OR (isfinite(consumed_at) AND (consumed_at >= created_at) AND (consumed_at < expires_at))) AND ((invalidated_at IS NULL) OR (isfinite(invalidated_at) AND (invalidated_at >= created_at))) AND ((consumed_at IS NULL) OR (invalidated_at IS NULL)))),
	CONSTRAINT email_verification_requests_payload_check CHECK ((((consumed_at IS NULL) AND (invalidated_at IS NULL) AND (payload_ciphertext IS NOT NULL) AND (octet_length(payload_ciphertext) = 4112) AND (payload_nonce IS NOT NULL) AND (octet_length(payload_nonce) = 12) AND (encryption_key_version IS NOT NULL) AND ((encryption_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text)) OR (((consumed_at IS NOT NULL) OR (invalidated_at IS NOT NULL)) AND (payload_ciphertext IS NULL) AND (payload_nonce IS NULL) AND (encryption_key_version IS NULL)))),
	CONSTRAINT email_verification_requests_fkey_0 FOREIGN KEY(user_id) REFERENCES users (id) ON DELETE CASCADE,
	CONSTRAINT email_verification_requests_fkey_1 FOREIGN KEY(inviter_id) REFERENCES users (id) ON DELETE CASCADE,
	CONSTRAINT email_verification_requests_fkey_2 FOREIGN KEY(agency_id) REFERENCES gtfs_agencies (id) ON DELETE CASCADE,
	CONSTRAINT email_verification_requests_unique_0 UNIQUE (id, purpose, created_at, expires_at)
);
CREATE INDEX IF NOT EXISTS email_verification_requests_email_idx ON public.email_verification_requests (email_hash, id);
CREATE INDEX IF NOT EXISTS email_verification_requests_expiry_idx ON public.email_verification_requests (expires_at, id);
CREATE INDEX IF NOT EXISTS email_verification_requests_retention_idx ON public.email_verification_requests (LEAST(expires_at, consumed_at, invalidated_at), id);

CREATE TABLE IF NOT EXISTS public.email_verification_jobs (
	id UUID DEFAULT gen_random_uuid() NOT NULL,
	request_id UUID,
	purpose TEXT NOT NULL,
	delivery_kind TEXT DEFAULT 'verification_link'::text NOT NULL,
	request_created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	state TEXT DEFAULT 'queued'::text NOT NULL,
	payload_ciphertext BYTEA,
	payload_nonce BYTEA,
	encryption_key_version VARCHAR(32),
	attempt_count INTEGER DEFAULT 0 NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	next_attempt_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	prepared_at TIMESTAMP WITH TIME ZONE,
	lease_id UUID,
	lease_started_at TIMESTAMP WITH TIME ZONE,
	lease_expires_at TIMESTAMP WITH TIME ZONE,
	completed_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT email_verification_jobs_pkey PRIMARY KEY (id),
	CONSTRAINT email_verification_jobs_purpose_check CHECK ((purpose = ANY (ARRAY['registration'::text, 'email_change'::text, 'invitation'::text]))),
	CONSTRAINT email_verification_jobs_delivery_check CHECK (((delivery_kind = 'verification_link'::text) OR ((delivery_kind = 'email_changed_notice'::text) AND (purpose = 'email_change'::text) AND (request_id IS NOT NULL)))),
	CONSTRAINT email_verification_jobs_state_check CHECK ((state = ANY (ARRAY['queued'::text, 'processing'::text, 'retry'::text, 'sent'::text, 'discarded'::text, 'failed'::text, 'expired'::text]))),
	CONSTRAINT email_verification_jobs_lifetime_check CHECK ((isfinite(request_created_at) AND isfinite(created_at) AND isfinite(expires_at) AND (created_at >= request_created_at) AND (created_at < expires_at) AND (expires_at = (request_created_at + '24:00:00'::interval)) AND isfinite(next_attempt_at) AND (next_attempt_at >= created_at))),
	CONSTRAINT email_verification_jobs_attempts_check CHECK (((attempt_count >= 0) AND (attempt_count <= 3) AND ((state <> ALL (ARRAY['queued'::text, 'retry'::text])) OR (attempt_count < 3)))),
	CONSTRAINT email_verification_jobs_payload_check CHECK ((((state = ANY (ARRAY['sent'::text, 'discarded'::text, 'failed'::text, 'expired'::text])) AND (payload_ciphertext IS NULL) AND (payload_nonce IS NULL) AND (encryption_key_version IS NULL) AND (completed_at IS NOT NULL) AND isfinite(completed_at) AND (completed_at >= created_at)) OR ((state = ANY (ARRAY['queued'::text, 'processing'::text, 'retry'::text])) AND (payload_ciphertext IS NOT NULL) AND (octet_length(payload_ciphertext) = 4112) AND (payload_nonce IS NOT NULL) AND (octet_length(payload_nonce) = 12) AND (encryption_key_version IS NOT NULL) AND ((encryption_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text) AND (completed_at IS NULL)))),
	CONSTRAINT email_verification_jobs_lease_check CHECK ((((state = 'processing'::text) AND (lease_id IS NOT NULL) AND (lease_started_at IS NOT NULL) AND (lease_expires_at IS NOT NULL) AND isfinite(lease_started_at) AND isfinite(lease_expires_at) AND (lease_started_at >= created_at) AND (lease_expires_at > lease_started_at) AND (lease_expires_at <= (lease_started_at + '00:01:00'::interval)) AND (lease_expires_at <= expires_at) AND (attempt_count > 0)) OR ((state <> 'processing'::text) AND (lease_id IS NULL) AND (lease_started_at IS NULL) AND (lease_expires_at IS NULL)))),
	CONSTRAINT email_verification_jobs_prepared_check CHECK (((prepared_at IS NULL) OR (isfinite(prepared_at) AND (prepared_at >= created_at) AND (prepared_at < expires_at)))),
	CONSTRAINT email_verification_jobs_fkey_0 FOREIGN KEY(request_id, purpose, request_created_at, expires_at) REFERENCES public.email_verification_requests (id, purpose, created_at, expires_at) ON DELETE CASCADE,
	CONSTRAINT email_verification_jobs_unique_0 UNIQUE (id, request_id, purpose, created_at, expires_at, delivery_kind)
);
CREATE INDEX IF NOT EXISTS email_verification_jobs_expiry_idx ON public.email_verification_jobs (expires_at, id);
CREATE INDEX IF NOT EXISTS email_verification_jobs_lease_idx ON public.email_verification_jobs (lease_expires_at, id);
CREATE INDEX IF NOT EXISTS email_verification_jobs_ready_idx ON public.email_verification_jobs (state, next_attempt_at, id);
CREATE INDEX IF NOT EXISTS email_verification_jobs_request_idx ON public.email_verification_jobs (request_id, id);
CREATE INDEX IF NOT EXISTS email_verification_jobs_retention_idx ON public.email_verification_jobs (LEAST(expires_at, completed_at), id);

CREATE TABLE IF NOT EXISTS public.email_verification_tokens (
	id UUID DEFAULT gen_random_uuid() NOT NULL,
	request_id UUID NOT NULL,
	job_id UUID NOT NULL,
	purpose TEXT NOT NULL,
	delivery_kind TEXT DEFAULT 'verification_link'::text NOT NULL,
	token_hash BYTEA NOT NULL,
	credential_binding BYTEA NOT NULL,
	binding_key_version VARCHAR(32) NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE NOT NULL,
	expires_at TIMESTAMP WITH TIME ZONE NOT NULL,
	consumed_at TIMESTAMP WITH TIME ZONE,
	invalidated_at TIMESTAMP WITH TIME ZONE,
	CONSTRAINT email_verification_tokens_pkey PRIMARY KEY (id),
	CONSTRAINT email_verification_tokens_purpose_check CHECK ((purpose = ANY (ARRAY['registration'::text, 'email_change'::text, 'invitation'::text]))),
	CONSTRAINT email_verification_tokens_delivery_check CHECK ((delivery_kind = 'verification_link'::text)),
	CONSTRAINT email_verification_tokens_binding_check CHECK (((octet_length(token_hash) = 32) AND (octet_length(credential_binding) = 32) AND ((binding_key_version)::text ~ '^[A-Za-z0-9_-]{1,32}$'::text))),
	CONSTRAINT email_verification_tokens_lifetime_check CHECK ((isfinite(created_at) AND isfinite(expires_at) AND (expires_at > created_at) AND (expires_at <= (created_at + '24:00:00'::interval)))),
	CONSTRAINT email_verification_tokens_end_check CHECK ((((consumed_at IS NULL) OR (isfinite(consumed_at) AND (consumed_at >= created_at) AND (consumed_at < expires_at))) AND ((invalidated_at IS NULL) OR (isfinite(invalidated_at) AND (invalidated_at >= created_at))) AND ((consumed_at IS NULL) OR (invalidated_at IS NULL)))),
	CONSTRAINT email_verification_tokens_fkey_0 FOREIGN KEY(job_id, request_id, purpose, created_at, expires_at, delivery_kind) REFERENCES public.email_verification_jobs (id, request_id, purpose, created_at, expires_at, delivery_kind) ON DELETE CASCADE,
	CONSTRAINT email_verification_tokens_unique_0 UNIQUE (token_hash),
	CONSTRAINT email_verification_tokens_unique_1 UNIQUE (job_id)
);
CREATE INDEX IF NOT EXISTS email_verification_tokens_expiry_idx ON public.email_verification_tokens (expires_at, id);
CREATE INDEX IF NOT EXISTS email_verification_tokens_request_idx ON public.email_verification_tokens (request_id, id);
CREATE INDEX IF NOT EXISTS email_verification_tokens_retention_idx ON public.email_verification_tokens (LEAST(expires_at, consumed_at, invalidated_at), id);

-- Freeze the legacy boundary once. SHARE prevents account INSERT/UPDATE/DELETE
-- between the snapshot and transaction commit. A rerun never grants new exemptions.
LOCK TABLE public.users IN SHARE MODE;
INSERT INTO public.email_verification_accounts(user_id,email,state,verified_at)
SELECT id,email,'legacy_active',NULL FROM public.users
WHERE current_setting('elettra.verification_first_install',true)='true';

CREATE OR REPLACE FUNCTION public.guard_email_verification_accounts() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF TG_OP = 'DELETE' THEN
        IF EXISTS (SELECT 1 FROM public.users WHERE id = OLD.user_id) THEN
            RAISE EXCEPTION 'Email identity cannot be deleted for a live account' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF NEW.state = 'legacy_active' AND (TG_OP = 'INSERT' OR NEW IS DISTINCT FROM OLD) THEN
        RAISE EXCEPTION 'Legacy email exemption belongs only to the migration snapshot' USING ERRCODE = '23514';
    END IF;
    IF NEW.state = 'operator_exempt' AND NOT pg_has_role(current_user,
       (SELECT relowner FROM pg_class WHERE oid='public.email_verification_accounts'::regclass),'MEMBER') THEN
        RAISE EXCEPTION 'Operator exemption requires the migration operator' USING ERRCODE = '23514';
    END IF;
    IF TG_OP = 'UPDATE' AND (NEW.user_id IS DISTINCT FROM OLD.user_id OR NEW.recorded_at < OLD.recorded_at) THEN
        RAISE EXCEPTION 'Email identity cannot be reassigned or backdated' USING ERRCODE = '23514';
    END IF;
    IF NEW.email IS DISTINCT FROM (SELECT email FROM public.users WHERE id=NEW.user_id)
       OR NEW.recorded_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Email identity must match its account and database clock' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;

$guard$;
REVOKE ALL ON FUNCTION public.guard_email_verification_accounts() FROM PUBLIC;
DROP TRIGGER IF EXISTS email_verification_accounts_guard ON public.email_verification_accounts;
CREATE TRIGGER email_verification_accounts_guard BEFORE INSERT OR UPDATE OR DELETE ON public.email_verification_accounts FOR EACH ROW EXECUTE FUNCTION public.guard_email_verification_accounts();

CREATE OR REPLACE FUNCTION public.guard_email_verification_requests() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF TG_OP = 'DELETE' THEN
        IF EXISTS(SELECT 1 FROM public.users WHERE id=OLD.user_id)
           AND EXISTS(SELECT 1 FROM public.email_verification_jobs
             WHERE request_id=OLD.id AND delivery_kind='email_changed_notice'
               AND state IN ('queued','retry','processing') AND expires_at>clock_timestamp()) THEN
            RAISE EXCEPTION 'Pending address-change notification must be preserved' USING ERRCODE='23514';
        END IF;
        IF OLD.expires_at > clock_timestamp() AND OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL
           AND (OLD.user_id IS NULL OR EXISTS(SELECT 1 FROM public.users WHERE id=OLD.user_id))
           AND (OLD.inviter_id IS NULL OR EXISTS(SELECT 1 FROM public.users WHERE id=OLD.inviter_id))
           AND (OLD.agency_id IS NULL OR EXISTS(SELECT 1 FROM public.gtfs_agencies WHERE id=OLD.agency_id)) THEN
            RAISE EXCEPTION 'Live email request cannot be deleted' USING ERRCODE = '23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id,NEW.purpose,NEW.user_id,NEW.inviter_id,NEW.agency_id,NEW.requested_role,NEW.email_hash,
           NEW.credential_binding,NEW.binding_key_version,NEW.created_at,NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id,OLD.purpose,OLD.user_id,OLD.inviter_id,OLD.agency_id,OLD.requested_role,OLD.email_hash,
           OLD.credential_binding,OLD.binding_key_version,OLD.created_at,OLD.expires_at)
       OR OLD.consumed_at IS NOT NULL OR OLD.invalidated_at IS NOT NULL
       OR (NEW.consumed_at IS NULL AND NEW.invalidated_at IS NULL AND
           ROW(NEW.payload_ciphertext,NEW.payload_nonce,NEW.encryption_key_version)
           IS DISTINCT FROM ROW(OLD.payload_ciphertext,OLD.payload_nonce,OLD.encryption_key_version)) THEN
        RAISE EXCEPTION 'Email request identity and terminal state are immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.consumed_at > clock_timestamp() OR NEW.invalidated_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Proof finalization cannot be in the future' USING ERRCODE='23514';
    END IF;
    IF OLD.expires_at > clock_timestamp() AND OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL
       AND NOT has_column_privilege(current_user,'public.email_verification_requests','email_hash','INSERT') THEN
        RAISE EXCEPTION 'Maintenance cannot finalize a live registration' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;

$guard$;
REVOKE ALL ON FUNCTION public.guard_email_verification_requests() FROM PUBLIC;
DROP TRIGGER IF EXISTS email_verification_requests_guard ON public.email_verification_requests;
CREATE TRIGGER email_verification_requests_guard BEFORE UPDATE OR DELETE ON public.email_verification_requests FOR EACH ROW EXECUTE FUNCTION public.guard_email_verification_requests();

CREATE OR REPLACE FUNCTION public.guard_email_verification_jobs() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.expires_at > clock_timestamp() AND (
           (OLD.request_id IS NULL AND OLD.state NOT IN ('sent','discarded','failed','expired'))
           OR (OLD.delivery_kind='email_changed_notice' AND OLD.state IN ('queued','retry','processing')
               AND EXISTS(SELECT 1 FROM public.email_verification_requests WHERE id=OLD.request_id))
           OR (EXISTS(SELECT 1 FROM public.email_verification_requests WHERE id=OLD.request_id
                       AND consumed_at IS NULL AND invalidated_at IS NULL)
               AND (OLD.state NOT IN ('sent','discarded','failed','expired')
                    OR EXISTS(SELECT 1 FROM public.email_verification_tokens WHERE job_id=OLD.id
                         AND consumed_at IS NULL AND invalidated_at IS NULL AND expires_at>clock_timestamp())))) THEN
            RAISE EXCEPTION 'Live verification job cannot be deleted' USING ERRCODE='23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id, NEW.request_id, NEW.purpose, NEW.delivery_kind, NEW.request_created_at, NEW.created_at, NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id, OLD.request_id, OLD.purpose, OLD.delivery_kind, OLD.request_created_at, OLD.created_at, OLD.expires_at)
       OR (OLD.state IN ('sent','discarded','failed','expired') AND NEW IS DISTINCT FROM OLD)
       OR (OLD.prepared_at IS NOT NULL AND NEW.prepared_at IS DISTINCT FROM OLD.prepared_at)
       OR (OLD.prepared_at IS NOT NULL AND NEW.state IN ('queued','processing','retry') AND
           ROW(NEW.payload_ciphertext,NEW.payload_nonce,NEW.encryption_key_version)
           IS DISTINCT FROM ROW(OLD.payload_ciphertext,OLD.payload_nonce,OLD.encryption_key_version)) THEN
        RAISE EXCEPTION 'Verification job identity, prepared payload and terminal state are immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.lease_id IS NOT NULL AND NEW.lease_id IS DISTINCT FROM OLD.lease_id THEN
        IF NEW.state <> 'processing' OR NEW.attempt_count <> OLD.attempt_count + 1
           OR OLD.state NOT IN ('queued','retry','processing')
           OR (OLD.state = 'processing' AND OLD.lease_expires_at > clock_timestamp())
           OR OLD.expires_at <= clock_timestamp() OR OLD.next_attempt_at > clock_timestamp()
           OR NEW.lease_started_at > clock_timestamp() OR NEW.lease_expires_at <= clock_timestamp() THEN
            RAISE EXCEPTION 'Invalid verification job claim' USING ERRCODE = '23514';
        END IF;
    ELSE
        IF NEW.attempt_count <> OLD.attempt_count
           OR (NEW.lease_id IS NOT DISTINCT FROM OLD.lease_id AND
               ROW(NEW.lease_started_at,NEW.lease_expires_at) IS DISTINCT FROM ROW(OLD.lease_started_at,OLD.lease_expires_at))
           OR (NEW.state IN ('sent','failed','retry') AND NEW.state IS DISTINCT FROM OLD.state
               AND (OLD.state <> 'processing' OR (OLD.lease_expires_at <= clock_timestamp()
                   AND NOT (NEW.state = 'failed' AND OLD.attempt_count = 3))))
           OR (OLD.state IN ('queued','retry') AND NEW IS DISTINCT FROM OLD AND NEW.state NOT IN ('discarded','expired')) THEN
            RAISE EXCEPTION 'Invalid verification job transition or lease' USING ERRCODE = '23514';
        END IF;
    END IF;
    IF (NEW.prepared_at IS DISTINCT FROM OLD.prepared_at AND
           (NEW.state <> 'processing' OR NEW.lease_expires_at <= clock_timestamp() OR NEW.prepared_at > clock_timestamp()))
       OR (NEW.state = 'expired' AND NEW.expires_at > clock_timestamp()) THEN
        RAISE EXCEPTION 'Invalid verification job preparation or expiry' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END;

$guard$;
REVOKE ALL ON FUNCTION public.guard_email_verification_jobs() FROM PUBLIC;
DROP TRIGGER IF EXISTS email_verification_jobs_guard ON public.email_verification_jobs;
CREATE TRIGGER email_verification_jobs_guard BEFORE UPDATE OR DELETE ON public.email_verification_jobs FOR EACH ROW EXECUTE FUNCTION public.guard_email_verification_jobs();

CREATE OR REPLACE FUNCTION public.guard_email_verification_tokens() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF TG_OP = 'DELETE' THEN
        IF OLD.expires_at > clock_timestamp() AND OLD.consumed_at IS NULL AND OLD.invalidated_at IS NULL
          AND EXISTS(SELECT 1 FROM public.email_verification_requests WHERE id=OLD.request_id
                     AND consumed_at IS NULL AND invalidated_at IS NULL) THEN
            RAISE EXCEPTION 'Live email proof cannot be deleted' USING ERRCODE='23514';
        END IF;
        RETURN OLD;
    END IF;
    IF ROW(NEW.id,NEW.request_id,NEW.job_id,NEW.purpose,NEW.delivery_kind,NEW.token_hash,NEW.credential_binding,
           NEW.binding_key_version,NEW.created_at,NEW.expires_at)
       IS DISTINCT FROM ROW(OLD.id,OLD.request_id,OLD.job_id,OLD.purpose,OLD.delivery_kind,OLD.token_hash,OLD.credential_binding,
           OLD.binding_key_version,OLD.created_at,OLD.expires_at)
       OR OLD.consumed_at IS NOT NULL OR OLD.invalidated_at IS NOT NULL THEN
        RAISE EXCEPTION 'Email proof identity and terminal state are immutable' USING ERRCODE='23514';
    END IF;
    IF NEW.consumed_at > clock_timestamp() OR NEW.invalidated_at > clock_timestamp() THEN
        RAISE EXCEPTION 'Proof finalization cannot be in the future' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;

$guard$;
REVOKE ALL ON FUNCTION public.guard_email_verification_tokens() FROM PUBLIC;
DROP TRIGGER IF EXISTS email_verification_tokens_guard ON public.email_verification_tokens;
CREATE TRIGGER email_verification_tokens_guard BEFORE UPDATE OR DELETE ON public.email_verification_tokens FOR EACH ROW EXECUTE FUNCTION public.guard_email_verification_tokens();

GRANT USAGE ON SCHEMA public TO elettra_verification_api;
REVOKE ALL ON public.email_verification_accounts FROM PUBLIC,elettra_verification_api;
REVOKE ALL ON public.email_verification_requests FROM PUBLIC,elettra_verification_api;
REVOKE ALL ON public.email_verification_jobs FROM PUBLIC,elettra_verification_api;
REVOKE ALL ON public.email_verification_tokens FROM PUBLIC,elettra_verification_api;
GRANT SELECT (id, email, password_hash, role, company_id, password_recovery_generation) ON public.users TO elettra_verification_api;
GRANT SELECT (id) ON public.gtfs_agencies TO elettra_verification_api;
GRANT SELECT ON public.email_verification_accounts TO elettra_verification_api;
GRANT INSERT (user_id, email, state, verified_at, recorded_at) ON public.email_verification_accounts TO elettra_verification_api;
GRANT UPDATE (email, state, verified_at, recorded_at) ON public.email_verification_accounts TO elettra_verification_api;
GRANT SELECT ON public.email_verification_requests TO elettra_verification_api;
GRANT INSERT (id, purpose, user_id, inviter_id, agency_id, requested_role, email_hash, credential_binding, binding_key_version, payload_ciphertext, payload_nonce, encryption_key_version, created_at, expires_at) ON public.email_verification_requests TO elettra_verification_api;
GRANT UPDATE (consumed_at, invalidated_at, payload_ciphertext, payload_nonce, encryption_key_version) ON public.email_verification_requests TO elettra_verification_api;
GRANT SELECT (id, request_id, purpose, delivery_kind, request_created_at, state, attempt_count, created_at, expires_at, next_attempt_at, prepared_at, lease_id, lease_started_at, lease_expires_at, completed_at) ON public.email_verification_jobs TO elettra_verification_api;
GRANT INSERT (id, request_id, purpose, delivery_kind, request_created_at, payload_ciphertext, payload_nonce, encryption_key_version, created_at, expires_at) ON public.email_verification_jobs TO elettra_verification_api;
GRANT UPDATE (state, payload_ciphertext, payload_nonce, encryption_key_version, completed_at, lease_id, lease_started_at, lease_expires_at) ON public.email_verification_jobs TO elettra_verification_api;
GRANT SELECT ON public.email_verification_tokens TO elettra_verification_api;
GRANT UPDATE (consumed_at, invalidated_at) ON public.email_verification_tokens TO elettra_verification_api;

GRANT USAGE ON SCHEMA public TO elettra_verification_worker;
REVOKE ALL ON public.email_verification_accounts FROM PUBLIC,elettra_verification_worker;
REVOKE ALL ON public.email_verification_requests FROM PUBLIC,elettra_verification_worker;
REVOKE ALL ON public.email_verification_jobs FROM PUBLIC,elettra_verification_worker;
REVOKE ALL ON public.email_verification_tokens FROM PUBLIC,elettra_verification_worker;
GRANT SELECT (id, email, password_hash, role, company_id, password_recovery_generation) ON public.users TO elettra_verification_worker;
GRANT SELECT (id) ON public.gtfs_agencies TO elettra_verification_worker;
GRANT SELECT (user_id, email, state, verified_at) ON public.email_verification_accounts TO elettra_verification_worker;
GRANT SELECT ON public.email_verification_requests TO elettra_verification_worker;
GRANT SELECT ON public.email_verification_jobs TO elettra_verification_worker;
GRANT UPDATE (state, payload_ciphertext, payload_nonce, encryption_key_version, completed_at, lease_id, lease_started_at, lease_expires_at, attempt_count, next_attempt_at, prepared_at) ON public.email_verification_jobs TO elettra_verification_worker;
GRANT SELECT ON public.email_verification_tokens TO elettra_verification_worker;
GRANT INSERT (id, request_id, job_id, purpose, delivery_kind, token_hash, credential_binding, binding_key_version, created_at, expires_at) ON public.email_verification_tokens TO elettra_verification_worker;
GRANT UPDATE (invalidated_at) ON public.email_verification_tokens TO elettra_verification_worker;

GRANT USAGE ON SCHEMA public TO elettra_verification_maintainer;
REVOKE ALL ON public.email_verification_accounts FROM PUBLIC,elettra_verification_maintainer;
REVOKE ALL ON public.email_verification_requests FROM PUBLIC,elettra_verification_maintainer;
REVOKE ALL ON public.email_verification_jobs FROM PUBLIC,elettra_verification_maintainer;
REVOKE ALL ON public.email_verification_tokens FROM PUBLIC,elettra_verification_maintainer;
GRANT SELECT (id) ON public.users TO elettra_verification_maintainer;
GRANT SELECT (id) ON public.gtfs_agencies TO elettra_verification_maintainer;
GRANT SELECT (id, user_id, inviter_id, agency_id, created_at, expires_at, consumed_at, invalidated_at) ON public.email_verification_requests TO elettra_verification_maintainer;
GRANT DELETE ON public.email_verification_requests TO elettra_verification_maintainer;
GRANT UPDATE (consumed_at, invalidated_at, payload_ciphertext, payload_nonce, encryption_key_version) ON public.email_verification_requests TO elettra_verification_maintainer;
GRANT SELECT (id, request_id, state, created_at, expires_at, completed_at, delivery_kind) ON public.email_verification_jobs TO elettra_verification_maintainer;
GRANT DELETE ON public.email_verification_jobs TO elettra_verification_maintainer;
GRANT SELECT (id, request_id, created_at, expires_at, consumed_at, invalidated_at, job_id) ON public.email_verification_tokens TO elettra_verification_maintainer;
GRANT DELETE ON public.email_verification_tokens TO elettra_verification_maintainer;

COMMIT;

-- Incremental schema foundation: 019_personal_workspaces.sql
-- Optional personal-workspace expansion; no backfill or runtime activation.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
SET LOCAL search_path=pg_catalog,public;
DO $prerequisites$
DECLARE installed integer;
BEGIN
    IF to_regclass('public.email_verification_accounts') IS NULL OR
       to_regclass('public.email_verification_requests') IS NULL OR
       to_regclass('public.email_verification_jobs') IS NULL OR
       to_regclass('public.email_verification_tokens') IS NULL THEN
        RAISE EXCEPTION 'Apply migrations through 018 before workspace storage';
    END IF;
    SELECT count(*) INTO installed FROM pg_class c JOIN pg_namespace n ON n.oid=c.relnamespace
      WHERE n.nspname='public' AND c.relname IN ('personal_workspaces','workspace_resource_links','personal_workspace_preferences','workspace_schema_state');
    IF installed NOT IN (0,4) THEN
        RAISE EXCEPTION 'Partial workspace storage requires operator review';
    END IF;
    IF installed=4 THEN
        IF NOT EXISTS(SELECT 1 FROM public.workspace_schema_state WHERE id AND schema_version=1 AND phase='expansion') THEN
            RAISE EXCEPTION 'Workspace expansion cannot overwrite another lifecycle state';
        END IF;
    END IF;
END;
$prerequisites$;
DO $roles$
DECLARE role_name text;
BEGIN
    FOREACH role_name IN ARRAY ARRAY['elettra_workspace_api','elettra_workspace_mapper'] LOOP
        IF NOT EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name) THEN
            EXECUTE format('CREATE ROLE %I NOLOGIN',role_name);
        END IF;
        IF EXISTS(SELECT 1 FROM pg_roles WHERE rolname=role_name AND
          (rolcanlogin OR rolsuper OR rolcreatedb OR rolcreaterole OR rolreplication OR rolbypassrls))
          OR EXISTS(SELECT 1 FROM pg_auth_members m JOIN pg_roles r ON r.oid=m.member WHERE r.rolname=role_name) THEN
            RAISE EXCEPTION 'Workspace groups must be unprivileged NOLOGIN roles';
        END IF;
    END LOOP;
END;
$roles$;
CREATE TABLE IF NOT EXISTS public.personal_workspaces (
	id UUID DEFAULT gen_random_uuid() NOT NULL,
	owner_user_id UUID NOT NULL,
	agency_id UUID NOT NULL,
	created_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	CONSTRAINT personal_workspaces_pkey PRIMARY KEY (id),
	CONSTRAINT personal_workspaces_owner_fkey FOREIGN KEY(owner_user_id) REFERENCES users (id) ON DELETE CASCADE,
	CONSTRAINT personal_workspaces_agency_fkey FOREIGN KEY(agency_id) REFERENCES gtfs_agencies (id) ON DELETE RESTRICT,
	CONSTRAINT personal_workspaces_owner_agency_key UNIQUE (owner_user_id, agency_id),
	CONSTRAINT personal_workspaces_identity_key UNIQUE (id, owner_user_id),
	CONSTRAINT personal_workspaces_clock_check CHECK (isfinite(created_at))
);
CREATE INDEX IF NOT EXISTS personal_workspaces_agency_idx ON public.personal_workspaces (agency_id, owner_user_id);
CREATE TABLE IF NOT EXISTS public.workspace_resource_links (
	resource_kind TEXT NOT NULL,
	resource_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	owner_user_id UUID NOT NULL,
	linked_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	model_id UUID,
	bus_id UUID,
	depot_id UUID,
	shift_id UUID,
	prediction_id UUID,
	optimization_id UUID,
	analysis_id UUID,
	revision_id UUID,
	auxiliary_trip_id UUID,
	private_stop_id UUID,
	CONSTRAINT workspace_resource_links_pkey PRIMARY KEY (resource_kind, resource_id),
	CONSTRAINT workspace_resource_links_workspace_fkey FOREIGN KEY(workspace_id, owner_user_id) REFERENCES public.personal_workspaces (id, owner_user_id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_model_fkey FOREIGN KEY(model_id) REFERENCES buses_models (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_bus_fkey FOREIGN KEY(bus_id) REFERENCES buses (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_depot_fkey FOREIGN KEY(depot_id) REFERENCES depots (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_shift_fkey FOREIGN KEY(shift_id) REFERENCES shifts (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_prediction_fkey FOREIGN KEY(prediction_id) REFERENCES prediction_runs (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_optimization_fkey FOREIGN KEY(optimization_id) REFERENCES optimization_runs (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_analysis_fkey FOREIGN KEY(analysis_id) REFERENCES yearly_analysis (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_revision_fkey FOREIGN KEY(revision_id) REFERENCES yearly_analysis_weather_revisions (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_auxiliary_trip_fkey FOREIGN KEY(auxiliary_trip_id) REFERENCES gtfs_trips (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_private_stop_fkey FOREIGN KEY(private_stop_id) REFERENCES gtfs_stops (id) ON DELETE CASCADE,
	CONSTRAINT workspace_resource_links_identity_check CHECK (num_nonnulls(model_id,bus_id,depot_id,shift_id,prediction_id,optimization_id,analysis_id,revision_id,auxiliary_trip_id,private_stop_id) = 1 AND CASE resource_kind WHEN 'model' THEN model_id IS NOT NULL AND resource_id = model_id WHEN 'bus' THEN bus_id IS NOT NULL AND resource_id = bus_id WHEN 'depot' THEN depot_id IS NOT NULL AND resource_id = depot_id WHEN 'shift' THEN shift_id IS NOT NULL AND resource_id = shift_id WHEN 'prediction' THEN prediction_id IS NOT NULL AND resource_id = prediction_id WHEN 'optimization' THEN optimization_id IS NOT NULL AND resource_id = optimization_id WHEN 'analysis' THEN analysis_id IS NOT NULL AND resource_id = analysis_id WHEN 'revision' THEN revision_id IS NOT NULL AND resource_id = revision_id WHEN 'auxiliary_trip' THEN auxiliary_trip_id IS NOT NULL AND resource_id = auxiliary_trip_id WHEN 'private_stop' THEN private_stop_id IS NOT NULL AND resource_id = private_stop_id ELSE false END),
	CONSTRAINT workspace_resource_links_clock_check CHECK (isfinite(linked_at))
);
CREATE INDEX IF NOT EXISTS workspace_resource_links_analysis_idx ON public.workspace_resource_links (analysis_id) WHERE analysis_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_auxiliary_trip_idx ON public.workspace_resource_links (auxiliary_trip_id) WHERE auxiliary_trip_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_bus_idx ON public.workspace_resource_links (bus_id) WHERE bus_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_depot_idx ON public.workspace_resource_links (depot_id) WHERE depot_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_model_idx ON public.workspace_resource_links (model_id) WHERE model_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_optimization_idx ON public.workspace_resource_links (optimization_id) WHERE optimization_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_owner_idx ON public.workspace_resource_links (owner_user_id, resource_kind, resource_id);
CREATE INDEX IF NOT EXISTS workspace_resource_links_prediction_idx ON public.workspace_resource_links (prediction_id) WHERE prediction_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_private_stop_idx ON public.workspace_resource_links (private_stop_id) WHERE private_stop_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_revision_idx ON public.workspace_resource_links (revision_id) WHERE revision_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_shift_idx ON public.workspace_resource_links (shift_id) WHERE shift_id IS NOT NULL;
CREATE INDEX IF NOT EXISTS workspace_resource_links_workspace_idx ON public.workspace_resource_links (workspace_id, resource_kind, resource_id);
CREATE TABLE IF NOT EXISTS public.personal_workspace_preferences (
	user_id UUID NOT NULL,
	workspace_id UUID NOT NULL,
	CONSTRAINT personal_workspace_preferences_pkey PRIMARY KEY (user_id),
	CONSTRAINT personal_workspace_preferences_workspace_fkey FOREIGN KEY(workspace_id, user_id) REFERENCES public.personal_workspaces (id, owner_user_id) ON DELETE CASCADE
);
CREATE INDEX IF NOT EXISTS personal_workspace_preferences_workspace_idx ON public.personal_workspace_preferences (workspace_id, user_id);
CREATE TABLE IF NOT EXISTS public.workspace_schema_state (
	id BOOLEAN DEFAULT true NOT NULL,
	schema_version INTEGER DEFAULT 1 NOT NULL,
	phase TEXT DEFAULT 'expansion' NOT NULL,
	installed_at TIMESTAMP WITH TIME ZONE DEFAULT clock_timestamp() NOT NULL,
	CONSTRAINT workspace_schema_state_pkey PRIMARY KEY (id),
	CONSTRAINT workspace_schema_state_singleton_check CHECK (id),
	CONSTRAINT workspace_schema_state_version_check CHECK (schema_version = 1 AND phase = 'expansion'),
	CONSTRAINT workspace_schema_state_clock_check CHECK (isfinite(installed_at))
);
INSERT INTO public.workspace_schema_state(id) VALUES(true) ON CONFLICT(id) DO NOTHING;
CREATE OR REPLACE FUNCTION public.guard_personal_workspace() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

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
$guard$;
REVOKE ALL ON FUNCTION public.guard_personal_workspace() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_link() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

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
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_link() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_neighbours() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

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
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_neighbours() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_preference() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    IF NEW.user_id IS DISTINCT FROM OLD.user_id THEN
        RAISE EXCEPTION 'Workspace preference owner is immutable' USING ERRCODE='23514';
    END IF;
    RETURN NEW;
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_preference() FROM PUBLIC;
CREATE OR REPLACE FUNCTION public.guard_workspace_schema_state() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $guard$

BEGIN
    RAISE EXCEPTION 'Workspace expansion state is immutable' USING ERRCODE='23514';
END;
$guard$;
REVOKE ALL ON FUNCTION public.guard_workspace_schema_state() FROM PUBLIC;
DROP TRIGGER IF EXISTS personal_workspaces_guard ON public.personal_workspaces;
CREATE TRIGGER personal_workspaces_guard BEFORE INSERT OR UPDATE ON public.personal_workspaces FOR EACH ROW EXECUTE FUNCTION public.guard_personal_workspace();
DROP TRIGGER IF EXISTS workspace_resource_links_guard ON public.workspace_resource_links;
CREATE TRIGGER workspace_resource_links_guard BEFORE INSERT OR UPDATE ON public.workspace_resource_links FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_link();
DROP TRIGGER IF EXISTS workspace_resource_neighbours_guard ON public.workspace_resource_links;
CREATE CONSTRAINT TRIGGER workspace_resource_neighbours_guard AFTER INSERT ON public.workspace_resource_links DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_neighbours();
DROP TRIGGER IF EXISTS personal_workspace_preferences_guard ON public.personal_workspace_preferences;
CREATE TRIGGER personal_workspace_preferences_guard BEFORE UPDATE ON public.personal_workspace_preferences FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_preference();
DROP TRIGGER IF EXISTS workspace_schema_state_guard ON public.workspace_schema_state;
CREATE TRIGGER workspace_schema_state_guard BEFORE UPDATE OR DELETE ON public.workspace_schema_state FOR EACH ROW EXECUTE FUNCTION public.guard_workspace_schema_state();
REVOKE ALL ON public.personal_workspaces FROM PUBLIC;
REVOKE ALL ON public.workspace_resource_links FROM PUBLIC;
REVOKE ALL ON public.personal_workspace_preferences FROM PUBLIC;
REVOKE ALL ON public.workspace_schema_state FROM PUBLIC;
GRANT USAGE ON SCHEMA public TO elettra_workspace_api;
REVOKE ALL ON public.personal_workspaces FROM elettra_workspace_api;
REVOKE ALL ON public.workspace_resource_links FROM elettra_workspace_api;
REVOKE ALL ON public.personal_workspace_preferences FROM elettra_workspace_api;
REVOKE ALL ON public.workspace_schema_state FROM elettra_workspace_api;
GRANT SELECT ON public.personal_workspaces TO elettra_workspace_api;
GRANT INSERT (id, owner_user_id, agency_id) ON public.personal_workspaces TO elettra_workspace_api;
GRANT SELECT ON public.workspace_resource_links TO elettra_workspace_api;
GRANT SELECT ON public.personal_workspace_preferences TO elettra_workspace_api;
GRANT INSERT (user_id, workspace_id) ON public.personal_workspace_preferences TO elettra_workspace_api;
GRANT UPDATE (workspace_id) ON public.personal_workspace_preferences TO elettra_workspace_api;
GRANT SELECT ON public.workspace_schema_state TO elettra_workspace_api;
GRANT SELECT (id, role) ON public.users TO elettra_workspace_api;
GRANT SELECT (id) ON public.gtfs_agencies TO elettra_workspace_api;
GRANT USAGE ON SCHEMA public TO elettra_workspace_mapper;
REVOKE ALL ON public.personal_workspaces FROM elettra_workspace_mapper;
REVOKE ALL ON public.workspace_resource_links FROM elettra_workspace_mapper;
REVOKE ALL ON public.personal_workspace_preferences FROM elettra_workspace_mapper;
REVOKE ALL ON public.workspace_schema_state FROM elettra_workspace_mapper;
GRANT SELECT ON public.personal_workspaces TO elettra_workspace_mapper;
GRANT INSERT (id, owner_user_id, agency_id) ON public.personal_workspaces TO elettra_workspace_mapper;
GRANT SELECT ON public.workspace_resource_links TO elettra_workspace_mapper;
GRANT INSERT (workspace_id, owner_user_id, resource_kind, resource_id, model_id, bus_id, depot_id, shift_id, prediction_id, optimization_id, analysis_id, revision_id, auxiliary_trip_id, private_stop_id) ON public.workspace_resource_links TO elettra_workspace_mapper;
GRANT SELECT ON public.personal_workspace_preferences TO elettra_workspace_mapper;
GRANT SELECT ON public.workspace_schema_state TO elettra_workspace_mapper;
GRANT SELECT (id, role) ON public.users TO elettra_workspace_mapper;
GRANT SELECT (id) ON public.gtfs_agencies TO elettra_workspace_mapper;
GRANT SELECT (id, user_id) ON public.buses_models TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, bus_model_id) ON public.buses TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, stop_id) ON public.depots TO elettra_workspace_mapper;
GRANT SELECT (id, bus_id) ON public.shifts TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, shift_id, bus_model_id, yearly_analysis_id, agency_id_at_creation) ON public.prediction_runs TO elettra_workspace_mapper;
GRANT SELECT (id, user_id, bus_model_id, agency_id_at_creation) ON public.optimization_runs TO elettra_workspace_mapper;
GRANT SELECT (id, optimization_run_id, agency_id_at_creation) ON public.yearly_analysis TO elettra_workspace_mapper;
GRANT SELECT (id, yearly_analysis_id) ON public.yearly_analysis_weather_revisions TO elettra_workspace_mapper;
GRANT SELECT (id, status, route_id) ON public.gtfs_trips TO elettra_workspace_mapper;
GRANT SELECT (id, agency_id) ON public.gtfs_routes TO elettra_workspace_mapper;
GRANT SELECT (id) ON public.gtfs_stops TO elettra_workspace_mapper;
GRANT SELECT (trip_id, stop_id) ON public.gtfs_stops_times TO elettra_workspace_mapper;
GRANT SELECT (shift_id, trip_id) ON public.shifts_structures TO elettra_workspace_mapper;
GRANT SELECT (prediction_run_id, trip_id) ON public.trip_predictions TO elettra_workspace_mapper;
COMMIT;

-- Incremental schema foundation: 020_workspace_backfill_decisions.sql
-- Operator-private, durable backfill decisions. Populated only by the offline command.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;

DO $$
BEGIN
    IF NOT EXISTS (SELECT FROM public.workspace_schema_state
        WHERE id AND schema_version = 1 AND phase = 'expansion') THEN
        RAISE EXCEPTION 'Workspace expansion 019 is required';
    END IF;
END $$;

-- Historical identities deliberately have no cascading FK into mutable business data.
CREATE TABLE IF NOT EXISTS public.workspace_backfill_decisions (
    subject_kind text NOT NULL CHECK (subject_kind IN
        ('account','model','bus','depot','shift','prediction','optimization',
         'analysis','revision','auxiliary_trip','private_stop')),
    subject_id uuid NOT NULL,
    policy_version text NOT NULL CHECK (policy_version = 'initial-workspace-v1'),
    classification text NOT NULL CHECK (classification IN ('resolved','missing','conflicting','invalid','supervisor')),
    disposition text NOT NULL CHECK (disposition IN ('initial_workspace','mapped','preserved_unassigned','global_supervisor')),
    workspace_id uuid,
    reasons text[] NOT NULL CHECK (array_position(reasons, NULL) IS NULL),
    recorded_at timestamptz NOT NULL DEFAULT clock_timestamp(),
    PRIMARY KEY (subject_kind, subject_id),
    CHECK ((workspace_id IS NOT NULL) = (disposition IN ('initial_workspace','mapped'))),
    CHECK ((classification = 'supervisor') = (disposition = 'global_supervisor')),
    CHECK (disposition NOT IN ('initial_workspace','global_supervisor') OR subject_kind = 'account'),
    CHECK (disposition <> 'mapped' OR subject_kind <> 'account'),
    CHECK (workspace_id IS NULL OR classification = 'resolved')
);
REVOKE ALL ON public.workspace_backfill_decisions FROM PUBLIC;

-- Catch deployment default privileges that would expose operator-only decisions.
DO $$
BEGIN
    IF EXISTS (SELECT FROM pg_class c, LATERAL aclexplode(c.relacl) a
        WHERE c.oid = 'public.workspace_backfill_decisions'::regclass AND a.grantee <> c.relowner) THEN
        RAISE EXCEPTION 'Backfill decisions require owner-only privileges';
    END IF;
END $$;
COMMIT;

-- Incremental schema foundation: 021_workspace_operations.sql
-- Transaction-local workspace scope. Legacy/operator connections retain their existing grants.
BEGIN;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';
CREATE OR REPLACE FUNCTION public.ws_id() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT nullif(current_setting('elettra.workspace_id',true),'')::uuid $$;
CREATE OR REPLACE FUNCTION public.ws_owner() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT nullif(current_setting('elettra.workspace_owner',true),'')::uuid $$;
CREATE OR REPLACE FUNCTION public.ws_agency() RETURNS uuid LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT nullif(current_setting('elettra.workspace_agency',true),'')::uuid $$;
CREATE OR REPLACE FUNCTION public.ws_catalog_admin() RETURNS boolean LANGUAGE sql STABLE PARALLEL SAFE
AS $$ SELECT current_setting('elettra.catalog_admin',true)='on' $$;
CREATE OR REPLACE FUNCTION public.ws_owns(kind text, resource uuid, stored uuid) RETURNS boolean
LANGUAGE sql STABLE SET search_path=pg_catalog AS $$
    SELECT CASE WHEN stored IS NOT NULL THEN stored=public.ws_id() ELSE EXISTS (
        SELECT FROM public.workspace_resource_links l WHERE l.resource_kind=kind AND l.resource_id=resource
          AND l.workspace_id=public.ws_id() AND l.owner_user_id=public.ws_owner()) END
$$;

-- Only the recorded bus is exposed. No model details or private journal entries leave this function.
CREATE OR REPLACE FUNCTION public.ws_legacy_bus(bus uuid, owner_id uuid, model uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT owner_id=public.ws_owner() AND EXISTS (
        SELECT FROM public.workspace_backfill_decisions b
        JOIN public.workspace_backfill_decisions a ON a.subject_kind='account' AND a.subject_id=owner_id
        JOIN public.buses_models m ON m.id=model AND m.user_id<>owner_id
        WHERE b.subject_kind='bus' AND b.subject_id=bus AND b.disposition='preserved_unassigned'
          AND b.classification='conflicting' AND 'owner_conflict'=ANY(b.reasons)
          AND a.disposition='initial_workspace' AND a.workspace_id=public.ws_id()
          AND NOT EXISTS(SELECT FROM public.workspace_resource_links l WHERE l.resource_kind='bus' AND l.resource_id=bus))
$$;
REVOKE ALL ON FUNCTION public.ws_legacy_bus(uuid,uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_legacy_bus(uuid,uuid,uuid) TO elettra_workspace_api;

CREATE OR REPLACE FUNCTION public.ws_common_stop(stop uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT EXISTS (SELECT FROM public.gtfs_stops_times st JOIN public.gtfs_trips t ON t.id=st.trip_id
        JOIN public.gtfs_routes r ON r.id=t.route_id WHERE st.stop_id=stop AND t.status='gtfs' AND r.agency_id=public.ws_agency())
$$;
REVOKE ALL ON FUNCTION public.ws_common_stop(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_common_stop(uuid) TO elettra_workspace_api;

CREATE OR REPLACE FUNCTION public.ws_stamp() RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE ws uuid := public.ws_id();
BEGIN
    IF TG_OP='UPDATE' THEN
        IF NEW.personal_workspace_id IS DISTINCT FROM OLD.personal_workspace_id OR
           (ws IS NOT NULL AND NEW.id IS DISTINCT FROM OLD.id) THEN
            RAISE EXCEPTION 'Immutable workspace identity' USING ERRCODE='23514';
        END IF;
        IF TG_ARGV[0] IN ('model','bus') THEN
            IF NEW.workspace_name_scope IS DISTINCT FROM OLD.workspace_name_scope THEN
                RAISE EXCEPTION 'Immutable name scope' USING ERRCODE='23514';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.personal_workspace_id IS NOT NULL AND NEW.personal_workspace_id IS DISTINCT FROM ws THEN
        RAISE EXCEPTION 'Invalid workspace identity' USING ERRCODE='23514';
    END IF;
    IF ws IS NULL THEN RETURN NEW; END IF;
    IF TG_ARGV[0]='auxiliary_trip' THEN
        IF NEW.status='gtfs' THEN RETURN NEW; END IF;
    END IF;
    NEW.personal_workspace_id := ws;
    IF TG_ARGV[0] IN ('model','bus') THEN
        NEW.workspace_name_scope := CASE WHEN EXISTS(SELECT FROM public.users u WHERE
            u.id=public.ws_owner() AND u.company_id=public.ws_agency()) THEN NULL ELSE ws END;
    END IF;
    RETURN NEW;
END $$;
REVOKE ALL ON FUNCTION public.ws_stamp() FROM PUBLIC;

ALTER TABLE public.buses_models ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS buses_models_personal_workspace_idx ON public.buses_models(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.buses_models;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.buses_models
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('model');
ALTER TABLE public.buses_models ADD COLUMN IF NOT EXISTS workspace_name_scope uuid;
CREATE UNIQUE INDEX IF NOT EXISTS buses_models_personal_name_idx ON public.buses_models(user_id,name,workspace_name_scope) NULLS NOT DISTINCT;
ALTER TABLE public.buses_models DROP CONSTRAINT IF EXISTS user_buses_models_name_unique;

ALTER TABLE public.buses_models ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.buses_models;
CREATE POLICY ws_unscoped ON public.buses_models USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.buses_models;
CREATE POLICY ws_scoped ON public.buses_models TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('model', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('model', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (true));

ALTER TABLE public.buses ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS buses_personal_workspace_idx ON public.buses(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.buses;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.buses
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('bus');
ALTER TABLE public.buses ADD COLUMN IF NOT EXISTS workspace_name_scope uuid;
CREATE UNIQUE INDEX IF NOT EXISTS buses_personal_name_idx ON public.buses(user_id,name,workspace_name_scope) NULLS NOT DISTINCT;
ALTER TABLE public.buses DROP CONSTRAINT IF EXISTS bus_name_user_id_unique;

ALTER TABLE public.buses ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.buses;
CREATE POLICY ws_unscoped ON public.buses USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.buses;
CREATE POLICY ws_scoped ON public.buses TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('bus', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('bus', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (bus_model_id IS NULL OR EXISTS(SELECT FROM public.buses_models m WHERE m.id=buses.bus_model_id)));
DROP POLICY IF EXISTS ws_shared_read ON public.buses;
CREATE POLICY ws_shared_read ON public.buses FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (personal_workspace_id IS NULL AND public.ws_legacy_bus(id,user_id,bus_model_id)));

ALTER TABLE public.depots ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS depots_personal_workspace_idx ON public.depots(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.depots;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.depots
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('depot');

ALTER TABLE public.depots ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.depots;
CREATE POLICY ws_unscoped ON public.depots USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.depots;
CREATE POLICY ws_scoped ON public.depots TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('depot', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('depot', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (stop_id IS NULL OR EXISTS(SELECT FROM public.gtfs_stops s WHERE s.id=depots.stop_id)));

ALTER TABLE public.shifts ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS shifts_personal_workspace_idx ON public.shifts(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.shifts;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.shifts
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('shift');

ALTER TABLE public.shifts ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.shifts;
CREATE POLICY ws_unscoped ON public.shifts USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.shifts;
CREATE POLICY ws_scoped ON public.shifts TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('shift', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('shift', id, personal_workspace_id)) AND (bus_id IS NULL OR EXISTS(SELECT FROM public.buses b WHERE b.id=shifts.bus_id
        AND public.ws_owns('bus', b.id, b.personal_workspace_id))));

ALTER TABLE public.gtfs_trips ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS gtfs_trips_personal_workspace_idx ON public.gtfs_trips(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.gtfs_trips;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.gtfs_trips
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('auxiliary_trip');

ALTER TABLE public.gtfs_trips ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.gtfs_trips;
CREATE POLICY ws_unscoped ON public.gtfs_trips USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.gtfs_trips;
CREATE POLICY ws_scoped ON public.gtfs_trips TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (((public.ws_owns('auxiliary_trip', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())))))
    WITH CHECK (public.ws_id() IS NOT NULL AND (((public.ws_owns('auxiliary_trip', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())))) AND (EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())));
DROP POLICY IF EXISTS ws_shared_read ON public.gtfs_trips;
CREATE POLICY ws_shared_read ON public.gtfs_trips FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=gtfs_trips.route_id AND r.agency_id=public.ws_agency())));

ALTER TABLE public.gtfs_stops ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS gtfs_stops_personal_workspace_idx ON public.gtfs_stops(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.gtfs_stops;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.gtfs_stops
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('private_stop');

ALTER TABLE public.gtfs_stops ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.gtfs_stops;
CREATE POLICY ws_unscoped ON public.gtfs_stops USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.gtfs_stops;
CREATE POLICY ws_scoped ON public.gtfs_stops TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (((public.ws_owns('private_stop', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND public.ws_common_stop(id)))))
    WITH CHECK (public.ws_id() IS NOT NULL AND (((public.ws_owns('private_stop', id, personal_workspace_id)) OR (public.ws_catalog_admin() AND public.ws_common_stop(id)))) AND (true));
DROP POLICY IF EXISTS ws_shared_read ON public.gtfs_stops;
CREATE POLICY ws_shared_read ON public.gtfs_stops FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_common_stop(id)));

ALTER TABLE public.shifts_structures ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.shifts_structures;
CREATE POLICY ws_unscoped ON public.shifts_structures USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.shifts_structures;
CREATE POLICY ws_scoped ON public.shifts_structures TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.shifts s WHERE s.id=shifts_structures.shift_id) AND EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=shifts_structures.trip_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.shifts s WHERE s.id=shifts_structures.shift_id) AND EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=shifts_structures.trip_id)) AND (true));

ALTER TABLE public.gtfs_stops_times ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.gtfs_stops_times;
CREATE POLICY ws_unscoped ON public.gtfs_stops_times USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.gtfs_stops_times;
CREATE POLICY ws_scoped ON public.gtfs_stops_times TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=gtfs_stops_times.trip_id AND (t.status<>'gtfs' OR public.ws_catalog_admin()))))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=gtfs_stops_times.trip_id AND (t.status<>'gtfs' OR public.ws_catalog_admin()))) AND (EXISTS(SELECT FROM public.gtfs_stops s WHERE s.id=gtfs_stops_times.stop_id)));
DROP POLICY IF EXISTS ws_shared_read ON public.gtfs_stops_times;
CREATE POLICY ws_shared_read ON public.gtfs_stops_times FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=gtfs_stops_times.trip_id)));

ALTER TABLE public.elevation_profile_jobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.elevation_profile_jobs;
CREATE POLICY ws_unscoped ON public.elevation_profile_jobs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.elevation_profile_jobs;
CREATE POLICY ws_scoped ON public.elevation_profile_jobs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=elevation_profile_jobs.trip_id AND t.status<>'gtfs')))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS(SELECT FROM public.gtfs_trips t WHERE t.id=elevation_profile_jobs.trip_id AND t.status<>'gtfs')) AND (payload->>'owner_user_id'=public.ws_owner()::text));
-- Stop lookups probe by stop ID when checking official catalogue membership.
CREATE INDEX IF NOT EXISTS gtfs_stops_times_stop_trip_idx ON public.gtfs_stops_times(stop_id,trip_id);

-- FK cascades run outside row security. Inspect affected private children before the
-- parent is removed, including unresolved legacy children hidden from the caller.
CREATE OR REPLACE FUNCTION public.ws_guard_operational_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE incompatible boolean;
BEGIN
    IF public.ws_id() IS NULL THEN RETURN OLD; END IF;
    CASE TG_TABLE_NAME
      WHEN 'buses' THEN SELECT EXISTS(SELECT FROM public.shifts s WHERE s.bus_id=OLD.id
        AND NOT public.ws_owns('shift',s.id,s.personal_workspace_id)) INTO incompatible;
      WHEN 'gtfs_stops' THEN SELECT EXISTS(SELECT FROM public.depots d WHERE d.stop_id=OLD.id
        AND NOT public.ws_owns('depot',d.id,d.personal_workspace_id)) INTO incompatible;
      WHEN 'gtfs_trips' THEN SELECT EXISTS(SELECT FROM public.shifts_structures ss
        JOIN public.shifts s ON s.id=ss.shift_id WHERE ss.trip_id=OLD.id
        AND NOT public.ws_owns('shift',s.id,s.personal_workspace_id)) INTO incompatible;
    END CASE;
    IF incompatible THEN RAISE EXCEPTION 'Protected dependent record' USING ERRCODE='23503'; END IF;
    RETURN OLD;
END $$;
REVOKE ALL ON FUNCTION public.ws_guard_operational_delete() FROM PUBLIC;
DO $$ DECLARE tbl text; BEGIN
    FOREACH tbl IN ARRAY ARRAY['buses','gtfs_stops','gtfs_trips'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS personal_workspace_delete ON public.%I',tbl);
        EXECUTE format('CREATE TRIGGER personal_workspace_delete BEFORE DELETE ON public.%I
            FOR EACH ROW EXECUTE FUNCTION public.ws_guard_operational_delete()',tbl);
    END LOOP;
END $$;
COMMIT;

-- Incremental schema foundation: 022_workspace_simulations.sql
-- Bind accepted jobs, results and their dependencies to the submitting workspace.
BEGIN;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='30s';

ALTER TABLE public.prediction_runs ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS prediction_runs_personal_workspace_idx ON public.prediction_runs(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.prediction_runs;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.prediction_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('prediction');

ALTER TABLE public.prediction_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.prediction_runs;
CREATE POLICY ws_unscoped ON public.prediction_runs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.prediction_runs;
CREATE POLICY ws_scoped ON public.prediction_runs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('prediction', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('prediction', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (true));

ALTER TABLE public.optimization_runs ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS optimization_runs_personal_workspace_idx ON public.optimization_runs(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.optimization_runs;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.optimization_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('optimization');

ALTER TABLE public.optimization_runs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.optimization_runs;
CREATE POLICY ws_unscoped ON public.optimization_runs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.optimization_runs;
CREATE POLICY ws_scoped ON public.optimization_runs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('optimization', id, personal_workspace_id) AND user_id=public.ws_owner()))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('optimization', id, personal_workspace_id) AND user_id=public.ws_owner()) AND (true));

ALTER TABLE public.yearly_analysis ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS yearly_analysis_personal_workspace_idx ON public.yearly_analysis(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.yearly_analysis;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.yearly_analysis
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('analysis');

ALTER TABLE public.yearly_analysis ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.yearly_analysis;
CREATE POLICY ws_unscoped ON public.yearly_analysis USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.yearly_analysis;
CREATE POLICY ws_scoped ON public.yearly_analysis TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('analysis', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('analysis', id, personal_workspace_id)) AND (true));

ALTER TABLE public.yearly_analysis_weather_revisions ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS yearly_analysis_weather_revisions_personal_workspace_idx ON public.yearly_analysis_weather_revisions(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.yearly_analysis_weather_revisions;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.yearly_analysis_weather_revisions
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('revision');

ALTER TABLE public.yearly_analysis_weather_revisions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.yearly_analysis_weather_revisions;
CREATE POLICY ws_unscoped ON public.yearly_analysis_weather_revisions USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.yearly_analysis_weather_revisions;
CREATE POLICY ws_scoped ON public.yearly_analysis_weather_revisions TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('revision', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('revision', id, personal_workspace_id)) AND (true));

ALTER TABLE public.elevation_profile_cleanup_jobs ADD COLUMN IF NOT EXISTS personal_workspace_id uuid REFERENCES public.personal_workspaces(id) ON DELETE RESTRICT;
CREATE INDEX IF NOT EXISTS elevation_profile_cleanup_jobs_personal_workspace_idx ON public.elevation_profile_cleanup_jobs(personal_workspace_id) WHERE personal_workspace_id IS NOT NULL;
DROP TRIGGER IF EXISTS personal_workspace_stamp ON public.elevation_profile_cleanup_jobs;
CREATE TRIGGER personal_workspace_stamp BEFORE INSERT OR UPDATE ON public.elevation_profile_cleanup_jobs
    FOR EACH ROW EXECUTE FUNCTION public.ws_stamp('cleanup');

ALTER TABLE public.elevation_profile_cleanup_jobs ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.elevation_profile_cleanup_jobs;
CREATE POLICY ws_unscoped ON public.elevation_profile_cleanup_jobs USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.elevation_profile_cleanup_jobs;
CREATE POLICY ws_scoped ON public.elevation_profile_cleanup_jobs TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (public.ws_owns('cleanup', id, personal_workspace_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (public.ws_owns('cleanup', id, personal_workspace_id)) AND (true));

ALTER TABLE public.trip_predictions ENABLE ROW LEVEL SECURITY;
DROP POLICY IF EXISTS ws_unscoped ON public.trip_predictions;
CREATE POLICY ws_unscoped ON public.trip_predictions USING (public.ws_id() IS NULL) WITH CHECK (public.ws_id() IS NULL);
DROP POLICY IF EXISTS ws_scoped ON public.trip_predictions;
CREATE POLICY ws_scoped ON public.trip_predictions TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND (EXISTS (SELECT FROM public.prediction_runs p WHERE p.id=trip_predictions.prediction_run_id) AND EXISTS (SELECT FROM public.gtfs_trips t WHERE t.id=trip_predictions.trip_id)))
    WITH CHECK (public.ws_id() IS NOT NULL AND (EXISTS (SELECT FROM public.prediction_runs p WHERE p.id=trip_predictions.prediction_run_id) AND EXISTS (SELECT FROM public.gtfs_trips t WHERE t.id=trip_predictions.trip_id)) AND (true));

-- These functions execute as the caller: a reference is valid only when its
-- target is readable in the already bound workspace. No private payload is returned.
CREATE OR REPLACE FUNCTION public.ws_require_reference(kind text, target uuid) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE visible boolean;
BEGIN
    IF target IS NULL THEN RETURN; END IF;
    CASE kind
      WHEN 'model' THEN SELECT EXISTS(SELECT FROM public.buses_models WHERE id=target) INTO visible;
      WHEN 'shift' THEN SELECT EXISTS(SELECT FROM public.shifts WHERE id=target) INTO visible;
      WHEN 'stop' THEN SELECT EXISTS(SELECT FROM public.gtfs_stops WHERE id=target) INTO visible;
      WHEN 'trip' THEN SELECT EXISTS(SELECT FROM public.gtfs_trips WHERE id=target) INTO visible;
      WHEN 'prediction' THEN SELECT EXISTS(SELECT FROM public.prediction_runs WHERE id=target) INTO visible;
      WHEN 'optimization' THEN SELECT EXISTS(SELECT FROM public.optimization_runs WHERE id=target) INTO visible;
      WHEN 'analysis' THEN SELECT EXISTS(SELECT FROM public.yearly_analysis WHERE id=target) INTO visible;
    END CASE;
    IF NOT visible THEN RAISE EXCEPTION 'Unavailable workspace reference' USING ERRCODE='23514'; END IF;
END $$;

CREATE OR REPLACE FUNCTION public.ws_require_list(kind text, refs jsonb) RETURNS void
LANGUAGE plpgsql STABLE SET search_path=pg_catalog AS $$
DECLARE item text;
BEGIN
    IF refs IS NULL OR refs='null' THEN RETURN; END IF;
    IF jsonb_typeof(refs)<>'array' THEN RAISE EXCEPTION 'Invalid workspace references' USING ERRCODE='23514'; END IF;
    FOR item IN SELECT DISTINCT value FROM jsonb_array_elements_text(refs) LOOP
        PERFORM public.ws_require_reference(kind,item::uuid);
    END LOOP;
END $$;

CREATE OR REPLACE FUNCTION public.ws_guard_simulation_inputs() RETURNS trigger
LANGUAGE plpgsql SET search_path=pg_catalog AS $$
DECLARE params jsonb; entry record; station jsonb;
BEGIN
    IF public.ws_id() IS NULL THEN RETURN NEW; END IF;
    IF TG_TABLE_NAME IN ('prediction_runs','optimization_runs','yearly_analysis') THEN
        IF NEW.agency_id_at_creation IS NOT NULL AND NEW.agency_id_at_creation<>public.ws_agency() THEN
            RAISE EXCEPTION 'Invalid workspace agency' USING ERRCODE='23514';
        END IF;
    END IF;
    CASE TG_TABLE_NAME
      WHEN 'prediction_runs' THEN
        PERFORM public.ws_require_reference('shift',NEW.shift_id);
        PERFORM public.ws_require_reference('model',NEW.bus_model_id);
        PERFORM public.ws_require_reference('analysis',NEW.yearly_analysis_id);
      WHEN 'optimization_runs' THEN
        params := NEW.input_params;
        PERFORM public.ws_require_reference('model',NEW.bus_model_id);
        PERFORM public.ws_require_reference('model',(params->>'bus_model_id')::uuid);
        PERFORM public.ws_require_list('shift',params->'shift_ids');
        PERFORM public.ws_require_list('prediction',NEW.prediction_run_ids);
        PERFORM public.ws_require_list('prediction',params->'prediction_run_ids');
        FOR entry IN SELECT * FROM jsonb_each_text(nullif(params->'reference_prediction_run_ids','null')) LOOP
            PERFORM public.ws_require_reference('shift',entry.key::uuid);
            PERFORM public.ws_require_reference('prediction',entry.value::uuid);
        END LOOP;
        FOR entry IN SELECT * FROM jsonb_each_text(nullif(params->'basis_run_ids','null')) LOOP
            IF entry.value::uuid<>NEW.id THEN PERFORM public.ws_require_reference('optimization',entry.value::uuid); END IF;
        END LOOP;
        PERFORM public.ws_require_reference('optimization',(params->>'basis_source_run_id')::uuid);
        FOR station IN SELECT value FROM jsonb_array_elements(nullif(params->'charging_stations','null')) LOOP
            PERFORM public.ws_require_reference('stop',(station->>'stop_id')::uuid);
        END LOOP;
      WHEN 'yearly_analysis' THEN
        IF (NEW.features->>'_owner_user_id')::uuid IS DISTINCT FROM public.ws_owner() AND
           (NEW.personal_workspace_id IS NOT NULL OR NEW.features ? '_owner_user_id') THEN
            RAISE EXCEPTION 'Invalid analysis owner' USING ERRCODE='23514';
        END IF;
        PERFORM public.ws_require_reference('optimization',NEW.optimization_run_id);
        PERFORM public.ws_require_reference('model',(NEW.features#>>'{config,bus_model_id}')::uuid);
        PERFORM public.ws_require_list('shift',NEW.features#>'{config,shift_ids}');
      WHEN 'yearly_analysis_weather_revisions' THEN
        PERFORM public.ws_require_reference('analysis',NEW.yearly_analysis_id);
        PERFORM public.ws_require_list('prediction',NEW.previous_prediction_run_ids);
        PERFORM public.ws_require_list('prediction',NEW.new_prediction_run_ids);
      WHEN 'elevation_profile_cleanup_jobs' THEN
        PERFORM public.ws_require_reference('trip',NEW.trip_id);
    END CASE;
    RETURN NEW;
EXCEPTION WHEN invalid_text_representation OR invalid_parameter_value THEN
    RAISE EXCEPTION 'Invalid workspace reference' USING ERRCODE='23514';
END $$;
REVOKE ALL ON FUNCTION public.ws_guard_simulation_inputs() FROM PUBLIC;
DROP TRIGGER IF EXISTS workspace_input_references ON public.prediction_runs;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF shift_id,bus_model_id,yearly_analysis_id,agency_id_at_creation ON public.prediction_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.optimization_runs;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF bus_model_id,input_params,prediction_run_ids,agency_id_at_creation ON public.optimization_runs
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.yearly_analysis;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF optimization_run_id,features,agency_id_at_creation ON public.yearly_analysis
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.yearly_analysis_weather_revisions;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF yearly_analysis_id,previous_prediction_run_ids,new_prediction_run_ids ON public.yearly_analysis_weather_revisions
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();
DROP TRIGGER IF EXISTS workspace_input_references ON public.elevation_profile_cleanup_jobs;
CREATE TRIGGER workspace_input_references BEFORE INSERT OR UPDATE OF trip_id ON public.elevation_profile_cleanup_jobs
    FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_inputs();

-- PostgreSQL referential actions bypass RLS. Prevent a scoped delete from
-- cascading into an unassigned historical result or detaching its analysis.
CREATE OR REPLACE FUNCTION public.ws_guard_simulation_delete() RETURNS trigger
LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $$
DECLARE incompatible boolean;
BEGIN
    IF public.ws_id() IS NULL THEN RETURN OLD; END IF;
    CASE TG_TABLE_NAME
      WHEN 'shifts' THEN SELECT EXISTS(SELECT FROM public.prediction_runs p WHERE p.shift_id=OLD.id
        AND NOT public.ws_owns('prediction',p.id,p.personal_workspace_id)) INTO incompatible;
      WHEN 'gtfs_trips' THEN SELECT EXISTS(SELECT FROM public.trip_predictions tp JOIN public.prediction_runs p
        ON p.id=tp.prediction_run_id WHERE tp.trip_id=OLD.id AND NOT public.ws_owns('prediction',p.id,p.personal_workspace_id)) INTO incompatible;
      WHEN 'optimization_runs' THEN SELECT EXISTS(SELECT FROM public.yearly_analysis a WHERE a.optimization_run_id=OLD.id
        AND NOT public.ws_owns('analysis',a.id,a.personal_workspace_id)) INTO incompatible;
      WHEN 'yearly_analysis' THEN SELECT EXISTS(SELECT FROM public.prediction_runs p WHERE p.yearly_analysis_id=OLD.id
        AND NOT public.ws_owns('prediction',p.id,p.personal_workspace_id)) OR EXISTS(SELECT FROM public.yearly_analysis_weather_revisions r
        WHERE r.yearly_analysis_id=OLD.id AND NOT public.ws_owns('revision',r.id,r.personal_workspace_id)) INTO incompatible;
    END CASE;
    IF incompatible THEN RAISE EXCEPTION 'Protected dependent record' USING ERRCODE='23503'; END IF;
    RETURN OLD;
END $$;
REVOKE ALL ON FUNCTION public.ws_guard_simulation_delete() FROM PUBLIC;
DO $$ DECLARE tbl text; BEGIN
    FOREACH tbl IN ARRAY ARRAY['shifts','gtfs_trips','optimization_runs','yearly_analysis'] LOOP
        EXECUTE format('DROP TRIGGER IF EXISTS workspace_simulation_dependants ON public.%I',tbl);
        EXECUTE format('CREATE TRIGGER workspace_simulation_dependants BEFORE DELETE ON public.%I FOR EACH ROW EXECUTE FUNCTION public.ws_guard_simulation_delete()',tbl);
    END LOOP;
END $$;
COMMIT;

-- Incremental schema transition: 023_workspace_account_transition.sql
-- Coordinated account cutover. Run as schema owner with writers paused.
BEGIN;
SET LOCAL search_path=pg_catalog,public;
SET LOCAL lock_timeout='5s';
SET LOCAL statement_timeout='60s';
LOCK TABLE public.users, public.email_verification_accounts, public.personal_workspaces
    IN SHARE ROW EXCLUSIVE MODE;
DO $transition$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_initial_agency_fkey') THEN
        IF EXISTS (SELECT FROM public.users u WHERE u.role <> 'supervisor' AND NOT EXISTS
                   (SELECT FROM public.personal_workspaces w WHERE w.owner_user_id=u.id AND w.agency_id=u.company_id)) THEN
            RAISE EXCEPTION 'Initial workspaces missing. Complete and verify workspace backfill before cutover.';
        END IF;
        IF EXISTS (SELECT FROM public.users u JOIN public.email_verification_accounts e ON e.user_id=u.id
                   WHERE e.email IS DISTINCT FROM u.email) THEN
            RAISE EXCEPTION 'Unresolved account email evidence. Review before cutover.';
        END IF;
        -- Classify only the snapshot at the first cutover, including accounts created
        -- by the previous release after migration 018. No verification time is inferred.
        ALTER TABLE public.email_verification_accounts DISABLE TRIGGER email_verification_accounts_guard;
        INSERT INTO public.email_verification_accounts(user_id,email,state)
            SELECT u.id,u.email,'legacy_active' FROM public.users u
            WHERE NOT EXISTS (SELECT FROM public.email_verification_accounts e WHERE e.user_id=u.id);
        ALTER TABLE public.email_verification_accounts ENABLE TRIGGER email_verification_accounts_guard;
        ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_action_check;
        ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_action_check CHECK (action = ANY (ARRAY['auth.login_succeeded'::text, 'auth.logout'::text, 'auth.login_failed'::text, 'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text, 'auth.session_revoked'::text, 'account.created'::text, 'account.updated'::text, 'account.deleted'::text, 'account.password_changed'::text, 'account.role_changed'::text, 'account.agency_changed'::text, 'work.created'::text, 'work.updated'::text, 'work.deleted'::text, 'simulation.submitted'::text, 'simulation.started'::text, 'simulation.completed'::text, 'simulation.failed'::text, 'supervision.detail_viewed'::text, 'auth.password_reset_requested'::text, 'auth.password_reset_rejected'::text, 'auth.verification_requested'::text, 'auth.verification_rejected'::text]));
        ALTER TABLE public.audit_events DROP CONSTRAINT audit_events_action_category_check;
        ALTER TABLE public.audit_events ADD CONSTRAINT audit_events_action_category_check CHECK ((category = 'security') = (action = ANY (ARRAY['auth.login_failed'::text, 'auth.captcha_rejected'::text, 'auth.captcha_unavailable'::text, 'auth.rate_limited'::text, 'auth.authorization_denied'::text, 'auth.password_reset_requested'::text, 'auth.password_reset_rejected'::text, 'auth.verification_requested'::text, 'auth.verification_rejected'::text])));
        ALTER TABLE public.users DROP CONSTRAINT users_gtfs_agencies_id_fkey;
        ALTER TABLE public.users ADD CONSTRAINT users_initial_agency_fkey FOREIGN KEY(company_id)
            REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT;
    END IF;
END;
$transition$;
COMMIT;

-- Incremental schema transition: 024_workspace_historical_access.sql
-- Freeze the readers of single-company business records before enabling scoped writes.
-- The graph journal records reference consistency. Ownership of a saved result is a
-- separate fact: a reader of the result does not acquire its referenced objects.
BEGIN;
SET LOCAL search_path = pg_catalog, public;
SET LOCAL lock_timeout = '5s';
SELECT pg_advisory_xact_lock(573916420199::bigint);

DO $cutover$
DECLARE
    item record;
    stamped boolean;
    recovered bigint;
BEGIN
    IF to_regclass('public.workspace_history_cutover') IS NOT NULL THEN RETURN; END IF;
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_initial_agency_fkey') THEN
        RAISE EXCEPTION 'Historical workspace cutover requires migration 023';
    END IF;
    LOCK TABLE public.users, public.personal_workspaces, public.workspace_resource_links,
        public.workspace_backfill_decisions, public.buses_models, public.buses, public.depots,
        public.shifts, public.shifts_structures, public.gtfs_trips, public.gtfs_routes,
        public.gtfs_stops, public.gtfs_stops_times, public.elevation_profile_jobs,
        public.prediction_runs, public.trip_predictions, public.optimization_runs,
        public.yearly_analysis, public.yearly_analysis_weather_revisions IN SHARE ROW EXCLUSIVE MODE;

    CREATE TEMP TABLE history_tables(kind text PRIMARY KEY, relation regclass NOT NULL) ON COMMIT DROP;
    INSERT INTO history_tables VALUES ('model','public.buses_models'),('bus','public.buses'),
        ('depot','public.depots'),('shift','public.shifts'),('prediction','public.prediction_runs'),
        ('optimization','public.optimization_runs'),('analysis','public.yearly_analysis'),
        ('revision','public.yearly_analysis_weather_revisions'),('auxiliary_trip','public.gtfs_trips'),
        ('private_stop','public.gtfs_stops');
    FOR item IN SELECT * FROM history_tables LOOP
        EXECUTE format('SELECT EXISTS (SELECT FROM %s WHERE personal_workspace_id IS NOT NULL)',item.relation) INTO stamped;
        IF stamped THEN RAISE EXCEPTION 'Historical cutover requires a pre-workspace snapshot'; END IF;
    END LOOP;

    CREATE TEMP TABLE history_accounts ON COMMIT DROP AS
        SELECT u.id AS owner_id,u.company_id AS agency,w.id AS workspace
        FROM public.users u JOIN public.personal_workspaces w
        ON w.owner_user_id=u.id AND w.agency_id=u.company_id WHERE u.role<>'supervisor';
    CREATE UNIQUE INDEX ON history_accounts(owner_id);
    IF (SELECT count(*) FROM history_accounts)<>(SELECT count(*) FROM public.users WHERE role<>'supervisor')
       OR EXISTS (SELECT FROM public.personal_workspaces w WHERE NOT EXISTS
                 (SELECT FROM history_accounts a WHERE a.workspace=w.id)) THEN
        RAISE EXCEPTION 'Expected one original workspace per ordinary account';
    END IF;

    -- A duplicate reader is an error, never silently resolved by choosing an account.
    CREATE TEMP TABLE history_readers (
        kind text NOT NULL, id uuid NOT NULL, owner_id uuid NOT NULL,
        PRIMARY KEY(kind,id)
    ) ON COMMIT DROP;

    INSERT INTO history_readers
        SELECT 'model',m.id,a.owner_id FROM public.buses_models m JOIN history_accounts a ON a.owner_id=m.user_id
        UNION ALL SELECT 'bus',b.id,a.owner_id FROM public.buses b JOIN history_accounts a ON a.owner_id=b.user_id
        UNION ALL SELECT 'depot',d.id,a.owner_id FROM public.depots d JOIN history_accounts a ON a.owner_id=d.user_id
        UNION ALL SELECT 'optimization',o.id,a.owner_id FROM public.optimization_runs o JOIN history_accounts a ON a.owner_id=o.user_id;

    -- Match gtfs_trip_accessible_filter: a job or a bus on a referencing shift
    -- establishes ownership only when no job or shift names a different owner.
    WITH evidence AS (
        SELECT j.trip_id, j.payload->>'owner_user_id' AS owner
        FROM public.elevation_profile_jobs j WHERE j.payload->>'owner_user_id' IS NOT NULL
        UNION ALL
        SELECT ss.trip_id,b.user_id::text FROM public.shifts_structures ss
        JOIN public.shifts s ON s.id=ss.shift_id JOIN public.buses b ON b.id=s.bus_id
        WHERE b.user_id IS NOT NULL
    ), unique_reader AS (
        SELECT trip_id,min(owner) AS owner FROM evidence GROUP BY trip_id HAVING min(owner)=max(owner)
    )
    INSERT INTO history_readers SELECT 'auxiliary_trip',t.id,a.owner_id
        FROM unique_reader e JOIN history_accounts a ON a.owner_id::text=e.owner
        JOIN public.gtfs_trips t ON t.id=e.trip_id WHERE t.status<>'gtfs';

    -- Public stops retain their catalogue visibility. Only private depot stops
    -- with a unique legacy reader are eligible for an individual workspace.
    WITH unique_depot AS (
        SELECT d.stop_id,min(d.user_id::text) AS owner FROM public.depots d
        WHERE d.stop_id IS NOT NULL AND d.user_id IS NOT NULL GROUP BY d.stop_id
        HAVING count(DISTINCT d.user_id)=1
    )
    INSERT INTO history_readers SELECT 'private_stop',s.id,a.owner_id
        FROM unique_depot d JOIN history_accounts a ON a.owner_id::text=d.owner
        JOIN public.gtfs_stops s ON s.id=d.stop_id
        WHERE NOT EXISTS (SELECT FROM public.gtfs_stops_times st JOIN public.gtfs_trips t ON t.id=st.trip_id
                          WHERE st.stop_id=s.id AND t.status='gtfs');

    INSERT INTO history_readers SELECT 'shift',s.id,a.owner_id
        FROM public.shifts s JOIN public.buses b ON b.id=s.bus_id JOIN history_accounts a ON a.owner_id=b.user_id
        WHERE NOT EXISTS (
            SELECT FROM public.shifts_structures ss JOIN public.gtfs_trips t ON t.id=ss.trip_id
            WHERE ss.shift_id=s.id AND NOT (
                (t.status='gtfs' AND EXISTS (SELECT FROM public.gtfs_routes r WHERE r.id=t.route_id AND r.agency_id=a.agency))
                OR EXISTS (SELECT FROM history_readers h WHERE h.kind='auxiliary_trip' AND h.id=t.id AND h.owner_id=a.owner_id)
            )
        );

    -- Prediction detail historically checks the run, its model and the bus of
    -- its shift. An unrelated run that also used the shift is not an owner.
    INSERT INTO history_readers SELECT 'prediction',p.id,a.owner_id
        FROM public.prediction_runs p JOIN history_accounts a ON a.owner_id=p.user_id
        JOIN public.buses_models m ON m.id=p.bus_model_id AND m.user_id=p.user_id
        JOIN public.shifts s ON s.id=p.shift_id JOIN public.buses b ON b.id=s.bus_id AND b.user_id=p.user_id;

    -- yearly_analysis_owned_filter: positive evidence from the marker, the
    -- optimization or a readable prediction, and no contradictory evidence.
    INSERT INTO history_readers SELECT 'analysis',y.id,a.owner_id
        FROM public.yearly_analysis y CROSS JOIN history_accounts a
        LEFT JOIN public.optimization_runs o ON o.id=y.optimization_run_id
        WHERE (y.features->>'_owner_user_id'=a.owner_id::text OR o.user_id=a.owner_id OR EXISTS (
                   SELECT FROM public.prediction_runs p JOIN history_readers h ON h.kind='prediction' AND h.id=p.id
                   WHERE p.yearly_analysis_id=y.id AND h.owner_id=a.owner_id))
          AND (y.features->>'_owner_user_id' IS NULL OR y.features->>'_owner_user_id'=a.owner_id::text)
          AND (o.user_id IS NULL OR o.user_id=a.owner_id)
          AND NOT EXISTS (SELECT FROM public.prediction_runs p WHERE p.yearly_analysis_id=y.id
              AND (p.user_id<>a.owner_id OR NOT EXISTS (SELECT FROM public.buses_models m WHERE m.id=p.bus_model_id AND m.user_id=a.owner_id)
                   OR NOT EXISTS (SELECT FROM public.shifts s JOIN public.buses b ON b.id=s.bus_id WHERE s.id=p.shift_id AND b.user_id=a.owner_id)));
    INSERT INTO history_readers SELECT 'revision',r.id,h.owner_id
        FROM public.yearly_analysis_weather_revisions r JOIN history_readers h ON h.kind='analysis' AND h.id=r.yearly_analysis_id;

    IF EXISTS (SELECT FROM public.workspace_resource_links l JOIN history_accounts a ON a.workspace=l.workspace_id
               WHERE NOT EXISTS (SELECT FROM history_readers h WHERE h.kind=l.resource_kind
                                AND h.id=l.resource_id AND h.owner_id=a.owner_id)) THEN
        RAISE EXCEPTION 'An existing workspace link disagrees with pre-cutover access';
    END IF;

    -- These buses were readable through their owner, but cannot introduce a
    -- foreign model into new work. Keep them on the existing SELECT-only path.
    CREATE TEMP TABLE history_readonly_buses ON COMMIT DROP AS
        SELECT b.id FROM public.buses b JOIN public.buses_models m ON m.id=b.bus_model_id
        JOIN history_readers h ON h.kind='bus' AND h.id=b.id WHERE m.user_id<>b.user_id;
    IF EXISTS (SELECT FROM history_readonly_buses b WHERE NOT EXISTS (
        SELECT FROM public.workspace_backfill_decisions j
        JOIN history_readers h ON h.id=b.id AND h.kind='bus'
        JOIN public.workspace_backfill_decisions a ON a.subject_id=h.owner_id AND a.subject_kind='account'
        JOIN history_accounts ha ON ha.workspace=a.workspace_id AND ha.owner_id=h.owner_id
        WHERE j.subject_kind='bus' AND j.subject_id=b.id AND j.disposition='preserved_unassigned'
          AND a.disposition='initial_workspace')) THEN
        RAISE EXCEPTION 'Incomplete historical bus assessment; repeat the quiesced backfill';
    END IF;

    CREATE TABLE public.workspace_history_cutover (
        resource_kind text PRIMARY KEY, legacy_readable bigint NOT NULL, restored bigint NOT NULL
    );
    REVOKE ALL ON public.workspace_history_cutover FROM PUBLIC;
    FOR item IN SELECT * FROM history_tables ORDER BY kind LOOP
        -- Stamp only the missing attribution. Keep IDs, inputs, results, dates,
        -- frozen company snapshots and the original graph assessment intact.
        EXECUTE format('ALTER TABLE %s DISABLE TRIGGER personal_workspace_stamp',item.relation);
        EXECUTE format('UPDATE %s t SET personal_workspace_id=a.workspace
                FROM pg_temp.history_readers h JOIN pg_temp.history_accounts a ON a.owner_id=h.owner_id
                WHERE h.kind=$1 AND h.id=t.id
                  AND NOT (h.kind=''bus'' AND EXISTS (SELECT FROM pg_temp.history_readonly_buses b WHERE b.id=t.id))
                  AND NOT EXISTS
                (SELECT FROM public.workspace_resource_links l WHERE l.resource_kind=h.kind AND l.resource_id=h.id)',item.relation)
            USING item.kind;
        GET DIAGNOSTICS recovered = ROW_COUNT;
        EXECUTE format('ALTER TABLE %s ENABLE TRIGGER personal_workspace_stamp',item.relation);
        INSERT INTO public.workspace_history_cutover SELECT item.kind,count(*),recovered
            FROM history_readers WHERE kind=item.kind;
    END LOOP;
END;
$cutover$;

-- An otherwise malformed historical row can still be the owner's bus. The
-- frozen journal, original workspace and actual foreign model must all agree.
CREATE OR REPLACE FUNCTION public.ws_legacy_bus(bus uuid, owner_id uuid, model uuid) RETURNS boolean
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $$
    SELECT owner_id=public.ws_owner() AND EXISTS (
        SELECT FROM public.workspace_backfill_decisions b
        JOIN public.workspace_backfill_decisions a ON a.subject_kind='account' AND a.subject_id=owner_id
        JOIN public.buses_models m ON m.id=model AND m.user_id<>owner_id
        WHERE b.subject_kind='bus' AND b.subject_id=bus AND b.disposition='preserved_unassigned'
          AND a.disposition='initial_workspace' AND a.workspace_id=public.ws_id()
          AND NOT EXISTS(SELECT FROM public.workspace_resource_links l WHERE l.resource_kind='bus' AND l.resource_id=bus))
$$;

-- A stored trip result belongs to its prediction. The original read endpoint
-- returned it even if the schedule trip was no longer accessible. The existing
-- write policy still validates both references; this grants no access to a trip.
DROP POLICY IF EXISTS ws_shared_read ON public.trip_predictions;
CREATE POLICY ws_shared_read ON public.trip_predictions FOR SELECT TO elettra_workspace_api
    USING (public.ws_id() IS NOT NULL AND EXISTS
           (SELECT FROM public.prediction_runs p WHERE p.id=trip_predictions.prediction_run_id));
COMMIT;

-- Incremental schema transition: 025_workspace_elevation_outbox.sql
-- The elevation worker checks that the durable cleanup queue has no foreign keys.
-- Keep the stamped workspace UUID for scoped reads after its source has been deleted.
BEGIN;
SET LOCAL lock_timeout = '5s';
ALTER TABLE public.elevation_profile_cleanup_jobs
    DROP CONSTRAINT IF EXISTS elevation_profile_cleanup_jobs_personal_workspace_id_fkey;
COMMIT;

-- Incremental schema transition: 026_gtfs_trips_route_index.sql
-- Look up an agency's trips by its route IDs when computing GTFS editions.
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE INDEX IF NOT EXISTS gtfs_trips_route_id_idx ON public.gtfs_trips (route_id);
COMMIT;

-- Incremental schema foundation: 027_workspace_removal.sql
-- Prepare empty-workspace removal. Runtime activation and HTTP integration follow separately.
BEGIN;
SET LOCAL lock_timeout = '5s';
SET LOCAL statement_timeout = '30s';
SET LOCAL search_path = pg_catalog, public;

LOCK TABLE public.users, public.personal_workspaces IN SHARE ROW EXCLUSIVE MODE;

DO $prerequisites$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_initial_agency_fkey')
       OR to_regclass('public.workspace_history_cutover') IS NULL
       OR EXISTS(SELECT FROM pg_constraint
                 WHERE conrelid='public.elevation_profile_cleanup_jobs'::regclass AND contype='f')
       OR to_regclass('public.workspace_account_security') IS NULL AND EXISTS (
           SELECT FROM public.users u WHERE u.role <> 'supervisor' AND NOT EXISTS (
               SELECT FROM public.personal_workspaces w
               WHERE w.owner_user_id=u.id AND w.agency_id=u.company_id)) THEN
        RAISE EXCEPTION 'Workspace removal requires completed account/history transition and migration 025';
    END IF;
    IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='elettra_workspace_remover') THEN
        CREATE ROLE elettra_workspace_remover NOLOGIN NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION NOBYPASSRLS;
    END IF;
    IF EXISTS(SELECT FROM pg_roles r WHERE r.rolname='elettra_workspace_remover'
              AND (r.rolcanlogin OR r.rolsuper OR r.rolcreatedb OR r.rolcreaterole OR r.rolreplication OR r.rolbypassrls
                   OR EXISTS(SELECT FROM pg_auth_members m WHERE m.member=r.oid))) THEN
        RAISE EXCEPTION 'Unsafe workspace removal role';
    END IF;
END
$prerequisites$;

-- Private security identity survives an automatic account-reference replacement.
-- The recovery generation guard from 017 remains authoritative for credential edits.
CREATE TABLE IF NOT EXISTS public.workspace_account_security (
    user_id uuid PRIMARY KEY REFERENCES public.users(id) ON DELETE CASCADE,
    security_agency_id uuid REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT,
    reference_agency_id uuid REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT,
    name_scope_agency_id uuid REFERENCES public.gtfs_agencies(id) ON DELETE RESTRICT,
    reference_changes bigint NOT NULL DEFAULT 0 CHECK (reference_changes >= 0)
);
REVOKE ALL ON public.workspace_account_security FROM PUBLIC;
INSERT INTO public.workspace_account_security(user_id,security_agency_id,reference_agency_id,name_scope_agency_id)
    SELECT id,company_id,company_id,company_id FROM public.users ON CONFLICT(user_id) DO NOTHING;

CREATE OR REPLACE FUNCTION public.ws_track_account_security()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $body$
BEGIN
    IF TG_OP='INSERT' THEN
        INSERT INTO public.workspace_account_security(user_id,security_agency_id,reference_agency_id,name_scope_agency_id)
            VALUES(NEW.id,NEW.company_id,NEW.company_id,NEW.company_id);
    ELSIF NEW.company_id IS DISTINCT FROM OLD.company_id AND EXISTS (
            SELECT FROM public.workspace_account_security s
            WHERE s.user_id=NEW.id AND s.reference_agency_id IS DISTINCT FROM NEW.company_id) THEN
        -- Explicit authority edits keep their existing credential-invalidation meaning.
        UPDATE public.workspace_account_security
            SET security_agency_id=NEW.company_id,reference_agency_id=NEW.company_id
            WHERE user_id=NEW.id;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_track_account_security() FROM PUBLIC;
DROP TRIGGER IF EXISTS users_workspace_security ON public.users;
CREATE TRIGGER users_workspace_security AFTER INSERT OR UPDATE ON public.users
    FOR EACH ROW EXECUTE FUNCTION public.ws_track_account_security();

DO $reference$
BEGIN
    IF NOT EXISTS (SELECT FROM pg_constraint WHERE conrelid='public.users'::regclass
                   AND conname='users_owned_workspace_fkey') THEN
        ALTER TABLE public.users ADD CONSTRAINT users_owned_workspace_fkey
            FOREIGN KEY(id,company_id) REFERENCES public.personal_workspaces(owner_user_id,agency_id)
            DEFERRABLE INITIALLY DEFERRED;
    END IF;
END
$reference$;

-- The new runtime role receives functions only. Existing logins receive no membership.
REVOKE ALL ON public.workspace_account_security FROM elettra_workspace_remover;
GRANT USAGE ON SCHEMA public TO elettra_workspace_remover;
CREATE OR REPLACE FUNCTION public.ws_account_security(owner_id uuid)
RETURNS TABLE(security_agency_id uuid,recovery_generation bigint)
LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $body$
    SELECT s.security_agency_id,u.password_recovery_generation-s.reference_changes
    FROM public.workspace_account_security s JOIN public.users u ON u.id=s.user_id
    WHERE s.user_id=owner_id AND s.reference_agency_id IS NOT DISTINCT FROM u.company_id
      AND u.password_recovery_generation >= s.reference_changes
$body$;
REVOKE ALL ON FUNCTION public.ws_account_security(uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_account_security(uuid) TO elettra_workspace_remover;

-- Name uniqueness keeps its existing scope when a populated survivor becomes the account reference.
CREATE OR REPLACE FUNCTION public.ws_initial_name_scope(owner_id uuid,agency uuid)
RETURNS boolean LANGUAGE sql STABLE SECURITY DEFINER SET search_path=pg_catalog AS $body$
    SELECT EXISTS(SELECT FROM public.workspace_account_security s
                  WHERE s.user_id=owner_id AND s.name_scope_agency_id=agency)
$body$;
REVOKE ALL ON FUNCTION public.ws_initial_name_scope(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_initial_name_scope(uuid,uuid) TO elettra_workspace_api;

CREATE OR REPLACE FUNCTION public.ws_stamp()
RETURNS trigger LANGUAGE plpgsql SET search_path=pg_catalog AS $body$
DECLARE ws uuid := public.ws_id();
BEGIN
    IF TG_OP='UPDATE' THEN
        IF NEW.personal_workspace_id IS DISTINCT FROM OLD.personal_workspace_id OR
           (ws IS NOT NULL AND NEW.id IS DISTINCT FROM OLD.id) THEN
            RAISE EXCEPTION 'Immutable workspace identity' USING ERRCODE='23514';
        END IF;
        IF TG_ARGV[0] IN ('model','bus') THEN
            IF NEW.workspace_name_scope IS DISTINCT FROM OLD.workspace_name_scope THEN
                RAISE EXCEPTION 'Immutable name scope' USING ERRCODE='23514';
            END IF;
        END IF;
        RETURN NEW;
    END IF;
    IF NEW.personal_workspace_id IS NOT NULL AND NEW.personal_workspace_id IS DISTINCT FROM ws THEN
        RAISE EXCEPTION 'Invalid workspace identity' USING ERRCODE='23514';
    END IF;
    IF ws IS NULL THEN RETURN NEW; END IF;
    IF TG_ARGV[0]='auxiliary_trip' THEN
        IF NEW.status='gtfs' THEN RETURN NEW; END IF;
    END IF;
    NEW.personal_workspace_id := ws;
    IF TG_ARGV[0] IN ('model','bus') THEN
        NEW.workspace_name_scope := CASE WHEN public.ws_initial_name_scope(public.ws_owner(),public.ws_agency())
            THEN NULL ELSE ws END;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_stamp() FROM PUBLIC;

-- Cleanup has deliberately no FK. Its insert/retry still serializes with removal.
CREATE OR REPLACE FUNCTION public.ws_lock_cleanup_workspace()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $body$
BEGIN
    IF NEW.personal_workspace_id IS NOT NULL AND NEW.status IN ('pending','processing') THEN
        PERFORM 1 FROM public.personal_workspaces WHERE id=NEW.personal_workspace_id FOR KEY SHARE;
        IF NOT FOUND THEN
            RAISE EXCEPTION 'Workspace not found' USING ERRCODE='23503';
        END IF;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_lock_cleanup_workspace() FROM PUBLIC;
DROP TRIGGER IF EXISTS workspace_cleanup_removal_guard ON public.elevation_profile_cleanup_jobs;
CREATE TRIGGER workspace_cleanup_removal_guard
    BEFORE INSERT OR UPDATE OF personal_workspace_id,status ON public.elevation_profile_cleanup_jobs
    FOR EACH ROW EXECUTE FUNCTION public.ws_lock_cleanup_workspace();
CREATE INDEX IF NOT EXISTS elevation_cleanup_pending_workspace_idx
    ON public.elevation_profile_cleanup_jobs(personal_workspace_id)
    WHERE status IN ('pending','processing');

CREATE OR REPLACE FUNCTION public.ws_removal_blockers(owner_id uuid,workspace uuid)
RETURNS text[] LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $body$
DECLARE blockers text[] := '{}'; relation text; has_rows boolean;
BEGIN
    IF NOT EXISTS(SELECT FROM public.personal_workspaces WHERE id=workspace AND owner_user_id=owner_id) THEN
        RAISE EXCEPTION 'Workspace not found' USING ERRCODE='P0002';
    END IF;
    IF (SELECT count(*) FROM public.personal_workspaces WHERE owner_user_id=owner_id)<2 THEN
        blockers:=array_append(blockers,'last_workspace');
    END IF;
    IF EXISTS(SELECT FROM public.workspace_resource_links WHERE workspace_id=workspace) THEN
        blockers:=array_append(blockers,'has_resources');
    ELSE
        FOREACH relation IN ARRAY ARRAY['buses_models','buses','depots','shifts','gtfs_trips','gtfs_stops',
                'prediction_runs','optimization_runs','yearly_analysis','yearly_analysis_weather_revisions'] LOOP
            EXECUTE format('SELECT EXISTS(SELECT FROM public.%I WHERE personal_workspace_id=$1)',relation)
                INTO has_rows USING workspace;
            IF has_rows THEN
                blockers:=array_append(blockers,'has_resources');
                EXIT;
            END IF;
        END LOOP;
    END IF;
    -- The accepted legacy bus exception has no link or explicit workspace stamp.
    IF NOT ('has_resources'=ANY(blockers)) AND EXISTS (
        SELECT FROM public.workspace_backfill_decisions a
        JOIN public.buses b ON b.user_id=a.subject_id AND b.personal_workspace_id IS NULL
        JOIN public.workspace_backfill_decisions d ON d.subject_kind='bus' AND d.subject_id=b.id
        JOIN public.buses_models m ON m.id=b.bus_model_id AND m.user_id<>owner_id
        WHERE a.subject_kind='account' AND a.subject_id=owner_id AND a.workspace_id=workspace
          AND a.disposition='initial_workspace' AND d.disposition='preserved_unassigned'
          AND NOT EXISTS(SELECT FROM public.workspace_resource_links l WHERE l.resource_kind='bus' AND l.resource_id=b.id)
    ) THEN
        blockers:=array_append(blockers,'has_resources');
    END IF;
    IF EXISTS(SELECT FROM public.elevation_profile_cleanup_jobs
              WHERE personal_workspace_id=workspace AND status IN ('pending','processing'))
       OR EXISTS(SELECT FROM public.prediction_runs
                 WHERE personal_workspace_id=workspace AND status IN ('pending','queued','running','processing'))
       OR EXISTS(SELECT FROM public.optimization_runs
                 WHERE personal_workspace_id=workspace AND status IN ('pending','queued','running','processing')) THEN
        blockers:=array_append(blockers,'pending_work');
    END IF;
    RETURN blockers;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_removal_blockers(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_removal_blockers(uuid,uuid) TO elettra_workspace_remover;

CREATE OR REPLACE FUNCTION public.ws_remove_empty_workspace(owner_id uuid,workspace uuid)
RETURNS uuid LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog AS $body$
DECLARE account public.users%ROWTYPE; target public.personal_workspaces%ROWTYPE;
        replacement uuid; replacement_agency uuid; blockers text[]; security public.workspace_account_security%ROWTYPE;
BEGIN
    IF current_setting('transaction_isolation') <> 'read committed' THEN
        RAISE EXCEPTION 'Workspace removal requires read committed isolation' USING ERRCODE='25001';
    END IF;
    SELECT * INTO account FROM public.users WHERE id=owner_id FOR UPDATE;
    IF NOT FOUND OR account.role='supervisor' THEN
        RAISE EXCEPTION 'Workspace not found' USING ERRCODE='P0002';
    END IF;
    SELECT * INTO target FROM public.personal_workspaces
        WHERE id=workspace AND owner_user_id=owner_id FOR UPDATE;
    IF NOT FOUND THEN RAISE EXCEPTION 'Workspace not found' USING ERRCODE='P0002'; END IF;
    SELECT * INTO security FROM public.workspace_account_security WHERE user_id=owner_id;
    IF NOT FOUND OR security.reference_agency_id IS DISTINCT FROM account.company_id
       OR security.reference_changes > account.password_recovery_generation THEN
        RAISE EXCEPTION 'Account security context unavailable' USING ERRCODE='23514';
    END IF;
    blockers:=public.ws_removal_blockers(owner_id,workspace);
    IF cardinality(blockers)>0 THEN
        RAISE EXCEPTION 'Workspace removal blocked' USING ERRCODE='23514',DETAIL=array_to_string(blockers,',');
    END IF;
    SELECT w.id,w.agency_id INTO replacement,replacement_agency
        FROM public.personal_workspaces w JOIN public.gtfs_agencies a ON a.id=w.agency_id
        LEFT JOIN public.personal_workspace_preferences p ON p.user_id=owner_id AND p.workspace_id=w.id
        WHERE w.owner_user_id=owner_id AND w.id<>workspace
        ORDER BY (p.workspace_id IS NOT NULL) DESC,a.agency_name,w.id LIMIT 1;
    IF replacement IS NULL THEN
        RAISE EXCEPTION 'Workspace removal blocked' USING ERRCODE='23514',DETAIL='last_workspace';
    END IF;
    IF target.agency_id=account.company_id THEN
        UPDATE public.workspace_account_security SET reference_agency_id=replacement_agency,
            reference_changes=reference_changes+1 WHERE user_id=owner_id;
        UPDATE public.users SET company_id=replacement_agency WHERE id=owner_id;
    END IF;
    UPDATE public.personal_workspace_preferences SET workspace_id=replacement
        WHERE user_id=owner_id AND workspace_id=workspace;
    DELETE FROM public.personal_workspaces WHERE id=workspace AND owner_user_id=owner_id;
    RETURN replacement;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_remove_empty_workspace(uuid,uuid) FROM PUBLIC;
GRANT EXECUTE ON FUNCTION public.ws_remove_empty_workspace(uuid,uuid) TO elettra_workspace_remover;
COMMIT;

-- Incremental schema foundation: 028_workspace_removal_api.sql
-- Activate narrow API and mail-reader capabilities after installing migration 027.
BEGIN;
SET LOCAL lock_timeout='5s';
SET LOCAL search_path=pg_catalog,public;
DO $prerequisites$
BEGIN
    IF to_regprocedure('public.ws_remove_empty_workspace(uuid,uuid)') IS NULL
       OR to_regclass('public.workspace_account_security') IS NULL THEN
        RAISE EXCEPTION 'Workspace removal API requires migration 027';
    END IF;
END
$prerequisites$;
CREATE OR REPLACE FUNCTION public.ws_track_account_security()
RETURNS trigger LANGUAGE plpgsql SECURITY DEFINER SET search_path=pg_catalog AS $body$
BEGIN
    IF TG_OP='INSERT' THEN
        INSERT INTO public.workspace_account_security(user_id,security_agency_id,reference_agency_id,name_scope_agency_id)
            VALUES(NEW.id,NEW.company_id,NEW.company_id,NEW.company_id);
    ELSIF NEW.company_id IS DISTINCT FROM OLD.company_id AND EXISTS (
            SELECT FROM public.workspace_account_security s
            WHERE s.user_id=NEW.id AND s.reference_agency_id IS DISTINCT FROM NEW.company_id) THEN
        -- Explicit authority edits keep their existing credential-invalidation meaning.
        UPDATE public.workspace_account_security
            SET security_agency_id=NEW.company_id,reference_agency_id=NEW.company_id
            WHERE user_id=NEW.id;
    END IF;
    RETURN NEW;
END
$body$;
REVOKE ALL ON FUNCTION public.ws_track_account_security() FROM PUBLIC;

GRANT EXECUTE ON FUNCTION public.ws_account_security(uuid) TO
    elettra_workspace_api,elettra_recovery_api,elettra_recovery_worker,
    elettra_verification_api,elettra_verification_worker;
GRANT EXECUTE ON FUNCTION public.ws_removal_blockers(uuid,uuid),
    public.ws_remove_empty_workspace(uuid,uuid) TO elettra_workspace_api;
COMMIT;

--
-- Essential seed data for Elettra Backend
--

-- Insert 'auxiliary' service into gtfs_calendar
-- This service is used for depot trips, transfer trips, and other non-GTFS trips
INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary', 1, 1, 1, 1, 1, 1, 1, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (
    SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary'
);

-- Per-day auxiliary services
INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary_mon', 1, 0, 0, 0, 0, 0, 0, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary_mon');

INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary_tue', 0, 1, 0, 0, 0, 0, 0, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary_tue');

INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary_wed', 0, 0, 1, 0, 0, 0, 0, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary_wed');

INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary_thu', 0, 0, 0, 1, 0, 0, 0, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary_thu');

INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary_fri', 0, 0, 0, 0, 1, 0, 0, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary_fri');

INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary_sat', 0, 0, 0, 0, 0, 1, 0, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary_sat');

INSERT INTO public.gtfs_calendar (service_id, monday, tuesday, wednesday, thursday, friday, saturday, sunday, start_date, end_date)
SELECT 'auxiliary_sun', 0, 0, 0, 0, 0, 0, 1, '2020-01-01'::date, '2099-12-31'::date
WHERE NOT EXISTS (SELECT 1 FROM public.gtfs_calendar WHERE service_id = 'auxiliary_sun');
