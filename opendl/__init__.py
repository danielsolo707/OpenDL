"""OpenDL — unified terminal download manager (pure-stdlib Python)."""
import logging

__version__ = "0.1.0"
__all__ = ["__version__"]

logging.getLogger("opendl").addHandler(logging.NullHandler())
