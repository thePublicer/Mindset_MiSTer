import struct
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


async def load_rom_and_boot(
    dut,
    rom: bytes,
    ranges,
    sys_rom: bytes | None = None,
    snd_rom: bytes | None = None,
    kbd_rom: bytes | None = None,
    cart1_rom: bytes | None = None,
    cart2_rom: bytes | None = None,
    cart_nvram_en: int = 0,
    sys_nvram_en: int = 0,
    rtc: int = 0,
    sys_nvram: bytes | None = None,
    ram_cfg: int = 0,
    vram_cfg: int = 0,
):
    dut.reset.value = 1
    dut.ioctl_download.value = 0
    dut.ioctl_index.value = 0
    dut.ioctl_addr.value = 0
    dut.ioctl_dout.value = 0
    dut.ioctl_wr.value = 0
    dut.ps2_key.value = 0
    dut.ps2_mouse.value = 0
    dut.joystick_0.value = 0
    dut.mouse_port_a.value = 0
    dut.stereo_en.value = 1
    dut.beeper_hz.value = 2400
    dut.rs232_en.value = 1
    dut.sasi_en.value = 1
    dut.cf_en.value = 1
    dut.cf_img_mounted.value = 0
    dut.cf_sd_ack.value = 0
    dut.cart_nvram_en.value = cart_nvram_en
    dut.sys_nvram_en.value = sys_nvram_en
    dut.ram_cfg.value = ram_cfg
    dut.vram_cfg.value = vram_cfg
    dut.rtc.value = rtc
    dut.sys_nvram_raddr.value = 0
    dut.cart_nv_rd_en.value = 0
    dut.cart_nv_rd_sel.value = 0
    dut.cart_nv_rd_addr.value = 0
    dut.bk_nv_wr.value = 0
    dut.bk_nv_sel.value = 0
    dut.bk_nv_addr.value = 0
    dut.bk_nv_wdata.value = 0
    dut.ext_ram_rdata.value = 0
    dut.ext_ram_ack.value = 0
    dut.uart_rxd.value = 1
    dut.uart_cts.value = 0
    dut.uart_dsr.value = 0
    dut.img_mounted.value = 0
    dut.img_readonly.value = 0
    dut.img_size.value = 0
    dut.sd_ack.value = 0
    dut.sd_buff_addr.value = 0
    dut.sd_buff_dout.value = 0
    dut.sd_buff_wr.value = 0
    dut.ext_int.value = 0
    dut.ext_drq.value = 0
    dut.tmrin.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk_sys)

    # Index 0: BIOS (32 KB or 64 KB) + optional System MCU ROM (0x8000 for 32K, 0x10000 for 64K)
    dut.ioctl_download.value = 1
    dut.ioctl_index.value = 0
    for r in ranges:
        for addr in r:
            dut.ioctl_addr.value = addr
            dut.ioctl_dout.value = rom[addr]
            dut.ioctl_wr.value = 1
            await RisingEdge(dut.clk_sys)
    if sys_rom is not None:
        sys_base = 0x10000 if len(rom) > 0x9800 else 0x8000
        for i, b in enumerate(sys_rom):
            dut.ioctl_addr.value = sys_base + i
            dut.ioctl_dout.value = b
            dut.ioctl_wr.value = 1
            await RisingEdge(dut.clk_sys)
    dut.ioctl_wr.value = 0
    dut.ioctl_download.value = 0
    await RisingEdge(dut.clk_sys)

    # Separate indices for Sound (2), Keyboard (3), Cart 1 (4), Cart 2 (5), System NVRAM (6)
    for idx, blob in ((2, snd_rom), (3, kbd_rom), (4, cart1_rom), (5, cart2_rom), (6, sys_nvram)):
        if blob is not None:
            dut.ioctl_download.value = 1
            dut.ioctl_index.value = idx
            for i, b in enumerate(blob):
                dut.ioctl_addr.value = i
                dut.ioctl_dout.value = b
                dut.ioctl_wr.value = 1
                await RisingEdge(dut.clk_sys)
            dut.ioctl_wr.value = 0
            dut.ioctl_download.value = 0
            await RisingEdge(dut.clk_sys)

    dut.reset.value = 0


def build_smoke_rom() -> bytes:
    """Build a 32 KB BIOS ROM exercising 80186 ISA, SETALC, RAM, VRAM, and I/O."""
    rom = bytearray(b"\x90" * 0x8000)

    code = bytearray([
        0x31, 0xC0,             # xor ax, ax
        0x8E, 0xD0,             # mov ss, ax
        0x8E, 0xD8,             # mov ds, ax
        0xBC, 0x00, 0x10,       # mov sp, 0x1000

        # 1) 80186 PUSH imm16 + POP AX -> AX = 0x1234
        0x68, 0x34, 0x12,       # push 0x1234
        0x58,                   # pop ax

        # 2) 80186 SHL AX, 4 -> AX = 0x2340
        0xC1, 0xE0, 0x04,       # shl ax, 4
        0xBA, 0x00, 0x90,       # mov dx, 0x9000
        0xEF,                   # out dx, ax

        # 3) 80186 IMUL BX, AX, 3 -> BX = 0x69C0
        0x6B, 0xD8, 0x03,       # imul bx, ax, 3
        0x89, 0xD8,             # mov ax, bx
        0xBA, 0x02, 0x90,       # mov dx, 0x9002
        0xEF,                   # out dx, ax

        # 4) 80186 PUSHA / POPA
        0x60,                   # pusha
        0xB8, 0xAD, 0xDE,       # mov ax, 0xDEAD
        0x61,                   # popa
        0xBA, 0x04, 0x90,       # mov dx, 0x9004
        0xEF,                   # out dx, ax

        # 5) Undocumented SETALC (0xD6)
        0xB8, 0x55, 0xAA,       # mov ax, 0xAA55
        0xF9,                   # stc
        0xD6,                   # setalc -> 0xAAFF
        0xBA, 0x06, 0x90,       # mov dx, 0x9006
        0xEF,                   # out dx, ax

        0xF8,                   # clc
        0xD6,                   # setalc -> 0xAA00
        0xBA, 0x08, 0x90,       # mov dx, 0x9008
        0xEF,                   # out dx, ax

        # 6) System RAM write + readback at 0000:0200
        0xB8, 0xBE, 0xBA,       # mov ax, 0xBABE
        0xA3, 0x00, 0x02,       # mov [0x0200], ax
        0x31, 0xC0,             # xor ax, ax
        0xA1, 0x00, 0x02,       # mov ax, [0x0200]
        0xBA, 0x0A, 0x90,       # mov dx, 0x900A
        0xEF,                   # out dx, ax

        # 7) VRAM write + readback at B800:0000
        0xB8, 0x00, 0xB8,       # mov ax, 0xB800
        0x8E, 0xC0,             # mov es, ax
        0xB8, 0xCE, 0xFA,       # mov ax, 0xFACE
        0x26, 0xA3, 0x00, 0x00, # mov es:[0x0000], ax
        0x31, 0xC0,             # xor ax, ax
        0x26, 0xA1, 0x00, 0x00, # mov ax, es:[0x0000]
        0xBA, 0x0C, 0x90,       # mov dx, 0x900C
        0xEF,                   # out dx, ax

        0xF4,                   # hlt
    ])
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


def build_pcb_integration_rom() -> bytes:
    """Build a 32 KB ROM where s80x86 installs real IVT handlers and exercises
    the integrated 80186 PCB: Timer 0 IRQ (0x08), DMA0 Mem->Mem copy + IRQ (0x0A),
    external INT0 IRQ (0x0C), and PCB relocation from 0xFF00 -> 0xFE00.
    """
    rom = bytearray(b"\x90" * 0x8000)

    def out_imm(buf: bytearray, port: int, val: int):
        buf += bytes([0xBA]) + struct.pack("<H", port)
        buf += bytes([0xB8]) + struct.pack("<H", val)
        buf += bytes([0xEF])  # out dx, ax

    def set_ivt(buf: bytearray, vec: int, offset: int, seg: int = 0xF800):
        addr = vec * 4
        buf += bytes([0xC7, 0x06]) + struct.pack("<HH", addr, offset)
        buf += bytes([0xC7, 0x06]) + struct.pack("<HH", addr + 2, seg)

    # Place ISRs at fixed offsets inside F800 segment
    ISR_TMR0 = 0x0200
    ISR_DMA0 = 0x0240
    ISR_INT0 = 0x0280

    # --- Main program at F800:0000 ---
    code = bytearray([
        0xFA,                   # cli
        0x31, 0xC0,             # xor ax, ax
        0x8E, 0xD0,             # mov ss, ax
        0x8E, 0xD8,             # mov ds, ax
        0xBC, 0x00, 0x10,       # mov sp, 0x1000
    ])

    # Clear shared completion flags in RAM [0x0300]=tmr, [0x0302]=dma, [0x0304]=ext0
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0302, 0)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0304, 0)

    # Install IVT entries for Timer0 (0x08), DMA0 (0x0A), INT0 (0x0C)
    set_ivt(code, 0x08, ISR_TMR0)
    set_ivt(code, 0x0A, ISR_DMA0)
    set_ivt(code, 0x0C, ISR_INT0)

    # Unmask Timer (pri 1), DMA0 (pri 2), INT0 (pri 3)
    out_imm(code, 0xFF32, 0x0001)  # TCUCON
    out_imm(code, 0xFF34, 0x0002)  # DMA0CON
    out_imm(code, 0xFF38, 0x0003)  # I0CON

    # Configure Timer 0: CMPA=4, EN+INH+INT one-shot (0xE000)
    out_imm(code, 0xFF52, 0x0004)
    out_imm(code, 0xFF56, 0xE000)

    # Seed RAM source buffer at 0x0400..0x0407 with 4 words
    for i, w in enumerate([0x1122, 0x3344, 0x5566, 0x7788]):
        code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0400 + 2 * i, w)

    # Configure DMA0: 4 words from 0x0400 -> 0x0500, unsync, TC_STOP+INT_ZERO+CHG+ST_STOP+WORD (0xB707)
    out_imm(code, 0xFFC0, 0x0400)
    out_imm(code, 0xFFC2, 0x0000)
    out_imm(code, 0xFFC4, 0x0500)
    out_imm(code, 0xFFC6, 0x0000)
    out_imm(code, 0xFFC8, 0x0004)
    out_imm(code, 0xFFCA, 0xB707)

    # Enable interrupts and signal ready for external INT0 on port 0x9000
    code += bytes([0xFB])  # sti
    out_imm(code, 0x9000, 0x0001)

    # Spin until all three ISRs set [0x0300], [0x0302], [0x0304]
    wait_loop = len(code)
    code += bytes([0xA1]) + struct.pack("<H", 0x0300)        # mov ax, [0x0300]
    code += bytes([0x23, 0x06]) + struct.pack("<H", 0x0302)  # and ax, [0x0302]
    code += bytes([0x23, 0x06]) + struct.pack("<H", 0x0304)  # and ax, [0x0304]
    code += bytes([0x85, 0xC0])                              # test ax, ax
    rel = (wait_loop - (len(code) + 2)) & 0xFF
    code += bytes([0x74, rel])                               # jz wait_loop

    # Relocate PCB from 0xFF00 -> 0xFE00 and read back RELREG at 0xFEFE
    out_imm(code, 0xFFFE, 0x20FE)
    code += bytes([0xBA]) + struct.pack("<H", 0xFEFE)        # mov dx, 0xFEFE
    code += bytes([0xED])                                    # in ax, dx
    code += bytes([0xBA]) + struct.pack("<H", 0x9018)        # mov dx, 0x9018
    code += bytes([0xEF])                                    # out dx, ax (expect 0x20FE)
    code += bytes([0xF4])                                    # hlt

    rom[0:len(code)] = code

    # --- ISR Timer 0 (INT 0x08) ---
    isr0 = bytearray([0x50, 0x52])  # push ax; push dx
    out_imm(isr0, 0x9010, 0x1111)
    isr0 += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 1)
    out_imm(isr0, 0xFF22, 0x8000)   # non-specific EOI
    isr0 += bytes([0x5A, 0x58, 0xCF])  # pop dx; pop ax; iret
    rom[ISR_TMR0:ISR_TMR0 + len(isr0)] = isr0

    # --- ISR DMA 0 (INT 0x0A) ---
    isr_dma = bytearray([0x50, 0x52])  # push ax; push dx
    isr_dma += bytes([0xA1]) + struct.pack("<H", 0x0506)       # mov ax, [0x0506] (last copied word)
    isr_dma += bytes([0xBA]) + struct.pack("<H", 0x9012)       # mov dx, 0x9012
    isr_dma += bytes([0xEF])                                   # out dx, ax (expect 0x7788)
    isr_dma += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0302, 1)
    out_imm(isr_dma, 0xFF22, 0x000A)   # specific EOI for DMA0
    isr_dma += bytes([0x5A, 0x58, 0xCF])
    rom[ISR_DMA0:ISR_DMA0 + len(isr_dma)] = isr_dma

    # --- ISR External INT0 (INT 0x0C) ---
    isr_ext = bytearray([0x50, 0x52])  # push ax; push dx
    out_imm(isr_ext, 0x9014, 0xC00C)
    isr_ext += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0304, 1)
    out_imm(isr_ext, 0xFF22, 0x000C)   # specific EOI for INT0
    isr_ext += bytes([0x5A, 0x58, 0xCF])
    rom[ISR_INT0:ISR_INT0 + len(isr_ext)] = isr_ext

    # Reset vector: JMP FAR F800:0000
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


@cocotb.test()
async def test_s80x86_80186_isa_and_memory_map(dut):
    """Boot s80x86 inside mindset_top via ioctl BIOS load and verify 80186 ISA + memory map."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = build_smoke_rom()
    await load_rom_and_boot(dut, rom, [range(0, 128), range(0x7FF0, 0x8000)])

    io_writes = {}
    halted = False
    for _ in range(4000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            halted = True
            break

    assert halted, f"CPU did not reach HLT; io_writes={io_writes}"
    expected = {
        0x9000: 0x2340,
        0x9002: 0x69C0,
        0x9004: 0x69C0,
        0x9006: 0xAAFF,
        0x9008: 0xAA00,
        0x900A: 0xBABE,
        0x900C: 0xFACE,
    }
    for port, exp in expected.items():
        got = io_writes.get(port)
        assert got == exp, f"Port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"


@cocotb.test()
async def test_s80x86_with_pcb_irq_timer_dma_reloc(dut):
    """End-to-end CPU + 80186 PCB integration: real IVT, Timer0 IRQ, DMA0 copy+IRQ, INT0, RELREG."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = build_pcb_integration_rom()
    await load_rom_and_boot(dut, rom, [range(0, 0x300), range(0x7FF0, 0x8000)])

    io_writes = {}
    halted = False
    ext0_pulsed = False

    for _ in range(8000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            port = int(dut.dbg_last_io_addr.value)
            val = int(dut.dbg_last_io_data.value)
            io_writes[port] = val
            # Once CPU reports STI ready on 0x9000, pulse external INT0
            if port == 0x9000 and not ext0_pulsed:
                dut.ext_int.value = 0b0001
                ext0_pulsed = True
        elif ext0_pulsed:
            dut.ext_int.value = 0b0000

        if int(dut.dbg_cpu_halted.value):
            halted = True
            break

    assert halted, f"CPU did not complete PCB integration test; io_writes={io_writes}"
    expected = {
        0x9010: 0x1111,  # Timer 0 ISR (INT 0x08) executed
        0x9012: 0x7788,  # DMA0 copied 4 words 0x0400->0x0500 and fired INT 0x0A
        0x9014: 0xC00C,  # External INT0 ISR (INT 0x0C) executed
        0x9018: 0x20FE,  # PCB relocated from 0xFF00 -> 0xFE00 and read back
    }
    for port, exp in expected.items():
        got = io_writes.get(port)
        assert got == exp, f"Port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"


def build_escape_trap_rom():
    """ESC opcodes with RELREG.ET = 0 and 1. The INT 7 handler counts, reports the pushed IP on
    port 0x9000 and returns behind the instruction."""
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray([
        0x31, 0xC0, 0x8E, 0xD0, 0x8E, 0xD8,              # xor ax, ax; mov ss, ax; mov ds, ax
        0xBC, 0x00, 0x10,                                # mov sp, 0x1000
        0xC7, 0x06, 0x1C, 0x00, 0x00, 0x01,              # INT 7 -> F800:0100
        0xC7, 0x06, 0x1E, 0x00, 0x00, 0xF8,
        0xC7, 0x06, 0x18, 0x00, 0x40, 0x01,              # INT 6 -> F800:0140
        0xC7, 0x06, 0x1A, 0x00, 0x00, 0xF8,
        0x31, 0xDB,                                      # xor bx, bx (count)
        0xD8, 0xC0,                                      # ESC, ET = 0
        0x89, 0xD8, 0xBA, 0x10, 0x90, 0xEF,              # out 0x9010, bx
        0xBA, 0xFE, 0xFF, 0xB8, 0xFF, 0xA0, 0xEF,        # RELREG = 0xA0FF: ET = 1
    ])
    code += bytes([0xBD, 0x02, 0x00])                    # mov bp, 2 (length)
    plain = len(code)
    code += bytes([0xDF, 0xE0])                          # ESC 7, register
    code += bytes([0x89, 0xD8, 0xBA, 0x12, 0x90, 0xEF])  # out 0x9012, bx
    code += bytes([0xBD, 0x05, 0x00])                    # mov bp, 5
    prefixed = len(code)
    code += bytes([0x26, 0xD9, 0x06, 0x00, 0x02])        # ESC 1, es:[0x0200]
    code += bytes([0x89, 0xD8, 0xBA, 0x14, 0x90, 0xEF])  # out 0x9014, bx
    code += bytes([0xF4])
    rom[0:len(code)] = code
    handler = bytes([
        0x43, 0x58, 0x50,                                # inc bx; pop ax; push ax
        0x89, 0xDA, 0xD1, 0xE2, 0x81, 0xC2, 0xFE, 0x8F,  # dx = 0x8FFE + 2 * bx
        0xEF, 0x58, 0x01, 0xE8, 0x50, 0xCF,              # out dx, ax; return to ax + bp
    ])
    rom[0x100:0x100 + len(handler)] = handler
    rom[0x140:0x146] = bytes([0xBA, 0x16, 0x90, 0xEF, 0xF4, 0x90])  # INT 6 must not happen
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom), plain, prefixed


@cocotb.test()
async def test_s80x86_escape_trap(dut):
    """RELREG bit 15 (ET) makes ESC opcodes raise INT 7 with the address of the instruction."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())
    rom, plain, prefixed = build_escape_trap_rom()
    await load_rom_and_boot(dut, rom, [range(0, 0x150), range(0x7FF0, 0x8000)])
    io_writes = {}
    for _ in range(4000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            break
    io_writes.pop(0xFFFE, None)
    assert io_writes == {0x9010: 0, 0x9000: plain, 0x9012: 1, 0x9002: prefixed, 0x9014: 2}


def build_mcu_integration_roms():
    """Build BIOS + System i8042 + Sound i8042 + Keyboard i8749 test ROMs."""
    # 1. Keyboard i8749 ROM: scan K06 'A', pull kbd_tx (P2[6]) LOW when pressed
    kbd_rom = bytes([
        0x23, 0xBF,         # 00: MOV A, #0xBF (select K06)
        0x39,               # 02: OUTL P1, A
        0x08,               # 03: INS A, BUS
        0xD3, 0xFB,         # 04: XRL A, #0xFB ('A' = bit 2 low)
        0xC6, 0x0D,         # 06: JZ 0x0D
        0x23, 0xFF,         # 08: MOV A, #0xFF (kbd_tx = 1)
        0x3A,               # 0A: OUTL P2, A
        0x04, 0x00,         # 0B: JMP 0x00
        0x23, 0xBF,         # 0D: MOV A, #0xBF (kbd_tx = 0)
        0x3A,               # 0F: OUTL P2, A
        0x04, 0x00,         # 10: JMP 0x00
    ])

    # 2. System i8042 ROM: handles cmds 0x01 (ID mode + LEDs), 0x02 (active mode + T0), 0x03 (INT3)
    sys_rom = bytes([
        0xD6, 0x00,         # 00: JNIBF 0x00
        0x22,               # 02: IN A, DBB
        0xA8,               # 03: MOV R0, A
        0xD3, 0x01,         # 04: XRL A, #0x01
        0x96, 0x10,         # 06: JNZ 0x10
        0x23, 0xBA,         # 08: MOV A, #0xBA (yellow=1, green=0, red=1, id_mode=1, int3=0)
        0x3A,               # 0A: OUTL P2, A
        0x23, 0x11,         # 0B: MOV A, #0x11
        0x02,               # 0D: OUT DBB, A
        0x04, 0x00,         # 0E: JMP 0x00
        0xF8,               # 10: MOV A, R0
        0xD3, 0x02,         # 11: XRL A, #0x02
        0x96, 0x23,         # 13: JNZ 0x23
        0x23, 0xFA,         # 15: MOV A, #0xFA (id_mode=0)
        0x3A,               # 17: OUTL P2, A
        0x26, 0x1E,         # 18: JNT0 0x1E (kbd_tx == 0 -> key detected)
        0x23, 0x00,         # 1A: MOV A, #0x00
        0x04, 0x20,         # 1C: JMP 0x20
        0x23, 0xA1,         # 1E: MOV A, #0xA1
        0x02,               # 20: OUT DBB, A
        0x04, 0x00,         # 21: JMP 0x00
        0x23, 0x7A,         # 23: MOV A, #0x7A (P2[7]=0 -> INT3=1)
        0x3A,               # 25: OUTL P2, A
        0x23, 0x33,         # 26: MOV A, #0x33
        0x02,               # 28: OUT DBB, A
        0x04, 0x00,         # 29: JMP 0x00
    ])

    # 3. Sound i8042 ROM (shared by on-board 0x82A0 and Slot 0 stereo 0x8080)
    snd_rom = bytes([
        0xD6, 0x00,         # 00: JNIBF 0x00
        0x22,               # 02: IN A, DBB
        0x76, 0x08,         # 03: JF1 0x08 (a0=1 -> volume P2)
        0x39,               # 05: OUTL P1, A (a0=0 -> wave P1)
        0x04, 0x09,         # 06: JMP 0x09
        0x3A,               # 08: OUTL P2, A
        0x02,               # 09: OUT DBB, A (echo)
        0x04, 0x00,         # 0A: JMP 0x00
    ])

    # 4. Main 80186 BIOS ROM
    rom = bytearray(b"\x90" * 0x8000)

    def out16(buf: bytearray, port: int, val: int):
        buf += bytes([0xBA]) + struct.pack("<H", port)
        buf += bytes([0xB8]) + struct.pack("<H", val)
        buf += bytes([0xEF])  # out dx, ax

    def mcu_xfer(buf: bytearray, base: int, a0_off: int, val: int):
        # Write byte val to base+a0_off, poll base+2 bit 0 (OBF), read byte from base+0 -> AL (AH=0)
        buf += bytes([0xBA]) + struct.pack("<H", base + a0_off)
        buf += bytes([0xB0, val & 0xFF])        # mov al, val
        buf += bytes([0xEE])                    # out dx, al
        buf += bytes([0xBA]) + struct.pack("<H", base + 2)
        poll = len(buf)
        buf += bytes([0xEC])                    # in al, dx
        buf += bytes([0xA8, 0x01])              # test al, 1
        rel = (poll - (len(buf) + 2)) & 0xFF
        buf += bytes([0x74, rel])               # jz poll
        buf += bytes([0xBA]) + struct.pack("<H", base)
        buf += bytes([0x31, 0xC0])              # xor ax, ax
        buf += bytes([0xEC])                    # in al, dx

    ISR_INT3 = 0x0200

    code = bytearray([
        0xFA,                                   # cli
        0x31, 0xC0,                             # xor ax, ax
        0x8E, 0xD0,                             # mov ss, ax
        0x8E, 0xD8,                             # mov ds, ax
        0xBC, 0x00, 0x10,                       # mov sp, 0x1000
    ])
    # Clear [0x0300] flag and install IVT vector 0x0F (INT3)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0F * 4, ISR_INT3)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0F * 4 + 2, 0xF800)
    out16(code, 0xFF3E, 0x0002)                 # I3CON: unmask INT3, pri 2
    code += bytes([0xFB])                       # sti

    # Step 1: Send CMD 0x01 to System i8042 (LEDs + module_id_mode=1) -> reply 0x11
    mcu_xfer(code, 0x8280, 2, 0x01)
    code += bytes([0xBA]) + struct.pack("<H", 0x9020)
    code += bytes([0xEF])

    # Step 2: Read Slot 0 ID at 0x8080 -> expect 0x0013
    code += bytes([0xBA]) + struct.pack("<H", 0x8080)
    code += bytes([0x31, 0xC0, 0xEC])           # xor ax, ax; in al, dx
    code += bytes([0xBA]) + struct.pack("<H", 0x9022)
    code += bytes([0xEF])

    # Step 3: Send CMD 0x02 to System i8042 (module_id_mode=0 + sample T0=kbd_tx) -> reply 0xA1
    mcu_xfer(code, 0x8280, 2, 0x02)
    code += bytes([0xBA]) + struct.pack("<H", 0x9024)
    code += bytes([0xEF])

    # Step 4: Program On-board Sound (0x82A0) and Slot 0 Stereo Sound (0x8080)
    mcu_xfer(code, 0x82A0, 0, 0xC0)             # Left wave = +64
    mcu_xfer(code, 0x82A0, 2, 0x40)             # Left vol  =  64 -> +4096
    mcu_xfer(code, 0x8080, 0, 0x40)             # Right wave = -64
    mcu_xfer(code, 0x8080, 2, 0x80)             # Right vol  = 128 -> -8192
    code += bytes([0xBA]) + struct.pack("<H", 0x9026)
    code += bytes([0xEF])                       # report stereo echo (0x80)

    # Step 5: Send CMD 0x03 to System i8042 -> asserts INT3 (P2[7]=0)
    mcu_xfer(code, 0x8280, 2, 0x03)

    # Wait until INT3 ISR sets [0x0300]
    wait_int3 = len(code)
    code += bytes([0xA1]) + struct.pack("<H", 0x0300)
    code += bytes([0x85, 0xC0])
    rel = (wait_int3 - (len(code) + 2)) & 0xFF
    code += bytes([0x74, rel])
    code += bytes([0xF4])                       # hlt

    rom[0:len(code)] = code

    # ISR INT3 (vector 0x0F)
    isr3 = bytearray([0x50, 0x52])              # push ax; push dx
    out16(isr3, 0x9028, 0x3333)
    isr3 += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 1)
    out16(isr3, 0xFF22, 0x000F)                 # specific EOI for INT3
    isr3 += bytes([0x5A, 0x58, 0xCF])           # pop dx; pop ax; iret
    rom[ISR_INT3:ISR_INT3 + len(isr3)] = isr3

    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom), sys_rom, snd_rom, kbd_rom


@cocotb.test()
async def test_s80x86_with_phase5_mcus(dut):
    """End-to-end 80186 + System/Sound/Stereo/Keyboard MCUs + multi-ROM ioctl + INT3 + DACs."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    bios_rom, sys_rom, snd_rom, kbd_rom = build_mcu_integration_roms()
    await load_rom_and_boot(
        dut,
        bios_rom,
        [range(0, 0x260), range(0x7FF0, 0x8000)],
        sys_rom=sys_rom,
        snd_rom=snd_rom,
        kbd_rom=kbd_rom,
    )

    # Press PS/2 'A' (scancode 0x1C, pressed=1, toggle=1) right after boot
    await RisingEdge(dut.clk_sys)
    dut.ps2_key.value = (1 << 10) | (1 << 9) | 0x1C

    io_writes = {}
    halted = False
    for _ in range(30000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            halted = True
            break

    assert halted, f"CPU did not complete Phase 5 MCU integration test; io_writes={io_writes}"
    expected = {
        0x9020: 0x0011,  # System i8042 CMD 0x01 reply
        0x9022: 0x0013,  # Slot 0 Stereo Sound Module ID while sys_p2[6]==0
        0x9024: 0x00A1,  # Keyboard i8749 'A' -> kbd_tx=0 -> System i8042 T0=0
        0x9026: 0x0080,  # Slot 0 Stereo Sound i8042 active echo after sys_p2[6]==1
        0x9028: 0x3333,  # INT3 ISR (vector 0x0F) fired from System i8042 P2[7]=0
    }
    for port, exp in expected.items():
        got = io_writes.get(port)
        assert got == exp, f"Port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"

    # Verify front-panel LEDs from System i8042 P2[2:0] = 3'b010 (active-low -> Y=1, G=0, R=1)
    assert int(dut.led_yellow.value) == 1
    assert int(dut.led_green.value) == 0
    assert int(dut.led_red.value) == 1

    # Allow 187.5 kHz boxcar + 6th-order Butterworth SVF to settle (~0.52 ms; 14.6 Hz DC blocker retains ~95%)
    for _ in range(15000):
        await RisingEdge(dut.clk_sys)

    # Verify stereo 16-bit signed PCM audio outputs
    al = int(dut.audio_l.value)
    ar = int(dut.audio_r.value)
    al_s = al - 0x10000 if al & 0x8000 else al
    ar_s = ar - 0x10000 if ar & 0x8000 else ar
    assert 3700 <= al_s <= 4400, f"Expected audio_l~+3900 (+4096 step), got {al_s}"
    assert -8800 <= ar_s <= -7300, f"Expected audio_r~-7800 (-8192 step), got {ar_s}"


def build_phase6_iotrap_fdc_rom() -> bytes:
    """Build 80186 BIOS ROM testing IBM PC I/O Trap (DMA1+INT0) and Floppy Boot Sector DMA1 load."""
    rom = bytearray(b"\x90" * 0x8000)

    def out16(buf: bytearray, port: int, val: int):
        buf += bytes([0xBA]) + struct.pack("<H", port)
        buf += bytes([0xB8]) + struct.pack("<H", val)
        buf += bytes([0xEF])  # out dx, ax

    def out8(buf: bytearray, port: int, val: int):
        buf += bytes([0xBA]) + struct.pack("<H", port)
        buf += bytes([0xB0, val & 0xFF])
        buf += bytes([0xEE])  # out dx, al

    def fdc_write(buf: bytearray, val: int):
        # Poll MSR (0x8060) until (AL & 0xC0) == 0x80, then write val to 0x8062
        buf += bytes([0xBA]) + struct.pack("<H", 0x8060)
        poll = len(buf)
        buf += bytes([0xEC, 0x24, 0xC0, 0x3C, 0x80])  # in al,dx; and al,0xC0; cmp al,0x80
        rel = (poll - (len(buf) + 2)) & 0xFF
        buf += bytes([0x75, rel])                      # jne poll
        out8(buf, 0x8062, val)

    def fdc_read(buf: bytearray):
        # Poll MSR (0x8060) until (AL & 0xC0) == 0xC0, then read 0x8062 -> AL
        buf += bytes([0xBA]) + struct.pack("<H", 0x8060)
        poll = len(buf)
        buf += bytes([0xEC, 0x24, 0xC0, 0x3C, 0xC0])  # in al,dx; and al,0xC0; cmp al,0xC0
        rel = (poll - (len(buf) + 2)) & 0xFF
        buf += bytes([0x75, rel])                      # jne poll
        buf += bytes([0xBA]) + struct.pack("<H", 0x8062)
        buf += bytes([0xEC])                           # in al, dx

    def wait_int0(buf: bytearray):
        loop = len(buf)
        buf += bytes([0xA1]) + struct.pack("<H", 0x0300)
        buf += bytes([0x85, 0xC0])
        rel = (loop - (len(buf) + 2)) & 0xFF
        buf += bytes([0x74, rel])

    ISR_INT0 = 0x0380

    code = bytearray([
        0xFA,                                   # cli
        0x31, 0xC0,                             # xor ax, ax
        0x8E, 0xD0,                             # mov ss, ax
        0x8E, 0xD8,                             # mov ds, ax
        0xBC, 0x00, 0x10,                       # mov sp, 0x1000
    ])

    # Clear [0x0300] INT0 counter & install IVT vector 0x0C (INT0)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0C * 4, ISR_INT0)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0C * 4 + 2, 0xF800)
    out16(code, 0xFF38, 0x0001)                 # I0CON: unmask INT0, pri 1
    code += bytes([0xFB])                       # sti

    # ---- Part 1: IBM PC I/O Trap (0x804C disable / 0x8044 enable + OUT 0x03D8 -> DMA1 -> INT0) ----
    # Disable I/O trap via read of 0x804C; OUT 0x0000 must NOT trigger trap/DRQ1/INT0
    code += bytes([0xBA]) + struct.pack("<H", 0x804C)
    code += bytes([0xEC])                       # in al, 0x804C (disable I/O trap & flush FIFO)
    out16(code, 0x0000, 0xDEAD)                 # Must be ignored while trap disabled!

    # Program DMA1 for trapped I/O FIFO (0x8040 -> RAM 0x0600) and re-enable via OUT 0x8044
    out16(code, 0xFFD0, 0x8040)                 # D1SRCL = 0x8040 (IO)
    out16(code, 0xFFD2, 0x0000)                 # D1SRCH = 0
    out16(code, 0xFFD4, 0x0600)                 # D1DSTL = 0x0600 (RAM)
    out16(code, 0xFFD6, 0x0000)                 # D1DSTH = 0
    out16(code, 0xFFD8, 0x0002)                 # D1TC   = 2 words
    out16(code, 0xFFDA, 0xA247)                 # D1CON  = Mem dst inc, IO src fix, TC, DRQ1, START, WORD
    out16(code, 0x8044, 0x8040)                 # Enable I/O trap

    # Trigger IBM PC I/O trap write at 0x03D8
    out16(code, 0x03D8, 0x1234)
    wait_int0(code)

    # Report captured trap words [0x0600] (addr) and [0x0602] (data) on 0x9030 & 0x9032
    code += bytes([0xA1]) + struct.pack("<H", 0x0600)
    code += bytes([0xBA]) + struct.pack("<H", 0x9030)
    code += bytes([0xEF])
    code += bytes([0xA1]) + struct.pack("<H", 0x0602)
    code += bytes([0xBA]) + struct.pack("<H", 0x9032)
    code += bytes([0xEF])

    # ---- Part 2: Intel i8272A FDC Reset + Recalibrate + Boot Sector DMA1 Load -> 0x7C00 ----
    # Pulse FDC reset (0x06), release reset keeping Motor A ON (0x02), clear 0x805C, wait for delayed reset INT0
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0)
    out8(code, 0x8050, 0x06)                    # FDC reset + Motor A ON
    out8(code, 0x8050, 0x02)                    # Release reset, Motor A ON
    code += bytes([0xBA]) + struct.pack("<H", 0x805C)
    code += bytes([0xED])                       # in ax, 0x805C (clear any stale IRQ)
    wait_int0(code)                             # Must receive delayed ~100us reset IRQ!
    for _ in range(4):
        fdc_write(code, 0x08)                   # Drain 4x SENSE INTERRUPT STATUS
        fdc_read(code)
        fdc_read(code)

    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0)
    fdc_write(code, 0x07)                       # RECALIBRATE
    fdc_write(code, 0x00)                       # Drive 0
    wait_int0(code)

    # SENSE INTERRUPT STATUS (0x08) -> AL=ST0, AH=PCN -> report on 0x9034
    fdc_write(code, 0x08)
    fdc_read(code)
    code += bytes([0x88, 0xC3])                 # mov bl, al (ST0)
    fdc_read(code)
    code += bytes([0x88, 0xC7])                 # mov bh, al (PCN)
    code += bytes([0x89, 0xD8])                 # mov ax, bx
    code += bytes([0xBA]) + struct.pack("<H", 0x9034)
    code += bytes([0xEF])

    # Program FDC DMA count (511) & 80186 DMA1 (0x8054 IO -> 0x7C00 RAM, 512 bytes, BYTE mode)
    code += bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0)
    out16(code, 0x8058, 511)                    # TC on 512th byte
    out16(code, 0xFFD0, 0x8054)                 # D1SRCL = 0x8054 (FDC DMA)
    out16(code, 0xFFD2, 0x0000)
    out16(code, 0xFFD4, 0x7C00)                 # D1DSTL = 0x7C00 (boot sector buffer)
    out16(code, 0xFFD6, 0x0000)
    out16(code, 0xFFD8, 512)                    # D1TC   = 512 bytes
    out16(code, 0xFFDA, 0xA246)                 # D1CON  = Mem dst inc, IO src fix, TC, DRQ1, START, BYTE

    # Issue MFM READ DATA (C=0, H=0, R=1, N=2, EOT=9)
    for b in [0x46, 0x00, 0x00, 0x00, 0x01, 0x02, 0x09, 0x2A, 0xFF]:
        fdc_write(code, b)
    wait_int0(code)

    # Read 7 result bytes; report {ST1, ST0} on 0x9036
    fdc_read(code)
    code += bytes([0x88, 0xC3])                 # mov bl, al (ST0)
    fdc_read(code)
    code += bytes([0x88, 0xC7])                 # mov bh, al (ST1)
    for _ in range(5):
        fdc_read(code)
    code += bytes([0x89, 0xD8])                 # mov ax, bx
    code += bytes([0xBA]) + struct.pack("<H", 0x9036)
    code += bytes([0xEF])

    # Verify loaded boot sector words at 0x7C00 and 0x7DFE (0xAA55 signature)
    code += bytes([0xA1]) + struct.pack("<H", 0x7C00)
    code += bytes([0xBA]) + struct.pack("<H", 0x9038)
    code += bytes([0xEF])
    code += bytes([0xA1]) + struct.pack("<H", 0x7DFE)
    code += bytes([0xBA]) + struct.pack("<H", 0x903A)
    code += bytes([0xEF])

    code += bytes([0xF4])                       # hlt
    assert len(code) <= ISR_INT0
    rom[0:len(code)] = code

    # Shared INT0 ISR (vector 0x0C): clear trap & FDC IRQ latches, increment [0x0300], EOI
    isr0 = bytearray([0x50, 0x52])              # push ax; push dx
    isr0 += bytes([0xBA]) + struct.pack("<H", 0x8048)
    isr0 += bytes([0xED])                       # in ax, 0x8048 (clear trap_int)
    isr0 += bytes([0xBA]) + struct.pack("<H", 0x805C)
    isr0 += bytes([0xED])                       # in ax, 0x805C (clear fdc_int)
    isr0 += bytes([0xFF, 0x06]) + struct.pack("<H", 0x0300)  # inc word ptr [0x0300]
    out16(isr0, 0xFF22, 0x000C)                 # specific EOI for INT0
    isr0 += bytes([0x5A, 0x58, 0xCF])           # pop dx; pop ax; iret
    rom[ISR_INT0:ISR_INT0 + len(isr0)] = isr0

    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


@cocotb.test()
async def test_s80x86_with_phase6_iotrap_and_fdc(dut):
    """End-to-end 80186 + DMA1 + IBM PC I/O Trap + Intel i8272A Floppy Boot Sector Load."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = build_phase6_iotrap_fdc_rom()
    await load_rom_and_boot(dut, rom, [range(0, 0x400), range(0x7FF0, 0x8000)])

    # Build 360 KB floppy image with boot sector magic at offset 0 and 0xAA55 at offset 510
    floppy_a = bytearray(368640)
    for i in range(512):
        floppy_a[i] = i & 0xFF
    floppy_a[0] = 0xEF
    floppy_a[1] = 0xBE
    floppy_a[510] = 0x55
    floppy_a[511] = 0xAA

    # Mount Drive A (360 KB, read-write)
    await RisingEdge(dut.clk_sys)
    dut.img_size.value = len(floppy_a)
    dut.img_readonly.value = 0
    dut.img_mounted.value = 0b01
    await RisingEdge(dut.clk_sys)
    dut.img_mounted.value = 0

    io_writes = {}
    halted = False
    sd_active = False
    sd_lba = 0
    sd_pos = 0

    for _ in range(45000):
        # Virtual SD sector responder for Drive A reads
        dut.sd_buff_wr.value = 0
        if not sd_active:
            dut.sd_ack.value = 0
            if int(dut.sd_rd.value) & 0b01:
                sd_active = True
                sd_lba = int(dut.sd_lba0.value)
                sd_pos = 0
                dut.sd_ack.value = 0b01
        else:
            if sd_pos < 512:
                dut.sd_buff_addr.value = sd_pos
                dut.sd_buff_dout.value = floppy_a[sd_lba * 512 + sd_pos]
                dut.sd_buff_wr.value = 1
                sd_pos += 1
            else:
                dut.sd_ack.value = 0
                sd_active = False

        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            halted = True
            break

    assert halted, f"CPU did not complete Phase 6 I/O Trap + FDC test; io_writes={io_writes}"
    expected = {
        0x9030: 0x03D8,  # Trapped IBM PC I/O address via DMA1
        0x9032: 0x1234,  # Trapped IBM PC I/O data via DMA1
        0x9034: 0x0020,  # FDC RECALIBRATE SENSE INT: PCN=0, ST0=0x20
        0x9036: 0x0000,  # FDC READ DATA normal termination: ST1=0, ST0=0
        0x9038: 0xBEEF,  # Boot sector word 0 loaded at RAM 0x7C00 via DMA1
        0x903A: 0xAA55,  # Boot sector signature at RAM 0x7DFE via DMA1
    }
    for port, exp in expected.items():
        got = io_writes.get(port)
        assert got == exp, f"Port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"
    assert int(dut.led_fdd0.value) == 1
    assert int(dut.led_fdd1.value) == 0


def build_timer_diag_rom() -> bytes:
    """BIOS-style System Timer Diagnostic ROM testing 6 MHz CPU-to-1.5 MHz timer ratio."""
    rom = bytearray(0x8000)
    code = bytearray()

    def out16(buf: bytearray, port: int, val: int):
        buf += bytes([0xBA, port & 0xFF, (port >> 8) & 0xFF])
        buf += bytes([0xB8, val & 0xFF, (val >> 8) & 0xFF])
        buf += bytes([0xEF])  # OUT DX, AX

    code += bytes([0xFA])  # CLI

    # 1) Start Timer 0 free-running (MAXA=0, CONT=1, EN+INH = 0xC001)
    out16(code, 0xFF50, 0x0000)  # T0CNT = 0
    out16(code, 0xFF52, 0x0000)  # T0CMPA = 0 (65536)
    out16(code, 0xFF56, 0xC001)  # T0CON = EN|/INH|CONT

    # Back-to-back read of T0CNT: on a 6 MHz 80186 (IN+MOV+IN = 22 clks = 5.5 ticks),
    # the second read MUST advance beyond the first read.
    code += bytes([0xBA, 0x50, 0xFF])  # MOV DX, 0xFF50
    code += bytes([0xED])              # IN AX, DX
    code += bytes([0x89, 0xC3])        # MOV BX, AX
    code += bytes([0xED])              # IN AX, DX
    code += bytes([0x29, 0xD8])        # SUB AX, BX -> delta ticks between back-to-back reads
    code += bytes([0xBA, 0x40, 0x90, 0xEF])  # OUT 0x9040, AX (back-to-back delta)

    # 2) Run a 64-iteration LOOP $ and measure elapsed 1.5 MHz Timer 0 ticks.
    #    On a real 6.000 MHz 80186: 64 * 15 clks / 4 = 240 ticks.
    out16(code, 0xFF50, 0x0000)        # T0CNT = 0
    code += bytes([0xB9, 0x40, 0x00])  # MOV CX, 64
    code += bytes([0xE2, 0xFE])        # LOOP $
    code += bytes([0xBA, 0x50, 0xFF, 0xED])  # IN AX, 0xFF50 (elapsed ticks)
    code += bytes([0xBA, 0x42, 0x90, 0xEF])  # OUT 0x9042, AX (64-loop tick count)

    # 3) Classic BIOS MC-polling timeout test:
    #    Program Timer 0 one-shot MAXA=200 (133 us), poll T0CON bit 5 (MC) with CX=100.
    #    At 6 MHz (~42 clks/iter = 10.5 ticks/iter), MC fires in ~20 iterations -> CX > 0!
    #    At unpaced 28.6 MHz (~0.6 ticks/iter), CX=100 would time out to 0 and FAIL!
    out16(code, 0xFF56, 0x4000)        # Stop Timer 0, clear MC
    out16(code, 0xFF50, 0x0000)        # T0CNT = 0
    out16(code, 0xFF52, 200)           # T0CMPA = 200
    out16(code, 0xFF56, 0xC000)        # Start one-shot (EN|/INH)
    code += bytes([0xB9, 100, 0x00])   # MOV CX, 100 (timeout)
    code += bytes([0xBA, 0x56, 0xFF])  # MOV DX, 0xFF56 (T0CON)
    poll_loop = len(code)
    code += bytes([0xED])              # IN AX, DX
    code += bytes([0xA9, 0x20, 0x00])  # TEST AX, 0x0020 (MC)
    code += bytes([0x75, 0x02])        # JNZ +2 (passed!)
    rel = (poll_loop - (len(code) + 2)) & 0xFF
    code += bytes([0xE2, rel])         # LOOP poll_loop
    code += bytes([0x89, 0xC8])        # MOV AX, CX (remaining timeout > 0 means PASS)
    code += bytes([0xBA, 0x44, 0x90, 0xEF])  # OUT 0x9044, AX
    code += bytes([0xF4])              # HLT

    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


@cocotb.test()
async def test_s80x86_6mhz_system_timer_diagnostic(dut):
    """Verify authentic 6.000 MHz CPU-to-timer ratio so BIOS System Timer Test passes."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = build_timer_diag_rom()
    await load_rom_and_boot(dut, rom, [range(0, 0x100), range(0x7FF0, 0x8000)])

    io_writes = {}
    halted = False
    for _ in range(25000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            halted = True
            break

    assert halted, f"Timer diagnostic ROM did not halt; io_writes={io_writes}"
    b2b_delta = io_writes.get(0x9040, 0)
    loop_ticks = io_writes.get(0x9042, 0)
    rem_cx = io_writes.get(0x9044, 0)

    dut._log.info(f"6 MHz 80186 diag: b2b_delta={b2b_delta}, 64xLOOP={loop_ticks} ticks (exp ~240), rem_cx={rem_cx}")
    # Back-to-back T0CNT reads must advance (~5-6 ticks on 6 MHz 80186)
    assert b2b_delta >= 2, f"Back-to-back T0CNT delta too small: {b2b_delta}"
    # 64-iter LOOP $ is 240 ticks on 6.000 MHz 80186 (15 clks/iter / 4); require within +/-10%
    assert 220 <= loop_ticks <= 265, (
        f"64-iter LOOP $ elapsed {loop_ticks} timer ticks (expected ~240 for 6 MHz 80186)"
    )
    # MC polling loop with CX=100 must finish well before timeout (remaining CX > 50)
    assert rem_cx > 50, f"BIOS-style MC polling timeout too tight or failed: rem_cx={rem_cx}"


# (name, setup code, instruction, how often, Intel's clocks for all of them together)
#   setup starts with BX=0x0500 (even), BP=1, SI=0x0600, DI=0x0700, DS=ES=SS=0
PACING_CASES = [
    ("MUL word",       "",         "F7E5",     32, 32 * 35),
    ("IMUL word",      "",         "F7ED",     32, 32 * 34),
    ("MUL word [BX]",  "",         "F727",     32, 32 * 41),
    ("DIV word",       "",         "F7F5",     32, 32 * 38),
    ("IDIV word",      "",         "F7FD",     32, 32 * 53),
    ("SHL reg,8",      "",         "C1E608",   32, 32 * 13),
    ("SHR reg,CL=31",  "B11F",     "D3EE",     32, 32 * 36),
    ("ROL [BX],4",     "",         "C10704",   32, 32 * 21),
    ("INT + IRET",     "",         "CD65",     32, 32 * 75),
    ("REP MOVSW",      "B9C800",   "F3A5",      1, 8 + 8 * 200),
    ("REP MOVSW odd",  "4647B9C800", "F3A5",    1, 8 + 16 * 200),
    ("REP STOSW",      "B9C800",   "F3AB",      1, 6 + 9 * 200),
    ("REP LODSW",      "B9C800",   "F3AD",      1, 6 + 11 * 200),
    ("REPE SCASW",     "31C0BF0010B9C800", "F3AF", 1, 5 + 15 * 200),
    ("REPE CMPSW",     "BE0010BF0010B9C800", "F3A7", 1, 5 + 22 * 200),
]


def build_pacing_rom() -> bytes:
    """Time each entry of PACING_CASES with Timer 0 and write the ticks to 0x9000, 0x9002, ..."""
    rom = bytearray(0x8000)
    code = bytearray.fromhex(
        "FA FC 31C0 8ED8 8EC0 8ED0 BC0004"  # CLI; CLD; DS=ES=SS=0; SP=0x400
        "C70694010070 C706960100F8"         # INT 65h -> F800:7000 (an IRET)
        "BF0010 B9C800 F3AB"                # 200 zero words at 0x1000
        "C70600050100"                      # word [0x500] = 1
        "BA56FF B801C0 EF"                  # Timer 0 on, continuous
    )
    for i, (_, setup, insn, count, _) in enumerate([("empty", "", "", 0, 0)] + PACING_CASES):
        code += bytes.fromhex("BB0005 BD0100 BE0006 BF0007 31D2 B8D204")  # DX:AX = 1234
        code += bytes.fromhex(setup)
        code += bytes.fromhex("50 52 BA50FF 31C0 EF 5A 58")  # T0CNT = 0
        code += bytes.fromhex(insn) * count
        code += bytes.fromhex("BA50FF ED")                   # AX = T0CNT
        code += bytes([0xBA, i * 2, 0x90, 0xEF])
    code += b"\xF4"
    assert len(code) < 0x7000
    rom[0:len(code)] = code
    rom[0x7000] = 0xCF
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


@cocotb.test()
async def test_s80x86_instruction_clocks(dut):
    """Long instructions take the clocks of Intel's 80186 data sheet (272430-002)."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())
    await load_rom_and_boot(dut, build_pacing_rom(), [range(0, 0x900), range(0x6FFE, 0x7002), range(0x7FF0, 0x8000)])

    ticks = {}
    for _ in range(400000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            ticks[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            break
    else:
        assert False, f"Pacing ROM did not halt; {ticks}"

    wrong = []
    for i, (name, _, _, _, expected) in enumerate(PACING_CASES, 1):
        clocks = (ticks[0x9000 + i * 2] - ticks[0x9000]) * 4
        dut._log.info(f"{name}: {clocks} clocks, Intel {expected}")
        if abs(clocks - expected) > max(8, expected * 0.03):
            wrong.append((name, clocks, expected))
    assert not wrong, f"(name, clocks, Intel): {wrong}"


def build_imul_flags_rom() -> bytes:
    """Verify Intel 80186 signed IMUL (1-op & 3-op imm) CF/OF flags vs unsigned MUL."""
    rom = bytearray(0x8000)
    code = bytearray([
        0xFA,                   # cli
        0x31, 0xC0,             # xor ax, ax
        0x8E, 0xD0,             # mov ss, ax
        0xBC, 0x00, 0x10,       # mov sp, 0x1000
    ])

    def capture_flags(port: int):
        # pushf; pop ax; and ax, 0x0801 (OF | CF); out port, ax
        code.extend(bytes([0x9C, 0x58, 0x25, 0x01, 0x08]))
        code.extend(bytes([0xBA, port & 0xFF, (port >> 8) & 0xFF, 0xEF]))

    # 1) 16-bit IMUL negative non-overflow: -5 * 3 = -15 (0xFFFF_FFF1) -> CF=0, OF=0
    code += bytes([0xB8, 0xFB, 0xFF])        # mov ax, -5
    code += bytes([0xBB, 0x03, 0x00])        # mov bx, 3
    code += bytes([0xF7, 0xEB])              # imul bx
    capture_flags(0x9050)

    # 2) 16-bit IMUL negative overflow: -32768 * -1 = +32768 (0x0000_8000) -> CF=1, OF=1
    code += bytes([0xB8, 0x00, 0x80])        # mov ax, -32768
    code += bytes([0xBB, 0xFF, 0xFF])        # mov bx, -1
    code += bytes([0xF7, 0xEB])              # imul bx
    capture_flags(0x9052)

    # 3) 80186 3-op IMUL imm8 negative non-overflow: IMUL AX, BX, -4 (-100 * -4? test 100 * -4 = -400) -> CF=0, OF=0
    code += bytes([0xBB, 0x64, 0x00])        # mov bx, 100
    code += bytes([0x6B, 0xC3, 0xFC])        # imul ax, bx, -4
    capture_flags(0x9054)

    # 4) 8-bit IMUL negative non-overflow: -3 * 7 = -21 (0xFFEB) -> CF=0, OF=0
    code += bytes([0xB0, 0xFD])              # mov al, -3
    code += bytes([0xB3, 0x07])              # mov bl, 7
    code += bytes([0xF6, 0xEB])              # imul bl
    capture_flags(0x9056)

    # 5) 8-bit IMUL overflow: -128 * -1 = +128 (0x0080) -> CF=1, OF=1
    code += bytes([0xB0, 0x80])              # mov al, -128
    code += bytes([0xB3, 0xFF])              # mov bl, -1
    code += bytes([0xF6, 0xEB])              # imul bl
    capture_flags(0x9058)

    # 6) 16-bit unsigned MUL overflow: 0x0100 * 0x0100 = 0x0001_0000 -> CF=1, OF=1
    code += bytes([0xB8, 0x00, 0x01])        # mov ax, 0x0100
    code += bytes([0xBB, 0x00, 0x01])        # mov bx, 0x0100
    code += bytes([0xF7, 0xE3])              # mul bx
    capture_flags(0x905A)

    code += bytes([0xF4])                    # hlt

    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


@cocotb.test()
async def test_s80x86_signed_imul_flags(dut):
    """Verify signed IMUL sets CF/OF=0 for negative products that fit in 8/16 bits."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = build_imul_flags_rom()
    await load_rom_and_boot(dut, rom, [range(0, 0x100), range(0x7FF0, 0x8000)])

    io_writes = {}
    halted = False
    for _ in range(15000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            halted = True
            break

    assert halted, f"IMUL flags ROM did not halt; io_writes={io_writes}"
    expected = {
        0x9050: 0x0000,  # 16-bit IMUL -5 * 3 = -15 (fits in 16 bits)
        0x9052: 0x0801,  # 16-bit IMUL -32768 * -1 = +32768 (overflow)
        0x9054: 0x0000,  # 186 IMUL AX, BX, -4 = -400 (fits in 16 bits)
        0x9056: 0x0000,  # 8-bit IMUL -3 * 7 = -21 (fits in 8 bits)
        0x9058: 0x0801,  # 8-bit IMUL -128 * -1 = +128 (overflow)
        0x905A: 0x0801,  # 16-bit unsigned MUL overflow
    }
    for port, exp in expected.items():
        got = io_writes.get(port)
        assert got == exp, f"Port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"


def build_rs232_cart_test_rom() -> bytes:
    """80186 ROM verifying Cart 1 ROM + 4 KB hybrid NVRAM, Cart 2 32 KB NVRAM, and RS-232 INT0 IRQ."""
    rom = bytearray(0x8000)
    code = bytearray()

    # Setup DS=SS=0, SP=0x1000
    code += bytes([0xFA])                                    # cli
    code += bytes([0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0])      # xor ax,ax; mov ds,ax; mov ss,ax
    code += bytes([0xBC, 0x00, 0x10])                        # mov sp, 0x1000

    # 1) Cart 1 ROM (0x8000:0000): read magic 0x4441, attempt overwrite, verify still 0x4441 -> out 0x9060
    code += bytes([0xB8, 0x00, 0x80, 0x8E, 0xC0])            # mov ax, 0x8000; mov es, ax
    code += bytes([0x26, 0xC7, 0x06, 0x00, 0x00, 0xAD, 0xDE])# mov word es:[0], 0xDEAD
    code += bytes([0x26, 0xA1, 0x00, 0x00])                  # mov ax, es:[0]
    code += bytes([0xBA, 0x60, 0x90, 0xEF])                  # mov dx, 0x9060; out dx, ax
    code += bytes([0x26, 0xA1, 0x02, 0x00])                  # mov ax, es:[2] (expect 0x1234)
    code += bytes([0xBA, 0x62, 0x90, 0xEF])                  # mov dx, 0x9062; out dx, ax

    # 2) Cart 1 Hybrid 4 KB NVRAM (0x9000:0000): write 0xCAFE at +0, read back via 4 KB wrap at +0x1000 -> out 0x9064
    code += bytes([0xB8, 0x00, 0x90, 0x8E, 0xC0])            # mov ax, 0x9000; mov es, ax
    code += bytes([0x26, 0xC7, 0x06, 0x00, 0x00, 0xFE, 0xCA])# mov word es:[0], 0xCAFE
    code += bytes([0x26, 0xA1, 0x00, 0x10])                  # mov ax, es:[0x1000]
    code += bytes([0xBA, 0x64, 0x90, 0xEF])                  # mov dx, 0x9064; out dx, ax

    # 3) Cart 2 Pure 32 KB NVRAM (0xC000:0000): write 0xBEEF at +0, 0x55AA at +0x4000, read wrap at +0x8000 -> out 0x9066
    code += bytes([0xB8, 0x00, 0xC0, 0x8E, 0xC0])            # mov ax, 0xC000; mov es, ax
    code += bytes([0x26, 0xC7, 0x06, 0x00, 0x00, 0xEF, 0xBE])# mov word es:[0], 0xBEEF
    code += bytes([0x26, 0xC7, 0x06, 0x00, 0x40, 0xAA, 0x55])# mov word es:[0x4000], 0x55AA
    code += bytes([0x26, 0xA1, 0x00, 0x80])                  # mov ax, es:[0x8000] (wraps to +0 = 0xBEEF)
    code += bytes([0xBA, 0x66, 0x90, 0xEF])                  # mov dx, 0x9066; out dx, ax

    # 4) Install INT0 ISR (vector 0x0C -> 0000:0030) at F800:0100
    code += bytes([0xC7, 0x06, 0x30, 0x00, 0x00, 0x01])      # mov word [0x30], 0x0100
    code += bytes([0xC7, 0x06, 0x32, 0x00, 0x00, 0xF8])      # mov word [0x32], 0xF800
    code += bytes([0xC6, 0x06, 0x00, 0x05, 0x00])            # mov byte [0x500], 0 (done flag)

    # Unmask PCB INT0 (0xFF38 = 0x0000) and PCB IMASK (0xFF28 = 0xFFEF -> INT0 unmasked)
    code += bytes([0xBA, 0x38, 0xFF, 0x31, 0xC0, 0xEF])      # mov dx, 0xFF38; xor ax, ax; out dx, ax
    code += bytes([0xBA, 0x28, 0xFF, 0xB8, 0xEF, 0xFF, 0xEF])# mov dx, 0xFF28; mov ax, 0xFFEF; out dx, ax

    # Configure Slot 1 INS8250 (0x80C0..0x80CE): DLAB=1, DLL=1, DLM=0, LCR=0x03 (8N1), MCR=0x10 (loopback), IER=0x01 (RDA)
    code += bytes([0xBA, 0xC6, 0x80, 0xB0, 0x80, 0xEE])      # LCR = 0x80
    code += bytes([0xBA, 0xC0, 0x80, 0xB0, 0x01, 0xEE])      # DLL = 0x01
    code += bytes([0xBA, 0xC2, 0x80, 0xB0, 0x00, 0xEE])      # DLM = 0x00
    code += bytes([0xBA, 0xC6, 0x80, 0xB0, 0x03, 0xEE])      # LCR = 0x03 (8N1)
    code += bytes([0xBA, 0xC8, 0x80, 0xB0, 0x10, 0xEE])      # MCR = 0x10 (loopback)
    code += bytes([0xBA, 0xC2, 0x80, 0xB0, 0x01, 0xEE])      # IER = 0x01 (ERBFI)

    # Enable CPU interrupts and transmit 0xA5 through loopback -> must trigger INT0!
    code += bytes([0xFB])                                    # sti
    code += bytes([0xBA, 0xC0, 0x80, 0xB0, 0xA5, 0xEE])      # THR = 0xA5

    # Spin until ISR sets [0x500] = 1
    spin_off = len(code)
    code += bytes([0x80, 0x3E, 0x00, 0x05, 0x00])            # cmp byte [0x500], 0
    rel = spin_off - (len(code) + 2)
    code += bytes([0x74, rel & 0xFF])                        # je spin_off
    code += bytes([0xF4])                                    # hlt

    rom[0:len(code)] = code

    # INT0 ISR at F800:0100: read IIR (0x80C4) into AH, read RBR (0x80C0) into AL, out 0x9068, EOI 0x000C -> 0xFF22
    isr = bytearray()
    isr += bytes([0x50, 0x52])                               # push ax; push dx
    isr += bytes([0xBA, 0xC4, 0x80, 0xEC, 0x88, 0xC4])       # mov dx, 0x80C4; in al, dx; mov ah, al (IIR)
    isr += bytes([0xBA, 0xC0, 0x80, 0xEC])                   # mov dx, 0x80C0; in al, dx (RBR)
    isr += bytes([0xBA, 0x68, 0x90, 0xEF])                   # mov dx, 0x9068; out dx, ax ({IIR, RBR})
    isr += bytes([0xC6, 0x06, 0x00, 0x05, 0x01])             # mov byte [0x500], 1
    isr += bytes([0xBA, 0x22, 0xFF, 0xB8, 0x0C, 0x00, 0xEF]) # mov dx, 0xFF22; mov ax, 0x000C; out dx, ax (EOI)
    isr += bytes([0x5A, 0x58, 0xCF])                         # pop dx; pop ax; iret
    rom[0x0100:0x0100 + len(isr)] = isr

    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


@cocotb.test()
async def test_s80x86_rs232_int0_and_cart_slots(dut):
    """Verify Cart 1 ROM + 4 KB hybrid NVRAM, Cart 2 32 KB NVRAM, and RS-232 UART -> 80186 INT0 IRQ."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = build_rs232_cart_test_rom()
    cart1 = bytes([0x41, 0x44, 0x34, 0x12, 0x04, 0x00, 0x00, 0x00])  # "AD", 0x1234, 16 KB
    await load_rom_and_boot(
        dut,
        rom,
        [range(0, 0x180), range(0x7FF0, 0x8000)],
        cart1_rom=cart1,
        cart_nvram_en=0b11,
    )

    io_writes = {}
    halted = False
    for _ in range(35000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            halted = True
            break

    assert halted, f"RS-232/Cart test ROM did not halt; io_writes={ {hex(k): hex(v) for k, v in io_writes.items()} }"
    expected = {
        0x9060: 0x4441,  # Cart 1 ROM magic "AD" (preserved after attempted write)
        0x9062: 0x1234,  # Cart 1 ROM payload word
        0x9064: 0xCAFE,  # Cart 1 hybrid 4 KB NVRAM (0x9000:0000 wrapped at 0x9000:1000)
        0x9066: 0xBEEF,  # Cart 2 pure 32 KB NVRAM (0xC000:0000 wrapped at 0xC000:8000)
        0x9068: 0x04A5,  # RS-232 INT0 ISR: IIR=0x04 (RDA), RBR=0xA5
    }
    for port, exp in expected.items():
        got = io_writes.get(port)
        assert got == exp, f"Port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"


def build_nvram_test_sys_rom() -> bytes:
    """Minimal i8042 System MCU ROM mirroring 253002-001.u17 cold-reset RAM[0x20..0x3F]
    wipe (0x01) followed by JMP 0x100 main command loop responding to 0x80..0x9F."""
    rom = bytearray(2048)
    # 0x000: wipe RAM[0x20..0x3F] = 0x01, then JMP 0x100
    init = bytes([
        0xB8, 0x20,        # MOV R0, #0x20
        0xB9, 0x20,        # MOV R1, #0x20
        0x23, 0x01,        # MOV A, #0x01
        0xA0,              # MOV @R0, A
        0x18,              # INC R0
        0xE9, 0x04,        # DJNZ R1, 0x04
        0x24, 0x00,        # JMP 0x100
    ])
    rom[0:len(init)] = init
    # 0x100: poll IBF, read cmd from DBB, return RAM[0x20 + (cmd & 0x1F)] to DBB
    main = bytes([
        0xD6, 0x00,        # JNIBF 0x100
        0x22,              # IN A, DBB
        0x53, 0x1F,        # ANL A, #0x1F
        0x43, 0x20,        # ORL A, #0x20
        0xA8,              # MOV R0, A
        0xF0,              # MOV A, @R0
        0x02,              # OUT DBB, A
        0x24, 0x00,        # JMP 0x100
    ])
    rom[0x100:0x100 + len(main)] = main
    return bytes(rom)


def build_nvram_query_bios(cmds: list[tuple[int, int]]) -> bytes:
    """Assemble 32 KB BIOS that waits for syscpu cold-init, queries each (cmd, out_port), and halts."""
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray([
        # Wait ~250 loops so syscpu finishes RAM[0x20..0x3F] wipe + NV_RESTORE at PC=0x100
        0xB9, 0xFA, 0x00,  # mov cx, 250
        0xE2, 0xFE,        # loop $
    ])
    for cmd, out_port in cmds:
        # Wait IBF==0 (port 0x8282 bit 1 == 0)
        w1 = len(code)
        code += bytes([0xBA, 0x82, 0x82, 0xEC, 0xA8, 0x02])
        code += bytes([0x75, (w1 - (len(code) + 2)) & 0xFF])
        # Send command to 0x8282
        code += bytes([0xB0, cmd & 0xFF, 0xEE])
        # Wait OBF==1 (port 0x8282 bit 0 == 1)
        w2 = len(code)
        code += bytes([0xBA, 0x82, 0x82, 0xEC, 0xA8, 0x01])
        code += bytes([0x74, (w2 - (len(code) + 2)) & 0xFF])
        # Read reply from 0x8280 and write to out_port
        code += bytes([0xBA, 0x80, 0x82, 0xEC, 0x30, 0xE4])  # in al, 0x8280; xor ah, ah
        code += bytes([0xBA]) + struct.pack("<H", out_port) + bytes([0xEF])
    code.append(0xF4)  # hlt
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


@cocotb.test()
async def test_system_nvram_and_rtc(dut):
    """Verify battery-backed System MCU NVRAM defaults, BCD RTC decode, ioctl_index=6 preload,
    soft-reset retention, and --power-fail (sys_nvram_en=0) cold-reset behavior."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    sys_rom = build_nvram_test_sys_rom()
    queries = [
        (0x82, 0x9070),  # Seconds
        (0x83, 0x9072),  # Minutes
        (0x84, 0x9074),  # Hours
        (0x85, 0x9076),  # Day of week (1..7)
        (0x86, 0x9078),  # Day of month
        (0x87, 0x907A),  # Month
        (0x88, 0x907C),  # Year
        (0x9D, 0x907E),  # System Config (bit 5 = NVRAM valid)
        (0x9E, 0x9080),  # Screen Position
    ]
    bios = build_nvram_query_bios(queries)
    rom_ranges = [range(0, 0x200), range(0x7FF0, 0x8000)]

    async def run_until_halt():
        io_writes = {}
        for _ in range(45000):
            await RisingEdge(dut.clk_sys)
            if int(dut.dbg_io_wr.value):
                io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
            if int(dut.dbg_cpu_halted.value):
                return io_writes
        raise AssertionError(f"NVRAM test BIOS did not halt; io_writes={io_writes}")

    # 1) Battery-backed defaults + MiSTer BCD RTC (2026-12-07 15:42:33 Mon -> dow=1 => Mindset 2)
    rtc_bcd = (
        (0x33 << 0)   # sec = 33
        | (0x42 << 8)   # min = 42
        | (0x15 << 16)  # hr  = 15
        | (0x07 << 24)  # day = 07
        | (0x12 << 32)  # mon = 12
        | (0x26 << 40)  # yr  = 26
        | (0x01 << 48)  # dow = 1 (Mon) -> +1 = 2
    )
    await load_rom_and_boot(
        dut, bios, rom_ranges,
        sys_rom=sys_rom,
        sys_nvram_en=1,
        rtc=rtc_bcd,
    )
    res1 = await run_until_halt()
    expected1 = {
        0x9070: 33,
        0x9072: 42,
        0x9074: 15,
        0x9076: 2,
        0x9078: 7,
        0x907A: 12,
        0x907C: 26,
        0x907E: 0x34,
        0x9080: 0x77,
    }
    for port, exp in expected1.items():
        got = res1.get(port)
        assert got == exp, f"Port 0x{port:04X}: got {got}, expected {exp} (all={res1})"

    # Verify readback port sys_nvram_raddr/rdata matches mirrored NVRAM
    dut.sys_nvram_raddr.value = 0x1D
    await RisingEdge(dut.clk_sys)
    assert int(dut.sys_nvram_rdata.value) == 0x34

    # 2) Preload custom 32-byte NVRAM via ioctl_index=6 (rtc=0) and verify persistence across soft reset
    custom = bytearray(32)
    custom[0x02] = 11
    custom[0x03] = 22
    custom[0x04] = 9
    custom[0x05] = 4
    custom[0x06] = 15
    custom[0x07] = 6
    custom[0x08] = 85
    custom[0x1D] = 0x76  # Beeper=1, Valid=1, TV=1, custom boot order
    custom[0x1E] = 0x55  # Custom screen position
    await load_rom_and_boot(
        dut, bios, rom_ranges,
        sys_rom=sys_rom,
        sys_nvram_en=1,
        rtc=0,
        sys_nvram=bytes(custom),
    )
    res2 = await run_until_halt()
    assert res2[0x907E] == 0x76 and res2[0x9080] == 0x55 and res2[0x907C] == 85, res2

    # Pulse soft reset without reloading ioctl_index=6: battery-backed NVRAM must survive!
    dut.reset.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk_sys)
    dut.reset.value = 0
    res2_soft = await run_until_halt()
    assert res2_soft[0x907E] == 0x76 and res2_soft[0x9080] == 0x55, res2_soft

    # 3) Power-fail mode (sys_nvram_en=0): syscpu cold-reset 0x01 fill remains untouched (bit 5 == 0)
    dut.sys_nvram_en.value = 0
    dut.reset.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk_sys)
    dut.reset.value = 0
    res3 = await run_until_halt()
    assert res3[0x907E] == 0x01 and res3[0x9080] == 0x01, f"Expected cold-reset 0x01 in power-fail mode, got {res3}"


def build_mindset2_probe_rom() -> bytes:
    """Build a 64 KB BIOS ROM (0xF0000-0xFFFFF) probing 64K ROM, 512K RAM, and 128K VRAM."""
    rom = bytearray(b"\xFF" * 0x10000)

    def out16(buf: bytearray, port: int, reg_load: bytes | None = None):
        if reg_load is not None:
            buf.extend(reg_load)
        buf.extend(bytes([0xBA]) + struct.pack("<H", port))
        buf.extend(bytes([0xEF]))  # out dx, ax

    code = bytearray()
    # Read 16-bit signatures from low half (F000:0100 -> 0x4D32) and high half (F000:8100 -> 0x3137)
    code.extend(bytes([0x2E, 0xA1]) + struct.pack("<H", 0x0100))  # mov ax, cs:[0x0100]
    out16(code, 0x9000)
    code.extend(bytes([0x2E, 0xA1]) + struct.pack("<H", 0x8100))  # mov ax, cs:[0x8100]
    out16(code, 0x9002)

    # Probe 512 KB System RAM across 0x40000..0x7FFFF
    ram_tests = [
        (0x4000, 0x0000, 0x1234, 0x9004),
        (0x6000, 0x1234, 0xCAFE, 0x9006),
        (0x7FF0, 0x000E, 0x512A, 0x9008),
    ]
    for seg, ofs, pat, port in ram_tests:
        code.extend(bytes([0xB8]) + struct.pack("<H", seg) + bytes([0x8E, 0xC0]))        # mov es, seg
        code.extend(bytes([0xBF]) + struct.pack("<H", ofs))                              # mov di, ofs
        code.extend(bytes([0xB8]) + struct.pack("<H", pat))                              # mov ax, pat
        code.extend(bytes([0x26, 0x89, 0x05]))                                           # mov es:[di], ax
        code.extend(bytes([0x33, 0xC0, 0x26, 0x8B, 0x05]))                               # xor ax, ax; mov ax, es:[di]
        out16(code, port)

    # Probe 128 KB VRAM across all 4x 32 KB pages (0xA000, 0xA800, 0xB000, 0xB800)
    for seg, pat in ((0xA000, 0xA003), (0xA800, 0xA802), (0xB000, 0x55AA), (0xB800, 0x0000)):
        code.extend(bytes([0xB8]) + struct.pack("<H", seg) + bytes([0x8E, 0xC0]))        # mov es, seg
        code.extend(bytes([0x26, 0xC7, 0x06, 0x00, 0x00]) + struct.pack("<H", pat))      # mov word es:[0], pat
    for seg, port in ((0xB000, 0x900A), (0xB800, 0x900C), (0xA800, 0x900E), (0xA000, 0x9010)):
        code.extend(bytes([0xB8]) + struct.pack("<H", seg) + bytes([0x8E, 0xC0]))        # mov es, seg
        code.extend(bytes([0x26, 0xA1, 0x00, 0x00]))                                     # mov ax, es:[0]
        out16(code, port)

    code.append(0xF4)  # hlt
    assert len(code) <= 0x100
    rom[0:len(code)] = code
    struct.pack_into("<H", rom, 0x0100, 0x4D32)
    struct.pack_into("<H", rom, 0x8100, 0x3137)
    rom[0xFFF0:0xFFF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF0])  # ljmp F000:0000
    return bytes(rom)


@cocotb.test()
async def test_mindset2_64k_bios_512k_ram_128k_vram(dut):
    """Verify 64 KB Mindset II BIOS auto-detects 512 KB RAM + 128 KB VRAM and M1001 override works."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = build_mindset2_probe_rom()
    ranges = [range(0, 0x110), range(0x8100, 0x8110), range(0xFFF0, 0x10000)]

    async def run_and_collect():
        io_writes = {}
        for _ in range(12000):
            await RisingEdge(dut.clk_sys)
            if int(dut.dbg_io_wr.value):
                io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
            if int(dut.dbg_cpu_halted.value):
                return io_writes
        raise AssertionError(f"Mindset II probe ROM did not halt; io_writes={io_writes}")

    # 1) Auto profile: 64 KB BIOS -> dbg_bios_64k=1, 512 KB RAM, 128 KB VRAM (0xA0000-0xBFFFF)
    await load_rom_and_boot(dut, rom, ranges, ram_cfg=0, vram_cfg=0)
    assert int(dut.dbg_bios_64k.value) == 1
    w1 = await run_and_collect()
    exp1 = {
        0x9000: 0x4D32,
        0x9002: 0x3137,
        0x9004: 0x1234,
        0x9006: 0xCAFE,
        0x9008: 0x512A,
        0x900A: 0x55AA,
        0x900C: 0x0000,
        0x900E: 0xA802,
        0x9010: 0xA003,
    }
    for port, exp in exp1.items():
        got = w1.get(port)
        assert got == exp, f"Auto mode port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"

    # 2) Explicit M1001 override (256K RAM / 32K VRAM): >256K and 0xA0000..0xB7FFF read open-bus 0xFFFF
    dut.ram_cfg.value = 1
    dut.vram_cfg.value = 1
    dut.reset.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk_sys)
    dut.reset.value = 0
    w2 = await run_and_collect()
    exp2 = {
        0x9000: 0x4D32,
        0x9002: 0x3137,
        0x9004: 0xFFFF,
        0x9006: 0xFFFF,
        0x9008: 0xFFFF,
        0x900A: 0xFFFF,
        0x900C: 0x0000,
        0x900E: 0xFFFF,
        0x9010: 0xFFFF,
    }
    for port, exp in exp2.items():
        got = w2.get(port)
        assert got == exp, f"M1001 override port 0x{port:04X}: got {got if got is None else hex(got)}, expected 0x{exp:04X}"


@cocotb.test()
async def test_gcp_irq_p17_and_beeper_p25_integration(dut):
    """End-to-end mindset_top check:
    1. GCP blit with global_mode=0x0007 raises INT3 and pulls System MCU P1[7] low;
       CPU writes 0x8340 (-RHB IRST) to clear it and System MCU sees P1[7] high again.
    2. System MCU pulling P2[5] low drives +/-4096 beeper audio on L/R; raising it silences output.
    """
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    # System i8042 test ROM:
    #   Wait for host command via DBB:
    #     cmd 0x00: read P1 (IN A, P1 -> 0x09) and return via OUT DBB, A
    #     cmd 0x01: pull P2.5 LOW  (ANL P2, #0xDF -> 0x9A 0xDF), return 0xAA
    #     cmd 0x02: pull P2.5 HIGH (ORL P2, #0x20 -> 0x8A 0x20), return 0x55
    sys_rom = bytearray(2048)
    sys_code = bytes([
        0xD6, 0x00,        # 00: JNIBF 0x00
        0x22,              # 02: IN A, DBB
        0xC6, 0x0F,        # 03: JZ 0x0F   (cmd 0x00: return P1)
        0xD3, 0x01,        # 05: XRL A, #1
        0xC6, 0x12,        # 07: JZ 0x12   (cmd 0x01: P2.5 low)
        0x8A, 0x20,        # 09: ORL P2, #0x20 (cmd 0x02: P2.5 high)
        0x23, 0x55,        # 0B: MOV A, #0x55
        0x04, 0x16,        # 0D: JMP 0x16
        0x09,              # 0F: IN A, P1
        0x04, 0x16,        # 10: JMP 0x16
        0x9A, 0xDF,        # 12: ANL P2, #0xDF (P2.5 low -> beeper ON)
        0x23, 0xAA,        # 14: MOV A, #0xAA
        0x02,              # 16: OUT DBB, A
        0x04, 0x00,        # 17: JMP 0x00
    ])
    sys_rom[0:len(sys_code)] = sys_code

    # Silent sound MCU ROM
    snd_rom = bytearray(2048)
    snd_rom[0:2] = bytes([0x04, 0x00])

    # Build 32 KB BIOS ROM at 0xF8000 (CS=0xF800)
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()
    isr_off = 0x0400

    def out16(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.extend(bytes([0xEF]))

    def sys_cmd(cmd: int):
        w_ibf = len(code)
        code.extend(bytes([0xBA, 0x82, 0x82, 0xEC, 0xA8, 0x02, 0x75, (w_ibf - (len(code) + 8)) & 0xFF]))
        code.extend(bytes([0xB0, cmd, 0xEE]))
        w_obf = len(code)
        code.extend(bytes([0xEC, 0xA8, 0x01, 0x74, (w_obf - (len(code) + 5)) & 0xFF]))
        code.extend(bytes([0xBA, 0x80, 0x82, 0xEC]))  # AL = reply

    # Setup DS=0, ES=0xB800, SS=0, SP=0x1000
    code.extend(bytes([
        0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0, 0xBC, 0x00, 0x10,
        0xB8, 0x00, 0xB8, 0x8E, 0xC0,
    ]))
    # Install INT3 vector (0x0F * 4 = 0x003C) -> F800:isr_off
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x003C, isr_off))
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x003E, 0xF800))
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0x0000))  # INT3 count flag

    # Unmask INT3 on 80186 PCB (INT3CON 0xFF3E = 0x0007, IMASK 0xFF28 bit 7 cleared)
    out16(0xFF3E, 0x0007)
    out16(0xFF28, 0xFF7F)
    code.append(0xFB)  # sti

    # Query P1 before GCP IRQ -> expect bit 7 == 1 (0xFF) -> out 0x9000
    sys_cmd(0x00)
    code.extend(bytes([0x32, 0xE4, 0xBA, 0x00, 0x90, 0xEF]))

    # Trigger GCP 1-word pattern fill with global_mode = 0x0007 (big-endian mailbox/packet)
    code.extend(bytes([
        0xC7, 0x06, 0x00, 0x02, 0x02, 0x00,        # pkt[0] mode = 0x0200
        0xC7, 0x06, 0x02, 0x02, 0x00, 0x00,        # pkt[1] src_adr = 0x0000
        0xC7, 0x06, 0x0A, 0x02, 0x00, 0x02,        # pkt[5] width = 2
        0xC7, 0x06, 0x16, 0x02, 0xB8, 0x00,        # pkt[11] dst_seg = 0xB800
        0x26, 0xC7, 0x06, 0x74, 0x7D, 0x00, 0x00,  # [BFD74] = 0
        0x26, 0xC7, 0x06, 0x76, 0x7D, 0x00, 0x07,  # [BFD76] gmode = 0x0007
        0x26, 0xC7, 0x06, 0x78, 0x7D, 0x02, 0x00,  # [BFD78] pkt_adr = 0x0200
        0x26, 0xC7, 0x06, 0x7A, 0x7D, 0x00, 0x00,  # [BFD7A] pkt_seg = 0x0000
    ]))
    # Trigger GCP -> wait for INT3 ISR (which reads P1 via syscpu, outputs to 0x9002, clears 0x8340, re-reads P1 -> 0x9004)
    out16(0x8300, 0x0001)
    w_irq = len(code)
    code.extend(bytes([0xA1, 0x00, 0x03, 0x09, 0xC0, 0x74, (w_irq - (len(code) + 7)) & 0xFF]))
    code.append(0xFA)  # cli

    # Query P1 after ISR cleared 0x8340 -> expect 0xFF -> out 0x9004
    sys_cmd(0x00)
    code.extend(bytes([0x32, 0xE4, 0xBA, 0x04, 0x90, 0xEF]))

    # Turn P2.5 beeper ON -> wait long enough to sample non-zero audio -> out 0x9006
    sys_cmd(0x01)
    code.extend(bytes([0xBA, 0x06, 0x90, 0xB8, 0x01, 0x00, 0xEF]))
    code.extend(bytes([0xB9, 0xFA, 0x00, 0xE2, 0xFE]))  # delay loop
    # Turn P2.5 beeper OFF -> out 0x9008
    sys_cmd(0x02)
    code.extend(bytes([0xBA, 0x08, 0x90, 0xB8, 0x01, 0x00, 0xEF]))
    code.append(0xF4)  # hlt

    # INT3 ISR at 0x0400: read syscpu P1 (while gcp_irq is still asserted!) -> out 0x9002, clear 0x8340, set [0x0300]=1, EOI
    isr = bytearray([0x50, 0x52])
    # Wait IBF=0, send 0x00, wait OBF=1, read 0x8280
    w1 = len(isr)
    isr.extend(bytes([0xBA, 0x82, 0x82, 0xEC, 0xA8, 0x02, 0x75, (w1 - (len(isr) + 8)) & 0xFF]))
    isr.extend(bytes([0xB0, 0x00, 0xEE]))
    w2 = len(isr)
    isr.extend(bytes([0xEC, 0xA8, 0x01, 0x74, (w2 - (len(isr) + 5)) & 0xFF]))
    isr.extend(bytes([0xBA, 0x80, 0x82, 0xEC, 0x32, 0xE4, 0xBA, 0x02, 0x90, 0xEF]))
    isr.extend(bytes([0xBA, 0x40, 0x83, 0xB8, 0x00, 0x00, 0xEF]))  # out 0x8340, 0 (clear gcp_irq)
    isr.extend(bytes([0xC7, 0x06, 0x00, 0x03, 0x01, 0x00]))        # [0x0300] = 1
    isr.extend(bytes([0xBA, 0x22, 0xFF, 0xB8, 0x0F, 0x00, 0xEF]))  # EOI INT3 (0x0F)
    isr.extend(bytes([0x5A, 0x58, 0xCF]))                          # pop dx, pop ax, iret

    rom[0:len(code)] = code
    rom[isr_off:isr_off + len(isr)] = isr
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])

    await load_rom_and_boot(dut, bytes(rom), [range(0, 0x0600), range(0x7FF0, 0x7FF5)], sys_rom=bytes(sys_rom), snd_rom=bytes(snd_rom))

    io_writes = {}
    saw_beeper_audio = False
    beeper_active = False
    for _ in range(40000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            addr = int(dut.dbg_last_io_addr.value)
            val = int(dut.dbg_last_io_data.value)
            io_writes[addr] = val
            if addr == 0x9006:
                beeper_active = True
            elif addr == 0x9008:
                beeper_active = False
        if beeper_active:
            al = int(dut.audio_l.value)
            al_s = al - 0x10000 if al & 0x8000 else al
            if abs(al_s) == 4096:
                saw_beeper_audio = True
        if int(dut.dbg_cpu_halted.value):
            break

    assert int(dut.dbg_cpu_halted.value) == 1, f"Did not halt; io_writes={io_writes}"
    assert io_writes.get(0x9000) == 0xFF, f"Expected P1=0xFF before GCP IRQ, got {io_writes.get(0x9000)}"
    assert io_writes.get(0x9002) == 0x7F, f"Expected P1=0x7F (P1.7=0) during GCP IRQ, got {io_writes.get(0x9002)}"
    assert io_writes.get(0x9004) == 0xFF, f"Expected P1=0xFF after 0x8340 clear, got {io_writes.get(0x9004)}"
    assert saw_beeper_audio, "Expected +/-4096 beeper audio when System MCU pulled P2[5] low"
    # After P2[5] returned high, audio must be silent
    for _ in range(300):
        await RisingEdge(dut.clk_sys)
    assert int(dut.audio_l.value) == 0 and int(dut.audio_r.value) == 0


@cocotb.test()
async def test_iotrap_read_raises_nmi_and_dhlt(dut):
    """Verify trapped PC port reads (0x0000-0x7FFF) raise NMI (INT 02h) + DHLT (INTSTS[15])
    once DMA1 drains the trap FIFO, while trapped PC port writes raise only INT0."""
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()
    isr_int0_off = 0x0400
    isr_nmi_off  = 0x0480

    def out16(buf: bytearray, port: int, val: int):
        buf.extend(bytes([0xBA]) + struct.pack("<H", port))
        buf.extend(bytes([0xB8]) + struct.pack("<H", val))
        buf.append(0xEF)

    # DS=SS=0, SP=0x1000
    code.extend(bytes([0xFA, 0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0, 0xBC, 0x00, 0x10]))
    # Install INT 02h (NMI, 0x0008) and INT0 (vector 0x0C, 0x0030)
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0008, isr_nmi_off))
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x000A, 0xF800))
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0030, isr_int0_off))
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0032, 0xF800))
    # Clear counters [0x0300]=int0_cnt, [0x0302]=nmi_cnt
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0300, 0))
    code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", 0x0302, 0))

    # Unmask INT0 (I0CON 0xFF38 = 0x0001)
    out16(code, 0xFF38, 0x0001)
    # Arm DMA1 to drain 0x8040 (IO src fixed) -> 0000:0500 (Mem dst inc), 16-bit, SRC-synced
    out16(code, 0xFFD0, 0x8040)
    out16(code, 0xFFD2, 0x0000)
    out16(code, 0xFFD4, 0x0500)
    out16(code, 0xFFD6, 0x0000)
    out16(code, 0xFFD8, 0x0010)
    out16(code, 0xFFDA, 0xA247)  # MEM_DST inc, IO_SRC fixed, SRC_SYNC(01), CHG+ST, WORD
    out16(code, 0x8044, 0x0001)  # Enable PC I/O trap
    code.append(0xFB)            # sti

    # 1) Trapped PC port WRITE (OUT 0x61, 0x03) -> must fire INT0 only, NOT NMI
    code.extend(bytes([0xB0, 0x03, 0xE6, 0x61]))
    w_int0 = len(code)
    code.extend(bytes([0xA1, 0x00, 0x03, 0x09, 0xC0, 0x74, (w_int0 - (len(code) + 7)) & 0xFF]))
    # Report NMI count after write (must be 0) -> port 0x9000
    code.extend(bytes([0xA1, 0x02, 0x03, 0xBA, 0x00, 0x90, 0xEF]))

    # 2) Trapped PC port READ (IN AL, 0x60) with CLI (even with IF=0, NMI must fire!)
    code.append(0xFA)            # cli
    code.extend(bytes([0x31, 0xC0, 0xE4, 0x60]))  # xor ax,ax; in al, 0x60
    # Wait briefly for DMA1 to drain 2 words and trigger NMI, which sets AX=0x005A
    code.extend(bytes([0x90, 0x90, 0x90, 0x90, 0x90, 0x90, 0x90, 0x90]))
    # Report returned AX -> port 0x9002, NMI count -> port 0x9004
    code.extend(bytes([0xBA, 0x02, 0x90, 0xEF]))
    code.extend(bytes([0xA1, 0x02, 0x03, 0xBA, 0x04, 0x90, 0xEF]))
    code.append(0xF4)            # hlt

    # INT0 ISR: clear 0x8048, inc [0x0300], EOI 0x0C
    isr0 = bytearray([0x50, 0x52])
    isr0.extend(bytes([0xBA, 0x48, 0x80, 0xED]))       # in ax, 0x8048 (clear trap_int)
    isr0.extend(bytes([0xFF, 0x06, 0x00, 0x03]))       # inc word [0x0300]
    out16(isr0, 0xFF22, 0x000C)                        # EOI INT0
    isr0.extend(bytes([0x5A, 0x58, 0xCF]))             # pop dx, ax; iret

    # NMI (INT 02h) ISR: read INTSTS (0xFF30) -> report to 0x9006 (expect DHLT bit 15 set),
    # clear DHLT, clear 0x8048, inc [0x0302], return AX=0x005A (do not pop AX!)
    isrn = bytearray([0x52])
    isrn.extend(bytes([0xBA, 0x30, 0xFF, 0xED]))       # in ax, 0xFF30 (INTSTS)
    isrn.extend(bytes([0xBA, 0x06, 0x90, 0xEF]))       # out 0x9006, ax
    isrn.extend(bytes([0x25, 0xFF, 0x7F]))             # and ax, 0x7FFF (clear DHLT)
    isrn.extend(bytes([0xBA, 0x30, 0xFF, 0xEF]))       # out 0xFF30, ax
    isrn.extend(bytes([0xBA, 0x48, 0x80, 0xED]))       # in ax, 0x8048 (clear trap_int/nmi)
    isrn.extend(bytes([0xFF, 0x06, 0x02, 0x03]))       # inc word [0x0302]
    isrn.extend(bytes([0xB8, 0x5A, 0x00]))             # mov ax, 0x005A (emulated port 60h byte)
    isrn.extend(bytes([0x5A, 0xCF]))                   # pop dx; iret

    rom[0:len(code)] = code
    rom[isr_int0_off:isr_int0_off + len(isr0)] = isr0
    rom[isr_nmi_off:isr_nmi_off + len(isrn)] = isrn
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])

    await load_rom_and_boot(dut, bytes(rom), [range(0, 0x0500), range(0x7FF0, 0x7FF5)])

    io_writes = {}
    for _ in range(25000):
        await RisingEdge(dut.clk_sys)
        if int(dut.dbg_io_wr.value):
            io_writes[int(dut.dbg_last_io_addr.value)] = int(dut.dbg_last_io_data.value)
        if int(dut.dbg_cpu_halted.value):
            break

    assert int(dut.dbg_cpu_halted.value) == 1, f"Did not halt; io_writes={io_writes}"
    assert io_writes.get(0x9000) == 0, f"Write should not trigger NMI: {io_writes}"
    assert io_writes.get(0x9002) == 0x005A, f"NMI should return emulated read in AX: {io_writes}"
    assert io_writes.get(0x9004) == 1, f"Expected 1 NMI on port read: {io_writes}"
    assert (io_writes.get(0x9006, 0) & 0x8000) != 0, f"Expected DHLT (bit 15) set on NMI: {io_writes}"


