"""Cocotb unit tests for MiSTer SD-backed NVRAM Controller (rtl/mindset_nvram_sd.sv)."""

import cocotb
from cocotb.clock import Clock
from cocotb.triggers import RisingEdge


async def reset_dut(dut):
    dut.reset.value = 1
    dut.bk_save_btn.value = 0
    dut.autosave_en.value = 0
    dut.nv_dirty_pulse.value = 0
    dut.img_mounted.value = 0
    dut.img_readonly.value = 0
    dut.img_size.value = 0
    dut.sd_ack.value = 0
    dut.sd_buff_addr.value = 0
    dut.sd_buff_dout.value = 0
    dut.sd_buff_wr.value = 0
    dut.sys_nvram_rdata.value = 0
    dut.cart_nv_rd_data.value = 0
    for _ in range(4):
        await RisingEdge(dut.clk)
    dut.reset.value = 0
    await RisingEdge(dut.clk)


async def mount_img(dut, size_bytes: int, readonly: bool = False):
    dut.img_size.value = size_bytes
    dut.img_readonly.value = 1 if readonly else 0
    dut.img_mounted.value = 1
    await RisingEdge(dut.clk)
    dut.img_mounted.value = 0


async def service_sd_and_mem(dut, sd_img: bytearray, sys_nv: bytearray, cart1_nv: bytearray, cart2_nv: bytearray):
    """Run one full 512-byte SD block transfer if sd_rd or sd_wr is asserted, updating
    simulated core NVRAM arrays on load or sd_img on save."""
    is_rd = int(dut.sd_rd.value)
    is_wr = int(dut.sd_wr.value)
    if not is_rd and not is_wr:
        return False

    lba = int(dut.sd_lba.value)
    base = lba * 512
    dut.sd_ack.value = 1
    await RisingEdge(dut.clk)

    if is_rd:
        for i in range(512):
            dut.sd_buff_addr.value = i
            dut.sd_buff_dout.value = sd_img[base + i] if (base + i) < len(sd_img) else 0
            dut.sd_buff_wr.value = 1
            await RisingEdge(dut.clk)
            if int(dut.bk_nv_wr.value):
                sel = int(dut.bk_nv_sel.value)
                addr = int(dut.bk_nv_addr.value)
                val = int(dut.bk_nv_wdata.value)
                if sel == 0:
                    sys_nv[addr & 0x1F] = val
                elif sel == 1:
                    cart1_nv[addr & 0xFFF] = val
                elif sel == 2:
                    cart2_nv[addr & 0xFFF] = val
        dut.sd_buff_wr.value = 0
    else:
        for i in range(512):
            dut.sd_buff_addr.value = i
            # Model 1-cycle BRAM readback for cart_nv_rd_data and combinational sys_nvram_rdata
            await RisingEdge(dut.clk)
            dut.sys_nvram_rdata.value = sys_nv[int(dut.sys_nvram_raddr.value) & 0x1F]
            if int(dut.cart_nv_rd_en.value):
                csel = int(dut.cart_nv_rd_sel.value)
                caddr = int(dut.cart_nv_rd_addr.value) & 0xFFF
                dut.cart_nv_rd_data.value = cart1_nv[caddr] if csel == 1 else cart2_nv[caddr]
            await RisingEdge(dut.clk)
            if (base + i) < len(sd_img):
                sd_img[base + i] = int(dut.sd_buff_din.value)

    dut.sd_ack.value = 0
    await RisingEdge(dut.clk)
    await RisingEdge(dut.clk)
    return True


@cocotb.test()
async def test_nvram_sd_load_and_manual_save_full_17_blocks(dut):
    """Mount an 8,704-byte (17-block) SD NVRAM image containing System 32B + Cart1 4KB + Cart2 4KB,
    verify bk_loading restore, modify all three regions, trigger manual Save NVRAM, and verify SD image."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_dut(dut)

    sd_img = bytearray(17 * 512)
    exp_sys = bytes([0xA0 + i for i in range(32)])
    exp_c1  = bytes([(i * 7 + 3) & 0xFF for i in range(4096)])
    exp_c2  = bytes([(i * 11 + 5) & 0xFF for i in range(4096)])
    sd_img[0:32] = exp_sys
    sd_img[512 : 512 + 4096] = exp_c1
    sd_img[9 * 512 : 9 * 512 + 4096] = exp_c2

    sys_nv   = bytearray(32)
    cart1_nv = bytearray(4096)
    cart2_nv = bytearray(4096)

    await mount_img(dut, len(sd_img), readonly=False)
    await RisingEdge(dut.clk)
    assert int(dut.bk_ena.value) == 1
    assert int(dut.bk_loading.value) == 1

    blocks_loaded = 0
    for _ in range(200):
        if await service_sd_and_mem(dut, sd_img, sys_nv, cart1_nv, cart2_nv):
            blocks_loaded += 1
        elif int(dut.bk_busy.value) == 0:
            break
        await RisingEdge(dut.clk)

    assert blocks_loaded == 17, f"Expected 17 blocks loaded, got {blocks_loaded}"
    assert int(dut.bk_loading.value) == 0
    assert bytes(sys_nv) == exp_sys
    assert bytes(cart1_nv) == exp_c1
    assert bytes(cart2_nv) == exp_c2

    # Mutate all three NVRAM regions and trigger manual Save NVRAM (rising edge on bk_save_btn)
    new_sys = bytes([0x50 + i for i in range(32)])
    new_c1  = bytes([(0xFF - i) & 0xFF for i in range(4096)])
    new_c2  = bytes([(i ^ 0x3C) & 0xFF for i in range(4096)])
    sys_nv[:]   = new_sys
    cart1_nv[:] = new_c1
    cart2_nv[:] = new_c2

    dut.bk_save_btn.value = 1
    await RisingEdge(dut.clk)
    dut.bk_save_btn.value = 0

    blocks_saved = 0
    for _ in range(200):
        if await service_sd_and_mem(dut, sd_img, sys_nv, cart1_nv, cart2_nv):
            blocks_saved += 1
        elif int(dut.bk_busy.value) == 0 and blocks_saved > 0:
            break
        await RisingEdge(dut.clk)

    assert blocks_saved == 17, f"Expected 17 blocks saved, got {blocks_saved}"
    assert bytes(sd_img[0:32]) == new_sys
    assert bytes(sd_img[32:512]) == bytes(480)
    assert bytes(sd_img[512 : 512 + 4096]) == new_c1
    assert bytes(sd_img[9 * 512 : 9 * 512 + 4096]) == new_c2


@cocotb.test()
async def test_nvram_sd_autosave_debounce_readonly_and_unmount(dut):
    """Verify 512-byte (1-block) System-only image, debounced autosave on nv_dirty_pulse,
    read-only write protection, and clean unmount (img_size=0)."""
    cocotb.start_soon(Clock(dut.clk, 10, "ns").start())
    await reset_dut(dut)

    sd_img   = bytearray(512)
    sd_img[0:32] = bytes([0x11] * 32)
    sys_nv   = bytearray(32)
    cart1_nv = bytearray(4096)
    cart2_nv = bytearray(4096)

    # Mount 512-byte image (1 block)
    await mount_img(dut, 512, readonly=False)
    blocks = 0
    for _ in range(50):
        if await service_sd_and_mem(dut, sd_img, sys_nv, cart1_nv, cart2_nv):
            blocks += 1
        elif int(dut.bk_busy.value) == 0 and blocks > 0:
            break
        await RisingEdge(dut.clk)
    assert blocks == 1 and bytes(sys_nv) == bytes([0x11] * 32)

    # Enable autosave, modify sys_nv, pulse nv_dirty_pulse -> wait for debounce (32 clks) -> saves 1 block
    dut.autosave_en.value = 1
    sys_nv[0x1E] = 0x77
    sys_nv[0x1D] = 0x34
    dut.nv_dirty_pulse.value = 1
    await RisingEdge(dut.clk)
    dut.nv_dirty_pulse.value = 0

    # Must not save immediately during debounce
    for _ in range(10):
        assert int(dut.sd_wr.value) == 0
        await RisingEdge(dut.clk)

    saved = 0
    for _ in range(100):
        if await service_sd_and_mem(dut, sd_img, sys_nv, cart1_nv, cart2_nv):
            saved += 1
        elif int(dut.bk_busy.value) == 0 and saved > 0:
            break
        await RisingEdge(dut.clk)
    assert saved == 1
    assert sd_img[0x1D] == 0x34 and sd_img[0x1E] == 0x77

    # Remount read-only: manual save and autosave must NOT issue sd_wr
    await mount_img(dut, 512, readonly=True)
    for _ in range(50):
        await service_sd_and_mem(dut, sd_img, sys_nv, cart1_nv, cart2_nv)
        if int(dut.bk_busy.value) == 0:
            break
        await RisingEdge(dut.clk)

    dut.bk_save_btn.value = 1
    dut.nv_dirty_pulse.value = 1
    await RisingEdge(dut.clk)
    dut.bk_save_btn.value = 0
    dut.nv_dirty_pulse.value = 0
    for _ in range(60):
        assert int(dut.sd_wr.value) == 0, "Read-only NVRAM image must not write to SD"
        await RisingEdge(dut.clk)

    # Unmount (img_size=0) -> bk_ena drops to 0
    await mount_img(dut, 0)
    await RisingEdge(dut.clk)
    assert int(dut.bk_ena.value) == 0
