# Administrator user lifecycle API

All routes below require an authenticated user with `users.manage`. Errors use
`{"detail":{"code":"…","message":"…"}}`. Disabling is the normal,
reversible way to remove access. It preserves role assignments, personal access,
scopes, layouts, and prior audit history. Re-enabling restores that same access;
revoked sessions and account links are not restored.

## List and inspect users

### `GET /admin/users`

Optional query parameters: `q`, `status` (`pending`, `active`, or `disabled`),
`limit`, and `offset`.

Each user item includes `status`, `can_disable`, `can_delete`, and `disabled_at`.
`disabled_at` is the latest `user.disabled` audit timestamp when the current
status is disabled; it is `null` if no such audit entry exists. `can_disable` is
false for the requesting user, an already-disabled user, or the last active
Administrator. `can_delete` is true only for a non-self pending or disabled
user. These flags are guidance for clients; the server always rechecks every
condition when a mutation is requested.

### `GET /admin/users/{user_id}`

Returns the same user item shape as the list endpoint.

## Disable and enable

### `POST /admin/users/{user_id}/disable`

No request body. Returns the updated user item with `status: "disabled"`.
Repeated calls are safe. All server-side sessions and unused, unrevoked invite
and password-reset tokens are revoked. Existing role links, personal role and
its permissions/scopes, dashboard layouts, and prior audit rows are preserved.

### `POST /admin/users/{user_id}/enable`

No request body. Returns the updated user item with `status: "active"`.
Repeated calls are safe. The user's existing roles, permissions, scopes, and
layouts become effective again. New login is required because old sessions were
revoked during disable.

### `PATCH /admin/users/{user_id}`

Backward-compatible general update. A status-only request such as
`{"status":"disabled"}` or `{"status":"active"}` has the same lifecycle
behavior as the convenience endpoints. Existing fields remain available.

Disable/enable errors include `403 AUTH_FORBIDDEN`, `404 USER_NOT_FOUND`,
`409 CANNOT_MODIFY_SELF` when disabling the caller, and `409 LAST_ADMINISTRATOR`
when the operation would remove the last active Administrator.

## Permanently delete a user

### `DELETE /admin/users/{user_id}`

This is a permanent operation. The target must be `disabled` or `pending`, and
must not be the requesting user. The JSON body must confirm the exact target
email (comparison trims surrounding whitespace and ignores case):

```json
{"confirm_email":"person@example.com"}
```

Success response:

```json
{
  "status":"deleted",
  "user_id":123,
  "removed":{
    "sessions":0,
    "tokens":0,
    "layouts":0,
    "role_assignments":0,
    "personal_access":{"roles":0,"permissions":0,"scopes":0}
  }
}
```

Counts describe rows removed by the user's cascading deletion. `layouts` includes
the user's layouts and layouts owned by the user's personal role. The append-only
`audit_log` is not deleted. The `user.deleted` audit row records the email,
display name, previous status, assigned role names, and these removal counts.

Errors include `403 AUTH_FORBIDDEN`, `404 USER_NOT_FOUND`, `422
DELETE_CONFIRMATION_REQUIRED` for a missing or mismatched email,
`409 USER_MUST_BE_DISABLED_FIRST` for an active user, `409 CANNOT_MODIFY_SELF`,
and `409 LAST_ADMINISTRATOR`. The existing advisory lock and API/database
last-Administrator guards remain in place.

No schema migration is required; the disabled timestamp is derived from the
existing append-only audit log.
