"""OpenDL — download manager for humans and AI agents (pure-stdlib Python core)."""
import logging

__version__ = "0.1.2"
__all__ = ["__version__"]

logging.getLogger("opendl").addHandler(logging.NullHandler())
