#!/usr/bin/env bash
# Adds bt.aijaz.cloud to the existing caddy-proxy without restarting Caddy (graceful reload), and saves
# the same change in /docker/caddy-proxy/docker-compose.yml when that file has the expected shape.
# Idempotent. Other sites (igauto, ig, ...) are not touched.
set -euo pipefail
DOMAIN=bt.aijaz.cloud
UPSTREAM=btapp-web-1:8000
CADDY=caddy-proxy-caddy-1
COMPOSE=/docker/caddy-proxy/docker-compose.yml

docker inspect "$CADDY" >/dev/null

if ! docker inspect -f '{{json .NetworkSettings.Networks}}' "$CADDY" | grep -q '"bt_edge"'; then
  docker network connect bt_edge "$CADDY"
  echo "Connected $CADDY to bt_edge"
fi

if [ -f "$COMPOSE" ] && ! grep -q "$DOMAIN" "$COMPOSE"; then
  cp -a "$COMPOSE" "$COMPOSE.bak-$(date +%Y%m%d%H%M%S)"
  python3 - "$COMPOSE" "$DOMAIN" "$UPSTREAM" <<'PY' || echo "WARNING: did not save bt in the caddy compose file (the live config is still updated)"
import sys
path, domain, upstream = sys.argv[1:4]
s = open(path).read()
block = (f"        {domain} {{\n        encode zstd gzip\n        request_body {{\n        max_size 210MB\n        }}\n"
         f"        reverse_proxy {upstream}\n        }}\n")
a1 = "        CADDY_EOF\n"
a2 = "      - igauto_net\n"
a3 = "  igauto_net:\n    name: igauto_edge\n    external: true\n"
for a in (a1, a2, a3):
    if s.count(a) != 1:
        sys.exit("caddy-proxy compose file is not in the expected shape")
s = s.replace(a1, "\n" + block + a1)
s = s.replace(a2, a2 + "      - bt_net\n")
s = s.replace(a3, a3 + "  bt_net:\n    name: bt_edge\n    external: true\n")
open(path, "w").write(s)
print("Saved bt in the caddy compose file")
PY
fi

if ! docker exec "$CADDY" grep -q "$DOMAIN" /etc/caddy/Caddyfile; then
  docker exec "$CADDY" cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.bak-bt
  docker exec "$CADDY" sh -c "cp /etc/caddy/Caddyfile /etc/caddy/Caddyfile.new && printf '\n%s {\nencode zstd gzip\nrequest_body {\nmax_size 210MB\n}\nreverse_proxy %s\n}\n' '$DOMAIN' '$UPSTREAM' >> /etc/caddy/Caddyfile.new"
  docker exec "$CADDY" caddy validate --config /etc/caddy/Caddyfile.new --adapter caddyfile
  docker exec "$CADDY" mv /etc/caddy/Caddyfile.new /etc/caddy/Caddyfile
  docker exec "$CADDY" caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
  echo "Caddy reloaded with $DOMAIN"
else
  echo "Caddy already serves $DOMAIN"
fi
