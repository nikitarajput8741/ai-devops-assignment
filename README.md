# Production FastAPI Deployment — DevOps Assignment

A fully production-ready deployment of a FastAPI application with PostgreSQL, Redis, NGINX reverse proxy, CI/CD via GitHub Actions, monitoring, and security hardening.

---

## Architecture Overview

```
Internet
    │
    ▼
┌─────────────────────────────────┐
│         Cloudflare (CDN/WAF)    │  ← optional bonus layer
└──────────────┬──────────────────┘
               │ HTTPS
    ▼
┌─────────────────────────────────┐
│   NGINX (reverse proxy + TLS)   │  port 80/443
│   • Rate limiting (30 req/min)  │
│   • Security headers            │
│   • Gzip compression            │
└──────────────┬──────────────────┘
               │ HTTP (internal)
    ▼
┌─────────────────────────────────┐   ┌───────────────────┐
│        FastAPI (uvicorn)        │──▶│  Redis (cache)    │
│        2 workers, port 8000     │   │  TTL 5 min, LRU   │
│        Health: GET /health      │   └───────────────────┘
└──────────────┬──────────────────┘
               │ SQLAlchemy
    ▼
┌─────────────────────────────────┐
│      PostgreSQL 16              │  internal network only
│      Persistent volume          │
└─────────────────────────────────┘

CI/CD:  GitHub → GitHub Actions → GHCR → VPS (SSH deploy)
Monitor: Prometheus → Grafana   (docker-compose.monitoring.yml)
```

---

## Repository Structure

```
.
├── app/
│   ├── main.py               # FastAPI application
│   ├── requirements.txt
│   └── Dockerfile            # Multi-stage build
├── nginx/
│   ├── nginx.conf            # Main NGINX config
│   ├── conf.d/app.conf       # Virtual host + SSL
│   └── ssl/                  # Certs (gitignored)
├── scripts/
│   ├── init.sql              # DB bootstrap
│   ├── backup.sh             # Daily backup cron
│   ├── server-setup.sh       # First-run VPS hardening
│   └── ssl-setup.sh          # Self-signed or Let's Encrypt
├── monitoring/
│   └── prometheus.yml
├── .github/workflows/
│   └── deploy.yml            # CI/CD pipeline
├── docker-compose.yml
├── docker-compose.monitoring.yml
├── .env.example
└── README.md
```

---

## Quick Start (Local Dev)

```bash
# 1. Clone
git clone https://github.com/yourorg/prod-api && cd prod-api

# 2. Environment
cp .env.example .env
# Edit .env with your values

# 3. SSL cert (self-signed for local)
bash scripts/ssl-setup.sh self-signed

# 4. Launch
docker compose up -d --build

# 5. Test
curl http://localhost/health
# → {"status":"ok","database":"ok","redis":"ok",...}
```

---

## Deployment to a VPS

### Prerequisites
- Ubuntu 22.04 VPS (minimum 1 vCPU, 1 GB RAM)
- A domain name pointed at the server IP (for Let's Encrypt)
- SSH access as root initially

### Step 1 — Harden the server

```bash
# On the server as root
curl -fsSL https://raw.githubusercontent.com/yourorg/prod-api/main/scripts/server-setup.sh | bash
```

This script:
- Creates a `deploy` user with sudo
- Disables root SSH login and password auth
- Sets up **UFW** firewall (allow 22, 80, 443 only)
- Installs **fail2ban** (bans IPs after 5 failed SSH attempts)
- Enables **unattended security upgrades**
- Installs Docker + Docker Compose plugin
- Schedules daily database backups at 2am

### Step 2 — Add deploy SSH key

```bash
# On your local machine
ssh-keygen -t ed25519 -C "github-actions-deploy"
cat ~/.ssh/id_ed25519.pub   # copy this

# On the server as root
echo "<paste public key>" >> /home/deploy/.ssh/authorized_keys
```

### Step 3 — Configure GitHub Secrets

In your GitHub repo → Settings → Secrets → Actions:

| Secret          | Value                                  |
|-----------------|----------------------------------------|
| `VPS_HOST`      | Your server IP or domain               |
| `VPS_USER`      | `deploy`                               |
| `VPS_SSH_KEY`   | Contents of `~/.ssh/id_ed25519` (private) |
| `VPS_PORT`      | `22` (or your custom port)             |

### Step 4 — First deploy

```bash
# On the server as deploy
mkdir -p /opt/app
cd /opt/app
cp .env.example .env
nano .env   # set strong passwords

# SSL
bash scripts/ssl-setup.sh letsencrypt yourdomain.com admin@yourdomain.com

# Start stack
docker compose up -d
```

### Step 5 — Verify

```bash
curl https://yourdomain.com/health
# → {"status":"ok","database":"ok","redis":"ok"}

docker compose ps      # all should show "healthy"
docker compose logs -f api  # watch logs
```

---

## SSL Configuration

### No Domain (Development)
```bash
bash scripts/ssl-setup.sh self-signed
```
Generates a 365-day self-signed cert in `nginx/ssl/`. The browser will show a warning — bypass with `curl -k` or accept in browser.

### With Domain (Production — Let's Encrypt)
```bash
bash scripts/ssl-setup.sh letsencrypt yourdomain.com admin@yourdomain.com
```
- Uses **Certbot standalone** challenge
- Auto-renewal cron installed (`0 3 * * *`)
- Certs copied to `nginx/ssl/` on renewal

### With Cloudflare (Bonus)
1. Proxy domain through Cloudflare (orange cloud)
2. In Cloudflare: SSL/TLS mode → **Full (strict)**
3. Download Cloudflare Origin Certificate → place in `nginx/ssl/`
4. Enable **HTTP Strict Transport Security** in Cloudflare
5. Set up **WAF rules** and **Rate Limiting** in Cloudflare dashboard

---

## Environment Variables

| Variable            | Description                        | Required |
|---------------------|------------------------------------|----------|
| `APP_ENV`           | `production` / `development`       | Yes      |
| `SECRET_KEY`        | App secret (use 32+ random chars)  | Yes      |
| `POSTGRES_USER`     | PostgreSQL username                | Yes      |
| `POSTGRES_PASSWORD` | PostgreSQL password                | Yes      |
| `POSTGRES_DB`       | PostgreSQL database name           | Yes      |
| `REDIS_PASSWORD`    | Redis auth password                | Yes      |
| `IMAGE_TAG`         | Docker image tag (set by CI)       | CI only  |
| `S3_BUCKET`         | S3 bucket for backup uploads       | Optional |

---

## CI/CD Pipeline

```
git push main
      │
      ▼
  [test job]
  • Spins up Postgres + Redis as services
  • Installs deps & runs pytest
      │
      ▼
  [build job]
  • Docker Buildx (multi-arch)
  • Pushes to GHCR with SHA tag + :latest
      │
      ▼
  [deploy job]
  • SCP: copies compose files to /opt/app
  • SSH: docker compose pull → rolling scale-up
  • Smoke test: curl /health
```

### Zero-Downtime Deploy Strategy

The pipeline uses a **rolling scale** approach:
1. Pull the new image
2. Scale API to 2 replicas (old + new)
3. Wait 15s for health checks
4. Scale back to 1 (removes old container)

NGINX keeps connections alive during this window. For true blue/green, Traefik or AWS ALB is recommended at scale.

---

## Health Check

```
GET /health

200 OK
{
  "status": "ok",
  "env": "production",
  "timestamp": "2024-01-15T10:30:00",
  "database": "ok",
  "redis": "ok"
}

503 Service Unavailable  (if DB or Redis unreachable)
{
  "status": "degraded",
  "database": "error: ...",
  "redis": "ok"
}
```

Docker, NGINX, and GitHub Actions all use this endpoint.

---

## Logging Strategy

| Layer      | Log Location                  | Rotation        |
|------------|-------------------------------|-----------------|
| FastAPI    | `/app/logs/app.log` + stdout  | Docker json-file, max 10MB × 5 |
| NGINX      | `/var/log/nginx/` (volume)    | Docker json-file, max 10MB × 5 |
| PostgreSQL | Docker stdout                 | Docker json-file, max 10MB × 3 |
| Redis      | Docker stdout                 | Docker json-file, max 5MB × 3  |

**Log format** includes timestamp, level, logger name, and message. NGINX access logs include upstream response time for performance monitoring.

View logs:
```bash
docker compose logs -f api      # FastAPI
docker compose logs -f nginx    # NGINX
docker compose logs --tail=100  # all services
```

---

## Backup & Restore

### Automatic Backups
Cron runs `scripts/backup.sh` daily at 2am:
- Dumps PostgreSQL to `/opt/backups/postgres/db_YYYYMMDD_HHMMSS.sql.gz`
- Retains last 7 days locally
- Optionally uploads to S3 (set `S3_BUCKET` in `.env`)

### Manual Backup
```bash
docker exec prod_db pg_dump -U appuser appdb | gzip > backup_$(date +%Y%m%d).sql.gz
```

### Restore
```bash
gunzip -c backup_20240115.sql.gz | docker exec -i prod_db psql -U appuser appdb
```

---

## Monitoring (Bonus)

```bash
# Start monitoring stack
docker compose -f docker-compose.yml -f docker-compose.monitoring.yml up -d
```

| Service        | URL                      | Credentials       |
|----------------|--------------------------|-------------------|
| Prometheus     | http://localhost:9090    | none              |
| Grafana        | http://localhost:3000    | admin / (env var) |
| cAdvisor       | http://localhost:8080    | none              |
| Node Exporter  | http://localhost:9100    | none              |

All monitoring ports are bound to `127.0.0.1` only — access via SSH tunnel:
```bash
ssh -L 3000:localhost:3000 deploy@yourserver
```

---

## Security Measures Summary

| Layer         | Measure                                                        |
|---------------|----------------------------------------------------------------|
| OS            | Non-root deploy user, SSH key only, no password auth           |
| Firewall      | UFW: allow 22/80/443 only                                      |
| Brute-force   | fail2ban: ban after 5 SSH failures for 1 hour                  |
| Updates       | Unattended security upgrades                                   |
| Docker        | Non-root container user, resource limits, internal networks    |
| NGINX         | TLS 1.2/1.3 only, HSTS, security headers, rate limiting        |
| DB/Redis      | Not exposed on host network, password auth, internal-only      |
| Secrets       | Never in image or repo; `.env` only on server, secrets in CI   |
| Images        | Multi-stage build minimises attack surface                     |

---

## Troubleshooting

**Container won't start**
```bash
docker compose logs api       # check error message
docker compose ps             # check health status
```

**DB connection refused**
```bash
docker exec prod_db pg_isready -U appuser   # is postgres up?
docker compose restart db api               # restart both
```

**SSL cert error in NGINX**
```bash
docker exec prod_nginx nginx -t             # test config
ls -la nginx/ssl/                           # certs present?
```

**High memory / CPU**
```bash
docker stats                                # live resource usage
```
