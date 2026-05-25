# tools/

One-off operator scripts that **do not run as part of the bot**. None of these are imported by `src/` and none are executed during normal Teams traffic. They exist for occasional admin tasks, local development, and verification.

If you're looking for the **runtime code**, go to `src/`. If you're looking for **infrastructure templates**, go to `infra/`. If you're looking for **operator scripts that provision/maintain Azure resources** (MCP VM, etc.), go to `scripts/`.

## Folder layout

```
tools/
├── teams-app/      Teams app package upload helpers + the packaged zip
├── fabric-ops/     Service principal & Power BI workspace administration
└── dev-tests/      End-to-end test scripts for the chart pipeline (xzy report)
```

## `tools/teams-app/`

Helpers that upload the Teams app package (`coassist-work-bot.zip`) into Teams using various authentication paths. The manifest itself lives in `teams-app-package/`; this folder holds the **upload mechanics** that were tried during initial sideloading.

| File | Purpose |
|---|---|
| `coassist-work-bot.zip` | The packaged Teams app (manifest + icons) ready to sideload |
| `sideload-teams-app.ps1` | Standard sideload via Graph API + az CLI token |
| `upload-teams-app.ps1` | Alternative upload helper using app-catalog Graph endpoints |
| `upload-fix.ps1` | Workaround variant for when the standard sideload fails |
| `upload-tdp.ps1` | Upload via Teams Developer Portal API |
| `upload-via-az-rest.ps1` | Upload using `az rest` and a delegated user token |
| `upload-with-bot-creds.ps1` | Upload using the bot's own client credentials |
| `device-code-upload.ps1` | Device-code OAuth flow for `AppCatalog.ReadWrite.All` |
| `teams-upload-v2.ps1` | Variant using `Connect-MicrosoftTeams` |
| `update-teams-app.ps1` | Update an already-installed app's manifest |
| `update-old-bot.py` | Python attempt to update the older bot registration |
| `check-and-update.ps1` | Check current bot state then update if drifted |

**Day-to-day, you don't need any of these.** The Teams app was uploaded once and stays installed. These scripts are kept as reference for the next time the manifest needs to be re-uploaded (URL change, bot ID change, etc.) — there is no single canonical upload path because Microsoft offers several and they each work in slightly different tenant configurations.

> ⚠️ **Some scripts contain hardcoded `clientId` and `clientSecret` values.** Before pushing this repo to a public GitHub remote, **rotate the bot's client secret** in Azure Portal and **strip secrets** from the `.ps1` files (or delete them outright). Treat any secret that has touched disk in this folder as compromised.

## `tools/fabric-ops/`

Scripts for managing the bot's **Service Principal** access to the Power BI workspace.

| File | Purpose |
|---|---|
| `add-sp.ps1` | Add the current bot SP as a workspace contributor |
| `add-old-sp.ps1` | Add the *previous* bot's SP (for migration/rollback) |
| `list-ws-members.ps1` | List who/what currently has access to the workspace |

Run these when:
- A new bot SP needs workspace access for the first time
- You're rotating SPs and need to add the new one before removing the old
- You're debugging "API returns 401" and want to verify SP membership

## `tools/dev-tests/`

End-to-end test scripts for the chart-creation pipeline. They talk directly to **Fabric REST APIs** and exercise the same `ReportEditorService` + sync logic the Teams bot uses — but without going through Teams or Azure Container Apps.

| File | Purpose |
|---|---|
| `verify-xzy.py` | Pull the `xzy` test report from Fabric and list its visuals + projections |
| `reset-xzy.py` | Remove the bar chart from `xzy`, leaving only the pie chart (clean starting state) |
| `test-xzy-flow.py` | Full pipeline: pull → hydrate → `create_visual` → sync → collect → push → re-pull verify |
| `inspect-fabric-report.py` | Generic Fabric report inspector — dump PBIR structure to stdout |
| `inspect-xzy.ps1` | PowerShell variant of the inspector |
| `inspect-xzy-full.ps1` | More verbose inspector that follows references into TMDL |

### Typical iteration loop

```bash
# from repo root, with `az login` active
python tools/dev-tests/verify-xzy.py        # see current state
python tools/dev-tests/reset-xzy.py         # remove existing bar chart
python tools/dev-tests/test-xzy-flow.py     # run the pipeline end-to-end
python tools/dev-tests/verify-xzy.py        # confirm the bar chart landed
```

`test-xzy-flow.py` imports `ReportEditorService` and `ServiceRunner` directly, so any change to those modules is picked up on the next run with **no rebuild and no redeploy**. This is the fastest way to iterate on chart-pipeline code.

The hardcoded workspace and report IDs at the top of each script point at the dedicated `xzy` test report. Change them only if you've replicated the test fixtures into your own workspace.

## What's NOT in this folder

- **Runtime code** → `src/`
- **Infrastructure templates (Bicep)** → `infra/`
- **MCP Worker VM provisioning / maintenance** → `scripts/`
- **The Teams manifest itself** → `teams-app-package/`
- **Documentation** → `docs/`
