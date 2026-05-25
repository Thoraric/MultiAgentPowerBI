# Quick Start - Deploy to Azure

> **If you are deploying to the existing production Container App** (`coassist-work-api` in `rg-coassist-prod`), skip this file and use [docs/DEPLOYMENT.md § Current production deploy](docs/DEPLOYMENT.md#current-production-deploy-container-apps). It has the exact `az acr build` → `az containerapp update` recipe.
>
> **This file is for spinning up a brand-new greenfield deploy** on an App Service Plan, typically for a dev playground or a fork. It walks beginners through `quickstart.ps1` and `deploy.ps1` which create a fresh resource group, App Service plan, and web app from scratch.

---

## For existing prod: 3-command redeploy

```bash
# Build + push + roll the container app, all via az CLI, no Docker needed
az acr build --registry acrwzzflrodcgdko --resource-group rg-coassist-prod \
  --image coassist-work-api:v<N> --file Dockerfile . --no-logs

az containerapp update --name coassist-work-api --resource-group rg-coassist-prod \
  --image acrwzzflrodcgdko.azurecr.io/coassist-work-api:v<N>

az containerapp revision list --name coassist-work-api --resource-group rg-coassist-prod \
  --query "[?properties.active].{name:name,running:properties.runningState,traffic:properties.trafficWeight}" -o table
```

Full context, troubleshooting, and rollback steps: [docs/DEPLOYMENT.md](docs/DEPLOYMENT.md).

---

## 🚀 Super Quick Deploy (5 minutes) — greenfield App Service

1. **Open PowerShell** in this folder:
   ```powershell
   cd d:\projects\automatedagent
   ```

2. **Run the quick start script**:
   ```powershell
   .\quickstart.ps1
   ```

3. **Follow the prompts** - the script will guide you through:
   - Azure login
   - AI Foundry project setup
   - Deployment configuration
   - Automatic deployment

That's it! Your app will be live at: `https://your-app-name.azurewebsites.net`

---

## 📋 What You Need Before Starting

1. **Azure Account** 
   - Don't have one? [Create free account](https://azure.microsoft.com/free/) (includes $200 credit)

2. **Azure CLI** 
   - Download: https://aka.ms/InstallAzureCli
   - After install, restart PowerShell

3. **Azure AI Foundry Project** (created during quickstart if you don't have one)
   - Portal: https://portal.azure.com
   - Search for "Azure AI Foundry" or "AI Studio"
   - Create a new project and note the name

---

## 🔧 Deployment Options

### Option 1: Interactive Quick Start (Recommended for first-time)
```powershell
.\quickstart.ps1
```
- Guides you step-by-step
- Perfect for beginners
- Takes ~5 minutes

### Option 2: One-Command Deploy (If you know your settings)
```powershell
.\deploy.ps1 -AiProjectName "your-ai-project-name"
```
- Fast automated deployment
- Uses default settings
- Takes ~3 minutes

### Option 3: Custom Deployment
```powershell
.\deploy.ps1 `
    -ResourceGroupName "my-custom-rg" `
    -Location "westus2" `
    -AppName "myapp" `
    -Environment "prod" `
    -AppServicePlanSku "B2" `
    -AiProjectName "my-ai-project"
```
- Full control over all settings
- For advanced users

---

## 🧪 Test Locally First (Optional)

Want to test before deploying to Azure?

### Using Python directly:
```powershell
# Install dependencies
pip install -r requirements.txt

# Run the app
python src/api/main.py
```

### Using Docker:
```powershell
# Build container
docker build -t pbip-editor .

# Run container
docker run -p 8000:8000 pbip-editor

# Or use docker-compose
docker-compose up
```

Visit: http://localhost:8000/docs

---

## ✅ Verify Your Deployment

After deployment, test your app:

```powershell
# Your app URL
$url = "https://your-app-name.azurewebsites.net"

# 1. Health check
curl "$url/health"

# 2. View API docs
Start-Process "$url/docs"

# 3. Check logs
az webapp log tail --name your-app-name --resource-group your-rg-name
```

---

## 📖 Documentation

- **[Complete Deployment Guide](docs/DEPLOYMENT.md)** - Detailed instructions, troubleshooting, monitoring
- **[Azure AI Integration Guide](docs/guides/azure_ai_integration.md)** - Using AI Foundry features
- **[PBIP Editing Guide](docs/guides/pbip_editing.md)** - Working with Power BI files

---

## 🔑 Configuration

After deployment, configure your app in the Azure Portal:

1. Go to your App Service in [Azure Portal](https://portal.azure.com)
2. Click **Configuration** in the left menu
3. Verify these settings:
   - `AZURE_SUBSCRIPTION_ID`
   - `AZURE_RESOURCE_GROUP`
   - `AZURE_AI_PROJECT_NAME`
   - `AZURE_STORAGE_ACCOUNT`
   - `AZURE_STORAGE_KEY`
   - `TEAMS_CHANNEL_MODE=foundry_agent`
   - `TEAMS_BRIDGE_ENABLED=true`
   - `TEAMS_CHAT_BACKEND=foundry`
   - `TEAMS_APP_CLIENT_ID`, `TEAMS_APP_CLIENT_SECRET`, `TEAMS_APP_TENANT_ID`
   - `TEAMS_STATE_BACKEND=azure_blob`
   - `TEAMS_STATE_CONTAINER=teams-state`

---

## 🆘 Troubleshooting

### App won't start?
```powershell
# View logs
az webapp log tail --name your-app --resource-group your-rg
```

### Need to redeploy?
```powershell
# Redeploy just the code
az webapp up --name your-app --resource-group your-rg
```

### Want to delete everything?
```powershell
# Delete resource group (careful!)
az group delete --name your-rg --yes
```

For more help, see [DEPLOYMENT.md](docs/DEPLOYMENT.md)

---

## 💰 Cost Estimates

- **B1 Basic Plan**: ~$13/month (recommended for dev)
- **F1 Free Plan**: $0/month (limited, good for testing only)
- **Storage**: ~$0.50/month for typical usage

First-time Azure users get $200 free credit!

---

## 🎯 Next Steps

1. **Customize API** - Modify routes in `src/api/routes/`
2. **Add Features** - Extend PBIP editor in `src/pbip_editor/`
3. **Set Up CI/CD** - Automatic deploys with GitHub Actions
4. **Add Domain** - Use your own domain name
5. **Enable Auth** - Add Azure AD authentication

---

## 📞 Support

- **Azure Support**: https://azure.microsoft.com/support/
- **Azure Documentation**: https://docs.microsoft.com/azure/
- **Issues?** Check logs and [deployment guide](docs/DEPLOYMENT.md)

---

**Ready to deploy? Run `.\quickstart.ps1` and let's get started! 🚀**
