## Intro

This is a Docker Compose setup for [RivianMate](https://github.com/blike/rivianmate) with a locally configured Cloudflared tunnel. Also includes Watchtower.

The stack is the app (web UI, API and Rivian data collector in one Node container), Postgres 18, and an [Apprise API](https://github.com/caronc/apprise-api) container that relays notifications to ntfy. Nothing is published on the host; cloudflared reaches the app at `rivianmate:4000` over the Docker network.

## Prereqs

* Cloudflare account
* A Rivian account
* Recommended: Cloudflare Zero Trust, to put Cloudflare Access in front of the app (see Notes)

## Instructions

1. Clone the repo
2. Copy .env.example to .env and adjust as necessary (hostnames, `APP_SECRET`, `POSTGRES_PASSWORD`)
3. Copy cloudflared.example.yaml to cloudflared.yaml (no need to adjust yet, we'll get there)
4. Run `docker compose run --rm cloudflared-login` and follow the instructions
5. Run `docker compose run --rm cloudflared-create`. Note the tunnel id displayed in the output and then modify your cloudflared.yaml file appropriately
6. Run `docker compose run --rm cloudflared-route` to create your DNS route to your tunnel
7. Run `docker compose up -d`. Database migrations run on startup
8. Visit https://rivianmate.your.tld/ and follow the setup wizard: set the app password (unless `APP_PASSWORD` is set in `.env`), then sign in to your Rivian account and enter the verification code Rivian sends you

### Notifications via ntfy

RivianMate can't talk to ntfy directly, but it can POST to an Apprise API endpoint. The `apprise` service stores the ntfy URL under the key `rivianmate`, and RivianMate is pointed at that key.

1. On the ntfy server, create a publish-only user and token for the topic (run inside the ntfy container):
   ```sh
   NTFY_PASSWORD=$(openssl rand -hex 32) ntfy user add rivianmate
   ntfy access rivianmate rivian write-only
   ntfy token add --label=rivianmate-apprise rivianmate
   ```
2. Save the ntfy URL in Apprise (the token never goes into git):
   ```sh
   docker compose exec apprise curl -fsS -X POST -d 'urls=ntfys://tk_TOKEN@ntfy.your.tld/rivian' http://localhost:8000/add/rivianmate
   docker compose exec apprise curl -fsS -X POST -d 'title=Test&body=Hello from Apprise' http://localhost:8000/notify/rivianmate
   ```
3. In RivianMate, Settings > Notifications: turn notifications on, add an **Apprise** destination with URL `http://apprise:8000/notify/rivianmate`, choose your events, and send a test.

## Notes

* RivianMate has no OIDC/SSO support, only one shared app password, so Pocket ID can't be wired into the app directly. Upstream says not to expose it straight to the internet. To protect it, add a Cloudflare Access application for `rivianmate.your.tld` in Zero Trust, with Pocket ID as the identity provider (Settings > Authentication > OpenID Connect in Zero Trust).
* `APP_SECRET` encrypts the stored Rivian tokens. Back it up together with the database; if it changes, you have to sign in to Rivian again.
* Your Rivian password is not stored, only the session tokens, which is why collection resumes after restarts without a new sign-in.
* The app image is `mitchvitale/rivianmate:latest` (stable releases; `edge` tracks upstream main) and Watchtower keeps it up to date. Upstream asks for a database backup before each upgrade, and some releases (e.g. v0.8.0) contain one-way migrations, so rolling back means restoring a backup. If you'd rather upgrade by hand, pin a version tag such as `0.12` and take a backup first:
  `docker compose exec -T postgres pg_dump -U rivianmate -Fc rivianmate > rivianmate-$(date +%F).dump`
* Postgres (`18-alpine`) is the same major version upstream uses. Watchtower only moves it within major 18; a major upgrade needs a dump and restore.
* Optional extras, set up in the UI: notifications (Discord or Apprise under Settings > Notifications), and importing TeslaMate history (Settings > General > Accounts). Read-only Grafana dashboards are described in upstream's [docs/GRAFANA.md](https://github.com/blike/rivianmate/blob/main/docs/GRAFANA.md); they would need Grafana to have a route to the `internal` network.
