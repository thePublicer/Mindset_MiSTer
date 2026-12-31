//============================================================================
//  Intel MCS-48 (i8749) / UPI-41A (i8042) Microcontroller Core
//  1984 Mindset Personal Computer - MiSTer FPGA Core
//
//  Parameterized pure SystemVerilog implementation matching MAME mcs48.cpp:
//    IS_UPI41 = 0 : Intel 8749 (2 KB ROM, 128 B RAM, SEL MB0/MB1, BUS port)
//    IS_UPI41 = 1 : Intel 8042 (2 KB ROM, 128 B RAM, UPI-41 host DBB/STS)
//
//  Cycle timing:
//    - Exact 15 input clock enables (`ce`) per machine cycle
//    - Exact 1-cycle and 2-cycle instruction timings
//    - Exact 2-cycle interrupt dispatch (0x003 external/IBF, 0x007 timer)
//    - 8-bit Timer/Counter with /32 prescaler and T1 falling-edge counter
//============================================================================

`default_nettype none

module mcs48_upi41 #(
    parameter int IS_UPI41 = 0
) (
    input  logic        clk,
    input  logic        reset,
    input  logic        ce,             // MCU crystal clock enable (6, 7.159 or 12 MHz)

    // 2 KB internal program ROM loader (active while reset or anytime)
    input  logic        rom_wr,
    input  logic [10:0] rom_addr,
    input  logic [7:0]  rom_wdata,

    // Quasi-bidirectional Ports P1, P2, and MCS-48 BUS
    input  logic [7:0]  p1_in,
    output logic [7:0]  p1_out,
    output logic        p1_wr_pulse,

    input  logic [7:0]  p2_in,
    output logic [7:0]  p2_out,
    output logic        p2_wr_pulse,

    input  logic [7:0]  bus_in,
    output logic [7:0]  bus_out,
    output logic        bus_rd_pulse,   // Asserted 1 clk on INS A, BUS

    // Test pins & external IRQ (active-high internal request; MCS-48 only)
    input  logic        t0_in,
    input  logic        t1_in,
    input  logic        irq_in,

    // UPI-41A Host Bus interface (used when IS_UPI41 == 1)
    input  logic        host_rd,        // 1-clk read strobe
    input  logic        host_wr,        // 1-clk write strobe
    input  logic        host_a0,        // 0 = DATA (DBBO/DBBI), 1 = STATUS/CMD
    input  logic [7:0]  host_wdata,
    output logic [7:0]  host_rdata,

    // Optional external RAM access port (System MCU battery-backed NVRAM/RTC)
    input  logic        ext_ram_wr,
    input  logic [6:0]  ext_ram_addr,
    input  logic [7:0]  ext_ram_wdata,
    input  logic [6:0]  ext_ram_raddr,
    output logic [7:0]  ext_ram_rdata,

    // Debug outputs
    output logic [11:0] dbg_pc,
    output logic [7:0]  dbg_a,
    output logic [7:0]  dbg_r6,
    output logic [7:0]  dbg_r7
);
    localparam bit UPI41_EN = (IS_UPI41 != 0);

    // -------------------------------------------------------------------------
    // 2 KB Synchronous Program ROM (M10K BRAM)
    // -------------------------------------------------------------------------
    logic [7:0]  rom [0:2047];
    logic [10:0] rom_rd_addr;
    logic [7:0]  rom_q;

    always_ff @(posedge clk) begin
        if (rom_wr)
            rom[rom_addr] <= rom_wdata;
        rom_q <= rom[rom_rd_addr];
    end

    // -------------------------------------------------------------------------
    // 128-Byte Internal Data RAM (Register banks 0/1, 8-level stack, scratchpad)
    // -------------------------------------------------------------------------
    logic [7:0] ram [0:127];

    // -------------------------------------------------------------------------
    // Machine-Cycle Divider (15 `ce` pulses per machine cycle)
    // -------------------------------------------------------------------------
    logic [3:0] mcycle_cnt;
    logic       mcycle_tick;

    always_ff @(posedge clk) begin
        if (reset)
            mcycle_cnt <= 4'd0;
        else if (ce) begin
            if (mcycle_cnt == 4'd14)
                mcycle_cnt <= 4'd0;
            else
                mcycle_cnt <= mcycle_cnt + 4'd1;
        end
    end

    assign mcycle_tick = ce && (mcycle_cnt == 4'd14);

    // -------------------------------------------------------------------------
    // Architectural State
    // -------------------------------------------------------------------------
    logic [11:0] pc;
    logic [7:0]  acc;
    logic        cy;                // PSW[7]
    logic        ac;                // PSW[6]
    logic        f0;                // PSW[5]
    logic        bs;                // PSW[4] Register bank select (0=0..7, 1=24..31)
    logic [2:0]  sp;                // PSW[2:0] Stack pointer
    logic        f1;                // Flag 1 (also UPI-41 A0 command latch)
    logic        a11;               // Memory bank flip-flop (MCS-48 only)

    logic [7:0]  p1_latch;
    logic [7:0]  p2_latch;
    logic [7:0]  bus_latch;

    // Timer / Counter
    logic [7:0]  timer;
    logic [4:0]  prescaler;
    logic        timer_en;
    logic        counter_en;
    logic        t1_prev;
    logic        timer_flag;        // Tested & cleared by JTF
    logic        timer_overflow;    // Latched IRQ request when tirq_enabled

    // Interrupt enables & state
    logic        xirq_enabled;
    logic        tirq_enabled;
    logic        irq_in_progress;

    // UPI-41A Slave Interface Registers
    logic [7:0]  dbbi;
    logic [7:0]  dbbo;
    logic [3:0]  sts_hi;            // STS[7:4] written by MOV STS, A
    logic        sts_ibf;           // STS[1] Input Buffer Full
    logic        sts_obf;           // STS[0] Output Buffer Full
    logic        flags_enabled;     // EN FLAGS (0xF5)
    logic        dma_enabled;       // EN DMA (0xE5)

    // -------------------------------------------------------------------------
    // Helper Functions & Combinational Port / Host Logic
    // -------------------------------------------------------------------------
    function automatic logic [11:0] pc_inc(input logic [11:0] p);
        logic [10:0] lo_next;
        lo_next = p[10:0] + 11'd1;
        return {UPI41_EN ? 1'b0 : p[11], lo_next};
    endfunction

    // UPI-41 P2 output flag overlay (without modifying p2_latch)
    logic [7:0] p2_mask;
    assign p2_mask = (UPI41_EN && dma_enabled) ? 8'h3F : 8'hFF;

    always_comb begin
        p2_out = p2_latch;
        if (UPI41_EN && flags_enabled) begin
            if (!sts_obf) p2_out[4] = 1'b0;
            if (sts_ibf)  p2_out[5] = 1'b0;
        end
    end

    logic [7:0] p2_in_eff;
    always_comb begin
        p2_in_eff = p2_in;
        if (UPI41_EN && flags_enabled) begin
            if (!sts_obf) p2_in_eff[4] = 1'b0;
            if (sts_ibf)  p2_in_eff[5] = 1'b0;
        end
    end

    assign p1_out  = p1_latch;
    assign bus_out = bus_latch;

    // UPI-41A Host read data mux (combinational for 1-cycle I/O response)
    assign host_rdata = host_a0 ? {sts_hi, f1, f0, sts_ibf, sts_obf} : dbbo;

    assign dbg_pc = pc;
    assign dbg_a  = acc;
    assign dbg_r6 = ram[6];
    assign dbg_r7 = ram[7];

    // -------------------------------------------------------------------------
    // Opcode Classification (1-cycle vs 2-cycle, Immediate Arg vs Table Lookup)
    // -------------------------------------------------------------------------
    function automatic logic op_is_2cycle(input logic [7:0] op);
        case (op)
            // 2-cycle immediate ALU / MOV / Port RMW
            8'h03, 8'h13, 8'h23, 8'h43, 8'h53, 8'hD3,
            8'h89, 8'h8A, 8'h99, 8'h9A,
            8'hB0, 8'hB1,
            8'hB8, 8'hB9, 8'hBA, 8'hBB, 8'hBC, 8'hBD, 8'hBE, 8'hBF,
            // JMP page0..7 / CALL page0..7
            8'h04, 8'h24, 8'h44, 8'h64, 8'h84, 8'hA4, 8'hC4, 8'hE4,
            8'h14, 8'h34, 8'h54, 8'h74, 8'h94, 8'hB4, 8'hD4, 8'hF4,
            // JB0..JB7
            8'h12, 8'h32, 8'h52, 8'h72, 8'h92, 8'hB2, 8'hD2, 8'hF2,
            // Conditional jumps & DJNZ
            8'h16, 8'h26, 8'h36, 8'h46, 8'h56, 8'h76, 8'h86, 8'h96,
            8'hB6, 8'hC6, 8'hE6, 8'hF6,
            8'hE8, 8'hE9, 8'hEA, 8'hEB, 8'hEC, 8'hED, 8'hEE, 8'hEF,
            // 2-cycle non-immediate (Ports, RET/RETR, MOVP/MOVP3/JMPP, Expander)
            8'h09, 8'h0A, 8'h39, 8'h3A,
            8'h83, 8'h93, 8'hA3, 8'hB3, 8'hE3,
            8'h0C, 8'h0D, 8'h0E, 8'h0F,
            8'h3C, 8'h3D, 8'h3E, 8'h3F,
            8'h8C, 8'h8D, 8'h8E, 8'h8F,
            8'h9C, 8'h9D, 8'h9E, 8'h9F:
                return 1'b1;

            // MCS-48 only 2-cycle instructions (1-cycle or illegal on UPI-41)
            8'h02, 8'h08, 8'h80, 8'h81, 8'h88, 8'h90, 8'h91, 8'h98:
                return !UPI41_EN;

            // UPI-41 only 2-cycle instruction (JNIBF; illegal/1-cycle on MCS-48)
            8'hD6:
                return UPI41_EN;

            default:
                return 1'b0;
        endcase
    endfunction

    function automatic logic op_has_imm_arg(input logic [7:0] op);
        case (op)
            8'h03, 8'h13, 8'h23, 8'h43, 8'h53, 8'hD3,
            8'h89, 8'h8A, 8'h99, 8'h9A,
            8'hB0, 8'hB1,
            8'hB8, 8'hB9, 8'hBA, 8'hBB, 8'hBC, 8'hBD, 8'hBE, 8'hBF,
            8'h04, 8'h24, 8'h44, 8'h64, 8'h84, 8'hA4, 8'hC4, 8'hE4,
            8'h14, 8'h34, 8'h54, 8'h74, 8'h94, 8'hB4, 8'hD4, 8'hF4,
            8'h12, 8'h32, 8'h52, 8'h72, 8'h92, 8'hB2, 8'hD2, 8'hF2,
            8'h16, 8'h26, 8'h36, 8'h46, 8'h56, 8'h76, 8'h86, 8'h96,
            8'hB6, 8'hC6, 8'hE6, 8'hF6,
            8'hE8, 8'hE9, 8'hEA, 8'hEB, 8'hEC, 8'hED, 8'hEE, 8'hEF:
                return 1'b1;

            8'h88, 8'h98:
                return !UPI41_EN;

            8'hD6:
                return UPI41_EN;

            default:
                return 1'b0;
        endcase
    endfunction

    // -------------------------------------------------------------------------
    // Execution Micro-FSM
    // -------------------------------------------------------------------------
    typedef enum logic [3:0] {
        ST_WAIT_C1     = 4'd0,
        ST_FETCH_OP    = 4'd1,
        ST_EXEC_C1     = 4'd2,
        ST_WAIT_C2     = 4'd3,
        ST_FETCH_ARG   = 4'd4,
        ST_EXEC_C2     = 4'd5,
        ST_CALL_PUSH2  = 4'd6,
        ST_IRQ_WAIT_C2 = 4'd7,
        ST_IRQ_PUSH2   = 4'd8
    } state_t;

    state_t      state;
    logic [7:0]  opcode;
    logic [7:0]  arg;
    logic [3:0]  pch_saved;
    logic        irq_is_timer;
    logic [11:0] call_target;
    logic [3:0]  call_ret_pch;

    // Select ROM read address cleanly ahead of ST_FETCH_OP / ST_FETCH_ARG
    always_comb begin
        rom_rd_addr = pc[10:0];
        if (state == ST_WAIT_C2 || state == ST_FETCH_ARG) begin
            case (opcode)
                8'hA3, 8'hB3: rom_rd_addr = {pc[10:8], acc};
                8'hE3:        rom_rd_addr = {3'b011, acc};
                default:      rom_rd_addr = pc[10:0];
            endcase
        end
    end

    // Pending external/IBF interrupt source
    logic ext_irq_req;
    assign ext_irq_req = UPI41_EN ? sts_ibf : irq_in;

    // Reusable ADD / ADDC combinational result
    logic [7:0] add_op;
    logic       add_cin;
    logic [8:0] add_sum;
    logic       add_ac;

    // Indirect RAM pointer R0 or R1 and direct register Rn address
    logic [6:0] r0_addr, r1_addr, rn_addr;
    logic [6:0] ri_ptr;
    assign r0_addr = {2'b00, bs, bs, 3'd0};
    assign r1_addr = {2'b00, bs, bs, 3'd1};
    assign rn_addr = {2'b00, bs, bs, opcode[2:0]};
    assign ri_ptr  = opcode[0] ? ram[r1_addr][6:0] : ram[r0_addr][6:0];

    // Operand mux for ADD/ADDC (used in ST_EXEC_C1 and ST_EXEC_C2)
    always_comb begin
        add_op  = 8'h00;
        add_cin = 1'b0;
        if (state == ST_EXEC_C1) begin
            add_cin = (opcode[7:4] == 4'h7) ? cy : 1'b0;
            if (opcode[3])
                add_op = ram[rn_addr];
            else
                add_op = ram[ri_ptr];
        end else begin
            add_cin = (opcode == 8'h13) ? cy : 1'b0;
            add_op  = arg;
        end
        add_sum = {1'b0, acc} + {1'b0, add_op} + {8'd0, add_cin};
        add_ac  = (({1'b0, acc[3:0]} + {1'b0, add_op[3:0]} + {4'd0, add_cin}) >= 5'd16);
    end

    // DA A combinational helper
    logic [7:0] da_a_next;
    logic       da_c_next;
    always_comb begin
        da_a_next = acc;
        da_c_next = cy;
        if ((da_a_next[3:0] > 4'd9) || ac) begin
            if (da_a_next > 8'hF9)
                da_c_next = 1'b1;
            da_a_next = da_a_next + 8'h06;
        end
        if ((da_a_next[7:4] > 4'd9) || da_c_next) begin
            da_a_next = da_a_next + 8'h60;
            da_c_next = 1'b1;
        end
    end

    // Stack helpers
    logic [2:0] sp_dec;
    logic [6:0] sp_push_lo_addr, sp_push_hi_addr;
    logic [6:0] sp_pop_lo_addr,  sp_pop_hi_addr;
    assign sp_dec          = sp - 3'd1;
    assign sp_push_lo_addr = 7'd8 + {3'd0, sp, 1'b0};
    assign sp_push_hi_addr = 7'd9 + {3'd0, sp, 1'b0};
    assign sp_pop_lo_addr  = 7'd8 + {3'd0, sp_dec, 1'b0};
    assign sp_pop_hi_addr  = 7'd9 + {3'd0, sp_dec, 1'b0};

    // Main sequential block
    always_ff @(posedge clk) begin
        if (reset) begin
            state           <= ST_WAIT_C1;
            pc              <= 12'h000;
            acc             <= 8'h00;
            cy              <= 1'b0;
            ac              <= 1'b0;
            f0              <= 1'b0;
            bs              <= 1'b0;
            sp              <= 3'd0;
            f1              <= 1'b0;
            a11             <= 1'b0;
            p1_latch        <= 8'hFF;
            p2_latch        <= 8'hFF;
            bus_latch       <= 8'hFF;
            p1_wr_pulse     <= 1'b0;
            p2_wr_pulse     <= 1'b0;
            bus_rd_pulse    <= 1'b0;
            timer           <= 8'h00;
            prescaler       <= 5'd0;
            timer_en        <= 1'b0;
            counter_en      <= 1'b0;
            t1_prev         <= 1'b0;
            timer_flag      <= 1'b0;
            timer_overflow  <= 1'b0;
            xirq_enabled    <= 1'b0;
            tirq_enabled    <= 1'b0;
            irq_in_progress <= 1'b0;
            dbbi            <= 8'h00;
            dbbo            <= 8'hFF;
            sts_hi          <= 4'h0;
            sts_ibf         <= 1'b0;
            sts_obf         <= 1'b0;
            flags_enabled   <= 1'b0;
            dma_enabled     <= 1'b0;
            opcode          <= 8'h00;
            arg             <= 8'h00;
            pch_saved       <= 4'h0;
            irq_is_timer    <= 1'b0;
            call_target     <= 12'h000;
            call_ret_pch    <= 4'h0;
        end else begin
            // Clear 1-clk strobes by default
            p1_wr_pulse  <= 1'b0;
            p2_wr_pulse  <= 1'b0;
            bus_rd_pulse <= 1'b0;

            // -----------------------------------------------------------------
            // Timer / Counter tick on every machine cycle
            // -----------------------------------------------------------------
            if (mcycle_tick) begin
                if (timer_en) begin
                    if (prescaler == 5'd31) begin
                        prescaler <= 5'd0;
                        timer     <= timer + 8'd1;
                        if (timer == 8'hFF) begin
                            timer_flag <= 1'b1;
                            if (tirq_enabled)
                                timer_overflow <= 1'b1;
                        end
                    end else begin
                        prescaler <= prescaler + 5'd1;
                    end
                end else if (counter_en) begin
                    t1_prev <= t1_in;
                    if (t1_prev && !t1_in) begin
                        timer <= timer + 8'd1;
                        if (timer == 8'hFF) begin
                            timer_flag <= 1'b1;
                            if (tirq_enabled)
                                timer_overflow <= 1'b1;
                        end
                    end
                end
            end

            // -----------------------------------------------------------------
            // Execution FSM
            // -----------------------------------------------------------------
            case (state)
                ST_WAIT_C1: begin
                    if (mcycle_tick) begin
                        // Check pending interrupts before fetching next opcode
                        if (!irq_in_progress && xirq_enabled && ext_irq_req) begin
                            irq_is_timer <= 1'b0;
                            state        <= ST_IRQ_WAIT_C2;
                        end else if (!irq_in_progress && tirq_enabled && timer_overflow) begin
                            irq_is_timer <= 1'b1;
                            state        <= ST_IRQ_WAIT_C2;
                        end else begin
                            state <= ST_FETCH_OP;
                        end
                    end
                end

                ST_FETCH_OP: begin
                    logic [11:0] pc_after_op;
                    pc_after_op = pc_inc(pc);
                    opcode    <= rom_q;
                    pc        <= pc_after_op;
                    pch_saved <= pc_after_op[11:8];
                    state     <= ST_EXEC_C1;
                end

                ST_EXEC_C1: begin
                    if (op_is_2cycle(opcode)) begin
                        state <= ST_WAIT_C2;
                    end else begin
                        // Execute 1-cycle instruction
                        case (opcode)
                            8'h00: ; // NOP

                            8'h02: begin // OUT DBB, A (UPI-41 only; MCS-48 is 2-cycle)
                                if (UPI41_EN) begin
                                    dbbo    <= acc;
                                    sts_obf <= 1'b1;
                                end
                            end

                            8'h05: xirq_enabled <= 1'b1; // EN I
                            8'h07: acc <= acc - 8'd1;    // DEC A

                            8'h10, 8'h11: ram[ri_ptr] <= ram[ri_ptr] + 8'd1; // INC @Ri
                            8'h15: xirq_enabled <= 1'b0; // DIS I
                            8'h17: acc <= acc + 8'd1;    // INC A
                            8'h18, 8'h19, 8'h1A, 8'h1B,
                            8'h1C, 8'h1D, 8'h1E, 8'h1F:
                                ram[rn_addr] <= ram[rn_addr] + 8'd1;

                            8'h20, 8'h21: begin // XCH A, @Ri
                                acc         <= ram[ri_ptr];
                                ram[ri_ptr] <= acc;
                            end
                            8'h22: begin // IN A, DBB (UPI-41 only)
                                if (UPI41_EN) begin
                                    acc     <= dbbi;
                                    sts_ibf <= 1'b0;
                                end
                            end
                            8'h25: tirq_enabled <= 1'b1; // EN TCNTI
                            8'h27: acc <= 8'h00;         // CLR A
                            8'h28, 8'h29, 8'h2A, 8'h2B,
                            8'h2C, 8'h2D, 8'h2E, 8'h2F: begin // XCH A, Rn
                                acc <= ram[rn_addr];
                                ram[rn_addr] <= acc;
                            end

                            8'h30, 8'h31: begin // XCHD A, @Ri
                                acc[3:0]         <= ram[ri_ptr][3:0];
                                ram[ri_ptr][3:0] <= acc[3:0];
                            end
                            8'h35: begin // DIS TCNTI
                                tirq_enabled   <= 1'b0;
                                timer_overflow <= 1'b0;
                            end
                            8'h37: acc <= ~acc; // CPL A

                            8'h40, 8'h41: acc <= acc | ram[ri_ptr]; // ORL A, @Ri
                            8'h42: acc <= timer;                     // MOV A, T
                            8'h45: begin // STRT CNT
                                if (!counter_en)
                                    t1_prev <= t1_in;
                                timer_en   <= 1'b0;
                                counter_en <= 1'b1;
                            end
                            8'h47: acc <= {acc[3:0], acc[7:4]}; // SWAP A
                            8'h48, 8'h49, 8'h4A, 8'h4B,
                            8'h4C, 8'h4D, 8'h4E, 8'h4F:
                                acc <= acc | ram[rn_addr];

                            8'h50, 8'h51: acc <= acc & ram[ri_ptr]; // ANL A, @Ri
                            8'h55: begin // STRT T
                                timer_en   <= 1'b1;
                                counter_en <= 1'b0;
                                prescaler  <= 5'd0;
                            end
                            8'h57: begin // DA A
                                acc <= da_a_next;
                                cy  <= da_c_next;
                            end
                            8'h58, 8'h59, 8'h5A, 8'h5B,
                            8'h5C, 8'h5D, 8'h5E, 8'h5F:
                                acc <= acc & ram[rn_addr];

                            8'h60, 8'h61,
                            8'h68, 8'h69, 8'h6A, 8'h6B,
                            8'h6C, 8'h6D, 8'h6E, 8'h6F,
                            8'h70, 8'h71,
                            8'h78, 8'h79, 8'h7A, 8'h7B,
                            8'h7C, 8'h7D, 8'h7E, 8'h7F: begin // ADD / ADDC A, @Ri / Rn
                                acc <= add_sum[7:0];
                                cy  <= add_sum[8];
                                ac  <= add_ac;
                            end
                            8'h62: timer <= acc; // MOV T, A
                            8'h65: begin // STOP TCNT
                                timer_en   <= 1'b0;
                                counter_en <= 1'b0;
                            end
                            8'h67: begin // RRC A
                                acc <= {cy, acc[7:1]};
                                cy  <= acc[0];
                            end
                            8'h75: ; // ENT0 CLK (MCS-48) / illegal (UPI-41)
                            8'h77: acc <= {acc[0], acc[7:1]}; // RR A

                            8'h85: f0 <= 1'b0; // CLR F0
                            8'h90: begin // MOV STS, A (UPI-41 only; MCS-48 MOVX is 2-cycle)
                                if (UPI41_EN)
                                    sts_hi <= acc[7:4];
                            end
                            8'h95: f0 <= ~f0;   // CPL F0
                            8'h97: cy <= 1'b0;  // CLR C

                            8'hA0, 8'hA1: ram[ri_ptr] <= acc; // MOV @Ri, A
                            8'hA5: f1 <= 1'b0;                // CLR F1
                            8'hA7: cy <= ~cy;                 // CPL C
                            8'hA8, 8'hA9, 8'hAA, 8'hAB,
                            8'hAC, 8'hAD, 8'hAE, 8'hAF:
                                ram[rn_addr] <= acc;

                            8'hB5: f1 <= ~f1; // CPL F1

                            8'hC5: bs <= 1'b0; // SEL RB0
                            8'hC7: acc <= {cy, ac, f0, bs, 1'b1, sp}; // MOV A, PSW
                            8'hC8, 8'hC9, 8'hCA, 8'hCB,
                            8'hCC, 8'hCD, 8'hCE, 8'hCF:
                                ram[rn_addr] <= ram[rn_addr] - 8'd1;

                            8'hD0, 8'hD1: acc <= acc ^ ram[ri_ptr]; // XRL A, @Ri
                            8'hD5: bs <= 1'b1;                      // SEL RB1
                            8'hD7: begin // MOV PSW, A
                                cy <= acc[7];
                                ac <= acc[6];
                                f0 <= acc[5];
                                bs <= acc[4];
                                sp <= acc[2:0];
                            end
                            8'hD8, 8'hD9, 8'hDA, 8'hDB,
                            8'hDC, 8'hDD, 8'hDE, 8'hDF:
                                acc <= acc ^ ram[rn_addr];

                            8'hE5: begin
                                if (UPI41_EN)
                                    dma_enabled <= 1'b1; // EN DMA
                                else
                                    a11 <= 1'b0;         // SEL MB0
                            end
                            8'hE7: acc <= {acc[6:0], acc[7]}; // RL A

                            8'hF0, 8'hF1: acc <= ram[ri_ptr]; // MOV A, @Ri
                            8'hF5: begin
                                if (UPI41_EN)
                                    flags_enabled <= 1'b1; // EN FLAGS
                                else
                                    a11 <= 1'b1;           // SEL MB1
                            end
                            8'hF7: begin // RLC A
                                acc <= {acc[6:0], cy};
                                cy  <= acc[7];
                            end
                            8'hF8, 8'hF9, 8'hFA, 8'hFB,
                            8'hFC, 8'hFD, 8'hFE, 8'hFF:
                                acc <= ram[rn_addr];

                            default: ; // Illegal opcode -> 1-cycle NOP
                        endcase
                        state <= ST_WAIT_C1;
                    end
                end

                ST_WAIT_C2: begin
                    if (mcycle_tick)
                        state <= ST_FETCH_ARG;
                end

                ST_FETCH_ARG: begin
                    arg <= rom_q;
                    if (op_has_imm_arg(opcode))
                        pc <= pc_inc(pc);
                    state <= ST_EXEC_C2;
                end

                ST_EXEC_C2: begin
                    state <= ST_WAIT_C1;
                    case (opcode)
                        8'h02: begin // OUTL BUS, A (MCS-48)
                            if (!UPI41_EN)
                                bus_latch <= acc;
                        end
                        8'h03, 8'h13: begin // ADD / ADDC A, #n
                            acc <= add_sum[7:0];
                            cy  <= add_sum[8];
                            ac  <= add_ac;
                        end
                        8'h04, 8'h24, 8'h44, 8'h64,
                        8'h84, 8'hA4, 8'hC4, 8'hE4: begin // JMP page
                            pc <= {(UPI41_EN || irq_in_progress) ? 1'b0 : a11, opcode[7:5], arg};
                        end
                        8'h08: begin // INS A, BUS (MCS-48)
                            if (!UPI41_EN) begin
                                acc          <= bus_in;
                                bus_rd_pulse <= 1'b1;
                            end
                        end
                        8'h09: acc <= p1_in & p1_latch;     // IN A, P1
                        8'h0A: acc <= p2_in_eff & p2_latch; // IN A, P2

                        8'h12: if (acc[0]) pc <= {pch_saved, arg}; // JB0
                        8'h32: if (acc[1]) pc <= {pch_saved, arg}; // JB1
                        8'h52: if (acc[2]) pc <= {pch_saved, arg}; // JB2
                        8'h72: if (acc[3]) pc <= {pch_saved, arg}; // JB3
                        8'h92: if (acc[4]) pc <= {pch_saved, arg}; // JB4
                        8'hB2: if (acc[5]) pc <= {pch_saved, arg}; // JB5
                        8'hD2: if (acc[6]) pc <= {pch_saved, arg}; // JB6
                        8'hF2: if (acc[7]) pc <= {pch_saved, arg}; // JB7

                        8'h14, 8'h34, 8'h54, 8'h74,
                        8'h94, 8'hB4, 8'hD4, 8'hF4: begin // CALL page
                            ram[sp_push_lo_addr] <= pc[7:0];
                            call_ret_pch         <= pc[11:8];
                            call_target          <= {(UPI41_EN || irq_in_progress) ? 1'b0 : a11, opcode[7:5], arg};
                            state                <= ST_CALL_PUSH2;
                        end

                        8'h16: begin // JTF
                            if (timer_flag) pc <= {pch_saved, arg};
                            timer_flag <= 1'b0;
                        end
                        8'h23: acc <= arg;                            // MOV A, #n
                        8'h26: if (!t0_in) pc <= {pch_saved, arg};    // JNT0
                        8'h36: if ( t0_in) pc <= {pch_saved, arg};    // JT0
                        8'h39: begin // OUTL P1, A
                            p1_latch    <= acc;
                            p1_wr_pulse <= 1'b1;
                        end
                        8'h3A: begin // OUTL P2, A
                            p2_latch    <= (p2_latch & ~p2_mask) | (acc & p2_mask);
                            p2_wr_pulse <= 1'b1;
                        end

                        8'h43: acc <= acc | arg;                      // ORL A, #n
                        8'h46: if (!t1_in) pc <= {pch_saved, arg};    // JNT1
                        8'h53: acc <= acc & arg;                      // ANL A, #n
                        8'h56: if ( t1_in) pc <= {pch_saved, arg};    // JT1
                        8'h76: if (f1)     pc <= {pch_saved, arg};    // JF1

                        8'h80, 8'h81: acc <= 8'hFF;                   // MOVX A, @Ri (stubbed external data)
                        8'h83: begin // RET
                            pc <= {
                                (UPI41_EN || irq_in_progress) ? 1'b0 : ram[sp_pop_hi_addr][3],
                                ram[sp_pop_hi_addr][2:0],
                                ram[sp_pop_lo_addr]
                            };
                            sp <= sp_dec;
                        end
                        8'h86: begin // JNI (MCS-48) / JOBF (UPI-41)
                            if (UPI41_EN ? sts_obf : irq_in)
                                pc <= {pch_saved, arg};
                        end
                        8'h88: if (!UPI41_EN) bus_latch <= bus_in | arg; // ORL BUS, #n
                        8'h89: begin // ORL P1, #n
                            p1_latch    <= p1_latch | arg;
                            p1_wr_pulse <= 1'b1;
                        end
                        8'h8A: begin // ORL P2, #n
                            p2_latch    <= p2_latch | (arg & p2_mask);
                            p2_wr_pulse <= 1'b1;
                        end

                        8'h90, 8'h91: ; // MOVX @Ri, A (MCS-48 stub)
                        8'h93: begin // RETR
                            irq_in_progress <= 1'b0;
                            pc <= {
                                UPI41_EN ? 1'b0 : ram[sp_pop_hi_addr][3],
                                ram[sp_pop_hi_addr][2:0],
                                ram[sp_pop_lo_addr]
                            };
                            cy <= ram[sp_pop_hi_addr][7];
                            ac <= ram[sp_pop_hi_addr][6];
                            f0 <= ram[sp_pop_hi_addr][5];
                            bs <= ram[sp_pop_hi_addr][4];
                            sp <= sp_dec;
                        end
                        8'h96: if (acc != 8'h00) pc <= {pch_saved, arg}; // JNZ
                        8'h98: if (!UPI41_EN) bus_latch <= bus_in & arg; // ANL BUS, #n
                        8'h99: begin // ANL P1, #n
                            p1_latch    <= p1_latch & arg;
                            p1_wr_pulse <= 1'b1;
                        end
                        8'h9A: begin // ANL P2, #n
                            p2_latch    <= p2_latch & (arg | ~p2_mask);
                            p2_wr_pulse <= 1'b1;
                        end

                        8'hA3: acc <= arg;                        // MOVP A, @A
                        8'hB0, 8'hB1: ram[ri_ptr] <= arg;         // MOV @Ri, #n
                        8'hB3: pc <= {pc[11:8], arg};             // JMPP @A
                        8'hB6: if (f0) pc <= {pch_saved, arg};    // JF0
                        8'hB8, 8'hB9, 8'hBA, 8'hBB,
                        8'hBC, 8'hBD, 8'hBE, 8'hBF:
                            ram[rn_addr] <= arg; // MOV Rn, #n

                        8'hC6: if (acc == 8'h00) pc <= {pch_saved, arg}; // JZ
                        8'hD3: acc <= acc ^ arg;                         // XRL A, #n
                        8'hD6: if (UPI41_EN && !sts_ibf) pc <= {pch_saved, arg}; // JNIBF
                        8'hE3: acc <= arg;                               // MOVP3 A, @A
                        8'hE6: if (!cy) pc <= {pch_saved, arg};          // JNC
                        8'hE8, 8'hE9, 8'hEA, 8'hEB,
                        8'hEC, 8'hED, 8'hEE, 8'hEF: begin // DJNZ Rn, addr
                            logic [7:0] rn_dec;
                            rn_dec = ram[rn_addr] - 8'd1;
                            ram[rn_addr] <= rn_dec;
                            if (rn_dec != 8'h00)
                                pc <= {pch_saved, arg};
                        end
                        8'hF6: if (cy) pc <= {pch_saved, arg}; // JC

                        // 8243 expander opcodes (unused on Mindset -> 2-cycle no-op)
                        default: ;
                    endcase
                end

                ST_CALL_PUSH2: begin
                    ram[sp_push_hi_addr] <= {cy, ac, f0, bs, call_ret_pch};
                    sp                   <= sp + 3'd1;
                    pc                   <= call_target;
                    state                <= ST_WAIT_C1;
                end

                ST_IRQ_WAIT_C2: begin
                    if (mcycle_tick) begin
                        irq_in_progress <= 1'b1;
                        if (irq_is_timer)
                            timer_overflow <= 1'b0;
                        ram[sp_push_lo_addr] <= pc[7:0];
                        call_ret_pch         <= pc[11:8];
                        state                <= ST_IRQ_PUSH2;
                    end
                end

                ST_IRQ_PUSH2: begin
                    ram[sp_push_hi_addr] <= {cy, ac, f0, bs, call_ret_pch};
                    sp                   <= sp + 3'd1;
                    pc                   <= irq_is_timer ? 12'h007 : 12'h003;
                    state                <= ST_WAIT_C1;
                end

                default: state <= ST_WAIT_C1;
            endcase

            // -----------------------------------------------------------------
            // UPI-41A Host Read / Write Side Effects
            // (Evaluated last so host_wr always captures incoming byte even if
            //  MCU simultaneously cleared IBF, and host_rd clears OBF unless MCU
            //  simultaneously wrote a fresh byte via OUT DBB, A)
            // -----------------------------------------------------------------
            if (UPI41_EN) begin
                if (host_rd && !host_a0) begin
                    if (!(state == ST_EXEC_C1 && opcode == 8'h02))
                        sts_obf <= 1'b0;
                end
                if (host_wr) begin
                    dbbi    <= host_wdata;
                    sts_ibf <= 1'b1;
                    f1      <= host_a0;
                end
            end

            // External NVRAM/RTC restore write (higher priority than MCU loop)
            if (ext_ram_wr)
                ram[ext_ram_addr] <= ext_ram_wdata;
        end
    end

    assign ext_ram_rdata = ram[ext_ram_raddr];

endmodule
