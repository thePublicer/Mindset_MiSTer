import random
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge


def sw16(v: int) -> int:
    return ((v & 0xFF) << 8) | ((v >> 8) & 0xFF)


def msk(bit: int) -> int:
    return ((1 << bit) - 1) & 0xFFFF


def read_word(mem: bytearray, addr: int) -> int:
    a0 = addr & 0xFFFFF
    a1 = (addr + 1) & 0xFFFFF
    return mem[a0] | (mem[a1] << 8)


def write_word(mem: bytearray, addr: int, val: int):
    a0 = addr & 0xFFFFF
    a1 = (addr + 1) & 0xFFFFF
    mem[a0] = val & 0xFF
    mem[a1] = (val >> 8) & 0xFF


def mame_gcp_oracle(mem: bytearray):
    """Reference Mindset GCP model (based on MAME mindset_state::gcp_w/blit,
    with the 32-bit right-shift truncation bug fixed when preload=1 and dst_sft<15)."""
    packet_seg = sw16(read_word(mem, 0xBFD7A))
    packet_adr = sw16(read_word(mem, 0xBFD78))
    global_mode = sw16(read_word(mem, 0xBFD76))

    if global_mode in (0x0005, 0x0101):
        def pkt(off):
            return sw16(read_word(mem, ((packet_seg << 4) + ((packet_adr + off) & 0xFFFF)) & 0xFFFFF))

        mode = pkt(0)
        src_adr = pkt(2)
        src_sft = pkt(4)
        dst_adr = pkt(6)
        dst_sft = pkt(8)
        width = pkt(10)
        height = pkt(12)
        sy = pkt(14)
        dy = pkt(16)
        rmask = pkt(18)
        src_seg = pkt(20)
        dst_seg = pkt(22)
        wmask = pkt(24)

        if mode & 0x200:
            src = read_word(mem, (src_seg << 4) + src_adr)
            for _ in range(width // 2):
                write_word(mem, (dst_seg << 4) + dst_adr, src)
                dst_adr = (dst_adr + 2) & 0xFFFF
        elif mode & 0x4000:
            nw = (width + 15) >> 4
            for _ in range(height):
                src_cadr = src_adr
                dst_cadr = dst_adr
                for _ in range(nw):
                    write_word(mem, (dst_seg << 4) + dst_cadr, read_word(mem, (src_seg << 4) + src_cadr))
                    src_cadr = (src_cadr + 2) & 0xFFFF
                    dst_cadr = (dst_cadr + 2) & 0xFFFF
                src_adr = (src_adr + sy) & 0xFFFF
                dst_adr = (dst_adr + dy) & 0xFFFF
        else:
            rop = (mode >> 2) & 7
            awmask = (((wmask << 16) | wmask) >> (15 - dst_sft)) & 0xFFFF
            if dst_sft >= width:
                swmask = (msk(dst_sft + 1) & (~msk(dst_sft - width + 1) & 0xFFFF)) & awmask
                mwmask = 0xFFFF & awmask
                ewmask = swmask
            else:
                swmask = msk(dst_sft + 1) & awmask
                mwmask = 0xFFFF & awmask
                ewmask = (~msk((dst_sft - width + 1) & 15) & 0xFFFF) & awmask

            preload = dst_sft > src_sft
            shift_r = (src_sft - dst_sft) & 0xF
            nw = ((width + (15 - dst_sft)) + 15) >> 4

            for _ in range(height):
                src_cadr = src_adr
                dst_cadr = dst_adr
                cmask = swmask
                nw1 = nw
                prev_src = 0
                if preload:
                    prev_src = sw16(read_word(mem, (src_seg << 4) + src_cadr))
                    if mode & 0x100:
                        src_cadr = (src_cadr + 2) & 0xFFFF
                while nw1:
                    cur_src = sw16(read_word(mem, (src_seg << 4) + src_cadr))
                    src = ((((prev_src << 16) | cur_src) >> shift_r) & 0xFFFF) & rmask
                    prev_src = cur_src
                    dst = sw16(read_word(mem, (dst_seg << 4) + dst_cadr))
                    if rop == 0:
                        res = src
                    elif rop == 1:
                        res = src & dst
                    elif rop == 2:
                        res = src | dst
                    elif rop == 3:
                        res = src ^ dst
                    elif rop == 4:
                        res = (~src) & 0xFFFF
                    elif rop == 5:
                        res = (~src) & dst & 0xFFFF
                    elif rop == 6:
                        res = ((~src) | dst) & 0xFFFF
                    else:
                        res = ((~src) ^ dst) & 0xFFFF

                    eff_mask = cmask
                    if mode & 0x40:
                        pw = (mode >> 11) & 3
                        if pw == 0:
                            tmask = src
                        elif pw == 1:
                            tmask = ((src >> 1) | src)
                            tmask = ((tmask & 0x5555) * 0x3) & 0xFFFF
                        elif pw == 2:
                            tmask = ((src >> 2) | src)
                            tmask = ((tmask >> 1) | tmask)
                            tmask = ((tmask & 0x1111) * 0xF) & 0xFFFF
                        else:
                            tmask = ((src >> 4) | src)
                            tmask = ((tmask >> 2) | tmask)
                            tmask = ((tmask >> 1) | tmask)
                            tmask = ((tmask & 0x0101) * 0xFF) & 0xFFFF
                        eff_mask &= tmask

                    res = (dst & (~eff_mask & 0xFFFF)) | (res & eff_mask)
                    write_word(mem, (dst_seg << 4) + dst_cadr, sw16(res))
                    if mode & 0x100:
                        src_cadr = (src_cadr + 2) & 0xFFFF
                    dst_cadr = (dst_cadr + 2) & 0xFFFF
                    nw1 -= 1
                    cmask = ewmask if nw1 == 1 else mwmask

                if mode & 0x100:
                    src_adr = (src_adr + sy) & 0xFFFF
                dst_adr = (dst_adr + dy) & 0xFFFF

    write_word(mem, 0xBFD74, read_word(mem, 0xBFD74) | 0x0300)


def setup_packet(mem: bytearray, global_mode: int, pkt_seg: int, pkt_adr: int, fields: dict):
    write_word(mem, 0xBFD74, 0x0000)
    write_word(mem, 0xBFD76, sw16(global_mode))
    write_word(mem, 0xBFD78, sw16(pkt_adr))
    write_word(mem, 0xBFD7A, sw16(pkt_seg))
    order = [
        "mode", "src_adr", "src_sft", "dst_adr", "dst_sft",
        "width", "height", "sy", "dy", "rmask",
        "src_seg", "dst_seg", "wmask", "kmask",
    ]
    for i, name in enumerate(order):
        addr = ((pkt_seg << 4) + ((pkt_adr + 2 * i) & 0xFFFF)) & 0xFFFFF
        write_word(mem, addr, sw16(fields.get(name, 0) & 0xFFFF))


async def reset_gcp(dut):
    dut.reset.value = 1
    dut.io_access.value = 0
    dut.io_wr_en.value = 0
    dut.irq_clr.value = 0
    dut.mem_rdata.value = 0
    dut.mem_ack.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.reset.value = 0
    await RisingEdge(dut.clk)


async def run_gcp_blit(dut, mem: bytearray):
    """Trigger GCP via 0x8300 write and serve its memory accesses until synchronous io_ack."""
    dut.io_access.value = 1
    dut.io_wr_en.value = 1

    busy_mem = False
    for _ in range(20000):
        await RisingEdge(dut.clk)
        if busy_mem:
            dut.mem_ack.value = 0
            busy_mem = False
        elif int(dut.mem_req.value):
            addr = (int(dut.mem_addr.value) << 1) & 0xFFFFF
            wr = int(dut.mem_wr_en.value)
            bsel = int(dut.mem_bytesel.value)
            wdata = int(dut.mem_wdata.value)
            if wr:
                if bsel & 1:
                    mem[addr] = wdata & 0xFF
                if bsel & 2:
                    mem[(addr + 1) & 0xFFFFF] = (wdata >> 8) & 0xFF
            else:
                dut.mem_rdata.value = mem[addr] | (mem[(addr + 1) & 0xFFFFF] << 8)
            dut.mem_ack.value = 1
            busy_mem = True

        await ReadOnly()
        if int(dut.io_ack.value) == 1:
            assert int(dut.busy.value) == 0
            await RisingEdge(dut.clk)
            dut.io_access.value = 0
            dut.io_wr_en.value = 0
            await RisingEdge(dut.clk)
            return
    raise AssertionError("GCP blit did not complete within cycle budget")


@cocotb.test()
async def test_gcp_pattern_fill_fast_copy_and_noop(dut):
    """Verify pattern fill, multi-row fast copy, and unsupported global_mode completion flag."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_gcp(dut)

    # 1) Unsupported global_mode (0x0099): no-op, must still set 0xBFD74 |= 0x0700
    mem = bytearray(0xC0000)
    write_word(mem, 0xBFD74, 0x0005)
    write_word(mem, 0xBFD76, sw16(0x0099))
    ref = bytearray(mem)
    mame_gcp_oracle(ref)
    await run_gcp_blit(dut, mem)
    assert mem == ref
    assert read_word(mem, 0xBFD74) == 0x0305

    # 2) Pattern fill (mode[9]=1): fill 12 bytes (6 words) at 0xB8100 with raw word at 0x00200
    mem = bytearray(0xC0000)
    write_word(mem, 0x00200, 0xBEEF)
    setup_packet(mem, 0x0005, 0x0010, 0x0000, {
        "mode": 0x0200,
        "src_seg": 0x0000, "src_adr": 0x0200,
        "dst_seg": 0xB800, "dst_adr": 0x0100,
        "width": 12,
    })
    ref = bytearray(mem)
    mame_gcp_oracle(ref)
    await run_gcp_blit(dut, mem)
    assert mem == ref

    # 3) Fast word copy (mode[14]=1): 3 rows x 35 bits (3 words/row) with strides sy=10, dy=16
    mem = bytearray(0xC0000)
    for i in range(64):
        mem[0x01000 + i] = (i * 13 + 7) & 0xFF
    setup_packet(mem, 0x0101, 0x0010, 0x0020, {
        "mode": 0x4000,
        "src_seg": 0x0100, "src_adr": 0x0000,
        "dst_seg": 0xB800, "dst_adr": 0x0200,
        "width": 35, "height": 3, "sy": 10, "dy": 16,
    })
    ref = bytearray(mem)
    mame_gcp_oracle(ref)
    await run_gcp_blit(dut, mem)
    assert mem == ref


@cocotb.test()
async def test_gcp_all_rops_transparency_and_unaligned(dut):
    """Verify all 8 ROPs, 1/2/4/8 bpp transparency, preload 0/1, narrow/wide, and odd addresses."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_gcp(dut)

    rng = random.Random(1984)
    base_mem = bytearray(0xC0000)
    for i in range(0x1000):
        base_mem[0x01000 + i] = rng.randrange(256)
        base_mem[0xB8000 + i] = rng.randrange(256)

    cases = []
    # All 8 ROPs with both preload=0 (dst_sft<=src_sft) and preload=1 (dst_sft>src_sft)
    for rop in range(8):
        cases.append({
            "mode": 0x0100 | (rop << 2),
            "src_seg": 0x0100, "src_adr": 0x0010, "src_sft": 11 if (rop & 1) else 5,
            "dst_seg": 0xB800, "dst_adr": 0x0020, "dst_sft": 7 if (rop & 1) else 13,
            "width": 27, "height": 3, "sy": 8, "dy": 12,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        })

    # All 4 transparency pixel depths (1, 2, 4, 8 bpp) + non-trivial rmask & wmask
    for pw in range(4):
        cases.append({
            "mode": 0x0140 | (pw << 11) | (0 << 2),
            "src_seg": 0x0100, "src_adr": 0x0040, "src_sft": 12,
            "dst_seg": 0xB800, "dst_adr": 0x0080, "dst_sft": 9,
            "width": 36, "height": 4, "sy": 10, "dy": 14,
            "rmask": 0xF0FF, "wmask": 0xFF0F,
        })

    # Narrow single-word blit (dst_sft >= width), fixed source (mode[8]=0), and odd unaligned address
    cases.append({
        "mode": 0x0000 | (3 << 2),  # XOR, fixed source
        "src_seg": 0x0100, "src_adr": 0x0003, "src_sft": 15,
        "dst_seg": 0xB800, "dst_adr": 0x0005, "dst_sft": 12,
        "width": 6, "height": 3, "sy": 0, "dy": 8,
        "rmask": 0xFFFF, "wmask": 0xFFFF,
    })

    for idx, fields in enumerate(cases):
        mem = bytearray(base_mem)
        setup_packet(mem, 0x0005, 0x0020, 0x0000, fields)
        ref = bytearray(mem)
        mame_gcp_oracle(ref)
        await run_gcp_blit(dut, mem)
        assert mem == ref, f"Mismatch on deterministic case {idx}: {fields}"


@cocotb.test()
async def test_gcp_randomized_vs_mame_oracle(dut):
    """Differential fuzz test: 25 randomized blits matched byte-for-byte against MAME oracle."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_gcp(dut)

    rng = random.Random(0x1984086)
    base_mem = bytearray(0xC0000)
    for i in range(0x1000):
        base_mem[0x01000 + i] = rng.randrange(256)
        base_mem[0xB8000 + i] = rng.randrange(256)

    for trial in range(25):
        mem = bytearray(base_mem)
        pw = rng.randrange(4)
        inc_src = rng.choice([0, 0x100])
        trans = rng.choice([0, 0x40])
        rop = rng.randrange(8)
        fields = {
            "mode": (pw << 11) | inc_src | trans | (rop << 2),
            "src_seg": 0x0100,
            "src_adr": rng.randrange(0, 0x80) * 2,
            "src_sft": rng.randrange(16),
            "dst_seg": 0xB800,
            "dst_adr": rng.randrange(0, 0x80) * 2,
            "dst_sft": rng.randrange(16),
            "width": rng.randrange(1, 64),
            "height": rng.randrange(1, 6),
            "sy": rng.randrange(2, 16) * 2,
            "dy": rng.randrange(2, 16) * 2,
            "rmask": rng.choice([0xFFFF, 0x0FFF, 0xFFF0, 0x5555, rng.randrange(1, 0x10000)]),
            "wmask": rng.choice([0xFFFF, 0xF0F0, 0x0F0F, 0xAAAA, rng.randrange(1, 0x10000)]),
        }
        setup_packet(mem, rng.choice([0x0005, 0x0101]), 0x0030, 0x0000, fields)
        ref = bytearray(mem)
        mame_gcp_oracle(ref)
        await run_gcp_blit(dut, mem)
        assert mem == ref, f"Mismatch on fuzz trial {trial}: {fields}"


def bitstream_copy_oracle(mem: bytearray, fields: dict):
    """Independent bit-by-bit ground-truth copy oracle for ROP=0, mode[8]=1,
    rmask=0xFFFF, wmask=0xFFFF, transparency=0 (no 16/32-bit word shifter math)."""
    src_seg = fields["src_seg"]
    src_adr = fields["src_adr"]
    src_sft = fields["src_sft"]
    dst_seg = fields["dst_seg"]
    dst_adr = fields["dst_adr"]
    dst_sft = fields["dst_sft"]
    width = fields["width"]
    height = fields["height"]
    sy = fields["sy"]
    dy = fields["dy"]

    for r in range(height):
        s_off = (src_adr + r * sy) & 0xFFFF
        d_off = (dst_adr + r * dy) & 0xFFFF
        s_start = 15 - src_sft
        d_start = 15 - dst_sft
        # Snapshot row bits before writing (in case of overlap)
        row_bits = []
        for i in range(width):
            sb = s_start + i
            s_addr = ((src_seg << 4) + ((s_off + (sb >> 3)) & 0xFFFF)) & 0xFFFFF
            row_bits.append((mem[s_addr] >> (7 - (sb & 7))) & 1)
        for i, bit in enumerate(row_bits):
            db = d_start + i
            d_addr = ((dst_seg << 4) + ((d_off + (db >> 3)) & 0xFFFF)) & 0xFFFFF
            mask = 1 << (7 - (db & 7))
            if bit:
                mem[d_addr] |= mask
            else:
                mem[d_addr] &= ~mask & 0xFF
    write_word(mem, 0xBFD74, read_word(mem, 0xBFD74) | 0x0300)


@cocotb.test()
async def test_gcp_preload_unaligned_vyper_sprites(dut):
    """Regression for Vyper cockpit sprites (Ship src_sft=7/dst_sft=9, Tank src_sft=1/dst_sft=3)
    and all preload=1 (dst_sft > src_sft, dst_sft < 15) unaligned blits against an independent
    bit-by-bit ground-truth oracle."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_gcp(dut)

    rng = random.Random(0x56595052)  # "VYPR"
    base_mem = bytearray(0xC0000)
    for i in range(0x2000):
        # Non-zero dense sprite data so any zeroed high bits immediately fail
        base_mem[0x0A280 + i] = rng.randrange(1, 256)
    for i in range(0x4000):
        base_mem[0xB8000 + i] = rng.randrange(256)

    vyper_cases = [
        # Exact Vyper Ship blit (vyper_okay.log: src=0a28:04c2.7 dst=bbe8:3214.9 sz=0030x0006)
        {
            "mode": 0x0900,
            "src_seg": 0x0A28, "src_adr": 0x04C2, "src_sft": 7,
            "dst_seg": 0xB800, "dst_adr": 0x3214, "dst_sft": 9,
            "width": 0x0030, "height": 6, "sy": 0x000A, "dy": 0x0050,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        },
        # Exact Vyper Tank blit (vyper_okay.log: src=0a28:0562.1 dst=bbe8:3714.3 sz=0020x0006)
        {
            "mode": 0x0900,
            "src_seg": 0x0A28, "src_adr": 0x0562, "src_sft": 1,
            "dst_seg": 0xB800, "dst_adr": 0x3714, "dst_sft": 3,
            "width": 0x0020, "height": 6, "sy": 0x000A, "dy": 0x0050,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        },
        # Preload edge cases across (src_sft, dst_sft, width)
        {
            "mode": 0x0900,
            "src_seg": 0x0A28, "src_adr": 0x0100, "src_sft": 0,
            "dst_seg": 0xB800, "dst_adr": 0x0100, "dst_sft": 1,
            "width": 49, "height": 3, "sy": 10, "dy": 16,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        },
        {
            "mode": 0x0900,
            "src_seg": 0x0A28, "src_adr": 0x0100, "src_sft": 0,
            "dst_seg": 0xB800, "dst_adr": 0x0100, "dst_sft": 14,
            "width": 37, "height": 3, "sy": 10, "dy": 16,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        },
        {
            "mode": 0x0900,
            "src_seg": 0x0A28, "src_adr": 0x0100, "src_sft": 13,
            "dst_seg": 0xB800, "dst_adr": 0x0100, "dst_sft": 14,
            "width": 5, "height": 2, "sy": 10, "dy": 16,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        },
        {
            "mode": 0x0900,
            "src_seg": 0x0A28, "src_adr": 0x0100, "src_sft": 3,
            "dst_seg": 0xB800, "dst_adr": 0x0100, "dst_sft": 11,
            "width": 6, "height": 2, "sy": 10, "dy": 16,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        },
        # Non-preload cases verified against independent bit-by-bit oracle too
        {
            "mode": 0x0900,
            "src_seg": 0x0A28, "src_adr": 0x0100, "src_sft": 14,
            "dst_seg": 0xB800, "dst_adr": 0x0100, "dst_sft": 2,
            "width": 45, "height": 3, "sy": 10, "dy": 16,
            "rmask": 0xFFFF, "wmask": 0xFFFF,
        },
    ]

    for idx, fields in enumerate(vyper_cases):
        mem = bytearray(base_mem)
        setup_packet(mem, 0x0005, 0x0040, 0x0000, fields)
        ref = bytearray(mem)
        bitstream_copy_oracle(ref, fields)
        await run_gcp_blit(dut, mem)
        assert mem == ref, f"Bit-by-bit mismatch on Vyper/preload case {idx}: {fields}"


@cocotb.test()
async def test_gcp_collision_and_interrupt(dut):
    """Verify hardware collision detection (1/2/4 bpp, transparency, wmask, kmask, all-except)
    and GCP interrupt (global_mode[1], collision IRQ, irq_clr)."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_gcp(dut)

    async def clear_irq():
        dut.irq_clr.value = 1
        await RisingEdge(dut.clk)
        dut.irq_clr.value = 0
        await RisingEdge(dut.clk)
        assert int(dut.gcp_irq.value) == 0

    def run_case_mem(src_word: int, dst_word: int, gmode: int, mode: int, kmask: int, wmask: int = 0xFFFF):
        mem = bytearray(0xC0000)
        write_word(mem, 0x01000, sw16(src_word))
        write_word(mem, 0xB8000, sw16(dst_word))
        setup_packet(mem, gmode, 0x0050, 0x0000, {
            "mode": mode,
            "src_seg": 0x0100, "src_adr": 0x0000, "src_sft": 15,
            "dst_seg": 0xB800, "dst_adr": 0x0000, "dst_sft": 15,
            "width": 16, "height": 1, "sy": 2, "dy": 2,
            "rmask": 0xFFFF, "wmask": wmask, "kmask": kmask,
        })
        return mem

    # 1) 4 bpp hit vs miss (mode[12:11]=2 -> 0x1000, detect mode[7]=0x0080)
    #    kmask=0x0F05 -> mask=0xF, val=0x5; compared against OLD destination before write!
    m = run_case_mem(0xAAAA, 0x0050, 0x0005, 0x1080, 0x0F05)
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0700
    assert int(dut.gcp_irq.value) == 1
    await clear_irq()

    m = run_case_mem(0x5555, 0x0030, 0x0005, 0x1080, 0x0F05)  # src has 5, dst has 3 -> MUST miss!
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0300
    assert int(dut.gcp_irq.value) == 0

    # 2) Transparent pixel (mode[6]=0x0040) skips collision on matching dst pixel
    m = run_case_mem(0xA000, 0x0500, 0x0005, 0x10C0, 0x0F05)  # nibble 1 src=0 (transp), dst=5
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0300
    assert int(dut.gcp_irq.value) == 0

    # 3) wmask skips collision on masked-out pixel
    m = run_case_mem(0xAAAA, 0x0500, 0x0005, 0x1080, 0x0F05, wmask=0xF0FF)
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0300
    assert int(dut.gcp_irq.value) == 0

    # 4) kmask don't-care mask (mask=0x03, val=0x01 matches 0x5 and 0x9, misses 0x2)
    m = run_case_mem(0x1111, 0x0090, 0x0005, 0x1080, 0x0301)
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0700
    await clear_irq()
    m = run_case_mem(0x1111, 0x2222, 0x0005, 0x1080, 0x0301)
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0300

    # 5) mode[10] (0x0400) all-except mode inverts per-pixel match
    m = run_case_mem(0xFFFF, 0x5555, 0x0005, 0x1480, 0x0F05)  # all dst match 5 -> all-except MISS
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0300
    m = run_case_mem(0xFFFF, 0x5545, 0x0005, 0x1480, 0x0F05)  # one nibble != 5 -> all-except HIT
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0700
    await clear_irq()

    # 6) 2 bpp (0x0880) and 1 bpp (0x0080) hit/miss checks
    m = run_case_mem(0xFFFF, 0x0002, 0x0005, 0x0880, 0x0302)  # 2 bpp hit
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0700
    await clear_irq()
    m = run_case_mem(0xFFFF, 0x0000, 0x0005, 0x0880, 0x0302)  # 2 bpp miss
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0300

    m = run_case_mem(0x0001, 0x0001, 0x0005, 0x00C0, 0x0101)  # 1 bpp transp hit
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0700
    await clear_irq()
    m = run_case_mem(0x0001, 0xFFFE, 0x0005, 0x00C0, 0x0101)  # 1 bpp transp miss
    await run_gcp_blit(dut, m)
    assert read_word(m, 0xBFD74) == 0x0300

    # 7) global_mode bit 1 (0x0007 and 0x0103) raises gcp_irq even without collision
    for gm in (0x0007, 0x0103):
        m = run_case_mem(0x1234, 0x0000, gm, 0x1000, 0x0000)
        await run_gcp_blit(dut, m)
        assert read_word(m, 0xBFD74) == 0x0300
        assert int(dut.gcp_irq.value) == 1, f"Expected gcp_irq=1 for gmode=0x{gm:04X}"
        await clear_irq()


@cocotb.test()
async def test_gcp_right_to_left_overlap(dut):
    """mode[5]: a copy to the right onto itself keeps its source. Packets as the BIOS builds
    them: addresses of the right-hand words, shifts of the left edge. Checked dot by dot."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    await reset_gcp(dut)

    rng = random.Random(0x20)
    base = bytes(rng.randrange(256) for _ in range(48))
    cases = [(sx, sx + shift, width)
             for sx in (0, 5, 15) for shift in (1, 7, 16, 21) for width in (1, 15, 16, 17, 38, 60)]
    for sx, dx, width in cases:
        for fast in ((False, True) if sx % 16 == dx % 16 == width % 16 == 0 else (False,)):
            mem = bytearray(0xC0000)
            mem[0xB8000:0xB8030] = base

            def adr(x):
                return (x + width - 1) // 16 * 2

            setup_packet(mem, 0x0005, 0x0020, 0x0000, {
                "mode": 0x4120 if fast else 0x0120,
                "src_seg": 0xB800, "src_adr": adr(sx), "src_sft": 15 - sx % 16,
                "dst_seg": 0xB800, "dst_adr": adr(dx), "dst_sft": 15 - dx % 16,
                "width": width, "height": 3, "sy": 16, "dy": 16,
                "rmask": 0xFFFF, "wmask": 0xFFFF,
            })
            want = bytearray(base)
            for y in range(3):
                for i in range(width):
                    s, d = sx + i, dx + i
                    bit = base[16 * y + s // 8] >> (7 - s % 8) & 1
                    at = 16 * y + d // 8
                    want[at] = want[at] & ~(0x80 >> d % 8) | bit << (7 - d % 8)
            await run_gcp_blit(dut, mem)
            assert mem[0xB8000:0xB8030] == want, f"{sx} -> {dx}, {width} dots, fast={fast}"
