#!/bin/bash
# Install, upgrade and configure the shared SonarQube on a Docker host that already runs Caddy. Re-runnable.
#   scp -r server desk:~/sonar-ci-server && ssh desk 'SONAR_DOMAIN=sonar.example.com bash ~/sonar-ci-server/setup.sh'
# Leaves:
#   /mnt/data/sonarqube/secrets/{db.env,sonar.env}   database credentials (mode 600)
#   /mnt/data/sonarqube/secrets/admin.pw             admin password (random, mode 600)
#   /etc/caddy/sites/sonar.caddy                     the HTTPS site, imported by the main Caddyfile
set -euo pipefail
umask 077   # secrets and database dumps are readable by the owner only
: "${SONAR_DOMAIN:?set SONAR_DOMAIN, e.g. sonar.example.com}"
HERE=$(cd "$(dirname "$0")" && pwd)
ROOT=/mnt/data/sonarqube
SECRETS=$ROOT/secrets
CADDYFILE=${CADDYFILE:-/etc/caddy/research-desk.Caddyfile}
CADDY_UNIT=${CADDY_UNIT:-research-caddy}
GATE="Shared Gate"
API=http://127.0.0.1:9000/api
COMPOSE="sudo docker compose -f /opt/sonarqube/compose.yaml"

status() { curl -s "$API/system/status" | sed -n 's/.*"status":"\([A-Z_]*\)".*/\1/p' || true; }
wait_for() {  # wait_for STATUS... : until SonarQube reports one of them (20 min at most)
  local s=""
  for _ in $(seq 1 240); do
    s=$(status)
    for want in "$@"; do [ "$s" = "$want" ] && { echo "sonarqube: $s"; return 0; }; done
    sleep 5
  done
  echo "sonarqube: still '$s'" >&2; return 1
}

# 1. Kernel limit Elasticsearch (inside SonarQube) needs.
echo 'vm.max_map_count=524288' | sudo tee /etc/sysctl.d/99-sonarqube.conf >/dev/null
sudo sysctl -q -p /etc/sysctl.d/99-sonarqube.conf

# 2. Database secrets: generated once.
sudo install -d -m 700 -o "$USER" "$ROOT" "$SECRETS" "$ROOT/backups"
if [ ! -f "$SECRETS/db.env" ]; then
  pw=$(openssl rand -hex 24)
  printf 'POSTGRES_USER=sonar\nPOSTGRES_PASSWORD=%s\nPOSTGRES_DB=sonar\n' "$pw" > "$SECRETS/db.env"
  printf 'SONAR_JDBC_URL=jdbc:postgresql://db:5432/sonar\nSONAR_JDBC_USERNAME=sonar\nSONAR_JDBC_PASSWORD=%s\n' "$pw" > "$SECRETS/sonar.env"
fi
if [ ! -f "$SECRETS/sonar.env" ]; then   # rebuilt from db.env (same password)
  pw=$(sed -n 's/^POSTGRES_PASSWORD=//p' "$SECRETS/db.env")
  (umask 077; printf 'SONAR_JDBC_URL=jdbc:postgresql://db:5432/sonar\nSONAR_JDBC_USERNAME=sonar\nSONAR_JDBC_PASSWORD=%s\n' "$pw" > "$SECRETS/sonar.env")
fi
# A fixed key for session cookies: without it every restart signs everyone out.
if ! grep -q '^SONAR_AUTH_JWTBASE64HS256SECRET=' "$SECRETS/sonar.env"; then
  (umask 077; printf 'SONAR_AUTH_JWTBASE64HS256SECRET=%s\n' "$(openssl rand -base64 32)" >> "$SECRETS/sonar.env")
fi

# 3. A database backup before the image changes (an upgrade migrates the schema and cannot be rolled back).
if [ -f /opt/sonarqube/compose.yaml ] && ! sudo cmp -s "$HERE/compose.yaml" /opt/sonarqube/compose.yaml \
   && $COMPOSE ps --status running --services 2>/dev/null | grep -qx db; then
  out=$ROOT/backups/sonar-before-upgrade-$(date -u +%Y%m%dT%H%M%SZ).sql.gz
  $COMPOSE exec -T db pg_dump -U sonar sonar | gzip > "$out"
  echo "backup: $out ($(du -h "$out" | cut -f1))"
fi

# 4. Start (or upgrade) and keep it started across reboots.
sudo install -D -m 644 "$HERE/compose.yaml" /opt/sonarqube/compose.yaml
sudo install -m 644 "$HERE/sonarqube.service" /etc/systemd/system/sonarqube.service
sudo install -m 755 "$HERE/backup.sh" /opt/sonarqube/backup.sh
sudo install -m 644 "$HERE/sonarqube-backup.service" "$HERE/sonarqube-backup.timer" /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl enable -q sonarqube.service sonarqube-backup.timer
sudo systemctl start sonarqube-backup.timer
$COMPOSE up -d --remove-orphans
wait_for UP DB_MIGRATION_NEEDED
if [ "$(status)" = DB_MIGRATION_NEEDED ]; then
  curl -fsS -X POST "$API/system/migrate_db"; echo
  wait_for UP
fi

# 5. Replace the default admin password whenever admin:admin works (a new or reset database), even when an old
#    admin.pw exists. Credentials go to curl in a config file, never on its command line (ps would show them).
auth() { printf 'user = "admin:%s"\n' "$1" > "$SECRETS/curl.cfg"; }
if curl -s -u admin:admin "$API/authentication/validate" | grep -q '"valid":true'; then
  new=$(openssl rand -base64 24 | tr -d '/+=')Aa1!
  auth admin
  printf '%s' "$new" | curl -fsS -K "$SECRETS/curl.cfg" -X POST "$API/users/change_password" \
    --data-urlencode login=admin --data-urlencode previousPassword=admin --data-urlencode password@-
  printf '%s\n' "$new" > "$SECRETS/admin.pw"
  echo "admin password changed"
fi
auth "$(cat "$SECRETS/admin.pw")"
trap 'rm -f "$SECRETS/curl.cfg"' EXIT
api() { curl -fsS -K "$SECRETS/curl.cfg" "$@"; }
set_global() { api -X POST "$API/settings/set" --data-urlencode "key=$1" --data-urlencode "value=$2"; }

# 6. Server settings for an instance on the internet.
set_global sonar.forceAuthentication true            # nothing is readable without a login or token
set_global projects.default.visibility private       # new projects are private
set_global sonar.core.serverBaseURL "https://$SONAR_DOMAIN"
set_global sonar.qualitygate.ignoreSmallChanges false  # small merges must meet the coverage condition too
api -X POST "$API/projects/update_default_visibility" --data-urlencode projectVisibility=private

# 7. One shared quality gate, a copy of "Sonar way", as the default for every project.
if ! api "$API/qualitygates/list" | grep -q "\"name\":\"$GATE\""; then
  api -X POST "$API/qualitygates/copy" --data-urlencode "sourceName=Sonar way" --data-urlencode "name=$GATE" >/dev/null
fi
api -X POST "$API/qualitygates/set_as_default" --data-urlencode "name=$GATE"
echo "default gate: $GATE"
# A second gate for repositories whose analysis runs no tests (no coverage report): the same conditions without
# coverage on new code, which would otherwise read 0 % and fail every change. onboard.py picks it for them.
NOTESTS="Shared Gate (no tests)"
# A copy is independent of its source, so on every run its conditions are made equal to $GATE's minus coverage.
ADMIN_PW_FILE="$SECRETS/admin.pw" python3 - "$GATE" "$NOTESTS" <<'PY'
import base64, json, os, sys, urllib.parse, urllib.request
api = "http://127.0.0.1:9000/api/qualitygates/"
auth = "Basic " + base64.b64encode(b"admin:" + open(os.environ["ADMIN_PW_FILE"]).read().strip().encode()).decode()
def call(path, post=False, **q):
    data = urllib.parse.urlencode(q).encode()
    req = urllib.request.Request(api + path + ("" if post else "?" + data.decode()), data=data if post else None,
                                 headers={"Authorization": auth})
    body = urllib.request.urlopen(req, timeout=30).read()
    return json.loads(body) if body else {}
source, target = sys.argv[1], sys.argv[2]
if not any(g["name"] == target for g in call("list")["qualitygates"]):
    call("copy", post=True, sourceName=source, name=target)
want = {c["metric"]: c for c in call("show", name=source).get("conditions", []) if c["metric"] != "new_coverage"}
have = {c["metric"]: c for c in call("show", name=target).get("conditions", [])}
for metric, c in have.items():
    if metric not in want:
        call("delete_condition", post=True, id=c["id"])
    elif (c["op"], c["error"]) != (want[metric]["op"], want[metric]["error"]):
        call("update_condition", post=True, id=c["id"], metric=metric, op=want[metric]["op"], error=want[metric]["error"])
for metric, c in want.items():
    if metric not in have:
        call("create_condition", post=True, gateName=target, metric=metric, op=c["op"], error=c["error"])
print("conditions of", target + ":", sorted(c["metric"] for c in call("show", name=target).get("conditions", [])))
PY
echo "gate for repositories without tests: $NOTESTS"

# 8. HTTPS through the host's Caddy: the site file, and the import line in the main Caddyfile.
sudo install -d -m 755 /etc/caddy/sites
sed "s/__SONAR_DOMAIN__/$SONAR_DOMAIN/" "$HERE/sonar.caddy" | sudo tee /etc/caddy/sites/sonar.caddy >/dev/null
sudo chmod 644 /etc/caddy/sites/sonar.caddy
if ! sudo grep -q '^import /etc/caddy/sites/\*.caddy' "$CADDYFILE"; then
  printf '\n# Other sites on this host (sonar-ci and others): one file each.\nimport /etc/caddy/sites/*.caddy\n' \
    | sudo tee -a "$CADDYFILE" >/dev/null
fi
/usr/local/bin/caddy validate --config "$CADDYFILE" --adapter caddyfile 2>&1 | tail -1
sudo systemctl reload "$CADDY_UNIT"
for _ in $(seq 1 30); do
  code=$(curl -s -o /dev/null -w '%{http_code}' "https://$SONAR_DOMAIN/api/system/status" || true)
  [ "$code" = 200 ] && break; sleep 4
done
echo "https://$SONAR_DOMAIN/api/system/status -> $code"
$COMPOSE ps --format '{{.Name}} {{.Image}} {{.Status}}'
