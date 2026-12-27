# PostgreSQL connector (`anzma.postgres`): install note

Reads an asset list from a client PostgreSQL database into the discovery tree. It reads no values or readings, and writes nothing.
Built and tested against a fake connection only: **not yet run against a real PostgreSQL server.**

## 1. The client's IT creates two views and a read-only account

The views must have exactly these column names. Replace the `FROM` parts with the client's own tables. Create them in the `public`
schema (or a schema on the account's `search_path`).

```sql
CREATE VIEW anzma_nodes AS
SELECT asset_code::text  AS external_id,   -- unique, at most 128 characters
       parent_code::text AS parent_id,     -- external_id of the node above, or NULL
       role::text        AS role,          -- building, floor, room, device or other (lower case); empty = other
       title::text       AS name,
       system_name::text AS system,        -- the client's own word for the system, or NULL
       NULL::text        AS category,      -- HVAC, NETWORKING, ACCESS_CONTROL, CCTV, FIRE_ALARM, or NULL if not certain
       NULL::boolean     AS safety,        -- true / false, or NULL if unknown
       level_no::text    AS number,        -- building or floor number, or NULL
       maker::text       AS vendor
FROM   my_asset_table;

CREATE VIEW anzma_points AS               -- required, even if it returns no rows
SELECT point_code::text AS external_id,
       asset_code::text AS node_id,        -- an external_id of anzma_nodes
       title::text      AS name,
       kind::text       AS data_type,
       unit::text       AS unit
FROM   my_point_table;

CREATE ROLE anzma_ro LOGIN PASSWORD '<a new strong password>';
GRANT CONNECT ON DATABASE <database> TO anzma_ro;
GRANT USAGE ON SCHEMA public TO anzma_ro;
GRANT SELECT ON anzma_nodes, anzma_points TO anzma_ro;   -- no other grant
```

**Leave people out of the views.** Names of persons, card numbers and similar must not appear in any column.

A row is skipped (and the tree marked incomplete) when its id is empty or repeated, when a text is longer than 128 characters or not
printable, or when `safety` is not a boolean. A parent that is not listed, or a parent loop, leaves the node without a parent.

A column that is not text is read as text (`safety` excepted).

Use whole numbers for floor and building `number`: a `numeric` 3.0 is read as "3.0" and will not match another source's "3".

**Size and clearing.** The practical limit is about 6,000 devices with points at the default 600 s walk. For a larger site raise
`ANZMA_DISCOVERY_WALK_SECONDS` (runtime, at most 3600) and Core's `ANZMA_DISCOVERY_TIMEOUT_SECONDS` (at least 60 s more). Nothing is
cleared yet: while a bad row keeps the listing incomplete, items removed from the views stay active. Fix the row first.

## 2. Instance file

The password is a secret file, never a setting. Connection strings are not accepted.

```json
{"format": "anzma-instance/1", "instance_id": "site-a-db", "adapter_id": "anzma.postgres",
 "settings": {"host": "db.site.example", "database": "facilities", "user": "anzma_ro"},
 "secret_refs": {"password": "site-a-db-password"},
 "source_code": "site-a-assets", "interval_seconds": 300}
```

| Setting | Default | Meaning |
|---|---|---|
| `host`, `database`, `user` | required | one host name or address; no socket path, no host list |
| `port` | 5432 | |
| `tls` | true | certificate and host name verified |
| `ca_file` | the image's CA bundle | path inside the container to the client's CA certificate. Set it if the server uses a private CA |
| `allow_cleartext` | false | needed with `tls=false`; still refused for a public address |
| `timeout_seconds` | 10 | connect timeout, 1 to 60. Each query is limited to 30 s |

`source_code` is the provisioned Core source (see `docs/RUNTIME_DEPLOYMENT.md`); without it discovery is refused.
The session asks for `default_transaction_read_only=on` and `statement_timeout` at connect; a connection pooler that refuses startup
options will refuse the connection.
