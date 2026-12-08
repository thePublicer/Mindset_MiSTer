//============================================================================
//  1984 Mindset Personal Computer - SASI Hard Disk Module (Slot 2)
//  Mindset SASI Expansion Adapter + Xebec S1410 Controller (ST-412 / HH-725)
//
//  Decoded from Mindset SASI Adapter Schematic & Hard Disk BIOS v1.02 ROM:
//    - Slot 2 I/O window: 0x8100 - 0x813F (umask16 0x00FF)
//    - Module ID mode (module_id_mode == 1):
//        Reads return 0xEF when enabled & image mounted, else 0x00
//        (Hard Disk BIOS v1.02 checks (id & 0x7F) == 0x6F; 725_FMT.COM &
//        1410SAME.EXE compare strictly against 0xEF)
//    - Normal mode (module_id_mode == 0), reg_sel = io_bus_addr[5:4]:
//        +0x00 (W): Clear/abort transfer & return SASI bus to idle
//        +0x10 (W): Pulse SASI *RESET (reset controller & sense status)
//        +0x10 (R): SASI Bus Status (active-low signals):
//                     [7]=*REQ, [6]=1, [5]=*I/O, [4]=*C/D, [3]=*MSG, [2]=*BSY
//        +0x20 (W): SASI Select (bitmask 1 << target_id; Target 0 = 0x01)
//        +0x20 (R): Drive Geometry DIP switches in (~val & 0x70), bit 6 = 1:
//                     0x7F -> Type 0 (306x4x17,  10 MB ST-412)
//                     0x5F -> Type 2 (612x4x17,  20 MB Microscience HH-725)
//                     0x4F -> Type 3 (841x8x17,  57 MB)
//        +0x30 (RW): SASI Data Port (PIO for CDB/Status/Msg/Sense/Init,
//                    and 80186 DMA Channel 1 for 512/516-byte sectors)
//============================================================================

`default_nettype none

module mindset_sasi_hd (
    input  logic        clk,
    input  logic        reset,

    input  logic        sasi_en,
    input  logic        module_id_mode,

    // Slot 2 host interface (0x8100 - 0x813F, reg_sel = io_bus_addr[5:4])
    input  logic        host_rd,        // 1-clk read strobe
    input  logic        host_wr,        // 1-clk write strobe
    input  logic [1:0]  reg_sel,
    input  logic [7:0]  host_wdata,
    output logic [7:0]  host_rdata,

    // MiSTer hps_io Virtual Drive 2 interface (512-byte sectors, BLKSZ=2)
    input  logic        img_mounted,
    input  logic        img_readonly,
    input  logic [63:0] img_size,
    output logic [31:0] sd_lba,
    output logic        sd_rd,
    output logic        sd_wr,
    input  logic        sd_ack,
    input  logic [8:0]  sd_buff_addr,
    input  logic [7:0]  sd_buff_dout,
    output logic [7:0]  sd_buff_din,
    input  logic        sd_buff_wr,

    output logic        led_hd
);

    // -------------------------------------------------------------------------
    // Mounted Hard Disk Image State & Auto-Detected Geometry DIP Switches
    // -------------------------------------------------------------------------
    logic        hd_present;
    logic        hd_readonly;
    logic [20:0] hd_sectors;     // Total 512-byte sectors (21-bit SASI LBA limit)
    logic [7:0]  hd_dip_reg;     // Port +0x20 read value (bit 6 = 1, ~[6:4] = type)

    logic active_en;
    assign active_en = sasi_en && hd_present;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            hd_present  <= 1'b0;
            hd_readonly <= 1'b0;
            hd_sectors  <= 21'd0;
            hd_dip_reg  <= 8'h7F;
        end else if (img_mounted) begin
            if (img_size == 64'd0) begin
                hd_present  <= 1'b0;
                hd_readonly <= 1'b0;
                hd_sectors  <= 21'd0;
                hd_dip_reg  <= 8'h7F;
            end else begin
                hd_present  <= 1'b1;
                hd_readonly <= img_readonly;
                if (img_size[63:30] != 34'd0)
                    hd_sectors <= 21'h1F_FFFF;
                else
                    hd_sectors <= img_size[29:9];

                if (img_size <= 64'd12_582_912)
                    hd_dip_reg <= 8'h7F; // Type 0: 306x4x17 (10 MB ST-412)
                else if (img_size <= 64'd31_457_280)
                    hd_dip_reg <= 8'h5F; // Type 2: 612x4x17 (20 MB HH-725)
                else
                    hd_dip_reg <= 8'h4F; // Type 3: 841x8x17 (57 MB)
            end
        end
    end

    // -------------------------------------------------------------------------
    // SASI Target State Machine
    // -------------------------------------------------------------------------
    typedef enum logic [3:0] {
        PH_IDLE      = 4'd0,
        PH_CMD       = 4'd1,
        PH_EXEC      = 4'd2,
        PH_SD_READ   = 4'd3,
        PH_PREFETCH  = 4'd4,
        PH_DATA_IN   = 4'd5,
        PH_DATA_OUT  = 4'd6,
        PH_SD_WRITE  = 4'd7,
        PH_SENSE_IN  = 4'd8,
        PH_INIT_OUT  = 4'd9,
        PH_ECC_IN    = 4'd10,
        PH_STATUS    = 4'd11,
        PH_MESSAGE   = 4'd12
    } sasi_state_t;

    sasi_state_t state;

    logic [7:0]  cdb [0:5];
    logic [2:0]  cmd_idx;
    logic [2:0]  cur_lun;
    logic [20:0] cur_lba;
    logic [8:0]  rem_blks;
    logic [9:0]  buf_idx;        // 0..515 (512 normal, 516 long)
    logic        is_long;
    logic        is_buf_op;
    logic        is_alt_track;
    logic        sd_ack_seen;

    logic [7:0]  status_byte;
    logic [7:0]  sense_err;
    logic [2:0]  sense_lun;
    logic [20:0] sense_lba;

    // 512-byte sector buffer (inferred BRAM/MLAB)
    logic [7:0]  sec_buf [0:511];
    logic [7:0]  sec_buf_q;

    // Active host strobes (normal mode only)
    logic norm_rd, norm_wr;
    assign norm_rd = active_en && !module_id_mode && host_rd;
    assign norm_wr = active_en && !module_id_mode && host_wr;

    // Next read index for zero-wait prefetched sector buffer reads
    logic [8:0]  buf_rd_addr;
    always_comb begin
        if (state == PH_DATA_IN && norm_rd && (reg_sel == 2'd3))
            buf_rd_addr = buf_idx[8:0] + 9'd1;
        else if (state == PH_PREFETCH)
            buf_rd_addr = 9'd0;
        else
            buf_rd_addr = buf_idx[8:0];
    end

    // Sector buffer write & dual read (Host prefetch + SD write-out)
    always_ff @(posedge clk) begin
        if (sd_ack && sd_buff_wr)
            sec_buf[sd_buff_addr] <= sd_buff_dout;
        else if (state == PH_DATA_OUT && norm_wr && (reg_sel == 2'd3) && !buf_idx[9])
            sec_buf[buf_idx[8:0]] <= host_wdata;

        sec_buf_q   <= sec_buf[buf_rd_addr];
        sd_buff_din <= sec_buf[sd_buff_addr];
    end

    // Active-low SASI control lines for Status Register (+0x10 read)
    // Bit 7: *REQ, Bit 6: 1, Bit 5: *I/O, Bit 4: *C/D, Bit 3: *MSG, Bit 2: *BSY
    logic sasi_req_n, sasi_io_n, sasi_cd_n, sasi_msg_n, sasi_bsy_n;
    always_comb begin
        sasi_req_n = 1'b1;
        sasi_io_n  = 1'b1;
        sasi_cd_n  = 1'b1;
        sasi_msg_n = 1'b1;
        sasi_bsy_n = 1'b1;
        case (state)
            PH_CMD: begin
                sasi_req_n = 1'b0;
                sasi_io_n  = 1'b1; // Host -> Target
                sasi_cd_n  = 1'b0; // Command
                sasi_msg_n = 1'b1;
                sasi_bsy_n = 1'b0;
            end
            PH_EXEC, PH_SD_READ, PH_PREFETCH, PH_SD_WRITE: begin
                sasi_req_n = 1'b1; // Busy / waiting for SD
                sasi_cd_n  = 1'b1;
                sasi_bsy_n = 1'b0;
            end
            PH_DATA_IN, PH_SENSE_IN, PH_ECC_IN: begin
                sasi_req_n = 1'b0;
                sasi_io_n  = 1'b0; // Target -> Host
                sasi_cd_n  = 1'b1; // Data
                sasi_msg_n = 1'b1;
                sasi_bsy_n = 1'b0;
            end
            PH_DATA_OUT, PH_INIT_OUT: begin
                sasi_req_n = 1'b0;
                sasi_io_n  = 1'b1; // Host -> Target
                sasi_cd_n  = 1'b1; // Data
                sasi_msg_n = 1'b1;
                sasi_bsy_n = 1'b0;
            end
            PH_STATUS: begin
                sasi_req_n = 1'b0;
                sasi_io_n  = 1'b0; // Target -> Host
                sasi_cd_n  = 1'b0; // Status
                sasi_msg_n = 1'b1;
                sasi_bsy_n = 1'b0;
            end
            PH_MESSAGE: begin
                sasi_req_n = 1'b0;
                sasi_io_n  = 1'b0; // Target -> Host
                sasi_cd_n  = 1'b0; // Message
                sasi_msg_n = 1'b0;
                sasi_bsy_n = 1'b0;
            end
            default: ;
        endcase
    end

    logic [7:0] sasi_status_reg;
    assign sasi_status_reg = {sasi_req_n, 1'b1, sasi_io_n, sasi_cd_n, sasi_msg_n, sasi_bsy_n, 2'b11};

    // Data Port (+0x30) combinational readback
    logic [7:0] data_port_rdata;
    always_comb begin
        case (state)
            PH_DATA_IN:  data_port_rdata = buf_idx[9] ? 8'h00 : sec_buf_q;
            PH_SENSE_IN: begin
                case (buf_idx[1:0])
                    2'd0:    data_port_rdata = sense_err;
                    2'd1:    data_port_rdata = {sense_lun, sense_lba[20:16]};
                    2'd2:    data_port_rdata = sense_lba[15:8];
                    default: data_port_rdata = sense_lba[7:0];
                endcase
            end
            PH_ECC_IN:   data_port_rdata = 8'h00;
            PH_STATUS:   data_port_rdata = status_byte;
            PH_MESSAGE:  data_port_rdata = 8'h00;
            default:     data_port_rdata = 8'hFF;
        endcase
    end

    // Top-level host readback mux
    always_comb begin
        if (!active_en) begin
            host_rdata = 8'h00;
        end else if (module_id_mode) begin
            host_rdata = 8'hEF;
        end else begin
            case (reg_sel)
                2'd1:    host_rdata = sasi_status_reg;
                2'd2:    host_rdata = hd_dip_reg;
                2'd3:    host_rdata = data_port_rdata;
                default: host_rdata = 8'hFF;
            endcase
        end
    end

    assign led_hd = active_en && (state != PH_IDLE);

    // -------------------------------------------------------------------------
    // Main Sequential Logic
    // -------------------------------------------------------------------------
    logic [9:0] xfer_last_idx;
    assign xfer_last_idx = is_long ? 10'd515 : 10'd511;

    // Decode CDB fields cleanly during PH_EXEC
    logic [7:0]  cmd_op;
    logic [2:0]  cmd_lun;
    logic [20:0] cmd_lba;
    logic [8:0]  cmd_cnt;
    assign cmd_op  = cdb[0];
    assign cmd_lun = cdb[1][7:5];
    assign cmd_lba = {cdb[1][4:0], cdb[2], cdb[3]};
    assign cmd_cnt = (cdb[4] == 8'd0) ? 9'd256 : {1'b0, cdb[4]};

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            state       <= PH_IDLE;
            cmd_idx     <= 3'd0;
            cur_lun     <= 3'd0;
            cur_lba     <= 21'd0;
            rem_blks    <= 9'd0;
            buf_idx      <= 10'd0;
            is_long      <= 1'b0;
            is_buf_op    <= 1'b0;
            is_alt_track <= 1'b0;
            sd_ack_seen  <= 1'b0;
            status_byte <= 8'h00;
            sense_err   <= 8'h00;
            sense_lun   <= 3'd0;
            sense_lba   <= 21'd0;
            sd_lba      <= 32'd0;
            sd_rd       <= 1'b0;
            sd_wr       <= 1'b0;
            for (int i = 0; i < 6; i++)
                cdb[i] <= 8'h00;
        end else begin
            // Adapter clear (+0x00 W) or SASI Bus Reset (+0x10 W)
            if (norm_wr && (reg_sel == 2'd0 || reg_sel == 2'd1)) begin
                state       <= PH_IDLE;
                sd_rd       <= 1'b0;
                sd_wr       <= 1'b0;
                sd_ack_seen <= 1'b0;
                if (reg_sel == 2'd1) begin
                    status_byte <= 8'h00;
                    sense_err   <= 8'h00;
                    sense_lun   <= 3'd0;
                    sense_lba   <= 21'd0;
                end
            end else if (!active_en) begin
                state       <= PH_IDLE;
                sd_rd       <= 1'b0;
                sd_wr       <= 1'b0;
                sd_ack_seen <= 1'b0;
            end else begin
                case (state)
                    PH_IDLE: begin
                        // SASI Select (+0x20 W): Target 0 only (bit 0 = 1)
                        if (norm_wr && (reg_sel == 2'd2) && (host_wdata == 8'h01)) begin
                            cmd_idx <= 3'd0;
                            state   <= PH_CMD;
                        end
                    end

                    PH_CMD: begin
                        if (norm_wr && (reg_sel == 2'd3)) begin
                            cdb[cmd_idx] <= host_wdata;
                            if (cmd_idx == 3'd5)
                                state <= PH_EXEC;
                            else
                                cmd_idx <= cmd_idx + 3'd1;
                        end
                    end

                    PH_EXEC: begin
                        cur_lun      <= cmd_lun;
                        cur_lba      <= cmd_lba;
                        rem_blks     <= cmd_cnt;
                        buf_idx      <= 10'd0;
                        is_long      <= 1'b0;
                        is_buf_op    <= 1'b0;
                        is_alt_track <= 1'b0;

                        case (cmd_op)
                            8'h00, // Test Drive Ready
                            8'h01, // Recalibrate
                            8'hE3: // Drive Diagnostic
                            begin
                                if (cmd_lun != 3'd0) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h04; // Drive Not Ready
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= 21'd0;
                                end else begin
                                    status_byte <= 8'h00;
                                    sense_err   <= 8'h00;
                                end
                                state <= PH_STATUS;
                            end

                            8'hE0, // RAM Diagnostic
                            8'hE4: // Controller Internal Diagnostic
                            begin
                                status_byte <= 8'h00;
                                sense_err   <= 8'h00;
                                state       <= PH_STATUS;
                            end

                            8'h03: begin // Request Sense (4 bytes)
                                state <= PH_SENSE_IN;
                            end

                            8'h0D: begin // Read ECC Burst Error Length (1 byte)
                                state <= PH_ECC_IN;
                            end

                            8'h0C: begin // Initialize Drive Characteristics (8 param bytes)
                                state <= PH_INIT_OUT;
                            end

                            8'h0E: begin // Assign Alternate Track (3 param bytes, Xebec 104683D)
                                if (cmd_lun != 3'd0) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h04;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= 21'd0;
                                    state       <= PH_STATUS;
                                end else if (hd_readonly) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h03; // Write Fault
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= cmd_lba;
                                    state       <= PH_STATUS;
                                end else begin
                                    is_alt_track <= 1'b1;
                                    state        <= PH_INIT_OUT;
                                end
                            end

                            8'h04, // Format Drive
                            8'h06, // Format Track
                            8'h07: // Format Bad Track
                            begin
                                if (cmd_lun != 3'd0) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h04;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= 21'd0;
                                end else if (hd_readonly) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h03; // Write Fault
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= cmd_lba;
                                end else begin
                                    status_byte <= 8'h00;
                                    sense_err   <= 8'h00;
                                end
                                state <= PH_STATUS;
                            end

                            8'h05, // Check Track Format
                            8'h0B: // Seek
                            begin
                                if (cmd_lun != 3'd0) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h04;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= 21'd0;
                                end else if (cmd_lba >= hd_sectors) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h21; // Illegal Disk Address
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= cmd_lba;
                                end else begin
                                    status_byte <= 8'h00;
                                    sense_err   <= 8'h00;
                                end
                                state <= PH_STATUS;
                            end

                            8'h08, // Read
                            8'hE5: // Read Long (512 + 4 ECC bytes)
                            begin
                                is_long <= (cmd_op == 8'hE5);
                                if (cmd_lun != 3'd0) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h04;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= 21'd0;
                                    state       <= PH_STATUS;
                                end else if (cmd_lba >= hd_sectors) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h21;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= cmd_lba;
                                    state       <= PH_STATUS;
                                end else begin
                                    sd_lba      <= {11'd0, cmd_lba};
                                    sd_rd       <= 1'b1;
                                    sd_ack_seen <= 1'b0;
                                    state       <= PH_SD_READ;
                                end
                            end

                            8'h0A, // Write
                            8'hE6: // Write Long (512 + 4 ECC bytes)
                            begin
                                is_long <= (cmd_op == 8'hE6);
                                if (cmd_lun != 3'd0) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h04;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= 21'd0;
                                    state       <= PH_STATUS;
                                end else if (hd_readonly) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h03;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= cmd_lba;
                                    state       <= PH_STATUS;
                                end else if (cmd_lba >= hd_sectors) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h21;
                                    sense_lun   <= cmd_lun;
                                    sense_lba   <= cmd_lba;
                                    state       <= PH_STATUS;
                                end else begin
                                    state <= PH_DATA_OUT;
                                end
                            end

                            8'h0F: begin // Write Sector Buffer (512 bytes)
                                is_buf_op <= 1'b1;
                                rem_blks  <= 9'd1;
                                state     <= PH_DATA_OUT;
                            end

                            8'h10: begin // Read Sector Buffer (512 bytes)
                                is_buf_op <= 1'b1;
                                rem_blks  <= 9'd1;
                                state     <= PH_PREFETCH;
                            end

                            default: begin // Invalid Command
                                status_byte <= 8'h02;
                                sense_err   <= 8'h20;
                                sense_lun   <= cmd_lun;
                                sense_lba   <= cmd_lba;
                                state       <= PH_STATUS;
                            end
                        endcase
                    end

                    PH_SD_READ: begin
                        if (sd_ack) begin
                            sd_rd       <= 1'b0;
                            sd_ack_seen <= 1'b1;
                        end else if (sd_ack_seen) begin
                            sd_ack_seen <= 1'b0;
                            buf_idx     <= 10'd0;
                            state       <= PH_PREFETCH;
                        end
                    end

                    PH_PREFETCH: begin
                        // 1-cycle latency so sec_buf_q holds sec_buf[0] before *REQ asserts
                        state <= PH_DATA_IN;
                    end

                    PH_DATA_IN: begin
                        if (norm_rd && (reg_sel == 2'd3)) begin
                            if (buf_idx == xfer_last_idx) begin
                                buf_idx <= 10'd0;
                                if (!is_buf_op && (rem_blks > 9'd1)) begin
                                    if ((cur_lba + 21'd1) >= hd_sectors) begin
                                        status_byte <= 8'h02;
                                        sense_err   <= 8'h21;
                                        sense_lun   <= cur_lun;
                                        sense_lba   <= cur_lba + 21'd1;
                                        state       <= PH_STATUS;
                                    end else begin
                                        cur_lba     <= cur_lba + 21'd1;
                                        rem_blks    <= rem_blks - 9'd1;
                                        sd_lba      <= {11'd0, cur_lba + 21'd1};
                                        sd_rd       <= 1'b1;
                                        sd_ack_seen <= 1'b0;
                                        state       <= PH_SD_READ;
                                    end
                                end else begin
                                    status_byte <= 8'h00;
                                    sense_err   <= 8'h00;
                                    state       <= PH_STATUS;
                                end
                            end else begin
                                buf_idx <= buf_idx + 10'd1;
                            end
                        end
                    end

                    PH_DATA_OUT: begin
                        if (norm_wr && (reg_sel == 2'd3)) begin
                            if (buf_idx == xfer_last_idx) begin
                                buf_idx <= 10'd0;
                                if (is_buf_op) begin
                                    status_byte <= 8'h00;
                                    sense_err   <= 8'h00;
                                    state       <= PH_STATUS;
                                end else begin
                                    sd_lba      <= {11'd0, cur_lba};
                                    sd_wr       <= 1'b1;
                                    sd_ack_seen <= 1'b0;
                                    state       <= PH_SD_WRITE;
                                end
                            end else begin
                                buf_idx <= buf_idx + 10'd1;
                            end
                        end
                    end

                    PH_SD_WRITE: begin
                        if (sd_ack) begin
                            sd_wr       <= 1'b0;
                            sd_ack_seen <= 1'b1;
                        end else if (sd_ack_seen) begin
                            sd_ack_seen <= 1'b0;
                            if (rem_blks > 9'd1) begin
                                if ((cur_lba + 21'd1) >= hd_sectors) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h21;
                                    sense_lun   <= cur_lun;
                                    sense_lba   <= cur_lba + 21'd1;
                                    state       <= PH_STATUS;
                                end else begin
                                    cur_lba  <= cur_lba + 21'd1;
                                    rem_blks <= rem_blks - 9'd1;
                                    buf_idx  <= 10'd0;
                                    state    <= PH_DATA_OUT;
                                end
                            end else begin
                                status_byte <= 8'h00;
                                sense_err   <= 8'h00;
                                state       <= PH_STATUS;
                            end
                        end
                    end

                    PH_SENSE_IN: begin
                        if (norm_rd && (reg_sel == 2'd3)) begin
                            if (buf_idx == 10'd3) begin
                                buf_idx     <= 10'd0;
                                status_byte <= 8'h00;
                                state       <= PH_STATUS;
                            end else begin
                                buf_idx <= buf_idx + 10'd1;
                            end
                        end
                    end

                    PH_INIT_OUT: begin
                        if (norm_wr && (reg_sel == 2'd3)) begin
                            if (buf_idx == (is_alt_track ? 10'd2 : 10'd7)) begin
                                buf_idx <= 10'd0;
                                if (cur_lun != 3'd0) begin
                                    status_byte <= 8'h02;
                                    sense_err   <= 8'h04;
                                    sense_lun   <= cur_lun;
                                    sense_lba   <= 21'd0;
                                end else begin
                                    status_byte <= 8'h00;
                                    sense_err   <= 8'h00;
                                end
                                state <= PH_STATUS;
                            end else begin
                                buf_idx <= buf_idx + 10'd1;
                            end
                        end
                    end

                    PH_ECC_IN: begin
                        if (norm_rd && (reg_sel == 2'd3)) begin
                            status_byte <= 8'h00;
                            state       <= PH_STATUS;
                        end
                    end

                    PH_STATUS: begin
                        if (norm_rd && (reg_sel == 2'd3)) begin
                            state <= PH_MESSAGE;
                        end
                    end

                    PH_MESSAGE: begin
                        if (norm_rd && (reg_sel == 2'd3)) begin
                            state <= PH_IDLE;
                        end
                    end

                    default: state <= PH_IDLE;
                endcase
            end
        end
    end

endmodule
