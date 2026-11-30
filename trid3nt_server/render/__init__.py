"""Emission: the session's pipeline state and the one seam a client-bound layer crosses.

Importing this package registers the map as a display backend, so a fetched input reaches the session's map."""
from trid3nt.render import display as _display
from trid3nt.render import map_display as _map_display

_display.register_backend("map", _map_display.backend)
