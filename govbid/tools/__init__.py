"""Agent tools.

* ``govbid.tools.framework``  typed ``Tool`` / ``RunContext`` and the error contract
* ``govbid.tools.catalog``    every tool that exists (narrow, typed, bound to the run)
* ``govbid.tools.registry``   which agent gets which tools (``AGENT_TOOLS``)

The ``*_tools`` modules (``pdf_tools``, ``embed_tools``, ``pricing_tools``, ``assembly_tools``)
are lower-level helpers that the catalog wraps; agents are never given them directly.
"""

from govbid.tools.registry import AGENT_TOOLS, build_toolset, tools_for

__all__ = ["AGENT_TOOLS", "build_toolset", "tools_for"]
