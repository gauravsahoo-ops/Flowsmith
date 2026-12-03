# 502 Bad Gateway Troubleshooting

A 502 comes from the reverse proxy, not from Flowsmith itself. The proxy could
not get a valid response from the app. The usual causes are an app restart,
OOM kill, wrong upstream address, or a temporary connection failure.

## 1. Confirm the app is healthy

```bash
docker compose ps
docker inspect mat-app --format \
  'status={{.State.Status}} exit={{.State.ExitCode}} oom={{.State.OOMKilled}} restarts={{.RestartCount}}'

curl -fsS http://127.0.0.1:8000/api/health
curl -fsS http://127.0.0.1:8000/api/readyz
```

If the app is restarting or `OOMKilled=true`, raise memory limits first:

```env
APP_MEMORY_LIMIT=2G
WORKER_MEMORY_LIMIT=2G
POSTGRES_MEMORY_LIMIT=2G
REDIS_MEMORY_LIMIT=1G
```

Then recreate:

```bash
docker compose up -d --no-deps app worker
```

## 2. Check nginx

```bash
sudo nginx -t
sudo tail -100 /var/log/nginx/error.log
```

Look for:

- `connect() failed (111: Connection refused)` — app is down or restarting;
  upstream address is wrong; or nginx is in a different container network.
- `upstream prematurely closed connection` — app crashed or was killed mid-request.
- `no live upstreams` — the single upstream failed health checks.
- `upstream timed out` — long AI/Knowledge request; usually 504.

Use `deploy/nginx/flowsmith.conf` as the reference. It uses `127.0.0.1`
instead of `localhost` (avoids IPv6 `::1` connection failures) and adds
short connect timeouts, keepalive, and `proxy_next_upstream`.

```bash
sudo cp deploy/nginx/flowsmith.conf /etc/nginx/sites-available/flowsmith.conf
sudo nginx -t && sudo systemctl reload nginx
```

## 3. Development reloader on a public server

`APP_ENV=development` enables Uvicorn's stat-reloader. On a public server this
causes restarts and intermittent 502s. Set:

```env
APP_ENV=production
PUBLIC_URL=https://your-domain
```

Flowsmith now disables reload when `APP_ENV=development` is combined with a
non-local `PUBLIC_URL`, but production should still set `APP_ENV=production`.

## 4. Single-instance restarts

A single app container has a short gap during `docker compose up`,
`docker compose restart`, or a crash. For true zero-downtime:

- run two app instances behind nginx/HAProxy and reload upstreams after the new
  instance is healthy; or
- deploy with the Kubernetes values in
  `deploy/helm/flowsmith/values-production-global.yaml` (3 replicas).

Nginx retries help only when there is a second healthy upstream.

## 5. Duplicate listeners on port 8000

This is a common local cause. A stale host `python -m app.serve` can remain
bound to `0.0.0.0:8000` alongside Docker, so requests alternate between the two
processes. Check:

```bash
# Windows
netstat -ano | findstr :8000
Get-CimInstance Win32_Process |
  Where-Object { $_.CommandLine -match 'app.serve|app.queue.worker' }

# Linux/macOS
ss -ltnp | grep :8000
ps aux | grep -E 'app.serve|app.queue.worker'
```

Stop stale host processes (not the Docker containers), then confirm Docker owns
the port. On Windows, killing a Uvicorn reloader parent can leave its
`multiprocessing.spawn` child alive; look for `spawn_main` processes whose
parent PID no longer exists and stop them too.

```bash
docker compose ps app
curl -fsS http://127.0.0.1:8000/api/readyz
```

## 6. Local `localhost:5173` 502

The Vite proxy returns 502 when the backend container is restarting or not
running. Check:

```bash
docker compose ps app
docker logs mat-app --tail 100
curl -fsS http://127.0.0.1:8000/api/health
```

Use `http://127.0.0.1:8000` directly to confirm the backend. If you are
restarting the backend while editing, the 502 is expected for a few seconds.

## 7. If it persists

Capture and send:

```bash
docker compose ps
docker inspect mat-app --format '{{json .State}}'
docker logs mat-app --since 30m
docker logs mat-worker --since 30m
sudo tail -200 /var/log/nginx/error.log
curl -v https://your-domain/api/health
```

Include the exact timestamp and URL of the 502. The nginx error log usually
identifies the cause in one line.
