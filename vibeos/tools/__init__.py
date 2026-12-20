"""Single tool registry: read-only tools + confirm-before-run action tools."""
from .actions import ACTION_SCHEMAS, ACTION_TOOLS
from .readonly import READONLY_SCHEMAS, READONLY_TOOLS

TOOLS = {**READONLY_TOOLS, **ACTION_TOOLS}
SCHEMAS = READONLY_SCHEMAS + ACTION_SCHEMAS
