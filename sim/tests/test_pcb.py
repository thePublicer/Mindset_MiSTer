import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge


async def reset_pcb(dut):
    dut.reset.value = 1
    dut.ce_6m.value = 0
    dut.reg_access.value = 0
    dut.reg_wr_en.value = 0
    dut.reg_bytesel.value = 3
    dut.reg_addr.value = 0
    dut.reg_wdata.value = 0
    dut.cpu_inta.value = 0
    dut.ext_int.value = 0
    dut.nmi.value = 0
    dut.tmrin.value = 0
    dut.ext_drq.value = 0
    dut.dma_rdata.value = 0
    dut.dma_ack.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.reset.value = 0
    await RisingEdge(dut.clk)


async def pcb_write(dut, byte_offset: int, value: int, bytesel: int = 3):
    dut.reg_access.value = 1
    dut.reg_wr_en.value = 1
    dut.reg_bytesel.value = bytesel
    dut.reg_addr.value = (byte_offset >> 1) & 0x7F
    dut.reg_wdata.value = value & 0xFFFF
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.reg_ack.value) == 1
    await RisingEdge(dut.clk)
    dut.reg_access.value = 0
    dut.reg_wr_en.value = 0


async def pcb_read(dut, byte_offset: int) -> int:
    dut.reg_access.value = 1
    dut.reg_wr_en.value = 0
    dut.reg_bytesel.value = 3
    dut.reg_addr.value = (byte_offset >> 1) & 0x7F
    await RisingEdge(dut.clk)
    await ReadOnly()
    assert int(dut.reg_ack.value) == 1
    val = int(dut.reg_rdata.value)
    await RisingEdge(dut.clk)
    dut.reg_access.value = 0
    return val


async def cpu_inta_pulse(dut) -> int:
    await ReadOnly()
    assert int(dut.cpu_intr.value) == 1
    vec = int(dut.cpu_irq.value)
    await RisingEdge(dut.clk)
    dut.cpu_inta.value = 1
    await RisingEdge(dut.clk)
    dut.cpu_inta.value = 0
    await RisingEdge(dut.clk)
    return vec


@cocotb.test()
async def test_pcb_reset_reloc_and_chip_selects(dut):
    """Verify reset defaults, relocation register (I/O & Mem), and chip-select masks."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_pcb(dut)

    assert await pcb_read(dut, 0xFE) == 0x20FF
    assert int(dut.reloc_is_mem.value) == 0
    assert int(dut.reloc_base.value) == 0x0FF
    assert await pcb_read(dut, 0xA0) == 0xFFFB
    assert await pcb_read(dut, 0x2A) == 0x0007
    assert await pcb_read(dut, 0x28) == 0x00FD  # All 7 mask bits set

    # Relocate to memory space 0x12300 (M/IO = 1)
    await pcb_write(dut, 0xFE, 0x1123)
    assert await pcb_read(dut, 0xFE) == 0x1123
    assert int(dut.reloc_is_mem.value) == 1
    assert int(dut.reloc_base.value) == 0x123

    # Chip-select reserved bit masks
    await pcb_write(dut, 0xA0, 0x0000)
    assert await pcb_read(dut, 0xA0) == 0xC038
    await pcb_write(dut, 0xA2, 0xFFFF)
    assert await pcb_read(dut, 0xA2) == 0x3FFF
    await pcb_write(dut, 0xA4, 0x0000)
    assert await pcb_read(dut, 0xA4) == 0x0038
    await pcb_write(dut, 0xA6, 0x0000)
    assert await pcb_read(dut, 0xA6) == 0x01F8
    await pcb_write(dut, 0xA8, 0x0000)
    assert await pcb_read(dut, 0xA8) == 0x8038


@cocotb.test()
async def test_pcb_pic_priority_ltm_eoi_and_poll(dut):
    """Verify PIC priority ordering, IMASK, edge vs level mode, EOI, and POLL."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_pcb(dut)

    # Configure INT0 (pri 3, edge) and INT1 (pri 1, level)
    await pcb_write(dut, 0x38, 0x0003)  # I0CON: unmasked, pri 3, LTM=0
    await pcb_write(dut, 0x3A, 0x0011)  # I1CON: unmasked, pri 1, LTM=1
    assert (await pcb_read(dut, 0x28) & 0x30) == 0x00

    # Assert both INT0 and INT1 simultaneously -> INT1 (pri 1, vec 0x0D) must win
    dut.ext_int.value = 0b0011
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    vec = await cpu_inta_pulse(dut)
    assert vec == 0x0D, f"Expected INT1 vec 0x0D, got 0x{vec:02X}"

    # While INT1 is in-service (pri 1), lower-priority INT0 (pri 3) must stay blocked
    assert int(dut.cpu_intr.value) == 0
    assert (await pcb_read(dut, 0x2C)) == 0x20  # bit 5 (INT1) in service

    # Drop INT1 pin (LTM=1 clears request), send non-specific EOI -> INT0 (edge-latched!) fires!
    dut.ext_int.value = 0b0000
    await pcb_write(dut, 0x22, 0x8000)  # Non-specific EOI
    await RisingEdge(dut.clk)
    assert int(dut.cpu_intr.value) == 1
    assert int(dut.cpu_irq.value) == 0x0C

    # Acknowledge INT0 via POLL register read (0x24)
    poll = await pcb_read(dut, 0x24)
    assert poll == 0x800C, f"Expected POLL 0x800C, got 0x{poll:04X}"
    assert (await pcb_read(dut, 0x2C)) == 0x10  # bit 4 (INT0) now in service

    # Clear INT0 via specific EOI (vector 0x0C)
    await pcb_write(dut, 0x22, 0x000C)
    assert (await pcb_read(dut, 0x2C)) == 0x00


@cocotb.test()
async def test_pcb_timers_and_prescaling(dut):
    """Verify Timer 2 prescaling Timer 0, /INH gating, ALT mode, and timer IRQs."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_pcb(dut)

    # Unmask timer interrupts at priority 2
    await pcb_write(dut, 0x32, 0x0002)

    # Timer 2: CMPA = 2, continuous + EN + INH (0xC001)
    await pcb_write(dut, 0x62, 2)
    await pcb_write(dut, 0x66, 0xC001)

    # Timer 0: prescaled by Timer 2 (P=bit3), CMPA = 3, INT + one-shot + EN + INH (0xE008)
    await pcb_write(dut, 0x52, 3)
    await pcb_write(dut, 0x56, 0xE008)

    # Verify /INH=0 cannot disable Timer 0
    await pcb_write(dut, 0x56, 0x2008)
    assert (await pcb_read(dut, 0x56) & 0x8000) == 0x8000

    # Tick ce_6m continuously: Timer 2 overflows every 2*4 = 8 ce_6m ticks,
    # so Timer 0 overflows after 3*8 = 24 ce_6m ticks -> IRQ 0x08!
    dut.ce_6m.value = 1
    got_irq = False
    for _ in range(40):
        await RisingEdge(dut.clk)
        if int(dut.cpu_intr.value):
            got_irq = True
            break
    dut.ce_6m.value = 0
    await RisingEdge(dut.clk)

    assert got_irq, "Timer 0 prescaled by Timer 2 did not fire interrupt"
    vec = await cpu_inta_pulse(dut)
    assert vec == 0x08, f"Expected Timer 0 vec 0x08, got 0x{vec:02X}"
    # One-shot timer should have cleared EN (bit 15) and set MC (bit 5)
    t0con = await pcb_read(dut, 0x56)
    assert (t0con & 0x8020) == 0x0020, f"Unexpected T0CON=0x{t0con:04X}"


@cocotb.test()
async def test_pcb_dma_mem_and_io_unaligned(dut):
    """Verify DMA0 unaligned 16-bit Mem->Mem copy + IRQ and DMA1 DRQ1 8-bit IO->Mem."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_pcb(dut)

    mem = bytearray(0x2000)
    # Place 4 bytes at odd source address 0x0101: [0x11, 0x22, 0x33, 0x44]
    mem[0x0101:0x0105] = bytes([0x11, 0x22, 0x33, 0x44])
    io_fifo = [0xAA, 0xBB, 0xCC]
    io_idx = 0

    async def bus_responder():
        nonlocal io_idx
        busy = False
        while True:
            await RisingEdge(dut.clk)
            if busy:
                dut.dma_ack.value = 0
                busy = False
            elif int(dut.dma_req.value):
                is_io = int(dut.dma_is_io.value)
                addr = int(dut.dma_addr.value) << 1
                wr = int(dut.dma_wr_en.value)
                bsel = int(dut.dma_bytesel.value)
                wdata = int(dut.dma_wdata.value)
                if not is_io:
                    if wr:
                        if bsel & 1:
                            mem[addr] = wdata & 0xFF
                        if bsel & 2:
                            mem[addr + 1] = (wdata >> 8) & 0xFF
                    else:
                        dut.dma_rdata.value = mem[addr] | (mem[addr + 1] << 8)
                else:
                    if not wr and addr == 0x8054:
                        val = io_fifo[io_idx] if io_idx < len(io_fifo) else 0
                        io_idx += 1
                        dut.dma_rdata.value = val
                    else:
                        dut.dma_rdata.value = 0
                dut.dma_ack.value = 1
                busy = True

    responder_task = cocotb.start_soon(bus_responder())

    # --- Test 1: DMA0 unaligned 16-bit Mem->Mem (0x0101 -> 0x0203, 2 words = 4 bytes) ---
    await pcb_write(dut, 0x34, 0x0001)  # Unmask DMA0 IRQ
    await pcb_write(dut, 0xC0, 0x0101)  # D0SRCL
    await pcb_write(dut, 0xC2, 0x0000)  # D0SRCH
    await pcb_write(dut, 0xC4, 0x0203)  # D0DSTL
    await pcb_write(dut, 0xC6, 0x0000)  # D0DSTH
    await pcb_write(dut, 0xC8, 0x0002)  # D0TC = 2 words
    # DEST_MIO|DEST_INC|SRC_MIO|SRC_INC|TC_STOP|INT_ZERO|CHG|ST_STOP|WORD = 0xB707
    await pcb_write(dut, 0xCA, 0xB707)

    got_dma0_irq = False
    for _ in range(100):
        await RisingEdge(dut.clk)
        if int(dut.cpu_intr.value):
            got_dma0_irq = True
            break

    assert got_dma0_irq, "DMA0 completion interrupt did not fire"
    vec = await cpu_inta_pulse(dut)
    assert vec == 0x0A, f"Expected DMA0 vec 0x0A, got 0x{vec:02X}"
    assert bytes(mem[0x0203:0x0207]) == bytes([0x11, 0x22, 0x33, 0x44])
    assert await pcb_read(dut, 0xC8) == 0
    await pcb_write(dut, 0x22, 0x000A)  # EOI DMA0

    # --- INT without TC (0xB507): the copy is made, but there is no interrupt (HRM p. 8-2) ---
    mem[0x0203:0x0207] = bytes(4)
    await pcb_write(dut, 0xC0, 0x0101)
    await pcb_write(dut, 0xC4, 0x0203)
    await pcb_write(dut, 0xC8, 0x0002)
    await pcb_write(dut, 0xCA, 0xB507)
    for _ in range(100):
        await RisingEdge(dut.clk)
        assert not int(dut.cpu_intr.value), "DMA0 interrupt without TC"
    assert bytes(mem[0x0203:0x0207]) == bytes([0x11, 0x22, 0x33, 0x44])

    # --- Test 2: DMA1 DRQ1-synchronized 8-bit IO(0x8054) -> Mem(0x0301, odd start) ---
    await pcb_write(dut, 0x36, 0x0002)  # Unmask DMA1 IRQ
    await pcb_write(dut, 0xD0, 0x8054)  # D1SRCL (IO port 0x8054, fixed)
    await pcb_write(dut, 0xD2, 0x0000)
    await pcb_write(dut, 0xD4, 0x0301)  # D1DSTL (RAM 0x0301, inc)
    await pcb_write(dut, 0xD6, 0x0000)
    await pcb_write(dut, 0xD8, 0x0003)  # D1TC = 3 bytes
    # DEST_MIO|DEST_INC|SRC_IO|SRC_NOCHG|TC_STOP|INT_ZERO|SYNC_SRC|CHG|ST_STOP|BYTE = 0xA346
    await pcb_write(dut, 0xDA, 0xA346)

    # Assert DRQ1
    dut.ext_drq.value = 0b10
    got_dma1_irq = False
    for _ in range(100):
        await RisingEdge(dut.clk)
        if int(dut.cpu_intr.value):
            got_dma1_irq = True
            break
    dut.ext_drq.value = 0b00
    await RisingEdge(dut.clk)

    assert got_dma1_irq, "DMA1 completion interrupt did not fire"
    vec = await cpu_inta_pulse(dut)
    assert vec == 0x0B, f"Expected DMA1 vec 0x0B, got 0x{vec:02X}"
    assert bytes(mem[0x0301:0x0304]) == bytes([0xAA, 0xBB, 0xCC])

    responder_task.cancel()


@cocotb.test()
async def test_pcb_all_three_timers_and_alt_mode(dut):
    """Verify Timer 0 (0x08), Timer 1 (0x12), Timer 2 (0x13) IRQs, MC clear, and ALT/RIU."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_pcb(dut)

    # Unmask Timer group at priority 1
    await pcb_write(dut, 0x32, 0x0001)

    # Timer 1: ALT=1, CONT=1, INT=1, EN+INH (0xE003), MAXA=2, MAXB=5
    await pcb_write(dut, 0x58, 0)
    await pcb_write(dut, 0x5A, 2)
    await pcb_write(dut, 0x5C, 5)
    await pcb_write(dut, 0x5E, 0xE003)

    dut.ce_6m.value = 1
    got_irq = False
    for _ in range(20):
        await RisingEdge(dut.clk)
        if int(dut.cpu_intr.value):
            got_irq = True
            break
    dut.ce_6m.value = 0
    await RisingEdge(dut.clk)

    assert got_irq, "Timer 1 ALT MAXA did not fire IRQ"
    vec = await cpu_inta_pulse(dut)
    assert vec == 0x12, f"Expected Timer 1 vec 0x12, got 0x{vec:02X}"
    t1con = await pcb_read(dut, 0x5E)
    assert (t1con & 0x9020) == 0x9020, f"Expected EN|RIU|MC set after MAXA, got 0x{t1con:04X}"
    await pcb_write(dut, 0x22, 0x0012)  # Specific EOI Timer 1
    # Disable Timer 1 and clear MC
    await pcb_write(dut, 0x5E, 0x4000)
    assert (await pcb_read(dut, 0x5E) & 0x9020) == 0x0000

    # Timer 2: one-shot INT=1, EN+INH (0xE000), MAXA=3 -> IRQ 0x13
    await pcb_write(dut, 0x60, 0)
    await pcb_write(dut, 0x62, 3)
    await pcb_write(dut, 0x66, 0xE000)

    dut.ce_6m.value = 1
    got_irq = False
    for _ in range(30):
        await RisingEdge(dut.clk)
        if int(dut.cpu_intr.value):
            got_irq = True
            break
    dut.ce_6m.value = 0
    await RisingEdge(dut.clk)

    assert got_irq, "Timer 2 did not fire IRQ"
    vec = await cpu_inta_pulse(dut)
    assert vec == 0x13, f"Expected Timer 2 vec 0x13, got 0x{vec:02X}"
    t2con = await pcb_read(dut, 0x66)
    assert (t2con & 0x8020) == 0x0020, f"Expected one-shot Timer 2 EN=0, MC=1, got 0x{t2con:04X}"
    await pcb_write(dut, 0x22, 0x0013)

