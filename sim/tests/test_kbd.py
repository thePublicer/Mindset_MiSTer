"""Cocotb unit tests for Mindset Keyboard/Mouse/Joystick i8749 subsystem (rtl/mindset_kbd.sv)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


async def reset_and_load(dut, rom_bytes: dict[int, int]):
    dut.reset.value = 1
    dut.ce_6m.value = 0
    dut.rom_wr.value = 0
    dut.rom_addr.value = 0
    dut.rom_wdata.value = 0
    dut.ps2_key.value = 0
    dut.ps2_mouse.value = 0
    dut.joystick_0.value = 0
    dut.mouse_port_a.value = 0

    for _ in range(4):
        await RisingEdge(dut.clk)

    for addr in range(128):
        dut.rom_wr.value = 1
        dut.rom_addr.value = addr
        dut.rom_wdata.value = rom_bytes.get(addr, 0x00)
        await RisingEdge(dut.clk)
    dut.rom_wr.value = 0
    await RisingEdge(dut.clk)

    dut.reset.value = 0
    dut.ce_6m.value = 1


async def send_ps2_key(dut, scancode: int, pressed: bool, extended: bool = False):
    cur_toggle = (int(dut.ps2_key.value) >> 10) & 1
    new_val = ((cur_toggle ^ 1) << 10) | ((1 if pressed else 0) << 9) | ((1 if extended else 0) << 8) | (scancode & 0xFF)
    dut.ps2_key.value = new_val
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


async def send_ps2_mouse(dut, dx: int, dy: int, btn_l: bool = False, btn_r: bool = False):
    cur_toggle = (int(dut.ps2_mouse.value) >> 24) & 1
    b0 = (1 if btn_l else 0) | ((1 if btn_r else 0) << 1)
    new_val = ((cur_toggle ^ 1) << 24) | ((dy & 0xFF) << 16) | ((dx & 0xFF) << 8) | b0
    dut.ps2_mouse.value = new_val
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)


@cocotb.test()
async def test_kbd_matrix_caps_joystick_and_mouse(dut):
    """Verify i8749 scans PS/2 key ('A'), CapsLock on T1, Joystick, and Mouse nibbles with read-clear."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    # i8749 test firmware:
    #   Repeatedly checks 4 conditions; if ALL 4 match expected inputs, pulls kbd_tx (P2[6]) LOW!
    #   1. K06 (src[6]=0 -> P1=0xBF, P2=0xFF): INS A, BUS -> expect bit 2 ('A') == 0 (A == 0xFB)
    #   2. K05 (src[5]=0 -> P1=0xDF, P2=0xFF): JNT1 -> expect T1 == 0 (CapsLock pressed!)
    #   3. Joystick (src[13]=0 -> P1=0xFF, P2=0xDF): INS A, BUS -> expect Up(0) & B1(4) pressed (A == 0xEE)
    #   4. Mouse X low nibble (src[15]=0, src[12]=1(X), src[11]=1(lo) -> P1=0xFF, P2=0x7F):
    #        Note: P2[7]=0 (!src[15]), P2[4]=1 (axis=1 X), P2[3]=1 (lo nibble), P2[6]=1 (tx idle)
    #        -> P2 = 0b0111_1111 = 0x7F -> INS A, BUS -> expect btn_l(bit4=0), nib=0x5 -> 0xE5
    #      Immediately read Mouse X low nibble AGAIN -> nibble cleared to 0x0 -> expect 0xE0!
    #   If all pass: ANL P2, #0xBF (clears P2[6] -> kbd_tx = 0), JMP $
    code = [
        # 1. Check K06 'A' (bit 2 low -> 0xFB)
        0x23, 0xBF,         # 00: MOV A, #0xBF
        0x39,               # 02: OUTL P1, A
        0x23, 0xFF,         # 03: MOV A, #0xFF
        0x3A,               # 05: OUTL P2, A
        0x08,               # 06: INS A, BUS
        0xD3, 0xFB,         # 07: XRL A, #0xFB
        0x96, 0x00,         # 09: JNZ 0x00

        # 2. Check K05 CapsLock on T1 == 0
        0x23, 0xDF,         # 0B: MOV A, #0xDF
        0x39,               # 0D: OUTL P1, A
        0x56, 0x00,         # 0E: JT1 0x00 (loop if T1==1)

        # 3. Check Joystick Up + B1 (0xEE)
        0x23, 0xFF,         # 10: MOV A, #0xFF
        0x39,               # 12: OUTL P1, A
        0x23, 0xDF,         # 13: MOV A, #0xDF (P2[5]=0 -> src[13]=0)
        0x3A,               # 15: OUTL P2, A
        0x08,               # 16: INS A, BUS
        0xD3, 0xEE,         # 17: XRL A, #0xEE
        0x96, 0x00,         # 19: JNZ 0x00

        # 4. Check Mouse X low nibble == 0x5 with Left btn (bit4=0 -> 0xE5)
        0x23, 0x7F,         # 1B: MOV A, #0x7F (P2[7]=0, P2[4]=1 X, P2[3]=1 lo, P2[6]=1)
        0x3A,               # 1D: OUTL P2, A
        0x08,               # 1E: INS A, BUS -> reads 0xE5 and clears low nibble!
        0xD3, 0xE5,         # 1F: XRL A, #0xE5
        0x96, 0x00,         # 21: JNZ 0x00

        # 5. Re-read Mouse X low nibble -> must now be cleared to 0x0 (0xE0)
        0x08,               # 23: INS A, BUS -> expects 0xE0
        0xD3, 0xE0,         # 24: XRL A, #0xE0
        0x96, 0x00,         # 26: JNZ 0x00

        # 6. Check Mouse X high nibble == 0x2 with Left btn (P2 = 0x77: P2[3]=0 -> hi) -> 0xE2
        0x23, 0x77,         # 28: MOV A, #0x77
        0x3A,               # 2A: OUTL P2, A
        0x08,               # 2B: INS A, BUS -> expects 0xE2
        0xD3, 0xE2,         # 2C: XRL A, #0xE2
        0x96, 0x00,         # 2E: JNZ 0x00

        # All checks passed! Pull kbd_tx (P2[6]) LOW and halt in loop
        0x9A, 0xBF,         # 30: ANL P2, #0xBF
        0x04, 0x32,         # 32: JMP 0x32
    ]

    await reset_and_load(dut, {i: b for i, b in enumerate(code)})

    # Initially nothing pressed -> kbd_tx must stay high (1)
    for _ in range(600):
        await RisingEdge(dut.clk)
    assert int(dut.kbd_tx.value) == 1, "kbd_tx should stay high before inputs are applied"

    # Apply PS/2 'A' (0x1C), CapsLock (0x58), Joystick Up (bit3) + B1 (bit4), Mouse dx=0x25, btn_l=1
    await send_ps2_key(dut, 0x1C, pressed=True)
    await send_ps2_key(dut, 0x58, pressed=True)
    dut.joystick_0.value = (1 << 3) | (1 << 4)  # Up + B1
    await send_ps2_mouse(dut, dx=0x25, dy=0x00, btn_l=True, btn_r=False)

    # Wait for i8749 to scan all 6 checks and assert kbd_tx == 0
    for _ in range(3000):
        await RisingEdge(dut.clk)
        if int(dut.kbd_tx.value) == 0:
            break
    assert int(dut.kbd_tx.value) == 0, "i8749 did not detect all HID inputs and assert kbd_tx=0"


@cocotb.test()
async def test_kbd_mouse_port_a_swap(dut):
    """Verify mouse_port_a=1 swaps Mouse onto Port A (!src[13]) and Joystick onto Port B (!src[15])."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    # Firmware:
    #   1. Read Joystick from Port B (!src[15] -> P2=0x7F, P1=0xFF) -> expect Up(0) + B1(4) = 0xEE
    #   2. Read Mouse X low nibble from Port A (!src[13] -> P2=0xDF, P2[4]=1 X, P2[3]=1 lo)
    #      Wait: P2 = 0b1101_1111 = 0xDF -> expects btn_r(bit5=0), nib=0x7 -> 0xD7
    #   3. Re-read Mouse X low nibble on Port A -> must be cleared to 0xD0
    #   If all pass: ANL P2, #0xBF (kbd_tx=0), JMP $
    code = [
        0x23, 0xFF,         # 00: MOV A, #0xFF
        0x39,               # 02: OUTL P1, A
        0x23, 0x7F,         # 03: MOV A, #0x7F (Port B)
        0x3A,               # 05: OUTL P2, A
        0x08,               # 06: INS A, BUS
        0xD3, 0xEE,         # 07: XRL A, #0xEE
        0x96, 0x00,         # 09: JNZ 0x00

        0x23, 0xDF,         # 0B: MOV A, #0xDF (Port A, axis=1 X, lo nib)
        0x3A,               # 0D: OUTL P2, A
        0x08,               # 0E: INS A, BUS -> 0xD7 & clears lo nib
        0xD3, 0xD7,         # 0F: XRL A, #0xD7
        0x96, 0x00,         # 11: JNZ 0x00

        0x08,               # 13: INS A, BUS -> expects 0xD0
        0xD3, 0xD0,         # 14: XRL A, #0xD0
        0x96, 0x00,         # 16: JNZ 0x00

        0x9A, 0xBF,         # 18: ANL P2, #0xBF
        0x04, 0x1A,         # 1A: JMP 0x1A
    ]
    await reset_and_load(dut, {i: b for i, b in enumerate(code)})
    dut.mouse_port_a.value = 1
    dut.joystick_0.value = (1 << 3) | (1 << 4)  # Up + B1
    await send_ps2_mouse(dut, dx=0x47, dy=0x00, btn_l=False, btn_r=True)

    for _ in range(3000):
        await RisingEdge(dut.clk)
        if int(dut.kbd_tx.value) == 0:
            break
    assert int(dut.kbd_tx.value) == 0, "i8749 did not observe swapped Mouse(Port A) / Joystick(Port B)"

