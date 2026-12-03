# Emergency user administration CLI

`scripts/manage_users.py` provides local recovery commands for a database that has
migrations `017_users_roles_rbac` and `018_user_sessions` applied. Run it inside the
API container so it uses that Compose project's database settings:

```bash
docker compose --env-file .env -p <project> -f deploy/compose/docker-compose.yml exec api \
  python scripts/manage_users.py reset-password --email admin@example.com
docker compose --env-file .env -p <project> -f deploy/compose/docker-compose.yml exec api \
  python scripts/manage_users.py disable-user --email operator@example.com
docker compose --env-file .env -p <project> -f deploy/compose/docker-compose.yml exec api \
  python scripts/manage_users.py enable-user --email operator@example.com
```

Check the selected Compose project/container and database before running a command.
Each command prints the resolved database host, port, and name. The interactive
confirmation can be skipped with `--yes`; this does not skip password prompts.

| Command | Effect |
|---|---|
| `reset-password` | Prompts for a new password twice; enforces the normal password policy (minimum 12 characters); clears failed-login/lock fields; revokes every existing session; writes an audit row. It does not enable a disabled account. |
| `disable-user` | Sets status to `disabled`, revokes active sessions, and writes an audit row. |
| `enable-user` | Sets status to `active` and writes an audit row. Any lingering sessions from an earlier disabled state are revoked; roles and scopes are not assigned. |

The password is never accepted as a CLI argument and neither the password nor its
hash is printed or audited. Changes and their audit row commit together. A database
guard is the final protection against disabling the last active Administrator; the
CLI also checks under the same advisory lock and responds with:

> REFUSED: Cannot disable the last active Administrator. Activate another Administrator first.

The refusal exits with status 2 and leaves the account unchanged. Database errors exit
with status 1. Successful commands exit with status 0.
