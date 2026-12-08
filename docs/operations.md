# Operating the server

The server runs on one Docker host that already runs Caddy for another site. Paths below are the host's.

| What | Where |
|---|---|
| Compose file | `/opt/sonarqube/compose.yaml` (from `server/compose.yaml`), unit `sonarqube.service` |
| Secrets | `/mnt/data/sonarqube/secrets/` (mode 700): `db.env`, `sonar.env`, `admin.pw` |
| Backups | `/mnt/data/sonarqube/backups/`, nightly `pg_dump` at 19:30 UTC (`sonarqube-backup.timer`), 7 days kept |
| HTTPS | `/etc/caddy/sites/sonar.caddy`, loaded by `import /etc/caddy/sites/*.caddy` in the host's Caddyfile |
| Local API | `http://127.0.0.1:9000` (only on the host; the UI from a laptop: `ssh -L 9000:127.0.0.1:9000 host`) |

## Install or upgrade

Community Build ships a release every month and supports only the latest one. To upgrade, change the image tag and
digest in `server/compose.yaml`, then:

```bash
rsync -a --delete server/ host:sonar-ci-server/
ssh host 'SONAR_DOMAIN=sonar.example.com bash ~/sonar-ci-server/setup.sh'
```

`setup.sh` dumps the database first when the compose file changed (`backups/sonar-before-upgrade-*.sql.gz`),
recreates the containers, starts the database migration on the local API (the public `/setup` and
`/api/system/migrate_db` answer 403), and waits until the server is `UP`. Read the release notes first: some
releases must be passed through on the way to a later one.

## Restore

```bash
sudo systemctl stop sonarqube
sudo docker compose -f /opt/sonarqube/compose.yaml up -d db
gunzip -c /mnt/data/sonarqube/backups/sonar-<date>.sql.gz \
  | sudo docker compose -f /opt/sonarqube/compose.yaml exec -T db psql -U sonar -d sonar
sudo docker run --rm -v sonarqube_data:/d alpine sh -c 'rm -rf /d/es*'   # the search index is rebuilt from the database
sudo systemctl start sonarqube
```

Restore into an empty database (`dropdb`/`createdb` first), not over a live one.

## Tokens

- Each repository: a project analysis token `gh-<repo>` in its secret `SONAR_TOKEN`. Rotate one or all:
  `SONAR_ADMIN_TOKEN=... python3 tools/onboard.py REGISTRY.json --rotate [--only repo]`
  (the old token is revoked, the new one written to the secret).
- The onboarding script uses an administrator's user token. Keep it out of GitHub; revoke it in
  *My Account > Security* when it is no longer needed.
- A leaked project token lets the holder send analyses to that one project (it can overwrite its results);
  it cannot read code or results. Rotate it.

## Take it off the internet

Remove `/etc/caddy/sites/sonar.caddy` and reload Caddy. SonarQube stays reachable on the host's 127.0.0.1:9000.
Stop it entirely with `sudo systemctl stop sonarqube`.

## Mandatory check: what to know

- Every change to a protected default branch goes through a pull request whose check `sonar / sonar` passed;
  nobody can bypass it, including the owner and scripts that used to push to main. To lift it for one repository:
  repository Settings > Rules > Rulesets > "Sonar check required (sonar-ci)" > disable (or delete).
- When the server is down, no pull request can be merged (the check cannot run). Keep the server up; or disable the
  rulesets for the outage.
- An issue that is not a problem: mark it *False positive* or *Accept* in the project `<key>` with a comment. The
  `_pr` project only compares a pull request with its base, so an existing issue never fails a pull request.
