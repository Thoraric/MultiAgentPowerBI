# Azure Deployment Guide

Complete guide to deploying AutomatedAgent / CoAssist to Azure.

> **Heads up:** the current production runtime is **Azure Container Apps**, not Azure App Service. The [Current production deploy](#current-production-deploy-container-apps) section below is what you actually use day-to-day. The older App Service sections below it are preserved as a historical alternative for teams that prefer App Service over Container Apps.

---

## Current production deploy (Container Apps)

**Target resources** (as of 2026-04-15):

| Resource | Name |
|---|---|
| Subscription | *(your prod subscription)* |
| Resource group | `rg-coassist-prod` |
| Container registry | `acrwzzflrodcgdko` |
| Container app | `coassist-work-api` |
| Image repository | `acrwzzflrodcgdko.azurecr.io/coassist-work-api` |
| Current tag | `v12` (increment on each deploy) |
| Teams entry route | `POST /api/teams/foundry/messages` |

### Prereqs

- Azure CLI logged in: `az login`
- You have `Contributor` (or narrower) on `rg-coassist-prod`
- You are on a branch whose code you're happy to ship — there is no staging slot in front of this revision

### Build → deploy → verify

This is the exact recipe we used for `v12`. Each step is independent; if one fails you can re-run it in isolation.

**Step 1 — Build the image in ACR** (no local Docker required):

```bash
az acr build \
  --registry acrwzzflrodcgdko \
  --resource-group rg-coassist-prod \
  --image coassist-work-api:v<N> \
  --file Dockerfile . \
  --no-logs
```

Notes:
- Always pass `--resource-group rg-coassist-prod` explicitly. The CLI default resource group may be something else on your machine.
- `--no-logs` avoids a Windows/Git-Bash Unicode encoding issue in the streaming build log. If you want logs, run with `PYTHONIOENCODING=utf-8` set in the environment.
- The build runs in ACR's own agent pool and takes about 2–4 minutes.

**Step 2 — Point the container app at the new image:**

```bash
az containerapp update \
  --name coassist-work-api \
  --resource-group rg-coassist-prod \
  --image acrwzzflrodcgdko.azurecr.io/coassist-work-api:v<N> \
  --query "properties.latestRevisionName" -o tsv
```

This command returns the new revision name (e.g. `coassist-work-api--0000040`). Container Apps creates a new revision and shifts 100% of the traffic to it automatically because the app is in single-revision mode. The previous revision stays around at 0% traffic for a few minutes in case you need to roll back.

**Step 3 — Confirm the revision is Running at 100% traffic:**

```bash
az containerapp revision list \
  --name coassist-work-api \
  --resource-group rg-coassist-prod \
  --query "[?properties.active].{name:name,running:properties.runningState,traffic:properties.trafficWeight,image:properties.template.containers[0].image}" \
  -o table
```

You want to see something like:

```
Name                        Running            Traffic    Image
--------------------------  -----------------  ---------  -----------------------------------------------------
coassist-work-api--0000040  RunningAtMaxScale  100        acrwzzflrodcgdko.azurecr.io/coassist-work-api:v12
```

If the new revision is still `Activating`, wait 30–60 seconds and re-query. If it's `Provisioning` for more than 2 minutes, check the revision logs — usually an env var is missing or the image failed to start.

**Step 4 — Smoke test the Teams bridge** (optional but recommended):

```bash
curl -sS https://coassist-work-api.<region>.azurecontainerapps.io/health
# Expected: {"status":"healthy",...}
```

Or just send a test message from Teams and watch for the bot's reply.

### Rollback

If the new revision is broken, shift 100% traffic back to the previous revision:

```bash
az containerapp ingress traffic set \
  --name coassist-work-api \
  --resource-group rg-coassist-prod \
  --revision-weight coassist-work-api--0000039=100 coassist-work-api--0000040=0
```

Replace the revision names with whatever `az containerapp revision list` shows as `active`.

### Common pitfalls

| Symptom | Likely cause | Fix |
|---|---|---|
| `az acr build` fails with `'charmap' codec can't encode characters` | Git Bash on Windows + Unicode in build logs | Add `--no-logs` or set `PYTHONIOENCODING=utf-8` |
| `az resource show --ids` prefixes your resource ID with `C:/Program Files/Git/` | MSYS path conversion | Prefix the command with `MSYS_NO_PATHCONV=1` |
| CLI writes to `pbip-editor-rg` by default | Stale default resource group | Pass `--resource-group rg-coassist-prod` explicitly on every command |
| New revision is Provisioning forever | Missing env var or secret | `az containerapp logs show --name coassist-work-api --resource-group rg-coassist-prod --revision <rev> --follow` |

### After a deploy: verify the chart pipeline

```bash
# Reset the test report so you're starting from a clean state
python tools/dev-tests/reset-xzy.py

# Then send this message from Teams:
#   "please edit the xzy report, it has a pie chart and i want a barchart next to it with the same data"

# Or run the pipeline directly without Teams:
python tools/dev-tests/test-xzy-flow.py

# Finally, confirm Fabric has both visuals:
python tools/dev-tests/verify-xzy.py
```

See [docs/guides/chart_creation.md](guides/chart_creation.md) for the full chart pipeline walkthrough.

---

## Legacy reference: App Service deployment

Everything below this line is the older App Service recipe, kept for reference. **Do not use it for production** — production is Container Apps (see above). These commands are useful if you want a lightweight App Service deployment for a dev playground.

## Prerequisites

1. **Azure Account** - Active Azure subscription ([Create free account](https://azure.microsoft.com/free/))
2. **Azure CLI** - Installed and configured ([Download](https://aka.ms/InstallAzureCli))
3. **Power BI / AI Foundry Project** - Created in Azure Portal
4. **Git** (optional) - For version control
5. **Docker** (optional) - For containerized deployment

## Quick Start (Automated Deployment)

### Step 1: Login to Azure

Open PowerShell and run:

```powershell
az login
```

This will open your browser for authentication.

### Step 2: Create Azure AI Foundry Project

1. Go to [Azure Portal](https://portal.azure.com)
2. Search for "Azure AI Foundry" or "AI Studio"
3. Create a new AI Project
4. Note down the project name

### Step 3: Run Deployment Script

```powershell
# Navigate to your project directory
cd d:\projects\automatedagent

# Run the deployment script
.\deploy.ps1 -AiProjectName "your-ai-project-name"
```

**Customization options:**

```powershell
# Deploy to a specific resource group and location
.\deploy.ps1 `
    -ResourceGroupName "my-pbip-rg" `
    -Location "eastus" `
    -AppName "mypbipapp" `
    -Environment "prod" `
    -AppServicePlanSku "B2" `
    -AiProjectName "my-ai-project"
```

### Step 4: Verify Deployment

Once deployed, test your app:

```powershell
# Get the app URL from deployment output
$webAppUrl = "https://your-app-name.azurewebsites.net"

# Test health endpoint
curl "$webAppUrl/health"

# Open API documentation
Start-Process "$webAppUrl/docs"
```

---

## Manual Deployment Steps

### Option A: Deploy to Azure App Service (Python Runtime)

#### 1. Create Resource Group

```powershell
az group create --name pbip-editor-rg --location eastus
```

#### 2. Deploy Infrastructure

```powershell
az deployment group create `
    --name pbip-deployment `
    --resource-group pbip-editor-rg `
    --template-file deploy.bicep `
    --parameters appName=pbipeditor environment=dev aiProjectName=your-project
```

#### 3. Deploy Application Code

```powershell
# Get the web app name from deployment
$webAppName = "pbipeditor-api-dev"

# Deploy code
az webapp up `
    --name $webAppName `
    --resource-group pbip-editor-rg `
    --runtime "PYTHON:3.11"
```

#### 4. Configure Startup

```powershell
az webapp config set `
    --name $webAppName `
    --resource-group pbip-editor-rg `
    --startup-file "startup.py"
```

---

### Option B: Deploy with Docker Container

#### 1. Build Docker Image

```powershell
# Build the image
docker build -t pbip-editor:latest .

# Test locally
docker run -p 8000:8000 --env-file .env pbip-editor:latest

# Test in browser
Start-Process "http://localhost:8000/docs"
```

#### 2. Push to Azure Container Registry

```powershell
# Create container registry
az acr create `
    --name pbipeditoracr `
    --resource-group pbip-editor-rg `
    --sku Basic `
    --admin-enabled true

# Login to ACR
az acr login --name pbipeditoracr

# Tag and push image
docker tag pbip-editor:latest pbipeditoracr.azurecr.io/pbip-editor:latest
docker push pbipeditoracr.azurecr.io/pbip-editor:latest
```

#### 3. Deploy Container to App Service

```powershell
az webapp create `
    --name pbipeditor-api `
    --resource-group pbip-editor-rg `
    --plan pbipeditor-plan `
    --deployment-container-image-name pbipeditoracr.azurecr.io/pbip-editor:latest
```

---

## Configuration

### Environment Variables

Set these in Azure Portal (App Service → Configuration) or via CLI:

```powershell
az webapp config appsettings set `
    --name your-app-name `
    --resource-group your-rg `
    --settings `
        AZURE_SUBSCRIPTION_ID="your-sub-id" `
        AZURE_RESOURCE_GROUP="your-rg" `
        AZURE_AI_PROJECT_NAME="your-ai-project" `
        AZURE_STORAGE_ACCOUNT="your-storage" `
        AZURE_STORAGE_KEY="your-key" `
        ENVIRONMENT="production"
```

### Get Storage Account Key

```powershell
az storage account keys list `
    --account-name your-storage-account `
    --resource-group your-rg `
    --query "[0].value" `
    --output tsv
```

---

## Testing Your Deployment

### 1. Health Check

```powershell
curl https://your-app.azurewebsites.net/health
```

Expected response:
```json
{
  "status": "healthy",
  "app_name": "Azure AI Foundry PBIP Editor",
  "version": "0.1.0"
}
```

### 2. API Documentation

Visit: `https://your-app.azurewebsites.net/docs`

### 3. Test PBIP Endpoints

```powershell
# Example: Analyze a PBIP project
curl -X POST "https://your-app.azurewebsites.net/api/pbip/analyze" `
     -H "Content-Type: application/json" `
     -d '{"project_path": "powerbi/project.pbip"}'
```

---

## Monitoring and Logs

### View Live Logs

```powershell
az webapp log tail `
    --name your-app-name `
    --resource-group your-rg
```

### Enable Application Insights

```powershell
# Create Application Insights
az monitor app-insights component create `
    --app pbip-editor-insights `
    --location eastus `
    --resource-group pbip-editor-rg `
    --application-type web

# Get instrumentation key
$instrumentationKey = az monitor app-insights component show `
    --app pbip-editor-insights `
    --resource-group pbip-editor-rg `
    --query instrumentationKey `
    --output tsv

# Configure web app to use App Insights
az webapp config appsettings set `
    --name your-app-name `
    --resource-group pbip-editor-rg `
    --settings APPINSIGHTS_INSTRUMENTATIONKEY=$instrumentationKey
```

### View Logs in Azure Portal

1. Go to [Azure Portal](https://portal.azure.com)
2. Navigate to your App Service
3. Click "Log stream" in the left menu

---

## Updating Your Application

### Update Code Only

```powershell
# From your project directory
az webapp up --name your-app-name --resource-group your-rg
```

### Update with Docker

```powershell
# Rebuild and push image
docker build -t pbipeditoracr.azurecr.io/pbip-editor:latest .
docker push pbipeditoracr.azurecr.io/pbip-editor:latest

# Restart the app
az webapp restart --name your-app-name --resource-group your-rg
```

### Update Configuration

```powershell
az webapp config appsettings set `
    --name your-app-name `
    --resource-group your-rg `
    --settings NEW_SETTING="value"
```

---

## Troubleshooting

### Application Won't Start

1. Check logs:
   ```powershell
   az webapp log tail --name your-app --resource-group your-rg
   ```

2. Verify startup file:
   ```powershell
   az webapp config show --name your-app --resource-group your-rg --query "linuxFxVersion"
   ```

3. Check environment variables:
   ```powershell
   az webapp config appsettings list --name your-app --resource-group your-rg
   ```

### Module Import Errors

Ensure `requirements.txt` includes all dependencies and the app is using Python 3.11:

```powershell
az webapp config set `
    --name your-app `
    --resource-group your-rg `
    --linux-fx-version "PYTHON|3.11"
```

### Storage Access Issues

Verify storage account key:

```powershell
az storage account keys list `
    --account-name your-storage `
    --resource-group your-rg
```

### Performance Issues

Upgrade your App Service Plan:

```powershell
az appservice plan update `
    --name your-plan `
    --resource-group your-rg `
    --sku P1V2
```

---

## Cost Management

### Free/Low-Cost Options

- **F1 (Free Tier)**: Good for testing, limited to 60 CPU minutes/day
- **B1 (Basic)**: ~$13/month, always-on, custom domains
- **Storage**: First 5GB free, then $0.02-$0.03/GB/month

### Monitor Costs

```powershell
# View resource group costs
az consumption usage list `
    --resource-group pbip-editor-rg `
    --start-date 2026-03-01 `
    --end-date 2026-03-31
```

### Clean Up Resources

```powershell
# Delete everything (careful!)
az group delete --name pbip-editor-rg --yes --no-wait
```

---

## Security Best Practices

1. **Use Managed Identity** - Enable system-assigned identity for secure access to Azure resources
2. **Store Secrets in Key Vault** - Don't hardcode keys in app settings
3. **Enable HTTPS Only** - Already configured in Bicep template
4. **Restrict CORS** - Update CORS settings in `main.py` for production
5. **Enable Authentication** - Add Azure AD authentication for production

---

## Next Steps

1. **Set up CI/CD** - Use GitHub Actions or Azure DevOps
2. **Add Custom Domain** - Configure your own domain name
3. **Enable SSL Certificate** - Free with App Service
4. **Configure Autoscaling** - Scale based on load
5. **Set up Alerts** - Get notified of issues

---

## Useful Commands

```powershell
# Restart app
az webapp restart --name your-app --resource-group your-rg

# SSH into container
az webapp ssh --name your-app --resource-group your-rg

# View deployment history
az deployment group list --resource-group your-rg

# Export template
az group export --name your-rg --output json > exported-template.json

# Scale app
az appservice plan update --name your-plan --resource-group your-rg --number-of-workers 2
```

---

## Support

- **Azure Documentation**: https://docs.microsoft.com/azure/app-service/
- **Azure CLI Reference**: https://docs.microsoft.com/cli/azure/
- **FastAPI Documentation**: https://fastapi.tiangolo.com/

For issues with this application, check the logs and verify all environment variables are correctly set.
