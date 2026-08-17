# Docker

## Build & run

```bash
docker compose up -d --build
docker compose logs -f trader
open http://127.0.0.1:8080
```

The image is multi-stage (slim final layer), runs as non-root `trader`,
and binds the dashboard to `127.0.0.1` so it's not exposed on the LAN.

## Healthcheck

`/api/health` is used by the Docker healthcheck. Should return
`{"status": "ok"}` with HTTP 200 once the bot is running.

## Persistent state

Host `./data` and `./logs` are bind-mounted into the container, so the
SQLite journal and log files survive container restarts.