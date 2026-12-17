"""Use the schema and exception types provided by each Home Assistant version."""

from typing import TYPE_CHECKING

from homeassistant.helpers import update_coordinator

# Current HA aliases voluptuous to probatio at startup. Use the runtime
# alias on both baselines and the current schema definitions for mypy.
if TYPE_CHECKING:
    import probatio as vol
else:
    import voluptuous as vol

# Older coordinators report connection failures as ordinary update failures.
UnreachableError: type[update_coordinator.UpdateFailed] = getattr(
    update_coordinator, "UpdateFailedUnreachable", update_coordinator.UpdateFailed
)

__all__ = ["UnreachableError", "vol"]
