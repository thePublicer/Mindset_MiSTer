"""CompactFlash module: registers, 8-bit mode, transfers, ranges and resets."""
import random
import struct

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge

DATA, ERR, CNT, SEC, CYLL, CYLH, DEV, CMD, CTL = 0, 1, 2, 3, 4, 5, 6, 7, 14
READY, DRQ, FAIL = 0x50, 0x58, 0x51
ABRT, IDNF = 0x04, 0x10


class Card:
    def __init__(self, dut, sectors=2048, seed=1):
        self.dut = dut
        self.disk = bytearray(random.Random(seed).randbytes(sectors * 512))
        self.transfers = []
        self.slow = 0

    async def start(self, mount=True, readonly=False):
        d = self.dut
        for s in ("cf_en", "module_id_mode", "host_rd", "host_wr", "reg_addr", "host_wdata", "img_mounted",
                  "img_readonly", "img_size", "sd_ack", "sd_buff_addr", "sd_buff_dout", "sd_buff_wr"):
            getattr(d, s).value = 0
        d.cf_en.value = 1
        cocotb.start_soon(Clock(d.clk, 10, "ns").start())
        await self.reset()
        cocotb.start_soon(self.sd())
        if mount:
            await self.mount(len(self.disk), readonly)

    async def reset(self):
        self.dut.reset.value = 1
        await self.clocks(4)
        self.dut.reset.value = 0
        await self.clocks(2)

    async def clocks(self, n):
        for _ in range(n):
            await RisingEdge(self.dut.clk)

    async def mount(self, size, readonly=False):
        self.dut.img_size.value = size
        self.dut.img_readonly.value = int(readonly)
        self.dut.img_mounted.value = 1
        await self.clocks(3)
        self.dut.img_mounted.value = 0
        await self.clocks(2)

    async def sd(self):
        """hps_io: one sector for each request."""
        d = self.dut
        while True:
            await RisingEdge(d.clk)
            rd, wr = int(d.sd_rd.value), int(d.sd_wr.value)
            if not (rd or wr):
                continue
            lba = int(d.sd_lba.value)
            await self.clocks(self.slow)
            self.transfers.append(("W" if wr else "R", lba))
            d.sd_ack.value = 1
            await self.clocks(2)
            for i in range(512):
                d.sd_buff_addr.value = i
                if rd:
                    d.sd_buff_dout.value = self.disk[lba * 512 + i]
                    d.sd_buff_wr.value = 1
                    await self.clocks(1)
                else:
                    await self.clocks(2)
                    self.disk[lba * 512 + i] = int(d.sd_buff_din.value)
            d.sd_buff_wr.value = 0
            d.sd_ack.value = 0
            await self.clocks(3)

    async def read(self, reg):
        self.dut.reg_addr.value = reg
        self.dut.host_rd.value = 1
        await self.clocks(1)
        v = int(self.dut.host_rdata.value)
        self.dut.host_rd.value = 0
        await self.clocks(2)
        return v

    async def write(self, reg, v):
        self.dut.reg_addr.value = reg
        self.dut.host_wdata.value = v
        self.dut.host_wr.value = 1
        await self.clocks(1)
        self.dut.host_wr.value = 0
        await self.clocks(2)

    async def ready(self):
        for _ in range(5000):
            s = await self.read(CMD)
            if not s & 0x80:
                return s
        raise AssertionError("the card stays busy")

    async def cmd(self, op, count=1, lba=0, feat=0, chs=None):
        await self.ready()
        if chs:
            c, h, s = chs
            regs = (s, c & 255, c >> 8, 0xA0 | h)
        else:
            regs = (lba & 255, lba >> 8 & 255, lba >> 16 & 255, 0xE0 | lba >> 24)
        for r, v in zip((ERR, CNT, SEC, CYLL, CYLH, DEV, CMD), (feat, count, *regs, op)):
            await self.write(r, v)
        return await self.ready()

    async def eight_bit(self):
        assert await self.cmd(0xEF, feat=1) == READY

    async def data_in(self, n=512):
        return bytes([await self.read(DATA) for _ in range(n)])


@cocotb.test()
async def id_mode_and_empty_socket(dut):
    c = Card(dut)
    await c.start(mount=False)
    dut.module_id_mode.value = 1
    assert await c.read(0) == 0, "no card, no module"
    await c.mount(len(c.disk))
    await c.write(CNT, 0xFF)
    for r in range(32):
        assert await c.read(r) == 0x9D
    dut.module_id_mode.value = 0
    await c.ready()
    assert await c.read(CNT) == 1, "writes in ID mode are ignored"
    assert await c.read(8) == 0xFF
    dut.cf_en.value = 0
    assert await c.read(CMD) == 0
    dut.cf_en.value = 1
    await c.mount(0)
    assert await c.read(CMD) == 0


@cocotb.test()
async def needs_8_bit_mode(dut):
    c = Card(dut)
    await c.start()
    assert await c.cmd(0x20, lba=3) == DRQ
    want = c.disk[3 * 512:4 * 512]
    assert await c.data_in(256) == want[::2], "16-bit mode: every other byte"
    assert await c.ready() == READY
    await c.eight_bit()
    assert await c.cmd(0x20, lba=3) == DRQ
    assert await c.data_in() == want
    assert await c.ready() == READY


@cocotb.test()
async def identify(dut):
    c = Card(dut, sectors=41616)
    await c.start()
    await c.eight_bit()

    async def words():
        assert await c.cmd(0xEC) == DRQ
        w = struct.unpack("<256H", await c.data_in())
        assert await c.ready() == READY
        return w

    def text(w, a, n):
        return b"".join(struct.pack(">H", x) for x in w[a:a + n]).decode()

    w = await words()
    assert w[0] == 0x848A and (w[1], w[3], w[6]) == (41616 // 1008, 16, 63)
    assert text(w, 27, 20) == "MINDSET CF MODULE".ljust(40)
    assert text(w, 10, 10) == "1984".ljust(20) and text(w, 23, 4) == "1.0".ljust(8)
    assert w[49] == 0x200 and w[60] | w[61] << 16 == 41616 and w[7] << 16 | w[8] == 41616
    assert (w[54], w[55], w[56]) == (41, 16, 63) and w[57] | w[58] << 16 == 41 * 1008
    assert w[47] == 0x8001 and w[59] == 0
    # Another translation shows in words 54-58 only
    await c.ready()
    await c.write(CNT, 17)
    await c.write(DEV, 0xA3)
    await c.write(CMD, 0x91)
    assert await c.ready() == READY
    w = await words()
    assert (w[1], w[3], w[6]) == (41, 16, 63)
    assert (w[54], w[55], w[56]) == (612, 4, 17) and w[57] | w[58] << 16 == 41616
    assert await c.cmd(0x20, chs=(100, 3, 5)) == DRQ
    lba = (100 * 4 + 3) * 17 + 4
    assert await c.data_in() == c.disk[lba * 512:lba * 512 + 512]
    assert await c.cmd(0x20, chs=(611, 3, 17)) == DRQ
    await c.data_in()
    for bad in ((612, 0, 1), (0, 4, 1), (0, 0, 0), (0, 0, 18)):
        assert await c.cmd(0x20, chs=bad) == FAIL
        assert await c.read(ERR) == IDNF


@cocotb.test()
async def largest_geometry(dut):
    c = Card(dut, sectors=8)
    await c.start()
    await c.eight_bit()
    for size, sectors, own, cur in ((1 << 40, 0xFFFFFFF, 16383, 65535), (16383 * 1008 * 512, 16383 * 1008, 16383, 16383),
                                    (2000 * 512 + 511, 2000, 1, 1), (512, 1, 1, 0)):
        await c.mount(size)
        await c.ready()
        await c.eight_bit()
        assert await c.cmd(0xEC) == DRQ
        w = struct.unpack("<256H", await c.data_in())
        assert (w[60] | w[61] << 16, w[1], w[54]) == (sectors, own, cur), size


@cocotb.test()
async def sectors_in_and_out(dut):
    c = Card(dut)
    await c.start()
    await c.eight_bit()
    rnd = random.Random(2)
    shadow = bytearray(c.disk)
    c.slow = 20
    for n, lba in ((1, 0), (3, 17), (5, 2043), (2, 100)):
        new = rnd.randbytes(n * 512)
        assert await c.cmd(0x30, n, lba) == DRQ
        for i, b in enumerate(new):
            await c.write(DATA, b)
            if i % 512 == 511:
                assert await c.ready() == (READY if i == len(new) - 1 else DRQ)
        shadow[lba * 512:lba * 512 + len(new)] = new
        assert c.disk == shadow
        assert await c.cmd(0x20, n, lba) == DRQ
        for i in range(n):
            assert await c.data_in() == new[i * 512:i * 512 + 512]
            assert await c.ready() == (READY if i == n - 1 else DRQ)
    assert c.disk == shadow
    # 256 sectors as a count of 0
    c.slow = 0
    c.transfers.clear()
    assert await c.cmd(0x20, 0, 1000) == DRQ
    for i in range(256):
        await c.ready()
        got = await c.data_in()
        assert got == shadow[(1000 + i) * 512:(1001 + i) * 512]
    assert await c.ready() == READY
    assert c.transfers == [("R", 1000 + i) for i in range(256)]


@cocotb.test()
async def errors(dut):
    c = Card(dut)
    await c.start()
    await c.eight_bit()
    c.transfers.clear()
    for op, n, lba in ((0x20, 2, 2047), (0x30, 1, 2048), (0x40, 1, 2048), (0x70, 1, 2048), (0x20, 0, 1793)):
        assert await c.cmd(op, n, lba) == FAIL, hex(op)
        assert await c.read(ERR) == IDNF
    assert c.transfers == []
    for op, feat, n in ((0xC4, 0, 1), (0xC5, 0, 1), (0xC6, 0, 2), (0xEF, 0x99, 0), (0xEF, 3, 0x20), (0x08, 0, 1), (0xFF, 0, 1)):
        assert await c.cmd(op, n, feat=feat) == FAIL, hex(op)
        assert await c.read(ERR) == ABRT
    for op in (0x10, 0x40, 0x70, 0xE7, 0xC6):
        assert await c.cmd(op) == READY, hex(op)
        assert await c.read(ERR) == 0
    assert await c.cmd(0xC4, 2, 7) == DRQ
    assert await c.data_in() == c.disk[7 * 512:8 * 512]
    await c.ready()
    await c.data_in()
    assert await c.ready() == READY
    assert await c.cmd(0x90) == READY and await c.read(ERR) == 1
    # No slave
    await c.write(DEV, 0xB0)
    assert await c.read(CMD) == 0
    await c.write(DEV, 0xA0)
    assert await c.read(CMD) & READY == READY


@cocotb.test()
async def write_protected(dut):
    c = Card(dut)
    await c.start(readonly=True)
    await c.eight_bit()
    assert await c.cmd(0x30) == FAIL
    assert await c.read(ERR) == ABRT
    assert await c.cmd(0x20) == DRQ


@cocotb.test()
async def resets_and_card_change(dut):
    c = Card(dut)
    await c.start()
    await c.eight_bit()
    # Software reset in the middle of a transfer
    assert await c.cmd(0x20, 4, 9) == DRQ
    await c.data_in(100)
    await c.write(CTL, 4)
    assert await c.read(CTL) == 0x80
    await c.write(CTL, 0)
    assert await c.ready() == READY
    assert (await c.read(ERR), await c.read(CNT), await c.read(SEC)) == (1, 1, 1)
    assert await c.cmd(0x20, lba=5) == DRQ
    assert await c.data_in(256) == c.disk[5 * 512:6 * 512:2], "back in 16-bit mode"
    # Reset line while the SD card still has to answer: that sector must not
    # be taken for the next one
    await c.eight_bit()
    c.slow = 300
    for r, v in ((CNT, 1), (SEC, 30), (CYLL, 0), (CYLH, 0), (DEV, 0xE0), (CMD, 0x20)):
        await c.write(r, v)
    await c.clocks(20)
    await c.reset()
    await c.eight_bit()
    assert await c.cmd(0x20, lba=40) == DRQ
    assert await c.data_in() == c.disk[40 * 512:41 * 512]
    c.slow = 0
    # The card stays in over a reset; another one has its own size
    await c.mount(100 * 512)
    await c.eight_bit()
    assert await c.cmd(0x20, lba=100) == FAIL
    assert await c.cmd(0x20, lba=99) == DRQ
