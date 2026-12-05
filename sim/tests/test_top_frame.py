import struct
import subprocess
from pathlib import Path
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

    if "built with SDL2 support" in help_res.stdout:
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
