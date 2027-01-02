//============================================================================
//  1984 Mindset Personal Computer - CompactFlash Module (Slot 4)
//
//  Not a historical module: it gives the Mindset version of XTIDE Universal
//  BIOS (https://github.com/thePublicer/XTIDE_Mindset, loaded as a cartridge)
//  a card to boot from. Same behavior as `--cf` in Mindset_Rust (ide.rs).
//
//  Slot 4 I/O window: 0x8180 - 0x81BF, even ports only, reg_addr = A5..A1:
//    - Module ID mode: reads return 0x9D (ID 0x1D); writes are ignored (the
//      BIOS writes FFh to every slot before it reads the ID)
//    - Normal mode, the registers of an XT-CF card (ATA registers, 2 apart):
//        +0x00 data (8 bits)         +0x08 cylinder low  / LBA 15..8
//        +0x02 error / features      +0x0A cylinder high / LBA 23..16
//        +0x04 sector count          +0x0C drive, head   / LBA 27..24
//        +0x06 sector / LBA 7..0     +0x0E status / command
//        +0x1C alternate status / device control
//
//  The card is the only drive (master), PIO without interrupts or DMA. Like
//  a real one it starts in 16-bit mode, where this 8-bit bus loses every
//  other byte, until SET FEATURES 01h.
//============================================================================

`default_nettype none

module mindset_cf (
    input  logic        clk,
    input  logic        reset,

    input  logic        cf_en,
    input  logic        module_id_mode,

    // Slot 4 host interface (0x8180 - 0x81BF, reg_addr = io_bus_addr[5:1])
    input  logic        host_rd,        // 1-clk read strobe
    input  logic        host_wr,        // 1-clk write strobe
    input  logic [4:0]  reg_addr,
    input  logic [7:0]  host_wdata,
    output logic [7:0]  host_rdata,

    // MiSTer hps_io virtual drive (512-byte sectors, BLKSZ=2)
    input  logic        img_mounted,
    input  logic        img_readonly,
    /* verilator lint_off UNUSEDSIGNAL */
    input  logic [63:0] img_size,
    /* verilator lint_on UNUSEDSIGNAL */
    output logic [31:0] sd_lba,
    output logic        sd_rd,
    output logic        sd_wr,
    input  logic        sd_ack,
    input  logic [8:0]  sd_buff_addr,
    input  logic [7:0]  sd_buff_dout,
    output logic [7:0]  sd_buff_din,
    input  logic        sd_buff_wr,

    output logic        led_cf
);

    localparam logic [7:0] MODULE_ID = 8'h9D;
    localparam logic [7:0] ERR_ABRT  = 8'h04;
    localparam logic [7:0] ERR_IDNF  = 8'h10;

    // -------------------------------------------------------------------------
    // The card in the socket. It stays in over a reset: hps_io tells only once.
    // -------------------------------------------------------------------------
    logic        present;
    logic        readonly;
    logic [27:0] sectors;      // LBA28 limit, 128 GB

    always @(posedge clk) begin
        if (img_mounted) begin
            present  <= (img_size[63:9] != 55'd0);
            readonly <= img_readonly;
            sectors  <= (img_size[63:37] != 27'd0) ? 28'hFFF_FFFF : img_size[36:9];
        end
    end

    logic active, rd, wr;
    assign active = cf_en && present;
    assign rd     = active && !module_id_mode && host_rd;
    assign wr     = active && !module_id_mode && host_wr;

    // -------------------------------------------------------------------------
    // SD transfers. Not reset with the core: a request that hps_io has seen
    // will be answered, and the answer must not be taken for the next one's.
    // -------------------------------------------------------------------------
    logic        sd_busy;
    logic        sd_ack_seen;
    logic        rd_req;
    logic        wr_req;
    logic [27:0] req_lba;
    logic        new_card;
    logic        sd_go;
    logic        sd_go_wr;
    logic [27:0] lba;

    // Power-up values, for what a reset must leave alone
    initial begin
        present     = 1'b0;
        readonly    = 1'b0;
        sectors     = 28'd0;
        sd_busy     = 1'b0;
        sd_ack_seen = 1'b0;
        rd_req      = 1'b0;
        wr_req      = 1'b0;
        req_lba     = 28'd0;
        new_card    = 1'b0;
    end

    assign sd_rd  = rd_req;
    assign sd_wr  = wr_req;
    assign sd_lba = {4'd0, req_lba};

    always @(posedge clk) begin
        if (sd_go) begin
            sd_busy     <= 1'b1;
            sd_ack_seen <= 1'b0;
            req_lba     <= lba;
            rd_req      <= !sd_go_wr;
            wr_req      <= sd_go_wr;
        end else if (sd_busy) begin
            if (sd_ack) begin
                rd_req      <= 1'b0;
                wr_req      <= 1'b0;
                sd_ack_seen <= 1'b1;
            end else if (sd_ack_seen) begin
                sd_busy <= 1'b0;
            end
        end
    end

    // -------------------------------------------------------------------------
    // ATA registers and state
    // -------------------------------------------------------------------------
    typedef enum logic [3:0] {
        S_INIT,         // after reset or a card change: geometry of the card
        S_DIV,          // cylinders = sectors / (heads * sectors per track)
        S_IDLE,
        S_EXEC,
        S_ADDR,
        S_RANGE,
        S_SD_REQ,
        S_SD_WAIT,
        S_PREFETCH,
        S_DATA_IN,
        S_DATA_OUT
    } cf_state_t;

    cf_state_t   state;
    logic [7:0]  features, count, r_sec, r_cyll, r_cylh, r_dev, error, cmd;
    logic        failed, srst, eight_bit, multiple;
    logic [4:0]  heads;             // translation, set by command 91h
    logic [7:0]  spt;
    logic [8:0]  left;              // sectors still to transfer
    logic [8:0]  pos;
    logic        writing, ident;
    logic [8:0]  n_sectors;
    assign n_sectors = (count == 8'd0) ? 9'd256 : {1'b0, count};

    logic slave, lba_mode;
    assign slave    = r_dev[4];
    assign lba_mode = r_dev[6];

    logic busy, drq;
    assign drq    = (state == S_DATA_IN) || (state == S_DATA_OUT);
    assign busy   = srst || !(drq || state == S_IDLE);
    assign led_cf = active && (sd_busy || drq);

    // Address: LBA, or cylinder/head/sector in the current translation
    logic [11:0] cyl_size;          // heads * spt (at most 16 * 255)
    logic [27:0] chs_cyl;
    logic [11:0] chs_head;
    logic        chs_ok;
    always_ff @(posedge clk) begin
        cyl_size <= {7'd0, heads} * {4'd0, spt};
        chs_cyl  <= {12'd0, r_cylh, r_cyll} * {16'd0, cyl_size};
        chs_head <= {8'd0, r_dev[3:0]} * {4'd0, spt};
        chs_ok   <= (r_sec != 8'd0) && (r_sec <= spt) && ({1'b0, r_dev[3:0]} < heads);
    end

    // Cylinders by long division, one bit per clock
    logic [27:0] div_n, div_q;
    logic [11:0] div_r;             // remainder, always below the divisor
    logic [12:0] div_sub;
    logic [4:0]  div_i;
    logic        first;             // the card's own geometry, else command 91h
    logic [13:0] own_cyls;
    logic [15:0] cyls;
    logic [27:0] capacity;
    logic [11:0] div_d;
    assign div_d   = (cyl_size == 12'd0) ? 12'd1 : cyl_size;
    assign div_sub = {div_r, div_n[27]} - {1'b0, div_d};
    always_ff @(posedge clk)
        capacity <= {12'd0, cyls} * {16'd0, cyl_size};

    // -------------------------------------------------------------------------
    // Sector buffer
    // -------------------------------------------------------------------------
    logic [7:0] sec_buf [0:511];
    logic [7:0] sec_buf_q;
    logic [8:0] step, next_pos, buf_addr;
    logic       data_rd, data_wr, last_byte;

    assign step      = eight_bit ? 9'd1 : 9'd2;
    assign next_pos  = pos + step;
    assign last_byte = (next_pos < pos);        // wrapped around 512
    assign data_rd   = rd && !busy && !slave && (state == S_DATA_IN)  && (reg_addr == 5'h00);
    assign data_wr   = wr && !busy && !slave && (state == S_DATA_OUT) && (reg_addr == 5'h00);
    assign buf_addr  = data_rd ? next_pos : pos;

    always_ff @(posedge clk) begin
        if (sd_ack && sd_buff_wr)
            sec_buf[sd_buff_addr] <= sd_buff_dout;
        else if (data_wr)
            sec_buf[pos] <= host_wdata;

        sec_buf_q   <= sec_buf[buf_addr];
        sd_buff_din <= sec_buf[sd_buff_addr];
    end

    // -------------------------------------------------------------------------
    // IDENTIFY DEVICE
    // -------------------------------------------------------------------------
    localparam logic [159:0] TXT_SERIAL = {"1984", {16{8'h20}}};
    localparam logic [63:0]  TXT_FIRMW  = "1.0     ";
    localparam logic [319:0] TXT_MODEL  = {"MINDSET CF MODULE", {23{8'h20}}};

    logic [15:0] id_word;
    logic [7:0]  id_q;
    logic [7:0]  id_n;
    assign id_n = buf_addr[8:1];
    always_comb begin
        id_word = 16'h0000;
        if (id_n >= 8'd10 && id_n < 8'd20)
            id_word = TXT_SERIAL[(8'd19 - id_n) * 16 +: 16];
        else if (id_n >= 8'd23 && id_n < 8'd27)
            id_word = TXT_FIRMW[(8'd26 - id_n) * 16 +: 16];
        else if (id_n >= 8'd27 && id_n < 8'd47)
            id_word = TXT_MODEL[(9'd46 - {1'b0, id_n}) * 16 +: 16];
        else case (id_n)
            8'd0:    id_word = 16'h848A;            // CompactFlash
            8'd1:    id_word = {2'd0, own_cyls};
            8'd3:    id_word = 16'd16;
            8'd6:    id_word = 16'd63;
            8'd7:    id_word = {4'd0, sectors[27:16]};
            8'd8:    id_word = sectors[15:0];
            8'd47:   id_word = 16'h8001;            // READ/WRITE MULTIPLE: 1 sector
            8'd49:   id_word = 16'h0200;            // LBA
            8'd51:   id_word = 16'h0200;
            8'd53:   id_word = 16'h0001;
            8'd54:   id_word = cyls;
            8'd55:   id_word = {11'd0, heads};
            8'd56:   id_word = {8'd0, spt};
            8'd57:   id_word = capacity[15:0];
            8'd58:   id_word = {4'd0, capacity[27:16]};
            8'd59:   id_word = {7'd0, multiple, 7'd0, multiple};
            8'd60:   id_word = sectors[15:0];
            8'd61:   id_word = {4'd0, sectors[27:16]};
            default: ;
        endcase
    end
    always_ff @(posedge clk)
        id_q <= buf_addr[0] ? id_word[15:8] : id_word[7:0];

    // -------------------------------------------------------------------------
    // Register reads
    // -------------------------------------------------------------------------
    logic [7:0] status;
    always_comb begin
        if (slave)
            status = 8'h00;                         // nobody there
        else if (busy)
            status = 8'h80;                         // BSY
        else                                        // DRDY, DSC, DRQ, ERR
            status = {4'b0101, drq, 2'b00, failed};

        if (!active)
            host_rdata = 8'h00;
        else if (module_id_mode)
            host_rdata = MODULE_ID;
        else case (reg_addr)
            5'h00:   host_rdata = (busy || slave || state != S_DATA_IN) ? 8'hFF :
                                  ident ? id_q : sec_buf_q;
            5'h01:   host_rdata = error;
            5'h02:   host_rdata = count;
            5'h03:   host_rdata = r_sec;
            5'h04:   host_rdata = r_cyll;
            5'h05:   host_rdata = r_cylh;
            5'h06:   host_rdata = r_dev | 8'hA0;
            5'h07,
            5'h0E:   host_rdata = status;
            default: host_rdata = 8'hFF;
        endcase
    end

    // -------------------------------------------------------------------------
    // Commands
    // -------------------------------------------------------------------------
    assign sd_go    = (state == S_SD_REQ) && !sd_busy && !img_mounted;
    assign sd_go_wr = writing;

    always @(posedge clk) begin
        if (img_mounted)          new_card <= 1'b1;
        else if (state == S_INIT) new_card <= 1'b0;
    end

    logic srst_end;
    assign srst_end = wr && (reg_addr == 5'h0E) && srst && !host_wdata[2];

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            state     <= S_INIT;
            srst      <= 1'b0;
            features  <= 8'd0;
            count     <= 8'd1;
            r_sec     <= 8'd1;
            r_cyll    <= 8'd0;
            r_cylh    <= 8'd0;
            r_dev     <= 8'd0;
            error     <= 8'd1;
            cmd       <= 8'd0;
            failed    <= 1'b0;
            eight_bit <= 1'b0;
            multiple  <= 1'b0;
            heads     <= 5'd16;
            spt       <= 8'd63;
            left      <= 9'd0;
            pos       <= 9'd0;
            lba       <= 28'd0;
            writing   <= 1'b0;
            ident     <= 1'b0;
            first     <= 1'b1;
            div_n     <= 28'd0;
            div_q     <= 28'd0;
            div_r     <= 12'd0;
            div_i     <= 5'd0;
            own_cyls  <= 14'd1;
            cyls      <= 16'd0;
        end else if (srst_end || new_card) begin
            // Software reset, or another card: back to the state after power-on
            state     <= S_INIT;
            srst      <= 1'b0;
            features  <= 8'd0;
            count     <= 8'd1;
            r_sec     <= 8'd1;
            r_cyll    <= 8'd0;
            r_cylh    <= 8'd0;
            r_dev     <= 8'd0;
            error     <= 8'd1;
            failed    <= 1'b0;
            eight_bit <= 1'b0;
            multiple  <= 1'b0;
            heads     <= 5'd16;
            spt       <= 8'd63;
            first     <= 1'b1;
        end else begin
            if (wr && reg_addr == 5'h0E)
                srst <= host_wdata[2];

            if (wr && !busy) begin      // a busy card ignores its registers
                case (reg_addr)
                    5'h01:   features <= host_wdata;
                    5'h02:   count    <= host_wdata;
                    5'h03:   r_sec    <= host_wdata;
                    5'h04:   r_cyll   <= host_wdata;
                    5'h05:   r_cylh   <= host_wdata;
                    5'h06:   r_dev    <= host_wdata;
                    default: ;
                endcase
            end

            case (state)
                S_INIT: begin
                    // cyl_size follows heads and spt one clock later
                    div_n <= sectors;
                    div_r <= 12'd0;
                    div_i <= 5'd0;
                    state <= S_DIV;
                end

                S_DIV: begin
                    div_i <= div_i + 5'd1;
                    if (div_i < 5'd28) begin
                        div_r <= div_sub[12] ? {div_r[10:0], div_n[27]} : div_sub[11:0];
                        div_q <= {div_q[26:0], !div_sub[12]};
                        div_n <= {div_n[26:0], 1'b0};
                    end else if (div_i == 5'd28) begin
                        cyls <= (div_q[27:16] != 12'd0) ? 16'hFFFF : div_q[15:0];
                        if (first)
                            own_cyls <= (div_q == 28'd0)     ? 14'd1     :
                                        (div_q > 28'd16383)  ? 14'd16383 : div_q[13:0];
                    end else begin
                        first <= 1'b0;
                        state <= S_IDLE;
                    end
                end

                S_EXEC: begin
                    state <= S_IDLE;
                    casez (cmd)
                        8'b0001_????,               // recalibrate
                        8'hE0, 8'hE1, 8'hE2, 8'hE3, // power management
                        8'hE7: ;                    // flush cache
                        8'h20, 8'h21,               // read, verify, write
                        8'h40, 8'h41,
                        8'b0111_????:               // seek
                            state <= S_ADDR;
                        8'h30, 8'h31:
                            if (readonly) begin
                                error  <= ERR_ABRT;
                                failed <= 1'b1;
                            end else
                                state <= S_ADDR;
                        8'hC4:
                            if (!multiple) begin
                                error  <= ERR_ABRT;
                                failed <= 1'b1;
                            end else
                                state <= S_ADDR;
                        8'hC5:
                            if (!multiple || readonly) begin
                                error  <= ERR_ABRT;
                                failed <= 1'b1;
                            end else
                                state <= S_ADDR;
                        8'h90:
                            error <= 8'd1;
                        8'h91: begin
                            heads <= {1'b0, r_dev[3:0]} + 5'd1;
                            spt   <= count;
                            state <= S_INIT;
                        end
                        8'hC6:
                            if (count > 8'd1) begin
                                error  <= ERR_ABRT;
                                failed <= 1'b1;
                            end else
                                multiple <= count[0];
                        8'hEC: begin
                            ident <= 1'b1;
                            left  <= 9'd1;
                            state <= S_PREFETCH;
                        end
                        8'hEF:
                            case (features)
                                8'h01: eight_bit <= 1'b1;
                                8'h81: eight_bit <= 1'b0;
                                8'h02, 8'h82, 8'h55, 8'hAA, 8'h66, 8'hCC: ;
                                8'h03:
                                    if (count >= 8'h10) begin
                                        error  <= ERR_ABRT;
                                        failed <= 1'b1;
                                    end
                                default: begin
                                    error  <= ERR_ABRT;
                                    failed <= 1'b1;
                                end
                            endcase
                        default: begin
                            error  <= ERR_ABRT;
                            failed <= 1'b1;
                        end
                    endcase
                end

                S_ADDR: begin
                    lba   <= lba_mode ? {r_dev[3:0], r_cylh, r_cyll, r_sec}
                                      : chs_cyl + {16'd0, chs_head} + {20'd0, r_sec} - 28'd1;
                    left  <= (cmd[7:4] == 4'h7) ? 9'd1 : n_sectors;
                    state <= S_RANGE;
                end

                S_RANGE: begin
                    // The whole command fails before any data
                    if ((!lba_mode && !chs_ok) ||
                        ({1'b0, lba} + {20'd0, left} > {1'b0, sectors})) begin
                        error  <= ERR_IDNF;
                        failed <= 1'b1;
                        state  <= S_IDLE;
                    end else if (cmd[7:4] == 4'h7 || cmd[7:4] == 4'h4) begin
                        state <= S_IDLE;            // seek, verify
                    end else if (cmd[7:4] == 4'h3 || cmd == 8'hC5) begin
                        writing <= 1'b1;
                        state   <= S_DATA_OUT;
                    end else begin
                        writing <= 1'b0;
                        state   <= S_SD_REQ;
                    end
                end

                S_SD_REQ:
                    if (sd_go) state <= S_SD_WAIT;

                S_SD_WAIT:
                    if (!sd_busy) begin
                        if (!writing)
                            state <= S_PREFETCH;
                        else begin
                            lba   <= lba + 28'd1;
                            left  <= left - 9'd1;
                            state <= (left == 9'd1) ? S_IDLE : S_DATA_OUT;
                        end
                    end

                S_PREFETCH:                         // the first byte reaches sec_buf_q
                    state <= S_DATA_IN;

                S_DATA_IN:
                    if (data_rd) begin
                        pos <= next_pos;
                        if (last_byte) begin
                            pos   <= 9'd0;
                            lba   <= lba + 28'd1;
                            left  <= left - 9'd1;
                            state <= (left == 9'd1) ? S_IDLE : S_SD_REQ;
                        end
                    end

                S_DATA_OUT:
                    if (data_wr) begin
                        pos <= next_pos;
                        if (last_byte) begin
                            pos   <= 9'd0;
                            state <= S_SD_REQ;
                        end
                    end

                default: ;
            endcase

            // A new command ends one whose data was not all transferred
            if (wr && !busy && !slave && reg_addr == 5'h07) begin
                cmd    <= host_wdata;
                error  <= 8'd0;
                failed <= 1'b0;
                ident  <= 1'b0;
                pos    <= 9'd0;
                state  <= S_EXEC;
            end
        end
    end

endmodule
