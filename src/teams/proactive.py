"""Proactive messaging for Teams via Bot Framework.

Stores conversation references from incoming activities and provides
methods to send text, images, and Adaptive Cards back to users
without requiring them to send a new message first.
"""

import logging
import threading
import time
import uuid
from typing import Any, Callable, Dict, List, Optional

import requests

logger = logging.getLogger(__name__)


class ConversationReference:
    """Minimal conversation reference for proactive replies."""

    __slots__ = ('service_url', 'conversation_id', 'bot_id', 'bot_name', 'timestamp')

    def __init__(
        self,
        service_url: str,
        conversation_id: str,
        bot_id: str,
        bot_name: str = 'CoAssist Work Bot',
    ):
        self.service_url = service_url.rstrip('/')
        self.conversation_id = conversation_id
        self.bot_id = bot_id
        self.bot_name = bot_name
        self.timestamp = time.time()


# ---------------------------------------------------------------------------
# In-memory image cache for serving report previews to Teams cards
# ---------------------------------------------------------------------------

_image_cache: Dict[str, bytes] = {}
_image_lock = threading.Lock()
_IMAGE_TTL = 600  # 10 minutes
_image_timestamps: Dict[str, float] = {}


def store_preview_image(image_bytes: bytes) -> str:
    """Store a preview image and return its cache key."""
    key = uuid.uuid4().hex[:12]
    now = time.time()
    with _image_lock:
        # Evict stale entries
        stale = [k for k, ts in _image_timestamps.items() if now - ts > _IMAGE_TTL]
        for k in stale:
            _image_cache.pop(k, None)
            _image_timestamps.pop(k, None)
        _image_cache[key] = image_bytes
        _image_timestamps[key] = now
    return key


def get_preview_image(key: str) -> Optional[bytes]:
    """Retrieve a preview image by cache key."""
    with _image_lock:
        ts = _image_timestamps.get(key, 0)
        if time.time() - ts > _IMAGE_TTL:
            _image_cache.pop(key, None)
            _image_timestamps.pop(key, None)
            return None
        return _image_cache.get(key)


# ---------------------------------------------------------------------------
# ProactiveMessenger
# ---------------------------------------------------------------------------

class ProactiveMessenger:
    """Send proactive messages to Teams conversations.

    Stores conversation references from incoming activities and
    provides methods to send text, images, and Adaptive Cards.
    """

    def __init__(self, get_token_fn: Callable[[str], Optional[str]]):
        self._get_token = get_token_fn
        self._refs: Dict[str, ConversationReference] = {}
        self._lock = threading.Lock()

    def store_reference(
        self,
        session_key: str,
        service_url: str,
        conversation_id: str,
        bot_id: str,
    ):
        """Store a conversation reference for later proactive messaging."""
        with self._lock:
            self._refs[session_key] = ConversationReference(
                service_url=service_url,
                conversation_id=conversation_id,
                bot_id=bot_id,
            )

    def get_reference(self, session_key: str) -> Optional[ConversationReference]:
        with self._lock:
            return self._refs.get(session_key)

    def send_text(self, session_key: str, text: str) -> bool:
        """Send a plain text message proactively."""
        ref = self.get_reference(session_key)
        if not ref:
            logger.warning('No conversation reference for session %s', session_key)
            return False

        return self._post_activity(ref, {
            'type': 'message',
            'text': text,
            'from': {'id': ref.bot_id, 'name': ref.bot_name},
            'conversation': {'id': ref.conversation_id},
        })

    def send_image(
        self,
        session_key: str,
        image_url: str,
        caption: str = '',
    ) -> bool:
        """Send an image as a hero card with optional caption."""
        ref = self.get_reference(session_key)
        if not ref:
            return False

        card = {
            'contentType': 'application/vnd.microsoft.card.hero',
            'content': {
                'title': caption or 'Report Preview',
                'images': [{'url': image_url}],
            },
        }

        return self._post_activity(ref, {
            'type': 'message',
            'from': {'id': ref.bot_id, 'name': ref.bot_name},
            'conversation': {'id': ref.conversation_id},
            'attachments': [card],
        })

    def send_checklist(
        self,
        session_key: str,
        title: str,
        steps: List[Dict[str, str]],
    ) -> bool:
        """Send a formatted checklist as an Adaptive Card."""
        ref = self.get_reference(session_key)
        if not ref:
            return False

        body: List[Dict[str, Any]] = [
            {
                'type': 'TextBlock',
                'text': title,
                'weight': 'bolder',
                'size': 'medium',
            },
        ]
        for step in steps:
            status = step.get('status', 'pending')
            icon = '\u2705' if status == 'done' else '\u23F3' if status == 'running' else '\u2B1C'
            body.append({
                'type': 'TextBlock',
                'text': f'{icon}  {step["name"]}',
                'spacing': 'small',
            })

        card = {
            'contentType': 'application/vnd.microsoft.card.adaptive',
            'content': {
                'type': 'AdaptiveCard',
                '$schema': 'http://adaptivecards.io/schemas/adaptive-card.json',
                'version': '1.4',
                'body': body,
            },
        }

        return self._post_activity(ref, {
            'type': 'message',
            'from': {'id': ref.bot_id, 'name': ref.bot_name},
            'conversation': {'id': ref.conversation_id},
            'attachments': [card],
        })

    def send_confirmation_card(
        self,
        session_key: str,
        title: str,
        summary: str,
        image_url: str = '',
    ) -> bool:
        """Send a confirmation card with optional report preview image."""
        ref = self.get_reference(session_key)
        if not ref:
            return False

        body: List[Dict[str, Any]] = [
            {
                'type': 'TextBlock',
                'text': title,
                'weight': 'bolder',
                'size': 'medium',
            },
            {
                'type': 'TextBlock',
                'text': summary,
                'wrap': True,
            },
        ]
        if image_url:
            body.append({
                'type': 'Image',
                'url': image_url,
                'size': 'stretch',
                'altText': 'Report preview',
            })

        body.append({
            'type': 'TextBlock',
            'text': 'Would you like to make any changes?',
            'wrap': True,
            'spacing': 'medium',
        })

        card = {
            'contentType': 'application/vnd.microsoft.card.adaptive',
            'content': {
                'type': 'AdaptiveCard',
                '$schema': 'http://adaptivecards.io/schemas/adaptive-card.json',
                'version': '1.4',
                'body': body,
            },
        }

        return self._post_activity(ref, {
            'type': 'message',
            'from': {'id': ref.bot_id, 'name': ref.bot_name},
            'conversation': {'id': ref.conversation_id},
            'attachments': [card],
        })

    def _post_activity(self, ref: ConversationReference, activity: Dict[str, Any]) -> bool:
        """POST an activity to the Bot Framework connector."""
        token = self._get_token(ref.bot_id)
        if not token:
            logger.warning('Cannot get token for proactive message')
            return False

        url = f'{ref.service_url}/v3/conversations/{ref.conversation_id}/activities'
        try:
            resp = requests.post(
                url,
                json=activity,
                headers={
                    'Authorization': f'Bearer {token}',
                    'Content-Type': 'application/json',
                },
                timeout=30,
            )
            if resp.ok:
                return True
            logger.warning(
                'Proactive message failed: %s %s',
                resp.status_code, resp.text[:200],
            )
            return False
        except Exception as exc:
            logger.error('Proactive message error: %s', exc)
            return False
