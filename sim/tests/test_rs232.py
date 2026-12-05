"""Cocotb unit tests for Mindset Slot 1 RS-232 INS8250 Module (rtl/mindset_rs232.sv)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


async def reset_uart(dut):
    dut.reset.value = 1
    dut.ce_6m.value = 0
    dut.rs232_en.value = 1
    dut.module_id_mode.value = 1
    dut.host_rd.value = 0
    dut.host_wr.value = 0
    dut.reg_addr.value = 0
    dut.host_wdata.value = 0
    dut.uart_rxd.value = 1
    dut.uart_cts.value = 0
    dut.uart_dsr.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.reset.value = 0
    dut.ce_6m.value = 1
    await RisingEdge(dut.clk)


async def reg_w(dut, addr: int, val: int):
    dut.reg_addr.value = addr
    dut.host_wdata.value = val
    dut.host_wr.value = 1
    await RisingEdge(dut.clk)
    dut.host_wr.value = 0
    await RisingEdge(dut.clk)


async def reg_r(dut, addr: int) -> int:
    dut.reg_addr.value = addr
    dut.host_rd.value = 1
    await RisingEdge(dut.clk)
    val = int(dut.host_rdata.value)
    dut.host_rd.value = 0
    await RisingEdge(dut.clk)
    return val


@cocotb.test()
async def test_rs232_module_id_and_loopback(dut):
    """Verify Slot 1 ID (0x73/0xF3), DLAB divisor, MCR loopback TX->RX, LSR/MSR, and IIR IRQs."""
    cocotb.start_soon(Clock(dut.clk, 10, units="ns").start())
    await reset_uart(dut)

    # 1. Module ID mode: expect 0x73 (no IRQ pending yet)
    dut.module_id_mode.value = 1
    await RisingEdge(dut.clk)
    assert int(dut.host_rdata.value) == 0x73

    # Disabled module returns 0x00
    dut.rs232_en.value = 0
    await RisingEdge(dut.clk)
    assert int(dut.host_rdata.value) == 0x00
    dut.rs232_en.value = 1

    # 2. Switch to active register mode
    dut.module_id_mode.value = 0
    await RisingEdge(dut.clk)

    # Scratch register R/W
    await reg_w(dut, 7, 0x5A)
    assert await reg_r(dut, 7) == 0x5A

    # Set DLAB=1, divisor = 1 (fastest), then LCR = 0x0B (8-bit, odd parity, 1 stop)
    await reg_w(dut, 3, 0x80)
    await reg_w(dut, 0, 0x01)
    await reg_w(dut, 1, 0x00)
    assert await reg_r(dut, 0) == 0x01
    await reg_w(dut, 3, 0x0B)

    # Enable MCR local loopback + RTS + DTR + OUT2 (0x1B)
    await reg_w(dut, 4, 0x1B)
    await RisingEdge(dut.clk)
    msr = await reg_r(dut, 6)
    # Loopback maps RTS->CTS(bit4), DTR->DSR(bit5), OUT1->RI(bit6=0), OUT2->DCD(bit7)
    assert (msr & 0xF0) == 0xB0, f"Unexpected loopback MSR=0x{msr:02X}"

    # Enable RX Data Available IRQ (IER = 0x01)
    await reg_w(dut, 1, 0x01)
    assert await reg_r(dut, 2) == 0x01  # No IRQ pending yet

    # Transmit 0xA5 through loopback -> external TXD must stay idle high (1)
    await reg_w(dut, 0, 0xA5)
    assert int(dut.uart_txd.value) == 1

    # Wait for RX frame (11 bits * 16 ticks * 4 ce_6m = ~704 clks)
    for _ in range(1500):
        lsr = await reg_r(dut, 5)
        if lsr & 0x01:  # DR
            break

    assert (lsr & 0x01) == 0x01, f"Loopback byte never received, LSR=0x{lsr:02X}"
    assert (lsr & 0x1E) == 0x00, f"Unexpected RX error bits in LSR=0x{lsr:02X}"
    assert await reg_r(dut, 2) == 0x04  # RDA interrupt pending
    assert int(dut.uart_irq.value) == 1

    # Check Module ID with IRQ pending -> bit 7 set (0xF3)!
    dut.module_id_mode.value = 1
    await RisingEdge(dut.clk)
    assert int(dut.host_rdata.value) == 0xF3

    # Read RBR -> gets 0xA5 and clears DR & IRQ
    dut.module_id_mode.value = 0
    await RisingEdge(dut.clk)
    rx_byte = await reg_r(dut, 0)
    assert rx_byte == 0xA5, f"Expected 0xA5, got 0x{rx_byte:02X}"
    assert int(dut.uart_irq.value) == 0
