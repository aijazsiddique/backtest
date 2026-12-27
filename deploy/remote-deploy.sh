#!/usr/bin/env bash
# Runs on the VPS (from the deployer container). Expects the new code at /tmp/bt.tgz.
# Keeps .env (secrets), data/ (SQLite + candles) and backups/ across deploys.
set -euo pipefail
APP_DIR=/docker/btapp
# The first deploy used the project name "bt", which Hostinger's Docker Manager can't open (names need
# 3+ characters). Move its secrets over once and stop it.
if [ -f /docker/bt/docker-compose.yml ] && [ ! -f "$APP_DIR/.env" ]; then
  mkdir -p "$APP_DIR"
  [ -f /docker/bt/.env ] && cp -a /docker/bt/.env "$APP_DIR/.env"
  (cd /docker/bt && docker compose down --remove-orphans) || true
  mv /docker/bt/docker-compose.yml /docker/bt/docker-compose.yml.old || true
fi
mkdir -p "$APP_DIR"
cd "$APP_DIR"

# Back up the app database before anything changes
if [ -f data/bt.sqlite3 ]; then
  mkdir -p backups
  f="backups/predeploy-$(date -u +%Y%m%dT%H%M%SZ).sqlite3"
  python3 - "$f" <<'PY'
import sqlite3, sys
src = sqlite3.connect("data/bt.sqlite3"); out = sqlite3.connect(sys.argv[1] + ".part")
src.backup(out); out.close(); src.close()
PY
  mv "$f.part" "$f"
  echo "Backed up the database to $APP_DIR/$f"
  ls -1t backups/predeploy-*.sqlite3 2>/dev/null | tail -n +11 | xargs -r rm -f
fi

# Replace the code, keeping secrets and data
find "$APP_DIR" -mindepth 1 -maxdepth 1 ! -name .env ! -name data ! -name backups -exec rm -rf {} +
tar xzf /tmp/bt.tgz -C "$APP_DIR"
rm -f /tmp/bt.tgz
mkdir -p data backups
chown -R 10001:10001 data backups

if [ ! -f .env ]; then
  umask 077
  {
    echo "BT_PUBLIC_URL=https://bt.aijaz.cloud"
    echo "BT_SECURE_COOKIES=true"
    echo "BT_APP_SECRET=$(openssl rand -hex 32)"
    echo "BT_ENC_KEY=$(openssl rand -base64 32 | tr '+/' '-_')"
    echo "BT_SETUP_CODE=$(openssl rand -hex 4)-$(openssl rand -hex 4)"
    echo "BT_PUBLIC_IP=31.97.188.108"
    echo "BT_LIVE_TRADING_ENABLED=true"
  } > .env
  echo "Created $APP_DIR/.env with new secrets"
fi
chmod 600 .env

docker compose build --pull web
docker compose up -d --remove-orphans

echo "Waiting for bt to be healthy..."
for i in $(seq 1 60); do
  s=$(docker inspect -f '{{.State.Health.Status}}' btapp-web-1 2>/dev/null || echo starting)
  if [ "$s" = healthy ]; then
    echo "bt is healthy"
    docker image prune -f >/dev/null || true
    exit 0
  fi
  sleep 3
done
echo "bt did not become healthy" >&2
docker compose ps >&2
docker compose logs --tail 80 web worker >&2
exit 1
