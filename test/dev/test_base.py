from pyshimmer import StatusFlag


class TestStatusFlag:

    def test_from_bitfield(self):
        r = StatusFlag.from_bitfield(0x00)
        assert r == set()

        r = StatusFlag.from_bitfield(0xFFFF)
        assert r == set(StatusFlag)

        r = StatusFlag.from_bitfield(0x01)
        assert r == {StatusFlag.STATUS_DOCKED}

        r = StatusFlag.from_bitfield(0x0100)
        assert r == {StatusFlag.STATUS_USB_PLUGGED}
