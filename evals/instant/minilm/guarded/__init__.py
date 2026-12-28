"""Deterministic multilingual veto rules for the offline MiniLM twelve-class experiment."""

from .rules import is_vetoed, veto_reason

__all__ = ["is_vetoed", "veto_reason"]
