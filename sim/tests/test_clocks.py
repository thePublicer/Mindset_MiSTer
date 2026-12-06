import cocotb
from cocotb.clock import Clock
from cocotb.triggers import ReadOnly, RisingEdge


@cocotb.test()
async def test_exact_clock_enable_ratios(dut):
    """Verify exact pulse counts over 6300 cycles of 28.636363 MHz (315/11 MHz).

    6300 = 20 * 315 = 60 * 105 = 1575 * 4 = 3150 * 2, so every clock enable
    must yield an exact integer pulse count with zero long-term frequency error:
      - ce_vdp_2x : 6300 / 6300 = 28.636363 MHz
      - ce_pix    : 3150 / 6300 = 14.318181 MHz (1/2)
      - ce_syscpu : 1575 / 6300 =  7.159091 MHz (1/4)
      - ce_12m    : 2640 / 6300 = 12.000000 MHz (44/105)
      - ce_6m     : 1320 / 6300 =  6.000000 MHz (22/105)
      - ce_fdc    : 1760 / 6300 =  8.000000 MHz (88/315)
    """
    cocotb.start_soon(Clock(dut.clk_sys, 35, "ns").start())

    dut.reset.value = 1
    for _ in range(4):
        await RisingEdge(dut.clk_sys)
    dut.reset.value = 0

    total = 6300
    cnt_vdp_2x = 0
    cnt_pix = 0
    cnt_syscpu = 0
    cnt_12m = 0
    cnt_6m = 0
    cnt_fdc = 0

    for _ in range(total):
        await RisingEdge(dut.clk_sys)
        await ReadOnly()
        cnt_vdp_2x += int(dut.ce_vdp_2x.value)
        cnt_pix += int(dut.ce_pix.value)
        cnt_syscpu += int(dut.ce_syscpu.value)
        cnt_12m += int(dut.ce_12m.value)
        cnt_6m += int(dut.ce_6m.value)
        cnt_fdc += int(dut.ce_fdc.value)

    assert cnt_vdp_2x == 6300, f"ce_vdp_2x={cnt_vdp_2x}, expected 6300"
    assert cnt_pix == 3150, f"ce_pix={cnt_pix}, expected 3150"
    assert cnt_syscpu == 1575, f"ce_syscpu={cnt_syscpu}, expected 1575"
    assert cnt_12m == 2640, f"ce_12m={cnt_12m}, expected 2640"
    assert cnt_6m == 1320, f"ce_6m={cnt_6m}, expected 1320"
    assert cnt_fdc == 1760, f"ce_fdc={cnt_fdc}, expected 1760"
