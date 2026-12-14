# ELETTRA release deployment

Install the host tools from the backend release asset `elettra-deploy.tar.gz` in a
directory owned by the deployment user. The same files are under `deploy/` in
the tagged backend source. A frontend-only host needs Python 3, Docker Compose
v2 and access to its existing Docker project. The release command takes the
actual project name, service names and Compose files used by that installation.
Keep its existing ports, networks, volumes, database, storage, migrations and
other service settings. Run the command from the site's usual deploy directory.

## Private configuration

Create `~/.config/elettra/<environment>/` under the account running Compose.
Use `0700` on the directory and `0600` on the files. Use `development`,
`staging` or `production`. The command accepts `local` as an alias and looks in
`development/`. Supply literal Compose dotenv assignments. Single-quote
passwords and JSON keyrings to preserve dollar signs and double quotes.

| File | Recipients | Required settings |
| --- | --- | --- |
| `frontend.env` | Frontend | `API_BACKEND_URL` reachable from Nginx, `CARTO_API_KEY`, `TURNSTILE_MODE`, `TURNSTILE_SITE_KEY`. Optional `PERSONAL_WORKSPACES_ENABLED`. |
| `backend.env` | API | `TURNSTILE_MODE`, `TURNSTILE_SECRET_KEY`. Set `TURNSTILE_ALLOWED_HOSTNAMES` for staging and production. Use the public **frontend** hostname, without scheme, port or path. |
| `recovery.env` | API and recovery worker | `PASSWORD_RECOVERY_ENABLED=true`, `PASSWORD_RECOVERY_MODE`, `PASSWORD_RECOVERY_PUBLIC_BASE_URL` ending in `/elettra/`, `PASSWORD_RECOVERY_ENCRYPTION_KEYS`, `PASSWORD_RECOVERY_ACTIVE_ENCRYPTION_KEY`, `PASSWORD_RECOVERY_BINDING_KEYS`, `PASSWORD_RECOVERY_ACTIVE_BINDING_KEY`. |
| `smtp.env` | Recovery worker | `RECOVERY_MAIL_TRANSPORT`, `RECOVERY_SMTP_HOST`, `RECOVERY_SMTP_PORT`, `RECOVERY_SMTP_TLS`, `RECOVERY_SMTP_SENDER`. Staging and production also require `RECOVERY_SMTP_USERNAME` and `RECOVERY_SMTP_PASSWORD`. |

In development, configure the Mailpit service with transport `mailpit`, TLS
`none`, and its private listener. Use its local mailbox and Cloudflare test keys.
In staging and production, use transport `smtp` and TLS `starttls`. The two
environments can use identical SMTP settings. Each environment needs its own
widget pair and recovery keys. Use an HTTPS frontend URL by default.
For an internal HTTP staging site, set `ELETTRA_STAGING_HTTP_BASE_URL` in
`~/.config/elettra/staging/recovery.env` to the exact frontend URL including
the port and trailing `/elettra/`. Set `PASSWORD_RECOVERY_PUBLIC_BASE_URL`
and `EMAIL_VERIFICATION_PUBLIC_BASE_URL` to that same URL in their service
configurations. Supply the exception to the verification worker as well.
The API and mail workers require `ELETTRA_DEPLOYMENT_ENV=staging` to use it.
Use dedicated test credentials because HTTP carries passwords and tokens in cleartext.
When HTTPS becomes available, update both URLs and remove the exception from
the API and workers before recreating them. Production rejects the exception.
Keyring formats and required
database privileges are documented in `docs/password-recovery-mail.md` in the
backend source.

Supply the restricted `PASSWORD_RECOVERY_WORKER_DATABASE_URL` through the
worker's existing private service configuration. A new recovery worker needs a
service on the appropriate database/mail network in the owning Compose project.
For instance the site Compose file can declare:

```yaml
services:
  recovery-worker:
    image: ${ELETTRA_BACKEND_IMAGE:?Select the backend image}
    restart: unless-stopped
    environment:
      PASSWORD_RECOVERY_WORKER_DATABASE_URL: ${PASSWORD_RECOVERY_WORKER_DATABASE_URL:?Set the restricted worker login}
```

The deploy command assigns the candidate image, worker command and headless
healthcheck. It uses Compose to parse the private files and supplies the
resulting settings to the relevant services in memory. Existing site Compose
interpolation inputs (database, object storage and other prerequisites) still
come from the site's deployment environment. The application gets the target
environment from the deploy command.

## Candidate check and activation

Use the full image references from the release notes (repository and digest).
For a shared staging host run from the owning project, for example:

```sh
python3 deploy/release.py check staging \
  -p "$PROJECT" -f "$SITE_COMPOSE" \
  --frontend "$WEB_SERVICE" --frontend-image "$ELETTRA_FRONTEND_IMAGE" \
  --api "$API_SERVICE" --worker "$WORKER_SERVICE" --backend-image "$ELETTRA_BACKEND_IMAGE"
```

Repeat `-f` in the original merge order where the site uses multiple Compose
files. Run the same command with `apply` to repeat the checks and activate the
selected services. Use this entry point for each release and configuration
change. It pulls the specified digests in staging and production. In
development, build or load the candidate images locally first.

For split hosts, place only `frontend.env` on the frontend host and the other
three files on the backend host. Prepare one site command per host that accepts
`check` or `apply` as its first argument and runs the above command with the
host's own project, files, pinned digest and service selectors. On the frontend
host supply only `--frontend` and `--frontend-image`. On the backend host
supply `--api`, `--worker` and `--backend-image`. These host commands can run
through SSH using the deployment user's existing access.

Run `sh deploy/release-pair.sh ./on-frontend-host ./on-backend-host` from the
deployment controller. It checks both hosts before activating the backend and
then the frontend. Keep the selected digests and the private configuration fixed
during this sequence. A configuration failure during the initial checks leaves
the previous containers serving traffic. Activation waits for the services to
start and for configured healthchecks. Runtime failures after activation starts
require the site's normal rollback procedure. The candidate check validates
configuration offline; the staging acceptance test sends a recovery email and
follows its link to complete the password change.

## Dedicated regression tests

From the backend source checkout, run the host-side tests with
`python3 -m unittest discover -s deploy`. With both candidate images loaded,
exercise the packaged entry points and the failed-update path with:

```sh
ELETTRA_TEST_FRONTEND_IMAGE="$ELETTRA_FRONTEND_IMAGE" \
ELETTRA_TEST_BACKEND_IMAGE="$ELETTRA_BACKEND_IMAGE" python3 deploy/image_tests.py -v
```

The image tests use synthetic settings, disposable containers and isolated
network namespaces. They check that the previous frontend still answers HTTP
after a rejected update. They require a Linux Docker host and use at most six
CPUs from the test process's affinity mask for the containers.
