"""Cocotb unit tests for Mindset Sound Subsystem (rtl/mindset_sound.sv)."""

import os
from pathlib import Path

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ClockCycles, RisingEdge


def _find_sound_rom() -> bytes | None:
    """Locate the real 2 KB Sound i8042 firmware (253006-001.u16), which is not
    committed. Order: $MINDSET_SND_ROM, then 253006-001.u16 and the sound slice
    of boot.rom (see docs/ROM_AND_STORAGE.md) in the repo root or secret/."""
    root = Path(__file__).resolve().parents[2]
    env = os.environ.get("MINDSET_SND_ROM")
    if env and Path(env).is_file():
        return Path(env).read_bytes()[:0x800]
    for d in (root, root / "secret"):
        rom = d / "253006-001.u16"
        if rom.is_file():
            return rom.read_bytes()[:0x800]
    for d in (root, root / "secret"):
        boot = d / "boot.rom"
        if boot.is_file():
            data = boot.read_bytes()
            # M1001 (38 KB): sound MCU at 0x8800; Mindset II (70 KB): at 0x10800
            off = {0x9800: 0x8800, 0x11800: 0x10800}.get(len(data))
            if off is not None:
                return data[off:off + 0x800]
    return None


SOUND_ROM = _find_sound_rom()


def to_s16(v: int) -> int:
    v &= 0xFFFF
    return v - 0x10000 if v & 0x8000 else v


async def reset_and_load(dut, rom_bytes: dict[int, int]):
    dut.reset.value = 1
    dut.ce_12m.value = 0
    dut.stereo_en.value = 1
    dut.module_id_mode.value = 1
    dut.beeper_on.value = 0
    dut.beeper_hz.value = 2400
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
    dut.ce_12m.value = 1


@cocotb.test()
async def test_sound_mono_stereo_and_module_id(dut):
    """Verify Slot 0 ID 0x13, on-board & stereo i8042 DACs + 4-pole LPF, and mono fallback."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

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

    # Program Left: wave=0xC0 (+64), vol=0x80 (128) -> +64 * 128 = +8192 while Right stays silent (0)
    await write_ob(a0=0, val=0xC0)
    await write_ob(a0=1, val=0x80)

    # Settle boxcar + 6th-order Butterworth SVF (ce_12m / 64 = 187.5 kHz -> 100 ticks = 6400 clks = 0.533 ms)
    for _ in range(6400):
        await RisingEdge(dut.clk)

    al = to_s16(int(dut.audio_l.value))
    ar = to_s16(int(dut.audio_r.value))
    # Over 0.533 ms, 14.6 Hz DC blocker retains ~95.2% (~+7800); Right must have zero crosstalk
    assert 7400 <= al <= 8220, f"Expected audio_l~7800 (+8192 step), got {al}"
    assert ar == 0, f"Expected silent Right channel (zero crosstalk), got {ar}"

    # Program Right: wave=0x40 (-64), vol=0xFF (255) -> -64 * 255 = -16320
    await write_st(a0=0, val=0x40)
    await write_st(a0=1, val=0xFF)
    for _ in range(6400):
        await RisingEdge(dut.clk)

    al = to_s16(int(dut.audio_l.value))
    ar = to_s16(int(dut.audio_r.value))
    assert 7000 <= al <= 7900, f"Expected audio_l still active (~7450), got {al}"
    assert -16400 <= ar <= -14800, f"Expected audio_r~-15540 (-16320 step), got {ar}"

    # Disable stereo module -> audio_r mirrors audio_l
    dut.stereo_en.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    assert to_s16(int(dut.audio_r.value)) == al


@cocotb.test()
async def test_sound_tdm_carrier_rejection(dut):
    """Verify the boxcar + 6th-order Butterworth SVF suppresses the ~9.6 kHz TDM
    switching carrier by >40 dB while preserving the mixed voice sum."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    # Firmware simulating Mindset's TDM voice loop (~84 mcycles @ 800 kHz = 9.52 kHz):
    #   Volume P2 = 0xFF (255)
    #   Half-period A (~42 mcycles): P1 = 0xE0 (+96 -> +24480)
    #   Half-period B (~42 mcycles): P1 = 0x40 (-64 -> -16320)
    #   Expected average = (+24480 - 16320) / 2 = +4080, carrier p-p = 40800
    code = [
        0x23, 0xFF,         # 00: MOV A, #0xFF  (2 mc)
        0x3A,               # 02: OUTL P2, A    (2 mc)
        # loop (03):
        0x23, 0xE0,         # 03: MOV A, #0xE0  (2 mc)
        0x39,               # 05: OUTL P1, A    (2 mc)
        0xB8, 0x12,         # 06: MOV R0, #18   (2 mc)
        0xE8, 0x08,         # 08: DJNZ R0, 0x08 (36 mc) -> total high = 42 mc
        0x23, 0x40,         # 0A: MOV A, #0x40  (2 mc)
        0x39,               # 0C: OUTL P1, A    (2 mc)
        0xB8, 0x11,         # 0D: MOV R0, #17   (2 mc)
        0xE8, 0x0F,         # 0F: DJNZ R0, 0x0F (34 mc)
        0x04, 0x03,         # 11: JMP 0x03      (2 mc)  -> total low  = 42 mc
    ]
    await reset_and_load(dut, {i: b for i, b in enumerate(code)})
    dut.stereo_en.value = 0

    # Settle BW6 SVF step response (~250 ticks = 16000 ce_12m clks = 1.33 ms; DC blocker retains ~88%)
    await ClockCycles(dut.clk, 16000)

    # Measure min/max over 2 full TDM cycles (2 * 84 * 15 = 2520 clks)
    samples = []
    for _ in range(2520):
        await RisingEdge(dut.clk)
        samples.append(to_s16(int(dut.audio_l.value)))

    avg = sum(samples) / len(samples)
    pp = max(samples) - min(samples)
    # Average preserves mixed level (~4080 * ~0.88 = ~3590)
    assert 3300 <= avg <= 4000, f"Unexpected mixed average: {avg:.1f}"
    # 9.52 kHz carrier (40800 p-p raw) must be attenuated by >40 dB (<408 p-p)
    assert pp < 400, f"TDM carrier ripple too high: p-p={pp} (min={min(samples)}, max={max(samples)})"


@cocotb.test()
async def test_sound_passband_high_freq_and_dc_blocker(dut):
    """Verify full audio passband at 2.0 kHz (no high-frequency roll-off) and
    that the 14.6 Hz AC-coupling DC blocker attenuates static Mode 3 DC offsets."""
    import math

    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    # Part A: 2.000 kHz 50% duty square wave (200 mc high, 200 mc low @ 800 kHz mcycles)
    #   P1 oscillates 0xC0 (+64) / 0x40 (-64) with P2 = 0xFF (255) -> +/-16320 raw
    code_2k = [
        0x23, 0xFF,         # 00: MOV A, #0xFF  (2 mc)
        0x3A,               # 02: OUTL P2, A    (2 mc)
        # loop (03):
        0x23, 0xC0,         # 03: MOV A, #0xC0  (2 mc)
        0x39,               # 05: OUTL P1, A    (2 mc)
        0xB8, 0x61,         # 06: MOV R0, #97   (2 mc)
        0xE8, 0x08,         # 08: DJNZ R0, 0x08 (194 mc) -> 200 mc high
        0x23, 0x40,         # 0A: MOV A, #0x40  (2 mc)
        0x39,               # 0C: OUTL P1, A    (2 mc)
        0xB8, 0x60,         # 0D: MOV R0, #96   (2 mc)
        0xE8, 0x0F,         # 0F: DJNZ R0, 0x0F (192 mc)
        0x04, 0x03,         # 11: JMP 0x03      (2 mc)  -> 200 mc low (400 mc = 2.0 kHz)
    ]
    await reset_and_load(dut, {i: b for i, b in enumerate(code_2k)})
    dut.stereo_en.value = 0

    await ClockCycles(dut.clk, 12800)

    samples = []
    for _ in range(6000):  # 1 full period at 2.0 kHz
        await RisingEdge(dut.clk)
        samples.append(to_s16(int(dut.audio_l.value)))

    rms = math.sqrt(sum(s * s for s in samples) / len(samples))
    assert max(samples) > 14000 and min(samples) < -14000, f"2 kHz peak attenuated: min={min(samples)}, max={max(samples)}"
    assert rms > 11000, f"2 kHz RMS too low ({rms:.1f}); LPF cutoff too low"

    # Part B: Static Mode 3 idle DC offset (-128 * 221 = -28288) decays cleanly via DC blocker
    code_dc = [
        0x23, 0x00,         # 00: MOV A, #0x00 (-128)
        0x39,               # 02: OUTL P1, A
        0x23, 0xDD,         # 03: MOV A, #0xDD (221 -> -28288)
        0x3A,               # 05: OUTL P2, A
        0x04, 0x06,         # 06: JMP 0x06
    ]
    await reset_and_load(dut, {i: b for i, b in enumerate(code_dc)})
    dut.stereo_en.value = 0

    await ClockCycles(dut.clk, 6400)
    initial_step = to_s16(int(dut.audio_l.value))
    assert initial_step < -24000, f"Expected initial step near -28288, got {initial_step}"

    # Advance 20 ms (240,000 ce_12m clks ~ 1.83 * tau) -> DC offset decays >75% toward 0
    await ClockCycles(dut.clk, 240000)
    settled_dc = to_s16(int(dut.audio_l.value))
    assert abs(settled_dc) < 6000, f"DC blocker failed to attenuate static offset: {settled_dc}"


@cocotb.test(skip=SOUND_ROM is None)
async def test_sound_real_firmware_bios_pc_speaker_pitch(dut):
    """Run the real 253006-001.u16 Sound MCU firmware and program it exactly as the
    BIOS PC-speaker emulation does (BIOS 0x6834/0x458D): voice 0 phase increment
    = 0x7701DC / PIT divisor, amplitude RAM[0x1C] = 0xFF, RAM[0x50] = 1 (Mode 1, 4 sine voices).

    The BIOS constant assumes a ~10.03 kHz firmware sample loop, which the Mode 1
    loop only reaches with the i8042 on a 12 MHz crystal (15 clocks/machine cycle).
    A 1000 Hz PC beep must come out at ~985 Hz (firmware loop timing makes it
    ~1.5% flat on real hardware too); a 6 MHz clock would give ~492 Hz."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())

    rom = SOUND_ROM
    await reset_and_load(dut, {})
    dut.reset.value = 1
    dut.ce_12m.value = 0
    dut.stereo_en.value = 0
    dut.module_id_mode.value = 0
    for addr, byte in enumerate(rom):
        dut.rom_wr.value = 1
        dut.rom_addr.value = addr
        dut.rom_wdata.value = byte
        await RisingEdge(dut.clk)
    dut.rom_wr.value = 0
    await RisingEdge(dut.clk)
    dut.reset.value = 0
    dut.ce_12m.value = 1  # 1 clk = 1 tick of the 12 MHz crystal

    # Firmware RAM-clear init runs with interrupts disabled
    await ClockCycles(dut.clk, 20000)

    async def host_write(a0: int, val: int):
        # BIOS 0x1597: wait for IBF (status bit 1) to clear before each write
        for _ in range(100000):
            dut.onboard_a0.value = 1
            await RisingEdge(dut.clk)
            if not int(dut.onboard_rdata.value) & 0x02:
                break
        else:
            raise AssertionError("Timeout waiting for sound MCU IBF to clear")
        dut.onboard_a0.value = a0
        dut.onboard_wdata.value = val
        dut.onboard_wr.value = 1
        await RisingEdge(dut.clk)
        dut.onboard_wr.value = 0

    async def mcu_poke(addr: int, val: int):
        # Command port (0x82A2) sets the MCU RAM pointer, data port (0x82A0) stores
        await host_write(1, addr)
        await host_write(0, val)

    divisor = 1193                      # PIT ch2 divisor -> 1193182 / 1193 = 1000.2 Hz
    inc = 0x7701DC // divisor           # BIOS 0x6843 conversion
    await mcu_poke(0x00, inc & 0xFF)
    await mcu_poke(0x01, inc >> 8)
    await mcu_poke(0x1C, 0xFF)          # voice 0 amplitude
    await mcu_poke(0x50, 0x01)          # Mode 1 (bit 0): 4-voice sine synthesis

    # Let the reconstruction LPF and DC blocker settle (~20 ms)
    await ClockCycles(dut.clk, 240000)

    # Sample at the 187.5 kHz LPF rate for 60 ms and count rising zero crossings
    step = 64
    samples = []
    for _ in range(int(0.060 * 12e6 / step)):
        await ClockCycles(dut.clk, step)
        samples.append(to_s16(int(dut.audio_l.value)))

    peak = max(abs(s) for s in samples)
    assert peak > 2000, f"Real firmware produced no audible tone (peak {peak})"
    hi, lo = 0.3 * peak, -0.3 * peak
    state, crossings = None, []
    for i, s in enumerate(samples):
        if s > hi and state != "H":
            if state == "L":
                crossings.append(i)
            state = "H"
        elif s < lo:
            state = "L"
    assert len(crossings) >= 10, f"Too few cycles detected ({len(crossings)})"
    period = (crossings[-1] - crossings[0]) / (len(crossings) - 1) * step / 12e6
    freq = 1.0 / period
    dut._log.info(f"Real firmware PC-speaker tone: {freq:.1f} Hz (inc={inc}, peak={peak})")
    assert 965.0 <= freq <= 1005.0, (
        f"Expected ~985 Hz for a 1000 Hz BIOS beep with a 12 MHz sound MCU, got {freq:.1f} Hz"
    )


@cocotb.test()
async def test_sound_onboard_beeper_p2_5(dut):
    """Verify post-LPF P2[5] beeper square wave (~2400 Hz, +/-4096), mute (beeper_hz=0), and saturation."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_and_load(dut, {0: 0x04, 1: 0x00})  # Idle sound MCU
    dut.stereo_en.value = 1

    # Silent when beeper_on=0
    await ClockCycles(dut.clk, 256)
    assert to_s16(int(dut.audio_l.value)) == 0
    assert to_s16(int(dut.audio_r.value)) == 0

    # Enable beeper at 2400 Hz -> measure over 10 ms (120,000 ce_12m clks) -> expect ~24 full cycles
    dut.beeper_on.value = 1
    dut.beeper_hz.value = 2400
    await ClockCycles(dut.clk, 2)
    rising_edges = 0
    prev_pos = False
    for _ in range(120000):
        await RisingEdge(dut.clk)
        al = to_s16(int(dut.audio_l.value))
        ar = to_s16(int(dut.audio_r.value))
        assert al == ar and abs(al) == 4096, f"Unexpected beeper sample: L={al}, R={ar}"
        cur_pos = al > 0
        if cur_pos and not prev_pos:
            rising_edges += 1
        prev_pos = cur_pos
    assert 23 <= rising_edges <= 25, f"Expected ~24 cycles in 10 ms (2400 Hz), got {rising_edges}"

    # Mute via beeper_hz=0 -> immediate silence
    dut.beeper_hz.value = 0
    await ClockCycles(dut.clk, 4)
    assert to_s16(int(dut.audio_l.value)) == 0
    assert to_s16(int(dut.audio_r.value)) == 0

    # Saturation check: loud +32385 DAC mixed with +4096 beeper must clamp to +32767
    loud_code = [0x23, 0xFF, 0x39, 0x23, 0xFF, 0x3A, 0x04, 0x06]  # +127 * 255 = +32385
    await reset_and_load(dut, {i: b for i, b in enumerate(loud_code)})
    dut.stereo_en.value = 0
    dut.beeper_on.value = 1
    dut.beeper_hz.value = 2400
    await ClockCycles(dut.clk, 6400)
    saw_clamped = False
    for _ in range(6000):
        await RisingEdge(dut.clk)
        if to_s16(int(dut.audio_l.value)) == 32767:
            saw_clamped = True
            break
    assert saw_clamped, "Expected post-LPF beeper + DAC mix to saturate cleanly at +32767"
