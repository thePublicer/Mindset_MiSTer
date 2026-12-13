import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


async def reset_dut(dut):
    dut.reset.value = 1
    dut.sasi_en.value = 1
    dut.module_id_mode.value = 0
    dut.host_rd.value = 0
    dut.host_wr.value = 0
    dut.reg_sel.value = 0
    dut.host_wdata.value = 0
    dut.img_mounted.value = 0
    dut.img_readonly.value = 0
    dut.img_size.value = 0
    dut.sd_ack.value = 0
    dut.sd_buff_addr.value = 0
    dut.sd_buff_dout.value = 0
    dut.sd_buff_wr.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.reset.value = 0
    await RisingEdge(dut.clk)


async def mount_hd(dut, size_bytes: int, readonly: bool = False):
    dut.img_size.value = size_bytes
    dut.img_readonly.value = 1 if readonly else 0
    dut.img_mounted.value = 1
    await RisingEdge(dut.clk)
    dut.img_mounted.value = 0
    await RisingEdge(dut.clk)


async def host_read(dut, reg_sel: int) -> int:
    dut.reg_sel.value = reg_sel
    dut.host_rd.value = 1
    await RisingEdge(dut.clk)
    val = int(dut.host_rdata.value)
    dut.host_rd.value = 0
    await RisingEdge(dut.clk)
    return val


async def host_write(dut, reg_sel: int, data: int):
    dut.reg_sel.value = reg_sel
    dut.host_wdata.value = data & 0xFF
    dut.host_wr.value = 1
    await RisingEdge(dut.clk)
    dut.host_wr.value = 0
    await RisingEdge(dut.clk)


async def service_sd_once(dut, disk: bytearray):
    """Wait for sd_rd or sd_wr and service one 512-byte sector transfer."""
    for _ in range(64):
        if int(dut.sd_rd.value) or int(dut.sd_wr.value):
            break
        await RisingEdge(dut.clk)
    is_wr = int(dut.sd_wr.value) != 0
    assert is_wr or int(dut.sd_rd.value) != 0, "Expected sd_rd or sd_wr"
    lba = int(dut.sd_lba.value)
    base = lba * 512
    dut.sd_ack.value = 1
    await RisingEdge(dut.clk)
    if not is_wr:
        for i in range(512):
            dut.sd_buff_addr.value = i
            dut.sd_buff_dout.value = disk[base + i]
            dut.sd_buff_wr.value = 1
            await RisingEdge(dut.clk)
        dut.sd_buff_wr.value = 0
    else:
        for i in range(512):
            dut.sd_buff_addr.value = i
            await RisingEdge(dut.clk)
            await RisingEdge(dut.clk)
            disk[base + i] = int(dut.sd_buff_din.value)
    dut.sd_ack.value = 0
    await RisingEdge(dut.clk)


async def wait_req(dut, max_polls: int = 16) -> int:
    for _ in range(max_polls):
        st = await host_read(dut, 1)
        if (st & 0x80) == 0:
            return st
    raise AssertionError(f"Timed out waiting for *REQ=0, last status=0x{st:02X}")


async def send_cdb(dut, cdb: bytes, target_mask: int = 0x01):
    assert len(cdb) == 6
    await host_write(dut, 2, target_mask)
    for b in cdb:
        st = await wait_req(dut)
        assert (st & 0x90) == 0x00, f"Expected *REQ=0, *C/D=0 during CDB, got 0x{st:02X}"
        await host_write(dut, 3, b)


async def read_status_msg(dut) -> tuple[int, int]:
    st = await wait_req(dut)
    assert (st & 0x90) == 0x00, f"Expected *REQ=0, *C/D=0 for status, got 0x{st:02X}"
    status = await host_read(dut, 3)
    st2 = await wait_req(dut)
    assert (st2 & 0x90) == 0x00, f"Expected *REQ=0, *C/D=0 for msg, got 0x{st2:02X}"
    msg = await host_read(dut, 3)
    return status, msg


@cocotb.test()
async def test_sasi_id_geometry_and_diagnostics(dut):
    """Verify Module ID 0xEF, DIP switch geometry auto-detect, LUN 0/1 probe, Init, and Sector Buffer."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_dut(dut)

    # Unmounted -> Module ID reads 0x00
    dut.module_id_mode.value = 1
    assert await host_read(dut, 0) == 0x00

    # Mount 10 MB ST-412 (306x4x17x512 = 10,653,696 B) -> ID 0xEF, DIP 0x7F (Type 0)
    await mount_hd(dut, 306 * 4 * 17 * 512)
    assert await host_read(dut, 0) == 0xEF
    dut.module_id_mode.value = 0
    assert await host_read(dut, 2) == 0x7F

    # Mount 20 MB Microscience HH-725 (612x4x17x512 = 21,307,392 B) -> DIP 0x5F (Type 2)
    await mount_hd(dut, 612 * 4 * 17 * 512)
    assert await host_read(dut, 2) == 0x5F

    # Mount 57 MB (841x8x17x512) -> DIP 0x4F (Type 3)
    await mount_hd(dut, 841 * 8 * 17 * 512)
    assert await host_read(dut, 2) == 0x4F

    # Controller Internal Diagnostic (0xE4) & RAM Diagnostic (0xE0)
    for op in (0xE4, 0xE0):
        await send_cdb(dut, bytes([op, 0, 0, 0, 0, 0]))
        assert await read_status_msg(dut) == (0x00, 0x00)

    # Initialize Drive Characteristics (0x0C + 8 param bytes)
    await send_cdb(dut, bytes([0x0C, 0, 0, 0, 0, 0]))
    for i in range(8):
        st = await wait_req(dut)
        assert (st & 0x80) == 0x00
        await host_write(dut, 3, 0x0B)
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Exact 1410SAME.EXE ("Disk INT-13 Trap For Xebec Firmware Prom Installed") sequence:
    # 1) Wait for Status bit 6 (0x40), 2) write 0x01 to Data (+0x30) then Select (+0x20),
    # 3) stream 14 bytes (0x0C CDB + 8-byte 613-cyl drive table), 4) read Status/Msg == (0, 0)
    assert (await host_read(dut, 1) & 0x40) == 0x40
    await host_write(dut, 3, 0x01)
    await host_write(dut, 2, 0x01)
    same_14_bytes = bytes([0x0C, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x81, 0x04, 0x02, 0x81, 0x02, 0x81, 0x0B])
    for b in same_14_bytes:
        assert (await wait_req(dut) & 0x80) == 0x00
        await host_write(dut, 3, b)
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Test Drive Ready (0x00): LUN 0 OK, LUN 1 -> CHECK CONDITION + Sense 0x04
    await send_cdb(dut, bytes([0x00, 0x00, 0, 0, 0, 0]))
    assert await read_status_msg(dut) == (0x00, 0x00)

    await send_cdb(dut, bytes([0x00, 0x20, 0, 0, 0, 0]))
    assert await read_status_msg(dut) == (0x02, 0x00)

    # Request Sense (0x03) -> 4 bytes starting with 0x04 (Drive Not Ready)
    await send_cdb(dut, bytes([0x03, 0x20, 0, 0, 0, 0]))
    sense = []
    for _ in range(4):
        assert (await wait_req(dut) & 0x80) == 0x00
        sense.append(await host_read(dut, 3))
    assert sense[0] == 0x04 and (sense[1] >> 5) == 1, f"Unexpected sense: {sense}"
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Target 1 Select (0x02) must stay IDLE (*REQ=1)
    await host_write(dut, 2, 0x02)
    assert (await host_read(dut, 1) & 0x80) == 0x80

    # Write Sector Buffer (0x0F) + Read Sector Buffer (0x10)
    await send_cdb(dut, bytes([0x0F, 0, 0, 0, 0, 0]))
    assert (await wait_req(dut) & 0x90) == 0x10
    for i in range(512):
        await host_write(dut, 3, (i * 3 + 7) & 0xFF)
    assert await read_status_msg(dut) == (0x00, 0x00)

    await send_cdb(dut, bytes([0x10, 0, 0, 0, 0, 0]))
    assert (await wait_req(dut) & 0x90) == 0x10
    for i in range(512):
        got = await host_read(dut, 3)
        assert got == ((i * 3 + 7) & 0xFF), f"Buffer byte {i}: got {got}"
    assert await read_status_msg(dut) == (0x00, 0x00)


@cocotb.test()
async def test_sasi_multi_sector_read_write_and_errors(dut):
    """Verify multi-sector Read (0x08), Write (0x0A), Read Long (0xE5), LBA bounds, and Read-Only fault."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_dut(dut)

    disk = bytearray(16 * 512)
    for s in range(16):
        for i in range(512):
            disk[s * 512 + i] = ((s * 37) ^ i) & 0xFF
    await mount_hd(dut, len(disk), readonly=False)

    # Multi-sector Read (0x08): LBA=2, count=2
    await send_cdb(dut, bytes([0x08, 0x00, 0x00, 0x02, 0x02, 0x00]))
    for sec in (2, 3):
        await service_sd_once(dut, disk)
        st = await wait_req(dut)
        assert (st & 0x90) == 0x10, f"Expected Data phase, got 0x{st:02X}"
        for i in range(512):
            got = await host_read(dut, 3)
            exp = ((sec * 37) ^ i) & 0xFF
            assert got == exp, f"LBA {sec} byte {i}: got 0x{got:02X}, exp 0x{exp:02X}"
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Multi-sector Write (0x0A): LBA=4, count=2
    await send_cdb(dut, bytes([0x0A, 0x00, 0x00, 0x04, 0x02, 0x00]))
    for sec in (4, 5):
        st = await wait_req(dut)
        assert (st & 0x90) == 0x10
        for i in range(512):
            await host_write(dut, 3, (0xA0 + sec + i) & 0xFF)
        await service_sd_once(dut, disk)
    assert await read_status_msg(dut) == (0x00, 0x00)

    for sec in (4, 5):
        for i in range(512):
            assert disk[sec * 512 + i] == ((0xA0 + sec + i) & 0xFF)

    # Read Long (0xE5): LBA=4, count=1 -> 512 data + 4 ECC (0x00) bytes
    await send_cdb(dut, bytes([0xE5, 0x00, 0x00, 0x04, 0x01, 0x00]))
    await service_sd_once(dut, disk)
    assert (await wait_req(dut) & 0x90) == 0x10
    long_bytes = [await host_read(dut, 3) for _ in range(516)]
    assert long_bytes[:512] == list(disk[4 * 512 : 5 * 512])
    assert long_bytes[512:] == [0, 0, 0, 0]
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Out-of-bounds LBA (LBA=20 >= 16) -> Status 0x02 + Sense 0x21
    await send_cdb(dut, bytes([0x08, 0x00, 0x00, 20, 0x01, 0x00]))
    assert await read_status_msg(dut) == (0x02, 0x00)
    await send_cdb(dut, bytes([0x03, 0x00, 0, 0, 0, 0]))
    sense = [await host_read(dut, 3) for _ in range(4)]
    assert sense[0] == 0x21 and sense[3] == 20
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Check Track Format (0x05) on valid LBA=4 -> GOOD
    await send_cdb(dut, bytes([0x05, 0x00, 0x00, 0x04, 0x00, 0x00]))
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Assign Alternate Track (0x0E, Xebec 104683D) -> 3-byte Data-Out then GOOD
    await send_cdb(dut, bytes([0x0E, 0x00, 0x00, 0x04, 0x00, 0x00]))
    assert (await wait_req(dut) & 0x90) == 0x10
    for b in (0x00, 0x00, 0x08):
        await host_write(dut, 3, b)
    assert await read_status_msg(dut) == (0x00, 0x00)

    # Remount Read-Only -> Write (0x0A) and Assign Alternate Track (0x0E) return Sense 0x03
    await mount_hd(dut, len(disk), readonly=True)
    await send_cdb(dut, bytes([0x0A, 0x00, 0x00, 0x00, 0x01, 0x00]))
    assert await read_status_msg(dut) == (0x02, 0x00)
    await send_cdb(dut, bytes([0x03, 0x00, 0, 0, 0, 0]))
    sense = [await host_read(dut, 3) for _ in range(4)]
    assert sense[0] == 0x03
    assert await read_status_msg(dut) == (0x00, 0x00)

    await send_cdb(dut, bytes([0x0E, 0x00, 0x00, 0x04, 0x00, 0x00]))
    assert await read_status_msg(dut) == (0x02, 0x00)
    await send_cdb(dut, bytes([0x03, 0x00, 0, 0, 0, 0]))
    sense = [await host_read(dut, 3) for _ in range(4)]
    assert sense[0] == 0x03
    assert await read_status_msg(dut) == (0x00, 0x00)
