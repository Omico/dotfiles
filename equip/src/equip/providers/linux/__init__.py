"""Linux native package manager, direct .deb/.rpm, and script installer providers."""

from equip.providers.linux.apt import AptProvider
from equip.providers.linux.deb import DebProvider
from equip.providers.linux.dnf import DnfProvider
from equip.providers.linux.rpm import RpmProvider
from equip.providers.linux.script import ScriptProvider
from equip.providers.linux.snap import SnapProvider

__all__ = [
    "AptProvider",
    "DebProvider",
    "DnfProvider",
    "RpmProvider",
    "ScriptProvider",
    "SnapProvider",
]
