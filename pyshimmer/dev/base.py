# pyshimmer - API for Shimmer sensor devices
# Copyright (C) 2023  Lukas Magel

# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.

# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.

# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <https://www.gnu.org/licenses/>.
from __future__ import annotations

from enum import IntEnum

DEFAULT_BAUDRATE = 115200


class StatusFlag(IntEnum):
    DOCKED = 1 << 0
    SENSING = 1 << 1
    RTC_SET = 1 << 2
    LOGGING = 1 << 3
    STREAMING = 1 << 4
    SD_PRESENT = 1 << 5
    SD_ERROR = 1 << 6
    RED_LED = 1 << 7
    # Introduced with recent Shimmer3R firmware versions
    USB_PLUGGED = 1 << 8

    @classmethod
    def from_bitfield(cls, v: int) -> set[StatusFlag]:
        flags = set()
        for flag in cls:
            if v & flag != 0x0:
                flags.add(flag)

        return flags
