"""Union of the per-platform sections in a package TOML document."""

from equip.spec.darwin import DarwinSpec
from equip.spec.linux import LinuxSpec
from equip.spec.windows import WindowsSpec

PlatformSpec = DarwinSpec | LinuxSpec | WindowsSpec
