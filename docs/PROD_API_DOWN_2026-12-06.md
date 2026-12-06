# Production check — API down, data intact

**When:** 2026-12-06 16:02–16:07 UTC (read-only). Nothing was restarted, recreated, or written in Postgres.

## What is up

| Check | Result |
|---|---|
| `https://epe.sedamedical.com/` | HTTP 200, TLS verify ok. Certificate `notBefore` 2026-10-18, `notAfter` **2027-01-16**, Let's Encrypt YE1 |
| Host | SSH ok. `uptime` 11 days 5 hours. Load ~0.7. Disk 19/50 GB. RAM available ~3.0 GiB |
| `epe-proxy-caddy-1` | running since **2026-11-25 10:56:44Z**, 0 restarts |
| `postgres_n8n` | running since the same boot, 0 restarts. `pg_isready` on its socket: accepting. Host `127.0.0.1:5432` TCP open. Laptop tunnel `127.0.0.1:25432` open |
| Backup | `/root/backups/epe/backup-epe-live.status` = `OK 2026-12-06T00:20:01Z` |

`docker compose ps` in `/opt/epe-proxy` failed with "no configuration file provided" only because the file is named `caddy-compose.yml` and needs `-f`. Not a fault.

## What is down

`GET https://epe.sedamedical.com/webhook/api/periods` → **502** (about 5–13 s). Caddy error: `read tcp 172.22.0.2 → 172.17.0.1:5678: connection reset by peer`. That matches `infra/Caddyfile`: `/webhook/*` is `reverse_proxy host.docker.internal:5678`.

`n8n-n8n-1` is crash-looping. At 16:07 UTC: `RestartCount` **51929**, image still the pinned digest `sha256:0a65e6e5995c19e0cf7e83d6b08ffa6c1898e8a53ff1658e6e7b22e68576c673`. Every start logs:

```text
There was an error initializing DB
connect EHOSTUNREACH 172.18.0.4:5432
```

`getent hosts postgres` inside n8n resolves to **172.18.0.4**, which is `postgres_n8n`'s current address. The name is right. The packet does not arrive.

Retained json logs (4 files, older ones rotated away) contain only this error, from **2026-12-02 21:00:12Z** through the check. **17739** `error initializing DB` lines in those files. At that rate, 51929 restarts is about 11 days, which lands on the **2026-11-25 10:56Z** reboot. The Nov 25 start is arithmetic, not a log line we still have.

## Why the packets miss

On `n8n_default` three containers use MAC `02:42:ac:12:00:03`:

| Container | IP | MAC source |
|---|---|---|
| `postgres_main` | 172.18.0.2 | pinned in `Config.MacAddress` since create 2025-05-24. Not this project's container |
| `n8n-n8n-1` | 172.18.0.3 | not pinned; Docker derives `02:42:ac:12:00:XX` from the last octet |
| `postgres_n8n` | 172.18.0.4 | pinned in `Config.MacAddress` since create 2024-10-06, still the `.3` MAC |

`redis_prod` is `172.18.0.5` / `02:42:ac:12:00:05` and is fine. A bridge FDB entry can name only one port for that MAC. Measured during the check: `02:42:ac:12:00:03` → `vethbdc700c`, which is `postgres_n8n`'s peer (iflink 18). n8n's own NIC is the same MAC, so a connect to `172.18.0.4` returns `EHOSTUNREACH`. From `postgres_main`, `pg_isready -h 172.18.0.4` returned **no response**. The host can still open TCP to `172.18.0.4:5432`, which is why the SSH tunnel looks alive while the API does not.

Firewall `EPE-DOCKER-USER` is unchanged and is not the cause: the drop rules match `i eth0` only. Same-bridge FORWARD is ACCEPT.

## Data (read inside `postgres_n8n`, user `admin`, database `epe_2026`)

No row was updated.

| Fact | Value |
|---|---|
| users | 89 |
| evaluations | 183 |
| evaluation_scores | 611 |
| score_corrections | 0 |
| period_results | 0 |
| periods | 1 Annual 2025 closed; **2 H1-2026 active, started 2026-08-26 10:08:54Z**; 5 Annual 2026 draft |
| last `evaluations.updated_at` | 2026-10-20 05:23:37Z |
| last n8n `workflow_entity.updatedAt` | 2026-09-06 13:40:13Z |

## Fix (done 2026-12-06, owner-approved)

Recon before acting changed the plan. `postgres_n8n` was created by plain `docker run` (no labels, `postgres:latest`, anonymous volume `a3bc67b0…`), so recreating it risked a different image and a lost volume binding. It was reconnected instead. `postgres_main` was also broken by the collision: `pg_isready -h 172.18.0.2` from the bridge had no response. It was not touched; the fix on our side repaired it.

1. Dumps: `epe_2026` (25 table-data entries) and the whole `postgres` DB (n8n + 2025 archive, 64) via `pg_dump -Fc` → `backups/2026-12-06-mac-fix/`, md5 `9b0d7b55…` / `51a64ff4…` equal on VPS and Mac; VPS copies removed, `/root/epe_stand_tmp` empty.
2. `postgres_n8n`: `network disconnect` + API connect with `IPv4Address 172.18.0.4`, alias `postgres`, MAC `02:42:ac:12:00:04`. `StartedAt` unchanged (no Postgres restart).
3. `n8n-n8n-1`: reconnect at fixed `172.18.0.10` (MAC `:0a`). Its pool had opened a few seconds before the move and then timed out, so one `docker restart` (`RestartCount` reset to 0).
4. Restart test: `docker restart postgres_n8n` → MAC stayed `:04`; n8n logged 2 timeouts during the restart and recovered without a restart.

## After

| Check | Result |
|---|---|
| Site | 200 |
| `GET /webhook/api/periods`, `/api/employees` | 401 `TOKEN_MISSING` |
| `POST /webhook/auth/login` (fake user) | 401 «Неверный email или пароль» (real DB read) |
| n8n | 37 activated = 37 active; Auth Guard `active=false`, `updatedAt 2026-08-18 16:34:30.674` |
| `epe_2026` | 89 / 183 / 611 / 0 / 0, periods unchanged |
| 2025 archive (`postgres.performance_db`) | 73 / 234 / 644 / 3 |
| `postgres_main` | bridge `.2` accepting; host `:5431` open |
| `redis_prod` | PONG; n8n → redis TCP ok |
| Portainer `:9000`, n8n `:5678/healthz` | 200 |

Network now: `postgres_main .2 :03`, `postgres_n8n .4 :04`, `redis_prod .5 :05`, `n8n .10 :0a`.

Residual risk (BUG-083): `postgres_main` keeps a pinned `:03`; n8n's `.10` is not in the Portainer stack file, so a redeploy can land on `.3` again. No monitoring caught an 11-day outage.
