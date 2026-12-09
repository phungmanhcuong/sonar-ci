# Operating the server

SonarQube and its PostgreSQL database run in Docker Compose on one Linux host. The host's Caddy web server
publishes SonarQube over HTTPS. The paths below are paths on that host.

| What | Where |
|---|---|
| Compose file | `/opt/sonarqube/compose.yaml` (a copy of `server/compose.yaml`), started by the systemd unit `sonarqube.service` |
| Secrets | `/mnt/data/sonarqube/secrets/` (readable by the owner only): `db.env`, `sonar.env`, `admin.pw` |
| Backups | `/mnt/data/sonarqube/backups/`: a database dump every night at 19:30 UTC (`sonarqube-backup.timer`), kept for 7 days |
| HTTPS | `/etc/caddy/sites/sonar.caddy`, loaded by the line `import /etc/caddy/sites/*.caddy` in the host's Caddyfile |
| Local API | `http://127.0.0.1:9000`, reachable only on the host. To open the UI from a laptop: `ssh -L 9000:127.0.0.1:9000 host` |

## Install or upgrade

The host needs Docker with Compose, systemd, a running Caddy (`/usr/local/bin/caddy`), `sudo`, `curl`, `openssl`,
`python3`, and a DNS name that points at it. The same two
commands install the server and upgrade it:

```bash
rsync -a --delete server/ host:sonar-ci-server/
ssh host 'SONAR_DOMAIN=sonar.example.com bash ~/sonar-ci-server/setup.sh'
```

| Variable | Meaning |
|---|---|
| `SONAR_DOMAIN` | The DNS name of the server. Required |
| `CADDYFILE` | The host's main Caddyfile. Default `/etc/caddy/research-desk.Caddyfile` |
| `CADDY_UNIT` | The systemd unit of Caddy, reloaded at the end. Default `research-caddy` |

On a new host `setup.sh` creates the database password, replaces the default `admin` password with a random one
(saved in `admin.pw`), makes the server private, creates the two quality gates and adds the HTTPS site.

To upgrade, change the image tag and digest in `server/compose.yaml`, then run the two commands again.
SonarQube Community Build has a new release every month and only the latest one is supported. Read the release
notes first: some releases must be installed on the way to a later one. When the compose file changed,
`setup.sh`:

1. dumps the database to `backups/sonar-before-upgrade-*.sql.gz` (an upgrade changes the database and cannot be
   undone);
2. recreates the containers;
3. starts the database migration on the local API. From the internet, `/setup` and `/api/system/migrate_db`
   answer 403;
4. waits until the server reports `UP`.

## Restore

```bash
sudo systemctl stop sonarqube
sudo docker compose -f /opt/sonarqube/compose.yaml up -d db
gunzip -c /mnt/data/sonarqube/backups/sonar-<date>.sql.gz \
  | sudo docker compose -f /opt/sonarqube/compose.yaml exec -T db psql -U sonar -d sonar
sudo docker run --rm -v sonarqube_data:/d alpine sh -c 'rm -rf /d/es*'   # the search index is rebuilt from the database
sudo systemctl start sonarqube
```

Restore into an empty database (`dropdb` and `createdb` first), not over a live one.

## Tokens

- Each repository has two project analysis tokens: `gh-<repo>` in its secret `SONAR_TOKEN` and `gh-pr-<repo>` in
  its secret `SONAR_PR_TOKEN`. To replace them for one repository or for all:
  `SONAR_ADMIN_TOKEN=... python3 tools/onboard.py REGISTRY.json --rotate [--only repo]`.
  The old tokens are revoked and the new ones are written to the secrets.
- The onboarding tool uses a user token of an administrator. Keep it out of GitHub. Revoke it in SonarQube under
  *My Account > Security* when it is no longer needed.
- Someone who gets a project token can send analyses to that one project, and so overwrite its results. They
  cannot read code or results. Rotate the token.

## Take it off the internet

Remove `/etc/caddy/sites/sonar.caddy` and reload Caddy. SonarQube stays reachable on the host at
`127.0.0.1:9000`. To stop it entirely: `sudo systemctl stop sonarqube`.

## The mandatory check: what to know

- Every change to a protected default branch goes through a pull request whose check `sonar / sonar` passed.
  Nobody can bypass it: not the owner, and not scripts that used to push to the default branch. To lift it for
  one repository, open the repository's Settings > Rules > Rulesets > "Sonar check required (sonar-ci)" and
  disable or delete it.
- When the server is down, the check cannot run and no pull request can be merged. Keep the server up, or disable
  the rulesets during the outage.
- When an issue is not a real problem, mark it *False positive* or *Accept* in the project
  `phungmanhcuong_<repo>`, with a comment. The `_pr` project only compares a pull request with its base, so an
  issue that already exists never fails a pull request.

How to connect a repository: [onboarding](onboarding.md). Overview: [README](../README.md).
