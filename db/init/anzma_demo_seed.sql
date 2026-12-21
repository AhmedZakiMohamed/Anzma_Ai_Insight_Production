-- Demo data only (buildings, locations, assets, telemetry, events). Run AFTER anzma_schema.sql, BEFORE the migrations.
-- A client install does not load this file (see deploy/compose/docker-compose.demo-seed.yml).
BEGIN;
SELECT setseed(0.42);

CREATE TEMP TABLE seed_anchor ON COMMIT DROP AS
SELECT to_timestamp(floor(extract(epoch FROM now()) / 900) * 900) AS t0;  -- now, on a 15-min grid

-- Demo reference rows (explicit ids, sequences are reset below)
INSERT INTO buildings (building_id, name) VALUES
  (1, 'Main Tower'), (2, 'Data Center Annex');

INSERT INTO locations (location_id, building_id, floor, name) VALUES
  (1, 1, 1, 'Lobby'), (2, 1, 3, 'Server Room'), (3, 1, 5, 'Roof Plant'),
  (6, 1, 2, 'Corridor 2'), (4, 2, 1, 'Control Room'), (5, 2, 2, 'Cold Aisle A');

INSERT INTO assets (asset_id, asset_code, name, asset_type, system_type_id, location_id) VALUES
  (1,  'HVAC-AHU-01',  'Air Handler 1',              'ahu',            1, 3),
  (2,  'HVAC-CRAC-01', 'CRAC Unit 1',                'crac',           1, 5),
  (3,  'HVAC-CHL-01',  'Chiller 1',                  'chiller',        1, 3),
  (4,  'NET-SW-01',    'Core Switch 1',              'switch',         2, 2),
  (5,  'NET-AP-01',    'Access Point Lobby',         'access_point',   2, 1),
  (12, 'NET-SW-02',    'Annex Switch',               'switch',         2, 4),
  (6,  'ACS-RDR-01',   'Main Door Reader',           'door_reader',    3, 1),
  (7,  'ACS-RDR-02',   'Server Room Reader',         'door_reader',    3, 2),
  (8,  'CCTV-CAM-01',  'Lobby Camera',               'camera',         4, 1),
  (9,  'CCTV-CAM-02',  'Control Room Camera',        'camera',         4, 4),
  (10, 'FIRE-PNL-01',  'Fire Panel Main',            'fire_panel',     5, 6),
  (11, 'FIRE-SMK-01',  'Smoke Detector Server Room', 'smoke_detector', 5, 2);

-- Telemetry: every 15 min for 78 h. Injected anomalies:
--   CRAC 1 temperature +9 C       from 21h to 19.5h ago
--   Core Switch 1 packet loss +4  from 31h to 30.5h ago
--   Camera 2 has no data while offline (45h-44h ago, and the last 5h)
INSERT INTO telemetry_records (asset_id, metric_id, ts, value)
SELECT p.asset_id, p.metric_id, g.ts,
       GREATEST(0, round((
           p.base
         + p.amp * sin(2 * pi() * extract(epoch FROM g.ts)::double precision / 86400.0)
         + (random() - 0.5) * p.noise
         + CASE
             WHEN p.asset_id = 2 AND p.metric_id = 1
                  AND g.ts BETWEEN a.t0 - interval '1260 minutes' AND a.t0 - interval '1170 minutes' THEN 9
             WHEN p.asset_id = 4 AND p.metric_id = 5
                  AND g.ts BETWEEN a.t0 - interval '1860 minutes' AND a.t0 - interval '1830 minutes' THEN 4
             ELSE 0
           END
       )::numeric, 2))::double precision
FROM seed_anchor a
CROSS JOIN (VALUES
    (1, 1, 22.0, 2.0, 0.6),  (1, 2, 45.0, 5.0, 2.0),  (1, 3, 12.0, 3.0, 1.0),
    (2, 1, 24.0, 1.5, 0.5),  (2, 3, 18.0, 2.0, 1.0),
    (3, 1,  7.0, 0.5, 0.3),  (3, 3, 60.0, 10.0, 3.0),
    (4, 4, 35.0, 10.0, 4.0), (4, 5,  0.2, 0.1, 0.1),  (4, 6, 55.0, 15.0, 5.0),
    (5, 6, 30.0, 12.0, 5.0), (12, 4, 28.0, 8.0, 3.0),
    (8, 8, 25.0, 0.5, 0.4),  (9, 8, 25.0, 0.5, 0.4),
    (11, 7, 0.5, 0.1, 0.05)
) AS p(asset_id, metric_id, base, amp, noise)
CROSS JOIN LATERAL generate_series(a.t0 - interval '78 hours', a.t0, interval '15 minutes') AS g(ts)
WHERE NOT (p.asset_id = 9
           AND (g.ts BETWEEN a.t0 - interval '2700 minutes' AND a.t0 - interval '2640 minutes'
                OR g.ts >= a.t0 - interval '300 minutes'));

-- Heartbeats: hourly for every asset (Camera 2 silent while offline)
INSERT INTO event_records (asset_id, event_type_id, ts, severity, details)
SELECT s.asset_id, 12, g.ts, 'info', jsonb_build_object('source', 'heartbeat')
FROM seed_anchor a
CROSS JOIN assets s
CROSS JOIN LATERAL generate_series(a.t0 - interval '78 hours', a.t0, interval '1 hour') AS g(ts)
WHERE NOT (s.asset_id = 9
           AND (g.ts BETWEEN a.t0 - interval '2700 minutes' AND a.t0 - interval '2640 minutes'
                OR g.ts >= a.t0 - interval '300 minutes'));

-- Incident-style events (minutes ago, relative to the anchor)
INSERT INTO event_records (asset_id, event_type_id, ts, severity, details)
SELECT v.asset_id, v.event_type_id, a.t0 - v.mins_ago * interval '1 minute', v.severity, v.details::jsonb
FROM seed_anchor a
CROSS JOIN (VALUES
    (6, 3, 3500, 'info',     '{"badge":"B-2211"}'),
    (7, 1, 3000, 'critical', '{"note":"door forced"}'),
    (9, 6, 2700, 'warning',  '{"reason":"no video signal"}'),
    (9, 7, 2640, 'info',     '{}'),
    (6, 2, 2400, 'warning',  '{"seconds_open":240}'),
    (4, 4, 1860, 'critical', '{"port":"Gi1/0/24"}'),
    (4, 5, 1830, 'info',     '{"port":"Gi1/0/24"}'),
    (7, 3, 1560, 'warning',  '{"badge":"B-1042"}'),
    (7, 3, 1555, 'warning',  '{"badge":"B-1042"}'),
    (7, 3, 1550, 'warning',  '{"badge":"B-1042"}'),
    (2, 10, 1260, 'critical','{"code":"HIGH_TEMP"}'),
    (2, 11, 1170, 'info',    '{}'),
    (11, 8, 720, 'critical', '{"zone":"Server Room"}'),
    (11, 9, 708, 'info',     '{"cleared_by":"operator"}'),
    (9, 6, 300, 'warning',   '{"reason":"no video signal"}')
) AS v(asset_id, event_type_id, mins_ago, severity, details);

-- Reset identity counters after inserting explicit ids
SELECT setval(pg_get_serial_sequence('buildings','building_id'),       (SELECT MAX(building_id)    FROM buildings));
SELECT setval(pg_get_serial_sequence('locations','location_id'),       (SELECT MAX(location_id)    FROM locations));
SELECT setval(pg_get_serial_sequence('assets','asset_id'),             (SELECT MAX(asset_id)       FROM assets));

COMMIT;

-- Checks (expect: span >= 72 hours, both bad_* counts = 0)
SELECT min(ts) AS first_ts, max(ts) AS last_ts, max(ts) - min(ts) AS span FROM telemetry_records;
SELECT (SELECT count(*) FROM telemetry_records) AS telemetry_rows,
       (SELECT count(*) FROM event_records)     AS event_rows,
       (SELECT count(*) FROM alerts)            AS alert_rows;
SELECT count(*) AS bad_telemetry
FROM telemetry_records t JOIN assets a USING (asset_id)
LEFT JOIN metric_type_system_compat c ON c.metric_id = t.metric_id AND c.system_type_id = a.system_type_id
WHERE c.metric_id IS NULL;
SELECT count(*) AS bad_events
FROM event_records e JOIN assets a USING (asset_id)
LEFT JOIN event_type_system_compat c ON c.event_type_id = e.event_type_id AND c.system_type_id = a.system_type_id
WHERE c.event_type_id IS NULL;