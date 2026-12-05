"""Cocotb unit tests for Mindset Sound Subsystem (rtl/mindset_sound.sv)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


def to_s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


async def reset_and_load(dut, rom_bytes: dict[int, int]):
    dut.reset.value = 1
    dut.ce_6m.value = 0
    dut.stereo_en.value = 1
    dut.module_id_mode.value = 1
    dut.rom_wr.value = 0
    dut.rom_addr.value = 0
    dut.rom_wdata.value = 0
    dut.onboard_rd.value = 0
    dut.onboard_wr.value = 0
    dut.onboard_a0.value = 0
    dut.onboard_wdata.value = 0
    dut.slot0_rd.value = 0
    dut.slot0_wr.value = 0
    dut.slot0_a0.value = 0
    dut.slot0_wdata.value = 0

    for _ in range(4):
        await RisingEdge(dut.clk)

    for addr in range(64):
        dut.rom_wr.value = 1
        dut.rom_addr.value = addr
        dut.rom_wdata.value = rom_bytes.get(addr, 0x00)
        await RisingEdge(dut.clk)
    dut.rom_wr.value = 0
    await RisingEdge(dut.clk)

    dut.reset.value = 0
    dut.ce_6m.value = 1


@cocotb.test()
async def test_sound_mono_stereo_and_module_id(dut):
    """Verify Slot 0 ID 0x13, on-board & stereo i8042 DACs, and mono fallback."""
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())

    # Simple 8042 sound firmware shared by both on-board and stereo MCUs:
    #   Loop polling JNIBF:
    #     Wait for host write -> IN A, DBB
    #     If F1==1 (CMD, a0=1): OUTL P2, A (set volume)
    #     If F1==0 (DATA, a0=0): OUTL P1, A (set waveform)
    #     Echo A back via OUT DBB, A
    code = [
        0xD6, 0x00,         # 00: JNIBF 0x00 (wait until IBF=1)
        0x22,               # 02: IN A, DBB
        0x76, 0x08,         # 03: JF1 0x08 (cmd -> volume)
        0x39,               # 05: OUTL P1, A (waveform)
        0x04, 0x09,         # 06: JMP 0x09
        0x3A,               # 08: OUTL P2, A (volume)
        0x02,               # 09: OUT DBB, A (ack echo)
        0x04, 0x00,         # 0A: JMP 0x00
    ]
    await reset_and_load(dut, {i: b for i, b in enumerate(code)})

    # Reset DAC output must be silent (0, 0)
    await RisingEdge(dut.clk)
    assert to_s16(int(dut.audio_l.value)) == 0
    assert to_s16(int(dut.audio_r.value)) == 0

    # 1. Check Slot 0 Module ID when module_id_mode=1 and stereo_en=1
    dut.module_id_mode.value = 1
    dut.stereo_en.value = 1
    await RisingEdge(dut.clk)
    assert int(dut.slot0_rdata.value) == 0x13, f"Expected Slot 0 ID 0x13, got 0x{int(dut.slot0_rdata.value):02X}"

    # When stereo_en=0, Slot 0 ID returns 0x00
    dut.stereo_en.value = 0
    await RisingEdge(dut.clk)
    assert int(dut.slot0_rdata.value) == 0x00

    # Re-enable stereo and switch to active mode (module_id_mode=0)
    dut.stereo_en.value = 1
    dut.module_id_mode.value = 0
    for _ in range(30):
        await RisingEdge(dut.clk)

    async def write_ob(a0: int, val: int):
        dut.onboard_a0.value = a0
        dut.onboard_wdata.value = val
        dut.onboard_wr.value = 1
        await RisingEdge(dut.clk)
        dut.onboard_wr.value = 0
        for _ in range(300):
            dut.onboard_a0.value = 1
            await RisingEdge(dut.clk)
            if int(dut.onboard_rdata.value) & 0x01:
                dut.onboard_a0.value = 0
                dut.onboard_rd.value = 1
                await RisingEdge(dut.clk)
                echo = int(dut.onboard_rdata.value)
                dut.onboard_rd.value = 0
                assert echo == val
                return
        raise AssertionError("Timeout waiting for on-board sound MCU")

    async def write_st(a0: int, val: int):
        dut.slot0_a0.value = a0
        dut.slot0_wdata.value = val
        dut.slot0_wr.value = 1
        await RisingEdge(dut.clk)
        dut.slot0_wr.value = 0
        for _ in range(300):
            dut.slot0_a0.value = 1
            await RisingEdge(dut.clk)
            if int(dut.slot0_rdata.value) & 0x01:
                dut.slot0_a0.value = 0
                dut.slot0_rd.value = 1
                await RisingEdge(dut.clk)
                echo = int(dut.slot0_rdata.value)
                dut.slot0_rd.value = 0
                assert echo == val
                return
        raise AssertionError("Timeout waiting for stereo sound MCU")

    # Program Left: wave=0xC0 (+64), vol=0x80 (128) -> +64 * 128 = +8192
    await write_ob(a0=0, val=0xC0)
    await write_ob(a0=1, val=0x80)
    # Program Right: wave=0x40 (-64), vol=0xFF (255) -> -64 * 255 = -16320
    await write_st(a0=0, val=0x40)
    await write_st(a0=1, val=0xFF)

    for _ in range(5):
        await RisingEdge(dut.clk)

    al = to_s16(int(dut.audio_l.value))
    ar = to_s16(int(dut.audio_r.value))
    assert al == 8192, f"Expected audio_l=8192, got {al}"
    assert ar == -16320, f"Expected audio_r=-16320, got {ar}"

    # Disable stereo module -> audio_r mirrors audio_l
    dut.stereo_en.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    assert to_s16(int(dut.audio_r.value)) == 8192
