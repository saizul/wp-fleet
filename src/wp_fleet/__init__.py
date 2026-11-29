"""wp-fleet: manage many WordPress sites from one YAML inventory over SSH + WP-CLI."""

__version__ = "0.1.0"

from wp_fleet.errors import ExitCode, FleetError, InventoryError, RemoteError
from wp_fleet.inventory import Inventory, Site, load_inventory

__all__ = [
    "ExitCode",
    "FleetError",
    "Inventory",
    "InventoryError",
    "RemoteError",
    "Site",
    "__version__",
    "load_inventory",
]
