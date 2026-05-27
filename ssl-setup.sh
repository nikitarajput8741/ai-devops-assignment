#!/usr/bin/env bash
# ─────────────────────────────────────────────────────────────────────────────
# ssl-setup.sh
# Option A: Generate a self-signed cert for local/dev use
# Option B: Obtain a Let's Encrypt cert (requires a real domain + port 80 open)
# ─────────────────────────────────────────────────────────────────────────────
set -euo pipefail

SSL_DIR="$(dirname "$0")/../nginx/ssl"
mkdir -p "$SSL_DIR"

MODE="${1:-self-signed}"   # pass "letsencrypt" as first arg for real certs

# ── Option A: Self-signed (dev / no domain) ───────────────────────────────────
if [ "$MODE" = "self-signed" ]; then
    echo "Generating self-signed certificate..."
    openssl req -x509 -nodes -days 365 -newkey rsa:2048 \
        -keyout "$SSL_DIR/privkey.pem" \
        -out    "$SSL_DIR/fullchain.pem" \
        -subj "/C=US/ST=Dev/L=Localhost/O=Dev/CN=localhost" \
        -addext "subjectAltName=DNS:localhost,IP:127.0.0.1"
    echo "✅ Self-signed cert written to $SSL_DIR"
    echo ""
    echo "NOTE: Browsers will show a security warning for self-signed certs."
    echo "For production, use Let's Encrypt (run with 'letsencrypt' argument)."

# ── Option B: Let's Encrypt via Certbot ──────────────────────────────────────
elif [ "$MODE" = "letsencrypt" ]; then
    DOMAIN="${2:-yourdomain.com}"
    EMAIL="${3:-admin@yourdomain.com}"

    echo "Obtaining Let's Encrypt certificate for $DOMAIN..."

    # Install certbot if missing
    if ! command -v certbot &>/dev/null; then
        apt-get update && apt-get install -y certbot
    fi

    # Stop nginx temporarily for standalone challenge
    docker compose stop nginx 2>/dev/null || true

    certbot certonly \
        --standalone \
        --non-interactive \
        --agree-tos \
        --email "$EMAIL" \
        -d "$DOMAIN"

    # Copy certs to nginx ssl dir
    cp /etc/letsencrypt/live/"$DOMAIN"/fullchain.pem "$SSL_DIR/fullchain.pem"
    cp /etc/letsencrypt/live/"$DOMAIN"/privkey.pem   "$SSL_DIR/privkey.pem"

    # Auto-renew cron
    (crontab -l 2>/dev/null; echo "0 3 * * * certbot renew --quiet && \
        cp /etc/letsencrypt/live/$DOMAIN/fullchain.pem $SSL_DIR/fullchain.pem && \
        cp /etc/letsencrypt/live/$DOMAIN/privkey.pem $SSL_DIR/privkey.pem && \
        docker compose -f /opt/app/docker-compose.yml restart nginx") | crontab -

    docker compose start nginx
    echo "✅  Let's Encrypt cert installed and auto-renewal configured."
fi
