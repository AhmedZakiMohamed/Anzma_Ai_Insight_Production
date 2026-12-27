-- Canonical metric catalogue, version 2: describes every metric (description, physical dimension, measurement kind, default
-- aggregation) and adds the HVAC / energy metrics energy_kwh, chilled_water_flow, differential_pressure, valve_position and
-- co2_concentration, with their plausible ranges and HVAC compatibility.
--   * Additive and idempotent. The eight existing metrics keep their ids, names, units and NULL plausible bounds; only the new
--     descriptive columns are backfilled (and only where still NULL, so an operator edit is never overwritten).
--   * No telemetry row is read or modified. Old code ignores the new columns; Core ingest validation is unchanged
--     (metric known -> compatible with the asset's system -> unit equals the canonical unit -> value finite -> plausible range).
--   * connectors/engine/units.py is the connector-side copy of this table. tests/unit/test_metric_catalogue.py (this file's text)
--     and tests/integration/test_metric_catalogue_migration.py (a real PostgreSQL) fail if the two ever differ.
--   * measurement_kind: INSTANTANEOUS (a reading) | CUMULATIVE (a counter that only grows, e.g. kWh).
--     default_aggregation: MEAN for INSTANTANEOUS, DELTA (last minus first, counter-reset aware) for CUMULATIVE; a CHECK ties them.
--     A CUMULATIVE metric must declare min_plausible >= 0 (a negative counter value is stored as BAD, never as data).
--   * Core still accepts ONLY the canonical unit. Source units (Wh, MWh, L/s, gpm, Pa, bar, psi ...) are converted by connectors.
-- Forward-only like 003-030. Rollback (only if no telemetry uses the new metrics; otherwise keep them):
--   BEGIN;
--   DELETE FROM metric_type_system_compat WHERE metric_id IN (SELECT metric_id FROM metric_types WHERE name IN
--       ('energy_kwh','chilled_water_flow','differential_pressure','valve_position','co2_concentration'));
--   DELETE FROM metric_types WHERE name IN ('energy_kwh','chilled_water_flow','differential_pressure','valve_position','co2_concentration');
--   ALTER TABLE metric_types DROP COLUMN IF EXISTS description, DROP COLUMN IF EXISTS dimension,
--       DROP COLUMN IF EXISTS measurement_kind, DROP COLUMN IF EXISTS default_aggregation;
--   DELETE FROM schema_migrations WHERE version = '031_metric_catalogue_v2';
--   COMMIT;
BEGIN;

ALTER TABLE metric_types
    ADD COLUMN IF NOT EXISTS description TEXT,
    ADD COLUMN IF NOT EXISTS dimension TEXT,
    ADD COLUMN IF NOT EXISTS measurement_kind TEXT NOT NULL DEFAULT 'INSTANTANEOUS',
    ADD COLUMN IF NOT EXISTS default_aggregation TEXT NOT NULL DEFAULT 'MEAN';

DO $$ BEGIN
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'metric_types_measurement_kind_check') THEN
        ALTER TABLE metric_types ADD CONSTRAINT metric_types_measurement_kind_check
            CHECK (measurement_kind IN ('INSTANTANEOUS', 'CUMULATIVE'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'metric_types_default_aggregation_check') THEN
        ALTER TABLE metric_types ADD CONSTRAINT metric_types_default_aggregation_check
            CHECK (default_aggregation IN ('MEAN', 'DELTA'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'metric_types_kind_aggregation_check') THEN
        ALTER TABLE metric_types ADD CONSTRAINT metric_types_kind_aggregation_check
            CHECK ((measurement_kind = 'CUMULATIVE') = (default_aggregation = 'DELTA'));
    END IF;
    IF NOT EXISTS (SELECT 1 FROM pg_constraint WHERE conname = 'metric_types_cumulative_lower_bound_check') THEN
        ALTER TABLE metric_types ADD CONSTRAINT metric_types_cumulative_lower_bound_check
            CHECK (measurement_kind <> 'CUMULATIVE' OR (min_plausible IS NOT NULL AND min_plausible >= 0));
    END IF;
END $$;

-- The catalogue, one row per metric (the parity tests read exactly this block).
CREATE TEMP TABLE _metric_catalogue_v2 (
    name TEXT PRIMARY KEY, unit TEXT NOT NULL, description TEXT NOT NULL, dimension TEXT NOT NULL,
    measurement_kind TEXT NOT NULL, default_aggregation TEXT NOT NULL,
    min_plausible DOUBLE PRECISION, max_plausible DOUBLE PRECISION
) ON COMMIT DROP;
INSERT INTO _metric_catalogue_v2 VALUES
  ('temperature', 'C', 'Temperature of air, water or equipment.', 'temperature', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('humidity', '%', 'Relative humidity.', 'ratio', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('power_kw', 'kW', 'Instantaneous active electrical power (a rate, kW). Not energy: see energy_kwh.', 'power', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('cpu_load', '%', 'Processor load of a network device.', 'ratio', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('packet_loss', '%', 'Packet loss of a network link.', 'ratio', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('bandwidth_util', '%', 'Bandwidth utilisation of a network link, as a percentage of its capacity.', 'ratio', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('smoke_level', '%/m', 'Smoke obscuration of a smoke detector.', 'obscuration', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('camera_fps', 'fps', 'Frame rate delivered by a camera.', 'frequency', 'INSTANTANEOUS', 'MEAN', NULL, NULL),
  ('energy_kwh', 'kWh', 'Accumulated active energy from a meter register (a counter that only grows, kWh). Not power: see power_kw.', 'energy', 'CUMULATIVE', 'DELTA', 0.0, NULL),
  ('chilled_water_flow', 'm3/h', 'Instantaneous chilled-water volumetric flow rate (m3/h). Not an accumulated volume.', 'volumetric_flow', 'INSTANTANEOUS', 'MEAN', -1.0, 100000.0),
  ('differential_pressure', 'kPa', 'Pressure DIFFERENCE between two points of a water or air system (kPa). Not an absolute or gauge pressure.', 'pressure', 'INSTANTANEOUS', 'MEAN', -1000.0, 5000.0),
  ('valve_position', '%', 'Valve opening position, 0 % closed to 100 % open (feedback or command value as the point reports it).', 'ratio', 'INSTANTANEOUS', 'MEAN', -5.0, 105.0),
  ('co2_concentration', 'ppm', 'Carbon dioxide concentration of air, volume fraction in parts per million.', 'volume_fraction', 'INSTANTANEOUS', 'MEAN', 0.0, 10000.0);

-- A metric that already exists with a different unit is a conflict to fix by hand, never to paper over.
DO $$ DECLARE r RECORD; BEGIN
    FOR r IN SELECT m.name, m.unit AS have, c.unit AS want
               FROM metric_types m JOIN _metric_catalogue_v2 c USING (name) WHERE m.unit <> c.unit LOOP
        RAISE EXCEPTION 'metric % already exists with unit % but the catalogue defines unit %', r.name, r.have, r.want;
    END LOOP;
END $$;

INSERT INTO metric_types (name, unit, min_plausible, max_plausible, description, dimension, measurement_kind, default_aggregation)
SELECT name, unit, min_plausible, max_plausible, description, dimension, measurement_kind, default_aggregation
  FROM _metric_catalogue_v2
ON CONFLICT (name) DO NOTHING;

-- Describe rows that are still undescribed (the original eight). Rows an operator already described are left alone.
UPDATE metric_types m
   SET description = c.description, dimension = c.dimension,
       measurement_kind = c.measurement_kind, default_aggregation = c.default_aggregation
  FROM _metric_catalogue_v2 c
 WHERE m.name = c.name AND m.description IS NULL;

-- Which Core system types may report the NEW metrics (the original eight keep the compatibility rows they already have).
INSERT INTO metric_type_system_compat (metric_id, system_type_id)
SELECT m.metric_id, st.system_type_id
  FROM (VALUES
  ('energy_kwh', 'HVAC'),
  ('chilled_water_flow', 'HVAC'),
  ('differential_pressure', 'HVAC'),
  ('valve_position', 'HVAC'),
  ('co2_concentration', 'HVAC')
       ) AS v(name, system_code)
  JOIN metric_types m ON m.name = v.name
  JOIN system_types st ON st.code = v.system_code
ON CONFLICT DO NOTHING;

INSERT INTO schema_migrations(version) VALUES ('031_metric_catalogue_v2')
ON CONFLICT (version) DO NOTHING;

COMMIT;
