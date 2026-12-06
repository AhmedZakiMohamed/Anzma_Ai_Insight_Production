    except HTTPException:
        raise
    except DB_ERRORS as exc:
        raise HTTPException(503, str(exc))
sio = socketio.AsyncServer(async_mode="asgi", cors_allowed_origins=socketio_cors_origins(CORS_ALLOWED_ORIGINS))
_socket_principals = {}


def _load_socket_user_authorization(principal):
    """Recheck a user's live session and current scopes before delivering each alert batch."""
    if principal is None or principal.kind != "user" or principal.session_id is None:
        return None
    conn = None
    try:
        conn = da.connect(host=os.getenv("PGHOST", "localhost"), port=os.getenv("PGPORT", "5432"),
                          dbname=os.getenv("PGDATABASE", "anzma"), user=os.getenv("PGUSER", "postgres"),
                          password=os.getenv("PGPASSWORD", ""))
        with conn.cursor() as cur:
            cur.execute("""SELECT EXISTS (
                             SELECT 1 FROM user_sessions s JOIN users u USING(user_id)
                              WHERE s.session_id=%s AND s.user_id=%s AND s.revoked_at IS NULL
                                AND s.expires_at > now() AND u.status='active'
                                AND (u.expires_at IS NULL OR u.expires_at > now())
                           ) AS live""", (principal.session_id, principal.user_id))
            if not cur.fetchone()["live"]:
                return None
            authorization = rbac.load_authorization(cur, principal.user_id)
        conn.commit()
        return authorization if authorization.allows("alerts.view") else None
    finally:
        if conn is not None:
            conn.close()


def _socket_alert_decision(principal, building_id: int, system_code: str) -> str:
    """Return allow, scope, revoke, or unavailable; fail closed for per-user sockets."""
    if AUTH_DISABLED or principal is None:
        return "allow"
    if principal.kind == "service":
        return "revoke"
    try:
        authorization = _load_socket_user_authorization(principal)
    except Exception as exc:
        logger.warning("Socket.IO alert authorization unavailable: %s", type(exc).__name__)
        return "unavailable"
    if authorization is None:
        return "revoke"
    return "allow" if authorization.allows_scope(building_id, system_code) else "scope"


def _alert_scope_map(alert_ids: list[int]) -> dict[int, dict]:
    if not alert_ids:
        return {}
    with day2_connect() as conn:
        with conn.cursor() as cur:
            cur.execute("""SELECT al.alert_id,l.building_id,st.code AS system_code
                             FROM alerts al JOIN assets a USING(asset_id)
                             JOIN system_types st USING(system_type_id)
                             JOIN locations l USING(location_id)
                            WHERE al.alert_id=ANY(%s)""", (alert_ids,))
            return {row["alert_id"]: {"building_id": row["building_id"], "system_code": row["system_code"]}
                    for row in cur.fetchall()}


async def _emit_scoped_alerts(alerts: list[dict], scopes: dict[int, dict]) -> int | None:
    """Deliver each alert only to authenticated user sockets authorized for its stored asset."""
    last_id = None
    for alert in alerts:
        alert_id = alert["id"]
        scope = scopes.get(alert_id)
        if scope is None:
            logger.warning("Socket.IO skipped alert without resolvable asset scope: alert_id=%s", alert_id)
            last_id = alert_id if last_id is None else max(last_id, alert_id)
            continue
        for sid, principal in list(_socket_principals.items()):
            decision = await asyncio.to_thread(_socket_alert_decision, principal,
                                                scope["building_id"], scope["system_code"])
            if decision == "allow":
                await sio.emit("new_alert", jsonable_encoder(alert), to=sid)
            elif decision == "revoke":
                _socket_principals.pop(sid, None)
                await sio.disconnect(sid)
        last_id = alert_id if last_id is None else max(last_id, alert_id)
    return last_id


@sio.event
async def connect(sid, environ, auth=None):
    """Socket.IO shares the user API bearer token, separately from ingestion keys."""
    if AUTH_DISABLED:
        _socket_principals[sid] = None
