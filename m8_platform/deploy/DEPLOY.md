# Deploy the capabilities API (App Service, containers) and run CI (Azure DevOps or GitHub)

The lab allows App Service plans **F1** and **B1** in East US, East US 2, Central US, Canada Central and Canada East.
Use **B1** (F1 has a 60 CPU-minute daily limit and sleeps). Allow about 15 minutes.

**You do not need Docker for any of this.** Run the API locally with uvicorn (Option 0), deploy the code to App
Service (Options A and B), and let Azure DevOps build the container image on its hosted agent. Docker on your laptop
is only needed to build or run the image yourself (Option C). Crisil laptops need a Docker access request (and a
Docker Desktop business licence or an approved alternative): see
`00_Start_Here/08_Tools_Deployment_and_Docker.md`, which also lists hosts, images and the CRISIL AI Gateway settings.

| Path | Needs Docker on your laptop? | Section |
| --- | --- | --- |
| Run locally | No | Option 0 |
| App Service from code | No | Options A and B |
| Container image, Compose, Azure Container Apps | Yes (or let the pipeline build the image) | Option C |
| CI: tests, release check, image, quality gate | No (the hosted agent has Docker) | Azure DevOps (primary for Crisil), GitHub (alternative) |

Before any of them, run the release check (no model calls):

```bash
python m8_platform/demo2_release_check.py            # secrets, uv lock, Dockerfile and CI rules: PASS / FAIL
python m8_platform/demo2_release_check.py --docker   # also builds the image and calls /health (needs Docker)
```
The CI part passes if either the Azure DevOps files or the GitHub workflows are complete, and shows which.
App Service installs `requirements.txt` only: that is the core set the API needs. The tool packages taught in
Modules 3-7 are in `requirements-tools.txt` and are not deployed.

---

## Option 0: run it locally, no Docker

```bash
python -m uvicorn m8_platform.service.app:app --port 8000      # http://127.0.0.1:8000/docs
python m8_platform/demo1_use_the_sdk.py                         # in a second terminal
```
This is the same app the container runs (the Dockerfile's last line is this uvicorn command).

## Option A: Azure CLI (fastest, if `az` is installed)

Run these in the VS Code terminal **from the `crisil-genai-labs` folder**. Replace the values in `<...>`.

```bash
az login
az account show --output table                 # check you are in the lab subscription

# 1. Create the web app and deploy the code (creates the B1 plan if needed)
az webapp up --name <unique-app-name> --resource-group <your-resource-group> \
  --location eastus2 --sku B1 --runtime "PYTHON:3.11"

# 2. Tell App Service how to start the API
az webapp config set --name <unique-app-name> --resource-group <your-resource-group> \
  --startup-file "python -m uvicorn m8_platform.service.app:app --host 0.0.0.0 --port 8000"

# 3. Give it the same settings as your .env (never upload the .env file itself)
az webapp config appsettings set --name <unique-app-name> --resource-group <your-resource-group> --settings \
  AZURE_OPENAI_ENDPOINT="<endpoint>" AZURE_OPENAI_API_KEY="<key>" \
  AZURE_OPENAI_MODEL="gpt-5-mini" AZURE_OPENAI_EMBEDDING_DEPLOYMENT="text-embedding-3-small" \
  AZURE_OPENAI_API_VERSION="2024-02-15-preview" SERVICE_API_KEY="<choose-a-long-random-key>" \
  APP_TEAM="team1" APP_USER="app-service" LLM_LOG="off" SCM_DO_BUILD_DURING_DEPLOYMENT="true"

# 4. Restart and test
az webapp restart --name <unique-app-name> --resource-group <your-resource-group>
curl https://<unique-app-name>.azurewebsites.net/health
```

On Windows PowerShell, replace each `\` line ending with a backtick `` ` ``, or put each command on one line.
Using the CRISIL AI Gateway instead of your own Azure OpenAI resource? Put the gateway's URL and key in
`AZURE_OPENAI_ENDPOINT` / `AZURE_OPENAI_API_KEY` and its deployment name in `AZURE_OPENAI_MODEL` (guide 08, section 5).

## Option B: VS Code Azure extension (no CLI)

1. Install the **Azure App Service** extension (it is in `.vscode/extensions.json`). Sign in from the Azure icon on the left.
2. Azure portal first: **Create a resource > Web App**. Resource group: yours. Name: unique. Publish: **Code**.
   Runtime stack: **Python 3.11**. OS: **Linux**. Region: **East US 2** (or another allowed region).
   Pricing plan: create new, **Basic B1**. Review + create.
3. Open the web app > **Settings > Environment variables > App settings**. Add each setting listed in step 3 of Option A. Apply.
4. **Settings > Configuration > General settings > Startup Command**:
   `python -m uvicorn m8_platform.service.app:app --host 0.0.0.0 --port 8000`. Save.
5. In VS Code: right-click the `crisil-genai-labs` folder > **Deploy to Web App...** > pick your app > confirm.
6. Browse to `https://<app-name>.azurewebsites.net/health`, then `/docs`.

## Option C: containers (Docker, Compose, Azure Container Apps)

Needs a container engine on your laptop: Docker Desktop (a paid subscription at Crisil's size) or an approved
alternative such as Rancher Desktop or Docker Engine in WSL2 (guide 08, section 2). Not tested on the machine that
prepared the course (no Docker there). From the `crisil-genai-labs` folder:

```bash
docker build -f m8_platform/deploy/Dockerfile -t crisil-genai-api:1.0.0 .
docker run -p 8000:8000 --env-file .env crisil-genai-api:1.0.0
```
`--env-file` passes your settings at run time; the key is not inside the image. Read the Dockerfile: it installs with uv
from `uv.lock` (`uv sync --locked`: exactly the versions you tested), packages before code (a code change does not
reinstall them), only the folders the API needs (`.dockerignore` keeps `.env`, `.venv`, `runs/` out), a non-root user
and a health check. `AZURE_AUTH_MODE=entra` does not work inside a local container (no `az login` there): use the key
locally and a managed identity in Azure.

**Docker Compose** (`docker-compose.yml`): the API by default; profiles add Jaeger (the OpenTelemetry trace UI) and Neo4j.

```bash
docker compose up --build                                   # API only: http://localhost:8000/docs
docker compose --profile observability up --build           # + Jaeger: http://localhost:16686
docker compose --profile graph up --build                   # + Neo4j: http://localhost:7474 (Module 3 demo 10)
docker compose down
```
For the API container to send its traces to Jaeger, add `API_OTLP_ENDPOINT=http://jaeger:4318` to `.env`.
Langfuse is not in this file (it needs a 16 GB server): one shared server for the class, see `deploy/langfuse/README.md`.

**Azure Container Apps** (only if your subscription allows it: check the lab's list of allowed services first): run the
image the pipeline pushed to Azure Container Registry (Azure DevOps, next section) or to `ghcr.io` (GitHub).

```bash
az containerapp up --name crisil-genai-api --resource-group <your-resource-group> --location eastus2 \
  --image <registry>.azurecr.io/crisil-genai-api:latest --ingress external --target-port 8000 \
  --env-vars AZURE_OPENAI_ENDPOINT="<endpoint>" AZURE_OPENAI_API_KEY="<key>" \
  AZURE_OPENAI_MODEL="gpt-5-mini" AZURE_OPENAI_EMBEDDING_DEPLOYMENT="text-embedding-3-small" \
  SERVICE_API_KEY="<choose-a-long-random-key>" APPLICATIONINSIGHTS_CONNECTION_STRING="<optional>"
```
For a private registry add `--registry-server <registry>.azurecr.io` (Container Apps can then use a managed
identity or admin credentials) or, for ghcr.io, `--registry-server ghcr.io --registry-username <github-user>
--registry-password <token>`. Better on Crisil's tenant: a managed identity with the AcrPull role and Key Vault
references instead of values. The same image also runs on App Service (*Publish: Container*).

## The shared class platform (one service, four teams)

The trainer runs **one** platform API for the whole class; every team calls it with its own key (Modules 1, 2, 4 and
8 use it). It is the same app as above (`m8_platform/service/app.py`), with tenants switched on.

**1. Keys (once, before Day 1).**
```bash
python -m m8_platform.service.tenants init     # writes m8_platform/tenants.json (git- and docker-ignored) and prints the keys
python -m m8_platform.service.tenants show     # tenants, limits, which ones have a key (keys hidden)
```
Give each team **only its own** key (t1..t4). Keep `trainer` (admin: sees every team's usage), `demo-tiny` (Demo 8.3)
and `platform` (the platform's own identity for calling team agents) for yourself. Change limits, budgets and allowed
capabilities in `tenants.json`; restart to apply.

**2a. On a Crisil host or a VM on the training network** (simplest if allowed):
```bash
python -m uvicorn m8_platform.service.app:app --host 0.0.0.0 --port 8000 --workers 1
```
**One worker**: rate limits are kept in memory per process (several workers or instances would each count
separately; in production Azure API Management enforces them).

**2b. On App Service B1** (allowed in the lab subscription): Option A above, then put the keys in Application settings
instead of uploading `tenants.json` (each tenant reads the environment variable named in `key_env`):
```bash
az webapp config appsettings set --name <app> --resource-group <rg> --settings \
  PLATFORM_KEY_T1="<key>" PLATFORM_KEY_T2="<key>" PLATFORM_KEY_T3="<key>" PLATFORM_KEY_T4="<key>" \
  PLATFORM_KEY_TRAINER="<key>" PLATFORM_KEY_DEMO="<key>" PLATFORM_SERVICE_KEY="<key>"
```
Keep the plan at **one instance** (no scale-out, for the same reason as one worker). Traces, usage and the central
audit log are files under `runs/` on the app's persistent `/home` storage.

**3. Team agents and MCP servers.** The platform calls an agent at the `endpoint` in its agent card
(`m1_architecture/registry/agents.yaml`), so that URL must be reachable **from the platform host**:
- simplest: run T3's agent on the platform host: `python m4_agents/demo9_a2a_agents.py --serve` (port 8010);
- or on T3's machine / its own App Service: `--serve --host 0.0.0.0 --public-url http://<t3-host>:8010/`, and the
  same URL in `agents.yaml` (a pull request). For calls through the platform the agent needs only
  `PLATFORM_SERVICE_KEY`; direct A2A calls from other teams also need their keys (in production: Entra ID tokens).
- The agent's model cost is booked to the caller only where the platform can read the agent's traces (same host, or
  a shared Langfuse / Application Insights).
- The MCP server of Demo 4.3 (`--http`) listens on 127.0.0.1:8001 only; to share it, run it on the platform host
  next to the API (other machines would need a host option, not added yet).

**4. Test it from your laptop** (no model calls with `--no-model`):
```bash
export PLATFORM_KEY_T1=<key> PLATFORM_KEY_T2=<key> PLATFORM_KEY_T4=<key> PLATFORM_KEY_TRAINER=<key> PLATFORM_KEY_DEMO=<key>
python m8_platform/demo3_multi_team_platform.py --base-url https://<app>.azurewebsites.net --no-model
```
(PowerShell: `$env:PLATFORM_KEY_T1="<key>"`.) Each team then sets `PLATFORM_URL` and its key in its own scripts.

**5. Fallback** (no shared host approved): each team runs the platform on a laptop or its own lab App Service and
registers its URL in the catalogue; cross-team calls still go over HTTP with team keys.

Not tested: this section was run locally (uvicorn, several tenants, Demo 8.3 end to end) but not yet on App Service
or a Crisil host. Do one dry run on the chosen host before Day 1.

## Azure DevOps (primary for Crisil): tests, image and quality gate

Crisil keeps code in Azure Repos (Crisil creates the training repository). Two pipeline files are at the root of
the repository. **Neither has been run on Azure DevOps yet**: they follow Microsoft's documentation and pass a YAML
schema check. Run them once before the class relies on them.

| Pipeline file | When | What | Secrets |
| --- | --- | --- | --- |
| `azure-pipelines.yml` | every push to `main` (and pull requests, through a branch policy) | install uv, `uv sync --locked`, unit tests, compile every demo, release check, build the image; optional push to Azure Container Registry | none |
| `azure-pipelines-eval.yml` | by hand, or pull requests through a branch policy | build the index, golden-set evaluation (Module 5 demo 1), release gate (demo 4): the run fails if quality dropped | variable group `crisil-genai-eval` |

1. Push the code (from `crisil-genai-labs`; `.env` is git-ignored):
   ```bash
   git init -b main && git add . && git status      # .env, runs/, indexes/, .venv/ must NOT be in the list
   git commit -m "Crisil GenAI capabilities v1.0.0"
   git remote add origin https://dev.azure.com/<org>/<project>/_git/<repo>
   git push -u origin main
   ```
   Git Credential Manager (part of Git for Windows) signs you in with your Microsoft account; or use a personal
   access token with *Code (Read & write)* as the password.
2. **CI**: Pipelines > New pipeline > Azure Repos Git > your repo > *Existing Azure Pipelines YAML file* >
   `/azure-pipelines.yml` > Run.
3. **Quality gate**: Pipelines > Library > + Variable group named `crisil-genai-eval` with `AZURE_OPENAI_ENDPOINT`,
   `AZURE_OPENAI_API_KEY` (click the lock: secret) and `AZURE_OPENAI_MODEL` (e.g. `gpt-5-mini`); better, link the
   group to Key Vault. Then a second pipeline from `/azure-pipelines-eval.yml`; allow it to use the group on the first run.
   Secret variables are not passed to scripts automatically, so the file maps the key into each step under `env:`.
4. **Pull requests**: Azure Repos ignores the `pr:` keyword. Add both pipelines as *Build validation* under
   Repos > Branches > `main` > Branch policies.
5. **Image to Azure Container Registry** (optional): Project settings > Service connections > New > Docker Registry >
   Azure Container Registry. Run `azure-pipelines.yml` with *Push the image* ticked and the connection's name.
6. **Agents**: Microsoft-hosted `ubuntu-latest` agents have Docker but run outside Crisil's network. If the model
   endpoint (or the CRISIL AI Gateway) is private, run the quality gate on a self-hosted agent inside the network.

CI has no saved baseline (`runs/` is not in git), so the gate checks the minimums in `m5_eval/thresholds.json`.

## GitHub (alternative): tests, image and quality gate on every push

The repository also has two GitHub Actions workflows in `.github/workflows/` (not run while preparing the course):

| Workflow | When | What |
| --- | --- | --- |
| `ci.yml` | every push and pull request | `uv sync --locked`, unit tests, compile every demo; build the image; on `main` push it to GitHub's registry as `ghcr.io/<owner>/crisil-genai-api:<commit>` and `:latest` |
| `eval-gate.yml` | pull requests (and by hand) | build the index, run the golden-set evaluation (Module 5 demo 1) and the release gate (demo 4); the PR fails if quality dropped |

```bash
git init && git add . && git status        # .env, runs/, indexes/, .venv/ must NOT be in the list
git commit -m "Crisil GenAI capabilities v1.0.0"
gh repo create <owner>/crisil-genai-labs --private --source . --push     # or create it on github.com and push
```
Then on github.com: Settings > Secrets and variables > Actions > add `AZURE_OPENAI_ENDPOINT` and `AZURE_OPENAI_API_KEY`
as secrets, and optionally the variable `AZURE_OPENAI_MODEL` (default `gpt-5-mini`). They are used only by
`eval-gate.yml`; `ci.yml` needs no secrets. Prefer OIDC (`azure/login` with a federated credential) to a stored key.

## The first start

On first start the API builds the search index (one embedding call per chunk, under a minute).
Watch it in the portal: web app > **Monitoring > Log stream**.

## Test from your machine

```bash
python m8_platform/demo1_use_the_sdk.py --base-url https://<app-name>.azurewebsites.net
```
(Set `SERVICE_API_KEY` in your local `.env` to the same value you gave the app.)

## Where to see it in the portal

| What | Where |
| --- | --- |
| Requests, response time, HTTP 4xx/5xx | Web app > Monitoring > Metrics (`Requests`, `Response Time`, `Http 4xx`) |
| Live logs | Web app > Monitoring > Log stream |
| Model calls made by the app | Foundry / Azure OpenAI resource > Monitoring > Metrics |
| Plan cost | Cost Management > Cost analysis, filter by resource group (appears with up to a day's delay) |

## Better on Crisil's tenant

- Turn on the web app's **managed identity** and give it the role **Cognitive Services OpenAI User** on the
  Foundry resource; set `AZURE_AUTH_MODE=entra` and remove the API key from app settings.
- Or keep the key in **Key Vault** and use a Key Vault reference as the app setting value:
  `@Microsoft.KeyVault(SecretUri=https://<vault>.vault.azure.net/secrets/azure-openai-api-key/)`.
- Put the API behind API Management or Entra ID authentication instead of a shared `x-api-key`.

## Clean up after the course

Delete the web app and its App Service plan (the plan is what costs money):
`az webapp delete --name <app> --resource-group <rg>` and `az appservice plan delete --name <plan> --resource-group <rg>`.
