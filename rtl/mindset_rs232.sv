//============================================================================
//  1984 Mindset Personal Computer - Optional RS-232 Serial Module (Slot 1)
//  INS8250-compatible UART @ 1.500 MHz (ce_6m / 4)
//
//  Matches MAME mindset.cpp (`mindset_rs232_module`):
//    - Slot 1 I/O window: 0x80C0 - 0x80FF (umask16 0x00FF)
//    - Module ID mode (module_id_mode == 1):
//        Reads return 0x73 | (uart_irq ? 0x80 : 0x00)
//    - Active mode (module_id_mode == 0):
//        INS8250 registers 0..7 at offsets +0, +2, ..., +14 (mirrored in 0x40)
//    - Full TX/RX 16x oversampling shift engines, 5-8 bit frames, parity,
//      interrupt prioritization (IIR), modem control/status, and MCR[4] loopback
//============================================================================

`default_nettype none

module mindset_rs232 (
    input  logic       clk,
    input  logic       reset,
    input  logic       ce_6m,

    input  logic       rs232_en,
    input  logic       module_id_mode,

    // Slot 1 host interface (0x80C0 - 0x80FF, reg_addr = io_bus_addr[3:1])
    input  logic       host_rd,         // 1-clk read strobe
    input  logic       host_wr,         // 1-clk write strobe
    input  logic [2:0] reg_addr,
    input  logic [7:0] host_wdata,
    output logic [7:0] host_rdata,

    // Serial pins (connected to MiSTer UART_*)
    input  logic       uart_rxd,
    output logic       uart_txd,
    input  logic       uart_cts,
    output logic       uart_rts,
    input  logic       uart_dsr,
    output logic       uart_dtr,

    output logic       uart_irq
);

    // -------------------------------------------------------------------------
    // 1.500 MHz UART Reference Clock Enable (ce_6m / 4)
    // -------------------------------------------------------------------------
    logic [1:0] div4;
    logic       ce_1m5;

    always_ff @(posedge clk or posedge reset) begin
        if (reset)
            div4 <= 2'd0;
        else if (ce_6m)
            div4 <= div4 + 2'd1;
    end
    assign ce_1m5 = ce_6m && (div4 == 2'd3);

    // -------------------------------------------------------------------------
    // INS8250 Registers
    // -------------------------------------------------------------------------
    logic [7:0] rbr;
    logic [7:0] thr;
    logic [7:0] dll;
    logic [7:0] dlm;
    logic [3:0] ier;        // [3]=EDSSI, [2]=ELSI, [1]=ETBEI, [0]=ERBFI
    logic [7:0] lcr;        // [7]=DLAB, [6]=SBRK, [5]=SP, [4]=EPS, [3]=PEN, [2]=STB, [1:0]=WLS
    logic [4:0] mcr;        // [4]=LOOP, [3]=OUT2, [2]=OUT1, [1]=RTS, [0]=DTR
    logic [7:0] scr;

    // LSR status bits
    logic       lsr_dr;
    logic       lsr_oe;
    logic       lsr_pe;
    logic       lsr_fe;
    logic       lsr_bi;
    logic       lsr_thre;
    logic       lsr_temt;

    // MSR delta & sampled status bits
    logic       msr_dcts, msr_ddsr, msr_teri, msr_ddcd;
    logic       cts_prev, dsr_prev, ri_prev,  dcd_prev;

    // Loopback-aware modem status inputs
    logic       cts_eff, dsr_eff, ri_eff, dcd_eff;
    assign cts_eff = mcr[4] ? mcr[1] : uart_cts;
    assign dsr_eff = mcr[4] ? mcr[0] : uart_dsr;
    assign ri_eff  = mcr[4] ? mcr[2] : 1'b0;
    assign dcd_eff = mcr[4] ? mcr[3] : 1'b0;

    // External modem outputs (forced inactive in loopback mode per INS8250 spec)
    assign uart_dtr = mcr[4] ? 1'b0 : mcr[0];
    assign uart_rts = mcr[4] ? 1'b0 : mcr[1];

    // -------------------------------------------------------------------------
    // Baud-Rate Generator (16x bit clock)
    // -------------------------------------------------------------------------
    logic [15:0] baud_cnt;
    logic [15:0] baud_div;
    logic        baud16_tick;

    assign baud_div = ({dlm, dll} == 16'd0) ? 16'd1 : {dlm, dll};

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            baud_cnt <= 16'd1;
        end else if (ce_1m5) begin
            if (baud_cnt <= 16'd1)
                baud_cnt <= baud_div;
            else
                baud_cnt <= baud_cnt - 16'd1;
        end
    end

    assign baud16_tick = ce_1m5 && (baud_cnt <= 16'd1);

    // -------------------------------------------------------------------------
    // Interrupt Priority & IIR
    // -------------------------------------------------------------------------
    logic thre_int_pend;
    logic int_rls, int_rda, int_thre, int_ms;
    logic [7:0] iir_val;

    assign int_rls  = ier[2] && (lsr_oe || lsr_pe || lsr_fe || lsr_bi);
    assign int_rda  = ier[0] && lsr_dr;
    assign int_thre = ier[1] && thre_int_pend;
    assign int_ms   = ier[3] && (msr_dcts || msr_ddsr || msr_teri || msr_ddcd);

    always_comb begin
        if (int_rls)
            iir_val = 8'h06;
        else if (int_rda)
            iir_val = 8'h04;
        else if (int_thre)
            iir_val = 8'h02;
        else if (int_ms)
            iir_val = 8'h00;
        else
            iir_val = 8'h01;
    end

    assign uart_irq = rs232_en && !iir_val[0];

    // -------------------------------------------------------------------------
    // TX & RX 16x Oversampled Shift Engines
    // -------------------------------------------------------------------------
    typedef enum logic [2:0] {
        SER_IDLE   = 3'd0,
        SER_START  = 3'd1,
        SER_DATA   = 3'd2,
        SER_PARITY = 3'd3,
        SER_STOP   = 3'd4
    } ser_state_t;

    ser_state_t tx_state;
    logic [3:0] tx_tick;
    logic [2:0] tx_bit_idx;
    logic [7:0] tx_shift;
    logic       tx_par;
    logic       tx_line;
    logic       tx_internal;

    assign tx_internal = lcr[6] ? 1'b0 : tx_line; // LCR[6] = Set Break
    assign uart_txd    = mcr[4] ? 1'b1 : tx_internal;

    ser_state_t rx_state;
    logic [3:0] rx_tick;
    logic [2:0] rx_bit_idx;
    logic [7:0] rx_shift;
    logic       rx_par;
    logic       rx_sync1, rx_sync2;
    logic       rx_in;
    logic       rx_prev;

    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            rx_sync1 <= 1'b1;
            rx_sync2 <= 1'b1;
        end else begin
            rx_sync1 <= uart_rxd;
            rx_sync2 <= rx_sync1;
        end
    end

    assign rx_in = mcr[4] ? tx_internal : rx_sync2;

    // Word length mask & last bit index (5..8 bits -> last index 4..7)
    logic [2:0] wls_last;
    assign wls_last = {1'b1, lcr[1:0]}; // 00->4(5b), 01->5(6b), 10->6(7b), 11->7(8b)

    // Active host strobes (only when enabled and not in module_id_mode)
    logic active_rd, active_wr;
    assign active_rd = rs232_en && !module_id_mode && host_rd;
    assign active_wr = rs232_en && !module_id_mode && host_wr;

    // Combinational Host Readback
    logic [7:0] uart_rdata;
    always_comb begin
        case (reg_addr)
            3'd0: uart_rdata = lcr[7] ? dll : rbr;
            3'd1: uart_rdata = lcr[7] ? dlm : {4'b0000, ier};
            3'd2: uart_rdata = iir_val;
            3'd3: uart_rdata = lcr;
            3'd4: uart_rdata = {3'b000, mcr};
            3'd5: uart_rdata = {1'b0, lsr_temt, lsr_thre, lsr_bi, lsr_fe, lsr_pe, lsr_oe, lsr_dr};
            3'd6: uart_rdata = {dcd_eff, ri_eff, dsr_eff, cts_eff, msr_ddcd, msr_teri, msr_ddsr, msr_dcts};
            3'd7: uart_rdata = scr;
        endcase
    end

    always_comb begin
        if (!rs232_en)
            host_rdata = 8'h00;
        else if (module_id_mode)
            host_rdata = 8'h73 | (uart_irq ? 8'h80 : 8'h00);
        else
            host_rdata = uart_rdata;
    end

    // -------------------------------------------------------------------------
    // Main Sequential Logic
    // -------------------------------------------------------------------------
    always_ff @(posedge clk or posedge reset) begin
        if (reset) begin
            rbr           <= 8'h00;
            thr           <= 8'h00;
            dll           <= 8'h01;
            dlm           <= 8'h00;
            ier           <= 4'h0;
            lcr           <= 8'h03;     // 8N1 default
            mcr           <= 5'h00;
            scr           <= 8'h00;
            lsr_dr        <= 1'b0;
            lsr_oe        <= 1'b0;
            lsr_pe        <= 1'b0;
            lsr_fe        <= 1'b0;
            lsr_bi        <= 1'b0;
            lsr_thre      <= 1'b1;
            lsr_temt      <= 1'b1;
            thre_int_pend <= 1'b1;
            msr_dcts      <= 1'b0;
            msr_ddsr      <= 1'b0;
            msr_teri      <= 1'b0;
            msr_ddcd      <= 1'b0;
            cts_prev      <= 1'b0;
            dsr_prev      <= 1'b0;
            ri_prev       <= 1'b0;
            dcd_prev      <= 1'b0;
            tx_state      <= SER_IDLE;
            tx_tick       <= 4'd0;
            tx_bit_idx    <= 3'd0;
            tx_shift      <= 8'h00;
            tx_par        <= 1'b0;
            tx_line       <= 1'b1;
            rx_state      <= SER_IDLE;
            rx_tick       <= 4'd0;
            rx_bit_idx    <= 3'd0;
            rx_shift      <= 8'h00;
            rx_par        <= 1'b0;
            rx_prev       <= 1'b1;
        end else begin
            // Modem status change detection
            cts_prev <= cts_eff;
            dsr_prev <= dsr_eff;
            ri_prev  <= ri_eff;
            dcd_prev <= dcd_eff;
            if (cts_eff != cts_prev) msr_dcts <= 1'b1;
            if (dsr_eff != dsr_prev) msr_ddsr <= 1'b1;
            if (ri_prev && !ri_eff)  msr_teri <= 1'b1;
            if (dcd_eff != dcd_prev) msr_ddcd <= 1'b1;

            // Host Read Side Effects
            if (active_rd) begin
                case (reg_addr)
                    3'd0: if (!lcr[7]) lsr_dr <= 1'b0;
                    3'd2: if (iir_val == 8'h02) thre_int_pend <= 1'b0;
                    3'd5: begin
                        lsr_oe <= 1'b0;
                        lsr_pe <= 1'b0;
                        lsr_fe <= 1'b0;
                        lsr_bi <= 1'b0;
                    end
                    3'd6: begin
                        msr_dcts <= 1'b0;
                        msr_ddsr <= 1'b0;
                        msr_teri <= 1'b0;
                        msr_ddcd <= 1'b0;
                    end
                    default: ;
                endcase
            end

            // Host Register Writes
            if (active_wr) begin
                case (reg_addr)
                    3'd0: begin
                        if (lcr[7]) begin
                            dll <= host_wdata;
                        end else begin
                            thr           <= host_wdata;
                            lsr_thre      <= 1'b0;
                            lsr_temt      <= 1'b0;
                            thre_int_pend <= 1'b0;
                        end
                    end
                    3'd1: begin
                        if (lcr[7]) begin
                            dlm <= host_wdata;
                        end else begin
                            ier <= host_wdata[3:0];
                            // Enabling ETBEI while THR is already empty re-arms THRE IRQ
                            if (host_wdata[1] && lsr_thre)
                                thre_int_pend <= 1'b1;
                        end
                    end
                    3'd3: lcr <= host_wdata;
                    3'd4: mcr <= host_wdata[4:0];
                    3'd7: scr <= host_wdata;
                    default: ;
                endcase
            end

            // -----------------------------------------------------------------
            // TX Shift Engine (16x baud16_tick)
            // -----------------------------------------------------------------
            if (baud16_tick) begin
                case (tx_state)
                    SER_IDLE: begin
                        tx_line <= 1'b1;
                        if (!lsr_thre) begin
                            tx_shift      <= thr;
                            lsr_thre      <= 1'b1;
                            thre_int_pend <= 1'b1;
                            tx_line       <= 1'b0; // Start bit
                            tx_tick       <= 4'd0;
                            tx_bit_idx    <= 3'd0;
                            tx_par        <= ~lcr[4]; // Odd parity seed = 1, Even = 0
                            tx_state      <= SER_START;
                        end else begin
                            lsr_temt <= 1'b1;
                        end
                    end

                    SER_START: begin
                        if (tx_tick == 4'd15) begin
                            tx_tick  <= 4'd0;
                            tx_line  <= tx_shift[0];
                            tx_par   <= tx_par ^ tx_shift[0];
                            tx_shift <= {1'b0, tx_shift[7:1]};
                            tx_state <= SER_DATA;
                        end else begin
                            tx_tick <= tx_tick + 4'd1;
                        end
                    end

                    SER_DATA: begin
                        if (tx_tick == 4'd15) begin
                            tx_tick <= 4'd0;
                            if (tx_bit_idx == wls_last) begin
                                if (lcr[3]) begin
                                    tx_line  <= lcr[5] ? ~lcr[4] : tx_par;
                                    tx_state <= SER_PARITY;
                                end else begin
                                    tx_line  <= 1'b1; // Stop bit
                                    tx_state <= SER_STOP;
                                end
                            end else begin
                                tx_bit_idx <= tx_bit_idx + 3'd1;
                                tx_line    <= tx_shift[0];
                                tx_par     <= tx_par ^ tx_shift[0];
                                tx_shift   <= {1'b0, tx_shift[7:1]};
                            end
                        end else begin
                            tx_tick <= tx_tick + 4'd1;
                        end
                    end

                    SER_PARITY: begin
                        if (tx_tick == 4'd15) begin
                            tx_tick  <= 4'd0;
                            tx_line  <= 1'b1; // Stop bit
                            tx_state <= SER_STOP;
                        end else begin
                            tx_tick <= tx_tick + 4'd1;
                        end
                    end

                    SER_STOP: begin
                        if (tx_tick == 4'd15) begin
                            tx_tick <= 4'd0;
                            if (!lsr_thre) begin
                                tx_shift      <= thr;
                                lsr_thre      <= 1'b1;
                                thre_int_pend <= 1'b1;
                                tx_line       <= 1'b0;
                                tx_bit_idx    <= 3'd0;
                                tx_par        <= ~lcr[4];
                                tx_state      <= SER_START;
                            end else begin
                                lsr_temt <= 1'b1;
                                tx_state <= SER_IDLE;
                            end
                        end else begin
                            tx_tick <= tx_tick + 4'd1;
                        end
                    end

                    default: tx_state <= SER_IDLE;
                endcase

                // -------------------------------------------------------------
                // RX Shift Engine (16x baud16_tick)
                // -------------------------------------------------------------
                rx_prev <= rx_in;
                case (rx_state)
                    SER_IDLE: begin
                        if (rx_prev && !rx_in) begin
                            rx_tick  <= 4'd0;
                            rx_state <= SER_START;
                        end
                    end

                    SER_START: begin
                        if (rx_tick == 4'd7) begin
                            if (!rx_in) begin
                                rx_tick    <= 4'd0;
                                rx_bit_idx <= 3'd0;
                                rx_shift   <= 8'h00;
                                rx_par     <= ~lcr[4];
                                rx_state   <= SER_DATA;
                            end else begin
                                rx_state <= SER_IDLE; // False start glitch
                            end
                        end else begin
                            rx_tick <= rx_tick + 4'd1;
                        end
                    end

                    SER_DATA: begin
                        if (rx_tick == 4'd15) begin
                            logic [7:0] next_rx;
                            next_rx = rx_shift;
                            next_rx[rx_bit_idx] = rx_in;
                            rx_shift <= next_rx;
                            rx_par   <= rx_par ^ rx_in;
                            rx_tick  <= 4'd0;
                            if (rx_bit_idx == wls_last)
                                rx_state <= lcr[3] ? SER_PARITY : SER_STOP;
                            else
                                rx_bit_idx <= rx_bit_idx + 3'd1;
                        end else begin
                            rx_tick <= rx_tick + 4'd1;
                        end
                    end

                    SER_PARITY: begin
                        if (rx_tick == 4'd15) begin
                            logic exp_par;
                            exp_par = lcr[5] ? ~lcr[4] : rx_par;
                            if (rx_in != exp_par)
                                lsr_pe <= 1'b1;
                            rx_tick  <= 4'd0;
                            rx_state <= SER_STOP;
                        end else begin
                            rx_tick <= rx_tick + 4'd1;
                        end
                    end

                    SER_STOP: begin
                        if (rx_tick == 4'd15) begin
                            rbr    <= rx_shift;
                            if (lsr_dr)
                                lsr_oe <= 1'b1;
                            lsr_dr <= 1'b1;
                            if (!rx_in) begin
                                if (rx_shift == 8'h00)
                                    lsr_bi <= 1'b1;
                                else
                                    lsr_fe <= 1'b1;
                            end
                            rx_state <= SER_IDLE;
                        end else begin
                            rx_tick <= rx_tick + 4'd1;
                        end
                    end

                    default: rx_state <= SER_IDLE;
                endcase
            end
        end
    end

endmodule
