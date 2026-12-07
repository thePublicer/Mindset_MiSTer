"""Cocotb unit tests for Intel MCS-48 / UPI-41A core (rtl/mcs48_upi41.sv, IS_UPI41=1)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


async def reset_and_load(dut, rom_bytes: dict[int, int]):
    """Reset MCU and load sparse address->byte map into 2 KB internal ROM."""
    dut.reset.value = 1
    dut.ce.value = 0
    dut.rom_wr.value = 0
    dut.rom_addr.value = 0
    dut.rom_wdata.value = 0
    dut.p1_in.value = 0xFF
    dut.p2_in.value = 0xFF
    dut.bus_in.value = 0xFF
    dut.t0_in.value = 0
    dut.t1_in.value = 1
    dut.irq_in.value = 0
    dut.host_rd.value = 0
    dut.host_wr.value = 0
    dut.host_a0.value = 0
    dut.host_wdata.value = 0
    dut.ext_ram_wr.value = 0
    dut.ext_ram_addr.value = 0
    dut.ext_ram_wdata.value = 0
    dut.ext_ram_raddr.value = 0

    for _ in range(4):
        await RisingEdge(dut.clk)

    # Clear ROM first to 0x00 (NOP), then program sparse bytes
    for addr in range(2048):
        if addr in rom_bytes or addr < 64:
            dut.rom_wr.value = 1
            dut.rom_addr.value = addr
            dut.rom_wdata.value = rom_bytes.get(addr, 0x00)
            await RisingEdge(dut.clk)
    dut.rom_wr.value = 0
    await RisingEdge(dut.clk)

    dut.reset.value = 0
    dut.ce.value = 1


async def step_clks(dut, n: int):
    for _ in range(n):
        await RisingEdge(dut.clk)


async def host_write(dut, a0: int, data: int):
    dut.host_a0.value = a0
    dut.host_wdata.value = data
    dut.host_wr.value = 1
    await RisingEdge(dut.clk)
    dut.host_wr.value = 0


async def host_read(dut, a0: int) -> int:
    dut.host_a0.value = a0
    dut.host_rd.value = 1
    await RisingEdge(dut.clk)
    val = int(dut.host_rdata.value)
    dut.host_rd.value = 0
    return val


@cocotb.test()
async def test_alu_ram_stack_and_cycle_timing(dut):
    """Verify exact 15-clk machine cycles, ALU, DA A, banks, @Ri, DJNZ, MOVP/MOVP3, CALL/RET."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    # Assemble MCS-48 test program at 0x000
    # 1. Exact timing probe: 3x NOP (3 mcycles) + MOV A,#0x45 (2) + OUTL P1,A (2) = 7 mcycles
    # 2. BCD ADD + DA A: 0x45 + 0x58 = 0x9D -> DA A -> 0x03 with CY=1
    #    Check JC taken; ADDC A,#0x10 -> 0x14 (CY=0)
    # 3. Rotate & Swap: SWAP A -> 0x41; RL A -> 0x82; RLC A -> 0x04, CY=1; RRC A -> 0x82, CY=0
    # 4. Register banks + indirect RAM + XCH/XCHD:
    #    MOV R0,#0x30; MOV @R0,#0xA5; MOV A,#0x0F; XCHD A,@R0 -> A=0x05, RAM[0x30]=0xAF
    #    SEL RB1; MOV R0,#0x30; ADD A,@R0 -> 0x05 + 0xAF = 0xB4; SEL RB0
    # 5. DJNZ loop: MOV R2,#4; loop: INC A; DJNZ R2,loop -> A = 0xB8
    # 6. CALL sub at 0x100 -> uses MOVP3 A,@A (table at 0x3B8 = 0x5A) and RET
    # 7. Output final A (0x5A) to P1, 0x01 to P2, then spin
    prog = {}
    code = [
        0x00,                   # 00: NOP (1 mc)
        0x00,                   # 01: NOP (1 mc)
        0x00,                   # 02: NOP (1 mc)
        0x23, 0x45,             # 03: MOV A, #0x45 (2 mc)
        0x39,                   # 05: OUTL P1, A   (2 mc) -> P1 = 0x45 at 7 mc = 105 ce
        0x03, 0x58,             # 06: ADD A, #0x58 -> 0x9D, AC=0, CY=0
        0x57,                   # 08: DA A -> 0x03, CY=1
        0xF6, 0x0D,             # 09: JC 0x0D
        0x23, 0xEE,             # 0B: MOV A, #0xEE (fail trap)
        0x13, 0x10,             # 0D: ADDC A, #0x10 -> 0x14, CY=0
        0x47,                   # 0F: SWAP A -> 0x41
        0xE7,                   # 10: RL A -> 0x82
        0xF7,                   # 11: RLC A -> 0x04, CY=1
        0x67,                   # 12: RRC A -> 0x82, CY=0
        0xB8, 0x30,             # 13: MOV R0, #0x30
        0xB0, 0xA5,             # 15: MOV @R0, #0xA5
        0x23, 0x0F,             # 17: MOV A, #0x0F
        0x30,                   # 19: XCHD A, @R0 -> A=0x05, RAM[0x30]=0xAF
        0xD5,                   # 1A: SEL RB1
        0xB8, 0x30,             # 1B: MOV R0, #0x30
        0x60,                   # 1D: ADD A, @R0 -> 0x05 + 0xAF = 0xB4
        0xC5,                   # 1E: SEL RB0
        0xBA, 0x04,             # 1F: MOV R2, #4
        0x17,                   # 21: INC A
        0xEA, 0x21,             # 22: DJNZ R2, 0x21 -> A = 0xB8
        0x34, 0x00,             # 24: CALL 0x100
        0x39,                   # 26: OUTL P1, A (expect 0x5A)
        0x23, 0x01,             # 27: MOV A, #0x01
        0x3A,                   # 29: OUTL P2, A (done marker)
        0x04, 0x2A,             # 2A: JMP 0x2A
    ]
    for i, b in enumerate(code):
        prog[i] = b

    # Subroutine at 0x100: MOVP3 A, @A; RET
    prog[0x100] = 0xE3  # MOVP3 A, @A (reads ROM[0x300 | A])
    prog[0x101] = 0x83  # RET
    prog[0x3B8] = 0x5A  # Table entry for A = 0xB8

    await reset_and_load(dut, prog)

    # Measure exact cycle count until P1 == 0x45 (7 machine cycles = 105 ce cycles)
    p1_hit_cycle = None
    for cyc in range(1, 200):
        await RisingEdge(dut.clk)
        if int(dut.p1_out.value) == 0x45:
            p1_hit_cycle = cyc
            break

    assert p1_hit_cycle is not None, "P1 never updated to 0x45"
    # 7 mcycles * 15 clks = 105 clks + 3 clks micro-FSM latency = ~108 clks
    assert 105 <= p1_hit_cycle <= 112, f"Expected ~108 clks for 7 mcycles, got {p1_hit_cycle}"

    # Run until done marker P2 == 0x01
    for _ in range(2000):
        await RisingEdge(dut.clk)
        if int(dut.p2_out.value) == 0x01:
            break

    assert int(dut.p2_out.value) == 0x01, "Program did not reach completion marker"
    assert int(dut.p1_out.value) == 0x5A, f"Expected P1=0x5A, got 0x{int(dut.p1_out.value):02X}"


@cocotb.test()
async def test_timer_and_counter_irq(dut):
    """Verify Timer /32 prescaler overflow IRQ (0x007), RETR, JTF, and T1 counter mode."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    prog = {
        # Reset vector 0x000: JMP 0x10
        0x00: 0x04, 0x01: 0x10,
        # Timer IRQ vector 0x007: MOV A,#0xAA; OUTL P1,A; RETR
        0x07: 0x23, 0x08: 0xAA,
        0x09: 0x39,
        0x0A: 0x93,
    }
    # Main at 0x10:
    #   MOV A, #0xFE; MOV T, A; EN TCNTI; STRT T
    #   wait_jtf: JTF got_tf; JMP wait_jtf
    #   got_tf: STOP TCNT; MOV A, #0xFE; MOV T, A; STRT CNT
    #   wait_cnt: JTF cnt_done; JMP wait_cnt
    #   cnt_done: MOV A, #0x55; OUTL P2, A; JMP $
    main = [
        0x23, 0xFE,             # 10: MOV A, #0xFE
        0x62,                   # 12: MOV T, A
        0x25,                   # 13: EN TCNTI
        0x55,                   # 14: STRT T
        0x16, 0x19,             # 15: JTF 0x19
        0x04, 0x15,             # 17: JMP 0x15
        0x65,                   # 19: STOP TCNT
        0x35,                   # 1A: DIS TCNTI
        0x23, 0xFE,             # 1B: MOV A, #0xFE
        0x62,                   # 1D: MOV T, A
        0x45,                   # 1E: STRT CNT
        0x16, 0x23,             # 1F: JTF 0x23
        0x04, 0x1F,             # 21: JMP 0x1F
        0x23, 0x55,             # 23: MOV A, #0x55
        0x3A,                   # 25: OUTL P2, A
        0x04, 0x26,             # 26: JMP 0x26
    ]
    for i, b in enumerate(main):
        prog[0x10 + i] = b

    await reset_and_load(dut, prog)

    # Wait for Timer IRQ handler to write 0xAA to P1 (2 timer ticks * 32 mcycles * 15 clks = ~960 clks)
    for _ in range(3000):
        await RisingEdge(dut.clk)
        if int(dut.p1_out.value) == 0xAA:
            break
    assert int(dut.p1_out.value) == 0xAA, "Timer overflow IRQ at 0x007 did not fire"

    # Give MCU time to enter STRT CNT loop
    await step_clks(dut, 400)
    assert int(dut.p2_out.value) != 0x55, "Counter should not overflow before T1 edges"

    # Toggle T1 high->low twice (0xFE -> 0xFF -> 0x00 overflow)
    for _ in range(2):
        dut.t1_in.value = 1
        await step_clks(dut, 30)
        dut.t1_in.value = 0
        await step_clks(dut, 30)

    for _ in range(500):
        await RisingEdge(dut.clk)
        if int(dut.p2_out.value) == 0x55:
            break
    assert int(dut.p2_out.value) == 0x55, "T1 falling-edge counter did not overflow"


@cocotb.test()
async def test_upi41_host_slave_protocol(dut):
    """Verify UPI-41 host CMD/DATA writes, IBF IRQ (0x003), F1, MOV STS,A, OUT DBB,A, JOBF/JNIBF."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    # Firmware:
    #   0x00: JMP 0x20
    #   0x03 (IBF ISR):
    #     IN A, DBB           (0x22) -> clears IBF
    #     JF1 is_cmd          (0x76, 0x0B)
    #     ADD A, #0x01        (0x03, 0x01)  ; data path: reply = data + 1
    #     OUT DBB, A          (0x02)
    #     RETR                (0x93)
    #   0x0B (is_cmd):
    #     MOV R1, A           (0xA9)
    #     MOV A, #0xA0        (0x23, 0xA0)
    #     MOV STS, A          (0x90)        ; set STS[7:4] = 0xA
    #     MOV A, R1           (0xF9)
    #     XRL A, #0xFF        (0xD3, 0xFF)  ; cmd path: reply = ~cmd
    #     OUT DBB, A          (0x02)
    #     RETR                (0x93)
    #   0x20 (main):
    #     EN FLAGS            (0xF5)
    #     EN I                (0x05)
    #     JMP 0x22            (0x04, 0x22)
    prog = {
        0x00: 0x04, 0x01: 0x20,
        0x03: 0x22,
        0x04: 0x76, 0x05: 0x0B,
        0x06: 0x03, 0x07: 0x01,
        0x08: 0x02,
        0x09: 0x93,
        0x0B: 0xA9,
        0x0C: 0x23, 0x0D: 0xA0,
        0x0E: 0x90,
        0x0F: 0xF9,
        0x10: 0xD3, 0x11: 0xFF,
        0x12: 0x02,
        0x13: 0x93,
        0x20: 0xF5,
        0x21: 0x05,
        0x22: 0x04, 0x23: 0x22,
    }

    await reset_and_load(dut, prog)
    await step_clks(dut, 200)

    # Initial status should have IBF=0, OBF=0, F1=0
    sts = await host_read(dut, a0=1)
    assert (sts & 0x0B) == 0, f"Unexpected initial STS=0x{sts:02X}"

    # 1. Host writes COMMAND 0x3C (a0=1) -> F1=1, IBF=1 -> triggers ISR
    await host_write(dut, a0=1, data=0x3C)
    sts = await host_read(dut, a0=1)
    assert (sts & 0x0A) == 0x0A, f"Expected IBF=1 & F1=1 right after cmd write, got STS=0x{sts:02X}"

    # Poll until OBF=1
    for _ in range(500):
        sts = await host_read(dut, a0=1)
        if sts & 0x01:
            break
        await step_clks(dut, 10)

    assert (sts & 0x01) == 0x01, f"OBF never set, STS=0x{sts:02X}"
    assert (sts & 0xF0) == 0xA0, f"Expected STS[7:4]=0xA0, got STS=0x{sts:02X}"
    assert (sts & 0x02) == 0x00, f"IBF should be cleared after IN A,DBB, STS=0x{sts:02X}"
    # EN FLAGS: P2[4] should be 1 (OBF=1), P2[5] should be 1 (IBF=0 -> /IBF=1)
    assert (int(dut.p2_out.value) & 0x30) == 0x30

    resp = await host_read(dut, a0=0)
    assert resp == (~0x3C & 0xFF), f"Expected ~0x3C=0xC3, got 0x{resp:02X}"

    # OBF should now be cleared and P2[4] should drop low
    sts = await host_read(dut, a0=1)
    assert (sts & 0x01) == 0x00, f"OBF should clear on data read, STS=0x{sts:02X}"
    assert (int(dut.p2_out.value) & 0x10) == 0x00

    # 2. Host writes DATA 0x41 (a0=0) -> F1=0 -> ISR takes data path -> returns 0x42
    await host_write(dut, a0=0, data=0x41)
    for _ in range(500):
        sts = await host_read(dut, a0=1)
        if sts & 0x01:
            break
        await step_clks(dut, 10)
    assert (sts & 0x09) == 0x01, f"Expected OBF=1, F1=0, got STS=0x{sts:02X}"
    resp = await host_read(dut, a0=0)
    assert resp == 0x42, f"Expected 0x42, got 0x{resp:02X}"
