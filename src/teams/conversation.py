"""Conversation history and user preference management.

Handles persistence of:
- Chat message history (user + assistant turns)
- Compact action summaries (tool calls and results)
- Per-user preferences (e.g. show/hide technical IDs)

All state is stored in the session store (file-backed JSON)
and the per-user preference store.
"""

from typing import Any, Dict, List

from src.teams.session_store import SessionStore, UserPreferenceStore

# Maximum conversation-history messages kept per session.
# Each turn is two messages (user + assistant), so 100 = ~50 turns.
_MAX_HISTORY = 100

# Maximum compact action summaries kept per session.
# These give the LLM a compressed log of tool calls across the conversation.
_MAX_ACTION_SUMMARIES = 30


class ConversationManager:
    """Manages conversation history, action summaries, and user preferences.

    Provides a clean interface for reading/writing session-scoped
    conversation state without leaking session store details into
    the routing or service layers.
    """

    def __init__(self, sessions: SessionStore, preferences: UserPreferenceStore):
        self._sessions = sessions
        self._preferences = preferences

    # -- conversation history ------------------------------------------------

    def get_history(self, session_key: str) -> List[Dict[str, str]]:
        """Return the full conversation history for a session.

        Returns a list of ``{"role": "user"|"assistant", "content": "..."}``
        dicts, newest last.  Capped at ``_MAX_HISTORY`` entries.
        """
        session = self._sessions.get(session_key) or {}
        return list(session.get('conversation_history', []))

    def save_turn(self, session_key: str, user_text: str, assistant_text: str) -> None:
        """Append a user+assistant turn to the conversation history.

        Trims the history to ``_MAX_HISTORY`` messages so the session
        store doesn't grow unbounded.
        """
        session = self._sessions.get(session_key) or {}
        history: list = session.get('conversation_history', [])
        history.append({"role": "user", "content": user_text})
        history.append({"role": "assistant", "content": assistant_text})
        session['conversation_history'] = history[-_MAX_HISTORY:]
        self._sessions.set(session_key, session)

    # -- action summaries ----------------------------------------------------

    def save_action_summary(self, session_key: str, action: str, detail: str) -> None:
        """Store a compact one-line summary of a tool call.

        Format: ``[action_name] brief description of what happened``

        These are injected into the LLM system prompt so it can
        recall what happened earlier in the session, even if those
        messages fell out of the conversation-history window.
        """
        session = self._sessions.get(session_key) or {}
        summaries: list = session.get('action_summaries', [])
        summaries.append(f"[{action}] {detail}")
        session['action_summaries'] = summaries[-_MAX_ACTION_SUMMARIES:]
        self._sessions.set(session_key, session)

    def get_action_summaries(self, session_key: str) -> List[str]:
        """Return all stored action summaries for a session (oldest first)."""
        session = self._sessions.get(session_key) or {}
        return list(session.get('action_summaries', []))

    # -- user preferences ----------------------------------------------------

    def get_show_ids(self, session_key: str, user_id: str) -> bool:
        """Check whether the user wants technical IDs shown in responses.

        Checks per-user persistent store first, falls back to the
        session-level preference.
        """
        if user_id:
            pref = self._preferences.get(user_id, 'show_ids')
            if pref is not None:
                return bool(pref)
        session = self._sessions.get(session_key) or {}
        return bool((session.get('preferences') or {}).get('show_ids', False))

    def set_show_ids(self, session_key: str, user_id: str, enabled: bool) -> None:
        """Save the show-IDs preference both per-session and per-user."""
        session = self._sessions.get(session_key) or {}
        prefs = session.setdefault('preferences', {})
        prefs['show_ids'] = enabled
        self._sessions.set(session_key, session)

        if user_id:
            self._preferences.set(user_id, 'show_ids', enabled)
