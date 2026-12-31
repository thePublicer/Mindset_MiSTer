//============================================================================
//  1984 Mindset Personal Computer - Intel i8272A (uPD765A) Floppy Controller
//  Includes Mindset FDC board registers (0x8050 - 0x8062) & MiSTer sd_* hooks
//
//  Mindset I/O Register Map (matching MAME mindset.cpp):
//    0x8050 (W) : FDC Control — bit 2: 1-shot FDC reset, bit 1: motor, bit 0: drive
//    0x8054 (RW): FDC DMA Data port (decrements DMA count; pulses TC at 0)
//    0x8058 (W) : FDC DMA Terminal Count (16-bit, N-1 transfers before TC)
//    0x805C (R) : Clear latched FDC interrupt (returns 0x0000)
//    0x8060 (R) : i8272A Main Status Register (MSR)
//    0x8062 (RW): i8272A Command / Non-DMA Data / Result FIFO
//
//  Supported PC Floppy Geometries (auto-detected from MiSTer img_size):
//    160 KB (40x1x8), 180 KB (40x1x9), 320 KB (40x2x8), 360 KB (40x2x9),
//    720 KB (80x2x9), 1.2 MB (80x2x15), 1.44 MB (80x2x18)
//============================================================================

`default_nettype none

module i8272_fdc #(
    parameter int RESET_DELAY_CLKS = 2864, // ~100 us @ 28.636 MHz (matches MAME upd765 poll_timer)
    parameter int SEEK_DELAY_CLKS  = 2864, // ~100 us @ 28.636 MHz (prevents instant IRQ race)
    parameter int ID_DELAY_CLKS    = 1432  // ~50 us @ 28.636 MHz
) (
    input  logic        clk,
    input  logic        reset,

    // Mindset FDC host strobes (1-clk pulses on io_start)
    input  logic        ctrl_wr,        // 0x8050 write
    input  logic        dma_rd,         // 0x8054 read
    input  logic        dma_wr,         // 0x8054 write
    input  logic        dma_cnt_wr,     // 0x8058 write (16-bit)
    input  logic        irq_clr,        // 0x805C read
    input  logic        fifo_rd,        // 0x8062 read
    input  logic        fifo_wr,        // 0x8062 write
    input  logic [15:0] host_wdata,

    // Combinational readback (sampled on io_start edge)
    output logic [7:0]  msr_rdata,
    output logic [7:0]  fifo_rdata,
    output logic [7:0]  dma_rdata,

    // Interrupt & DMA outputs
    output logic        fdc_int,        // Rising-edge latched INTRQ -> INT0 & ~SysMCU T1
    output logic        fdc_drq,        // DMA request -> DRQ1
    output logic [1:0]  drive_led,      // Motor / activity LEDs for Drive A & B

    // MiSTer hps_io virtual floppy interface (VDNUM=2, BLKSZ=2 = 512 B sectors)
    input  logic [1:0]  img_mounted,
    input  logic        img_readonly,
    input  logic [63:0] img_size,

    output logic [31:0] sd_lba0,
    output logic [31:0] sd_lba1,
    output logic [1:0]  sd_rd,
    output logic [1:0]  sd_wr,
    input  logic [1:0]  sd_ack,
    input  logic [8:0]  sd_buff_addr,
    input  logic [7:0]  sd_buff_dout,
    output logic [7:0]  sd_buff_din0,
    output logic [7:0]  sd_buff_din1,
    input  logic        sd_buff_wr
);

    // -------------------------------------------------------------------------
    // Drive Mount State & Auto-Detected Geometry (Drives 0 & 1)
    // -------------------------------------------------------------------------
    logic [1:0] mounted;
    logic [1:0] wp;
    logic [7:0] drv_cyls       [0:1];
    logic [1:0] drv_heads      [0:1];
    logic [4:0] drv_spt        [0:1];
    logic [1:0] drv_trk0_spt10;
    logic [1:0] drv_trk40_key;
    logic [1:0] drv_mixed;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            mounted        <= 2'b00;
            wp             <= 2'b00;
            drv_cyls[0]    <= 8'd40;
            drv_cyls[1]    <= 8'd40;
            drv_heads[0]   <= 2'd2;
            drv_heads[1]   <= 2'd2;
            drv_spt[0]     <= 5'd9;
            drv_spt[1]     <= 5'd9;
            drv_trk0_spt10 <= 2'b00;
            drv_trk40_key  <= 2'b00;
            drv_mixed      <= 2'b00;
        end else begin
            for (int d = 0; d < 2; d++) begin
                if (img_mounted[d]) begin
                    if (img_size == 64'd0) begin
                        mounted[d]        <= 1'b0;
                        wp[d]             <= 1'b0;
                        drv_trk0_spt10[d] <= 1'b0;
                        drv_trk40_key[d]  <= 1'b0;
                        drv_mixed[d]      <= 1'b0;
                    end else begin
                        mounted[d]        <= 1'b1;
                        wp[d]             <= img_readonly;
                        drv_trk0_spt10[d] <= 1'b0;
                        drv_trk40_key[d]  <= 1'b0;
                        drv_mixed[d]      <= (img_size[8:0] == 9'd16);
                        case (img_size[31:0])
                            32'd163840: begin drv_cyls[d] <= 8'd40; drv_heads[d] <= 2'd1; drv_spt[d] <= 5'd8;  end // 160 KB (40x1x8)
                            32'd184320: begin drv_cyls[d] <= 8'd40; drv_heads[d] <= 2'd1; drv_spt[d] <= 5'd9;  end // 180 KB (40x1x9)
                            32'd161792, // 35x1x9 + T0:10
                            32'd166400, // 36x1x9 + T0:10
                            32'd171008, // 37x1x9 + T0:10
                            32'd175616, // 38x1x9 + T0:10
                            32'd180224, // 39x1x9 + T0:10
                            32'd184832, // 40x1x9 + T0:10 (Mindset Vyper single-sided format)
                            32'd189440: begin drv_cyls[d] <= 8'd42; drv_heads[d] <= 2'd1; drv_spt[d] <= 5'd9; drv_trk0_spt10[d] <= 1'b1; end
                            32'd204800: begin drv_cyls[d] <= 8'd40; drv_heads[d] <= 2'd1; drv_spt[d] <= 5'd10; end // 200 KB (40x1x10)
                            32'd327680: begin drv_cyls[d] <= 8'd40; drv_heads[d] <= 2'd2; drv_spt[d] <= 5'd8;  end // 320 KB (40x2x8)
                            32'd368640: begin drv_cyls[d] <= 8'd40; drv_heads[d] <= 2'd2; drv_spt[d] <= 5'd9;  end // 360 KB (40x2x9)
                            32'd369664: begin drv_cyls[d] <= 8'd40; drv_heads[d] <= 2'd2; drv_spt[d] <= 5'd9; drv_trk40_key[d] <= 1'b1; end // 360 KB + Track 40 key (R=0x90, GW-BASIC)
                            32'd737280: begin drv_cyls[d] <= 8'd80; drv_heads[d] <= 2'd2; drv_spt[d] <= 5'd9;  end // 720 KB (80x2x9)
                            32'd1228800:begin drv_cyls[d] <= 8'd80; drv_heads[d] <= 2'd2; drv_spt[d] <= 5'd15; end // 1.2 MB (80x2x15)
                            32'd1474560:begin drv_cyls[d] <= 8'd80; drv_heads[d] <= 2'd2; drv_spt[d] <= 5'd18; end // 1.44 MB (80x2x18)
                            default: begin
                                // Any raw PC/Mindset image under 256 KB is single-sided
                                if (img_size[31:0] < 32'd262144) begin
                                    drv_cyls[d]  <= 8'd42;
                                    drv_heads[d] <= 2'd1;
                                    drv_spt[d]   <= 5'd9;
                                end else begin
                                    drv_cyls[d]  <= 8'd40;
                                    drv_heads[d] <= 2'd2;
                                    drv_spt[d]   <= 5'd9;
                                end
                            end
                        endcase
                    end
                end
            end
        end
    end

    // -------------------------------------------------------------------------
    // Mindset Board Wrapper: Motor Control (0x8050), DMA Count (0x8058), IRQ Latch
    // -------------------------------------------------------------------------
    logic [1:0]  motor;
    logic [15:0] fdc_dma_count;
    logic        sw_reset;
    logic        tc_pulse;

    assign sw_reset  = ctrl_wr && host_wdata[2];
    assign tc_pulse  = (dma_rd || dma_wr) && (fdc_dma_count == 16'd0);
    assign drive_led = motor;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            motor         <= 2'b00;
            fdc_dma_count <= 16'd0;
        end else begin
            if (ctrl_wr) begin
                if (host_wdata[0] == 1'b0) begin
                    motor[0] <= host_wdata[1];
                    motor[1] <= 1'b0;
                end else begin
                    motor[0] <= 1'b0;
                    motor[1] <= host_wdata[1];
                end
            end
            if (dma_cnt_wr)
                fdc_dma_count <= host_wdata;
            else if ((dma_rd || dma_wr) && (fdc_dma_count != 16'd0))
                fdc_dma_count <= fdc_dma_count - 16'd1;
        end
    end

    // -------------------------------------------------------------------------
    // 512-Byte Dual-Port Sector Buffer (M10K BRAM)
    // -------------------------------------------------------------------------
    logic [7:0] sec_buf [0:511];
    logic       buf_wr_en;
    logic [8:0] buf_wr_addr;
    logic [7:0] buf_wr_data;
    logic [8:0] buf_rd_addr;
    logic [7:0] buf_rd_q;
    logic [7:0] sd_din_q;

    always_ff @(posedge clk) begin
        if (buf_wr_en)
            sec_buf[buf_wr_addr] <= buf_wr_data;
        buf_rd_q <= sec_buf[buf_rd_addr];
    end

    always_ff @(posedge clk) begin
        sd_din_q <= sec_buf[sd_buff_addr];
    end

    assign sd_buff_din0 = sd_din_q;
    assign sd_buff_din1 = sd_din_q;

    // -------------------------------------------------------------------------
    // i8272A Controller State Machine
    // -------------------------------------------------------------------------
    typedef enum logic [4:0] {
        ST_IDLE          = 5'd0,
        ST_CMD_ARG       = 5'd1,
        ST_CMD_DISPATCH  = 5'd2,
        ST_SD_RD_REQ     = 5'd3,
        ST_SD_RD_WAIT    = 5'd4,
        ST_EXEC_RD_PRE   = 5'd5,
        ST_EXEC_RD_XFER  = 5'd6,
        ST_EXEC_WR_XFER  = 5'd7,
        ST_EXEC_WR_PAD   = 5'd8,
        ST_SD_WR_REQ     = 5'd9,
        ST_SD_WR_WAIT    = 5'd10,
        ST_FMT_ID_XFER   = 5'd11,
        ST_FMT_FILL      = 5'd12,
        ST_RESULT        = 5'd13,
        ST_ID_WAIT       = 5'd14,
        ST_MIX_HDR_REQ   = 5'd15,
        ST_MIX_HDR_WAIT  = 5'd16,
        ST_MIX_DIR_REQ   = 5'd17,
        ST_MIX_DIR_WAIT  = 5'd18,
        ST_MIX_DIR_SCAN  = 5'd19
    } fdc_state_t;

    fdc_state_t  state;
    logic        intrq;
    logic        intrq_prev;

    // Rising-edge latch for Mindset fdc_int (cleared by read of 0x805C)
    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            fdc_int    <= 1'b0;
            intrq_prev <= 1'b0;
        end else begin
            intrq_prev <= intrq;
            if (irq_clr)
                fdc_int <= 1'b0;
            else if (!intrq_prev && intrq)
                fdc_int <= 1'b1;
        end
    end

    // Per-drive cylinder, busy flags, pending seek/reset interrupts & completion delays
    logic [7:0]  pcn [0:3];
    logic [3:0]  drive_busy;
    logic [3:0]  seek_int_pend;
    logic [7:0]  seek_st0 [0:3];
    logic        non_dma;

    logic [15:0] reset_irq_cnt;
    logic [15:0] seek_delay_cnt;
    logic [1:0]  seek_delay_us;
    logic [7:0]  seek_delay_pcn;
    logic [7:0]  seek_delay_st0;
    logic [15:0] id_delay_cnt;

    // Command / Result buffers
    logic [4:0]  cmd_op5;
    logic        cmd_op_mt;
    logic [7:0]  cmd_args [0:7];
    logic [3:0]  arg_idx;
    logic [3:0]  arg_total;
    logic [7:0]  res_bytes [0:6];
    logic [2:0]  res_idx;
    logic [2:0]  res_total;

    // Active execution registers
    logic        cmd_mt;
    logic [1:0]  cur_us;
    logic        cur_hd;
    logic [7:0]  cur_c;
    logic [7:0]  cur_h;
    logic [7:0]  cur_r;
    logic [7:0]  cur_n;
    logic [7:0]  cur_eot;
    logic [7:0]  fmt_sc;
    logic [7:0]  fmt_fill;
    logic [7:0]  fmt_idx;
    logic [1:0]  fmt_hdr_pos;
    logic        is_format_wr;
    logic [9:0]  sec_len;       // Transfer bytes per sector (128..512)
    logic [9:0]  byte_idx;
    logic        tc_latched;
    logic [31:0] active_lba;
    logic        sd_ack_seen;

    // Mixed-sector container (MINDIMD1) & N=3 (1024-byte) multi-block state
    logic [1:0]  mix_hdr_loaded;
    logic [7:0]  mix_cyls [0:1];
    logic [1:0]  mix_heads [0:1];
    logic [5:0]  mix_rot_idx [0:1];
    logic [1:0]  mix_cmd_op;       // 0=READ ID, 1=READ DATA, 2=WRITE DATA
    logic [7:0]  mix_hdr_cyls_r;
    logic [1:0]  mix_hdr_heads_r;
    logic [7:0]  mix_nsec;
    logic [5:0]  mix_idx;
    logic [2:0]  mix_field;
    logic        mix_scan_phase;   // 0=read nsec at [0], 1=scan 6-byte entry fields
    logic        mix_scan_wait;
    logic        mix_saw_wc;
    logic [7:0]  ent_c, ent_h, ent_r, ent_n;
    logic [7:0]  ent_lba_lo;
    logic [31:0] mix_data_lba;
    logic        sub_blk;          // 0..sub_blks (0..1 for 1024-byte N=3 sectors)
    logic        sub_blks;

    // Helper: expected parameter count for i8272A command
    function automatic logic [3:0] cmd_arg_count(input logic [4:0] op5);
        case (op5)
            5'h03: return 4'd2; // SPECIFY
            5'h04: return 4'd1; // SENSE DRIVE STATUS
            5'h05: return 4'd8; // WRITE DATA
            5'h06: return 4'd8; // READ DATA
            5'h07: return 4'd1; // RECALIBRATE
            5'h08: return 4'd0; // SENSE INTERRUPT STATUS
            5'h09: return 4'd8; // WRITE DELETED DATA
            5'h0A: return 4'd1; // READ ID
            5'h0C: return 4'd8; // READ DELETED DATA
            5'h0D: return 4'd5; // FORMAT TRACK
            5'h0F: return 4'd2; // SEEK
            default: return 4'd0; // Invalid -> immediate 1-byte ST0=0x80
        endcase
    endfunction

    // Helper: check if (C, H, R) exists on the mounted drive geometry.
    // - Mindset Vyper's single-sided format (drv_trk0_spt10=1) has 10 sectors on
    //   Track 0 numbered 1..9, 12 (0x0C) — with R=12 (or sequential R=10) stored
    //   in the 10th Track-0 slot (LBA 9).
    // - Mindset Odesta Chess 7.0 (160 KB, 40x1x8) formats Track 0 with high-bit
    //   copy-protection sector IDs 0x82..0x83 (slots 2..3 -> LBAs 1..2).
    // - Mindset GW-BASIC master diskette (369,664 B, drv_trk40_key=1) formats an
    //   extra Track 40 (C=0x28, H=0..1) containing only sector ID R=0x90 (LBAs 720..721).
    function automatic logic is_sec_valid(
        input logic [7:0] c,
        input logic [7:0] h,
        input logic [7:0] r,
        input logic [7:0] c_cnt,
        input logic [1:0] h_cnt,
        input logic [4:0] s_cnt,
        input logic       t0_s10,
        input logic       t40_key
    );
        logic       t0_c0h0;
        logic       t0_highbit;
        logic [7:0] max_r;
        logic [7:0] r_eff;
        if (t40_key && (c == 8'd40) && (h < {6'd0, h_cnt}) && (r == 8'h90))
            return 1'b1;
        t0_c0h0    = t0_s10 && (c == 8'd0) && (h == 8'd0);
        t0_highbit = (c == 8'd0) && (h == 8'd0) && (h_cnt == 2'd1) && (s_cnt == 5'd8) && r[7];
        max_r      = t0_c0h0 ? 8'd10 : {3'd0, s_cnt};
        r_eff      = t0_highbit ? {1'b0, r[6:0]} : r;
        if ((c >= c_cnt) || (h >= {6'd0, h_cnt}) || (r_eff == 8'd0))
            return 1'b0;
        if ((r_eff <= max_r) || (t0_c0h0 && (r == 8'd12)))
            return 1'b1;
        return 1'b0;
    endfunction

    // Compute LBA = ((C * heads + H) * spt) + sec_ofs [+ 1 for tracks > 0 when T0 has 10 sectors]
    // On Mindset Vyper (t0_s10=1), Track 0 sectors are numbered 1..9, 12 (0x0C) so R=12 maps to LBA 9.
    // On Mindset Odesta Chess 7.0 (160 KB 40x1x8), Track 0 high-bit IDs (0x82..0x83) map to LBAs 1..2.
    // On Mindset GW-BASIC (t40_key=1), Track 40 (C=0x28, H=0..1, R=0x90) maps to LBAs 720..721.
    logic [31:0] calc_lba;
    always_comb begin
        logic [15:0] track_idx;
        logic [15:0] sec_linear;
        logic [7:0]  sec_ofs;
        logic [1:0]  h_cnt;
        logic [4:0]  s_cnt;
        logic        t0_s10;
        logic        t40_key;
        logic        t0_highbit;
        logic [7:0]  r_eff;
        h_cnt      = cur_us[0] ? drv_heads[1]      : drv_heads[0];
        s_cnt      = cur_us[0] ? drv_spt[1]        : drv_spt[0];
        t0_s10     = cur_us[0] ? drv_trk0_spt10[1] : drv_trk0_spt10[0];
        t40_key    = cur_us[0] ? drv_trk40_key[1]  : drv_trk40_key[0];
        track_idx  = ({8'd0, cur_c} * {14'd0, h_cnt}) + {8'd0, cur_h};
        t0_highbit = (track_idx == 16'd0) && (h_cnt == 2'd1) && (s_cnt == 5'd8) && cur_r[7];
        r_eff      = t0_highbit ? {1'b0, cur_r[6:0]} : cur_r;
        sec_ofs    = (t0_s10 && (track_idx == 16'd0) && (cur_r == 8'd12)) ? 8'd9 : (r_eff - 8'd1);
        sec_linear = (track_idx * {11'd0, s_cnt}) + {8'd0, sec_ofs};
        if (t0_s10 && (track_idx != 16'd0))
            sec_linear = sec_linear + 16'd1;
        if (t40_key && (cur_c == 8'd40) && (cur_r == 8'h90))
            calc_lba = 32'd720 + {24'd0, cur_h};
        else
            calc_lba = {16'd0, sec_linear};
    end

    // Sector buffer write mux: SD read download vs Host DMA/PIO write vs Pad/Format fill
    logic host_exec_wr;
    assign host_exec_wr = ((state == ST_EXEC_WR_XFER) && (non_dma ? fifo_wr : dma_wr));

    always_comb begin
        buf_wr_en   = 1'b0;
        buf_wr_addr = 9'd0;
        buf_wr_data = 8'h00;

        if ((state == ST_SD_RD_REQ || state == ST_SD_RD_WAIT ||
             state == ST_MIX_HDR_REQ || state == ST_MIX_HDR_WAIT ||
             state == ST_MIX_DIR_REQ || state == ST_MIX_DIR_WAIT) && sd_buff_wr) begin
            buf_wr_en   = 1'b1;
            buf_wr_addr = sd_buff_addr;
            buf_wr_data = sd_buff_dout;
        end else if (host_exec_wr) begin
            buf_wr_en   = 1'b1;
            buf_wr_addr = byte_idx[8:0];
            buf_wr_data = host_wdata[7:0];
        end else if (state == ST_EXEC_WR_PAD) begin
            buf_wr_en   = 1'b1;
            buf_wr_addr = byte_idx[8:0];
            buf_wr_data = 8'h00;
        end else if (state == ST_FMT_FILL) begin
            buf_wr_en   = 1'b1;
            buf_wr_addr = byte_idx[8:0];
            buf_wr_data = fmt_fill;
        end
    end

    logic [8:0] mix_scan_addr;
    assign mix_scan_addr = mix_scan_phase
                         ? ({mix_idx, 3'd0} + 9'd8 + {6'd0, mix_field})
                         : 9'd0;
    assign buf_rd_addr   = (state == ST_MIX_DIR_SCAN) ? mix_scan_addr : byte_idx[8:0];

    // MSR & Data readback muxes
    logic msr_rqm, msr_dio, msr_ndm, msr_cb;
    always_comb begin
        msr_rqm = 1'b0;
        msr_dio = 1'b0;
        msr_ndm = 1'b0;
        msr_cb  = (state != ST_IDLE);
        case (state)
            ST_IDLE, ST_CMD_ARG: begin
                msr_rqm = 1'b1;
                msr_dio = 1'b0;
            end
            ST_EXEC_RD_XFER: begin
                if (non_dma) begin
                    msr_rqm = 1'b1;
                    msr_dio = 1'b1;
                    msr_ndm = 1'b1;
                end
            end
            ST_EXEC_WR_XFER, ST_FMT_ID_XFER: begin
                if (non_dma) begin
                    msr_rqm = 1'b1;
                    msr_dio = 1'b0;
                    msr_ndm = 1'b1;
                end
            end
            ST_RESULT: begin
                msr_rqm = 1'b1;
                msr_dio = 1'b1;
            end
            default: ;
        endcase
    end

    assign msr_rdata  = {msr_rqm, msr_dio, msr_ndm, msr_cb, drive_busy};
    assign dma_rdata  = buf_rd_q;
    assign fifo_rdata = (state == ST_RESULT) ? res_bytes[res_idx] : buf_rd_q;

    assign fdc_drq = !non_dma && (
                         (state == ST_EXEC_RD_XFER) ||
                         (state == ST_EXEC_WR_XFER) ||
                         (state == ST_FMT_ID_XFER)
                     );

    assign sd_lba0 = active_lba;
    assign sd_lba1 = active_lba;

    // -------------------------------------------------------------------------
    // Main Sequential FSM
    // -------------------------------------------------------------------------
    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            state          <= ST_IDLE;
            intrq          <= 1'b0;
            non_dma        <= 1'b0;
            for (int i = 0; i < 4; i++) begin
                pcn[i]      <= 8'd0;
                seek_st0[i] <= 8'h00;
            end
            drive_busy     <= 4'b0000;
            seek_int_pend  <= 4'b0000;
            reset_irq_cnt  <= 16'd0;
            seek_delay_cnt <= 16'd0;
            seek_delay_us  <= 2'd0;
            seek_delay_pcn <= 8'd0;
            seek_delay_st0 <= 8'h00;
            id_delay_cnt   <= 16'd0;
            cmd_op5        <= 5'h00;
            cmd_op_mt      <= 1'b0;
            for (int i = 0; i < 8; i++)
                cmd_args[i] <= 8'h00;
            arg_idx        <= 4'd0;
            arg_total      <= 4'd0;
            for (int i = 0; i < 7; i++)
                res_bytes[i] <= 8'h00;
            res_idx        <= 3'd0;
            res_total      <= 3'd0;
            cmd_mt         <= 1'b0;
            cur_us         <= 2'd0;
            cur_hd         <= 1'b0;
            cur_c          <= 8'd0;
            cur_h          <= 8'd0;
            cur_r          <= 8'd1;
            cur_n          <= 8'd2;
            cur_eot        <= 8'd9;
            fmt_sc         <= 8'd9;
            fmt_fill       <= 8'hF6;
            fmt_idx        <= 8'd0;
            fmt_hdr_pos    <= 2'd0;
            is_format_wr   <= 1'b0;
            sec_len        <= 10'd512;
            byte_idx       <= 10'd0;
            tc_latched     <= 1'b0;
            active_lba     <= 32'd0;
            sd_rd          <= 2'b00;
            sd_wr          <= 2'b00;
            sd_ack_seen    <= 1'b0;
            mix_hdr_loaded <= 2'b00;
            mix_cyls[0]    <= 8'd40;
            mix_cyls[1]    <= 8'd40;
            mix_heads[0]   <= 2'd2;
            mix_heads[1]   <= 2'd2;
            mix_rot_idx[0] <= 6'd0;
            mix_rot_idx[1] <= 6'd0;
            mix_cmd_op     <= 2'd0;
            mix_hdr_cyls_r <= 8'd40;
            mix_hdr_heads_r<= 2'd2;
            mix_nsec       <= 8'd0;
            mix_idx        <= 6'd0;
            mix_field      <= 3'd0;
            mix_scan_phase <= 1'b0;
            mix_scan_wait  <= 1'b0;
            mix_saw_wc     <= 1'b0;
            ent_c          <= 8'd0;
            ent_h          <= 8'd0;
            ent_r          <= 8'd0;
            ent_n          <= 8'd0;
            ent_lba_lo     <= 8'd0;
            mix_data_lba   <= 32'd0;
            sub_blk        <= 1'b0;
            sub_blks       <= 1'b0;
        end else if (sw_reset) begin
            // Software reset via 0x8050 bit 2: drop INTRQ and schedule 4 drive-ready
            // polling interrupts after ~100 us (matches i8272A / MAME upd765.cpp)
            state          <= ST_IDLE;
            intrq          <= 1'b0;
            non_dma        <= 1'b0;
            for (int i = 0; i < 4; i++) begin
                pcn[i]      <= 8'd0;
                seek_st0[i] <= 8'h00;
            end
            drive_busy     <= 4'b0000;
            seek_int_pend  <= 4'b0000;
            reset_irq_cnt  <= 16'(RESET_DELAY_CLKS);
            seek_delay_cnt <= 16'd0;
            id_delay_cnt   <= 16'd0;
            sd_rd          <= 2'b00;
            sd_wr          <= 2'b00;
            sd_ack_seen    <= 1'b0;
            tc_latched     <= 1'b0;
            sub_blk        <= 1'b0;
            sub_blks       <= 1'b0;
        end else begin
            // Invalidate cached MINDIMD1 header when a drive image is mounted/swapped
            for (int d = 0; d < 2; d++) begin
                if (img_mounted[d]) begin
                    mix_hdr_loaded[d] <= 1'b0;
                    mix_rot_idx[d]    <= 6'd0;
                end
            end
            // Background timers: reset drive-ready polling & RECALIBRATE/SEEK completion
            if (reset_irq_cnt != 16'd0) begin
                if (reset_irq_cnt == 16'd1) begin
                    if (state == ST_IDLE && !fifo_wr) begin
                        reset_irq_cnt <= 16'd0;
                        for (int i = 0; i < 4; i++)
                            seek_st0[i] <= 8'hC0 | i[7:0];
                        seek_int_pend <= 4'b1111;
                        intrq         <= 1'b1;
                    end
                end else begin
                    reset_irq_cnt <= reset_irq_cnt - 16'd1;
                end
            end

            if (seek_delay_cnt != 16'd0) begin
                if (seek_delay_cnt == 16'd1) begin
                    seek_delay_cnt                <= 16'd0;
                    pcn[seek_delay_us]            <= seek_delay_pcn;
                    seek_st0[seek_delay_us]       <= seek_delay_st0;
                    seek_int_pend[seek_delay_us]  <= 1'b1;
                    intrq                         <= 1'b1;
                end else begin
                    seek_delay_cnt <= seek_delay_cnt - 16'd1;
                end
            end

            case (state)
                // -------------------------------------------------------------
                // IDLE: wait for command opcode write on 0x8062
                // -------------------------------------------------------------
                ST_IDLE: begin
                    if (fifo_wr) begin
                        logic [3:0] n_args;
                        cmd_op5   <= host_wdata[4:0];
                        cmd_op_mt <= host_wdata[7];
                        arg_idx   <= 4'd0;
                        n_args    = cmd_arg_count(host_wdata[4:0]);
                        arg_total <= n_args;
                        // Any command write (including SENSE INTERRUPT STATUS) drops INTRQ
                        intrq     <= 1'b0;
                        if (n_args == 4'd0)
                            state <= ST_CMD_DISPATCH;
                        else
                            state <= ST_CMD_ARG;
                    end
                end

                // -------------------------------------------------------------
                // Collect Command Parameter Bytes
                // -------------------------------------------------------------
                ST_CMD_ARG: begin
                    if (fifo_wr) begin
                        cmd_args[arg_idx[2:0]] <= host_wdata[7:0];
                        if ((arg_idx + 4'd1) >= arg_total)
                            state <= ST_CMD_DISPATCH;
                        else
                            arg_idx <= arg_idx + 4'd1;
                    end
                end

                // -------------------------------------------------------------
                // Command Dispatch
                // -------------------------------------------------------------
                ST_CMD_DISPATCH: begin
                    logic [1:0] us;
                    logic       hd;
                    logic       drv_ok;
                    logic [7:0] c_cnt;
                    logic [1:0] h_cnt;
                    logic [4:0] s_cnt;
                    logic       t0_s10;
                    logic       t40_key;
                    logic       drv_wp;

                    us      = cmd_args[0][1:0];
                    hd      = cmd_args[0][2];
                    drv_ok  = !us[1] && mounted[us[0]];
                    c_cnt   = us[0] ? drv_cyls[1]       : drv_cyls[0];
                    h_cnt   = us[0] ? drv_heads[1]      : drv_heads[0];
                    t0_s10  = us[0] ? drv_trk0_spt10[1] : drv_trk0_spt10[0];
                    t40_key = us[0] ? drv_trk40_key[1]  : drv_trk40_key[0];
                    s_cnt   = us[0] ? drv_spt[1]        : drv_spt[0];
                    drv_wp  = !us[1] && wp[us[0]];

                    case (cmd_op5)
                        // SPECIFY (0x03)
                        5'h03: begin
                            non_dma <= cmd_args[1][0];
                            state   <= ST_IDLE;
                        end

                        // SENSE DRIVE STATUS (0x04)
                        5'h04: begin
                            res_bytes[0] <= {
                                1'b0,
                                drv_wp,
                                1'b1,                               // Ready tied active on Mindset
                                (!us[1]) && (pcn[us] == 8'd0),      // T0 (drives 0/1 only)
                                (!us[1]) && (h_cnt == 2'd2),        // TS (drives 0/1 only)
                                hd,
                                us
                            };
                            res_idx   <= 3'd0;
                            res_total <= 3'd1;
                            state     <= ST_RESULT;
                        end

                        // RECALIBRATE (0x07)
                        5'h07: begin
                            drive_busy[us] <= 1'b1;
                            seek_delay_us  <= us;
                            seek_delay_pcn <= 8'd0;
                            seek_delay_st0 <= us[1] ? ({2'b01, 3'b110, 1'b0, us}) : ({2'b00, 3'b100, 1'b0, us});
                            seek_delay_cnt <= 16'(SEEK_DELAY_CLKS);
                            state          <= ST_IDLE;
                        end

                        // SENSE INTERRUPT STATUS (0x08)
                        5'h08: begin
                            intrq <= 1'b0;
                            if (seek_int_pend != 4'b0000) begin
                                logic [1:0] hit_d;
                                logic [3:0] next_pend;
                                if (seek_int_pend[0])      hit_d = 2'd0;
                                else if (seek_int_pend[1]) hit_d = 2'd1;
                                else if (seek_int_pend[2]) hit_d = 2'd2;
                                else                       hit_d = 2'd3;

                                next_pend          = seek_int_pend & ~(4'b0001 << hit_d);
                                seek_int_pend     <= next_pend;
                                drive_busy[hit_d] <= 1'b0;
                                res_bytes[0]      <= seek_st0[hit_d];
                                res_bytes[1]      <= pcn[hit_d];
                                res_idx           <= 3'd0;
                                res_total         <= 3'd2;
                                state             <= ST_RESULT;
                            end else begin
                                res_bytes[0] <= 8'h80; // Invalid command
                                res_idx      <= 3'd0;
                                res_total    <= 3'd1;
                                state        <= ST_RESULT;
                            end
                        end

                        // SEEK (0x0F)
                        5'h0F: begin
                            drive_busy[us] <= 1'b1;
                            seek_delay_us  <= us;
                            seek_delay_pcn <= cmd_args[1];
                            seek_delay_st0 <= {2'b00, 3'b100, hd, us}; // SE=1
                            seek_delay_cnt <= 16'(SEEK_DELAY_CLKS);
                            state          <= ST_IDLE;
                        end

                        // READ ID (0x0A)
                        5'h0A: begin
                            logic on_t40_key;
                            on_t40_key = t40_key && (pcn[us] == 8'd40);
                            if (drv_ok && drv_mixed[us[0]]) begin
                                cur_us     <= us;
                                cur_hd     <= hd;
                                cur_c      <= pcn[us];
                                cur_h      <= {7'd0, hd};
                                cur_r      <= 8'd1;
                                cur_n      <= 8'd2;
                                mix_cmd_op <= 2'd0;
                                state      <= mix_hdr_loaded[us[0]] ? ST_MIX_DIR_REQ : ST_MIX_HDR_REQ;
                            end else begin
                                if (!drv_ok || (!on_t40_key && (pcn[us] >= c_cnt)) || ({1'b0, hd} >= h_cnt)) begin
                                    res_bytes[0] <= {2'b01, 3'b000, hd, us};
                                    res_bytes[1] <= 8'h05; // ND | MA
                                    res_bytes[2] <= 8'h00;
                                end else begin
                                    res_bytes[0] <= {2'b00, 3'b000, hd, us};
                                    res_bytes[1] <= 8'h00;
                                    res_bytes[2] <= 8'h00;
                                end
                                res_bytes[3] <= pcn[us];
                                res_bytes[4] <= {7'd0, hd};
                                res_bytes[5] <= on_t40_key ? 8'h90 : 8'd1;
                                res_bytes[6] <= 8'd2;
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end
                        end

                        // READ DATA (0x06) / READ DELETED DATA (0x0C)
                        5'h06, 5'h0C: begin
                            cmd_mt     <= cmd_op_mt;
                            cur_us     <= us;
                            cur_hd     <= hd;
                            cur_c      <= cmd_args[1];
                            cur_h      <= cmd_args[2];
                            cur_r      <= cmd_args[3];
                            cur_n      <= cmd_args[4];
                            cur_eot    <= cmd_args[5];
                            tc_latched <= 1'b0;
                            sub_blk    <= 1'b0;
                            sub_blks   <= (cmd_args[4] == 8'd3) ? 1'b1 : 1'b0;
                            case (cmd_args[4])
                                8'd0:    sec_len <= 10'd128;
                                8'd1:    sec_len <= 10'd256;
                                default: sec_len <= 10'd512;
                            endcase

                            if (!drv_ok) begin
                                res_bytes[0] <= {2'b01, 3'b000, hd, us};
                                res_bytes[1] <= 8'h05; // ND | MA
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= cmd_args[1];
                                res_bytes[4] <= cmd_args[2];
                                res_bytes[5] <= cmd_args[3];
                                res_bytes[6] <= cmd_args[4];
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else if (drv_mixed[us[0]]) begin
                                mix_cmd_op <= 2'd1;
                                state      <= mix_hdr_loaded[us[0]] ? ST_MIX_DIR_REQ : ST_MIX_HDR_REQ;
                            end else if ((cmd_args[1] != pcn[us]) ||
                                         !is_sec_valid(cmd_args[1], cmd_args[2], cmd_args[3],
                                                       c_cnt, h_cnt, s_cnt, t0_s10, t40_key)) begin
                                res_bytes[0] <= {2'b01, 3'b000, hd, us};
                                res_bytes[1] <= 8'h04; // ND
                                res_bytes[2] <= (cmd_args[1] != pcn[us]) ? 8'h10 : 8'h00; // WC
                                res_bytes[3] <= cmd_args[1];
                                res_bytes[4] <= cmd_args[2];
                                res_bytes[5] <= cmd_args[3];
                                res_bytes[6] <= cmd_args[4];
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else begin
                                state <= ST_SD_RD_REQ;
                            end
                        end

                        // WRITE DATA (0x05) / WRITE DELETED DATA (0x09)
                        5'h05, 5'h09: begin
                            cmd_mt       <= cmd_op_mt;
                            cur_us       <= us;
                            cur_hd       <= hd;
                            cur_c        <= cmd_args[1];
                            cur_h        <= cmd_args[2];
                            cur_r        <= cmd_args[3];
                            cur_n        <= cmd_args[4];
                            cur_eot      <= cmd_args[5];
                            is_format_wr <= 1'b0;
                            tc_latched   <= 1'b0;
                            byte_idx     <= 10'd0;
                            sub_blk      <= 1'b0;
                            sub_blks     <= (cmd_args[4] == 8'd3) ? 1'b1 : 1'b0;
                            case (cmd_args[4])
                                8'd0:    sec_len <= 10'd128;
                                8'd1:    sec_len <= 10'd256;
                                default: sec_len <= 10'd512;
                            endcase

                            if (!drv_ok) begin
                                res_bytes[0] <= {2'b01, 3'b000, hd, us};
                                res_bytes[1] <= 8'h05; // ND | MA
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= cmd_args[1];
                                res_bytes[4] <= cmd_args[2];
                                res_bytes[5] <= cmd_args[3];
                                res_bytes[6] <= cmd_args[4];
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else if (drv_wp) begin
                                res_bytes[0] <= {2'b01, 3'b000, hd, us};
                                res_bytes[1] <= 8'h02; // NW (Not Writable)
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= cmd_args[1];
                                res_bytes[4] <= cmd_args[2];
                                res_bytes[5] <= cmd_args[3];
                                res_bytes[6] <= cmd_args[4];
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else if (drv_mixed[us[0]]) begin
                                mix_cmd_op <= 2'd2;
                                state      <= mix_hdr_loaded[us[0]] ? ST_MIX_DIR_REQ : ST_MIX_HDR_REQ;
                            end else if ((cmd_args[1] != pcn[us]) ||
                                         !is_sec_valid(cmd_args[1], cmd_args[2], cmd_args[3],
                                                       c_cnt, h_cnt, s_cnt, t0_s10, t40_key)) begin
                                res_bytes[0] <= {2'b01, 3'b000, hd, us};
                                res_bytes[1] <= 8'h04; // ND
                                res_bytes[2] <= (cmd_args[1] != pcn[us]) ? 8'h10 : 8'h00;
                                res_bytes[3] <= cmd_args[1];
                                res_bytes[4] <= cmd_args[2];
                                res_bytes[5] <= cmd_args[3];
                                res_bytes[6] <= cmd_args[4];
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else begin
                                state <= ST_EXEC_WR_XFER;
                            end
                        end

                        // FORMAT TRACK (0x0D)
                        5'h0D: begin
                            cur_us       <= us;
                            cur_hd       <= hd;
                            cur_c        <= pcn[us];
                            cur_h        <= {7'd0, hd};
                            cur_r        <= 8'd1;
                            cur_n        <= cmd_args[1];
                            fmt_sc       <= cmd_args[2];
                            fmt_fill     <= cmd_args[4];
                            fmt_idx      <= 8'd0;
                            fmt_hdr_pos  <= 2'd0;
                            is_format_wr <= 1'b1;
                            tc_latched   <= 1'b0;

                            if (!drv_ok || drv_wp) begin
                                res_bytes[0] <= {2'b01, 3'b000, hd, us};
                                res_bytes[1] <= drv_wp ? 8'h02 : 8'h05;
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= pcn[us];
                                res_bytes[4] <= {7'd0, hd};
                                res_bytes[5] <= 8'd1;
                                res_bytes[6] <= cmd_args[1];
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else if (cmd_args[2] == 8'd0) begin
                                res_bytes[0] <= {2'b00, 3'b000, hd, us};
                                res_bytes[1] <= 8'h00;
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= pcn[us];
                                res_bytes[4] <= {7'd0, hd};
                                res_bytes[5] <= 8'd1;
                                res_bytes[6] <= cmd_args[1];
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else begin
                                state <= ST_FMT_ID_XFER;
                            end
                        end

                        // Invalid opcode -> 1-byte Result ST0 = 0x80 (no IRQ)
                        default: begin
                            res_bytes[0] <= 8'h80;
                            res_idx      <= 3'd0;
                            res_total    <= 3'd1;
                            state        <= ST_RESULT;
                        end
                    endcase
                end

                // -------------------------------------------------------------
                // READ ID / Error Completion Delay (~50 us before INTRQ)
                // -------------------------------------------------------------
                ST_ID_WAIT: begin
                    if (id_delay_cnt <= 16'd1) begin
                        id_delay_cnt <= 16'd0;
                        intrq        <= 1'b1;
                        state        <= ST_RESULT;
                    end else begin
                        id_delay_cnt <= id_delay_cnt - 16'd1;
                    end
                end

                // -------------------------------------------------------------
                // SD Sector Read Handshake (512 bytes into sec_buf)
                // -------------------------------------------------------------
                ST_SD_RD_REQ: begin
                    active_lba  <= drv_mixed[cur_us[0]] ? (mix_data_lba + {31'd0, sub_blk}) : calc_lba;
                    sd_rd       <= cur_us[0] ? 2'b10 : 2'b01;
                    sd_ack_seen <= 1'b0;
                    state       <= ST_SD_RD_WAIT;
                end

                ST_SD_RD_WAIT: begin
                    logic ack_cur;
                    ack_cur = cur_us[0] ? sd_ack[1] : sd_ack[0];
                    if (ack_cur) begin
                        sd_rd       <= 2'b00;
                        sd_ack_seen <= 1'b1;
                    end else if (sd_ack_seen) begin
                        byte_idx <= 10'd0;
                        state    <= ST_EXEC_RD_PRE;
                    end
                end

                // 1-cycle BRAM prefetch so xfer_byte_reg is valid before DRQ/RQM
                ST_EXEC_RD_PRE: begin
                    state <= ST_EXEC_RD_XFER;
                end

                // -------------------------------------------------------------
                // READ DATA Execution Transfer (DMA or Non-DMA)
                // -------------------------------------------------------------
                ST_EXEC_RD_XFER: begin
                    logic xfer_strobe;
                    xfer_strobe = non_dma ? fifo_rd : dma_rd;
                    if (xfer_strobe) begin
                        logic hit_tc;
                        logic last_byte;
                        hit_tc    = tc_latched || tc_pulse;
                        last_byte = ((byte_idx + 10'd1) >= sec_len);

                        if (!hit_tc && last_byte && (sub_blk < sub_blks)) begin
                            // Second 512-byte half of a 1024-byte (N=3) sector
                            sub_blk <= 1'b1;
                            state   <= ST_SD_RD_REQ;
                        end else if (hit_tc || last_byte) begin
                            // Advance C/H/R at end of sector (matching i8272A / MAME upd765.cpp:
                            // increment R whenever R != EOT, even when R > EOT, and wrap on R == EOT)
                            logic [7:0] next_c, next_h, next_r;
                            logic [1:0] cur_heads;
                            logic       hit_eot_no_tc;
                            logic       next_valid;
                            hit_eot_no_tc = 1'b0;
                            cur_heads = drv_mixed[cur_us[0]]
                                      ? mix_heads[cur_us[0]]
                                      : (cur_us[0] ? drv_heads[1] : drv_heads[0]);

                            if (cur_r != cur_eot) begin
                                next_c = cur_c;
                                next_h = cur_h;
                                next_r = cur_r + 8'd1;
                            end else if (cmd_mt && (cur_h == 8'd0) && (cur_heads == 2'd2)) begin
                                next_c = cur_c;
                                next_h = 8'd1;
                                next_r = 8'd1;
                            end else begin
                                if (!hit_tc) begin
                                    next_c        = cur_c;
                                    next_h        = cur_h;
                                    next_r        = cur_r;
                                    hit_eot_no_tc = 1'b1;
                                end else begin
                                    next_c = cur_c + 8'd1;
                                    next_h = cmd_mt ? 8'd0 : cur_h;
                                    next_r = 8'd1;
                                end
                            end

                            cur_c   <= next_c;
                            cur_h   <= next_h;
                            cur_r   <= next_r;
                            sub_blk <= 1'b0;

                            next_valid = is_sec_valid(
                                next_c, next_h, next_r,
                                cur_us[0] ? drv_cyls[1]       : drv_cyls[0],
                                cur_us[0] ? drv_heads[1]      : drv_heads[0],
                                cur_us[0] ? drv_spt[1]        : drv_spt[0],
                                cur_us[0] ? drv_trk0_spt10[1] : drv_trk0_spt10[0],
                                cur_us[0] ? drv_trk40_key[1]  : drv_trk40_key[0]
                            );

                            if (hit_tc || hit_eot_no_tc) begin
                                res_bytes[0] <= {hit_eot_no_tc ? 2'b01 : 2'b00, 3'b000, cur_hd, cur_us};
                                res_bytes[1] <= hit_eot_no_tc ? 8'h80 : 8'h00; // EN if EOT without TC
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= next_c;
                                res_bytes[4] <= next_h;
                                res_bytes[5] <= next_r;
                                res_bytes[6] <= cur_n;
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                intrq        <= 1'b1;
                                state        <= ST_RESULT;
                            end else if (drv_mixed[cur_us[0]]) begin
                                // Multi-sector read on mixed-sector disk: look up next sector ID
                                mix_cmd_op <= 2'd1;
                                state      <= ST_MIX_DIR_REQ;
                            end else if (!next_valid) begin
                                res_bytes[0] <= {2'b01, 3'b000, cur_hd, cur_us};
                                res_bytes[1] <= 8'h04; // ND
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= next_c;
                                res_bytes[4] <= next_h;
                                res_bytes[5] <= next_r;
                                res_bytes[6] <= cur_n;
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else begin
                                // Multi-sector read: fetch next sector
                                state <= ST_SD_RD_REQ;
                            end
                        end else begin
                            byte_idx <= byte_idx + 10'd1;
                            state    <= ST_EXEC_RD_PRE;
                        end
                    end
                end

                // -------------------------------------------------------------
                // WRITE DATA Execution Transfer (DMA or Non-DMA)
                // -------------------------------------------------------------
                ST_EXEC_WR_XFER: begin
                    logic xfer_strobe;
                    xfer_strobe = non_dma ? fifo_wr : dma_wr;
                    if (xfer_strobe) begin
                        logic hit_tc;
                        logic last_byte;
                        hit_tc    = tc_latched || tc_pulse;
                        last_byte = ((byte_idx + 10'd1) >= sec_len);
                        if (hit_tc)
                            tc_latched <= 1'b1;

                        if (hit_tc || last_byte) begin
                            if ((byte_idx + 10'd1) < 10'd512) begin
                                byte_idx <= byte_idx + 10'd1;
                                state    <= ST_EXEC_WR_PAD;
                            end else begin
                                state <= ST_SD_WR_REQ;
                            end
                        end else begin
                            byte_idx <= byte_idx + 10'd1;
                        end
                    end
                end

                // Pad partial sector writes up to 512 bytes before committing to SD
                ST_EXEC_WR_PAD: begin
                    if (byte_idx == 10'd511)
                        state <= ST_SD_WR_REQ;
                    else
                        byte_idx <= byte_idx + 10'd1;
                end

                // -------------------------------------------------------------
                // FORMAT TRACK: Receive 4-byte sector IDs and fill 512-B sector
                // -------------------------------------------------------------
                ST_FMT_ID_XFER: begin
                    logic xfer_strobe;
                    xfer_strobe = non_dma ? fifo_wr : dma_wr;
                    if (xfer_strobe) begin
                        if (tc_pulse)
                            tc_latched <= 1'b1;
                        case (fmt_hdr_pos)
                            2'd0: cur_c <= host_wdata[7:0];
                            2'd1: cur_h <= host_wdata[7:0];
                            2'd2: cur_r <= host_wdata[7:0];
                            2'd3: cur_n <= host_wdata[7:0];
                        endcase
                        if (fmt_hdr_pos == 2'd3) begin
                            fmt_hdr_pos <= 2'd0;
                            byte_idx    <= 10'd0;
                            state       <= ST_FMT_FILL;
                        end else begin
                            fmt_hdr_pos <= fmt_hdr_pos + 2'd1;
                        end
                    end
                end

                ST_FMT_FILL: begin
                    if (byte_idx == 10'd511)
                        state <= ST_SD_WR_REQ;
                    else
                        byte_idx <= byte_idx + 10'd1;
                end

                // -------------------------------------------------------------
                // SD Sector Write Handshake (commit 512 bytes from sec_buf)
                // -------------------------------------------------------------
                ST_SD_WR_REQ: begin
                    active_lba  <= drv_mixed[cur_us[0]] ? (mix_data_lba + {31'd0, sub_blk}) : calc_lba;
                    sd_wr       <= cur_us[0] ? 2'b10 : 2'b01;
                    sd_ack_seen <= 1'b0;
                    state       <= ST_SD_WR_WAIT;
                end

                ST_SD_WR_WAIT: begin
                    logic ack_cur;
                    ack_cur = cur_us[0] ? sd_ack[1] : sd_ack[0];
                    if (ack_cur) begin
                        sd_wr       <= 2'b00;
                        sd_ack_seen <= 1'b1;
                    end else if (sd_ack_seen) begin
                        if (is_format_wr) begin
                            if (tc_latched || ((fmt_idx + 8'd1) >= fmt_sc)) begin
                                res_bytes[0] <= {2'b00, 3'b000, cur_hd, cur_us};
                                res_bytes[1] <= 8'h00;
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= cur_c;
                                res_bytes[4] <= cur_h;
                                res_bytes[5] <= cur_r;
                                res_bytes[6] <= cur_n;
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                intrq        <= 1'b1;
                                state        <= ST_RESULT;
                            end else begin
                                fmt_idx <= fmt_idx + 8'd1;
                                state   <= ST_FMT_ID_XFER;
                            end
                        end else if (!tc_latched && (sub_blk < sub_blks)) begin
                            // Second 512-byte half of a 1024-byte (N=3) write
                            sub_blk  <= 1'b1;
                            byte_idx <= 10'd0;
                            state    <= ST_EXEC_WR_XFER;
                        end else begin
                            // Advance C/H/R after WRITE DATA sector commit (matching i8272A / MAME upd765.cpp)
                            logic [7:0] next_c, next_h, next_r;
                            logic [1:0] cur_heads;
                            logic       hit_eot_no_tc;
                            logic       next_valid;
                            hit_eot_no_tc = 1'b0;
                            cur_heads = drv_mixed[cur_us[0]]
                                      ? mix_heads[cur_us[0]]
                                      : (cur_us[0] ? drv_heads[1] : drv_heads[0]);

                            if (cur_r != cur_eot) begin
                                next_c = cur_c;
                                next_h = cur_h;
                                next_r = cur_r + 8'd1;
                            end else if (cmd_mt && (cur_h == 8'd0) && (cur_heads == 2'd2)) begin
                                next_c = cur_c;
                                next_h = 8'd1;
                                next_r = 8'd1;
                            end else begin
                                if (!tc_latched) begin
                                    next_c        = cur_c;
                                    next_h        = cur_h;
                                    next_r        = cur_r;
                                    hit_eot_no_tc = 1'b1;
                                end else begin
                                    next_c = cur_c + 8'd1;
                                    next_h = cmd_mt ? 8'd0 : cur_h;
                                    next_r = 8'd1;
                                end
                            end

                            cur_c   <= next_c;
                            cur_h   <= next_h;
                            cur_r   <= next_r;
                            sub_blk <= 1'b0;

                            next_valid = is_sec_valid(
                                next_c, next_h, next_r,
                                cur_us[0] ? drv_cyls[1]       : drv_cyls[0],
                                cur_us[0] ? drv_heads[1]      : drv_heads[0],
                                cur_us[0] ? drv_spt[1]        : drv_spt[0],
                                cur_us[0] ? drv_trk0_spt10[1] : drv_trk0_spt10[0],
                                cur_us[0] ? drv_trk40_key[1]  : drv_trk40_key[0]
                            );

                            if (tc_latched || hit_eot_no_tc) begin
                                res_bytes[0] <= {hit_eot_no_tc ? 2'b01 : 2'b00, 3'b000, cur_hd, cur_us};
                                res_bytes[1] <= hit_eot_no_tc ? 8'h80 : 8'h00;
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= next_c;
                                res_bytes[4] <= next_h;
                                res_bytes[5] <= next_r;
                                res_bytes[6] <= cur_n;
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                intrq        <= 1'b1;
                                state        <= ST_RESULT;
                            end else if (drv_mixed[cur_us[0]]) begin
                                mix_cmd_op <= 2'd2;
                                state      <= ST_MIX_DIR_REQ;
                            end else if (!next_valid) begin
                                res_bytes[0] <= {2'b01, 3'b000, cur_hd, cur_us};
                                res_bytes[1] <= 8'h04; // ND
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= next_c;
                                res_bytes[4] <= next_h;
                                res_bytes[5] <= next_r;
                                res_bytes[6] <= cur_n;
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else begin
                                byte_idx <= 10'd0;
                                state    <= ST_EXEC_WR_XFER;
                            end
                        end
                    end
                end

                // -------------------------------------------------------------
                // Mixed-Sector Container (MINDIMD1) Header & Track Directory
                //   LBA 0: [8]=cyls, [9]=heads
                //   LBA 1 + pcn*heads + hd: [0]=nsec, [8+i*8..+5]={C,H,R,N,lba_lo,lba_hi}
                // -------------------------------------------------------------
                ST_MIX_HDR_REQ: begin
                    active_lba      <= 32'd0;
                    sd_rd           <= cur_us[0] ? 2'b10 : 2'b01;
                    sd_ack_seen     <= 1'b0;
                    mix_hdr_cyls_r  <= 8'd40;
                    mix_hdr_heads_r <= 2'd2;
                    state           <= ST_MIX_HDR_WAIT;
                end

                ST_MIX_HDR_WAIT: begin
                    logic ack_cur;
                    ack_cur = cur_us[0] ? sd_ack[1] : sd_ack[0];
                    if (sd_buff_wr) begin
                        if (sd_buff_addr == 9'd8)
                            mix_hdr_cyls_r <= sd_buff_dout;
                        else if (sd_buff_addr == 9'd9)
                            mix_hdr_heads_r <= (sd_buff_dout[1:0] == 2'd0) ? 2'd1 : sd_buff_dout[1:0];
                    end
                    if (ack_cur) begin
                        sd_rd       <= 2'b00;
                        sd_ack_seen <= 1'b1;
                    end else if (sd_ack_seen) begin
                        mix_cyls[cur_us[0]]       <= (mix_hdr_cyls_r == 8'd0) ? 8'd40 : mix_hdr_cyls_r;
                        mix_heads[cur_us[0]]      <= mix_hdr_heads_r;
                        mix_hdr_loaded[cur_us[0]] <= 1'b1;
                        state                     <= ST_MIX_DIR_REQ;
                    end
                end

                ST_MIX_DIR_REQ: begin
                    logic [7:0]  m_cyls;
                    logic [1:0]  m_heads;
                    logic        phys_hd;
                    logic [15:0] trk_lba;
                    m_cyls  = mix_cyls[cur_us[0]];
                    m_heads = mix_heads[cur_us[0]];
                    phys_hd = cur_hd | ((mix_cmd_op != 2'd0) && cmd_mt && cur_h[0]);
                    if ((pcn[cur_us] >= m_cyls) || ({1'b0, phys_hd} >= m_heads)) begin
                        // Track out of range -> Missing Address Mark (ND | MA)
                        res_bytes[0] <= {2'b01, 3'b000, cur_hd, cur_us};
                        res_bytes[1] <= 8'h05;
                        res_bytes[2] <= 8'h00;
                        res_bytes[3] <= cur_c;
                        res_bytes[4] <= cur_h;
                        res_bytes[5] <= cur_r;
                        res_bytes[6] <= cur_n;
                        res_idx      <= 3'd0;
                        res_total    <= 3'd7;
                        id_delay_cnt <= 16'(ID_DELAY_CLKS);
                        state        <= ST_ID_WAIT;
                    end else begin
                        trk_lba = 16'd1 + ((m_heads == 2'd2)
                                           ? {7'd0, pcn[cur_us], phys_hd}
                                           : {8'd0, pcn[cur_us]});
                        active_lba  <= {16'd0, trk_lba};
                        sd_rd       <= cur_us[0] ? 2'b10 : 2'b01;
                        sd_ack_seen <= 1'b0;
                        state       <= ST_MIX_DIR_WAIT;
                    end
                end

                ST_MIX_DIR_WAIT: begin
                    logic ack_cur;
                    ack_cur = cur_us[0] ? sd_ack[1] : sd_ack[0];
                    if (ack_cur) begin
                        sd_rd       <= 2'b00;
                        sd_ack_seen <= 1'b1;
                    end else if (sd_ack_seen) begin
                        mix_scan_phase <= 1'b0;
                        mix_scan_wait  <= 1'b0;
                        mix_idx        <= 6'd0;
                        mix_field      <= 3'd0;
                        mix_saw_wc     <= 1'b0;
                        state          <= ST_MIX_DIR_SCAN;
                    end
                end

                ST_MIX_DIR_SCAN: begin
                    if (!mix_scan_wait) begin
                        // 1-cycle BRAM read latency for buf_rd_addr -> buf_rd_q
                        mix_scan_wait <= 1'b1;
                    end else begin
                        mix_scan_wait <= 1'b0;
                        if (!mix_scan_phase) begin
                            // Byte 0 of track directory = nsec (0..63)
                            logic [7:0] nsec_clamped;
                            nsec_clamped = (buf_rd_q > 8'd63) ? 8'd63 : buf_rd_q;
                            mix_nsec     <= nsec_clamped;
                            if (nsec_clamped == 8'd0) begin
                                // Empty track -> Missing Address Mark (ND | MA)
                                res_bytes[0] <= {2'b01, 3'b000, cur_hd, cur_us};
                                res_bytes[1] <= 8'h05;
                                res_bytes[2] <= 8'h00;
                                res_bytes[3] <= cur_c;
                                res_bytes[4] <= cur_h;
                                res_bytes[5] <= cur_r;
                                res_bytes[6] <= cur_n;
                                res_idx      <= 3'd0;
                                res_total    <= 3'd7;
                                id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                state        <= ST_ID_WAIT;
                            end else if (mix_cmd_op == 2'd0) begin
                                // READ ID: return next sector in recorded track order
                                logic [5:0] cur_rot;
                                logic [5:0] pick_idx;
                                cur_rot  = mix_rot_idx[cur_us[0]];
                                pick_idx = ({2'd0, cur_rot} >= nsec_clamped) ? 6'd0 : cur_rot;
                                mix_idx  <= pick_idx;
                                mix_rot_idx[cur_us[0]] <= (({2'd0, pick_idx} + 8'd1) >= nsec_clamped)
                                                          ? 6'd0 : (pick_idx + 6'd1);
                                mix_field      <= 3'd0;
                                mix_scan_phase <= 1'b1;
                            end else begin
                                // READ DATA / WRITE DATA: scan entries 0..nsec-1
                                mix_idx        <= 6'd0;
                                mix_field      <= 3'd0;
                                mix_scan_phase <= 1'b1;
                            end
                        end else begin
                            // Read 6-byte entry fields: 0=C, 1=H, 2=R, 3=N, 4=lba_lo, 5=lba_hi
                            case (mix_field)
                                3'd0: begin ent_c      <= buf_rd_q; mix_field <= 3'd1; end
                                3'd1: begin ent_h      <= buf_rd_q; mix_field <= 3'd2; end
                                3'd2: begin ent_r      <= buf_rd_q; mix_field <= 3'd3; end
                                3'd3: begin ent_n      <= buf_rd_q; mix_field <= 3'd4; end
                                3'd4: begin ent_lba_lo <= buf_rd_q; mix_field <= 3'd5; end
                                default: begin
                                    if (mix_cmd_op == 2'd0) begin
                                        // READ ID result
                                        res_bytes[0] <= {2'b00, 3'b000, cur_hd, cur_us};
                                        res_bytes[1] <= 8'h00;
                                        res_bytes[2] <= 8'h00;
                                        res_bytes[3] <= ent_c;
                                        res_bytes[4] <= ent_h;
                                        res_bytes[5] <= ent_r;
                                        res_bytes[6] <= ent_n;
                                        res_idx      <= 3'd0;
                                        res_total    <= 3'd7;
                                        id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                        state        <= ST_ID_WAIT;
                                    end else if ((ent_c == cur_c) && (ent_h == cur_h) &&
                                                 (ent_r == cur_r) && (ent_n == cur_n)) begin
                                        // Exact (C, H, R, N) match!
                                        mix_data_lba <= {16'd0, buf_rd_q, ent_lba_lo};
                                        sub_blk      <= 1'b0;
                                        sub_blks     <= (cur_n == 8'd3) ? 1'b1 : 1'b0;
                                        byte_idx     <= 10'd0;
                                        state        <= (mix_cmd_op == 2'd1) ? ST_SD_RD_REQ : ST_EXEC_WR_XFER;
                                    end else begin
                                        logic wc_now;
                                        wc_now = mix_saw_wc || (ent_c != cur_c);
                                        mix_saw_wc <= wc_now;
                                        if (({2'd0, mix_idx} + 8'd1) >= mix_nsec) begin
                                            // Sector not found on track -> ND (plus WC if wrong cyl seen)
                                            res_bytes[0] <= {2'b01, 3'b000, cur_hd, cur_us};
                                            res_bytes[1] <= 8'h04;
                                            res_bytes[2] <= wc_now ? 8'h10 : 8'h00;
                                            res_bytes[3] <= cur_c;
                                            res_bytes[4] <= cur_h;
                                            res_bytes[5] <= cur_r;
                                            res_bytes[6] <= cur_n;
                                            res_idx      <= 3'd0;
                                            res_total    <= 3'd7;
                                            id_delay_cnt <= 16'(ID_DELAY_CLKS);
                                            state        <= ST_ID_WAIT;
                                        end else begin
                                            mix_idx   <= mix_idx + 6'd1;
                                            mix_field <= 3'd0;
                                        end
                                    end
                                end
                            endcase
                        end
                    end
                end

                // -------------------------------------------------------------
                // RESULT Phase: host reads res_total bytes from 0x8062
                // -------------------------------------------------------------
                ST_RESULT: begin
                    if (fifo_rd) begin
                        // First result read clears INTRQ for execution commands
                        if (cmd_op5 != 5'h08)
                            intrq <= 1'b0;
                        if ((res_idx + 3'd1) >= res_total)
                            state <= ST_IDLE;
                        else
                            res_idx <= res_idx + 3'd1;
                    end
                end

                default: state <= ST_IDLE;
            endcase
        end
    end

endmodule
