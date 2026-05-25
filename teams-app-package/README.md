# Teams App Package

This folder contains the Teams app package assets: `manifest.json`, icons, and anything else the App Studio / Developer Portal upload needs.

## How messages flow in (current architecture)

Teams sends Bot Framework activities to the Container App at:

```
POST https://coassist-work-api.<region>.azurecontainerapps.io/api/teams/foundry/messages
```

The endpoint is defined in `src/api/routes/teams_routes.py`. It parses the Bot Framework activity, resolves a `session_key = {conversationId}:{userId}`, stores a conversation reference for proactive replies, then hands off to `MessageRouter.process()` (`src/teams/message_router.py`).

No separate bot web app is deployed — the Container App `coassist-work-api` IS the bot endpoint.

## Files in this folder

| File | Purpose |
|---|---|
| `manifest.json` | Teams app manifest uploaded to Developer Portal / App Studio |
| `color.png`, `outline.png` | Required Teams app icons |
| `*.zip` | Packaged app ready for sideloading (if present) |

## Updating the bot registration

If `TEAMS_APP_CLIENT_ID` or the messaging endpoint changes, update:

1. `manifest.json` — `bots[].botId` and `webApplicationInfo.id`
2. Azure Bot Service (portal) — Messaging endpoint
3. Container App env vars — `TEAMS_APP_CLIENT_ID`, `TEAMS_APP_CLIENT_SECRET`, `TEAMS_APP_TENANT_ID`

Then repackage the zip and re-upload in Teams Developer Portal.

## Related docs

- **[docs/ARCHITECTURE.md § MessageRouter](../docs/ARCHITECTURE.md)** — how incoming messages are dispatched
- **[docs/DEPLOYMENT.md](../docs/DEPLOYMENT.md)** — how to deploy the Container App that hosts this endpoint
- **[docs/BIBLE.md § 2 Teams Integration](../docs/BIBLE.md)** — end-to-end Teams message pipeline
