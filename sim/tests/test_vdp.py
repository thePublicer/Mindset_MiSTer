import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge


def sw16(v: int) -> int:
    return ((v & 0xFF) << 8) | ((v >> 8) & 0xFF)


def rgb3_to_8(c: int) -> int:
    return (0x49 * (c & 7)) >> 1


def make_pal_word(r3: int, g3: int, b3: int, genlock: int = 0) -> int:
    """Encode 9-bit RGB + genlock bit in Mindset byte-swapped register format."""
    raw = (r3 & 7) | ((g3 & 7) << 3) | ((b3 & 7) << 6) | ((genlock & 1) << 9)
    return sw16(raw)


async def reset_vdp(dut):
    dut.reset.value = 1
    dut.ce_vdp.value = 0
    dut.io_access.value = 0
    dut.io_wr_en.value = 0
    dut.io_addr_ctrl.value = 0
    dut.io_bytesel.value = 0b11
    dut.io_wdata.value = 0
    dut.vram_rdata.value = 0
    dut.disp_64k_hi.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.reset.value = 0
    await RisingEdge(dut.clk)


async def vdp_write(dut, is_ctrl: int, val: int, bytesel: int = 0b11):
    dut.io_access.value = 1
    dut.io_wr_en.value = 1
    dut.io_addr_ctrl.value = is_ctrl
    dut.io_bytesel.value = bytesel & 0x3
    dut.io_wdata.value = val & 0xFFFF
    while True:
        await RisingEdge(dut.clk)
        await ReadOnly()
        if int(dut.io_ack.value):
            break
    await RisingEdge(dut.clk)
    dut.io_access.value = 0
    dut.io_wr_en.value = 0


async def vdp_read(dut, is_ctrl: int) -> int:
    dut.io_access.value = 1
    dut.io_wr_en.value = 0
    dut.io_addr_ctrl.value = is_ctrl
    dut.io_bytesel.value = 0b11
    while True:
        await RisingEdge(dut.clk)
        await ReadOnly()
        if int(dut.io_ack.value):
            val = int(dut.io_rdata.value)
            break
    await RisingEdge(dut.clk)
    dut.io_access.value = 0
    return val


async def start_vram_model(dut, vram_words):
    """Synchronous 1-cycle BRAM Port B model matching mindset_top.sv."""
    async def _run():
        while True:
            await RisingEdge(dut.clk)
            addr = int(dut.vram_addr.value) & 0x3FFF
            dut.vram_rdata.value = vram_words[addr]
    return cocotb.start_soon(_run())


@cocotb.test()
async def test_vdp_regs_palette_and_vram_readback(dut):
    """Verify dispctrl, rreg==5 status 0x0080, palette upload, and rreg==1 VRAM readback."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    vram = [0] * 16384
    # Place recognizable words in VRAM:
    # Native 320x200 16-color (dispctrl=0x0100): stepy=160, shift=1 (intx>>1)
    # For intpos = (159 << 8) | 199 -> intx = 0, inty = 0 -> byte addr 0 (word 0, even)
    vram[0] = 0xAB12
    # For intpos = (158 << 8) | 199 -> intx = 2, inty = 0 -> byte addr 1 (word 0, odd)
    # For Bank 1 (+16000 bytes = +8000 words): word 8000
    vram[8000] = 0x3456
    # IBM 320x200 4-color (dispctrl=0x2100): inty=1 -> byte 0x2000 -> word 4096
    vram[4096] = 0x789A

    vram_task = await start_vram_model(dut, vram)
    await reset_vdp(dut)

    # 1) dispctrl read/write + rreg==5 palette-ready bit (0x0080)
    await vdp_write(dut, 1, 0x0154)  # large_pixels=1, rreg=5, wreg=4
    assert await vdp_read(dut, 1) == 0x0154
    assert await vdp_read(dut, 0) == 0x0080

    # 2) rreg==1 VRAM readback: Native 320x200 16c, even byte addr 0 -> sw(0xAB12 << 4) = sw(0xB120) = 0x20B1
    await vdp_write(dut, 1, 0x0112)  # large_pixels=1, rreg=1, wreg=2
    await vdp_write(dut, 0, (159 << 8) | 199)  # intx=0, inty=0 -> byte 0
    assert await vdp_read(dut, 0) == sw16((0xAB12 << 4) & 0xFFFF)

    # Odd byte addr 1 -> v = 0xAB12 >> 8 = 0x00AB -> sw(0x0AB0) = 0xB00A
    await vdp_write(dut, 0, (158 << 8) | 199)  # intx=2, inty=0 -> byte 1
    assert await vdp_read(dut, 0) == sw16(((0xAB12 >> 8) << 4) & 0xFFFF)

    # Bank 1 (+16000 bytes -> word 8000 = 0x3456)
    await vdp_write(dut, 1, 0x4112)  # bank=1, large_pixels=1, rreg=1, wreg=2
    await vdp_write(dut, 0, (159 << 8) | 199)
    assert await vdp_read(dut, 0) == sw16((0x3456 << 4) & 0xFFFF)

    # IBM-layout interleaved (dispctrl=0x2112): inty=1 -> byte 0x2000 -> word 4096 = 0x789A
    await vdp_write(dut, 1, 0x2112)
    await vdp_write(dut, 0, (159 << 8) | 198)  # intx=0, inty=1 -> byte 0x2000
    assert await vdp_read(dut, 0) == sw16((0x789A << 4) & 0xFFFF)

    vram_task.cancel()


@cocotb.test()
async def test_vdp_modes_palette_and_interrupts(dut):
    """Verify native 16c/4c/2c, 400-line, IBM-layout interleave, screenpos, and VBlank/INT2."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    vram = [0] * 16384
    vram_task = await start_vram_model(dut, vram)
    await reset_vdp(dut)

    # Program palette[0..15] with distinct 9-bit RGB colors
    # Select wreg=1 -> borderidx=0, then wreg=4 -> stream 16 entries
    await vdp_write(dut, 1, 0x0101)
    await vdp_write(dut, 0, 0x0000)
    await vdp_write(dut, 1, 0x0104)
    pal_rgb = []
    for idx in range(16):
        r3 = (idx & 1) * 7
        g3 = ((idx >> 1) & 1) * 5 + ((idx >> 3) & 1) * 2
        b3 = ((idx >> 2) & 1) * 6 + (idx & 1)
        pal_rgb.append((rgb3_to_8(r3), rgb3_to_8(g3), rgb3_to_8(b3)))
        await vdp_write(dut, 0, make_pal_word(r3, g3, b3))

    # Set border index = 3 (wreg=1) and screenpos dx=2 (14 px), dy=1 (5 lines) (wreg=0)
    await vdp_write(dut, 1, 0x0101)
    await vdp_write(dut, 0, 3 << 8)
    await vdp_write(dut, 1, 0x0100)
    await vdp_write(dut, 0, (1 << 12) | (2 << 8))

    # Program intpos_y = 195 -> inty = 199 - 195 = 4 -> scanline = dy(5) + 2*4 = 13
    await vdp_write(dut, 1, 0x0102)
    await vdp_write(dut, 0, (159 << 8) | 195)

    # Put test pixels in VRAM for multiple modes:
    # 1) Native 320x200 16-color word 0: sw(word) = 0x2A4F -> nibbles 2, 10, 4, 15
    vram[0] = sw16(0x2A4F)
    # 2) IBM 320x200 4-color odd line 1 -> word 4096: sw(word) = 0xE400 -> 2bpp 3,2,1,0 -> pal {5,4,1,0}
    vram[4096] = sw16(0xE400)
    # 3) Native 640x400 2-color line 1 -> word 40: sw(word) = 0xA000 -> bits 1,0,1,0 -> pal {4,0,4,0}
    vram[40] = sw16(0xA000)

    # Helper: run raster from current position until target (x, y) and return RGB
    # First reset raster counters by toggling reset? No, reset clears palette; instead step through line 0..14!
    # At start, hcnt=0, vcnt=0 because ce_vdp has been 0.
    dut.ce_vdp.value = 1

    # Capture lines 0..14 (15 * 910 cycles) in Native 320x200 16-color mode (dispctrl=0x0100)
    # Note: 1-cycle pipeline delay on vga_* outputs relative to (hcnt, vcnt)
    await vdp_write(dut, 1, 0x0100)
    # Wait until we wrap cleanly to vcnt==0, hcnt==0? Easier: sample by tracking vga_de / line count!
    # Reset hcnt/vcnt isn't needed if we track actual (hcnt, vcnt) via dut signals? Wait: let's just step
    # from current position (we haven't ticked ce_vdp before!). Wait: vdp_write ticked clk while ce_vdp=1!
    # Let's disable ce_vdp during writes so hcnt/vcnt start at exact (0, 0)!
    dut.ce_vdp.value = 0
    await reset_vdp(dut)

    # Re-program cleanly with ce_vdp=0 so raster starts at exact (hcnt=0, vcnt=0)
    await vdp_write(dut, 1, 0x0101)
    await vdp_write(dut, 0, 0x0000)
    await vdp_write(dut, 1, 0x0104)
    for idx in range(16):
        r3 = (idx & 1) * 7
        g3 = ((idx >> 1) & 1) * 5 + ((idx >> 3) & 1) * 2
        b3 = ((idx >> 2) & 1) * 6 + (idx & 1)
        await vdp_write(dut, 0, make_pal_word(r3, g3, b3))

    await vdp_write(dut, 1, 0x0101)
    await vdp_write(dut, 0, 3 << 8)                  # border = pal[3]
    await vdp_write(dut, 1, 0x0100)
    await vdp_write(dut, 0, (1 << 12) | (2 << 8))    # dx=14, dy=5
    await vdp_write(dut, 1, 0x0102)
    await vdp_write(dut, 0, (159 << 8) | 195)        # inty=4 -> scanline 5+8=13
    await vdp_write(dut, 1, 0x0100)                  # Native 320x200 16-color

    async def step_to(target_x: int, target_y: int):
        """Advance ce_vdp=1 until output pipeline presents pixel (target_x, target_y)."""
        from cocotb.triggers import ClockCycles
        exp_h = (target_x + 1) % 910
        exp_v = (target_y + (1 if target_x == 909 else 0)) % 525
        cur_pos = int(dut.vcnt.value) * 910 + int(dut.hcnt.value)
        tgt_pos = exp_v * 910 + exp_h
        delta = (tgt_pos - cur_pos) % (910 * 525)
        dut.ce_vdp.value = 1
        if delta > 5:
            await ClockCycles(dut.clk, delta - 4)
        while True:
            await RisingEdge(dut.clk)
            await ReadOnly()
            if int(dut.hcnt.value) == exp_h and int(dut.vcnt.value) == exp_v:
                rgb = (int(dut.vga_r.value), int(dut.vga_g.value), int(dut.vga_b.value))
                irq2 = int(dut.irq_scanline.value)
                irq1 = int(dut.irq_vblank.value)
                await RisingEdge(dut.clk)
                dut.ce_vdp.value = 0
                return rgb, irq1, irq2

    async def capture_span(start_x: int, target_y: int, count: int):
        """Capture `count` consecutive horizontal pixels starting at (start_x, target_y)."""
        exp_h = (start_x + 1) % 910
        dut.ce_vdp.value = 1
        pixels = []
        while True:
            await RisingEdge(dut.clk)
            await ReadOnly()
            if int(dut.vcnt.value) == target_y and int(dut.hcnt.value) == exp_h:
                pixels.append((int(dut.vga_r.value), int(dut.vga_g.value), int(dut.vga_b.value)))
                break
        for _ in range(count - 1):
            await RisingEdge(dut.clk)
            await ReadOnly()
            pixels.append((int(dut.vga_r.value), int(dut.vga_g.value), int(dut.vga_b.value)))
        await RisingEdge(dut.clk)
        dut.ce_vdp.value = 0
        return pixels

    # Check border at (5, 2) -> pal[3]
    rgb, irq1, irq2 = await step_to(5, 2)
    assert rgb == pal_rgb[3], f"Border mismatch: got {rgb}, expected {pal_rgb[3]}"
    assert irq1 == 0 and irq2 == 0

    # Check Native 320x200 16-color active pixels at (dx=14, dy=5): nibbles 2, 10, 4, 15 (2x wide)
    span = await capture_span(14, 5, 8)
    assert span[0] == pal_rgb[2] and span[1] == pal_rgb[2]
    assert span[2] == pal_rgb[10] and span[3] == pal_rgb[10]
    assert span[4] == pal_rgb[4] and span[5] == pal_rgb[4]
    assert span[6] == pal_rgb[15] and span[7] == pal_rgb[15]

    # Switch to Native 640x400 2-color (dispctrl=0x0800) before line dy+1 = 6 (ay_full=1 -> word 40)
    await vdp_write(dut, 1, 0x0800)
    span = await capture_span(14, 6, 4)
    assert span == [pal_rgb[4], pal_rgb[0], pal_rgb[4], pal_rgb[0]]

    # Switch to IBM-layout 320x200 4-color (dispctrl=0x2100) before line dy+2 = 7 (ay_half=1 -> word 4096)
    await vdp_write(dut, 1, 0x2100)
    span = await capture_span(14, 7, 8)
    assert span[0] == pal_rgb[5] and span[2] == pal_rgb[4]
    assert span[4] == pal_rgb[1] and span[6] == pal_rgb[0]

    # Verify INT2 scanline interrupt fires on scanline 13 (dy=5 + 2*4=8)
    _, irq1, irq2 = await step_to(10, 13)
    assert irq2 == 1, "Expected irq_scanline (INT2) high on scanline 13"
    assert irq1 == 0

    # Verify 8-bit dispctrl writes preserve the unwritten byte lane
    await vdp_write(dut, 1, 0x2154, bytesel=0b11)
    assert await vdp_read(dut, 1) == 0x2154
    await vdp_write(dut, 1, 0x0012, bytesel=0b01)  # low byte only
    assert await vdp_read(dut, 1) == 0x2112
    await vdp_write(dut, 1, 0x4100, bytesel=0b10)  # high byte only
    assert await vdp_read(dut, 1) == 0x4112

    # Stop per-cycle Python VRAM responder and jump near V_VIS (line 479) to test VBlank pulse quickly
    vram_task.cancel()
    dut.vcnt.value = 479
    dut.hcnt.value = 900
    await RisingEdge(dut.clk)

    # Verify INT1 irq_vblank pulses for ~95 us (vcnt=480..482 high, vcnt=483 low)
    _, irq1_479, _ = await step_to(905, 479)
    _, irq1_480, _ = await step_to(10, 480)
    _, irq1_482, _ = await step_to(10, 482)
    _, irq1_483, _ = await step_to(10, 483)
    assert irq1_479 == 0, "Expected irq_vblank low on scanline 479"
    assert irq1_480 == 1 and irq1_482 == 1, "Expected irq_vblank high on scanlines 480..482"
    assert irq1_483 == 0, "Expected irq_vblank deasserted by scanline 483 (~95 us pulse)"


@cocotb.test()
async def test_vdp_reg5_readback_and_bank_hi(dut):
    """Verify VDP wreg/rreg 5 genlock_ctrl readback (preserving bit 7 ready) and vram_bank_hi."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_vdp(dut)

    # Select rreg=5, wreg=5 via dispctrl (0x8322 = 0x0055)
    await vdp_write(dut, 1, 0x0055)
    assert await vdp_read(dut, 0) == 0x0080
    assert int(dut.vram_bank_hi.value) == 0

    # Full 16-bit write sets genlock_ctrl[11] -> vram_bank_hi = 1 and reads back with bit 7 | 1
    await vdp_write(dut, 0, 0x0800)
    await ReadOnly()
    assert int(dut.vram_bank_hi.value) == 1
    await RisingEdge(dut.clk)
    assert await vdp_read(dut, 0) == 0x0880

    # Partial high-byte and low-byte writes preserve other lane
    await vdp_write(dut, 0, 0x0200, bytesel=0b10)
    assert int(dut.vram_bank_hi.value) == 0
    assert await vdp_read(dut, 0) == 0x0280

    await vdp_write(dut, 0, 0x0015, bytesel=0b01)
    assert await vdp_read(dut, 0) == 0x0295

    # Read-modify-write XOR 0x0800 (matching Mindset II BIOS F000:4037 page flip)
    cur = await vdp_read(dut, 0)
    await vdp_write(dut, 0, cur ^ 0x0800)
    assert int(dut.vram_bank_hi.value) == 1
    assert await vdp_read(dut, 0) == 0x0A95

    cur = await vdp_read(dut, 0)
    await vdp_write(dut, 0, cur ^ 0x0800)
    assert int(dut.vram_bank_hi.value) == 0
    assert await vdp_read(dut, 0) == 0x0295


@cocotb.test()
async def test_vdp_port_8200_half_and_interlaced_weave(dut):
    """vram_64k_hi follows port 0x8200; alternating halves with interlaced sync are woven into 400 lines."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_vdp(dut)

    async def halves(dispctrl: int, before: int, after: int):
        """Switch before -> after in VBlank; return the half read on lines 0..3 and 399 of the next frame."""
        dut.ce_vdp.value = 0
        await vdp_write(dut, 1, dispctrl)
        dut.disp_64k_hi.value = before
        dut.ce_vdp.value = 1
        # Let one whole frame end with "before", then switch in VBlank
        while int(dut.vcnt.value) != 479:
            await RisingEdge(dut.clk)
        while int(dut.vcnt.value) != 485:
            await RisingEdge(dut.clk)
        dut.disp_64k_hi.value = after
        seen = []
        for line in (0, 1, 2, 3, 399):
            while not (int(dut.vcnt.value) == line and int(dut.hcnt.value) == 100):
                await RisingEdge(dut.clk)
            seen.append(int(dut.vram_64k_hi.value))
        return seen

    # Without interlaced sync the port alone decides, on every line
    assert await halves(0x0000, 1, 0) == [0] * 5
    assert await halves(0x0000, 0, 1) == [1] * 5
    # Interlaced sync (dispctrl[7]) with a constant half: unchanged
    assert await halves(0x0080, 1, 1) == [1] * 5
    assert await halves(0x0080, 0, 0) == [0] * 5
    # Alternating halves: even lines from 0xB0000, odd lines from 0xA0000, the same in both fields
    assert await halves(0x0080, 1, 0) == [1, 0, 1, 0, 0]
    assert await halves(0x0080, 0, 1) == [1, 0, 1, 0, 0]
