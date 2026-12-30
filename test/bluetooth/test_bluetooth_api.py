# pyshimmer - API for Shimmer sensor devices
# Copyright (C) 2020  Lukas Magel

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

import struct
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor, Future
from typing import BinaryIO

import pytest

from pyshimmer import EChannelType, ChannelDataType, StatusFlag
from pyshimmer.bluetooth.bt_api import (
    BluetoothRequestHandler,
    CommandRefused,
    ShimmerBluetooth,
)
from pyshimmer.bluetooth.bt_commands import (
    GetDeviceNameCommand,
    SetDeviceNameCommand,
    DataPacket,
    GetStatusCommand,
    GetStringCommand,
    ResponseCommand,
)
from pyshimmer.bluetooth.bt_serial import BluetoothSerial
from pyshimmer.dev.fw_version import FirmwareVersion, FirmwareType, FirmwareCapabilities
from pyshimmer.dev.revisions import (
    HardwareVersion,
    HardwareRevision,
    RevisionRegistry,
    Shimmer3Revision,
)
from pyshimmer.test_util import PTYSerialMockCreator


class TestBluetoothRequestHandler:

    @pytest.fixture
    def mock_creator(self) -> PTYSerialMockCreator:
        mock_creator = PTYSerialMockCreator()
        mock_creator.create_mock()

        yield mock_creator

        mock_creator.close()

    @pytest.fixture(params=RevisionRegistry.ALL_REVISIONS)
    def revision(self, request) -> HardwareRevision:
        return request.param

    @pytest.fixture(params=[FirmwareVersion(0, 5, 0), FirmwareVersion(1, 0, 25)])
    def fw_version(self, request) -> FirmwareVersion:
        return request.param

    @pytest.fixture
    def fw_caps(
        self, revision: HardwareRevision, fw_version: FirmwareVersion
    ) -> FirmwareCapabilities:
        return FirmwareCapabilities(revision, FirmwareType.LogAndStream, fw_version)

    @pytest.fixture
    def mock_serial(self, mock_creator: PTYSerialMockCreator) -> BluetoothSerial:
        bt_serial = BluetoothSerial(mock_creator.slave_serial)
        return bt_serial

    @pytest.fixture
    def sot(
        self,
        mock_serial: BluetoothSerial,
        revision: HardwareRevision,
        fw_caps: FirmwareCapabilities,
    ) -> BluetoothRequestHandler:
        handler = BluetoothRequestHandler(mock_serial, revision, fw_caps)
        return handler

    def test_stream_types(self, sot: BluetoothRequestHandler):
        assert sot.stream_types == []

        sot.stream_types = [
            (EChannelType.TIMESTAMP, ChannelDataType(4, signed=False, le=True))
        ]
        assert len(sot.stream_types) == 1
        assert sot.stream_types[0][0] == EChannelType.TIMESTAMP

    def test_revision(self, sot: BluetoothRequestHandler, revision: HardwareRevision):
        assert sot.hardware_revision is revision
        new_revision = Shimmer3Revision()

        sot.hardware_revision = new_revision
        assert sot.hardware_revision is new_revision

    def test_add_remove_stream_cb(self, sot: BluetoothRequestHandler):
        def cb(_):
            pass

        sot.add_stream_callback(cb)
        sot.remove_stream_callback(cb)

    def test_add_remove_status_cb(self, sot: BluetoothRequestHandler):
        def cb(_):
            pass

        sot.add_status_callback(cb)
        sot.remove_status_callback(cb)

    def test_enque_command(
        self,
        mock_creator: PTYSerialMockCreator,
        sot: BluetoothRequestHandler,
        revision: HardwareRevision,
    ):
        cmd = GetDeviceNameCommand(revision)
        compl, resp = sot.queue_command(cmd)

        assert compl.has_completed() is False
        assert resp.has_result() is False

        r = mock_creator.read_from_master(1)
        assert r == b"\x7b"

        mock_creator.write_to_master(b"\xff")
        sot.process_single_input_event()

        assert compl.has_completed() is True
        assert resp.has_result() is False

        mock_creator.write_to_master(b"\x7a\x05\x53\x5f\x50\x50\x47")
        sot.process_single_input_event()

        assert resp.has_result() is True
        assert resp.get_result() == "S_PPG"

    def test_enqueue_multibyte(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):
        cmd = GetStringCommand(revision, 0x10, b"\x0a\x0b")
        compl, resp = sot.queue_command(cmd)

        r = mock_creator.read_from_master(1)
        assert r == b"\x10"

        mock_creator.write_to_master(b"\xff")
        sot.process_single_input_event()

        mock_creator.write_to_master(b"\x0a\x0b\x02ab")
        sot.process_single_input_event()

        assert compl.has_completed() is True
        assert resp.has_result() is True
        assert resp.get_result() == "ab"

    def test_enqueue_multiple_commands(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):
        cmd1 = GetDeviceNameCommand(revision)
        cmd2 = GetStatusCommand(revision)

        compl1, resp1 = sot.queue_command(cmd1)
        compl2, resp2 = sot.queue_command(cmd2)

        r = mock_creator.read_from_master(2)
        assert r == b"\x7b\x72"

        mock_creator.write_to_master(b"\xff\x7a\x05\x53\x5f\x50\x50\x47")
        mock_creator.write_to_master(b"\xff\x8a\x71\x21")

        sot.process_single_input_event()
        assert compl1.has_completed() is True

        sot.process_single_input_event()
        assert resp1.has_result() is True
        assert resp1.get_result() == "S_PPG"

        sot.process_single_input_event()
        assert compl2.has_completed() is True

        sot.process_single_input_event()
        assert resp2.has_result() is True
        assert resp2.get_result() == {StatusFlag.DOCKED, StatusFlag.SD_PRESENT}

    def test_enqueue_command_refused(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):
        cmd = GetDeviceNameCommand(revision)
        compl, resp = sot.queue_command(cmd)

        r = mock_creator.read_from_master(1)
        assert r == b"\x7b"

        # The device refuses the command instead of acknowledging it
        mock_creator.write_to_master(b"\xfe")
        sot.process_single_input_event()

        # The request is finished, but it did not succeed, and no response for it
        # will ever arrive
        assert compl.has_completed() is True
        assert compl.was_refused() is True
        assert resp.has_result() is True
        assert resp.was_refused() is True
        assert resp.get_result() is None

        with pytest.raises(CommandRefused):
            compl.wait()
        with pytest.raises(CommandRefused):
            resp.wait()

    def test_enqueue_refused_then_next_command_still_runs(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):
        cmd1 = GetDeviceNameCommand(revision)
        cmd2 = GetDeviceNameCommand(revision)

        compl1, resp1 = sot.queue_command(cmd1)
        compl2, resp2 = sot.queue_command(cmd2)

        r = mock_creator.read_from_master(2)
        assert r == b"\x7b\x7b"

        # The first is refused, the second acknowledged and answered
        mock_creator.write_to_master(b"\xfe")
        mock_creator.write_to_master(b"\xff\x7a\x05\x53\x5f\x50\x50\x47")

        sot.process_single_input_event()
        assert compl1.was_refused() is True

        sot.process_single_input_event()
        assert compl2.has_completed() is True
        assert compl2.was_refused() is False

        sot.process_single_input_event()
        assert resp2.has_result() is True
        assert resp2.get_result() == "S_PPG"

    def test_queue_command_no_resp(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):
        cmd = SetDeviceNameCommand(revision, "S_PPG")
        compl, resp = sot.queue_command(cmd)

        assert compl.has_completed() is False
        assert resp is None

        r = mock_creator.read_from_master(7)
        assert r == b"\x79\x05S_PPG"

        mock_creator.write_to_master(b"\xff")
        sot.process_single_input_event()
        assert compl.has_completed() is True

    def test_queue_unknown_instream(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):
        class InStreamCommand(ResponseCommand):

            def __init__(self):
                super().__init__(revision, b"\x8a\x42")

            def send(self, ser: BluetoothSerial) -> None:
                ser.write(b"\x42")

            def receive(self, ser: BluetoothSerial) -> any:
                return ser.read_response(b"\x8a\x42")

        compl, resp = sot.queue_command(InStreamCommand())

        r = mock_creator.read_from_master(1)
        assert r == b"\x42"

        mock_creator.write_to_master(b"\xff\x8a\x42")
        sot.process_single_input_event()
        assert compl.has_completed() is True

        sot.process_single_input_event()
        assert resp.has_result() is True

    def test_get_status_command(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):

        cmd = GetStatusCommand(revision)
        compl, resp = sot.queue_command(cmd)

        assert compl.has_completed() is False
        assert resp.has_result() is False

        r = mock_creator.read_from_master(1)
        assert r == b"\x72"

        mock_creator.write_to_master(b"\xff\x8a\x71\x21")
        sot.process_single_input_event()
        assert compl.has_completed() is True
        assert resp.has_result() is False

        sot.process_single_input_event()
        assert resp.has_result() is True
        assert resp.get_result() == {StatusFlag.DOCKED, StatusFlag.SD_PRESENT}

    @pytest.mark.parametrize("status_payload", [b"\x21", b"\x21\x00", b"\x21\x01"])
    def test_get_status_command_with_subsequent_command(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
        status_payload: bytes,
    ):
        compl1, resp1 = sot.queue_command(
            GetStatusCommand(revision, len(status_payload))
        )
        compl2, resp2 = sot.queue_command(GetDeviceNameCommand(revision))

        r = mock_creator.read_from_master(2)
        assert r == b"\x72\x7b"

        mock_creator.write_to_master(b"\xff\x8a\x71" + status_payload)
        mock_creator.write_to_master(b"\xff\x7a\x05\x53\x5f\x50\x50\x47")

        sot.process_single_input_event()
        sot.process_single_input_event()
        assert compl1.has_completed()

        expected_status_int = int.from_bytes(status_payload, "little")
        expected_flags = StatusFlag.from_bitfield(expected_status_int)
        assert resp1.get_result() == expected_flags

        # The whole status was read, so the next reply is still intact
        sot.process_single_input_event()
        assert compl2.has_completed() is True

        sot.process_single_input_event()
        assert resp2.get_result() == "S_PPG"

    def test_incorrect_resp_code_fail(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):

        cmd = GetDeviceNameCommand(revision)
        _ = sot.queue_command(cmd)

        # Another command's response code. Not a byte the handler dispatches on by
        # itself, such as 0xFE for a NACK, or the mismatch is never reached
        mock_creator.write_to_master(b"\xff\x7d")
        sot.process_single_input_event()

        with pytest.raises(ValueError):
            sot.process_single_input_event()

    def test_data_packet(
        self,
        mock_creator: PTYSerialMockCreator,
        sot: BluetoothRequestHandler,
        revision: HardwareRevision,
    ):
        results: list[DataPacket] = []

        data_pkt_1 = b"\x00\xde\xd0\xb2\x26\x07"
        data_pkt_2 = b"\x00\x1e\xd1\xb2\xfc\x06"

        ch_types = [EChannelType.TIMESTAMP, EChannelType.INTERNAL_ADC_A1]
        sot.stream_types = [(c, revision.get_channel_dtype(c)) for c in ch_types]
        sot.add_stream_callback(results.append)

        mock_creator.write_to_master(data_pkt_1)
        mock_creator.write_to_master(data_pkt_2)

        sot.process_single_input_event()
        assert len(results) == 1
        pkt = results[0]

        assert pkt.channels == ch_types
        assert pkt[EChannelType.TIMESTAMP] == 0xB2D0DE
        assert pkt[EChannelType.INTERNAL_ADC_A1] == 0x0726

        sot.process_single_input_event()
        assert len(results) == 2
        pkt = results[1]

        assert pkt.channels == ch_types
        assert pkt[EChannelType.TIMESTAMP] == 0xB2D11E
        assert pkt[EChannelType.INTERNAL_ADC_A1] == 0x06FC

    def test_get_status_response_wo_request(
        self,
        mock_creator: PTYSerialMockCreator,
        sot: BluetoothRequestHandler,
        fw_caps: FirmwareCapabilities,
    ):
        status_resp: list[set[StatusFlag]] = []

        if fw_caps.status_byte_count == 1:
            packets = [
                b"\x8a\x71\x20",
                b"\x8a\x71\x21",
            ]
            expected = [
                {StatusFlag.SD_PRESENT},
                {StatusFlag.DOCKED, StatusFlag.SD_PRESENT},
            ]
        elif fw_caps.status_byte_count == 2:
            packets = [
                b"\x8a\x71\x20\x01",
                b"\x8a\x71\x21\x01",
            ]
            expected = [
                {StatusFlag.SD_PRESENT, StatusFlag.USB_PLUGGED},
                {StatusFlag.DOCKED, StatusFlag.SD_PRESENT, StatusFlag.USB_PLUGGED},
            ]
        else:
            raise

        sot.add_status_callback(status_resp.append)

        for pkt in packets:
            mock_creator.write_to_master(pkt)

        sot.process_single_input_event()
        assert len(status_resp) == 1
        assert status_resp[0] == expected[0]

        sot.process_single_input_event()
        assert len(status_resp) == 2
        assert status_resp[1] == expected[1]

    @pytest.mark.parametrize(
        "revision, fw_version, status_payload, expected",
        [
            (
                RevisionRegistry.REV_SHIMMER3,
                FirmwareVersion(1, 0, 23),
                b"\x20",
                {StatusFlag.SD_PRESENT},
            ),
            (
                RevisionRegistry.REV_SHIMMER3R,
                FirmwareVersion(1, 0, 23),
                b"\x20",
                {StatusFlag.SD_PRESENT},
            ),
            (
                RevisionRegistry.REV_SHIMMER3,
                FirmwareVersion(1, 0, 24),
                b"\x20",
                {StatusFlag.SD_PRESENT},
            ),
            (
                RevisionRegistry.REV_SHIMMER3R,
                FirmwareVersion(1, 0, 24),
                b"\x20\x01",
                {StatusFlag.SD_PRESENT, StatusFlag.USB_PLUGGED},
            ),
        ],
        indirect=["revision", "fw_version"],
    )
    def test_get_status_response_in_stream(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
        status_payload: bytes,
        expected: set[StatusFlag],
    ):
        status_resp: list[set[StatusFlag]] = []
        sot.add_status_callback(status_resp.append)

        results: list[DataPacket] = []
        ch_types = [EChannelType.TIMESTAMP, EChannelType.INTERNAL_ADC_A1]
        sot.stream_types = [(c, revision.get_channel_dtype(c)) for c in ch_types]
        sot.add_stream_callback(results.append)

        # The device pushes a status in the middle of a stream of data packets
        mock_creator.write_to_master(b"\x8a\x71" + status_payload)
        mock_creator.write_to_master(b"\x00\xde\xd0\xb2\x26\x07")

        sot.process_single_input_event()
        assert len(status_resp) == 1
        assert status_resp[0] == expected

        # The whole status was read, so the data packet after it is still intact
        sot.process_single_input_event()
        assert len(results) == 1
        assert results[0][EChannelType.TIMESTAMP] == 0xB2D0DE
        assert results[0][EChannelType.INTERNAL_ADC_A1] == 0x0726

    def test_clear_queues(
        self,
        mock_creator: PTYSerialMockCreator,
        revision: HardwareRevision,
        sot: BluetoothRequestHandler,
    ):
        compl1, resp1 = sot.queue_command(GetDeviceNameCommand(revision))
        compl2, resp2 = sot.queue_command(GetDeviceNameCommand(revision))

        assert compl1.has_completed() is False
        assert resp1.has_result() is False

        # Ensure that the first command has been passed into the response queue
        mock_creator.write_to_master(b"\xff")
        sot.process_single_input_event()

        assert compl1.has_completed() is True
        assert resp1.has_result() is False

        assert compl2.has_completed() is False
        assert resp2.has_result() is False

        sot.clear_queues()

        assert compl1.has_completed() is True
        assert resp1.has_result() is True
        assert resp1.get_result() is None

        assert compl2.has_completed() is True
        assert resp2.has_result() is True
        assert resp2.get_result() is None


class IntegrationTestHelper:

    def __init__(self):
        self.executor = ThreadPoolExecutor(max_workers=1)
        self.mock_creator = PTYSerialMockCreator()
        self.sot: ShimmerBluetooth | None = None

    def submit_handler_fn(
        self, fn: Callable[[BinaryIO, ShimmerBluetooth], any]
    ) -> Future:
        return self.executor.submit(fn, self.mock_creator.master_fobj, self.sot)

    def submit_req_resp_handler(self, req_len: int, resp: bytes) -> Future:
        def master_fn(master: BinaryIO, _) -> bytes:
            req = bytes()
            while len(req) < req_len:
                req += master.read(req_len - len(req))

            master.write(resp)
            return req

        return self.submit_handler_fn(master_fn)

    def queue_initialization_data(
        self,
        version: HardwareVersion | int,
        fw_version: FirmwareVersion = FirmwareVersion(0, 11, 0),
    ) -> tuple[Future, Future]:
        # The Bluetooth API automatically requests the hardware version
        # and the firmware version upon initialization. We must provide
        # adequate values here for these requests to suceed.
        hw_version_bin = version.to_bytes(length=1, byteorder="big")
        req_future_hw = self.submit_req_resp_handler(
            req_len=1, resp=b"\xff\x25" + hw_version_bin
        )

        fw_version_bin = struct.pack(
            "<HHBB",
            FirmwareType.LogAndStream,
            fw_version.major,
            fw_version.minor,
            fw_version.rel,
        )
        req_future_fw = self.submit_req_resp_handler(
            req_len=1, resp=b"\xff\x2f" + fw_version_bin
        )

        return req_future_fw, req_future_hw

    def execute_sot_initialization(
        self, version: HardwareVersion | int = HardwareVersion.SHIMMER3
    ) -> None:

        req_future_fw, req_future_hw = self.queue_initialization_data(version)

        self.sot.initialize()

        # Check that it properly asked for the firmware version
        result = req_future_fw.result()
        assert result == b"\x2e"
        result = req_future_hw.result()
        assert result == b"\x3f"

    def setup(
        self,
        run_sot_initialize: bool = True,
        hw_version: HardwareVersion | int = HardwareVersion.SHIMMER3,
        **bt_kwargs,
    ):
        self.mock_creator.create_mock()

        self.sot = ShimmerBluetooth(self.mock_creator.slave_serial, **bt_kwargs)

        if run_sot_initialize:
            self.execute_sot_initialization(hw_version)

    def teardown(self):
        self.sot.shutdown()
        self.mock_creator.close()
        self.executor.shutdown(cancel_futures=True)


class TestShimmerBluetoothIntegration:

    @pytest.fixture
    def helper(self) -> IntegrationTestHelper:
        helper = IntegrationTestHelper()

        yield helper

        helper.teardown()

    @pytest.fixture(params=[HardwareVersion.SHIMMER3, HardwareVersion.SHIMMER3R])
    def hw_version(self, request) -> HardwareVersion:
        return request.param

    def test_properties(self, helper: IntegrationTestHelper):
        helper.setup(run_sot_initialize=True)

        assert isinstance(helper.sot.hardware_revision, Shimmer3Revision)
        assert helper.sot.hardware_version == HardwareVersion.SHIMMER3
        assert helper.sot.firmware_type == FirmwareType.LogAndStream
        assert helper.sot.firmware_version == FirmwareVersion(0, 11, 0)

    def test_custom_revision(self, helper: IntegrationTestHelper):
        custom_revision = Shimmer3Revision()

        helper.setup(
            run_sot_initialize=True,
            hw_version=HardwareVersion.SHIMMER3,
            # Set a custom revision
            revision=custom_revision,
        )

        assert helper.sot.hardware_version == HardwareVersion.SHIMMER3
        assert helper.sot.hardware_revision == custom_revision

    def test_error_if_unsupported_version(self, helper: IntegrationTestHelper):
        helper.setup(run_sot_initialize=False)

        helper.queue_initialization_data(version=HardwareVersion.SHIMMER2)

        with pytest.raises(ValueError):
            helper.sot.initialize()

    def test_context_manager(self, helper: IntegrationTestHelper):
        helper.setup(run_sot_initialize=False)

        req_future_hw = helper.submit_req_resp_handler(req_len=1, resp=b"\xff\x25\x03")
        req_future_fw = helper.submit_req_resp_handler(
            req_len=1, resp=b"\xff\x2f\x03\x00\x00\x00\x0b\x00"
        )

        with helper.sot:
            # We check that the API properly asked for the firmware version
            req_data_fw = req_future_fw.result()
            assert req_data_fw == b"\x2e"
            req_data_hw = req_future_hw.result()
            assert req_data_hw == b"\x3f"

            # It should now be in an initialized state
            assert helper.sot.initialized is True

    def test_version_and_capabilities(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(run_sot_initialize=True, hw_version=hw_version)

        assert helper.sot.initialized is True
        assert helper.sot.capabilities is not None

        assert helper.sot.capabilities.fw_type == FirmwareType.LogAndStream
        assert helper.sot.capabilities.version == FirmwareVersion(0, 11, 0)

    def test_get_sampling_rate(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(run_sot_initialize=True, hw_version=hw_version)

        ftr = helper.submit_req_resp_handler(1, b"\xff\x04\x40\x00")
        r = helper.sot.get_sampling_rate()

        assert ftr.result() == b"\x03"
        assert r == 512.0

    def test_get_data_types(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(run_sot_initialize=True, hw_version=hw_version)

        if hw_version == HardwareVersion.SHIMMER3R:
            response = b"\xff\x02\x40\x00\x02\x00\x01\x09\x00\x00\x00\x01\x01\x12"
        else:
            response = b"\xff\x02\x40\x00\x01\xff\x01\x09\x01\x01\x12"

        ftr = helper.submit_req_resp_handler(1, response)
        r = helper.sot.get_data_types()

        assert ftr.result() == b"\x01"
        assert r == [EChannelType.TIMESTAMP, EChannelType.INTERNAL_ADC_A1]

    def test_streaming(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(run_sot_initialize=True, hw_version=hw_version)

        pkts = []

        def pkt_handler(new_pkt: DataPacket) -> None:
            pkts.append(new_pkt)

        if hw_version == HardwareVersion.SHIMMER3R:
            response = b"\xff\x02\x40\x00\x02\x00\x01\x09\x00\x00\x00\x01\x01\x12"
        else:
            response = b"\xff\x02\x40\x00\x01\xff\x01\x09\x01\x01\x12"

        inquiry_ftr = helper.submit_req_resp_handler(1, response)
        start_streaming_ftr = helper.submit_req_resp_handler(1, b"\xff")
        helper.submit_req_resp_handler(0, b"\x00\x25\x13\xf4\x4a\x07")
        stop_streaming_ftr = helper.submit_req_resp_handler(1, b"\xff")

        helper.sot.add_stream_callback(pkt_handler)
        helper.sot.start_streaming()

        assert inquiry_ftr.result() == b"\x01"
        assert start_streaming_ftr.result() == b"\x07"

        helper.sot.stop_streaming()
        assert stop_streaming_ftr.result() == b"\x20"

        assert len(pkts) == 1
        pkt = pkts[0]

        assert pkt[EChannelType.TIMESTAMP] == 15995685
        assert pkt[EChannelType.INTERNAL_ADC_A1] == 1866

    def test_status_update(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(run_sot_initialize=True, hw_version=hw_version)

        pkts: list[set[StatusFlag]] = []
        helper.sot.add_status_callback(pkts.append)

        helper.submit_req_resp_handler(1, b"\x8a\x71\x20\xff\x7a\x03ABC")
        r = helper.sot.get_device_name()
        assert r == "ABC"

        assert len(pkts) == 1
        assert pkts[0] == {StatusFlag.SD_PRESENT}

    @pytest.mark.parametrize(
        "hw_version, fw_version, status_payload, expected_flags",
        [
            # A Shimmer3 sends a single status byte, whatever its firmware version
            (
                HardwareVersion.SHIMMER3,
                FirmwareVersion(1, 0, 24),
                b"\x20",
                {StatusFlag.SD_PRESENT},
            ),
            # A Shimmer3R adds the USB plugged-in state from LogAndStream v1.0.24
            (
                HardwareVersion.SHIMMER3R,
                FirmwareVersion(1, 0, 23),
                b"\x20",
                {StatusFlag.SD_PRESENT},
            ),
            (
                HardwareVersion.SHIMMER3R,
                FirmwareVersion(1, 0, 24),
                b"\x20\x00",
                {StatusFlag.SD_PRESENT},
            ),
            (
                HardwareVersion.SHIMMER3R,
                FirmwareVersion(1, 0, 24),
                b"\x20\x01",
                {StatusFlag.SD_PRESENT, StatusFlag.USB_PLUGGED},
            ),
        ],
    )
    def test_status_byte_count(
        self,
        helper: IntegrationTestHelper,
        hw_version: HardwareVersion,
        fw_version: FirmwareVersion,
        status_payload: bytes,
        expected_flags: set[StatusFlag],
    ):
        helper.setup(run_sot_initialize=False)

        helper.queue_initialization_data(hw_version, fw_version)
        # Firmware this recent supports disabling the status acknowledgment, which
        # the API does during initialization
        # For this, we push an acknowledgment to the response stream
        ack_disable_ftr = helper.submit_req_resp_handler(2, b"\xff")
        helper.sot.initialize()
        assert ack_disable_ftr.result() == b"\xa3\x00"

        status_updates = []
        helper.sot.add_status_callback(status_updates.append)
        pkts = []
        helper.sot.add_stream_callback(pkts.append)

        # The reply to a status request
        helper.submit_req_resp_handler(1, b"\xff\x8a\x71" + status_payload)
        r = helper.sot.get_status()
        assert r == expected_flags

        # A pushed status, followed by the reply to the next command
        helper.submit_req_resp_handler(
            1, b"\x8a\x71" + status_payload + b"\xff\x7a\x03ABC"
        )
        r = helper.sot.get_device_name()
        assert r == "ABC"

        assert status_updates == [expected_flags]
        # No status byte was taken for the start of a data packet
        assert pkts == []

    def test_get_firmware_version(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(run_sot_initialize=True, hw_version=hw_version)

        helper.submit_req_resp_handler(1, b"\xff\x2f\x03\x00\x01\x00\x02\x03")
        fwtype, fwver = helper.sot.get_firmware_version()

        assert fwtype == FirmwareType.LogAndStream
        assert fwver == FirmwareVersion(1, 2, 3)

    def test_get_hardware_version(self, helper: IntegrationTestHelper):
        helper.setup()

        helper.submit_req_resp_handler(1, b"\xff\x25\x03")
        hw_version = helper.sot.get_device_hardware_version()
        assert hw_version == HardwareVersion.SHIMMER3

        helper.submit_req_resp_handler(1, b"\xff\x25\x0a")
        hw_version = helper.sot.get_device_hardware_version()
        assert hw_version == HardwareVersion.SHIMMER3R

        helper.submit_req_resp_handler(1, b"\xff\x25\x04")
        hw_version = helper.sot.get_device_hardware_version()
        assert hw_version == HardwareVersion.UNKNOWN

    def test_status_ack_disable(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(run_sot_initialize=False, hw_version=hw_version)

        # Queue response for version command
        helper.submit_req_resp_handler(1, b"\xff\x25\x03")
        helper.submit_req_resp_handler(1, b"\xff\x2f\x03\x00\x00\x00\x0f\x04")

        # Queue response for disabling the status acknowledgment
        req_future = helper.submit_req_resp_handler(2, b"\xff")

        helper.sot.initialize()
        req_data = req_future.result()
        assert req_data == b"\xa3\x00"

    def test_status_ack_not_disable(
        self, helper: IntegrationTestHelper, hw_version: HardwareVersion
    ):
        helper.setup(
            run_sot_initialize=False, hw_version=hw_version, disable_status_ack=False
        )

        # Queue response for version command
        helper.submit_req_resp_handler(1, b"\xff\x25\x03")
        helper.submit_req_resp_handler(1, b"\xff\x2f\x03\x00\x00\x00\x0f\x04")
        helper.sot.initialize()
