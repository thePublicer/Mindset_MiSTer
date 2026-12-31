//============================================================================
//  1984 Mindset Personal Computer - MiSTer FPGA Core
//  Custom Video Display Processor (VDP) - I/O 0x8320 - 0x8323
//
//  Implements the Mindset VDP hardware per MAME src/mame/misc/mindset.cpp:
//    - 0x8322 (dispctrl): bank, IBM-compatible 0x2000 interleave bit, 200/400 height,
//                         pixels-per-byte order, 320/640 pixel width, rreg/wreg mux
//    - 0x8320 (dispreg):  wreg 0=screenpos, 1=borderidx, 2=intpos, 4=palette+inc, 5=genlock
//                         rreg 1=VRAM readback at intpos, 5=field/palette-ready (0x0080)
//    - 16-entry 9-bit RGB palette (3R/3G/3B + genlock bit) expanded via {c, c, c[2:1]}
//    - All Mindset native 200/400-line modes + IBM-layout interleaved bitmap modes
//    - Progressive 752x480 @ 59.94 Hz (640x400 active window + configurable (dx, dy) border)
//    - Interrupts: irq_vblank (INT1) and irq_scanline (INT2 at intpos)
//============================================================================

`default_nettype none

module mindset_vdp (
    input  logic        clk,
    input  logic        reset,
    input  logic        ce_vdp,         // 28.636363 MHz (910 x 525 = 59.94 Hz exact)

    // CPU / Bus I/O interface (0x8320 - 0x8323)
    input  logic        io_access,
    input  logic        io_wr_en,
    input  logic        io_addr_ctrl,   // 0 = 0x8320 (dispreg), 1 = 0x8322 (dispctrl)
    input  logic [1:0]  io_bytesel,
    input  logic [15:0] io_wdata,
    output logic [15:0] io_rdata,
    output logic        io_ack,

    // Dedicated Port B read access to 32 KB VRAM bank (16K x 16-bit) + Mindset II 128 KB VRAM bank select
    output logic [13:0] vram_addr,
    output logic        vram_bank_hi,
    // Mindset II port 0x8200 bit 0 (1 = 0xB0000-0xBFFFF, 0 = 0xA0000-0xAFFFF) and the 64 KB half to read now
    input  logic        disp_64k_hi,
    output logic        vram_64k_hi,
    input  logic [15:0] vram_rdata,

    // Interrupt outputs to 80186 PCB
    output logic        irq_vblank,     // -> INT1
    output logic        irq_scanline,   // -> INT2

    // Video output
    output logic [7:0]  vga_r,
    output logic [7:0]  vga_g,
    output logic [7:0]  vga_b,
    output logic        vga_hs,
    output logic        vga_vs,
    output logic        vga_hblank,
    output logic        vga_vblank,
    output logic        vga_de,

    // Active picture horizontal left offset (0..111) for NTSC composite phase lock
    output logic [9:0]  dbg_screen_dx
);

    // =========================================================================
    // Timing Constants (28.636363 MHz -> 31.4685 kHz H / 59.940 Hz V)
    // =========================================================================
    localparam logic [9:0] H_VIS   = 10'd752;
    localparam logic [9:0] H_SYNC0 = 10'd776;
    localparam logic [9:0] H_SYNC1 = 10'd844;
    localparam logic [9:0] H_TOTAL = 10'd910;

    localparam logic [9:0] V_VIS   = 10'd480;
    localparam logic [9:0] V_SYNC0 = 10'd490;
    localparam logic [9:0] V_SYNC1 = 10'd492;
    localparam logic [9:0] V_TOTAL = 10'd525;

    // =========================================================================
    // VDP Registers & 16-Entry 9-bit Palette RAM
    // =========================================================================
    logic [15:0] dispctrl;
    logic [7:0]  screenpos_hi;  // [7:4]=dy nibble, [3:0]=dx nibble (from data[15:8])
    logic [7:0]  intpos_y;      // from data[7:0]
    logic [14:0] intaddr;       // Byte address in 32 KB VRAM for rreg==1 readback
    logic [3:0]  borderidx;
    logic [15:0] genlock_ctrl;  // wreg/rreg==5 control ([11]=0x0800 -> 0xB8000 display bank)
    /* verilator lint_off UNUSEDSIGNAL */
    logic [15:0] pal_genlock;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [8:0]  palette [0:15]; // {B[2:0], G[2:0], R[2:0]}

    assign vram_bank_hi = genlock_ctrl[11];

    // Decoded dispctrl fields
    logic       bank_sel;
    logic       ibm_mode;
    logic       interleave;
    logic [1:0] ppb_order;
    logic       large_pixels;
    logic [2:0] rreg;
    logic [2:0] wreg;

    assign bank_sel     = dispctrl[14];
    assign ibm_mode     = dispctrl[13];
    assign interleave   = dispctrl[11];
    assign ppb_order    = dispctrl[10:9];
    assign large_pixels = dispctrl[8];
    assign rreg         = dispctrl[6:4];
    assign wreg         = dispctrl[2:0];

    // Screen offset lookup tables matching MAME:
    //   dx = ((screenpos >> 8) & 15) * (751 - 640) / 15
    //   dy = ((screenpos >> 12) & 15) * (480 - 400) / 15
    logic [9:0] screen_dx;
    logic [9:0] screen_dy;
    assign dbg_screen_dx = screen_dx;

    always_comb begin
        case (screenpos_hi[3:0])
            4'd0:  screen_dx = 10'd0;
            4'd1:  screen_dx = 10'd7;
            4'd2:  screen_dx = 10'd14;
            4'd3:  screen_dx = 10'd22;
            4'd4:  screen_dx = 10'd29;
            4'd5:  screen_dx = 10'd37;
            4'd6:  screen_dx = 10'd44;
            4'd7:  screen_dx = 10'd51;
            4'd8:  screen_dx = 10'd59;
            4'd9:  screen_dx = 10'd66;
            4'd10: screen_dx = 10'd74;
            4'd11: screen_dx = 10'd81;
            4'd12: screen_dx = 10'd88;
            4'd13: screen_dx = 10'd96;
            4'd14: screen_dx = 10'd103;
            4'd15: screen_dx = 10'd111;
        endcase

        case (screenpos_hi[7:4])
            4'd0:  screen_dy = 10'd0;
            4'd1:  screen_dy = 10'd5;
            4'd2:  screen_dy = 10'd10;
            4'd3:  screen_dy = 10'd16;
            4'd4:  screen_dy = 10'd21;
            4'd5:  screen_dy = 10'd26;
            4'd6:  screen_dy = 10'd32;
            4'd7:  screen_dy = 10'd37;
            4'd8:  screen_dy = 10'd42;
            4'd9:  screen_dy = 10'd48;
            4'd10: screen_dy = 10'd53;
            4'd11: screen_dy = 10'd58;
            4'd12: screen_dy = 10'd64;
            4'd13: screen_dy = 10'd69;
            4'd14: screen_dy = 10'd74;
            4'd15: screen_dy = 10'd80;
        endcase
    end

    // Compute intaddr byte offset on wreg == 2 write (combinational from io_wdata + dispctrl)
    logic [14:0] calc_intaddr;
    always_comb begin
        logic [8:0]  intx_div2; // intx >> 1: (159 - data[15:8]) * (large_pixels ? 1 : 2)
        logic [7:0]  inty_u;
        logic [14:0] base_addr;
        logic [14:0] x_off;

        intx_div2 = large_pixels ? {1'b0, (8'd159 - io_wdata[15:8])}
                                 : {(8'd159 - io_wdata[15:8]), 1'b0};
        inty_u    = 8'd199 - io_wdata[7:0];

        if (ibm_mode) begin
            // (inty & 1)*0x2000 + (inty >> 1)*80 + (intx >> (3 - large_pixels))
            x_off     = large_pixels ? {7'd0, intx_div2[8:1]} : {8'd0, intx_div2[8:2]};
            base_addr = {1'b0, inty_u[0], 13'd0}
                      + ({2'b0, inty_u[7:1], 6'b0} + {4'b0, inty_u[7:1], 4'b0})
                      + x_off;
        end else begin
            case (ppb_order)
                2'd2: begin
                    // stepy = 40, shift = 4 - large_pixels
                    x_off     = large_pixels ? {8'd0, intx_div2[8:2]} : {9'd0, intx_div2[8:3]};
                    base_addr = ({2'b0, inty_u, 5'b0} + {4'b0, inty_u, 3'b0}) + x_off;
                end
                2'd1: begin
                    // stepy = 80, shift = 3 - large_pixels
                    x_off     = large_pixels ? {7'd0, intx_div2[8:1]} : {8'd0, intx_div2[8:2]};
                    base_addr = ({1'b0, inty_u, 6'b0} + {3'b0, inty_u, 4'b0}) + x_off;
                end
                default: begin
                    // stepy = 160, shift = 2 - large_pixels
                    x_off     = large_pixels ? {6'd0, intx_div2} : {7'd0, intx_div2[8:1]};
                    base_addr = ({inty_u, 7'b0} + {2'b0, inty_u, 5'b0}) + x_off;
                end
            endcase
        end

        calc_intaddr = bank_sel ? (base_addr + 15'd16000) : base_addr;
    end

    // Target scanline for INT2 (when intpos_y==0 -> inty=199 -> line dy + 398, matching MAME)
    logic [8:0] inty_cur;
    logic [9:0] int_scanline;
    assign inty_cur = 9'd199 - {1'b0, intpos_y};
    assign int_scanline = (inty_cur <= 9'd199)
                        ? (screen_dy + {1'b0, inty_cur[7:0], 1'b0})
                        : (screen_dy + 10'd398);

    // =========================================================================
    // Register I/O FSM (handles 1-cycle extra VRAM fetch for rreg == 1 readback)
    // =========================================================================
    logic vram_rd_pending;
    logic io_fire;
    assign io_fire = io_access && !io_ack && !vram_rd_pending;

    // Detect rreg == 1 VRAM readback request on 0x8320
    logic start_vram_readback;
    assign start_vram_readback = io_fire && !io_wr_en && !io_addr_ctrl && (rreg == 3'd1);

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            io_ack          <= 1'b0;
            io_rdata        <= 16'h0000;
            vram_rd_pending <= 1'b0;
            dispctrl        <= 16'h0000;
            screenpos_hi    <= 8'h00;
            intpos_y        <= 8'h00;
            intaddr         <= 15'd0;
            borderidx       <= 4'd0;
            genlock_ctrl    <= 16'h0000;
            pal_genlock     <= 16'h0000;
            for (int i = 0; i < 16; i++)
                palette[i]  <= 9'd0;
        end else begin
            io_ack <= 1'b0;

            if (vram_rd_pending) begin
                // VRAM word at intaddr[14:1] is now valid on vram_rdata
                logic [11:0] v12;
                logic [15:0] vshift;
                v12             = intaddr[0] ? {4'h0, vram_rdata[15:8]} : vram_rdata[11:0];
                vshift          = {v12, 4'b0000};
                io_rdata        <= {vshift[7:0], vshift[15:8]}; // sw(v << 4)
                io_ack          <= 1'b1;
                vram_rd_pending <= 1'b0;
            end else if (io_fire) begin
                if (io_wr_en) begin
                    io_ack <= 1'b1;
                    if (io_addr_ctrl) begin
                        if (io_bytesel[0]) dispctrl[7:0]  <= io_wdata[7:0];
                        if (io_bytesel[1]) dispctrl[15:8] <= io_wdata[15:8];
                    end else begin
                        case (wreg)
                            3'd0: screenpos_hi <= io_wdata[15:8];
                            3'd1: borderidx    <= io_wdata[11:8];
                            3'd2: begin
                                intpos_y <= io_wdata[7:0];
                                intaddr  <= calc_intaddr;
                            end
                            3'd4: begin
                                // Palette write: byte-swapped {R[2:0], G[5:3], B[8:6], genlock[9]}
                                logic [9:0] sw_d;
                                sw_d = {io_wdata[1:0], io_wdata[15:8]};
                                palette[borderidx]     <= sw_d[8:0];
                                pal_genlock[borderidx] <= sw_d[9];
                                borderidx              <= borderidx + 4'd1;
                            end
                            3'd5: begin
                                if (io_bytesel[0]) genlock_ctrl[7:0]  <= io_wdata[7:0];
                                if (io_bytesel[1]) genlock_ctrl[15:8] <= io_wdata[15:8];
                            end
                            default: ;
                        endcase
                    end
                end else begin
                    // Read
                    if (io_addr_ctrl) begin
                        io_rdata <= dispctrl;
                        io_ack   <= 1'b1;
                    end else if (rreg == 3'd1) begin
                        // Issue 1-cycle VRAM fetch on Port B
                        vram_rd_pending <= 1'b1;
                    end else if (rreg == 3'd5) begin
                        // Field / palette-upload ready indicator + Mindset II bank/sync control bits
                        io_rdata <= {genlock_ctrl[15:8], genlock_ctrl[7:0] | 8'h80};
                        io_ack   <= 1'b1;
                    end else begin
                        io_rdata <= 16'h0000;
                        io_ack   <= 1'b1;
                    end
                end
            end
        end
    end

    // =========================================================================
    // Raster Timing Counters
    // =========================================================================
    logic [9:0] hcnt;
    logic [9:0] vcnt;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            hcnt <= 10'd0;
            vcnt <= 10'd0;
        end else if (ce_vdp) begin
            if (hcnt == H_TOTAL - 10'd1) begin
                hcnt <= 10'd0;
                if (vcnt == V_TOTAL - 10'd1)
                    vcnt <= 10'd0;
                else
                    vcnt <= vcnt + 10'd1;
            end else begin
                hcnt <= hcnt + 10'd1;
            end
        end
    end

    // Interrupt outputs
    // Match MAME's 100 us VBlank pulse (~3 scanlines @ 31.47 kHz) so level-triggered
    // INT1 handlers do not spuriously re-fire throughout the 45-line vertical blank.
    assign irq_vblank   = (vcnt >= V_VIS) && (vcnt < (V_VIS + 10'd3));
    assign irq_scanline = (vcnt == int_scanline);

    // =========================================================================
    // Active Window & Mode-Specific VRAM Address Generator
    // =========================================================================
    logic        in_active_pre;
    /* verilator lint_off UNUSEDSIGNAL */
    logic [9:0]  ax_pre;
    logic [9:0]  ay_pre;
    /* verilator lint_on UNUSEDSIGNAL */
    logic [8:0]  ax_half;
    logic [7:0]  ay_half;
    logic [8:0]  ay_full;

    assign in_active_pre = (hcnt >= screen_dx) && (hcnt < (screen_dx + 10'd640)) &&
                           (vcnt >= screen_dy) && (vcnt < (screen_dy + 10'd400));
    assign ax_pre        = hcnt - screen_dx;
    assign ay_pre        = vcnt - screen_dy;
    assign ax_half       = ax_pre[9:1]; // 0..319
    assign ay_half       = ay_pre[8:1]; // 0..199
    assign ay_full       = ay_pre[8:0]; // 0..399

    logic [13:0] bank_word_base;
    assign bank_word_base = bank_sel ? 14'd8000 : 14'd0;

    // Precomputed shift-add row offsets (word offsets in 16K-word VRAM)
    logic [13:0] row20_200, row40_200, row80_200;
    logic [13:0] row40_400, row80_400;
    logic [13:0] row40_ibm;

    assign row20_200 = {2'b0, ay_half, 4'b0} + {4'b0, ay_half, 2'b0};
    assign row40_200 = {1'b0, ay_half, 5'b0} + {3'b0, ay_half, 3'b0};
    assign row80_200 = {ay_half, 6'b0}       + {2'b0, ay_half, 4'b0};
    assign row40_400 = {ay_full, 5'b0}       + {2'b0, ay_full, 3'b0};
    assign row80_400 = {ay_full[7:0], 6'b0}  + {1'b0, ay_full, 4'b0};
    assign row40_ibm = {1'b0, ay_half[0], 12'd0}
                     + ({2'b0, ay_half[7:1], 5'b0} + {4'b0, ay_half[7:1], 3'b0});

    logic [13:0] scan_vram_addr;
    logic [3:0]  pix_sub_pre;
    logic [2:0]  pix_mode_pre;
    // pix_mode_pre encoding:
    //   3'd0: 4bpp direct (16 colors)
    //   3'd1: 2bpp pal {0, 1, 4, 5}
    //   3'd2: 2bpp pal {0, 4, 8, 12}
    //   3'd3: 1bpp pal {0, 1}
    //   3'd4: 1bpp pal {0, 4}
    //   3'd5: unimplemented -> black

    always_comb begin
        scan_vram_addr = bank_word_base;
        pix_sub_pre    = 4'd0;
        pix_mode_pre   = 3'd5;

        if (ibm_mode) begin
            if (large_pixels) begin
                // IBM 320x200 4-color
                scan_vram_addr = bank_word_base + row40_ibm + {8'd0, ax_half[8:3]};
                pix_sub_pre    = {1'b0, ax_half[2:0]};
                pix_mode_pre   = 3'd1;
            end else begin
                // IBM 640x200 2-color
                scan_vram_addr = bank_word_base + row40_ibm + {8'd0, ax_pre[9:4]};
                pix_sub_pre    = ax_pre[3:0];
                pix_mode_pre   = 3'd4;
            end
        end else if (large_pixels) begin
            if (!interleave) begin
                case (ppb_order)
                    2'd0: begin // Native 320x200 16-color
                        scan_vram_addr = bank_word_base + row80_200 + {7'd0, ax_half[8:2]};
                        pix_sub_pre    = {2'b00, ax_half[1:0]};
                        pix_mode_pre   = 3'd0;
                    end
                    2'd1: begin // Native 320x200 4-color
                        scan_vram_addr = bank_word_base + row40_200 + {8'd0, ax_half[8:3]};
                        pix_sub_pre    = {1'b0, ax_half[2:0]};
                        pix_mode_pre   = 3'd1;
                    end
                    2'd2: begin // Native 320x200 2-color
                        scan_vram_addr = bank_word_base + row20_200 + {9'd0, ax_half[8:4]};
                        pix_sub_pre    = ax_half[3:0];
                        pix_mode_pre   = 3'd3;
                    end
                    default: ;
                endcase
            end else begin
                case (ppb_order)
                    2'd0: begin // Native 320x400 16-color
                        scan_vram_addr = bank_word_base + row80_400 + {7'd0, ax_half[8:2]};
                        pix_sub_pre    = {2'b00, ax_half[1:0]};
                        pix_mode_pre   = 3'd0;
                    end
                    2'd1: begin // Native 320x400 4-color
                        scan_vram_addr = bank_word_base + row40_400 + {8'd0, ax_half[8:3]};
                        pix_sub_pre    = {1'b0, ax_half[2:0]};
                        pix_mode_pre   = 3'd1;
                    end
                    default: ;
                endcase
            end
        end else begin
            if (!interleave) begin
                case (ppb_order)
                    2'd0: begin // Native 640x200 4-color
                        scan_vram_addr = bank_word_base + row80_200 + {7'd0, ax_pre[9:3]};
                        pix_sub_pre    = {1'b0, ax_pre[2:0]};
                        pix_mode_pre   = 3'd2;
                    end
                    2'd1: begin // Native 640x200 2-color
                        scan_vram_addr = bank_word_base + row40_200 + {8'd0, ax_pre[9:4]};
                        pix_sub_pre    = ax_pre[3:0];
                        pix_mode_pre   = 3'd4;
                    end
                    default: ;
                endcase
            end else begin
                // Native 640x400 2-color
                scan_vram_addr = bank_word_base + row40_400 + {8'd0, ax_pre[9:4]};
                pix_sub_pre    = ax_pre[3:0];
                pix_mode_pre   = 3'd4;
            end
        end
    end

    // Mux VRAM Port B address: give priority to rreg==1 CPU readback for 1 cycle
    assign vram_addr = start_vram_readback ? intaddr[14:1] : scan_vram_addr;

    // Mindset II 64 KB half (port 0x8200). With interlaced sync (dispctrl[7]) software can switch halves in
    // every VBlank to get 400 lines from a 200-line mode: 0xB0000 holds the even lines, 0xA0000 the odd ones
    // (BIOS 2.10 INT EEh AX=4211h/4210h, PC Paintbrush II). This raster is progressive, so while the halves
    // alternate, both are woven into each frame instead of showing one line-doubled half per frame.
    // The BIOS's even/odd flag has no known hardware reference here, so the half itself tells the field.
    logic disp_64k_hi_prev; // half shown at the end of the previous frame
    always_ff @(posedge clk or posedge reset) begin
        if (reset)
            disp_64k_hi_prev <= 1'b1;
        else if (ce_vdp && (hcnt == H_TOTAL - 10'd1) && (vcnt == V_VIS - 10'd1))
            disp_64k_hi_prev <= disp_64k_hi;
    end

    logic weave_64k;
    assign weave_64k   = dispctrl[7] && (disp_64k_hi != disp_64k_hi_prev);
    assign vram_64k_hi = (weave_64k && !start_vram_readback) ? !ay_pre[0] : disp_64k_hi;

    // =========================================================================
    // 1-Cycle Video Output Pipeline (aligned with synchronous BRAM read)
    // =========================================================================
    logic       in_active_d1;
    logic [3:0] pix_sub_d1;
    logic [2:0] pix_mode_d1;
    logic       hblank_d1, vblank_d1, hs_d1, vs_d1;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            in_active_d1 <= 1'b0;
            pix_sub_d1   <= 4'd0;
            pix_mode_d1  <= 3'd5;
            hblank_d1    <= 1'b1;
            vblank_d1    <= 1'b1;
            hs_d1        <= 1'b0;
            vs_d1        <= 1'b0;
        end else if (ce_vdp) begin
            in_active_d1 <= in_active_pre;
            pix_sub_d1   <= pix_sub_pre;
            pix_mode_d1  <= pix_mode_pre;
            hblank_d1    <= (hcnt >= H_VIS);
            vblank_d1    <= (vcnt >= V_VIS);
            hs_d1        <= (hcnt >= H_SYNC0) && (hcnt < H_SYNC1);
            vs_d1        <= (vcnt >= V_SYNC0) && (vcnt < V_SYNC1);
        end
    end

    // Extract pixel index from byte-swapped Mindset VRAM word
    logic [15:0] sw_word;
    logic [3:0]  pal_idx;
    logic        pixel_black;

    assign sw_word = {vram_rdata[7:0], vram_rdata[15:8]};

    always_comb begin
        logic [1:0] p2;
        logic       p1;
        p2          = 2'd0;
        p1          = 1'b0;
        pal_idx     = borderidx;
        pixel_black = 1'b0;

        if (in_active_d1) begin
            case (pix_mode_d1)
                3'd0: begin
                    // 4bpp direct
                    case (pix_sub_d1[1:0])
                        2'd0: pal_idx = sw_word[15:12];
                        2'd1: pal_idx = sw_word[11:8];
                        2'd2: pal_idx = sw_word[7:4];
                        2'd3: pal_idx = sw_word[3:0];
                    endcase
                end
                3'd1: begin
                    // 2bpp -> {0, 1, 4, 5}
                    p2 = sw_word[4'd15 - {pix_sub_d1[2:0], 1'b0} -: 2];
                    case (p2)
                        2'd0: pal_idx = 4'd0;
                        2'd1: pal_idx = 4'd1;
                        2'd2: pal_idx = 4'd4;
                        2'd3: pal_idx = 4'd5;
                    endcase
                end
                3'd2: begin
                    // 2bpp -> {0, 4, 8, 12}
                    p2 = sw_word[4'd15 - {pix_sub_d1[2:0], 1'b0} -: 2];
                    pal_idx = {p2, 2'b00};
                end
                3'd3: begin
                    // 1bpp -> {0, 1}
                    p1 = sw_word[4'd15 - pix_sub_d1];
                    pal_idx = {3'b000, p1};
                end
                3'd4: begin
                    // 1bpp -> {0, 4}
                    p1 = sw_word[4'd15 - pix_sub_d1];
                    pal_idx = p1 ? 4'd4 : 4'd0;
                end
                default: begin
                    pixel_black = 1'b1;
                end
            endcase
        end
    end

    // Expand 9-bit palette {B[2:0], G[2:0], R[2:0]} -> 24-bit RGB ({c, c, c[2:1]} == (0x49*c)>>1)
    logic [8:0] pal_rgb9;
    logic [2:0] r3, g3, b3;

    assign pal_rgb9 = palette[pal_idx];
    assign r3       = pal_rgb9[2:0];
    assign g3       = pal_rgb9[5:3];
    assign b3       = pal_rgb9[8:6];

    assign vga_hblank = hblank_d1;
    assign vga_vblank = vblank_d1;
    assign vga_de     = ~(hblank_d1 | vblank_d1);
    assign vga_hs     = hs_d1;
    assign vga_vs     = vs_d1;

    assign vga_r = (!vga_de || pixel_black) ? 8'h00 : {r3, r3, r3[2:1]};
    assign vga_g = (!vga_de || pixel_black) ? 8'h00 : {g3, g3, g3[2:1]};
    assign vga_b = (!vga_de || pixel_black) ? 8'h00 : {b3, b3, b3[2:1]};

endmodule
