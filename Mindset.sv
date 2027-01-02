//============================================================================
//
//  1984 Mindset Personal Computer - MiSTer FPGA Core
//
//  This program is free software; you can redistribute it and/or modify it
//  under the terms of the GNU General Public License as published by the Free
//  Software Foundation; either version 2 of the License, or (at your option)
//  any later version.
//
//  This program is distributed in the hope that it will be useful, but WITHOUT
//  ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
//  FITNESS FOR A PARTICULAR PURPOSE.  See the GNU General Public License for
//  more details.
//
//  You should have received a copy of the GNU General Public License along
//  with this program; if not, write to the Free Software Foundation, Inc.,
//  51 Franklin Street, Fifth Floor, Boston, MA 02110-1301 USA.
//
//============================================================================

module emu
(
	`include "sys/emu_ports.vh"
);

///////// Default values for ports not used in this core /////////

assign ADC_BUS  = 'Z;
assign USER_OUT = '1;
assign {SD_SCK, SD_MOSI, SD_CS} = 'Z;
assign {SDRAM_DQ, SDRAM_A, SDRAM_BA, SDRAM_CLK, SDRAM_CKE, SDRAM_DQML, SDRAM_DQMH, SDRAM_nWE, SDRAM_nCAS, SDRAM_nRAS, SDRAM_nCS} = 'Z;

assign VGA_F1         = 0;
assign VGA_SCALER     = 0;
assign VGA_DISABLE    = 0;
assign HDMI_FREEZE    = 0;
assign HDMI_BLACKOUT  = 0;
assign HDMI_BOB_DEINT = 0;

assign AUDIO_S   = 1;
assign AUDIO_MIX = status[11:10];
assign VGA_SL    = status[9:8];

assign BUTTONS = 0;

//////////////////////////////////////////////////////////////////

`include "build_id.v"
localparam CONF_STR = {
	"Mindset;;",
	"-;",
	"S0,IMGDSK,Mount Floppy A:;",
	"S1,IMGDSK,Mount Floppy B:;",
	"S2,HDVIMG,Mount Hard Disk C:;",
	"S3,SAVNVR,Mount NVRAM Image:;",
	"S4,IMGHDVVHD,Mount CompactFlash Card:;",
	"D0R[20],Save NVRAM;",
	"F4,ROMBIN,Load Cart 1 (Left):;",
	"F5,ROMBIN,Load Cart 2 (Right):;",
	"-;",
	"P1,Hardware;",
	"P1O[17:16],Machine Profile,Auto (by BIOS),M1001 (256K/32K),Mindset II (512K/128K),512K RAM / 32K VRAM;",
	"P1O[18],Mouse Port,Port B (Default),Port A;",
	"P1O[2],Stereo Sound Module,Disabled,Enabled;",
	"P1O[7],RS-232 Serial Module,Disabled,Enabled;",
	"P1O[14],SASI Hard Disk,Disabled,Enabled;",
	"P1O[22],CompactFlash (XTIDE),Disabled,Enabled;",
	"P1O[12],Cart 1 NVRAM,Disabled,Enabled;",
	"P1O[13],Cart 2 NVRAM,Disabled,Enabled;",
	"P1O[15],System NVRAM,Battery (Auto-Boot),Power Fail;",
	"P1O[21],NVRAM Autosave,Off,On;",
	"P2,Audio & Video;",
	"P2O[122:121],Aspect ratio,Original,Full Screen,[ARC1],[ARC2];",
	"P2O[6:4],Scale,Normal,V-Integer,Narrower HV-Integer,Wider HV-Integer;",
	"P2O[9:8],Scanlines,None,25%,50%,75%;",
	"P2O[11:10],Stereo mix,None,25%,50%,100%;",
	"P2O[19],On-Board Beeper,Enabled,Muted;",
	"-;",
	"T[0],Reset;",
	"R[0],Reset and close OSD;",
	"v,0;",
	"V,v",`BUILD_DATE
};

wire         forced_scandoubler;
wire   [1:0] buttons;
wire [127:0] status;
wire  [10:0] ps2_key;
wire  [24:0] ps2_mouse;
wire  [15:0] joystick_0;
wire  [21:0] gamma_bus;
wire  [64:0] rtc;

wire         ioctl_download;
wire   [7:0] ioctl_index;
wire  [24:0] ioctl_addr;
wire   [7:0] ioctl_dout;
wire         ioctl_wr;
wire         ioctl_wait;

wire   [4:0] img_mounted;
wire         img_readonly;
wire  [63:0] img_size;
wire  [31:0] sd_lba[5];
wire   [5:0] sd_blk_cnt[5];
assign sd_blk_cnt[0] = 6'd0;
assign sd_blk_cnt[1] = 6'd0;
assign sd_blk_cnt[2] = 6'd0;
assign sd_blk_cnt[3] = 6'd0;
assign sd_blk_cnt[4] = 6'd0;
wire   [4:0] sd_rd;
wire   [4:0] sd_wr;
wire   [4:0] sd_ack;
wire   [8:0] sd_buff_addr;
wire   [7:0] sd_buff_dout;
wire   [7:0] sd_buff_din[5];
wire         sd_buff_wr;

wire         bk_ena;
wire         bk_loading;
wire         bk_busy;

hps_io #(.CONF_STR(CONF_STR), .VDNUM(5), .BLKSZ(2)) hps_io
(
	.clk_sys(clk_sys),
	.HPS_BUS(HPS_BUS),
	.EXT_BUS(),
	.gamma_bus(gamma_bus),

	.forced_scandoubler(forced_scandoubler),

	.buttons(buttons),
	.status(status),
	.status_menumask({15'd0, ~bk_ena}),
	.RTC(rtc),

	.ioctl_download(ioctl_download),
	.ioctl_index(ioctl_index),
	.ioctl_addr(ioctl_addr),
	.ioctl_dout(ioctl_dout),
	.ioctl_wr(ioctl_wr),
	.ioctl_wait(ioctl_wait),

	.img_mounted(img_mounted),
	.img_readonly(img_readonly),
	.img_size(img_size),
	.sd_lba(sd_lba),
	.sd_blk_cnt(sd_blk_cnt),
	.sd_rd(sd_rd),
	.sd_wr(sd_wr),
	.sd_ack(sd_ack),
	.sd_buff_addr(sd_buff_addr),
	.sd_buff_dout(sd_buff_dout),
	.sd_buff_din(sd_buff_din),
	.sd_buff_wr(sd_buff_wr),

	.ps2_key(ps2_key),
	.ps2_mouse(ps2_mouse),
	.joystick_0(joystick_0)
);

///////////////////////   CLOCKS   ///////////////////////////////

wire clk_sys; // 28.636363 MHz (exact 315/11 MHz)
wire pll_locked;

pll pll
(
	.refclk(CLK_50M),
	.rst(0),
	.outclk_0(clk_sys),
	.locked(pll_locked)
);

wire reset = RESET | status[0] | buttons[1] | ~pll_locked;

///////////////////////   DDR3 SYSTEM RAM   ////////////////////

reg [1:0] ram_cfg;
reg [1:0] vram_cfg;
always @(*) begin
	case (status[17:16])
		2'd1:    begin ram_cfg = 2'd1; vram_cfg = 2'd1; end // M1001 (256K/32K)
		2'd2:    begin ram_cfg = 2'd2; vram_cfg = 2'd2; end // Mindset II (512K/128K)
		2'd3:    begin ram_cfg = 2'd2; vram_cfg = 2'd1; end // 512K RAM / 32K VRAM
		default: begin ram_cfg = 2'd0; vram_cfg = 2'd0; end // Auto (by BIOS)
	endcase
end

wire        ext_ram_req;
wire [19:1] ext_ram_addr;
wire        ext_ram_wr;
wire  [1:0] ext_ram_be;
wire [15:0] ext_ram_wdata;
wire [15:0] ext_ram_rdata;
wire        ext_ram_ack;

wire ddram_hard_reset = RESET | ~pll_locked;
wire ddram_soft_reset = reset | (ioctl_download && (ioctl_index[5:0] <= 6'd10) && !ioctl_wait);

assign DDRAM_CLK = clk_sys;

mindset_ddram ddram
(
	.clk              (clk_sys),
	.reset            (ddram_hard_reset),
	.cpu_reset        (ddram_soft_reset),

	.req              (ext_ram_req),
	.addr             (ext_ram_addr),
	.wr               (ext_ram_wr),
	.be               (ext_ram_be),
	.wdata            (ext_ram_wdata),
	.rdata            (ext_ram_rdata),
	.ack              (ext_ram_ack),

	.DDRAM_BUSY       (DDRAM_BUSY),
	.DDRAM_BURSTCNT   (DDRAM_BURSTCNT),
	.DDRAM_ADDR       (DDRAM_ADDR),
	.DDRAM_DOUT       (DDRAM_DOUT),
	.DDRAM_DOUT_READY (DDRAM_DOUT_READY),
	.DDRAM_RD         (DDRAM_RD),
	.DDRAM_DIN        (DDRAM_DIN),
	.DDRAM_BE         (DDRAM_BE),
	.DDRAM_WE         (DDRAM_WE)
);

///////////////////////   MINDSET CORE   /////////////////////////

wire        ce_pix;
wire        hblank, vblank, hsync, vsync, vga_de_core;
wire  [7:0] vga_r_core, vga_g_core, vga_b_core;
wire [15:0] audio_l, audio_r;
wire        led_red, led_yellow, led_green, led_fdd0, led_fdd1, led_hd, led_cf;

wire  [4:0] sys_nvram_raddr;
wire  [7:0] sys_nvram_rdata;
wire        cart_nv_rd_en;
wire  [1:0] cart_nv_rd_sel;
wire [15:0] cart_nv_rd_addr;
wire  [7:0] cart_nv_rd_data;
wire        bk_nv_wr;
wire  [1:0] bk_nv_sel;
wire [11:0] bk_nv_addr;
wire  [7:0] bk_nv_wdata;
wire        nv_dirty_pulse;

mindset_nvram_sd nvram_sd
(
	.clk             (clk_sys),
	.reset           (ddram_hard_reset),

	.bk_save_btn     (status[20]),
	.autosave_en     (status[21]),
	.nv_dirty_pulse  (nv_dirty_pulse),

	.bk_ena          (bk_ena),
	.bk_loading      (bk_loading),
	.bk_busy         (bk_busy),

	.img_mounted     (img_mounted[3]),
	.img_readonly    (img_readonly),
	.img_size        (img_size),

	.sd_lba          (sd_lba[3]),
	.sd_rd           (sd_rd[3]),
	.sd_wr           (sd_wr[3]),
	.sd_ack          (sd_ack[3]),
	.sd_buff_addr    (sd_buff_addr),
	.sd_buff_dout    (sd_buff_dout),
	.sd_buff_din     (sd_buff_din[3]),
	.sd_buff_wr      (sd_buff_wr),

	.bk_nv_wr        (bk_nv_wr),
	.bk_nv_sel       (bk_nv_sel),
	.bk_nv_addr      (bk_nv_addr),
	.bk_nv_wdata     (bk_nv_wdata),

	.sys_nvram_raddr (sys_nvram_raddr),
	.sys_nvram_rdata (sys_nvram_rdata),
	.cart_nv_rd_en   (cart_nv_rd_en),
	.cart_nv_rd_sel  (cart_nv_rd_sel),
	.cart_nv_rd_addr (cart_nv_rd_addr),
	.cart_nv_rd_data (cart_nv_rd_data)
);

mindset_top #(.USE_EXT_RAM(1'b1)) mindset
(
	.clk_sys        (clk_sys),
	.reset          (reset | bk_loading),

	.ioctl_download (ioctl_download),
	.ioctl_index    (ioctl_index),
	.ioctl_addr     (ioctl_addr),
	.ioctl_dout     (ioctl_dout),
	.ioctl_wr       (ioctl_wr),
	.ioctl_wait     (ioctl_wait),

	.ps2_key        (ps2_key),
	.ps2_mouse      (ps2_mouse),
	.joystick_0     (joystick_0),
	.mouse_port_a   (status[18]),
	.stereo_en      (status[2]),
	.beeper_hz      (status[19] ? 16'd0 : 16'd2400),
	.rs232_en       (status[7]),
	.sasi_en        (status[14]),
	.cf_en          (status[22]),
	.cart_nvram_en  ({status[13], status[12]}),
	.sys_nvram_en   (~status[15]),
	.ram_cfg        (ram_cfg),
	.vram_cfg       (vram_cfg),
	.rtc            (rtc),
	.sys_nvram_raddr(sys_nvram_raddr),
	.sys_nvram_rdata(sys_nvram_rdata),
	.cart_nv_rd_en  (cart_nv_rd_en),
	.cart_nv_rd_sel (cart_nv_rd_sel),
	.cart_nv_rd_addr(cart_nv_rd_addr),
	.cart_nv_rd_data(cart_nv_rd_data),
	.bk_nv_wr       (bk_nv_wr),
	.bk_nv_sel      (bk_nv_sel),
	.bk_nv_addr     (bk_nv_addr),
	.bk_nv_wdata    (bk_nv_wdata),
	.nv_dirty_pulse (nv_dirty_pulse),

	.ext_ram_req    (ext_ram_req),
	.ext_ram_addr   (ext_ram_addr),
	.ext_ram_wr     (ext_ram_wr),
	.ext_ram_be     (ext_ram_be),
	.ext_ram_wdata  (ext_ram_wdata),
	.ext_ram_rdata  (ext_ram_rdata),
	.ext_ram_ack    (ext_ram_ack),

	.uart_rxd       (UART_RXD),
	.uart_txd       (UART_TXD),
	.uart_cts       (UART_CTS),
	.uart_rts       (UART_RTS),
	.uart_dsr       (UART_DSR),
	.uart_dtr       (UART_DTR),

	.img_mounted    (img_mounted[2:0]),
	.img_readonly   (img_readonly),
	.img_size       (img_size),
	.sd_lba0        (sd_lba[0]),
	.sd_lba1        (sd_lba[1]),
	.sd_lba2        (sd_lba[2]),
	.sd_rd          (sd_rd[2:0]),
	.sd_wr          (sd_wr[2:0]),
	.sd_ack         (sd_ack[2:0]),
	.sd_buff_addr   (sd_buff_addr),
	.sd_buff_dout   (sd_buff_dout),
	.sd_buff_din0   (sd_buff_din[0]),
	.sd_buff_din1   (sd_buff_din[1]),
	.sd_buff_din2   (sd_buff_din[2]),
	.sd_buff_wr     (sd_buff_wr),

	.cf_img_mounted (img_mounted[4]),
	.cf_sd_lba      (sd_lba[4]),
	.cf_sd_rd       (sd_rd[4]),
	.cf_sd_wr       (sd_wr[4]),
	.cf_sd_ack      (sd_ack[4]),
	.cf_sd_buff_din (sd_buff_din[4]),

	.ext_int        (4'b0000),
	.ext_drq        (2'b00),
	.tmrin          (2'b00),

	.ce_pix         (ce_pix),
	.vga_r          (vga_r_core),
	.vga_g          (vga_g_core),
	.vga_b          (vga_b_core),
	.vga_hs         (hsync),
	.vga_vs         (vsync),
	.vga_hblank     (hblank),
	.vga_vblank     (vblank),
	.vga_de         (vga_de_core),

	.audio_l        (audio_l),
	.audio_r        (audio_r),

	.led_red        (led_red),
	.led_yellow     (led_yellow),
	.led_green      (led_green),
	.led_fdd0       (led_fdd0),
	.led_fdd1       (led_fdd1),
	.led_hd         (led_hd),
	.led_cf         (led_cf),

	.dbg_bus_addr     (),
	.dbg_bus_data     (),
	.dbg_io_wr        (),
	.dbg_io_rd        (),
	.dbg_mem_wr       (),
	.dbg_last_io_addr (),
	.dbg_last_io_data (),
	.dbg_cpu_halted   (),
	.dbg_bios_64k     (),
	.dbg_vdp_dx       (),
	.dbg_kbd_backlog  ()
);

///////////////////////   VIDEO PIPELINE   ///////////////////////

assign CLK_VIDEO = clk_sys;

wire vga_de_mix;
wire freeze_sync;

video_mixer #(.LINE_LENGTH(768), .HALF_DEPTH(0), .GAMMA(1)) video_mixer
(
	.CLK_VIDEO(CLK_VIDEO),
	.CE_PIXEL(CE_PIXEL),
	.ce_pix(ce_pix),

	.scandoubler(1'b0),
	.hq2x(1'b0),

	.gamma_bus(gamma_bus),

	.R(vga_r_core),
	.G(vga_g_core),
	.B(vga_b_core),

	.HSync(hsync),
	.VSync(vsync),
	.HBlank(hblank),
	.VBlank(vblank),

	.HDMI_FREEZE(HDMI_FREEZE),
	.freeze_sync(freeze_sync),

	.VGA_R(VGA_R),
	.VGA_G(VGA_G),
	.VGA_B(VGA_B),
	.VGA_VS(VGA_VS),
	.VGA_HS(VGA_HS),
	.VGA_DE(vga_de_mix)
);

wire [1:0] ar = status[122:121];

video_freak video_freak
(
	.CLK_VIDEO(CLK_VIDEO),
	.CE_PIXEL(CE_PIXEL),
	.VGA_VS(VGA_VS),
	.HDMI_WIDTH(HDMI_WIDTH),
	.HDMI_HEIGHT(HDMI_HEIGHT),
	.VGA_DE(VGA_DE),
	.VIDEO_ARX(VIDEO_ARX),
	.VIDEO_ARY(VIDEO_ARY),

	.VGA_DE_IN(vga_de_mix),
	.ARX((!ar) ? 12'd4 : (ar - 1'd1)),
	.ARY((!ar) ? 12'd3 : 12'd0),
	.CROP_SIZE(12'd0),
	.CROP_OFF(5'd0),
	.SCALE(status[6:4])
);

///////////////////////   AUDIO & LEDS   /////////////////////////

assign AUDIO_L = audio_l;
assign AUDIO_R = audio_r;

assign LED_USER  = led_red | led_yellow | led_green | ioctl_download;
assign LED_DISK  = {1'b1, led_fdd0 | led_fdd1 | led_hd | led_cf | bk_busy};
assign LED_POWER = {1'b1, ~reset};

endmodule
