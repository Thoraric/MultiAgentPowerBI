"""Teams channel FastAPI route layer.

Paths:
- ``POST /api/messages``           — Bot Framework Activity endpoint (primary)
- ``POST /api/teams/messages``     — bridge endpoint (legacy)
- ``POST /api/teams/foundry/messages`` — bridge endpoint (legacy)
"""

import logging
import os
from functools import lru_cache
from pathlib import Path
from typing import Any, Dict, Optional

import requests as http_requests
from fastapi import APIRouter, Header, HTTPException, Request, status
from fastapi.responses import JSONResponse, Response

from config.settings import settings
from src.teams.graph_client import MicrosoftGraphClient
from src.teams.message_router import MessageRouter
from src.teams.proactive import ProactiveMessenger, get_preview_image
from src.teams.session_store import SessionStore, UserPreferenceStore

logger = logging.getLogger(__name__)

router = APIRouter(tags=['Teams'])

# ---------------------------------------------------------------------------
# Bot Framework helpers
# ---------------------------------------------------------------------------

_BOT_APP_ID: str = settings.bot_app_id or ''
_BOT_APP_SECRET: str = settings.bot_app_secret or ''
_BOT_TENANT_ID: str = settings.bot_tenant_id or settings.teams_app_tenant_id or ''
_bf_token_cache: Dict[str, Any] = {}


def _get_bot_framework_token(bot_app_id: str = '') -> Optional[str]:
    """Obtain an access token for the Bot Framework REST API.

    Tries three strategies in order:
    1. Client-credentials with BOT_APP_ID/SECRET (works for the legacy bot)
    2. ManagedIdentityCredential with the incoming bot's app ID (Foundry bot)
    3. ManagedIdentityCredential with the container app's system identity
    """
    import time

    effective_id = bot_app_id or _BOT_APP_ID
    cache_key = f'token:{effective_id}'
    cached = _bf_token_cache.get(cache_key)
    if cached and _bf_token_cache.get(f'expires:{effective_id}', 0) > time.time() + 60:
        return cached

    # Strategy 1: client credentials (if we have a secret for this bot)
    if _BOT_APP_ID and _BOT_APP_SECRET and (not bot_app_id or bot_app_id == _BOT_APP_ID):
        token_url = (
            f'https://login.microsoftonline.com/{_BOT_TENANT_ID}/oauth2/v2.0/token'
            if _BOT_TENANT_ID
            else 'https://login.microsoftonline.com/botframework.com/oauth2/v2.0/token'
        )
        resp = http_requests.post(token_url, data={
            'grant_type': 'client_credentials',
            'client_id': _BOT_APP_ID,
            'client_secret': _BOT_APP_SECRET,
            'scope': 'https://api.botframework.com/.default',
        }, timeout=15)
        if resp.ok:
            data = resp.json()
            _bf_token_cache[cache_key] = data['access_token']
            _bf_token_cache[f'expires:{effective_id}'] = time.time() + data.get('expires_in', 3600)
            return data['access_token']
        logger.warning('Client-credentials token failed: %s', resp.status_code)

    # Strategy 2: ManagedIdentityCredential (for Foundry-managed bot identity)
    try:
        from azure.identity import ManagedIdentityCredential
        mi_cred = ManagedIdentityCredential(client_id=effective_id)
        tok = mi_cred.get_token('https://api.botframework.com/.default')
        _bf_token_cache[cache_key] = tok.token
        _bf_token_cache[f'expires:{effective_id}'] = tok.expires_on
        logger.info('Got Bot Framework token via ManagedIdentity for %s', effective_id[:8])
        return tok.token
    except Exception as exc:
        logger.debug('ManagedIdentity token failed for %s: %s', effective_id[:8], exc)

    # Strategy 3: DefaultAzureCredential (system-assigned MI of the container app)
    try:
        from azure.identity import DefaultAzureCredential
        dac = DefaultAzureCredential()
        tok = dac.get_token('https://api.botframework.com/.default')
        _bf_token_cache[cache_key] = tok.token
        _bf_token_cache[f'expires:{effective_id}'] = tok.expires_on
        logger.info('Got Bot Framework token via DefaultAzureCredential')
        return tok.token
    except Exception as exc:
        logger.debug('DefaultAzureCredential token failed: %s', exc)

    logger.error('All Bot Framework token strategies failed for bot_app_id=%s', effective_id[:8])
    return None


def _send_bot_reply(service_url: str, conversation_id: str,
                    activity_id: str, text: str,
                    bot_app_id: str = '') -> bool:
    """Send a reply Activity back to the Bot Framework service."""
    token = _get_bot_framework_token(bot_app_id=bot_app_id)
    if not token:
        logger.warning('No Bot Framework token available — cannot reply')
        return False

    base = service_url.rstrip('/')
    # Try reply-to-activity first, fall back to post-to-conversation
    effective_bot_id = bot_app_id or _BOT_APP_ID
    reply = {
        'type': 'message',
        'text': text,
        'from': {'id': effective_bot_id, 'name': 'CoAssist Work Bot'},
        'conversation': {'id': conversation_id},
        'replyToId': activity_id,
    }
    headers = {
        'Authorization': f'Bearer {token}',
        'Content-Type': 'application/json',
    }

    # First try: reply to the specific activity
    url = f'{base}/v3/conversations/{conversation_id}/activities/{activity_id}'
    resp = http_requests.post(url, json=reply, headers=headers, timeout=30)

    if resp.ok:
        return True

    logger.warning(
        'Reply-to-activity failed (%s), trying post-to-conversation: %s',
        resp.status_code, resp.text[:200],
    )

    # Second try: post a new activity to the conversation
    url2 = f'{base}/v3/conversations/{conversation_id}/activities'
    resp2 = http_requests.post(url2, json=reply, headers=headers, timeout=30)

    if resp2.ok:
        return True

    logger.error(
        'Bot reply failed on both attempts: %s %s | service_url=%s conv=%s',
        resp2.status_code, resp2.text[:300], base, conversation_id,
    )
    return False


# ---------------------------------------------------------------------------
# Singleton initialization
# ---------------------------------------------------------------------------

def _state_dir() -> Path:
    configured = os.getenv('TEAMS_STATE_PATH', settings.teams_state_path)
    return Path(configured)


@lru_cache(maxsize=1)
def _get_session_store() -> SessionStore:
    return SessionStore(_state_dir() / 'sessions.json')


@lru_cache(maxsize=1)
def _get_preference_store() -> UserPreferenceStore:
    return UserPreferenceStore(_state_dir() / 'user-preferences.json')


@lru_cache(maxsize=1)
def _get_graph_client() -> MicrosoftGraphClient:
    # Prefer the bot app credentials (which have Graph API permissions for
    # SharePoint Sites.Read.All, Files.ReadWrite.All, etc.)
    client_id = settings.bot_app_id or settings.teams_app_client_id or ''
    client_secret = settings.bot_app_secret or settings.teams_app_client_secret or ''
    tenant_id = settings.bot_tenant_id or settings.teams_app_tenant_id or ''
    return MicrosoftGraphClient(
        client_id=client_id,
        client_secret=client_secret,
        tenant_id=tenant_id,
    )


@lru_cache(maxsize=1)
def _get_messenger() -> ProactiveMessenger:
    return ProactiveMessenger(get_token_fn=_get_bot_framework_token)


@lru_cache(maxsize=1)
def _get_router() -> MessageRouter:
    return MessageRouter(
        sessions=_get_session_store(),
        preferences=_get_preference_store(),
        graph=_get_graph_client(),
        messenger=_get_messenger(),
    )


# ---------------------------------------------------------------------------
# Bridge endpoint (simple shared-secret auth)
# ---------------------------------------------------------------------------

def _check_bridge_auth(x_teams_bridge_secret: str | None) -> None:
    if not settings.teams_bridge_enabled:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail='Teams bridge is disabled. Set TEAMS_BRIDGE_ENABLED=true.',
        )

    expected = settings.teams_bridge_shared_secret
    if expected and x_teams_bridge_secret != expected:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail='Invalid Teams bridge secret.',
        )


def _resolve_user_id(payload: Dict[str, Any]) -> str:
    direct = str(payload.get('user_id') or '').strip()
    if direct:
        return direct

    from_obj = payload.get('from')
    if isinstance(from_obj, dict):
        for key in ('id', 'aadObjectId', 'userPrincipalName'):
            value = str(from_obj.get(key) or '').strip()
            if value:
                return value

    sender_obj = payload.get('sender')
    if isinstance(sender_obj, dict):
        value = str(sender_obj.get('id') or '').strip()
        if value:
            return value

    return ''


def _resolve_conversation_id(payload: Dict[str, Any]) -> str:
    direct = str(payload.get('conversation_id') or '').strip()
    if direct:
        return direct

    conversation_obj = payload.get('conversation')
    if isinstance(conversation_obj, dict):
        value = str(conversation_obj.get('id') or '').strip()
        if value:
            return value

    channel_data = payload.get('channelData')
    if isinstance(channel_data, dict):
        for key in ('teamsChannelId', 'channel', 'chatId'):
            value = str(channel_data.get(key) or '').strip()
            if value:
                return value

    return ''


def _resolve_session_key(payload: Dict[str, Any], conversation_id: str, user_id: str) -> str:
    session_id = str(payload.get('session_id') or '').strip()
    if not session_id:
        session_obj = payload.get('session')
        if isinstance(session_obj, dict):
            session_id = str(session_obj.get('id') or '').strip()

    if session_id:
        return session_id
    if conversation_id and user_id:
        return f'{conversation_id}:{user_id}'
    return conversation_id or user_id or 'teams-channel-default'


def _handle_channel_payload(payload: Dict[str, Any]) -> Dict[str, Any]:
    activity_type = str(payload.get('type') or '').lower()
    if activity_type and activity_type != 'message':
        return {'type': 'message', 'text': 'Unsupported activity type. Send a message.'}

    text = str(payload.get('text') or '').strip()
    user_id = _resolve_user_id(payload)
    conversation_id = _resolve_conversation_id(payload)
    session_key = _resolve_session_key(payload, conversation_id, user_id)
    attachments = payload.get('attachments') if isinstance(payload.get('attachments'), list) else []

    msg_router = _get_router()
    response_text = msg_router.process(
        text=text,
        session_key=session_key,
        user_id=user_id,
        attachments=attachments,
    )
    return {
        'type': 'message',
        'text': response_text,
        'session_key': session_key,
        'conversation_id': conversation_id,
    }


@router.post('/api/teams/messages')
async def handle_teams_message(
    payload: Dict[str, Any],
    x_teams_bridge_secret: str | None = Header(default=None),
):
    _check_bridge_auth(x_teams_bridge_secret)
    return _handle_channel_payload(payload)


@router.post('/api/teams/foundry/messages')
async def handle_foundry_channel_message(
    payload: Dict[str, Any],
    x_teams_bridge_secret: str | None = Header(default=None),
):
    _check_bridge_auth(x_teams_bridge_secret)
    return _handle_channel_payload(payload)


# ---------------------------------------------------------------------------
# Bot Framework Activity endpoint (primary — used by Azure Bot Service)
# ---------------------------------------------------------------------------

@router.post('/api/messages')
async def handle_bot_framework_activity(request: Request):
    """Process a Bot Framework Activity sent by Azure Bot Service.

    This is the standard messaging endpoint that the Bot Service calls
    when a user sends a message in Teams (or webchat / directline).
    """
    try:
        payload: Dict[str, Any] = await request.json()
    except Exception:
        return JSONResponse(status_code=400, content={'error': 'Invalid JSON'})

    activity_type = str(payload.get('type') or '').lower()

    # Acknowledge non-message activities (e.g. conversationUpdate)
    if activity_type != 'message':
        return JSONResponse(status_code=200, content={})

    text = str(payload.get('text') or '').strip()
    user_id = _resolve_user_id(payload)
    conversation_id = _resolve_conversation_id(payload)
    session_key = _resolve_session_key(payload, conversation_id, user_id)
    attachments = payload.get('attachments') if isinstance(payload.get('attachments'), list) else []

    logger.info(
        'Bot Framework message: text=%r session=%s user=%s',
        text[:120], session_key, user_id,
    )

    # Process the message through the existing router
    msg_router = _get_router()
    try:
        response_text = msg_router.process(
            text=text,
            session_key=session_key,
            user_id=user_id,
            attachments=attachments,
        )
    except Exception as exc:
        logger.error('MessageRouter error: %s', exc, exc_info=True)
        response_text = (
            'Sorry, I encountered an error processing your message. '
            'Please try again in a moment.'
        )

    logger.info('Bot Framework response (first 200): %r', response_text[:200])

    # Reply to the user via proactive POST to the Bot Framework connector.
    # Teams requires proactive replies — inline response bodies are ignored.
    service_url = str(payload.get('serviceUrl') or '').strip()
    activity_id = str(payload.get('id') or '').strip()

    # Determine which bot identity the conversation belongs to
    recipient = payload.get('recipient') or {}
    recipient_bot_id = str(recipient.get('id') or '').strip()
    # Strip the "28:" prefix that Teams adds to bot IDs
    if recipient_bot_id.startswith('28:'):
        recipient_bot_id = recipient_bot_id[3:]

    # Store conversation reference for proactive messaging
    if service_url and conversation_id:
        messenger = _get_messenger()
        messenger.store_reference(
            session_key=session_key,
            service_url=service_url,
            conversation_id=conversation_id,
            bot_id=recipient_bot_id or _BOT_APP_ID,
        )

        try:
            _send_bot_reply(
                service_url, conversation_id, activity_id,
                response_text, bot_app_id=recipient_bot_id,
            )
        except Exception as exc:
            logger.error('Bot reply failed: %s', exc, exc_info=True)

    return JSONResponse(status_code=200, content={})


# ---------------------------------------------------------------------------
# Report preview image endpoint (serves cached screenshots to Teams cards)
# ---------------------------------------------------------------------------

@router.get('/api/report-previews/{image_key}')
async def serve_report_preview(image_key: str):
    """Serve a cached report preview PNG image.

    Used by Adaptive Cards to display report screenshots in Teams.
    Images are cached in memory with a 10-minute TTL.
    """
    image_bytes = get_preview_image(image_key)
    if not image_bytes:
        raise HTTPException(status_code=404, detail='Preview not found or expired.')
    return Response(content=image_bytes, media_type='image/png')
