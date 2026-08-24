"""
GovBid AI agent classes.

Uses lazy imports via ``__getattr__`` to avoid circular dependencies
between agents, orchestrator, and tools modules.
"""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from govbid.agents.architecture import ArchitectureAgent as ArchitectureAgent
    from govbid.agents.compliance import ComplianceAgent as ComplianceAgent
    from govbid.agents.copilot import CopilotAgent as CopilotAgent
    from govbid.agents.writer import WriterAgent as WriterAgent

# Lazy-loaded agent registry: class name -> (module path, class name)
_AGENT_MAP: dict[str, tuple[str, str]] = {
    "IngestionAgent": ("govbid.agents.ingestion", "IngestionAgent"),
    "AwardIntelAgent": ("govbid.agents.award_intel", "AwardIntelAgent"),
    "QualificationAgent": ("govbid.agents.qualification", "QualificationAgent"),
    "DecomposerAgent": ("govbid.agents.decomposer", "DecomposerAgent"),
    "PricingAgent": ("govbid.agents.pricing", "PricingAgent"),
    "ArchitectureAgent": ("govbid.agents.architecture", "ArchitectureAgent"),
    "WriterAgent": ("govbid.agents.writer", "WriterAgent"),
    "ComplianceAgent": ("govbid.agents.compliance", "ComplianceAgent"),
    "CopilotAgent": ("govbid.agents.copilot", "CopilotAgent"),
}

__all__ = list(_AGENT_MAP.keys())


def __getattr__(name: str):  # noqa: N807
    if name in _AGENT_MAP:
        module_path, class_name = _AGENT_MAP[name]
        import importlib

        module = importlib.import_module(module_path)
        cls = getattr(module, class_name)
        # Cache on the module so subsequent access skips __getattr__
        globals()[name] = cls
        return cls
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
