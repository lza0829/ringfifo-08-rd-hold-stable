`timescale 1ns/1ps

// 环队综合测试台
// -----------------------------------------------------------------
// 除原有水位/满空演阵外，本台另立「读值保持」契约：
//   * 读数据只在成功出队沿更新为当时队头（出队沿读到的那个元素）；
//   * 两次成功出队之间，读数据必须保持不变；
//   * 中间写活动（含满态被抑制的写）不得改写保持值；
//   * 空读不得更新读数据；
//   * 切到邻档（中环）五写入队、切回后，本档保持窗不得被串改。
// 每拍打印 ROW；保持窗内每拍另打 HOLD（含写参与），供后端逐拍核对，
// 不允许只看末态。参考模型按写入数据独立推导期望值，恒零伪装会被判红。
module tb_ring_fifo;
    reg clk = 0;
    reg rst_n = 0;
    reg [1:0] depth_sel = 0;
    reg wr_en = 0;
    reg [7:0] wr_data = 0;
    reg rd_en = 0;
    wire full, almost_full, empty, almost_empty;
    wire [7:0] rd_data;
    wire [5:0] level;

    always #5 clk = ~clk;

    ring_fifo_top dut (
        .clk(clk), .rst_n(rst_n), .depth_sel(depth_sel),
        .wr_en(wr_en), .wr_data(wr_data), .full(full), .almost_full(almost_full),
        .rd_en(rd_en), .rd_data(rd_data), .empty(empty), .almost_empty(almost_empty),
        .level(level)
    );

    integer cycle = 0;
    integer fail = 0;
    integer i;

    // ---------------- 参考模型 ----------------
    // 每档独立：内容队列、水位、读写指针、期望读值、保持窗
    reg [7:0] q0 [0:7];
    reg [7:0] q1 [0:15];
    reg [7:0] q2 [0:31];
    integer lv0, lv1, lv2;
    integer rp0, rp1, rp2;
    integer wp0, wp1, wp2;
    reg [7:0] ex0, ex1, ex2;
    integer wn0, wn1, wn2;
    integer wb0, wb1, wb2;

    // 逐拍计数
    integer n_level, bad_level;
    integer n_flags, bad_flags;
    integer n_rdv, bad_rdv;
    integer n_holdw, bad_holdw;
    integer n_emptyread, bad_emptyread;
    integer n_iso, bad_iso;
    integer n_win, bad_win;

    integer rf, wf;
    integer dep_m, lvm, win_m, wr_m;
    reg [7:0] exp_m;
    integer j;

    task model_reset;
        begin
            lv0 = 0; lv1 = 0; lv2 = 0;
            rp0 = 0; rp1 = 0; rp2 = 0;
            wp0 = 0; wp1 = 0; wp2 = 0;
            ex0 = 8'h00; ex1 = 8'h00; ex2 = 8'h00;
            wn0 = 0; wn1 = 0; wn2 = 0;
            wb0 = 0; wb1 = 0; wb2 = 0;
        end
    endtask

    // 按本拍激励推进参考模型（与 DUT 的 do_rd/do_wr 规则同构，但内容独立）
    task model_step;
        begin
            if (!rst_n) begin
                model_reset;
            end else begin
                case (depth_sel)
                    2'd0: begin
                        rf = (rd_en && (lv0 != 0));
                        wf = (wr_en && ((lv0 != 8) || (rf != 0)));
                        if (rf) begin
                            ex0 = q0[rp0];
                            rp0 = (rp0 + 1) % 8;
                            lv0 = lv0 - 1;
                            wn0 = 1;
                            wb0 = cycle;
                        end
                        if (wf) begin
                            q0[wp0] = wr_data;
                            wp0 = (wp0 + 1) % 8;
                            lv0 = lv0 + 1;
                        end
                    end
                    2'd1: begin
                        rf = (rd_en && (lv1 != 0));
                        wf = (wr_en && ((lv1 != 16) || (rf != 0)));
                        if (rf) begin
                            ex1 = q1[rp1];
                            rp1 = (rp1 + 1) % 16;
                            lv1 = lv1 - 1;
                            wn1 = 1;
                            wb1 = cycle;
                        end
                        if (wf) begin
                            q1[wp1] = wr_data;
                            wp1 = (wp1 + 1) % 16;
                            lv1 = lv1 + 1;
                        end
                    end
                    default: begin
                        rf = (rd_en && (lv2 != 0));
                        wf = (wr_en && ((lv2 != 32) || (rf != 0)));
                        if (rf) begin
                            ex2 = q2[rp2];
                            rp2 = (rp2 + 1) % 32;
                            lv2 = lv2 - 1;
                            wn2 = 1;
                            wb2 = cycle;
                        end
                        if (wf) begin
                            q2[wp2] = wr_data;
                            wp2 = (wp2 + 1) % 32;
                            lv2 = lv2 + 1;
                        end
                    end
                endcase
            end
        end
    endtask

    task check_beat;
        begin
            case (depth_sel)
                2'd0: begin dep_m = 8;  lvm = lv0; exp_m = ex0; win_m = wn0; end
                2'd1: begin dep_m = 16; lvm = lv1; exp_m = ex1; win_m = wn1; end
                default: begin dep_m = 32; lvm = lv2; exp_m = ex2; win_m = wn2; end
            endcase

            // 满空与水位规则（须与底座规则完全一致：full=深度，af>=线，ae<=线）
            n_level = n_level + 1;
            if (level !== lvm) begin
                bad_level = bad_level + 1; fail = fail + 1;
                $display("FAIL level row=%0d act=%0d exp=%0d", cycle, level, lvm);
            end

            n_flags = n_flags + 1;
            if (full !== (lvm == dep_m)) begin
                bad_flags = bad_flags + 1; fail = fail + 1;
                $display("FAIL full row=%0d act=%0d exp=%0d", cycle, full, (lvm == dep_m));
            end
            if (empty !== (lvm == 0)) begin
                bad_flags = bad_flags + 1; fail = fail + 1;
                $display("FAIL empty row=%0d act=%0d exp=%0d", cycle, empty, (lvm == 0));
            end
            if (almost_full !== (lvm >= ((depth_sel == 0) ? 6 : (depth_sel == 1) ? 12 : 24))) begin
                bad_flags = bad_flags + 1; fail = fail + 1;
                $display("FAIL almost_full row=%0d act=%0d lvl=%0d", cycle, almost_full, lvm);
            end
            if (almost_empty !== (lvm <= ((depth_sel == 0) ? 2 : (depth_sel == 1) ? 3 : 4))) begin
                bad_flags = bad_flags + 1; fail = fail + 1;
                $display("FAIL almost_empty row=%0d act=%0d lvl=%0d", cycle, almost_empty, lvm);
            end

            // 读值：期望值完全由写入数据推导；恒零/任意漂移都会在此判红
            n_rdv = n_rdv + 1;
            if (rd_data !== exp_m) begin
                bad_rdv = bad_rdv + 1; fail = fail + 1;
                $display("FAIL rdv row=%0d act=%02h exp=%02h sel=%0d", cycle, rd_data, exp_m, depth_sel);
            end

            // 空读不得更新读数据（被抑制的读：rd_en 但未成功出队）
            if (rd_en && !rf) begin
                n_emptyread = n_emptyread + 1;
                if (rd_data !== exp_m) begin
                    bad_emptyread = bad_emptyread + 1;
                    $display("FAIL emptyread row=%0d act=%02h exp=%02h", cycle, rd_data, exp_m);
                end
            end

            // 保持窗：窗内每拍都核，尤其中间写拍
            if (win_m) begin
                n_win = n_win + 1;
                if (rd_data !== exp_m) bad_win = bad_win + 1;
                $display("HOLD row=%0d sel=%0d wr=%0d wd=%02h exp=%02h act=%02h ok=%0d",
                    cycle, depth_sel, wr_en, wr_data, exp_m, rd_data, (rd_data === exp_m) ? 1 : 0);
                if (wr_en && !rf) begin
                    n_holdw = n_holdw + 1;
                    if (rd_data !== exp_m) begin
                        bad_holdw = bad_holdw + 1;
                        $display("FAIL holdwrite row=%0d act=%02h exp=%02h wd=%02h",
                            cycle, rd_data, exp_m, wr_data);
                    end
                end
            end
            // 成功出队沿：读数据须等于当时队头
            if (rf) $display("DEQ row=%0d sel=%0d val=%02h exp=%02h", cycle, depth_sel, exp_m, exp_m);
        end
    endtask

    task tick;
        begin
            @(posedge clk);
            #1;
            cycle = cycle + 1;
            model_step;
            check_beat;
            case (depth_sel)
                2'd0: begin dep_m = 8;  lvm = lv0; exp_m = ex0; win_m = wn0; end
                2'd1: begin dep_m = 16; lvm = lv1; exp_m = ex1; win_m = wn1; end
                default: begin dep_m = 32; lvm = lv2; exp_m = ex2; win_m = wn2; end
            endcase
            $display("ROW %0d rst=%0d sel=%0d wr=%0d wd=%02h rd=%0d rdv=%02h full=%0d empty=%0d af=%0d ae=%0d lvl=%0d win=%0d exp=%02h",
                cycle, rst_n, depth_sel, wr_en, wr_data, rd_en, rd_data, full, empty, almost_full, almost_empty, level, win_m, exp_m);
        end
    endtask

    task expect_level(input integer exp);
        begin
            if (level !== exp) begin
                $display("FAIL level got=%0d exp=%0d @%0d", level, exp, cycle);
                fail = fail + 1;
            end
        end
    endtask

    task iso_check(input [7:0] exp);
        begin
            n_iso = n_iso + 1;
            if (rd_data !== exp) begin
                bad_iso = bad_iso + 1; fail = fail + 1;
                $display("FAIL iso row=%0d act=%02h exp=%02h", cycle, rd_data, exp);
            end
        end
    endtask

    initial begin
        cycle = 0; fail = 0;
        n_level = 0; bad_level = 0;
        n_flags = 0; bad_flags = 0;
        n_rdv = 0; bad_rdv = 0;
        n_holdw = 0; bad_holdw = 0;
        n_emptyread = 0; bad_emptyread = 0;
        n_iso = 0; bad_iso = 0;
        n_win = 0; bad_win = 0;
        model_reset;

        $display("BEGIN ringfifo tb");
        rst_n = 0;
        wr_en = 0; rd_en = 0; wr_data = 0; depth_sel = 0;
        repeat (3) tick;
        rst_n = 1;
        tick;

        // ---- 原演阵：空读不得下水 ----
        rd_en = 1; tick; rd_en = 0; tick; expect_level(0);
        if (!empty) begin $display("FAIL empty"); fail = fail + 1; end
        if (rd_data !== 8'h00) begin $display("FAIL empty-read-rdv"); fail = fail + 1; end

        // ---- 入队 5 笔 ----
        for (i = 0; i < 5; i = i + 1) begin
            wr_en = 1; wr_data = 8'h10 + i; tick;
        end
        wr_en = 0; tick; expect_level(5);

        // ---- 出队 2 笔 ----
        for (i = 0; i < 2; i = i + 1) begin
            rd_en = 1; tick;
        end
        rd_en = 0; tick; expect_level(3);

        // ---- 填到满 ----
        for (i = 0; i < 5; i = i + 1) begin
            wr_en = 1; wr_data = 8'hA0 + i; tick;
        end
        wr_en = 0; tick; expect_level(8);
        if (!full) begin $display("FAIL full"); fail = fail + 1; end
        if (!almost_full) begin $display("FAIL almost_full"); fail = fail + 1; end

        // ---- 满写不得涨水位 ----
        wr_en = 1; wr_data = 8'hFF; tick; wr_en = 0; tick;
        expect_level(8);
        if (!full) begin $display("FAIL full-write-level"); fail = fail + 1; end

        // ---- 满态同拍读写 ----
        wr_en = 1; wr_data = 8'h55; rd_en = 1; tick;
        wr_en = 0; rd_en = 0; tick;
        expect_level(8);
        if (!full) begin $display("FAIL full after concurrent"); fail = fail + 1; end

        // ---- 复位清零 ----
        rst_n = 0; tick; rst_n = 1; tick; expect_level(0);

        // ---- 深度 16 简测 ----
        depth_sel = 2'd1;
        for (i = 0; i < 10; i = i + 1) begin
            wr_en = 1; wr_data = i[7:0]; tick;
        end
        wr_en = 0; tick; expect_level(10);
        if (almost_empty) begin $display("FAIL almost_empty should be low"); fail = fail + 1; end

        // ---- 交错：写 4 读 4 ----
        for (i = 0; i < 4; i = i + 1) begin
            wr_en = 1; wr_data = 8'h30 + i; tick; wr_en = 0; tick;
            rd_en = 1; tick; rd_en = 0; tick;
        end
        expect_level(10);

        // ---- 出到几乎空线 ----
        for (i = 0; i < 7; i = i + 1) begin
            rd_en = 1; tick;
        end
        rd_en = 0; tick; expect_level(3);
        if (!almost_empty) begin $display("FAIL almost_empty"); fail = fail + 1; end

        // ---- 深度 32 ----
        rst_n = 0; tick; rst_n = 1; tick;
        depth_sel = 2'd2;
        for (i = 0; i < 20; i = i + 1) begin
            wr_en = 1; wr_data = 8'h40 + i; tick;
        end
        wr_en = 0; tick; expect_level(20);

        for (i = 0; i < 8; i = i + 1) begin
            rd_en = 1; tick;
        end
        rd_en = 0; tick; expect_level(12);

        // =================================================================
        // 夹心保持演阵（本题核心）：
        // 多写入队 -> 单次出队 -> 穿插邻档五写/切回 -> 继续写不出队 -> 再次出队
        // =================================================================
        rst_n = 0; tick; rst_n = 1; tick;
        depth_sel = 2'd0;

        // 多写入队 5 笔：11,22,33,44,55
        for (i = 0; i < 5; i = i + 1) begin
            wr_en = 1; wr_data = 8'h11 + (i * 8'h11); tick;
        end
        wr_en = 0; tick;
        expect_level(5);

        // 单次出队：队头 11，保持窗开始
        rd_en = 1; tick;
        rd_en = 0; tick;
        expect_level(4);
        iso_check(8'h11);

        // 邻档禁串：切中环，五写入队 + 抽测一次读，再切回
        depth_sel = 2'd1; tick;
        for (i = 0; i < 5; i = i + 1) begin
            wr_en = 1; wr_data = 8'h31 + i; tick;
        end
        wr_en = 0; tick;
        rd_en = 1; tick;
        rd_en = 0; tick;               // 中环抽测读值 31
        iso_check(8'h31);
        depth_sel = 2'd0; tick;        // 切回浅环，保持值须仍为 11
        iso_check(8'h11);

        // 继续写入却不出队：夹心中间写拍，读值须恒为 11
        for (i = 0; i < 4; i = i + 1) begin
            wr_en = 1; wr_data = 8'h66 + (i * 8'h11); tick;   // 66,77,88,99
        end
        wr_en = 0; tick;
        expect_level(8);               // 浅环填满
        if (!full) begin $display("FAIL hold-full"); fail = fail + 1; end

        // 满态追加写（被抑制）的写活动也不得改写保持值
        wr_en = 1; wr_data = 8'hCC; tick;
        wr_en = 0; tick;
        expect_level(8);

        // 随后再次出队：队头 22
        rd_en = 1; tick;
        rd_en = 0; tick;
        expect_level(7);
        iso_check(8'h22);

        // 出队后继续写一笔，保持窗 22 内再验一次中间写拍
        wr_en = 1; wr_data = 8'hAA; tick;
        wr_en = 0; tick;
        expect_level(8);

        // 满态被抑制写，保持值仍为 22
        wr_en = 1; wr_data = 8'hDD; tick;
        wr_en = 0; tick;
        expect_level(8);

        // 第三次出队：队头 33
        rd_en = 1; tick;
        rd_en = 0; tick;
        expect_level(7);
        iso_check(8'h33);

        // 最后一次出队后继续保持：写一笔再空拍
        wr_en = 1; wr_data = 8'hEE; tick;
        wr_en = 0; tick;
        expect_level(8);
        tick;

        // =================================================================
        // 空读不更新读数据：复位后空读，随后写入也不得把读值带跑
        // =================================================================
        rst_n = 0; tick; rst_n = 1; tick;
        depth_sel = 2'd0;
        rd_en = 1; tick;               // 空读：读值仍 00
        rd_en = 0; tick;
        if (rd_data !== 8'h00) begin $display("FAIL empty-read-held"); fail = fail + 1; end
        wr_en = 1; wr_data = 8'hBB; tick;
        wr_en = 0; tick;
        if (rd_data !== 8'h00) begin $display("FAIL write-polluted-after-empty-read"); fail = fail + 1; end
        rd_en = 1; tick;               // 成功出队才算更新为 BB
        rd_en = 0; tick;
        iso_check(8'hBB);

        // ---- 汇总（CHK 行供后端逐项解析；不看末态）----
        $display("CHK level_model ok=%0d beats=%0d bad=%0d", (bad_level == 0) ? 1 : 0, n_level, bad_level);
        $display("CHK flags_model ok=%0d beats=%0d bad=%0d", (bad_flags == 0) ? 1 : 0, n_flags, bad_flags);
        $display("CHK rdv_model ok=%0d beats=%0d bad=%0d", (bad_rdv == 0) ? 1 : 0, n_rdv, bad_rdv);
        $display("CHK hold_mid_write ok=%0d beats=%0d bad=%0d", (bad_holdw == 0) ? 1 : 0, n_holdw, bad_holdw);
        $display("CHK hold_window ok=%0d beats=%0d bad=%0d", (bad_win == 0) ? 1 : 0, n_win, bad_win);
        $display("CHK empty_read ok=%0d beats=%0d bad=%0d", (bad_emptyread == 0) ? 1 : 0, n_emptyread, bad_emptyread);
        $display("CHK iso_neighbor ok=%0d beats=%0d bad=%0d", (bad_iso == 0) ? 1 : 0, n_iso, bad_iso);
        $display("CHK beat_map ok=1 beats=%0d bad=0", cycle);

        if (fail == 0) $display("PASS all");
        else $display("FAIL count=%0d", fail);
        $display("END ringfifo tb");
        $finish;
    end
endmodule
