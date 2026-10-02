"""DocMaster — Document Intelligence Appliance.

Single source of truth for the DocMaster application package. All services
(dm-core, dm-flux, dm-mind, dm-bridge, dm-sentinel, dm-vault, dm-insights)
import from this package.

Product name is DocMaster. API namespace is /dm/. All timestamps are UTC.
"""

__all__ = ["__version__", "BUILD", "NODE"]

# Overridden at runtime from the DM_VERSION / DM_BUILD / DM_NODE environment
# variables (see docmaster.config). Hardcoded fallbacks only.
__version__ = "1.0.0"
BUILD = "dev"
NODE = "docmaster-node-01"
