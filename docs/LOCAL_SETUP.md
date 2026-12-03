# Local Setup — Flowsmith

This is the complete setup for running Flowsmith on a developer machine.
Windows can use the one-click `.bat` scripts. macOS/Linux should use Docker
Compose.

## 1. Prerequisites

| Component | Required |
|---|---|
| OS | Windows 10/11, macOS, or Linux |
| Docker | Docker Desktop 4.x with Compose v2 |
| Python | 3.12+ |
| Node.js | 22+ with npm |
| Git | Optional, if copying the repository |
| Free ports | 8000, 5173, 5432, 6379 |

Windows `.bat` scripts also require PowerShell and `curl` (included in current
Windows builds).

## 2. Get the full project

Copy or clone the **entire repository**. Do not copy only the `.bat` files.

```text
Flowsmith/
  backend/
  frontend/
  deploy/
  docs/
  docker-compose.yml
  Dockerfile
  start.bat / restart.bat / stop.bat
```

Do not copy these from another machine:

- `.venv/` — recreate it locally
- `node_modules/` — recreate it locally
- `.env` — create it from `.env.example`
- `data/`, `backups/`, `.runtime/` — local state

## 3. Create `.env`

Copy `.env.example` to `.env` at the repository root.

Minimum local values:

```ini
POSTGRES_PASSWORD=automate
REDIS_PASSWORD=

APP_BIND=127.0.0.1
APP_PORT=8000

APP_ENV=development
PUBLIC_URL=http://localhost:5173
REGISTRATION_MODE=open
CORS_ORIGINS=http://localhost:5173,http://127.0.0.1:5173,http://localhost:8000,http://127.0.0.1:8000

JWT_SECRET=<generate-a-random-value>
CREDENTIALS_ENCRYPTION_KEY=<generate-a-valid-fernet-key>
```

Generate local secrets:

```bash
python -c "import secrets; print(secrets.token_urlsafe(48))"
python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
```

Never commit `.env` or send production secrets to another developer.

## 4. Windows one-click setup

### 4.1 Create the Python environment

From the repository root:

```bat
python -m venv .venv
.venv\Scripts\activate
pip install -r backend\requirements.txt
```

For semantic Knowledge, also install:

```bat
pip install -r backend\requirements-ai.txt
```

### 4.2 Install frontend dependencies

```bat
cd frontend
npm ci
cd ..
```

### 4.3 Start Docker Desktop

Wait until Docker Desktop reports that the engine is running.

### 4.4 Start Flowsmith

```bat
start.bat
```

The script will:

1. Start PostgreSQL and Redis in Docker.
2. Stop Docker app/worker containers to avoid port conflicts.
3. Run Alembic migrations.
4. Start the backend on `http://localhost:8000`.
5. Start the worker.
6. Start the Vite frontend on `http://localhost:5173`.
7. Run health checks.

Open:

- UI: `http://localhost:5173`
- API health: `http://localhost:8000/api/health`
- API readiness: `http://localhost:8000/api/readyz`

Stop:

```bat
stop.bat
```

Restart:

```bat
restart.bat
```

## 5. Docker-only setup (all platforms)

Use this for macOS/Linux, or if you do not want host Python/Node processes.

```bash
cp .env.example .env
# edit .env and set POSTGRES_PASSWORD, JWT_SECRET,
# CREDENTIALS_ENCRYPTION_KEY, and local URLs

docker compose up -d --build
```

The app container serves the UI and API on:

```text
http://localhost:8000
```

Check readiness:

```bash
curl http://127.0.0.1:8000/api/readyz
docker compose ps
```

Stop:

```bash
docker compose down
```

Delete local database/volumes (destructive):

```bash
docker compose down -v
```

Do not run `start.bat` while the Docker app/worker containers are running; the
script stops them on purpose to free port 8000 and the queue.

## 6. First login

On a fresh database:

1. Open the UI.
2. Register the first account. The first registered account becomes the
   platform admin.
3. Complete onboarding and create an organization/workspace if prompted.

There is no automatic demo account on a fresh install unless demo data is
explicitly seeded.

## 7. AI and Knowledge

- AI Studio, Smith, generation/chat, and the AI Agent node require an LLM
  credential. Add one under **Credentials**. There is no built-in/offline model.
- The Docker image includes `sentence-transformers` and
  `all-MiniLM-L6-v2`; Knowledge works without extra setup.
- Host `start.bat` needs `pip install -r backend\requirements-ai.txt` for
  semantic Knowledge. Without it, Knowledge is unavailable rather than silently
  using hash search.

## 8. Troubleshooting

### 502 or connection refused

- Do not run `start.bat` and Docker `app`/`worker` at the same time.
- Check ports:

```bat
netstat -ano | findstr :8000
netstat -ano | findstr :5173
```

- Stop stale processes with `stop.bat`, then start again.
- If a Windows Uvicorn reloader parent was killed, look for orphaned
  `multiprocessing.spawn` children and stop them.
- Prefer `127.0.0.1` over `localhost` when testing the API.

### Python environment issues

Do not copy `.venv` between machines. Delete it and recreate:

```bat
rmdir /s /q .venv
python -m venv .venv
.venv\Scripts\activate
pip install -r backend\requirements.txt
```

### Docker issues

```bash
docker compose ps
docker logs mat-postgres
docker logs mat-redis
docker compose up -d postgres redis
```

### Frontend issues

```bat
cd frontend
rmdir /s /q node_modules
npm ci
```

## 9. Handoff checklist

Before giving the project to another developer:

- [ ] Full repository copied, not only `.bat` files
- [ ] `.env.example` included; real `.env` excluded
- [ ] `.venv` and `node_modules` excluded
- [ ] Docker Desktop installed and running
- [ ] Python 3.12+ and Node 22+ installed
- [ ] Ports 8000, 5173, 5432, 6379 free
- [ ] `start.bat` runs on Windows, or `docker compose up -d --build` elsewhere
- [ ] `/api/readyz` returns 200
- [ ] First account registered and admin access verified
