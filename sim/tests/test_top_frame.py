import struct
import subprocess
from pathlib import Path
import pytest
from PIL import Image

SIM_DIR = Path(__file__).resolve().parent.parent
SIM_BIN = (
    SIM_DIR / "build" / "Vmindset_top.exe"
    if (SIM_DIR / "build" / "Vmindset_top.exe").exists()
    else SIM_DIR / "build" / "Vmindset_top"
)


def sw16(v: int) -> int:
    return ((v & 0xFF) << 8) | ((v >> 8) & 0xFF)


def rgb3_to_8(c: int) -> int:
    return (0x49 * (c & 7)) >> 1


def pal_word(r3: int, g3: int, b3: int) -> int:
    return sw16((r3 & 7) | ((g3 & 7) << 3) | ((b3 & 7) << 6))


def build_vdp_test_rom() -> bytes:
    """Assemble a 32 KB BIOS ROM that programs the real Mindset VDP registers
    (palette, border color, screenpos dx/dy, Native 320x200 16-color mode),
    fills VRAM with color stripes via REP STOSW, and halts.
    """
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()

    def out16(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.extend(bytes([0xEF]))  # out dx, ax

    # Poll VDP rreg=5 (0x8322 = 0x0151) until bit 7 (0x0080) is set, just like real Mindset BIOS
    out16(0x8322, 0x0151)  # large_pixels=1, rreg=5, wreg=1
    poll_loop = len(code)
    code.extend(bytes([0xBA]) + struct.pack("<H", 0x8320))
    code.extend(bytes([0xED]))            # in ax, dx
    code.extend(bytes([0xA9, 0x80, 0x00])) # test ax, 0x0080
    rel = (poll_loop - (len(code) + 2)) & 0xFF
    code.extend(bytes([0x74, rel]))       # jz poll_loop

    # Set borderidx = 0 (wreg=1) and upload 16 palette entries (wreg=4)
    out16(0x8320, 0x0000)
    out16(0x8322, 0x0154)  # large_pixels=1, rreg=5, wreg=4
    palette_entries = [
        (0, 0, 0),  # 0: black
        (0, 0, 5),  # 1: blue
        (0, 5, 0),  # 2: green
        (1, 2, 3),  # 3: slate border
        (6, 0, 0),  # 4: red
        (5, 0, 5),  # 5: magenta
        (5, 3, 0),  # 6: brown
        (5, 5, 5),  # 7: light gray
        (2, 2, 2),  # 8: dark gray
        (2, 2, 7),  # 9: bright blue
        (2, 7, 2),  # A: bright green
        (2, 7, 7),  # B: cyan
        (7, 2, 2),  # C: bright red
        (7, 2, 7),  # D: bright magenta
        (7, 7, 2),  # E: yellow
        (7, 7, 7),  # F: white
    ]
    for r3, g3, b3 in palette_entries:
        out16(0x8320, pal_word(r3, g3, b3))

    # Set border color = palette[3] (wreg=1)
    out16(0x8322, 0x0151)
    out16(0x8320, 3 << 8)

    # Set screenpos: dx nibble = 7 (51 px), dy nibble = 7 (37 lines) (wreg=0)
    out16(0x8322, 0x0150)
    out16(0x8320, (7 << 12) | (7 << 8))

    # Fill VRAM (B800:0000) with sw(0x2A4F) -> nibbles 2, A, 4, F
    code.extend(bytes([
        0xB8, 0x00, 0xB8,       # mov ax, 0xB800
        0x8E, 0xC0,             # mov es, ax
        0x31, 0xFF,             # xor di, di
        0xB9, 0x00, 0x3E,       # mov cx, 15872
        0xB8, 0x2A, 0x4F,       # mov ax, 0x4F2A -> sw = 0x2A4F -> nibbles 2, A, 4, F
        0xFC,                   # cld
        0xF3, 0xAB,             # rep stosw
        0xF4,                   # hlt
    ]))

    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


def test_verilator_frame_capture(tmp_path):
    bios_path = tmp_path / "vdp_bars.rom"
    png_path = tmp_path / "frame.png"
    bios_path.write_bytes(build_vdp_test_rom())

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--frames", "2",
            "--screenshot", str(png_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert png_path.exists()

    img = Image.open(png_path)
    assert img.size == (752, 480)

    # Border color = palette[3] = (1, 2, 3) -> (0x24, 0x49, 0x6D)
    assert img.getpixel((10, 10)) == (rgb3_to_8(1), rgb3_to_8(2), rgb3_to_8(3))

    # Active window starts at (dx=51, dy=37); 4 double-wide Mindset pixels:
    # nibbles 2=(0,5,0), A=(2,7,2), 4=(6,0,0), F=(7,7,7)
    assert img.getpixel((51, 37)) == (rgb3_to_8(0), rgb3_to_8(5), rgb3_to_8(0))
    assert img.getpixel((53, 37)) == (rgb3_to_8(2), rgb3_to_8(7), rgb3_to_8(2))
    assert img.getpixel((55, 37)) == (rgb3_to_8(6), rgb3_to_8(0), rgb3_to_8(0))
    assert img.getpixel((57, 37)) == (rgb3_to_8(7), rgb3_to_8(7), rgb3_to_8(7))


def build_gcp_vdp_sprite_rom() -> bytes:
    """Assemble a 32 KB ROM where s80x86 programs VDP + uses the GCP Blitter:
    1. Pattern-fills VRAM (B800:0000) with blue (0x1111)
    2. Blits a 4bpp transparent sprite (0xE0C0 -> yellow, transparent, red, transparent)
       shifted by 1 pixel (dst_sft=11) from System RAM into VRAM via GCP 0x8300
    3. Polls mailbox 0xBFD74 for completion (0x0100) and halts.
    """
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray([
        0x31, 0xC0,       # xor ax, ax
        0x8E, 0xD8,       # mov ds, ax
        0xB8, 0x00, 0xB8, # mov ax, 0xB800
        0x8E, 0xC0,       # mov es, ax
    ])

    def out16(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.extend(bytes([0xEF]))

    def mem16_ds(off: int, val: int):
        code.extend(bytes([0xC7, 0x06]) + struct.pack("<HH", off, val))

    def mem16_es(off: int, val: int):
        code.extend(bytes([0x26, 0xC7, 0x06]) + struct.pack("<HH", off, val))

    def trigger_and_wait_gcp():
        mem16_es(0x7D74, 0x0000)  # clear 0xBFD74
        out16(0x8300, 0x0001)     # trigger GCP
        poll = len(code)
        code.extend(bytes([0x26, 0xA1]) + struct.pack("<H", 0x7D74))  # mov ax, es:[0x7D74]
        code.extend(bytes([0xA9, 0x00, 0x01]))                        # test ax, 0x0100
        rel = (poll - (len(code) + 2)) & 0xFF
        code.extend(bytes([0x74, rel]))                               # jz poll

    # Program VDP palette: 0=black, 1=blue(0,0,5), 3=border(1,1,2), 12=red(7,1,1), 14=yellow(7,7,1)
    out16(0x8322, 0x0101)
    out16(0x8320, 0x0000)
    out16(0x8322, 0x0104)
    pal = [(0, 0, 0)] * 16
    pal[1] = (0, 0, 5)
    pal[3] = (1, 1, 2)
    pal[12] = (7, 1, 1)
    pal[14] = (7, 7, 1)
    for r3, g3, b3 in pal:
        out16(0x8320, pal_word(r3, g3, b3))
    out16(0x8322, 0x0101)
    out16(0x8320, 3 << 8)   # border = pal[3]
    out16(0x8322, 0x0100)
    out16(0x8320, 0x0000)   # dx=0, dy=0

    # --- GCP Op 1: Pattern Fill VRAM row 0..3 (640 bytes = 320 words) with 0x1111 (blue) ---
    mem16_ds(0x0200, 0x1111)  # pattern word
    pkt1 = [
        0x0200,  # mode: pattern fill
        0x0200,  # src_adr
        0x0000,  # src_sft
        0x0000,  # dst_adr
        0x0000,  # dst_sft
        640,     # width (bytes)
        1, 0, 0, 0xFFFF,
        0x0000,  # src_seg
        0xB800,  # dst_seg
        0xFFFF, 0x0000,
    ]
    for i, w in enumerate(pkt1):
        mem16_ds(0x0300 + 2 * i, sw16(w))
    mem16_es(0x7D76, sw16(0x0005))  # global_mode
    mem16_es(0x7D78, sw16(0x0300))  # packet_adr
    mem16_es(0x7D7A, sw16(0x0000))  # packet_seg
    trigger_and_wait_gcp()

    # --- GCP Op 2: Transparent 4bpp Sprite Blit from RAM 0x0400 -> VRAM 0xB800:0000 ---
    # Sprite word (swapped big-endian): nibbles [E, 0, C, 0] -> yellow, transp, red, transp
    mem16_ds(0x0400, sw16(0xE0C0))
    pkt2 = [
        0x1140,  # mode: 4bpp (pw=2 -> 0x1000) | inc_src (0x0100) | transparent (0x0040) | COPY (0)
        0x0400,  # src_adr
        15,      # src_sft (start at MSB nibble 0)
        0x0000,  # dst_adr
        11,      # dst_sft (shift right by 1 nibble -> lands in nibbles 1, 2, 3, 4!)
        16,      # width = 16 bits (4 pixels)
        1,       # height = 1 row
        2,       # sy
        160,     # dy
        0xFFFF,  # rmask
        0x0000,  # src_seg
        0xB800,  # dst_seg
        0xFFFF,  # wmask
        0x0000,  # kmask
    ]
    for i, w in enumerate(pkt2):
        mem16_ds(0x0340 + 2 * i, sw16(w))
    mem16_es(0x7D76, sw16(0x0005))
    mem16_es(0x7D78, sw16(0x0340))
    mem16_es(0x7D7A, sw16(0x0000))
    trigger_and_wait_gcp()

    code.append(0xF4)  # hlt
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


def test_cpu_gcp_vdp_blitted_sprite(tmp_path):
    bios_path = tmp_path / "gcp_sprite.rom"
    png_path = tmp_path / "gcp_sprite.png"
    bios_path.write_bytes(build_gcp_vdp_sprite_rom())

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--frames", "2",
            "--screenshot", str(png_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    img = Image.open(png_path)
    assert img.size == (752, 480)

    blue = (rgb3_to_8(0), rgb3_to_8(0), rgb3_to_8(5))
    yellow = (rgb3_to_8(7), rgb3_to_8(7), rgb3_to_8(1))
    red = (rgb3_to_8(7), rgb3_to_8(1), rgb3_to_8(1))

    # Row 0 (dx=0, dy=0), 320x200 2x-wide pixels:
    # px0 (x=0): untouched blue background (dst_sft=11 skipped nibble 0)
    # px1 (x=2): yellow (0xE) from shifted sprite
    # px2 (x=4): blue preserved! (sprite nibble 0x0 was transparent)
    # px3 (x=6): red (0xC) from shifted sprite
    # px4 (x=8): blue preserved! (sprite nibble 0x0 in next word was transparent)
    assert img.getpixel((0, 0)) == blue
    assert img.getpixel((2, 0)) == yellow
    assert img.getpixel((4, 0)) == blue
    assert img.getpixel((6, 0)) == red
    assert img.getpixel((8, 0)) == blue


def test_sdl2_gui_mode(tmp_path):
    """Verify SDL2 --gui pipeline (window/texture/audio/event loop) via SDL dummy drivers
    when built with SDL2, or clean error reporting when built with USE_SDL2=0."""
    import os

    help_res = subprocess.run(
        [str(SIM_BIN), "--help"],
        capture_output=True,
        text=True,
        check=True,
    )
    bios_path = tmp_path / "vdp_bars_gui.rom"
    png_path = tmp_path / "frame_gui.png"
    bios_path.write_bytes(build_vdp_test_rom())

    env = os.environ.copy()
    env["SDL_VIDEODRIVER"] = "dummy"
    env["SDL_AUDIODRIVER"] = "dummy"

    if "SDL2 GUI Controls" in help_res.stdout:
        res = subprocess.run(
            [
                str(SIM_BIN),
                "--gui",
                "--scale", "1",
                "--bios", str(bios_path),
                "--frames", "2",
                "--screenshot", str(png_path),
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "halted=1" in res.stdout, res.stdout
        img = Image.open(png_path)
        assert img.size == (752, 480)
        assert img.getpixel((10, 10)) == (rgb3_to_8(1), rgb3_to_8(2), rgb3_to_8(3))
        assert img.getpixel((51, 37)) == (rgb3_to_8(0), rgb3_to_8(5), rgb3_to_8(0))

        # Also verify --no-imgui cleanly disables the Dear ImGui overlay
        res_no_ui = subprocess.run(
            [
                str(SIM_BIN),
                "--gui",
                "--no-imgui",
                "--scale", "1",
                "--bios", str(bios_path),
                "--frames", "2",
            ],
            env=env,
            capture_output=True,
            text=True,
            check=True,
        )
        assert "halted=1" in res_no_ui.stdout, res_no_ui.stdout
    else:
        res = subprocess.run(
            [str(SIM_BIN), "--gui"],
            env=env,
            capture_output=True,
            text=True,
            check=False,
        )
        assert res.returncode != 0
        assert "without SDL2" in res.stderr


def build_vyper_dither_rom() -> bytes:
    """Assemble a 32 KB BIOS ROM that loads Vyper's palette (green border,
    dark olive pal[1], white pal[5]) at dx=51, dy=37 and fills 320x200 4bpp
    VRAM with alternating white/olive 1-pixel stripes (0x5151)."""
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()

    def out16(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.extend(bytes([0xEF]))

    out16(0x8322, 0x0151)
    poll_loop = len(code)
    code.extend(bytes([0xBA]) + struct.pack("<H", 0x8320))
    code.extend(bytes([0xED]))
    code.extend(bytes([0xA9, 0x80, 0x00]))
    code.extend(bytes([0x74, (poll_loop - (len(code) + 2)) & 0xFF]))

    out16(0x8320, 0x0000)
    out16(0x8322, 0x0154)
    pal = [(0, 0, 0)] * 16
    pal[0] = (4, 1, 7)  # sky purple
    pal[1] = (2, 2, 1)  # dark olive
    pal[4] = (6, 2, 4)  # pink
    pal[5] = (7, 6, 7)  # white
    pal[15] = (0, 4, 0) # green border
    for r3, g3, b3 in pal:
        out16(0x8320, pal_word(r3, g3, b3))

    out16(0x8322, 0x0151)
    out16(0x8320, 15 << 8)
    out16(0x8322, 0x0150)
    out16(0x8320, (7 << 12) | (7 << 8))  # dx=51, dy=37

    # Fill VRAM with sw(0x5151) -> alternating white(5) and olive(1) 320px columns
    code.extend(bytes([
        0xB8, 0x00, 0xB8,       # mov ax, 0xB800
        0x8E, 0xC0,             # mov es, ax
        0x31, 0xFF,             # xor di, di
        0xB9, 0x00, 0x3E,       # mov cx, 15872
        0xB8, 0x51, 0x51,       # mov ax, 0x5151
        0xFC,                   # cld
        0xF3, 0xAB,             # rep stosw
        0xF4,                   # hlt
    ]))
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    return bytes(rom)


def test_ntsc_composite_preview(tmp_path):
    """Verify --composite converts Vyper's 1-pixel alternating white/olive stripes
    into a smooth solid green NTSC artifact color and darkens the border via CRT gamma."""
    bios_path = tmp_path / "vyper_dither.rom"
    png_path = tmp_path / "frame_ntsc.png"
    bios_path.write_bytes(build_vyper_dither_rom())

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--composite",
            "--frames", "2",
            "--screenshot", str(png_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "NTSC" in res.stdout, res.stdout
    img = Image.open(png_path)
    assert img.size == (752, 480)

    # Border (0, 146, 0) should be darkened by CRT gamma to deep green (~0, 74, 0)
    br, bg, bb = img.getpixel((10, 10))
    assert br == 0 and 55 <= bg <= 95 and bb == 0, f"Unexpected composite border: {(br, bg, bb)}"

    # Interior 320px alternating white/olive pixels should blend into uniform green artifact color
    # (real Mindset 248 deg phase calibration yields warm green ~(94, 157, 0))
    samples = [img.getpixel((120 + dx, 120)) for dx in range(4)]
    for r, g, b in samples:
        assert g > 130 and r < 110 and g > r + 50 and b < 15, f"Expected green NTSC artifact, got {samples}"
    # Verify exact-null FIR suppresses 4-sample subcarrier ripple (zero vertical stripes)
    for ch in range(3):
        vals = [s[ch] for s in samples]
        assert max(vals) - min(vals) <= 2, f"Visible subcarrier ripple in channel {ch}: {samples}"


def test_sound_i8042_full_system_wav(tmp_path):
    """End-to-end Sound i8042 MCU test through s80x86 -> 0x82A0-0x82A3 -> mcs48_upi41 ->
    multiplying DAC -> --wav stereo PCM recording and --log-snd I/O tracing."""
    import wave

    # 2 KB i8042 sound MCU firmware:
    #   Wait for host command/data bytes via JNIBF -> IN A, DBB:
    #     F1=1 (0x82A2 CMD):  OUTL P2, A (volume)
    #     F1=0 (0x82A0 DATA): OUTL P1, A (waveform)
    #     Echo A back via OUT DBB, A
    snd_code = bytes([
        0xD6, 0x00,         # 00: JNIBF 0x00
        0x22,               # 02: IN A, DBB
        0x76, 0x08,         # 03: JF1 0x08
        0x39,               # 05: OUTL P1, A
        0x04, 0x09,         # 06: JMP 0x09
        0x3A,               # 08: OUTL P2, A
        0x02,               # 09: OUT DBB, A
        0x04, 0x00,         # 0A: JMP 0x00
    ])
    snd_rom = snd_code.ljust(2048, b"\x00")
    snd_path = tmp_path / "snd_test.bin"
    snd_path.write_bytes(snd_rom)

    # 80186 BIOS ROM: write P1=0xC0 (+64) via 0x82A0, wait OBF & read echo,
    # write P2=0x80 (128) via 0x82A2, wait OBF & read echo, then HLT.
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()

    def send_snd(port: int, val: int):
        # Poll IBF (bit 1 of 0x82A2) == 0
        ibf_loop = len(code)
        code.extend(bytes([0xBA]) + struct.pack("<H", 0x82A2))
        code.extend(bytes([0xEC, 0xA8, 0x02]))  # in al, dx; test al, 2
        code.extend(bytes([0x75, (ibf_loop - (len(code) + 2)) & 0xFF]))
        # Write byte to port
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB0, val, 0xEE]))   # mov al, val; out dx, al
        # Poll OBF (bit 0 of 0x82A2) == 1
        obf_loop = len(code)
        code.extend(bytes([0xBA]) + struct.pack("<H", 0x82A2))
        code.extend(bytes([0xEC, 0xA8, 0x01]))  # in al, dx; test al, 1
        code.extend(bytes([0x74, (obf_loop - (len(code) + 2)) & 0xFF]))
        # Read echo byte from 0x82A0
        code.extend(bytes([0xBA]) + struct.pack("<H", 0x82A0))
        code.extend(bytes([0xEC]))              # in al, dx

    send_snd(0x82A0, 0xC0)  # wave = +64
    send_snd(0x82A2, 0x80)  # vol  = 128 -> DAC = +64 * 128 = +8192
    code.append(0xF4)       # hlt

    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "snd_bios.rom"
    bios_path.write_bytes(bytes(rom))
    wav_path = tmp_path / "snd_out.wav"

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--snd-rom", str(snd_path),
            "--no-stereo",
            "--cycles", "50000",
            "--wav", str(wav_path),
            "--log-snd",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "SND WR [82A0]" in res.stdout and "SND WR [82A2]" in res.stdout, res.stdout
    assert wav_path.exists()

    with wave.open(str(wav_path), "rb") as wf:
        assert wf.getnchannels() == 2
        assert wf.getsampwidth() == 2
        assert wf.getframerate() == 48000
        nframes = wf.getnframes()
        assert nframes > 40, f"Expected >40 audio frames, got {nframes}"
        raw = wf.readframes(nframes)
        samples = struct.unpack(f"<{nframes * 2}h", raw)
        left_pk = max(samples[0::2])
        # Peak tracks the +8192 step through BW6 SVF (+9.5% overshoot -> ~8870); at ~1.7 ms 14.6 Hz DC blocker holds ~7000 in mono fallback
        assert 8000 <= left_pk <= 9200, f"Unexpected Left peak PCM: {left_pk}"
        assert 6700 <= samples[-2] <= 7900 and samples[-1] == samples[-2], f"Unexpected final mono PCM: {samples[-4:]}"


def test_sound_stereo_module_full_system_wav(tmp_path):
    """End-to-end Stereo Sound Module (Slot 0, 0x8080-0x80BF, ID 0x13) verification:
    System MCU toggles P2[6] (module_id_mode) so s80x86 reads Slot 0 ID 0x13, then
    programs independent L (+8192) and R (-16320) DAC channels into --wav."""
    import wave

    # System MCU ROM: poll host writes -> OUTL P2, A (controls module_id_mode = ~P2[6])
    sys_code = bytes([
        0xD6, 0x00,         # 00: JNIBF 0x00
        0x22,               # 02: IN A, DBB
        0x3A,               # 03: OUTL P2, A
        0x04, 0x00,         # 04: JMP 0x00
    ])
    sys_path = tmp_path / "sys_id.bin"
    sys_path.write_bytes(sys_code.ljust(2048, b"\x00"))

    # Shared Sound MCU ROM (loaded into both On-board 0x82A0 and Slot 0 0x8080 MCUs)
    snd_code = bytes([
        0xD6, 0x00,         # 00: JNIBF 0x00
        0x22,               # 02: IN A, DBB
        0x76, 0x08,         # 03: JF1 0x08
        0x39,               # 05: OUTL P1, A
        0x04, 0x09,         # 06: JMP 0x09
        0x3A,               # 08: OUTL P2, A
        0x02,               # 09: OUT DBB, A
        0x04, 0x00,         # 0A: JMP 0x00
    ])
    snd_path = tmp_path / "snd_stereo.bin"
    snd_path.write_bytes(snd_code.ljust(2048, b"\x00"))

    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()

    def set_sys_p2(val: int):
        ibf = len(code)
        code.extend(bytes([0xBA]) + struct.pack("<H", 0x8282))
        code.extend(bytes([0xEC, 0xA8, 0x02, 0x75, (ibf - (len(code) + 8)) & 0xFF]))
        code.extend(bytes([0xB0, val, 0xEE]))
        # Wait briefly so System MCU executes OUTL P2, A
        code.extend(bytes([0xB9, 0x20, 0x00, 0xE2, 0xFE]))

    def send_snd(base_port: int, a0_off: int, val: int):
        ibf = len(code)
        code.extend(bytes([0xBA]) + struct.pack("<H", base_port + 2))
        code.extend(bytes([0xEC, 0xA8, 0x02, 0x75, (ibf - (len(code) + 8)) & 0xFF]))
        code.extend(bytes([0xBA]) + struct.pack("<H", base_port + a0_off))
        code.extend(bytes([0xB0, val, 0xEE]))
        obf = len(code)
        code.extend(bytes([0xBA]) + struct.pack("<H", base_port + 2))
        code.extend(bytes([0xEC, 0xA8, 0x01, 0x74, (obf - (len(code) + 8)) & 0xFF]))
        code.extend(bytes([0xBA]) + struct.pack("<H", base_port))
        code.extend(bytes([0xEC]))

    # 1. Enter module_id_mode (P2[6] = 0 -> 0xBF), probe Slot 0 ID at 0x8080 -> log to 0x9100
    set_sys_p2(0xBF)
    code.extend(bytes([0xBA, 0x80, 0x80, 0xEC, 0x32, 0xE4]))  # in al, 0x8080; xor ah, ah
    code.extend(bytes([0xBA, 0x00, 0x91, 0xEF]))              # out 0x9100, ax (expect 0x0013)

    # 2. Exit module_id_mode (P2[6] = 1 -> 0xFF)
    set_sys_p2(0xFF)

    # 3. Left (on-board 0x82A0): wave=0xC0 (+64), vol=0x80 (128) -> +8192
    #    Right (Slot 0 0x8080):  wave=0x40 (-64), vol=0xFF (255) -> -16320
    send_snd(0x82A0, 0, 0xC0)
    send_snd(0x82A0, 2, 0x80)
    send_snd(0x8080, 0, 0x40)
    send_snd(0x8080, 2, 0xFF)
    code.append(0xF4)

    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "stereo_bios.rom"
    bios_path.write_bytes(bytes(rom))
    wav_path = tmp_path / "stereo_out.wav"

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--sys-rom", str(sys_path),
            "--snd-rom", str(snd_path),
            "--stereo",
            "--cycles", "50000",
            "--wav", str(wav_path),
            "--log-io",
            "--log-snd",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "IO WR [9100] = 0013" in res.stdout, res.stdout
    assert "SND WR [82A0]" in res.stdout and "SND WR [8080]" in res.stdout, res.stdout
    assert wav_path.exists()

    with wave.open(str(wav_path), "rb") as wf:
        nframes = wf.getnframes()
        raw = wf.readframes(nframes)
        samples = struct.unpack(f"<{nframes * 2}h", raw)
        assert 6700 <= samples[-2] <= 8200, f"Unexpected stereo Left final PCM: {samples[-4:]}"
        assert -16400 <= samples[-1] <= -13000, f"Unexpected stereo Right final PCM: {samples[-4:]}"


def test_rs232_loopback_and_cart_cli(tmp_path):
    """End-to-end Verilator CLI test verifying split --cart1-lo/--cart1-hi interleaving,
    --cart1-nvram hybrid RAM, external --rs232-loopback wire (TXD->RXD, RTS->CTS, DTR->DSR),
    INS8250 INT0 IRQ dispatch, and --log-rs232 byte tracing."""
    # Split 8 KB LO + 8 KB HI Cart 1 EPROMs -> interleaved 16 KB starting with "AD" (0x4441), 0x5A3C
    cart_lo = bytearray(b"\xFF" * 4096)
    cart_hi = bytearray(b"\xFF" * 4096)
    cart_lo[0], cart_hi[0] = 0x41, 0x44  # 0x4441 ("AD")
    cart_lo[1], cart_hi[1] = 0x3C, 0x5A  # 0x5A3C
    lo_path = tmp_path / "cart1_lo.bin"
    hi_path = tmp_path / "cart1_hi.bin"
    lo_path.write_bytes(cart_lo)
    hi_path.write_bytes(cart_hi)

    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()
    code += bytes([0xFA])                                    # cli
    code += bytes([0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0])      # xor ax,ax; mov ds,ax; mov ss,ax
    code += bytes([0xBC, 0x00, 0x10])                        # mov sp, 0x1000

    # Verify Cart 1 interleaved words at 0x8000:0000 == 0x4441 and +2 == 0x5A3C (hang if mismatch)
    code += bytes([0xB8, 0x00, 0x80, 0x8E, 0xC0])            # mov ax, 0x8000; mov es, ax
    code += bytes([0x26, 0x81, 0x3E, 0x00, 0x00, 0x41, 0x44])# cmp word es:[0], 0x4441
    code += bytes([0x75, 0xFE])                              # jne $
    code += bytes([0x26, 0x81, 0x3E, 0x02, 0x00, 0x3C, 0x5A])# cmp word es:[2], 0x5A3C
    code += bytes([0x75, 0xFE])                              # jne $

    # Verify Cart 1 hybrid 4 KB NVRAM at 0x9000:0000 wraps at +0x1000
    code += bytes([0xB8, 0x00, 0x90, 0x8E, 0xC0])            # mov ax, 0x9000; mov es, ax
    code += bytes([0x26, 0xC7, 0x06, 0x00, 0x00, 0x77, 0xBB])# mov word es:[0], 0xBB77
    code += bytes([0x26, 0x81, 0x3E, 0x00, 0x10, 0x77, 0xBB])# cmp word es:[0x1000], 0xBB77
    code += bytes([0x75, 0xFE])                              # jne $

    # Install INT0 ISR (vector 0x0C -> 0000:0030) at F800:0100
    code += bytes([0xC7, 0x06, 0x30, 0x00, 0x00, 0x01])
    code += bytes([0xC7, 0x06, 0x32, 0x00, 0x00, 0xF8])
    code += bytes([0xC6, 0x06, 0x00, 0x05, 0x00])            # rx byte mailbox [0x500] = 0

    # Unmask PCB INT0 (0xFF38=0, 0xFF28=0xFFEF)
    code += bytes([0xBA, 0x38, 0xFF, 0x31, 0xC0, 0xEF])
    code += bytes([0xBA, 0x28, 0xFF, 0xB8, 0xEF, 0xFF, 0xEF])

    # Configure INS8250: DLL=1 (93750 baud @ 1.5 MHz), 8N1, MCR=0x03 (DTR+RTS, NO internal loopback!)
    code += bytes([0xBA, 0xC6, 0x80, 0xB0, 0x80, 0xEE])      # LCR = 0x80
    code += bytes([0xBA, 0xC0, 0x80, 0xB0, 0x01, 0xEE])      # DLL = 1
    code += bytes([0xBA, 0xC2, 0x80, 0xB0, 0x00, 0xEE])      # DLM = 0
    code += bytes([0xBA, 0xC6, 0x80, 0xB0, 0x03, 0xEE])      # LCR = 0x03
    code += bytes([0xBA, 0xC8, 0x80, 0xB0, 0x03, 0xEE])      # MCR = 0x03 (DTR=1, RTS=1)

    # Check external loopback MSR (0x80CC): CTS(bit 4) + DSR(bit 5) must both be 1
    code += bytes([0xBA, 0xCC, 0x80, 0xEC])                  # in al, 0x80CC
    code += bytes([0x24, 0x30, 0x3C, 0x30, 0x75, 0xFE])      # and al,0x30; cmp al,0x30; jne $

    # Enable RX IRQ (IER=0x01), sti, and send 'M' (0x4D) over external wire loopback
    code += bytes([0xBA, 0xC2, 0x80, 0xB0, 0x01, 0xEE])      # IER = 0x01
    code += bytes([0xFB])                                    # sti
    code += bytes([0xBA, 0xC0, 0x80, 0xB0, 0x4D, 0xEE])      # THR = 'M'

    # Spin until INT0 ISR stores 'M' in [0x500]
    spin_off = len(code)
    code += bytes([0x80, 0x3E, 0x00, 0x05, 0x4D])            # cmp byte [0x500], 'M'
    code += bytes([0x75, (spin_off - (len(code) + 2)) & 0xFF])
    code += bytes([0xF4])                                    # hlt

    rom[0:len(code)] = code
    isr = bytearray([
        0x50, 0x52,                                          # push ax; push dx
        0xBA, 0xC0, 0x80, 0xEC,                              # mov dx, 0x80C0; in al, dx (RBR)
        0xA2, 0x00, 0x05,                                    # mov [0x500], al
        0xBA, 0x22, 0xFF, 0xB8, 0x0C, 0x00, 0xEF,            # EOI INT0
        0x5A, 0x58, 0xCF,                                    # pop dx; pop ax; iret
    ])
    rom[0x0100:0x0100 + len(isr)] = isr
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "rs232_cart_bios.rom"
    bios_path.write_bytes(bytes(rom))

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--cart1-lo", str(lo_path),
            "--cart1-hi", str(hi_path),
            "--cart1-nvram",
            "--rs232-loopback",
            "--rs232-baud", "93750",
            "--log-rs232",
            "--cycles", "40000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert 'Loaded Cart 1 (0x80000): 8192 bytes + 4 KB NVRAM (Mindset ROM "AD", bootable)' in res.stdout, res.stdout
    assert "RS-232 TX->HOST: 0x4D 'M'" in res.stdout, res.stdout

    # Swapping --cart1-lo and --cart1-hi should emit a clear diagnostic warning
    res_swap = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--cart1-lo", str(hi_path),
            "--cart1-hi", str(lo_path),
            "--cycles", "100",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "appear swapped" in res_swap.stderr, res_swap.stderr


def test_sasi_hd_dma1_boot_cli(tmp_path):
    """End-to-end Verilator CLI test verifying Slot 2 SASI Hard Disk (0x8100-0x813F),
    80186 unsynchronized DMA1 (0xA206 read / 0x1606 write) sector transfers, and
    persistent write-back to the --hd disk image."""
    hd_path = tmp_path / "mindset_c.hdv"
    disk = bytearray(16 * 512)
    # Seed LBA 0 with a signature + recognizable pattern
    disk[0:4] = b"MSET"
    disk[510:512] = b"\x55\xAA"
    hd_path.write_bytes(disk)

    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()
    code += bytes([0xFA, 0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0, 0xBC, 0x00, 0x10])  # cli; ds=ss=0; sp=0x1000

    def out16(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.extend(bytes([0xEF]))

    def out8(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB0, val & 0xFF, 0xEE]))

    def wait_status(mask: int, exp: int):
        loop = len(code)
        code.extend(bytes([0xBA, 0x10, 0x81, 0xEC]))           # mov dx, 0x8110; in al, dx
        code.extend(bytes([0x24, mask, 0x3C, exp]))            # and al, mask; cmp al, exp
        code.extend(bytes([0x75, (loop - (len(code) + 2)) & 0xFF]))

    def send_cdb(cdb: bytes):
        out8(0x8120, 0x01)                                     # Select Target 0
        for b in cdb:
            wait_status(0x90, 0x00)                            # *REQ=0, *C/D=0
            out8(0x8130, b)

    def read_status_ok():
        wait_status(0x80, 0x00)
        code.extend(bytes([0xBA, 0x30, 0x81, 0xEC, 0x3C, 0x00, 0x75, 0xFE]))  # status == 0
        wait_status(0x80, 0x00)
        code.extend(bytes([0xBA, 0x30, 0x81, 0xEC, 0x3C, 0x00, 0x75, 0xFE]))  # msg == 0

    # 1) Verify DIP switch port 0x8120 == 0x7F (Type 0: <=12MB, bit 6 = 1)
    code.extend(bytes([0xBA, 0x20, 0x81, 0xEC, 0x3C, 0x7F, 0x75, 0xFE]))

    # 2) SASI Read (0x08) LBA=0, count=1 via 80186 unsync DMA1 (0x8130 -> 0000:7C00)
    out16(0xFFD0, 0x8130)  # D1SRCL = 0x8130 (IO)
    out16(0xFFD2, 0x0000)
    out16(0xFFD4, 0x7C00)  # D1DSTL = 0x7C00 (RAM)
    out16(0xFFD6, 0x0000)
    send_cdb(bytes([0x08, 0x00, 0x00, 0x00, 0x01, 0x00]))
    wait_status(0x90, 0x10)  # *REQ=0, *C/D=1 (Data phase)
    out16(0xFFD8, 512)       # D1TC = 512 bytes
    out16(0xFFDA, 0xA206)    # D1CON = Mem dst inc, IO src fixed, TC_STOP, UNSYNC, CHG+ST, BYTE
    read_status_ok()

    # Verify boot signature 0xAA55 at [0x7DFE] and "MS" (0x534D) at [0x7C00]
    code.extend(bytes([0x81, 0x3E, 0x00, 0x7C, 0x4D, 0x53, 0x75, 0xFE]))
    code.extend(bytes([0x81, 0x3E, 0xFE, 0x7D, 0x55, 0xAA, 0x75, 0xFE]))

    # 3) Modify [0x7C00] = "OK" (0x4B4F) and SASI Write (0x0A) to LBA=1 via DMA1 (0x1606)
    code.extend(bytes([0xC7, 0x06, 0x00, 0x7C, 0x4F, 0x4B]))
    out16(0xFFD0, 0x7C00)  # D1SRCL = 0x7C00 (RAM)
    out16(0xFFD2, 0x0000)
    out16(0xFFD4, 0x8130)  # D1DSTL = 0x8130 (IO)
    out16(0xFFD6, 0x0000)
    send_cdb(bytes([0x0A, 0x00, 0x00, 0x01, 0x01, 0x00]))
    wait_status(0x90, 0x10)
    out16(0xFFD8, 512)
    out16(0xFFDA, 0x1606)    # D1CON = IO dst fixed, Mem src inc, TC_STOP, UNSYNC, CHG+ST, BYTE
    read_status_ok()

    code.append(0xF4)  # hlt
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "sasi_bios.rom"
    bios_path.write_bytes(bytes(rom))

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--hd", str(hd_path),
            "--log-sasi",
            "--cycles", "50000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "Mounted SASI Hard Disk C:" in res.stdout, res.stdout
    assert "SASI SD RD drv=C lba=0" in res.stdout, res.stdout
    assert "SASI SD WR drv=C lba=1" in res.stdout, res.stdout
    assert "Saved modified SASI Hard Disk C:" in res.stdout, res.stdout

    # Verify persistent write-back on disk at LBA 1
    saved = hd_path.read_bytes()
    assert saved[512:516] == b"OKET", f"Unexpected LBA 1 header: {saved[512:516]!r}"
    assert saved[512 + 510 : 512 + 512] == b"\x55\xAA"


def test_cf_card_read_write(tmp_path):
    """CompactFlash module: 8-bit mode, PIO read of LBA 0, write of LBA 1, and write-back of the image."""
    card = tmp_path / "card.img"
    sector0 = bytes((i * 7 + 3) & 0xFF for i in range(512))
    card.write_bytes(sector0 + bytes(2047 * 512))

    code = bytearray([0xFA, 0xFC, 0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xC0])  # cli; cld; ds=es=0

    def command(op: int, lba: int = 0, feature: int = 0):
        for port, val in ((0x8182, feature), (0x8184, 1), (0x8186, lba), (0x8188, 0), (0x818A, 0),
                          (0x818C, 0xE0), (0x818E, op)):
            code.extend(bytes([0xBA]) + struct.pack("<H", port) + bytes([0xB0, val, 0xEE]))

    def wait_status(val: int):
        # mov dx, 0x818E; in al, dx; cmp al, val; jne
        code.extend(bytes([0xBA, 0x8E, 0x81, 0xEC, 0x3C, val, 0x75, 0xFB]))

    wait_status(0x50)
    command(0xEF, feature=0x01)
    wait_status(0x50)
    command(0x20)
    wait_status(0x58)
    # mov di, 0x7C00; mov cx, 512; mov dx, 0x8180; l: in al, dx; stosb; loop l
    code.extend(bytes([0xBF, 0x00, 0x7C, 0xB9, 0x00, 0x02, 0xBA, 0x80, 0x81, 0xEC, 0xAA, 0xE2, 0xFC]))
    wait_status(0x50)
    code.extend(bytes([0xC7, 0x06, 0x00, 0x7C, 0x4F, 0x4B]))  # mov word [0x7C00], "OK"
    command(0x30, lba=1)
    wait_status(0x58)
    # mov si, 0x7C00; mov cx, 512; mov dx, 0x8180; l: lodsb; out dx, al; loop l
    code.extend(bytes([0xBE, 0x00, 0x7C, 0xB9, 0x00, 0x02, 0xBA, 0x80, 0x81, 0xAC, 0xEE, 0xE2, 0xFC]))
    wait_status(0x50)
    code.append(0xF4)

    rom = bytearray(b"\x90" * 0x8000)
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "cf_bios.rom"
    bios_path.write_bytes(bytes(rom))

    args = [str(SIM_BIN), "--bios", str(bios_path), "--cf", str(card), "--log-cf", "--stop-on-hlt", "--cycles", "200000"]
    res = subprocess.run(args, capture_output=True, text=True, check=True)
    assert "halted=1" in res.stdout, res.stdout
    assert "Inserted CompactFlash card:" in res.stdout, res.stdout
    assert "CF SD RD" in res.stdout and "CF SD WR" in res.stdout, res.stdout
    saved = card.read_bytes()
    assert saved[:512] == sector0
    assert saved[512:1024] == b"OK" + sector0[2:]
    assert saved[1024:] == bytes(2046 * 512)

    # Write-protected: the write fails, so the program waits forever and the image stays as it was
    res = subprocess.run(args + ["--cf-ro"], capture_output=True, text=True, check=True)
    assert "halted=0" in res.stdout, res.stdout
    assert "Saved modified CompactFlash" not in res.stdout
    assert card.read_bytes() == saved


def test_verilator_sys_nvram_and_power_fail(tmp_path):
    """Verify Vmindset_top battery-backed NVRAM defaults, --nvram save/reload, and --power-fail."""
    # Minimal System i8042 ROM: wipe RAM[0x20..0x3F] = 0x01, JMP 0x100, reply to 0x80..0x9F
    sys_rom = bytearray(2048)
    sys_rom[0:12] = bytes([
        0xB8, 0x20, 0xB9, 0x20, 0x23, 0x01, 0xA0, 0x18, 0xE9, 0x04, 0x24, 0x00,
    ])
    sys_rom[0x100:0x10C] = bytes([
        0xD6, 0x00, 0x22, 0x53, 0x1F, 0x43, 0x20, 0xA8, 0xF0, 0x02, 0x24, 0x00,
    ])
    sys_rom_path = tmp_path / "sys_nvram_test.rom"
    sys_rom_path.write_bytes(bytes(sys_rom))

    # Minimal 32 KB BIOS: delay for syscpu cold-init, query 0x9D -> out 0x9070, 0x9E -> out 0x9072, HLT
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray([0xB9, 0xFA, 0x00, 0xE2, 0xFE])  # mov cx, 250; loop $
    for cmd, out_port in ((0x9D, 0x9070), (0x9E, 0x9072)):
        w1 = len(code)
        code += bytes([0xBA, 0x82, 0x82, 0xEC, 0xA8, 0x02, 0x75, (w1 - (len(code) + 8)) & 0xFF])
        code += bytes([0xB0, cmd, 0xEE])
        w2 = len(code)
        code += bytes([0xBA, 0x82, 0x82, 0xEC, 0xA8, 0x01, 0x74, (w2 - (len(code) + 8)) & 0xFF])
        code += bytes([0xBA, 0x80, 0x82, 0xEC, 0x30, 0xE4])
        code += bytes([0xBA]) + struct.pack("<H", out_port) + bytes([0xEF])
    code.append(0xF4)
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "nvram_bios.rom"
    bios_path.write_bytes(bytes(rom))
    nvram_path = tmp_path / "sys.nvram"

    # 1) Default battery-backed boot creates 32-byte --nvram with cfg=0x34 (bit 5 set), pos=0x77
    res1 = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--sys-rom", str(sys_rom_path),
            "--nvram", str(nvram_path),
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "50000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res1.stdout, res1.stdout
    assert "IO WR [9070] = 0034" in res1.stdout, res1.stdout
    assert "IO WR [9072] = 0077" in res1.stdout, res1.stdout
    assert nvram_path.exists()
    saved = bytearray(nvram_path.read_bytes())
    assert len(saved) == 32 and saved[0x1D] == 0x34 and saved[0x1E] == 0x77

    # 2) Edit saved NVRAM (cfg=0x76, pos=0x55) and verify reload restores custom values
    saved[0x1D] = 0x76
    saved[0x1E] = 0x55
    nvram_path.write_bytes(bytes(saved))
    res2 = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--sys-rom", str(sys_rom_path),
            "--nvram", str(nvram_path),
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "50000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res2.stdout, res2.stdout
    assert "IO WR [9070] = 0076" in res2.stdout, res2.stdout
    assert "IO WR [9072] = 0055" in res2.stdout, res2.stdout

    # 3) --power-fail leaves cold-reset 0x01 (bit 5 == 0) untouched
    res3 = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--sys-rom", str(sys_rom_path),
            "--power-fail",
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "50000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res3.stdout, res3.stdout
    assert "IO WR [9070] = 0001" in res3.stdout, res3.stdout
    assert "IO WR [9072] = 0001" in res3.stdout, res3.stdout


def test_verilator_floppy_writeback_and_cart_nvram_files(tmp_path):
    """Verify --cart1-nvram-file (4 KB hybrid), --cart2-nvram-file (32 KB pure),
    Floppy A write-back persistence, and --floppy-a-ro write-protect enforcement."""
    # Build Cart 1 ROM ("AD") + 360 KB blank Floppy A image
    cart1_rom = tmp_path / "cart1.rom"
    cart1_rom.write_bytes(bytes([0x41, 0x44, 0x10, 0x00]) + bytes(16380))
    cart1_nv = tmp_path / "cart1_hyb.nvram"
    cart2_nv = tmp_path / "cart2_pure.nvram"
    floppy_img = tmp_path / "disk_a.img"
    floppy_img.write_bytes(bytes(368640))

    # Assemble 32 KB BIOS that:
    # 1) Reads initial Cart1 hybrid NVRAM [9000:0000] -> port 0x9080, writes 0xCAFE to [9000:0000]
    # 2) Reads initial Cart2 pure NVRAM [C000:0000]   -> port 0x9082, writes 0xBEEF to [C000:0000]
    # 3) Uses i8272A FDC + DMA1 to write a 512-byte sector ("FLOP") to Floppy A C=0,H=0,R=1,
    #    outputs ST1 to port 0x9084, and halts.
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray([
        0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0, 0xBC, 0x00, 0x10,  # xor ax,ax; ds=ss=0; sp=0x1000
    ])

    def out16(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.append(0xEF)

    def fdc_wr(val: int):
        w = len(code)
        code.extend(bytes([0xBA, 0x60, 0x80, 0xEC, 0x24, 0xC0, 0x3C, 0x80]))  # MSR: RQM=1, DIO=0
        code.extend(bytes([0x75, (w - (len(code) + 2)) & 0xFF]))
        code.extend(bytes([0xBA, 0x62, 0x80, 0xB0, val & 0xFF, 0xEE]))

    def fdc_rd_al():
        w = len(code)
        code.extend(bytes([0xBA, 0x60, 0x80, 0xEC, 0x24, 0xC0, 0x3C, 0xC0]))  # MSR: RQM=1, DIO=1
        code.extend(bytes([0x75, (w - (len(code) + 2)) & 0xFF]))
        code.extend(bytes([0xBA, 0x62, 0x80, 0xEC]))

    # 1) Cart 1 hybrid 4 KB NVRAM (0x9000:0000)
    code += bytes([
        0xB8, 0x00, 0x90, 0x8E, 0xC0,              # mov es, 0x9000
        0x26, 0xA1, 0x00, 0x00,                    # mov ax, es:[0]
        0xBA, 0x80, 0x90, 0xEF,                    # out 0x9080, ax
        0x26, 0xC7, 0x06, 0x00, 0x00, 0xFE, 0xCA,  # mov word es:[0], 0xCAFE
    ])
    # 2) Cart 2 pure 32 KB NVRAM (0xC000:0000)
    code += bytes([
        0xB8, 0x00, 0xC0, 0x8E, 0xC0,              # mov es, 0xC000
        0x26, 0xA1, 0x00, 0x00,                    # mov ax, es:[0]
        0xBA, 0x82, 0x90, 0xEF,                    # out 0x9082, ax
        0x26, 0xC7, 0x06, 0x00, 0x00, 0xEF, 0xBE,  # mov word es:[0], 0xBEEF
    ])
    # 3) Prepare 512-byte buffer at 0000:2000 starting with "FLOP"
    code += bytes([
        0xC7, 0x06, 0x00, 0x20, 0x46, 0x4C,        # "FL"
        0xC7, 0x06, 0x02, 0x20, 0x4F, 0x50,        # "OP"
    ])
    # Select Floppy A Motor ON (0x8050 = 0x02) & set FDC DMA TC = 511 (0x8058)
    out16(0x8050, 0x0002)
    out16(0x8058, 511)
    # Program 80186 DMA1: Mem src 0000:2000 -> IO dst 0x8054 (FDC DMA), 512 bytes, DST-synced
    out16(0xFFD0, 0x2000)  # D1SRCL
    out16(0xFFD2, 0x0000)  # D1SRCH
    out16(0xFFD4, 0x8054)  # D1DSTL (FDC DMA Data)
    out16(0xFFD6, 0x0000)  # D1DSTH
    out16(0xFFD8, 512)     # D1TC
    out16(0xFFDA, 0x1686)  # MEM_SRC inc, IO_DST fixed, TC_STOP, DST_SYNC(10), CHG+ST, BYTE
    # Send i8272A WRITE DATA (0x45, MFM): drv=0, C=0, H=0, R=1, N=2, EOT=1, GPL=0x2A, DTL=0xFF
    for b in (0x45, 0x00, 0x00, 0x00, 0x01, 0x02, 0x01, 0x2A, 0xFF):
        fdc_wr(b)
    # Read 7 result bytes: ST0, ST1 (save in BL), ST2, C, H, R, N
    fdc_rd_al()                          # ST0
    fdc_rd_al()                          # ST1
    code += bytes([0x88, 0xC3])          # mov bl, al
    for _ in range(5):
        fdc_rd_al()
    code += bytes([0x30, 0xE4, 0x88, 0xD8, 0xBA, 0x84, 0x90, 0xEF])  # out 0x9084, ST1
    code.append(0xF4)                    # hlt

    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "persist_bios.rom"
    bios_path.write_bytes(bytes(rom))

    # Run 1: fresh Cart NVRAM files + writable Floppy A -> creates NVRAM files and persists sector 0
    res1 = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--cart1", str(cart1_rom),
            "--cart1-nvram-file", str(cart1_nv),
            "--cart2-nvram-file", str(cart2_nv),
            "--floppy-a", str(floppy_img),
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "80000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res1.stdout, res1.stdout
    assert "IO WR [9080] = 0000" in res1.stdout, res1.stdout  # blank initial Cart 1 hybrid NVRAM
    assert "IO WR [9082] = 0000" in res1.stdout, res1.stdout  # blank initial Cart 2 pure NVRAM
    assert "IO WR [9084] = 0000" in res1.stdout, res1.stdout  # FDC ST1 == 0x00 (success)
    assert "Saved modified Floppy A:" in res1.stdout, res1.stdout
    assert "Saved Cart 1 hybrid NVRAM:" in res1.stdout, res1.stdout
    assert "Saved Cart 2 pure NVRAM:" in res1.stdout, res1.stdout

    assert len(cart1_nv.read_bytes()) == 4096 and cart1_nv.read_bytes()[:2] == b"\xFE\xCA"
    assert len(cart2_nv.read_bytes()) == 32768 and cart2_nv.read_bytes()[:2] == b"\xEF\xBE"
    assert floppy_img.read_bytes()[:4] == b"FLOP"

    # Run 2: reload saved Cart 1/2 NVRAM files + mount Floppy A with --floppy-a-ro (Write-Protected!)
    floppy_img.write_bytes(b"ORIG" + bytes(368640 - 4))
    res2 = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--cart1", str(cart1_rom),
            "--cart1-nvram-file", str(cart1_nv),
            "--cart2-nvram-file", str(cart2_nv),
            "--floppy-a", str(floppy_img),
            "--floppy-a-ro",
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "80000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res2.stdout, res2.stdout
    assert "IO WR [9080] = CAFE" in res2.stdout, res2.stdout  # reloaded Cart 1 hybrid NVRAM!
    assert "IO WR [9082] = BEEF" in res2.stdout, res2.stdout  # reloaded Cart 2 pure NVRAM!
    assert "IO WR [9084] = 0002" in res2.stdout, res2.stdout  # FDC ST1 bit 1 (Not Writable)!
    assert "Saved modified Floppy A:" not in res2.stdout, res2.stdout
    assert floppy_img.read_bytes()[:4] == b"ORIG"


def test_sasi_standalone_c_boot_and_1410same_sequence(tmp_path):
    """Automated regression test for standalone C: hard disk boot (no --floppy-a):
    - BIOS checks Cart 1 ("AD") and transfers control to Cart 1
    - Cart 1 checks Type 2 (20 MB HH-725) DIP switch 0x5F and runs 1410SAME.EXE SASI sequence
    - Cart 1 probes unmounted Floppy A: via i8272_fdc (verifying clean ST0/ST1=0x05 fallback)
    - Cart 1 loads MBR (LBA 0) via DMA1, MBR relocates to 0000:0600, loads VBR (LBA 17),
      and VBR signals completion via IO WR [9090] = C0DE."""
    def emit_sasi_helpers(buf: bytearray):
        def out8(port: int, val: int):
            buf.extend(bytes([0xBA]) + struct.pack("<H", port))
            buf.extend(bytes([0xB0, val & 0xFF, 0xEE]))

        def out16(port: int, val: int):
            buf.extend(bytes([0xBA]) + struct.pack("<H", port))
            buf.extend(bytes([0xB8]) + struct.pack("<H", val))
            buf.append(0xEF)

        def wait_status(mask: int, exp: int):
            lp = len(buf)
            buf.extend(bytes([0xBA, 0x10, 0x81, 0xEC, 0x24, mask, 0x3C, exp]))
            buf.extend(bytes([0x75, (lp - (len(buf) + 2)) & 0xFF]))

        def read_data_eq(exp: int):
            wait_status(0x80, 0x00)
            buf.extend(bytes([0xBA, 0x30, 0x81, 0xEC, 0x3C, exp & 0xFF, 0x75, 0xFE]))

        return out8, out16, wait_status, read_data_eq

    # 1) Minimal 32 KB BIOS: jump to Cart 1 at 8000:0008
    bios = bytearray(b"\x90" * 0x8000)
    bcode = bytes([
        0xFA,                                           # cli
        0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0,             # xor ax,ax; ds=ss=0
        0xBC, 0x00, 0x10,                               # mov sp, 0x1000
        0xB8, 0x00, 0x80, 0x8E, 0xC0,                   # mov es, 0x8000
        0x26, 0x81, 0x3E, 0x00, 0x00, 0x41, 0x44,       # cmp word es:[0], "AD"
        0x75, 0xFE,                                     # jne $
        0xEA, 0x08, 0x00, 0x00, 0x80,                   # ljmp 8000:0008
    ])
    bios[0:len(bcode)] = bcode
    bios[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "bios_cboot.rom"
    bios_path.write_bytes(bytes(bios))

    # 2) Bootable 16 KB Cart 1 ROM ("AD" header at 0..7, code at 8)
    cart = bytearray(b"\xFF" * 0x4000)
    ccode = bytearray([0x41, 0x44, 0x15, 0x00, 0x04, 0x00, 0x00, 0x00])
    out8, out16, wait_status, read_data_eq = emit_sasi_helpers(ccode)

    ccode += bytes([0xFA, 0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xC0, 0x8E, 0xD0, 0xBC, 0x00, 0x10])
    # Verify Slot 2 DIP switch == 0x5F (Type 2: 20 MB HH-725, bit 6 = 1)
    ccode += bytes([0xBA, 0x20, 0x81, 0xEC, 0x3C, 0x5F, 0x75, 0xFE])

    # Run exact 1410SAME.EXE SASI sequence
    wait_status(0x40, 0x40)
    out8(0x8130, 0x01)
    out8(0x8120, 0x01)
    for b in (0x0C, 0x00, 0x00, 0x00, 0x00, 0x00, 0x02, 0x81, 0x04, 0x02, 0x81, 0x02, 0x81, 0x0B):
        wait_status(0x80, 0x00)
        out8(0x8130, b)
    read_data_eq(0x00)  # Status
    read_data_eq(0x00)  # Message

    # Probe unmounted Floppy A: via i8272_fdc (READ DATA expecting ST0 & 0xC0 == 0x40, ST1 == 0x05)
    for b in (0x66, 0x00, 0x00, 0x00, 0x01, 0x02, 0x01, 0x2A, 0xFF):
        w = len(ccode)
        ccode += bytes([0xBA, 0x60, 0x80, 0xEC, 0x24, 0xC0, 0x3C, 0x80])
        ccode += bytes([0x75, (w - (len(ccode) + 2)) & 0xFF])
        ccode += bytes([0xBA, 0x62, 0x80, 0xB0, b, 0xEE])
    for idx in range(7):
        w = len(ccode)
        ccode += bytes([0xBA, 0x60, 0x80, 0xEC, 0x24, 0xC0, 0x3C, 0xC0])
        ccode += bytes([0x75, (w - (len(ccode) + 2)) & 0xFF])
        ccode += bytes([0xBA, 0x62, 0x80, 0xEC])
        if idx == 0:
            ccode += bytes([0x24, 0xC0, 0x3C, 0x40, 0x75, 0xFE])  # ST0 abnormal termination
        elif idx == 1:
            ccode += bytes([0x3C, 0x05, 0x75, 0xFE])              # ST1 ND | MA (no media)

    # Read MBR at LBA 0 from SASI C: into 0000:7C00 via DMA1, then ljmp 0000:7C00
    out16(0xFFD0, 0x8130)
    out16(0xFFD2, 0x0000)
    out16(0xFFD4, 0x7C00)
    out16(0xFFD6, 0x0000)
    out8(0x8120, 0x01)
    for b in (0x08, 0x00, 0x00, 0x00, 0x01, 0x00):
        wait_status(0x90, 0x00)
        out8(0x8130, b)
    wait_status(0x90, 0x10)
    out16(0xFFD8, 512)
    out16(0xFFDA, 0xA206)
    read_data_eq(0x00)
    read_data_eq(0x00)
    ccode += bytes([0x81, 0x3E, 0xFE, 0x7D, 0x55, 0xAA, 0x75, 0xFE])
    ccode += bytes([0xEA, 0x00, 0x7C, 0x00, 0x00])  # ljmp 0000:7C00
    cart[0:len(ccode)] = ccode
    cart_path = tmp_path / "cart1_cboot.rom"
    cart_path.write_bytes(bytes(cart))

    # 3) MBR at LBA 0 (relocates to 0000:0600, checks partition entry at 0x07BE, boots LBA 17)
    mbr = bytearray(512)
    mcode = bytearray([
        0xFA, 0x33, 0xC0, 0x8E, 0xD0, 0xBC, 0x00, 0x7C,  # cli; ss=0; sp=0x7C00
        0x8E, 0xC0, 0x8E, 0xD8, 0xFC,                    # es=ds=0; cld
        0x8B, 0xF4, 0xBF, 0x00, 0x06,                    # si=0x7C00; di=0x0600
        0xB9, 0x00, 0x01, 0xF3, 0xA5,                    # rep movsw (256 words)
    ])
    reloc_tgt = 0x0600 + len(mcode) + 5
    mcode += bytes([0xEA]) + struct.pack("<HH", reloc_tgt, 0x0000)  # ljmp 0000:06xx
    m_out8, m_out16, m_wait, m_rd = emit_sasi_helpers(mcode)
    mcode += bytes([0x80, 0x3E, 0xBE, 0x07, 0x80, 0x75, 0xFE])        # cmp byte [0x07BE], 0x80
    mcode += bytes([0x83, 0x3E, 0xC6, 0x07, 17, 0x75, 0xFE])          # cmp word [0x07C6], 17
    m_out16(0xFFD0, 0x8130)
    m_out16(0xFFD2, 0x0000)
    m_out16(0xFFD4, 0x7C00)
    m_out16(0xFFD6, 0x0000)
    m_out8(0x8120, 0x01)
    for b in (0x08, 0x00, 0x00, 17, 0x01, 0x00):
        m_wait(0x90, 0x00)
        m_out8(0x8130, b)
    m_wait(0x90, 0x10)
    m_out16(0xFFD8, 512)
    m_out16(0xFFDA, 0xA206)
    m_rd(0x00)
    m_rd(0x00)
    mcode += bytes([0x81, 0x3E, 0xFE, 0x7D, 0x55, 0xAA, 0x75, 0xFE])
    mcode += bytes([0xEA, 0x00, 0x7C, 0x00, 0x00])  # ljmp 0000:7C00
    assert len(mcode) <= 0x1BE
    mbr[0:len(mcode)] = mcode
    struct.pack_into("<BBBBBBBBII", mbr, 0x1BE, 0x80, 1, 1, 0, 0x01, 3, 17 | ((479 >> 2) & 0xC0), 479 & 0xFF, 17, 32623)
    mbr[510:512] = b"\x55\xAA"

    # 4) VBR at LBA 17 (signals standalone C: boot success via 0x9090 = 0xC0DE)
    vbr = bytearray(512)
    vbr[0:9] = bytes([0xBA, 0x90, 0x90, 0xB8, 0xDE, 0xC0, 0xEF, 0xFA, 0xF4])
    vbr[510:512] = b"\x55\xAA"

    # 5) Create sparse 20 MB HH-725 Type 2 image (612x4x17x512 = 21307392 bytes)
    hd_path = tmp_path / "c_boot.hdv"
    with open(hd_path, "wb") as f:
        f.truncate(612 * 4 * 17 * 512)
        f.seek(0)
        f.write(mbr)
        f.seek(17 * 512)
        f.write(vbr)

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--cart1", str(cart_path),
            "--hd", str(hd_path),
            "--log-sasi",
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "200000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "Type 2: 612x4x17 ~20MB HH-725" in res.stdout, res.stdout
    assert "SASI SD RD drv=C lba=0" in res.stdout, res.stdout
    assert "SASI SD RD drv=C lba=17" in res.stdout, res.stdout
    assert "IO WR [9090] = C0DE" in res.stdout, res.stdout


def build_m2_vdp_test_rom(flip_to_b000: bool, query_syscpu: bool = False) -> bytes:
    """Build a 64 KB BIOS ROM (0xF0000-0xFFFFF) exercising 512 KB RAM, 128 KB VRAM (0xA0000-0xBFFFF),
    and VDP wreg/rreg 5 bank flipping (plus optional 0x8280 Sys MCU NVRAM query for 70 KB boot.rom).
    """
    rom = bytearray(b"\xFF" * 0x10000)
    code = bytearray()

    def out16(port: int, val: int | None = None):
        if val is not None:
            code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xEF]))

    # Upload 16-entry palette (pal[1]=blue, pal[4]=red), border=0, screenpos=(0,0)
    out16(0x8322, 0x0151)
    out16(0x8320, 0x0000)
    out16(0x8322, 0x0154)
    for idx in range(16):
        if idx == 1:
            out16(0x8320, pal_word(0, 0, 5))   # blue (Bank 0xB8000)
        elif idx == 4:
            out16(0x8320, pal_word(6, 0, 0))   # red  (Bank 0xB0000)
        else:
            out16(0x8320, pal_word(0, 0, 0))
    out16(0x8322, 0x0151)
    out16(0x8320, 0x0000)
    out16(0x8322, 0x0150)
    out16(0x8320, 0x0000)

    # Probe 512 KB RAM (0x40000 and 0x7FFFE) -> out 0x9000, 0x9002
    for seg, ofs, pat, port in ((0x4000, 0x0000, 0xA512, 0x9000), (0x7FF0, 0x000E, 0xB512, 0x9002)):
        code.extend(bytes([0xB8]) + struct.pack("<H", seg) + bytes([0x8E, 0xC0]))
        code.extend(bytes([0xBF]) + struct.pack("<H", ofs))
        code.extend(bytes([0xB8]) + struct.pack("<H", pat))
        code.extend(bytes([0x26, 0x89, 0x05, 0x33, 0xC0, 0x26, 0x8B, 0x05]))
        out16(port)

    # Probe 128 KB VRAM separation (0xA000:0 = 0xA128, 0xB000:0 = 0x55AA, 0xB800:0 = 0x0000) -> out 0x9004 / 0x900C
    code.extend(bytes([
        0xB8, 0x00, 0xA0, 0x8E, 0xC0, 0x26, 0xC7, 0x06, 0x00, 0x00, 0x28, 0xA1,
        0xB8, 0x00, 0xB0, 0x8E, 0xC0, 0x26, 0xC7, 0x06, 0x00, 0x00, 0xAA, 0x55,
        0xB8, 0x00, 0xB8, 0x8E, 0xC0, 0x26, 0xC7, 0x06, 0x00, 0x00, 0x00, 0x00,
        0xB8, 0x00, 0xB0, 0x8E, 0xC0, 0x26, 0xA1, 0x00, 0x00,
    ]))
    out16(0x9004)
    code.extend(bytes([0xB8, 0x00, 0xA0, 0x8E, 0xC0, 0x26, 0xA1, 0x00, 0x00]))
    out16(0x900C)

    # Fill 0xB8000 with solid pal[1] (blue) and 0xB0000 with solid pal[4] (red)
    for seg, fill_word in ((0xB800, 0x1111), (0xB000, 0x4444)):
        code.extend(bytes([0xB8]) + struct.pack("<H", seg) + bytes([0x8E, 0xC0]))
        code.extend(bytes([0x31, 0xFF, 0xB9, 0x00, 0x3E]))
        code.extend(bytes([0xB8]) + struct.pack("<H", fill_word) + bytes([0xFC, 0xF3, 0xAB]))

    # Set wreg=5 / rreg=5 (dispctrl = 0x0155) and set bit 11 (0x0800 -> display 0xB8000)
    out16(0x8322, 0x0155)
    out16(0x8320, 0x0800)
    out16(0x8322, 0x0155)
    code.extend(bytes([0xBA, 0x20, 0x83, 0xED]))  # in ax, dx -> 0x0880
    if flip_to_b000:
        # Mindset II double-buffer page flip: xor ax, 0x0800 -> write wreg=5 -> read rreg=5 (0x0080)
        code.extend(bytes([0x35, 0x00, 0x08, 0xEF, 0xED]))
    out16(0x9006)

    if query_syscpu:
        code.extend(bytes([0xB9, 0xFA, 0x00, 0xE2, 0xFE]))  # wait for syscpu cold-init -> 0x100
        w_ibf = len(code)
        code.extend(bytes([0xBA, 0x82, 0x82, 0xEC, 0xA8, 0x02, 0x75, (w_ibf - (len(code) + 8)) & 0xFF]))
        code.extend(bytes([0xB0, 0x9D, 0xEE]))
        w_obf = len(code)
        code.extend(bytes([0xEC, 0xA8, 0x01, 0x74, (w_obf - (len(code) + 5)) & 0xFF]))
        code.extend(bytes([0xBA, 0x80, 0x82, 0xEC, 0x32, 0xE4]))
        out16(0x9008)

    # Emit signature from low half F000:4000 via high-half subroutine F000:9000 -> out 0x900A
    code.extend(bytes([0xE8]) + struct.pack("<H", (0x9000 - (len(code) + 3)) & 0xFFFF))
    out16(0x900A)
    code.append(0xF4)  # hlt

    rom[0:len(code)] = code
    struct.pack_into("<H", rom, 0x4000, 0x210B)
    # High-half helper at F000:9000: mov ax, cs:[0x4000]; ret
    rom[0x9000:0x9005] = bytes([0x2E, 0xA1, 0x00, 0x40, 0xC3])
    # Reset vector at F000:FFF0 matching Mindset II BIOS entry (mov dx,0xFFA0; mov ax,0xE03C; out dx,ax; ljmp F000:0000)
    rom[0xFFF0:0xFFFC] = bytes([0xBA, 0xA0, 0xFF, 0xB8, 0x3C, 0xE0, 0xEF, 0xEA, 0x00, 0x00, 0x00, 0xF0])
    return bytes(rom)


def test_mindset2_64k_bios_512k_ram_128k_vram(tmp_path):
    """Verify Vmindset_top with 64 KB Mindset II BIOS (--rom-lo/hi and 70 KB boot.rom),
    512 KB RAM, 128 KB VRAM (0xA0000-0xBFFFF) + VDP reg 5 bank flipping, and --m1001 override.
    """
    # The ROM fills 2 x 31 KB with REP STOSW: 9 clocks a word, almost 3 frames.
    # 1) Split 32 KB lo/hi EPROMs -> Auto Mindset II profile (512 KB RAM, 128 KB VRAM), Bank 1 (0xB8000 = blue)
    m2_hi_bank = build_m2_vdp_test_rom(flip_to_b000=False)
    lo_path = tmp_path / "m2_lo.bin"
    hi_path = tmp_path / "m2_hi.bin"
    lo_path.write_bytes(m2_hi_bank[0::2])
    hi_path.write_bytes(m2_hi_bank[1::2])
    png_b800 = tmp_path / "m2_b800.png"

    res1 = subprocess.run(
        [
            str(SIM_BIN),
            "--rom-lo", str(lo_path),
            "--rom-hi", str(hi_path),
            "--log-io",
            "--frames", "5",
            "--screenshot", str(png_b800),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "BIOS: 64 KB (Mindset II, 0xF0000-0xFFFFF) | 512 KB RAM, 128 KB VRAM" in res1.stdout, res1.stdout
    assert "halted=1" in res1.stdout, res1.stdout
    for exp in ("IO WR [9000] = A512", "IO WR [9002] = B512", "IO WR [9004] = 55AA", "IO WR [900C] = A128", "IO WR [9006] = 0880", "IO WR [900A] = 210B"):
        assert exp in res1.stdout, res1.stdout
    img1 = Image.open(png_b800)
    assert img1.getpixel((100, 100)) == (0, 0, rgb3_to_8(5))

    # 2) Concatenated 70 KB Mindset II boot.rom (0x10000 BIOS + 0x1800 MCUs) + VDP reg 5 flip to 0xB0000 (red)
    sys_rom = bytearray(2048)
    sys_rom[0:12] = bytes([0xB8, 0x20, 0xB9, 0x20, 0x23, 0x01, 0xA0, 0x18, 0xE9, 0x04, 0x24, 0x00])
    sys_rom[0x100:0x10C] = bytes([0xD6, 0x00, 0x22, 0x53, 0x1F, 0x43, 0x20, 0xA8, 0xF0, 0x02, 0x24, 0x00])
    m2_70k = bytearray(build_m2_vdp_test_rom(flip_to_b000=True, query_syscpu=True))
    m2_70k += sys_rom + bytes(4096)
    assert len(m2_70k) == 0x11800
    boot70k_path = tmp_path / "m2_boot.rom"
    boot70k_path.write_bytes(bytes(m2_70k))
    png_b000 = tmp_path / "m2_b000.png"

    res2 = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(boot70k_path),
            "--log-io",
            "--frames", "5",
            "--screenshot", str(png_b000),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "BIOS: 64 KB (Mindset II, 0xF0000-0xFFFFF) | 512 KB RAM, 128 KB VRAM" in res2.stdout, res2.stdout
    assert "halted=1" in res2.stdout, res2.stdout
    assert "IO WR [9006] = 0080" in res2.stdout, res2.stdout
    assert "IO WR [9008] = 0034" in res2.stdout, res2.stdout
    assert "IO WR [900A] = 210B" in res2.stdout, res2.stdout
    assert "IO WR [900C] = A128" in res2.stdout, res2.stdout
    img2 = Image.open(png_b000)
    assert img2.getpixel((100, 100)) == (rgb3_to_8(6), 0, 0)

    # 3) --m1001 override forces 256 KB RAM + 32 KB VRAM -> 0x40000, 0xA0000, and 0xB0000 read 0xFFFF
    bios64k_path = tmp_path / "m2_64k.bin"
    bios64k_path.write_bytes(m2_hi_bank)
    res3 = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios64k_path),
            "--m1001",
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "2400000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "BIOS: 64 KB (Mindset II, 0xF0000-0xFFFFF) | 256 KB RAM, 32 KB VRAM" in res3.stdout, res3.stdout
    assert "halted=1" in res3.stdout, res3.stdout
    for exp in ("IO WR [9000] = FFFF", "IO WR [9002] = FFFF", "IO WR [9004] = FFFF", "IO WR [900C] = FFFF"):
        assert exp in res3.stdout, res3.stdout


def build_port_8200_test_rom(port_writes: bytes, reg5: int) -> bytes:
    """64 KB BIOS ROM that puts one color at the top of each 32 KB VRAM bank, runs port_writes and sets VDP reg 5."""
    rom = bytearray(b"\xFF" * 0x10000)
    code = bytearray()

    def out16(port: int, val: int):
        code.extend(bytes([0xB8]) + struct.pack("<H", val) + bytes([0xBA]) + struct.pack("<H", port) + bytes([0xEF]))

    out16(0x8322, 0x0151)
    out16(0x8320, 0x0000)
    out16(0x8322, 0x0154)
    for idx in range(16):
        out16(0x8320, pal_word(idx, 0, 7 - idx) if 1 <= idx <= 4 else 0)
    out16(0x8322, 0x0151)
    out16(0x8320, 0x0000)
    out16(0x8322, 0x0150)
    out16(0x8320, 0x0000)
    # Colors 1..4 on the first 20 rows (320x200x16) of 0xA0000, 0xA8000, 0xB0000, 0xB8000
    for i, seg in enumerate((0xA000, 0xA800, 0xB000, 0xB800)):
        code.extend(bytes([0xB8]) + struct.pack("<H", seg) + bytes([0x8E, 0xC0, 0x31, 0xFF, 0xB9]) + struct.pack("<H", 1600))
        code.extend(bytes([0xB8]) + struct.pack("<H", 0x1111 * (i + 1)) + bytes([0xFC, 0xF3, 0xAB]))
    code.extend(port_writes)
    out16(0x8322, 0x0155)
    out16(0x8320, reg5)
    code.extend(bytes([0xBA, 0x00, 0x82, 0xED]) + bytes([0xBA, 0x00, 0x90, 0xEF]))  # in ax,8200h -> out 9000h
    code.append(0xF4)
    rom[0:len(code)] = code
    rom[0xFFF0:0xFFFC] = bytes([0xBA, 0xA0, 0xFF, 0xB8, 0x3C, 0xE0, 0xEF, 0xEA, 0x00, 0x00, 0x00, 0xF0])
    return bytes(rom)


def _out8(port: int, val: int) -> bytes:
    return bytes([0xBA]) + struct.pack("<H", port) + bytes([0xB0, val, 0xEE])


def _out16(port: int, val: int) -> bytes:
    return bytes([0xBA]) + struct.pack("<H", port) + bytes([0xB8]) + struct.pack("<H", val) + bytes([0xEF])


@pytest.mark.parametrize(
    "writes, reg5, vram_kb, bank",
    [
        (b"", 0x0800, 128, 4),                                       # reset value 1: 0xB8000
        (b"", 0x0000, 128, 3),
        (_out8(0x8200, 0), 0x0800, 128, 2),                          # 0xA8000
        (_out8(0x8200, 0), 0x0000, 128, 1),                          # 0xA0000
        (_out8(0x8200, 0xFE), 0x0800, 128, 2),                       # only bit 0 counts
        (_out8(0x8200, 0) + _out8(0x8200, 1), 0x0800, 128, 4),
        (_out8(0x8201, 0), 0x0800, 128, 4),                          # high byte lane: no effect
        (_out8(0x8200, 0) + _out8(0x8201, 1), 0x0800, 128, 2),
        (_out16(0x8200, 0xFF00), 0x0800, 128, 2),                    # word write: low byte decides
        (_out8(0x8202, 0), 0x0800, 128, 4),                          # next word: not decoded
        (_out8(0x8200, 0), 0x0000, 32, 4),                           # 32 KB machine always shows 0xB8000
    ],
)
def test_mindset2_port_8200_display_half(tmp_path, writes, reg5, vram_kb, bank):
    """Port 0x8200 bit 0 and VDP reg 5 bit 11 pick the 32 KB of the 128 KB VRAM that the display reads."""
    bios = tmp_path / "port8200.bin"
    bios.write_bytes(build_port_8200_test_rom(writes, reg5))
    png = tmp_path / "port8200.png"
    res = subprocess.run(
        [str(SIM_BIN), "--bios", str(bios), "--vram-kb", str(vram_kb), "--log-io", "--frames", "4", "--screenshot", str(png)],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "IO WR [9000] = 0000" in res.stdout, res.stdout  # reads give 0
    assert Image.open(png).getpixel((20, 10)) == (rgb3_to_8(bank), 0, rgb3_to_8(7 - bank))


def test_video_record_avi_with_audio(tmp_path):
    """End-to-end verification of --record <out.avi> video + synchronized stereo PCM audio capture."""
    rom_path = tmp_path / "rec_bios.bin"
    snd_path = tmp_path / "rec_snd.bin"
    avi_path = tmp_path / "capture.avi"
    png_path = tmp_path / "capture.png"

    # Reuse the VDP test ROM + tiny i8042 Sound MCU ROM driving a non-silent DC/tone pulse
    rom_path.write_bytes(build_vdp_test_rom())
    snd_rom = bytearray(2048)
    # 0x00: MOV A,#0xC0 (0x23 0xC0); OUTL P1,A (0x39); MOV A,#0x80 (0x23 0x80); OUTL P2,A (0x3A); JMP 0x04 (0x04 0x04)
    snd_rom[0:8] = bytes([0x23, 0xC0, 0x39, 0x23, 0x80, 0x3A, 0x04, 0x06])
    snd_path.write_bytes(snd_rom)

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(rom_path),
            "--snd-rom", str(snd_path),
            "--frames", "3",
            "--record", str(avi_path),
            "--screenshot", str(png_path),
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "Saved video:" in res.stdout, res.stdout
    assert "3 frames @ 59.94 fps" in res.stdout, res.stdout
    assert avi_path.exists()

    data = avi_path.read_bytes()
    assert data[:4] == b"RIFF"
    riff_size = struct.unpack_from("<I", data, 4)[0]
    assert riff_size == len(data) - 8
    assert data[8:12] == b"AVI "

    # Walk top-level RIFF chunks: LIST(hdrl), LIST(movi), idx1
    pos = 12
    avih = None
    vids_strh = vids_strf = auds_strh = auds_strf = None
    movi_pos = None
    video_chunks = []
    audio_chunks = []
    idx_entries = []

    def parse_list(buf, start, end):
        nonlocal avih, vids_strh, vids_strf, auds_strh, auds_strf
        p = start
        cur_stream = None
        while p + 8 <= end:
            cid = buf[p:p + 4]
            csz = struct.unpack_from("<I", buf, p + 4)[0]
            body = p + 8
            if cid == b"LIST":
                ltype = buf[body:body + 4]
                parse_list(buf, body + 4, body + csz)
            elif cid == b"avih":
                avih = struct.unpack_from("<14I", buf, body)
            elif cid == b"strh":
                fcc = buf[body:body + 4]
                cur_stream = fcc
                vals = struct.unpack_from("<4s4sIHHIIIIIIIiIhhhh", buf, body)
                if fcc == b"vids":
                    vids_strh = vals
                elif fcc == b"auds":
                    auds_strh = vals
            elif cid == b"strf":
                if cur_stream == b"vids":
                    vids_strf = struct.unpack_from("<IiiHHIIiiII", buf, body)
                elif cur_stream == b"auds":
                    auds_strf = struct.unpack_from("<HHIIHH", buf, body)
            p = body + csz + (csz & 1)

    while pos + 8 <= len(data):
        cid = data[pos:pos + 4]
        csz = struct.unpack_from("<I", data, pos + 4)[0]
        body = pos + 8
        if cid == b"LIST":
            ltype = data[body:body + 4]
            if ltype == b"hdrl":
                parse_list(data, body + 4, body + csz)
            elif ltype == b"movi":
                movi_pos = body
                mp = body + 4
                mend = body + csz
                while mp + 8 <= mend:
                    mcid = data[mp:mp + 4]
                    mcsz = struct.unpack_from("<I", data, mp + 4)[0]
                    if mcid == b"00dc":
                        video_chunks.append((mp - movi_pos, data[mp + 8:mp + 8 + mcsz]))
                    elif mcid == b"01wb":
                        audio_chunks.append((mp - movi_pos, data[mp + 8:mp + 8 + mcsz]))
                    mp += 8 + mcsz + (mcsz & 1)
        elif cid == b"idx1":
            for off in range(body, body + csz, 16):
                idx_entries.append(struct.unpack_from("<4sIII", data, off))
        pos = body + csz + (csz & 1)

    # Verify AVIMAINHEADER
    assert avih is not None
    assert avih[4] == 3    # dwTotalFrames
    assert avih[6] == 2    # dwStreams
    assert avih[8] == 752  # dwWidth
    assert avih[9] == 480  # dwHeight

    # Verify video stream header + BITMAPINFOHEADER
    assert vids_strh is not None and vids_strh[1] == b"DIB "
    assert vids_strh[6] == 1001 and vids_strh[7] == 60000  # 59.94 fps NTSC
    assert vids_strh[9] == 3
    assert vids_strf is not None
    assert vids_strf[1] == 752 and vids_strf[2] == 480 and vids_strf[4] == 24 and vids_strf[5] == 0

    # Verify audio stream header + WAVEFORMATEX (48 kHz 16-bit stereo PCM)
    assert auds_strh is not None and auds_strh[7] == 48000 and auds_strh[9] >= 2000
    assert auds_strf == (1, 2, 48000, 192000, 4, 16)

    # Verify 3 full BGR24 frames + synchronized audio + idx1 integrity
    assert len(video_chunks) == 3
    assert all(len(c[1]) == 752 * 480 * 3 for c in video_chunks)
    assert len(audio_chunks) >= 3
    assert len(idx_entries) == len(video_chunks) + len(audio_chunks)
    assert idx_entries[0][0] == b"00dc" and idx_entries[0][2] == video_chunks[0][0]

    # Verify last AVI frame pixels (bottom-up BGR24) match the PNG screenshot (top-down RGB24)
    img = Image.open(png_path)
    last_bgr = video_chunks[-1][1]
    for (x, y) in ((80, 100), (240, 100), (420, 100), (620, 100)):
        avi_row = 479 - y
        idx = (avi_row * 752 + x) * 3
        b, g, r = last_bgr[idx], last_bgr[idx + 1], last_bgr[idx + 2]
        assert (r, g, b) == img.getpixel((x, y)), f"Pixel mismatch at ({x},{y})"


def test_cart_128k_multi_eprom_and_cli_options(tmp_path):
    """Verify full 128 KB Cart 1 (flat) and Cart 2 (comma-separated multi-EPROM LO/HI, Video Titler style),
    read-only upper 64 KB protection even with --cart2-nvram, and --mouse-port/--beeper-hz CLI flags."""
    bios_path = tmp_path / "cart128_bios.bin"
    c1_path = tmp_path / "cart1_128k.bin"
    c2_lo0 = tmp_path / "c2_lo0.bin"
    c2_lo1 = tmp_path / "c2_lo1.bin"
    c2_hi0 = tmp_path / "c2_hi0.bin"
    c2_hi1 = tmp_path / "c2_hi1.bin"

    # Cart 1: 128 KB flat ROM with distinct signatures at 0x80000, 0x88000, 0x90000, 0x9FFE0
    c1 = bytearray(0x20000)
    struct.pack_into("<H", c1, 0x00000, 0x4441)  # "AD"
    struct.pack_into("<H", c1, 0x08000, 0x1180)
    struct.pack_into("<H", c1, 0x10000, 0x1190)
    struct.pack_into("<H", c1, 0x1FFE0, 0x119F)
    c1_path.write_bytes(c1)

    # Cart 2: 4 x 32 KB EPROMs (Video Titler layout: --cart2-lo lo0,lo1 --cart2-hi hi0,hi1)
    c2 = bytearray(0x20000)
    struct.pack_into("<H", c2, 0x00000, 0x4441)  # "AD"
    struct.pack_into("<H", c2, 0x08000, 0x22C8)
    struct.pack_into("<H", c2, 0x10000, 0x22D0)
    struct.pack_into("<H", c2, 0x1FFE0, 0x22DF)
    lo_all = bytes(c2[0::2])
    hi_all = bytes(c2[1::2])
    c2_lo0.write_bytes(lo_all[:0x8000])
    c2_lo1.write_bytes(lo_all[0x8000:])
    c2_hi0.write_bytes(hi_all[:0x8000])
    c2_hi1.write_bytes(hi_all[0x8000:])

    # 32 KB BIOS reading all 8 markers + attempting a write to 0xD000:0000 (must remain 0x22D0)
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray()
    for seg, off, port in (
        (0x8000, 0x0000, 0x9000),
        (0x8800, 0x0000, 0x9002),
        (0x9000, 0x0000, 0x9004),
        (0x9FF0, 0x00E0, 0x9006),
        (0xC000, 0x0000, 0x9008),
        (0xC800, 0x0000, 0x900A),
        (0xD000, 0x0000, 0x900C),
        (0xDFF0, 0x00E0, 0x900E),
    ):
        code.extend(bytes([0xB8]) + struct.pack("<H", seg) + bytes([0x8E, 0xC0]))
        code.extend(bytes([0x26, 0xA1]) + struct.pack("<H", off))
        code.extend(bytes([0xBA]) + struct.pack("<H", port) + bytes([0xEF]))

    # Attempt write 0xDEAD to 0xD000:0000 and read back -> out 0x9010
    code.extend(bytes([
        0xB8, 0x00, 0xD0, 0x8E, 0xC0,
        0x26, 0xC7, 0x06, 0x00, 0x00, 0xAD, 0xDE,
        0x26, 0xA1, 0x00, 0x00,
        0xBA, 0x10, 0x90, 0xEF,
        0xF4,
    ]))
    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path.write_bytes(rom)

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--cart1", str(c1_path),
            "--cart2-lo", f"{c2_lo0},{c2_lo1}",
            "--cart2-hi", f"{c2_hi0},{c2_hi1}",
            "--cart2-nvram",
            "--mouse-port", "a",
            "--beeper-hz", "2400",
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "500000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "upper 64 KB ROM overrides 4 KB hybrid NVRAM" in res.stderr, res.stderr
    for exp in (
        "IO WR [9000] = 4441",
        "IO WR [9002] = 1180",
        "IO WR [9004] = 1190",
        "IO WR [9006] = 119F",
        "IO WR [9008] = 4441",
        "IO WR [900A] = 22C8",
        "IO WR [900C] = 22D0",
        "IO WR [900E] = 22DF",
        "IO WR [9010] = 22D0",
    ):
        assert exp in res.stdout, res.stdout


def test_imd_mixed_1024b_flight_sim_layout(tmp_path):
    """End-to-end Vmindset_top test for a mixed-sector .IMD floppy (Flight Simulator layout:
    Track 0 512 B R=1, Track 1 5x 1024 B R=101..105): verifies MINDIMD1 decoding, READ ID,
    and 80186 DMA1 READ DATA of a full 1024-byte (N=3) sector."""
    # Build minimal .IMD image: header + Track 0 (1x 512B R=1) + Track 1 (5x 1024B R=101..105)
    imd = bytearray(b"IMD 1.18: Mindset mixed-sector test\r\n\x1a")
    # Track 0: mode=5 (250kbps MFM), cyl=0, head=0, nsec=1, ssize=2 (512B), smap=[1]
    imd += bytes([5, 0, 0, 1, 2, 1, 2, 0xE5])  # compressed 512B of 0xE5
    # Track 1: mode=5, cyl=1, head=0, nsec=5, ssize=3 (1024B), smap=[101,102,103,104,105]
    imd += bytes([5, 1, 0, 5, 3, 101, 102, 103, 104, 105])
    sec101 = bytearray(1024)
    struct.pack_into("<H", sec101, 0, 0x1024)     # first word of 1024-byte sector
    struct.pack_into("<H", sec101, 1022, 0xF512)  # last word (in second 512-byte half!)
    imd += bytes([1]) + sec101                    # normal data for R=101
    for _ in range(4):
        imd += bytes([2, 0x55])                   # compressed data for R=102..105
    imd_path = tmp_path / "fs_mixed.imd"
    imd_path.write_bytes(imd)

    # Mini BIOS: SEEK cyl 1 -> READ ID (report R,N to 0x9090) -> DMA1 READ DATA 1024B R=101,N=3
    # into 0000:2000 -> report [2000] to 0x9092, [23FE] to 0x9094, ST0/ST1 to 0x9096 -> HLT.
    rom = bytearray(b"\x90" * 0x8000)
    code = bytearray([0xFA, 0x31, 0xC0, 0x8E, 0xD8, 0x8E, 0xD0, 0xBC, 0x00, 0x10])

    def out16(port: int, val: int):
        code.extend(bytes([0xBA]) + struct.pack("<H", port))
        code.extend(bytes([0xB8]) + struct.pack("<H", val))
        code.append(0xEF)

    def fdc_wr(val: int):
        w = len(code)
        code.extend(bytes([0xBA, 0x60, 0x80, 0xEC, 0x24, 0xC0, 0x3C, 0x80]))
        code.extend(bytes([0x75, (w - (len(code) + 2)) & 0xFF]))
        code.extend(bytes([0xBA, 0x62, 0x80, 0xB0, val & 0xFF, 0xEE]))

    def fdc_rd_al():
        w = len(code)
        code.extend(bytes([0xBA, 0x60, 0x80, 0xEC, 0x24, 0xC0, 0x3C, 0xC0]))
        code.extend(bytes([0x75, (w - (len(code) + 2)) & 0xFF]))
        code.extend(bytes([0xBA, 0x62, 0x80, 0xEC]))

    # Motor ON drive 0, SEEK cyl 1, poll SIS until [0x20, 0x01]
    out16(0x8050, 0x0002)
    for b in (0x0F, 0x00, 0x01):
        fdc_wr(b)
    w_seek = len(code)
    fdc_wr(0x08)
    fdc_rd_al()  # ST0
    code.extend(bytes([0x88, 0xC3]))  # mov bl, al
    code.extend(bytes([0x3C, 0x80, 0x74, (w_seek - (len(code) + 4)) & 0xFF]))  # if 0x80 retry
    fdc_rd_al()  # PCN

    # READ ID on Track 1 -> read 7 bytes, save R (byte 5) in BL and N (byte 6) in BH -> out 0x9090
    for b in (0x4A, 0x00):
        fdc_wr(b)
    for i in range(7):
        fdc_rd_al()
        if i == 5:
            code.extend(bytes([0x88, 0xC3]))  # mov bl, al
        elif i == 6:
            code.extend(bytes([0x88, 0xC7]))  # mov bh, al
    code.extend(bytes([0x89, 0xD8, 0xBA, 0x90, 0x90, 0xEF]))  # out 0x9090, {N, R}

    # Arm DMA1 for 1024-byte READ DATA (0x8054 -> 0000:2000), TC=1023
    out16(0x8058, 1023)
    out16(0xFFD0, 0x8054)
    out16(0xFFD2, 0x0000)
    out16(0xFFD4, 0x2000)
    out16(0xFFD6, 0x0000)
    out16(0xFFD8, 1024)
    out16(0xFFDA, 0xA246)  # MEM_DST inc, IO_SRC fixed, SRC_SYNC(01), CHG+ST, BYTE
    for b in (0x66, 0x00, 1, 0, 101, 3, 105, 0x2A, 0xFF):
        fdc_wr(b)
    fdc_rd_al()  # ST0 -> BL
    code.extend(bytes([0x88, 0xC3]))
    fdc_rd_al()  # ST1 -> BH
    code.extend(bytes([0x88, 0xC7]))
    for _ in range(5):
        fdc_rd_al()
    code.extend(bytes([0xA1, 0x00, 0x20, 0xBA, 0x92, 0x90, 0xEF]))  # out 0x9092, [2000]
    code.extend(bytes([0xA1, 0xFE, 0x23, 0xBA, 0x94, 0x90, 0xEF]))  # out 0x9094, [23FE]
    code.extend(bytes([0x89, 0xD8, 0xBA, 0x96, 0x90, 0xEF]))        # out 0x9096, {ST1, ST0}
    code.append(0xF4)

    rom[0:len(code)] = code
    rom[0x7FF0:0x7FF5] = bytes([0xEA, 0x00, 0x00, 0x00, 0xF8])
    bios_path = tmp_path / "fs_mixed_bios.rom"
    bios_path.write_bytes(rom)

    res = subprocess.run(
        [
            str(SIM_BIN),
            "--bios", str(bios_path),
            "--floppy-a", str(imd_path),
            "--log-io",
            "--stop-on-hlt",
            "--cycles", "150000",
        ],
        capture_output=True,
        text=True,
        check=True,
    )
    assert "halted=1" in res.stdout, res.stdout
    assert "mixed sectors (MINDIMD1)" in res.stdout, res.stdout
    assert "IO WR [9090] = 0365" in res.stdout, res.stdout  # N=3, R=101 (0x65)
    assert "IO WR [9092] = 1024" in res.stdout, res.stdout  # byte 0..1 of 1024B sector
    assert "IO WR [9094] = F512" in res.stdout, res.stdout  # byte 1022..1023 (2nd 512B half!)
    assert "IO WR [9096] = 0000" in res.stdout, res.stdout  # ST1=0, ST0=0



