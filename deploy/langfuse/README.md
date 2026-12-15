# One shared Langfuse server for the class (Module 7, demo 6)

Langfuse is optional. Without keys, `m7_ops/demo6_langfuse.py` runs in **local mode** (same SDK calls, observations
printed on the laptop, nothing sent). Use a Langfuse server only if you want the web UI.

**Recommendation: one shared server for the whole class**, run by the trainer or by Crisil IT. Participants do
not run Langfuse on their laptops: the official self-hosted setup is 7 containers (web, worker, AI gateway,
ClickHouse, MinIO, Redis, Postgres) and Langfuse asks for a host with **at least 4 cores, 16 GiB RAM and 100 GiB
disk**. That is too heavy for a laptop that also runs VS Code and the course.

**Not tested.** There was no Docker on the machine used to prepare the course, so none of the commands below were
run. They follow the official Langfuse documentation and the official compose file as of 14 December 2026.
Try them on the server at least a day before Day 4 (22 December).

We do not copy Langfuse's compose file into this repository. Use the official file at a fixed release tag, so you
get exactly what Langfuse tested and can upgrade on purpose.

| | |
| --- | --- |
| Official guide | https://langfuse.com/self-hosting/deployment/docker-compose |
| Official compose file | https://github.com/langfuse/langfuse/blob/v4.97.0/docker-compose.yml |
| Release pinned here | `v4.97.0` (git tag) and image tag `4.97.0`. Checked on 14 Dec 2026: the newest git tag was v4.98.0, but its images were not yet on Docker Hub, so pin v4.97.0 (its compose file is identical) or a newer tag whose images exist |
| Host | Linux VM or server with Docker Engine and the Compose plugin; 4 cores, 16 GiB RAM, 100 GiB disk (Langfuse's minimum; e.g. Azure `Standard_D4s_v5`) |
| Ports | 3000 (web UI and API: participants need this one). 9090 (MinIO, only for media uploads; Langfuse says to allow it too). Everything else is bound to 127.0.0.1 by the official file |
| Images pulled | `docker.langfuse.com/langfuse/*` (redirects to Docker Hub), `docker.io/clickhouse/clickhouse-server`, `docker.io/redis`, `docker.io/postgres`, `cgr.dev/chainguard/minio` (Chainguard registry) |
| Data | Fictional course data only. Masking of PAN, Aadhaar, phone and e-mail runs in the demo before anything is sent |

**Where: Microsoft Azure, in Crisil's subscription** (section 0). Open-source Langfuse self-hosted on Azure keeps
traces inside Crisil's cloud. The NIIT lab subscription cannot host it: it allows only the two models, Storage,
Key Vault and App Service F1/B1, and Langfuse needs a database, a cache and an analytics store as well.

## 0. On Microsoft Azure: one VM for the class (Crisil IT, by Monday 21 December)

`deploy/langfuse/azure/` has everything; **not tested** (no Crisil subscription was available, and the NIIT lab
does not allow VMs): run it once at least a day before Day 4.

| File | What it does |
| --- | --- |
| `create_langfuse_vm.sh` | Azure CLI: resource group, Ubuntu 24.04 VM `Standard_D4s_v5` (4 vCPU, 16 GiB: Langfuse's minimum), 128 GB disk, a DNS name `<label>.<region>.cloudapp.azure.com`, network rules (SSH only from the admin's IP; 80 and 443 for the web UI), daily auto-shutdown |
| `cloud-init.yaml` | installs Docker Engine and the Compose plugin when the VM is created |
| `docker-compose.override.yml`, `Caddyfile` | add Caddy in front of Langfuse: HTTPS with an automatic Let's Encrypt certificate for the VM's DNS name. Port 3000 stays closed to the outside |

```bash
# on a machine with the Azure CLI, signed in to Crisil's subscription (az login)
DNS_LABEL=crisil-langfuse-<unique> ADMIN_CIDR=<your-public-ip>/32 bash deploy/langfuse/azure/create_langfuse_vm.sh
```
Optional settings at the top of the script: region (default Central India), size, `CLIENT_CIDR` (narrow the web
UI to Crisil's egress range if Crisil IT gives it), auto-shutdown time. Then on the VM: sections 1 to 3 below, with
three changes: copy `docker-compose.override.yml` and `Caddyfile` into `langfuse-server/`; in `.env` set
`NEXTAUTH_URL=https://<fqdn>` and add `LANGFUSE_HOST=<fqdn>`; participants use `LANGFUSE_BASE_URL=https://<fqdn>`.

Cost: a `D4s_v5` Linux VM is roughly USD 0.2 an hour plus the disk (check the Azure pricing calculator for your
region). With the auto-shutdown and two class days plus a test day, well under USD 20. After the course:
`az group delete -n rg-langfuse-training --yes` removes everything.

Security for a one-week class with fictional data: HTTPS, sign-up closed after the accounts are made (add
`AUTH_DISABLE_SIGNUP=true` to `.env` and restart), every default secret replaced (section 2), SSH from one IP.
Anything beyond that is the production setup below.

## 1. Get the official files at a fixed version

```bash
git clone --depth 1 --branch v4.97.0 https://github.com/langfuse/langfuse.git langfuse-server
cd langfuse-server
```

## 2. Create `.env` next to `docker-compose.yml` with your own secrets

Every secret in the official file has a weak default and is marked `# CHANGEME`. All of them read `${VAR}` from
this `.env`, so you change them here without editing the compose file. This script writes random values
(it needs `openssl`) and leaves four `<...>` placeholders for you to fill in afterwards: `<server-host>` (the
address participants will open) and the first user's e-mail, name and password.

```bash
if [ -f .env ]; then echo ".env exists, not overwriting"; else
PG=$(openssl rand -hex 16); MINIO=$(openssl rand -hex 16)
cat > .env <<EOF
LANGFUSE_IMAGE_TAG=4.97.0
NEXTAUTH_URL=http://<server-host>:3000
TELEMETRY_ENABLED=false
POSTGRES_PASSWORD=$PG
DATABASE_URL=postgresql://postgres:$PG@postgres:5432/postgres
SALT=$(openssl rand -hex 16)
ENCRYPTION_KEY=$(openssl rand -hex 32)
NEXTAUTH_SECRET=$(openssl rand -hex 32)
CLICKHOUSE_PASSWORD=$(openssl rand -hex 16)
REDIS_AUTH=$(openssl rand -hex 16)
MINIO_ROOT_PASSWORD=$MINIO
LANGFUSE_S3_EVENT_UPLOAD_SECRET_ACCESS_KEY=$MINIO
LANGFUSE_S3_MEDIA_UPLOAD_SECRET_ACCESS_KEY=$MINIO
LANGFUSE_S3_BATCH_EXPORT_SECRET_ACCESS_KEY=$MINIO
# Optional "headless initialization": creates the organisation, one project with API keys and the first user
LANGFUSE_INIT_ORG_ID=crisil-training
LANGFUSE_INIT_ORG_NAME=Crisil GenAI training
LANGFUSE_INIT_PROJECT_ID=crisil-genai-labs
LANGFUSE_INIT_PROJECT_NAME=crisil-genai-labs
LANGFUSE_INIT_PROJECT_PUBLIC_KEY=pk-lf-$(openssl rand -hex 16)
LANGFUSE_INIT_PROJECT_SECRET_KEY=sk-lf-$(openssl rand -hex 16)
LANGFUSE_INIT_USER_EMAIL=<trainer-email>
LANGFUSE_INIT_USER_NAME=<trainer-name>
LANGFUSE_INIT_USER_PASSWORD=<a-long-password>
EOF
chmod 600 .env; fi
```
Then open `.env` and replace the `<...>` values (keep no angle brackets).

Notes:
- `NEXTAUTH_URL` must be the address people type in the browser, or sign-in fails.
- No spaces around `=` and no double quotes around values (Langfuse's instructions).
- Keep this `.env` on the server only. Never commit it, never paste it into chat.
- If you start once with the defaults and change passwords later, the old ones stay in the data volumes: run
  `docker compose down -v` (this deletes all Langfuse data) and start again.

## 3. Start, check, stop

```bash
docker compose up -d                                   # first start pulls about 1 GB of images; allow a few minutes
docker compose ps                                      # all services "running" / "healthy"
curl -sf http://localhost:3000/api/public/health       # {"status":"OK","version":"..."}
docker compose logs -f langfuse-web                    # if something is wrong
docker compose down                                    # stop (data kept); add -v to delete all data
```

Open `http://<server-host>:3000` (on Azure with Caddy: `https://<fqdn>`) and sign in with the user from `.env` (or
create one if you skipped headless initialization). Without Caddy, restrict inbound traffic on the host to ports
3000 and 9090 and put HTTPS in front for anything beyond a short class. With Caddy (section 0) only 80 and 443 are
open; media uploads through MinIO (port 9090) are then off, which the course demos do not use.

## 4. What participants put in their `.env`

The public and secret key come from the server `.env` above (or Langfuse UI > project > Settings > API Keys).

```
LANGFUSE_BASE_URL=http://<server-host>:3000
LANGFUSE_PUBLIC_KEY=pk-lf-...
LANGFUSE_SECRET_KEY=sk-lf-...
```

Then `python m7_ops/demo6_langfuse.py` prints a link to each trace. Every trace carries the participant's
`APP_USER` and `APP_TEAM`, so 16 people can share one project and still filter to their own traces.
Want one project per team? Create 4 projects in the UI and hand each team its own keys.

Participants' laptops must reach `<server-host>:3000` (VPN / proxy rules: ask Crisil IT). If a laptop cannot
reach it, empty the two keys in `.env` and the demo runs in local mode.

## Production on Azure (for Crisil's platform team, after the course)

The VM above is a training setup: one machine, no high availability, no backups. For Crisil's own platform, Langfuse
publishes an official Terraform module for Azure: https://github.com/langfuse/langfuse-terraform-azure (guide:
https://langfuse.com/self-hosting/deployment/azure). It builds AKS, Azure Database for PostgreSQL, Azure Cache for
Redis, Azure Blob Storage, an Application Gateway and DNS, and runs ClickHouse inside the cluster. Langfuse lists
Azure Blob Storage as an officially supported store (`LANGFUSE_USE_AZURE_BLOB=true`:
https://langfuse.com/self-hosting/deployment/infrastructure/blobstorage); PostgreSQL and ClickHouse must run in UTC.
Pin a module version and read its README before applying: it is applied in two stages (cluster first). This is a
platform-team decision (Module 8): who owns it, who pays, retention, and Entra ID single sign-on.

## Alternatives if no server is available

| Option | When | Notes |
| --- | --- | --- |
| Local mode (no keys) | always works | No UI; observations printed in the terminal |
| Azure-native: Application Insights + Foundry tracing | no self-hosted server is allowed at all | Not Langfuse: managed by Azure, nothing to host. Demo 7.7 already exports MAF spans to Application Insights (`APPLICATIONINSIGHTS_CONNECTION_STRING`); no Langfuse datasets or experiment UI |
| Langfuse Cloud (`https://cloud.langfuse.com` EU, `https://us.cloud.langfuse.com` US) | Crisil allows a SaaS tool for fictional data | Free tier; each person or team signs up; still fictional data only |
| Trainer's own server, shown on screen | Crisil network cannot reach any server | Trainer runs the demo against it; participants use local mode |
| Laptop self-hosting | only on a machine with 16 GiB RAM to spare | Same commands as above with `NEXTAUTH_URL=http://localhost:3000` |
