-- Look up an agency's trips by its route IDs when computing GTFS editions.
BEGIN;
SET LOCAL lock_timeout = '5s';
CREATE INDEX IF NOT EXISTS gtfs_trips_route_id_idx ON public.gtfs_trips (route_id);
COMMIT;
