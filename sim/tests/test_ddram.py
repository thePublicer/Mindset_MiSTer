import random
from collections import deque
import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge


class AvalonDdr3Slave:
    """Behavioral 64-bit Avalon-MM DDR3 slave with stalls, latency, and protocol assertions."""

    def __init__(self, dut, seed: int = 0x1984_210):
        self.dut = dut
        self.rng = random.Random(seed)
        self.mem: dict[int, int] = {}
        self.pending_reads: deque[tuple[int, int]] = deque()  # (cycles_left, data64)
        self.busy_mode = "random"  # "random", "zero", or "held"
        self.force_busy_during_ready = False
        self.rd_count = 0
        self.wr_count = 0

    def read_qword(self, qword_addr: int) -> int:
        return self.mem.get(qword_addr, 0)

    def write_qword_bytes(self, qword_addr: int, data64: int, be: int):
        old = self.read_qword(qword_addr)
        new_val = 0
        for b in range(8):
            shift = b * 8
            if (be >> b) & 1:
                new_val |= data64 & (0xFF << shift)
            else:
                new_val |= old & (0xFF << shift)
        self.mem[qword_addr] = new_val

    async def run(self):
        prev_req = None  # ("R"|"W", addr, din, be) if waitrequest was 1
        while True:
            await ReadOnly()
            rd = int(self.dut.DDRAM_RD.value)
            we = int(self.dut.DDRAM_WE.value)
            addr = int(self.dut.DDRAM_ADDR.value)
            din = int(self.dut.DDRAM_DIN.value)
            be = int(self.dut.DDRAM_BE.value)
            burst = int(self.dut.DDRAM_BURSTCNT.value)
            busy = int(self.dut.DDRAM_BUSY.value)

            # Avalon-MM invariants
            assert not (rd and we), "Simultaneous DDRAM_RD and DDRAM_WE"
            if rd or we:
                assert burst == 1, f"Expected DDRAM_BURSTCNT=1, got {burst}"
                assert (addr >> 16) == 0x0600, f"Unexpected DDRAM_ADDR high bits: 0x{addr:08X}"

            # Master must keep control/addr/data stable while busy == 1
            if prev_req is not None:
                kind, paddr, pdin, pbe = prev_req
                if kind == "R":
                    assert rd == 1 and addr == paddr and be == pbe, "DDRAM_RD dropped/changed while DDRAM_BUSY=1"
                else:
                    assert we == 1 and addr == paddr and din == pdin and be == pbe, "DDRAM_WE dropped/changed while DDRAM_BUSY=1"

            accepted = False
            if busy == 0:
                prev_req = None
                if rd or we:
                    qidx = addr & 0xFFFF
                    if we:
                        self.write_qword_bytes(qidx, din, be)
                        self.wr_count += 1
                    else:
                        lat = self.rng.randint(1, 16)
                        self.pending_reads.append([lat, self.read_qword(qidx)])
                        self.rd_count += 1
                    accepted = True
            else:
                if rd:
                    prev_req = ("R", addr, 0, be)
                elif we:
                    prev_req = ("W", addr, din, be)

            await RisingEdge(self.dut.clk)

            # Drive next-cycle slave outputs (DDRAM_BUSY and DDRAM_DOUT/DDRAM_DOUT_READY)
            if self.busy_mode == "zero":
                next_busy = 0
            elif self.busy_mode == "held":
                next_busy = 1
            else:
                next_busy = 1 if self.rng.random() < 0.45 else 0

            dout = 0
            dout_ready = 0
            if self.pending_reads:
                self.pending_reads[0][0] -= 1
                if self.pending_reads[0][0] <= 0:
                    _, dout = self.pending_reads.popleft()
                    dout_ready = 1
                    if self.force_busy_during_ready:
                        next_busy = 1

            self.dut.DDRAM_BUSY.value = next_busy
            self.dut.DDRAM_DOUT.value = dout
            self.dut.DDRAM_DOUT_READY.value = dout_ready


async def reset_dut(dut):
    dut.reset.value = 1
    dut.cpu_reset.value = 0
    dut.req.value = 0
    dut.addr.value = 0
    dut.wr.value = 0
    dut.be.value = 0
    dut.wdata.value = 0
    dut.DDRAM_BUSY.value = 0
    dut.DDRAM_DOUT.value = 0
    dut.DDRAM_DOUT_READY.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.reset.value = 0
    await RisingEdge(dut.clk)


async def issue_op(dut, word_addr: int, wr: bool, be: int = 0b11, wdata: int = 0) -> tuple[int, int]:
    """Issue a 1-cycle req pulse (matching mindset_top) and return (rdata, cycles_to_ack)."""
    dut.req.value = 1
    dut.addr.value = word_addr & 0x3FFFF
    dut.wr.value = 1 if wr else 0
    dut.be.value = be & 0x3
    dut.wdata.value = wdata & 0xFFFF
    await RisingEdge(dut.clk)
    dut.req.value = 0

    for cyc in range(1, 200):
        await ReadOnly()
        if int(dut.ack.value):
            val = int(dut.rdata.value)
            await RisingEdge(dut.clk)
            return val, cyc
        await RisingEdge(dut.clk)
    raise AssertionError(f"Timed out waiting for ack on word_addr=0x{word_addr:05X} wr={wr}")


@cocotb.test()
async def test_ddram_mapping_lanes_cache_and_stalls(dut):
    """Verify 512 KB 0x3000_0000 mapping, byte-lane writes, 1-line read cache, and random stalls."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    slave = AvalonDdr3Slave(dut, seed=101)
    await reset_dut(dut)
    cocotb.start_soon(slave.run())

    # Explicitly verify DDRAM_DOUT_READY while DDRAM_BUSY=1 works!
    slave.force_busy_during_ready = True

    # Test edge qwords across full 512 KB range: 0x00000, 0x3FFFF, 0x7FFFF
    # Word addresses: 0x00000 (byte 0), 0x1FFFF (byte 0x3FFFE), 0x3FFFF (byte 0x7FFFE)
    model = {}
    for waddr_base in (0x00000, 0x1FFF8, 0x3FFF8):
        for lane in range(4):
            wa = waddr_base + lane
            val = ((wa * 0x1357) ^ 0xA55A) & 0xFFFF
            _, _ = await issue_op(dut, wa, wr=True, be=0b11, wdata=val)
            model[wa] = val

        # Read lane 0 -> miss (DDRAM_RD once), then lanes 1..3 -> 1-cycle cache hits!
        rd_before = slave.rd_count
        val0, cyc0 = await issue_op(dut, waddr_base + 0, wr=False)
        assert val0 == model[waddr_base + 0]
        assert cyc0 > 1
        assert slave.rd_count == rd_before + 1

        for lane in range(1, 4):
            val_l, cyc_l = await issue_op(dut, waddr_base + lane, wr=False)
            assert val_l == model[waddr_base + lane]
            assert cyc_l == 1, f"Expected 1-cycle cache hit on lane {lane}, got {cyc_l} cycles"
            assert slave.rd_count == rd_before + 1

    # Verify byte-lane partial writes (be=01, be=10) + write-through cache coherency across all 4 lanes
    qbase = 0x12340
    for lane in range(4):
        wa = qbase + lane
        await issue_op(dut, wa, wr=True, be=0b11, wdata=0xAA55)
        model[wa] = 0xAA55

    # Warm cache on qbase
    val0, _ = await issue_op(dut, qbase, wr=False)
    assert val0 == 0xAA55

    # Update low byte on lane 1, high byte on lane 2 -> cache must stay coherent
    await issue_op(dut, qbase + 1, wr=True, be=0b01, wdata=0xFF33)
    model[qbase + 1] = (model[qbase + 1] & 0xFF00) | 0x0033
    await issue_op(dut, qbase + 2, wr=True, be=0b10, wdata=0xCCFF)
    model[qbase + 2] = (model[qbase + 2] & 0x00FF) | 0xCC00

    rd_before = slave.rd_count
    for lane in range(4):
        got, cyc = await issue_op(dut, qbase + lane, wr=False)
        assert got == model[qbase + lane], f"Lane {lane}: got 0x{got:04X}, expected 0x{model[qbase + lane]:04X}"
        assert cyc == 1, f"Expected coherent 1-cycle hit on lane {lane}, got {cyc}"
    assert slave.rd_count == rd_before

    # Verify same data after evicting the cache line (read a different tag, then read back)
    await issue_op(dut, 0x00100, wr=False)
    for lane in range(4):
        got, _ = await issue_op(dut, qbase + lane, wr=False)
        assert got == model[qbase + lane]


@cocotb.test()
async def test_ddram_cpu_reset_drain_and_pending_req(dut):
    """Verify mid-flight cpu_reset drains DDR3 cleanly without orphan ack and captures post-reset req."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    slave = AvalonDdr3Slave(dut, seed=202)
    await reset_dut(dut)
    cocotb.start_soon(slave.run())

    # Preload target words in slave
    slave.mem[0x0010] = 0x1111_2222_3333_4444  # word 0x40..0x43
    slave.mem[0x0020] = 0xCAFE_BABE_DEAD_BEEF  # word 0x80..0x83

    # Case 1: cpu_reset while in ST_RD_ISSUE (DDRAM_BUSY held 1 for several cycles)
    slave.busy_mode = "held"
    dut.req.value = 1
    dut.addr.value = 0x0041
    dut.wr.value = 0
    dut.be.value = 0b11
    await RisingEdge(dut.clk)
    dut.req.value = 0
    await RisingEdge(dut.clk)

    # Assert cpu_reset while DDRAM_RD is asserted and DDRAM_BUSY == 1
    dut.cpu_reset.value = 1
    for _ in range(3):
        await ReadOnly()
        assert int(dut.ack.value) == 0
        await RisingEdge(dut.clk)
    dut.cpu_reset.value = 0

    # Immediately issue a NEW req while old RD is STILL held busy / draining!
    dut.req.value = 1
    dut.addr.value = 0x0082
    dut.wr.value = 0
    dut.be.value = 0b11
    await RisingEdge(dut.clk)
    dut.req.value = 0

    # Release busy so old op finishes (must NOT ack) and pending op runs
    slave.busy_mode = "zero"
    acks = []
    for _ in range(60):
        await ReadOnly()
        if int(dut.ack.value):
            acks.append(int(dut.rdata.value))
            if len(acks) == 1:
                await RisingEdge(dut.clk)
                break
        await RisingEdge(dut.clk)

    assert acks == [0xBABE], f"Expected single ack with 0xBABE, got {[hex(x) for x in acks]}"

    # Wait to ensure no extra delayed ack ever fires
    for _ in range(25):
        await ReadOnly()
        assert int(dut.ack.value) == 0, "Unexpected orphan ack after cpu_reset drain!"
        await RisingEdge(dut.clk)

    # Case 2: cpu_reset while in ST_WR_ISSUE (DDRAM_BUSY held 1) + immediate read after
    slave.busy_mode = "held"
    dut.req.value = 1
    dut.addr.value = 0x0080
    dut.wr.value = 1
    dut.be.value = 0b11
    dut.wdata.value = 0x5678
    await RisingEdge(dut.clk)
    dut.req.value = 0
    await RisingEdge(dut.clk)

    dut.cpu_reset.value = 1
    await RisingEdge(dut.clk)
    dut.cpu_reset.value = 0

    # New read while write is still draining (must also invalidate cache on cpu_reset!)
    dut.req.value = 1
    dut.addr.value = 0x0080
    dut.wr.value = 0
    dut.be.value = 0b11
    await RisingEdge(dut.clk)
    dut.req.value = 0

    slave.busy_mode = "zero"
    got_vals = []
    for _ in range(60):
        await ReadOnly()
        if int(dut.ack.value):
            got_vals.append(int(dut.rdata.value))
            break
        await RisingEdge(dut.clk)
    assert got_vals == [0x5678], f"Expected 0x5678, got {[hex(x) for x in got_vals]}"


@cocotb.test()
async def test_ddram_randomized_stress(dut):
    """Randomized 200-op read/write stress test against golden 512 KB reference model."""
    cocotb.start_soon(Clock(dut.clk, 35, "ns").start())
    slave = AvalonDdr3Slave(dut, seed=777)
    await reset_dut(dut)
    cocotb.start_soon(slave.run())

    rng = random.Random(999)
    addrs = [rng.randrange(0, 0x40000) for _ in range(32)]
    model = {}

    for _ in range(200):
        wa = rng.choice(addrs)
        if rng.random() < 0.5 or wa not in model:
            be = rng.choice([0b01, 0b10, 0b11]) if wa in model else 0b11
            wd = rng.randrange(0, 0x10000)
            await issue_op(dut, wa, wr=True, be=be, wdata=wd)
            prev = model.get(wa, 0)
            if be & 1:
                prev = (prev & 0xFF00) | (wd & 0x00FF)
            if be & 2:
                prev = (prev & 0x00FF) | (wd & 0xFF00)
            model[wa] = prev
        else:
            got, _ = await issue_op(dut, wa, wr=False)
            assert got == model[wa], f"Mismatch at 0x{wa:05X}: got 0x{got:04X}, expected 0x{model[wa]:04X}"
