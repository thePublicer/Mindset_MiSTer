"""Cocotb unit tests for Mindset Intel i8272A Floppy Disk Controller (rtl/i8272_fdc.sv)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


async def reset_fdc(dut):
    dut.reset.value = 1
    dut.ctrl_wr.value = 0
    dut.dma_rd.value = 0
    dut.dma_wr.value = 0
    dut.dma_cnt_wr.value = 0
    dut.irq_clr.value = 0
    dut.fifo_rd.value = 0
    dut.fifo_wr.value = 0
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


async def mount_disk(dut, drive: int, size_bytes: int, readonly: bool = False):
    dut.img_size.value = size_bytes
    dut.img_readonly.value = 1 if readonly else 0
    dut.img_mounted.value = 1 << drive
    await RisingEdge(dut.clk)
    dut.img_mounted.value = 0
    await RisingEdge(dut.clk)


async def write_ctrl(dut, val: int):
    dut.host_wdata.value = val
    dut.ctrl_wr.value = 1
    await RisingEdge(dut.clk)
    dut.ctrl_wr.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


async def write_dma_cnt(dut, val: int):
    dut.host_wdata.value = val
    dut.dma_cnt_wr.value = 1
    await RisingEdge(dut.clk)
    dut.dma_cnt_wr.value = 0


async def clear_irq(dut):
    dut.irq_clr.value = 1
    await RisingEdge(dut.clk)
    dut.irq_clr.value = 0
    await RisingEdge(dut.clk)


async def send_cmd(dut, cmd_bytes: list[int]):
    for b in cmd_bytes:
        for _ in range(50):
            msr = int(dut.msr_rdata.value)
            if (msr & 0xC0) == 0x80:  # RQM=1, DIO=0
                break
            await RisingEdge(dut.clk)
        else:
            raise AssertionError(f"Timeout waiting for RQM=1 DIO=0, MSR=0x{int(dut.msr_rdata.value):02X}")
        dut.host_wdata.value = b
        dut.fifo_wr.value = 1
        await RisingEdge(dut.clk)
        dut.fifo_wr.value = 0
        await RisingEdge(dut.clk)


async def read_result(dut, count: int) -> list[int]:
    out = []
    for _ in range(count):
        for _ in range(50):
            msr = int(dut.msr_rdata.value)
            if (msr & 0xC0) == 0xC0:  # RQM=1, DIO=1
                break
            await RisingEdge(dut.clk)
        else:
            raise AssertionError(f"Timeout waiting for result byte, MSR=0x{int(dut.msr_rdata.value):02X}")
        val = int(dut.fifo_rdata.value)
        dut.fifo_rd.value = 1
        await RisingEdge(dut.clk)
        dut.fifo_rd.value = 0
        await RisingEdge(dut.clk)
        out.append(val)
    return out


async def service_sd_once(dut, disks: list[bytearray]):
    """Check if sd_rd or sd_wr is asserted and perform 1 full 512-byte sector handshake."""
    rd = int(dut.sd_rd.value)
    wr = int(dut.sd_wr.value)
    if rd == 0 and wr == 0:
        return False

    drv = 0 if ((rd | wr) & 1) else 1
    is_wr = bool(wr & (1 << drv))
    lba = int(dut.sd_lba0.value) if drv == 0 else int(dut.sd_lba1.value)
    base = lba * 512
    img = disks[drv]

    dut.sd_ack.value = 1 << drv
    await RisingEdge(dut.clk)

    if not is_wr:
        for i in range(512):
            dut.sd_buff_addr.value = i
            dut.sd_buff_dout.value = img[base + i] if (base + i) < len(img) else 0
            dut.sd_buff_wr.value = 1
            await RisingEdge(dut.clk)
        dut.sd_buff_wr.value = 0
    else:
        for i in range(512):
            dut.sd_buff_addr.value = i
            await RisingEdge(dut.clk)
            await RisingEdge(dut.clk)
            val = int(dut.sd_buff_din0.value) if drv == 0 else int(dut.sd_buff_din1.value)
            if (base + i) < len(img):
                img[base + i] = val

    dut.sd_ack.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    return True


async def wait_fdc_int(dut, max_clks: int = 5000):
    """Wait until fdc_int asserts within max_clks clock cycles."""
    for _ in range(max_clks):
        if int(dut.fdc_int.value):
            return
        await RisingEdge(dut.clk)
    raise AssertionError("Timeout waiting for fdc_int")


@cocotb.test()
async def test_fdc_reset_seek_recal_and_status(dut):
    """Verify 0x8050 delayed reset IRQ, 4-drive SENSE INT, SEEK, RECALIBRATE, SENSE DRV, READ ID."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_fdc(dut)
    await mount_disk(dut, drive=0, size_bytes=368640, readonly=False)

    # Toggle software reset + motor A on (0x06) -> motor A LED on, IRQ NOT immediate
    await write_ctrl(dut, 0x06)
    assert int(dut.drive_led.value) == 0b01
    assert int(dut.fdc_int.value) == 0, "sw_reset must not assert fdc_int instantaneously"

    # Mimic BIOS clearing 0x805C right after pulsing reset; delayed reset IRQ must still arrive!
    await clear_irq(dut)
    await wait_fdc_int(dut)
    assert int(dut.fdc_int.value) == 1

    # Drain all 4 reset interrupts via SENSE INTERRUPT STATUS (0x08)
    for d in range(4):
        await send_cmd(dut, [0x08])
        res = await read_result(dut, 2)
        assert res == [0xC0 | d, 0x00], f"Reset sense drv {d}: got {res}"

    # 5th SENSE INTERRUPT STATUS must return 0x80 (Invalid)
    await send_cmd(dut, [0x08])
    assert await read_result(dut, 1) == [0x80]

    # Clear latched fdc_int via 0x805C
    await clear_irq(dut)
    assert int(dut.fdc_int.value) == 0

    # SEEK drive 0 to cylinder 12: drive 0 busy bit visible in MSR[0] before delayed IRQ
    await send_cmd(dut, [0x0F, 0x00, 12])
    await RisingEdge(dut.clk)
    assert (int(dut.msr_rdata.value) & 0x01) == 1, "MSR drive 0 busy bit should be set during SEEK"
    assert int(dut.fdc_int.value) == 0, "SEEK must not assert fdc_int instantaneously"
    await wait_fdc_int(dut)
    assert int(dut.fdc_int.value) == 1
    await send_cmd(dut, [0x08])
    assert await read_result(dut, 2) == [0x20, 12]
    assert (int(dut.msr_rdata.value) & 0x0F) == 0, "SENSE INT should clear drive busy bit"
    await clear_irq(dut)

    # SENSE DRIVE STATUS (0x04) at cyl 12: TRK0=0, TWO_SIDE=1, RDY=1 -> 0x28
    await send_cmd(dut, [0x04, 0x00])
    assert await read_result(dut, 1) == [0x28]
    # Drive 2 (unconnected) must report T0=0, TS=0 -> 0x22
    await send_cmd(dut, [0x04, 0x02])
    assert await read_result(dut, 1) == [0x22]

    # READ ID (0x0A) at cyl 12, head 1
    await send_cmd(dut, [0x0A, 0x04])
    await wait_fdc_int(dut)
    assert int(dut.fdc_int.value) == 1
    res = await read_result(dut, 7)
    assert res == [0x04, 0x00, 0x00, 12, 1, 1, 2], f"READ ID got {res}"
    await clear_irq(dut)

    # RECALIBRATE drive 0 -> back to cyl 0, TRK0=1 (ST3=0x38)
    await send_cmd(dut, [0x07, 0x00])
    await wait_fdc_int(dut)
    assert int(dut.fdc_int.value) == 1
    await send_cmd(dut, [0x08])
    assert await read_result(dut, 2) == [0x20, 0x00]
    await send_cmd(dut, [0x04, 0x00])
    assert await read_result(dut, 1) == [0x38]


@cocotb.test()
async def test_fdc_dma_multi_sector_read_write_and_errors(dut):
    """Verify MT multi-sector DMA read across head 0->1, DMA write commit, WP error, unmounted error."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_fdc(dut)

    # Build 360 KB (40x2x9) disk 0 with unique pattern per LBA
    disk0 = bytearray(368640)
    for lba in range(720):
        for b in range(512):
            disk0[lba * 512 + b] = ((lba * 37) + b) & 0xFF
    disk1 = bytearray(368640)
    disks = [disk0, disk1]

    await mount_disk(dut, drive=0, size_bytes=368640, readonly=False)
    await mount_disk(dut, drive=1, size_bytes=368640, readonly=True)

    # 1. SEEK drive 0 to cyl 1 and read 2 sectors with MT=1 starting at (C=1, H=0, R=9):
    #    Sector 1 -> C=1, H=0, R=9 (LBA = ((1*2+0)*9) + 8 = 26)
    #    Sector 2 -> C=1, H=1, R=1 (LBA = ((1*2+1)*9) + 0 = 27)
    await send_cmd(dut, [0x0F, 0x00, 1])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    await read_result(dut, 2)
    await clear_irq(dut)

    await write_dma_cnt(dut, 1023)  # 1024 bytes -> TC on last byte
    await send_cmd(dut, [0xC6, 0x00, 1, 0, 9, 2, 9, 0x2A, 0xFF])  # MT=1, MFM=1, READ DATA

    received = bytearray()
    for _ in range(6000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            val = int(dut.dma_rdata.value)
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
            await RisingEdge(dut.clk)
            received.append(val)
            if len(received) == 1024:
                break
        else:
            await RisingEdge(dut.clk)

    assert len(received) == 1024, f"Only received {len(received)} bytes"
    expected_bytes = disk0[26 * 512 : 28 * 512]
    assert received == expected_bytes, "Multi-track DMA read data mismatch!"

    await wait_fdc_int(dut, max_clks=100)
    assert int(dut.fdc_int.value) == 1
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 1, 1, 2, 2], f"Expected normal MT result [0,0,0,1,1,2,2], got {res}"
    await clear_irq(dut)

    # 2. RECALIBRATE drive 0 and DMA WRITE 1 sector at C=0, H=0, R=1 (LBA 0)
    await send_cmd(dut, [0x07, 0x00])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    await read_result(dut, 2)
    await clear_irq(dut)

    write_payload = bytes(((i * 13 + 0x5A) & 0xFF) for i in range(512))
    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x45, 0x00, 0, 0, 1, 2, 9, 0x2A, 0xFF])  # MFM WRITE DATA

    sent = 0
    for _ in range(4000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value) and sent < 512:
            dut.host_wdata.value = write_payload[sent]
            dut.dma_wr.value = 1
            await RisingEdge(dut.clk)
            dut.dma_wr.value = 0
            await RisingEdge(dut.clk)
            sent += 1
        else:
            await RisingEdge(dut.clk)
        if sent == 512 and int(dut.fdc_int.value):
            break

    assert sent == 512
    assert int(dut.fdc_int.value) == 1
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 0, 0, 2, 2], f"WRITE result got {res}"
    assert bytes(disk0[0:512]) == write_payload, "Committed SD sector 0 mismatch!"
    await clear_irq(dut)

    # 3. Attempt WRITE on write-protected Drive 1 -> ST1[1] = NW (0x02)
    await send_cmd(dut, [0x45, 0x01, 0, 0, 1, 2, 9, 0x2A, 0xFF])
    await wait_fdc_int(dut)
    assert int(dut.fdc_int.value) == 1
    res = await read_result(dut, 7)
    assert res[0] == 0x41 and res[1] == 0x02, f"Expected WP error [0x41, 0x02, ...], got {res}"
    await clear_irq(dut)

    # 4. Unmount Drive 1 and attempt READ -> ST1 = 0x05 (ND | MA)
    await mount_disk(dut, drive=1, size_bytes=0, readonly=False)
    await send_cmd(dut, [0x46, 0x01, 0, 0, 1, 2, 9, 0x2A, 0xFF])
    await wait_fdc_int(dut)
    assert int(dut.fdc_int.value) == 1
    res = await read_result(dut, 7)
    assert res[0] == 0x41 and res[1] == 0x05, f"Expected unmounted error [0x41, 0x05, ...], got {res}"


@cocotb.test()
async def test_fdc_single_sided_vyper_geometry(dut):
    """Verify 184,832-byte single-sided Vyper format (T0=10s, T1..39=9s) and <256 KB SS fallback."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_fdc(dut)

    # 361 sectors = 184,832 bytes (Track 0: 10 sectors LBA 0..9; Track 1: 9 sectors LBA 10..18; Track 2: LBA 19..27)
    disk0 = bytearray(184832)
    for lba in range(361):
        disk0[lba * 512 + 0] = lba & 0xFF
        disk0[lba * 512 + 1] = (lba >> 8) & 0xFF
        disk0[lba * 512 + 511] = (lba ^ 0xA5) & 0xFF
    disks = [disk0, bytearray(184832)]

    await mount_disk(dut, drive=0, size_bytes=len(disk0), readonly=True)

    async def dma_read_one(cyl: int, sec: int, eot: int) -> bytearray:
        await send_cmd(dut, [0x0F, 0x00, cyl])
        await wait_fdc_int(dut)
        await send_cmd(dut, [0x08])
        await read_result(dut, 2)
        await clear_irq(dut)

        await write_dma_cnt(dut, 511)
        await send_cmd(dut, [0x46, 0x00, cyl, 0, sec, 2, eot, 0x2A, 0xFF])
        out = bytearray()
        for _ in range(4000):
            await service_sd_once(dut, disks)
            if int(dut.fdc_drq.value):
                val = int(dut.dma_rdata.value)
                dut.dma_rd.value = 1
                await RisingEdge(dut.clk)
                dut.dma_rd.value = 0
                await RisingEdge(dut.clk)
                out.append(val)
                if len(out) == 512:
                    break
            else:
                await RisingEdge(dut.clk)
        await wait_fdc_int(dut, max_clks=100)
        res = await read_result(dut, 7)
        assert res[0] == 0x00 and res[1] == 0x00, f"C={cyl} R={sec} failed: {res}"
        await clear_irq(dut)
        return out

    # Track 0 Sector 10 -> LBA 9
    s = await dma_read_one(cyl=0, sec=10, eot=10)
    assert s[0] == 9 and s[511] == (9 ^ 0xA5)

    # Track 0 Sector 12 (0x0C, Vyper copy-protection sector) with EOT=8 -> LBA 9
    await send_cmd(dut, [0x0F, 0x00, 0])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    await read_result(dut, 2)
    await clear_irq(dut)
    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x66, 0x00, 0, 0, 12, 2, 8, 0x2A, 0xFF])
    s12 = bytearray()
    for _ in range(4000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            val = int(dut.dma_rdata.value)
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
            await RisingEdge(dut.clk)
            s12.append(val)
            if len(s12) == 512:
                break
        else:
            await RisingEdge(dut.clk)
    await wait_fdc_int(dut, max_clks=100)
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 0, 0, 13, 2], f"T0 R=12 EOT=8 result mismatch: {res}"
    assert s12[0] == 9 and s12[511] == (9 ^ 0xA5), "T0 R=12 must map to LBA 9"
    await clear_irq(dut)

    # Track 0 Sector 11 -> must fail with ND (ST0=0x40, ST1=0x04)
    await send_cmd(dut, [0x66, 0x00, 0, 0, 11, 2, 8, 0x2A, 0xFF])
    await wait_fdc_int(dut)
    res = await read_result(dut, 7)
    assert res[0] == 0x40 and res[1] == 0x04, f"Expected T0 R=11 ND error, got {res}"
    await clear_irq(dut)

    # Track 1 Sector 1 -> LBA 10 (NOT LBA 18 from mistaken 2-head geometry!)
    s = await dma_read_one(cyl=1, sec=1, eot=9)
    assert s[0] == 10 and s[511] == (10 ^ 0xA5)

    # Track 2 Sector 1 -> LBA 19 (NOT LBA 36!)
    s = await dma_read_one(cyl=2, sec=1, eot=9)
    assert s[0] == 19 and s[511] == (19 ^ 0xA5)

    # Track 34 Sector 9 with EOT=8 (exact Vyper BIOS read) -> LBA 315, result R=10
    await send_cmd(dut, [0x0F, 0x00, 34])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    await read_result(dut, 2)
    await clear_irq(dut)
    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x66, 0x00, 34, 0, 9, 2, 8, 0x2A, 0xFF])
    s34 = bytearray()
    for _ in range(4000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            val = int(dut.dma_rdata.value)
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
            await RisingEdge(dut.clk)
            s34.append(val)
            if len(s34) == 512:
                break
        else:
            await RisingEdge(dut.clk)
    await wait_fdc_int(dut, max_clks=100)
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 34, 0, 10, 2], f"T34 R=9 EOT=8 result mismatch: {res}"
    assert s34[0] == (315 & 0xFF) and s34[1] == (315 >> 8)
    await clear_irq(dut)

    # Track 39 Sector 9 -> LBA 360 (0x0168)
    s = await dma_read_one(cyl=39, sec=9, eot=9)
    assert s[0] == (360 & 0xFF) and s[1] == (360 >> 8)


@cocotb.test()
async def test_fdc_chess70_highbit_track0_sectors(dut):
    """Verify Odesta Chess 7.0 160 KB (40x1x8) Track 0 high-bit sector IDs (0x82..0x83 -> LBAs 1..2)."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_fdc(dut)

    # 160 KB (40x1x8 = 320 sectors)
    disk0 = bytearray(163840)
    for lba in range(320):
        disk0[lba * 512 + 0] = lba & 0xFF
        disk0[lba * 512 + 1] = (lba >> 8) & 0xFF
        disk0[lba * 512 + 511] = (lba ^ 0x5A) & 0xFF
    disks = [disk0, bytearray(163840)]

    await mount_disk(dut, drive=0, size_bytes=len(disk0), readonly=True)

    # Exact Chess 7.0 boot loader command: READ DATA C=0, H=0, R=0x82, N=2, EOT=8, 2 sectors (1024 B)
    await send_cmd(dut, [0x0F, 0x00, 0])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    await read_result(dut, 2)
    await clear_irq(dut)

    await write_dma_cnt(dut, 1023)
    await send_cmd(dut, [0x66, 0x00, 0, 0, 0x82, 2, 8, 0x2A, 0xFF])
    out = bytearray()
    for _ in range(8000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            val = int(dut.dma_rdata.value)
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
            await RisingEdge(dut.clk)
            out.append(val)
            if len(out) == 1024:
                break
        else:
            await RisingEdge(dut.clk)
    assert len(out) == 1024, f"Expected 1024 bytes for R=0x82..0x83, got {len(out)}"
    assert out[0] == 1 and out[511] == (1 ^ 0x5A), "R=0x82 must map to LBA 1"
    assert out[512] == 2 and out[1023] == (2 ^ 0x5A), "R=0x83 must map to LBA 2"

    await wait_fdc_int(dut, max_clks=100)
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 0, 0, 0x84, 2], f"Expected R=0x84 normal result, got {res}"
    await clear_irq(dut)

    # Normal Track 0 Sector 4 -> LBA 3
    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x66, 0x00, 0, 0, 4, 2, 8, 0x2A, 0xFF])
    s4 = bytearray()
    for _ in range(4000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            val = int(dut.dma_rdata.value)
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
            await RisingEdge(dut.clk)
            s4.append(val)
            if len(s4) == 512:
                break
        else:
            await RisingEdge(dut.clk)
    await wait_fdc_int(dut, max_clks=100)
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 0, 0, 5, 2], f"Expected T0 R=4 result, got {res}"
    assert s4[0] == 3 and s4[511] == (3 ^ 0x5A), "T0 R=4 must map to LBA 3"
    await clear_irq(dut)

    # Out-of-range Track 0 high-bit IDs (0x80 and 0x89) must still fail with ND
    for bad_r in (0x80, 0x89):
        await send_cmd(dut, [0x66, 0x00, 0, 0, bad_r, 2, 8, 0x2A, 0xFF])
        await wait_fdc_int(dut)
        res = await read_result(dut, 7)
        assert res[0] == 0x40 and res[1] == 0x04, f"Expected ND for R=0x{bad_r:02X}, got {res}"
        await clear_irq(dut)

    # High-bit sector ID on Track 1 (C=1, R=0x82) must NOT be accepted
    await send_cmd(dut, [0x0F, 0x00, 1])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    await read_result(dut, 2)
    await clear_irq(dut)
    await send_cmd(dut, [0x66, 0x00, 1, 0, 0x82, 2, 8, 0x2A, 0xFF])
    await wait_fdc_int(dut)
    res = await read_result(dut, 7)
    assert res == [0x40, 0x04, 0x00, 1, 0, 0x82, 2], f"Expected ND for C=1 R=0x82, got {res}"
    await clear_irq(dut)


@cocotb.test()
async def test_fdc_gwbasic_track40_protection(dut):
    """Mindset GW-BASIC master diskette (369,664 B = 40x2x9 + Track 40 R=0x90 on H=0..1)."""
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())
    await reset_fdc(dut)

    # Drive A: standard 360 KB (368,640 B) DOS disk; Drive B: 369,664 B protected GW-BASIC disk
    disk_a = bytearray(368640)
    disk_b = bytearray(369664)
    # Tag LBA 719 (C=39, H=1, R=9), LBA 720 (C=40, H=0, R=0x90), LBA 721 (C=40, H=1, R=0x90)
    for i in range(512):
        disk_b[719 * 512 + i] = 0x39
        disk_b[720 * 512 + i] = 0xE5 if (i & 1) == 0 else 0xA0
        disk_b[721 * 512 + i] = 0xE5 if (i & 1) == 0 else 0xB1
    disks = [disk_a, disk_b]

    await mount_disk(dut, 0, len(disk_a))
    await mount_disk(dut, 1, len(disk_b))
    await send_cmd(dut, [0x03, 0xDF, 0x02])  # SPECIFY DMA mode

    async def dma_read_one():
        out = bytearray()
        for _ in range(4000):
            await service_sd_once(dut, disks)
            if int(dut.fdc_drq.value):
                val = int(dut.dma_rdata.value)
                dut.dma_rd.value = 1
                await RisingEdge(dut.clk)
                dut.dma_rd.value = 0
                await RisingEdge(dut.clk)
                out.append(val)
                if len(out) == 512:
                    break
            else:
                await RisingEdge(dut.clk)
        return out

    # 1) Drive A (standard 360 KB) must REJECT C=40 R=0x90 with ND
    await send_cmd(dut, [0x0F, 0x00, 0x28])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    assert await read_result(dut, 2) == [0x20, 0x28]
    await clear_irq(dut)

    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x66, 0x00, 0x28, 0x00, 0x90, 0x02, 0x09, 0x2A, 0xFF])
    await wait_fdc_int(dut)
    res = await read_result(dut, 7)
    assert res[0] == 0x40 and res[1] == 0x04, f"Standard 360 KB must reject C=40 R=0x90, got {res}"
    await clear_irq(dut)

    # 2) Drive B (369,664 B GW-BASIC master): SEEK to Cylinder 40 (0x28)
    await send_cmd(dut, [0x0F, 0x01, 0x28])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    assert await read_result(dut, 2) == [0x21, 0x28]
    await clear_irq(dut)

    # READ ID on Track 40 Head 0 must report R=0x90
    await send_cmd(dut, [0x4A, 0x01])
    await wait_fdc_int(dut)
    res = await read_result(dut, 7)
    assert res == [0x01, 0x00, 0x00, 0x28, 0x00, 0x90, 0x02], f"Expected READ ID R=0x90, got {res}"
    await clear_irq(dut)

    # Exact GW-BASIC check: READ DATA C=0x28, H=0, R=0x90, N=2, EOT=9 -> LBA 720
    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x66, 0x01, 0x28, 0x00, 0x90, 0x02, 0x09, 0x2A, 0xFF])
    s_h0 = await dma_read_one()
    await wait_fdc_int(dut, max_clks=100)
    res = await read_result(dut, 7)
    assert res == [0x01, 0x00, 0x00, 0x28, 0x00, 0x91, 0x02], f"Unexpected T40 H0 result: {res}"
    assert len(s_h0) == 512 and s_h0[0] == 0xE5 and s_h0[1] == 0xA0, "T40 H0 R=0x90 must map to LBA 720"
    await clear_irq(dut)

    # Track 40 Head 1 R=0x90 -> LBA 721
    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x66, 0x05, 0x28, 0x01, 0x90, 0x02, 0x09, 0x2A, 0xFF])
    s_h1 = await dma_read_one()
    await wait_fdc_int(dut, max_clks=100)
    res = await read_result(dut, 7)
    assert res == [0x05, 0x00, 0x00, 0x28, 0x01, 0x91, 0x02], f"Unexpected T40 H1 result: {res}"
    assert len(s_h1) == 512 and s_h1[0] == 0xE5 and s_h1[1] == 0xB1, "T40 H1 R=0x90 must map to LBA 721"
    await clear_irq(dut)

    # Normal sector ID (R=1) on Track 40 must still fail with ND
    await send_cmd(dut, [0x66, 0x01, 0x28, 0x00, 0x01, 0x02, 0x09, 0x2A, 0xFF])
    await wait_fdc_int(dut)
    res = await read_result(dut, 7)
    assert res[0] == 0x41 and res[1] == 0x04, f"Expected ND for C=40 R=1, got {res}"
    await clear_irq(dut)

    # Standard last data sector C=39, H=1, R=9 still maps cleanly to LBA 719
    await send_cmd(dut, [0x0F, 0x01, 39])
    await wait_fdc_int(dut)
    await send_cmd(dut, [0x08])
    assert await read_result(dut, 2) == [0x21, 39]
    await clear_irq(dut)

    await write_dma_cnt(dut, 511)
    await send_cmd(dut, [0x66, 0x05, 39, 1, 9, 2, 9, 0x2A, 0xFF])
    s_39 = await dma_read_one()
    await wait_fdc_int(dut, max_clks=100)
    res = await read_result(dut, 7)
    assert res == [0x05, 0x00, 0x00, 40, 1, 1, 2], f"Unexpected C=39 H=1 R=9 result: {res}"
    assert len(s_39) == 512 and s_39[0] == 0x39 and s_39[511] == 0x39, "C=39 H=1 R=9 must map to LBA 719"
    await clear_irq(dut)


@cocotb.test()
async def test_fdc_mixed_sector_1024b_and_custom_ids(dut):
    """Verify MINDIMD1 mixed-sector container: READ ID walking track order, 1024-byte (N=3)
    READ DATA & WRITE DATA across two 512-byte SD blocks, custom C/H/R/N matching (WC on wrong cyl),
    and empty-track Missing Address Mark (ND | MA)."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_fdc(dut)

    # Build a 4-cylinder, 1-head MINDIMD1 container (LBA 0=hdr, LBA 1..4=track dirs, LBA 5..=data)
    cyls, heads = 4, 1
    num_tracks = cyls * heads
    data_lba = 1 + num_tracks

    sec_t0_r1   = bytes([0x10 + (i & 0x0F) for i in range(512)])
    sec_t1_r101 = bytes([(i * 3 + 7) & 0xFF for i in range(1024)])
    sec_t1_r102 = bytes([0xAA] * 1024)
    sec_t2_c99  = bytes([(i ^ 0x5A) & 0xFF for i in range(256)])

    tracks = [
        [(0, 0, 1, 2, sec_t0_r1)],                           # Track 0: 1x 512 B
        [(1, 0, 101, 3, sec_t1_r101), (1, 0, 102, 3, sec_t1_r102)],  # Track 1: 2x 1024 B (R=101,102)
        [(99, 0, 5, 1, sec_t2_c99)],                         # Track 2: 1x 256 B with id_c=99
        [],                                                   # Track 3: empty
    ]

    total_data_blks = sum(2 if n == 3 else 1 for trk in tracks for (_, _, _, n, _) in trk)
    total_blks = data_lba + total_data_blks
    disk0 = bytearray(total_blks * 512 + 16)
    disk0[0:8] = b"MINDIMD1"
    disk0[8] = cyls
    disk0[9] = heads
    disk0[10] = num_tracks & 0xFF
    disk0[11] = (num_tracks >> 8) & 0xFF

    cur_lba = data_lba
    for ti, trk in enumerate(tracks):
        d = (1 + ti) * 512
        disk0[d] = len(trk)
        for i, (ic, ih, ir, in_sz, payload) in enumerate(trk):
            e = d + 8 + i * 8
            disk0[e:e + 6] = bytes([ic, ih, ir, in_sz, cur_lba & 0xFF, (cur_lba >> 8) & 0xFF])
            disk0[cur_lba * 512 : cur_lba * 512 + len(payload)] = payload
            cur_lba += 2 if in_sz == 3 else 1
    disk0[total_blks * 512 : total_blks * 512 + 8] = b"MINDIMD1"

    disks = [disk0, bytearray(368640)]
    await mount_disk(dut, 0, len(disk0))

    # Reset FDC + motor ON drive 0
    await write_ctrl(dut, 0x06)
    await wait_fdc_int(dut)
    for _ in range(4):
        await send_cmd(dut, [0x08])
        await read_result(dut, 2)
    await clear_irq(dut)
    await send_cmd(dut, [0x03, 0xDF, 0x02])  # SPECIFY DMA mode

    async def seek_and_wait(cyl: int):
        await send_cmd(dut, [0x0F, 0x00, cyl])
        await wait_fdc_int(dut)
        await send_cmd(dut, [0x08])
        assert await read_result(dut, 2) == [0x20, cyl]
        await clear_irq(dut)

    async def run_with_sd(max_clks: int = 12000):
        for _ in range(max_clks):
            await service_sd_once(dut, disks)
            if int(dut.fdc_int.value):
                return
            await RisingEdge(dut.clk)
        raise AssertionError("Timeout waiting for FDC IRQ with SD service")

    # 1) Track 1: READ ID walks R=101 (N=3) -> R=102 (N=3)
    await seek_and_wait(1)
    await send_cmd(dut, [0x4A, 0x00])
    await run_with_sd()
    assert await read_result(dut, 7) == [0x00, 0x00, 0x00, 1, 0, 101, 3]
    await clear_irq(dut)

    await send_cmd(dut, [0x4A, 0x00])
    await run_with_sd()
    assert await read_result(dut, 7) == [0x00, 0x00, 0x00, 1, 0, 102, 3]
    await clear_irq(dut)

    # 2) Track 1: READ DATA 1024-byte sector R=101, N=3
    await write_dma_cnt(dut, 1023)
    await send_cmd(dut, [0x66, 0x00, 1, 0, 101, 3, 105, 0x2A, 0xFF])
    got_1024 = bytearray()
    for _ in range(20000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            got_1024.append(int(dut.dma_rdata.value))
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
        if int(dut.fdc_int.value):
            break
        await RisingEdge(dut.clk)
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 1, 0, 102, 3], f"Unexpected 1024B READ result: {res}"
    assert bytes(got_1024) == sec_t1_r101, "1024-byte READ DATA payload mismatch"
    await clear_irq(dut)

    # 3) Track 1: WRITE DATA 1024-byte sector R=102, N=3, then read back to verify both halves
    wr_payload = bytes([(0xF0 - i * 5) & 0xFF for i in range(1024)])
    await write_dma_cnt(dut, 1023)
    await send_cmd(dut, [0x65, 0x00, 1, 0, 102, 3, 105, 0x2A, 0xFF])
    wr_idx = 0
    for _ in range(20000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value) and wr_idx < 1024:
            dut.host_wdata.value = wr_payload[wr_idx]
            dut.dma_wr.value = 1
            await RisingEdge(dut.clk)
            dut.dma_wr.value = 0
            wr_idx += 1
        if int(dut.fdc_int.value):
            break
        await RisingEdge(dut.clk)
    assert wr_idx == 1024
    res = await read_result(dut, 7)
    assert res == [0x00, 0x00, 0x00, 1, 0, 103, 3], f"Unexpected 1024B WRITE result: {res}"
    await clear_irq(dut)

    await write_dma_cnt(dut, 1023)
    await send_cmd(dut, [0x66, 0x00, 1, 0, 102, 3, 105, 0x2A, 0xFF])
    rb_1024 = bytearray()
    for _ in range(20000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            rb_1024.append(int(dut.dma_rdata.value))
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
        if int(dut.fdc_int.value):
            break
        await RisingEdge(dut.clk)
    await read_result(dut, 7)
    assert bytes(rb_1024) == wr_payload, "1024-byte WRITE/READ round-trip mismatch"
    await clear_irq(dut)

    # 4) Track 2: wrong cylinder ID -> ND + WC (ST1=0x04, ST2=0x10); exact id_c=99, N=1 -> 256 B OK
    await seek_and_wait(2)
    await write_dma_cnt(dut, 255)
    await send_cmd(dut, [0x66, 0x00, 2, 0, 5, 1, 5, 0x2A, 0xFF])
    await run_with_sd()
    res = await read_result(dut, 7)
    assert res[0] == 0x40 and res[1] == 0x04 and res[2] == 0x10, f"Expected ND+WC, got {res}"
    await clear_irq(dut)

    await write_dma_cnt(dut, 255)
    await send_cmd(dut, [0x66, 0x00, 99, 0, 5, 1, 5, 0x2A, 0xFF])
    got_256 = bytearray()
    for _ in range(15000):
        await service_sd_once(dut, disks)
        if int(dut.fdc_drq.value):
            got_256.append(int(dut.dma_rdata.value))
            dut.dma_rd.value = 1
            await RisingEdge(dut.clk)
            dut.dma_rd.value = 0
        if int(dut.fdc_int.value):
            break
        await RisingEdge(dut.clk)
    res = await read_result(dut, 7)
    assert res[0] == 0x00 and bytes(got_256) == sec_t2_c99
    await clear_irq(dut)

    # 5) Track 3 (empty): READ ID returns Missing Address Mark (ST1=0x05)
    await seek_and_wait(3)
    await send_cmd(dut, [0x4A, 0x00])
    await run_with_sd()
    res = await read_result(dut, 7)
    assert res[0] == 0x40 and res[1] == 0x05, f"Expected ND|MA on empty track, got {res}"
    await clear_irq(dut)


