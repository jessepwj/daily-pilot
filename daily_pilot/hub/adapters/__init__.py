"""Desktop AI app adapters for Daily Pilot AI Hub."""

from daily_pilot.hub.adapters.antigravity import AntigravityAdapter
from daily_pilot.hub.adapters.any_app import AnyAppAdapter
from daily_pilot.hub.adapters.claude import ClaudeAdapter
from daily_pilot.hub.adapters.codex import CodexAdapter
from daily_pilot.hub.adapters.gemini import GeminiAdapter

__all__ = ["AntigravityAdapter", "AnyAppAdapter", "ClaudeAdapter", "CodexAdapter", "GeminiAdapter"]
