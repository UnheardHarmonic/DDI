# -*- coding: utf-8 -*-
"""
人手轨迹引擎离线测试。

覆盖变速映射单调性、开环轨迹人手特征、闭环收敛鲁棒性与退化路径，
全部离线运行，不产生任何网络访问。
"""

# 导入单元测试基类。
import unittest

# 导入轨迹引擎模块。
from ddi_framework.human_trajectory import ClosedLoopController, HumanTrajectoryEngine, TemplateTrajectoryEngine, TrajectoryMetrics, VariableSpeedMapping


class VariableSpeedMappingTest(unittest.TestCase):
    """
    变速缺口映射仿真器测试。
    """

    def test_curve_endpoints_and_monotonicity(self):
        """
        验证映射曲线端点收敛与全程单调不减。

        :return: None。
        :rtype: None
        """

        # 遍历多组随机种子采样验证。
        for seed in range(30):

            # 构建变速映射仿真器（指针行程 320，拼图行程 300）。
            mapping = VariableSpeedMapping(320.0, 300.0, seed=seed)

            # 断言起点收敛到零。
            self.assertAlmostEqual(mapping.piece_position(0.0), 0.0, places=6)

            # 断言终点收敛到拼图行程。
            self.assertAlmostEqual(mapping.piece_position(320.0), 300.0, places=6)

            # 初始化前一采样位置。
            previous_piece = mapping.piece_position(0.0)

            # 以 2 像素步长采样验证单调性。
            for pointer_x in [x * 2.0 for x in range(1, 161)]:

                # 读取当前采样拼图位置。
                current_piece = mapping.piece_position(pointer_x)

                # 断言拼图位置单调不减。
                self.assertGreaterEqual(current_piece, previous_piece - 1e-9, f"种子 {seed} 在 {pointer_x}px 处出现回退")

                # 更新前一采样位置。
                previous_piece = current_piece

    def test_speed_variation_exists(self):
        """
        验证指针匀速推进时拼图块速度存在显著快慢差异。

        :return: None。
        :rtype: None
        """

        # 遍历多组种子统计斜率谱系。
        for seed in range(20):

            # 构建变速映射仿真器。
            mapping = VariableSpeedMapping(320.0, 300.0, seed=seed)

            # 以固定指针步长采集拼图位移序列。
            piece_deltas = [mapping.piece_position(step * 16.0) - mapping.piece_position((step - 1) * 16.0) for step in range(1, 21)]

            # 计算最大与最小段位移比。
            speed_ratio = max(piece_deltas) / max(0.01, min(piece_deltas))

            # 断言快慢差异达到 3 倍以上（变速机制成立）。
            self.assertGreater(speed_ratio, 3.0, f"种子 {seed} 变速差异不足")


class HumanDragPlanTest(unittest.TestCase):
    """
    开环仿人轨迹测试。
    """

    def test_human_like_metrics(self):
        """
        验证开环轨迹具备非匀速、手抖、过冲回拉等人类特征。

        :return: None。
        :rtype: None
        """

        # 遍历典型拖动距离与随机种子组合。
        for distance in (150.0, 250.0, 320.0):

            # 构建轨迹引擎并生成拖动计划。
            plan = HumanTrajectoryEngine(seed=17).build_drag(distance)

            # 断言速度变异系数达到非匀速阈值。
            self.assertGreater(TrajectoryMetrics.speed_cv(plan.steps), 0.3, f"距离 {distance} 轨迹疑似匀速")

            # 断言存在纵向手抖。
            self.assertGreater(TrajectoryMetrics.y_std(plan.steps), 0.1, f"距离 {distance} 轨迹缺失手抖")

            # 断言总耗时落在人类合理区间。
            self.assertTrue(500.0 <= TrajectoryMetrics.total_duration_ms(plan.steps) <= 1800.0, f"距离 {distance} 总耗时越界")

            # 断言存在过冲回拉特征。
            self.assertTrue(TrajectoryMetrics.has_overshoot(plan.steps, plan.target_pointer), f"距离 {distance} 轨迹缺失过冲回拉")

            # 断言起手阶段速度显著低于全程均值（慢起特征）。
            speeds = TrajectoryMetrics.speed_values(plan.steps)

            # 计算前 15% 步的均速。
            head_speed = sum(speeds[: max(1, len(speeds) // 7)]) / max(1, len(speeds) // 7)

            # 计算全程均速。
            overall_speed = sum(speeds) / len(speeds)

            # 断言起手慢特征成立。
            self.assertLess(head_speed, overall_speed * 0.75, f"距离 {distance} 轨迹起手不够慢")

    def test_path_length_close_to_target(self):
        """
        验证轨迹净位移贴合计划行程（过冲被回拉抵消）。

        :return: None。
        :rtype: None
        """

        # 遍历多组种子验证净位移。
        for seed in range(10):

            # 构建拖动计划。
            plan = HumanTrajectoryEngine(seed=seed).build_drag(260.0)

            # 累加净位移。
            net_dx = sum(step.dx for step in plan.steps)

            # 断言净位移与目标行程偏差在 2 像素内。
            self.assertAlmostEqual(net_dx, plan.target_pointer, delta=2.0, msg=f"种子 {seed} 净位移偏差过大")

    def test_seed_reproducibility(self):
        """
        验证相同随机种子产出完全一致的轨迹。

        :return: None。
        :rtype: None
        """

        # 以相同种子构建两次拖动计划。
        plan_first = HumanTrajectoryEngine(seed=2026).build_drag(280.0)

        # 构建第二次拖动计划。
        plan_second = HumanTrajectoryEngine(seed=2026).build_drag(280.0)

        # 断言轨迹步完全一致。
        self.assertEqual(plan_first.steps, plan_second.steps)


class ClosedLoopControllerTest(unittest.TestCase):
    """
    变速缺口闭环控制器测试。
    """

    def test_convergence_across_random_mappings(self):
        """
        验证随机变速映射族下闭环全部收敛到容差内。

        :return: None。
        :rtype: None
        """

        # 遍历 40 组随机种子模拟不同风控变速策略。
        for seed in range(40):

            # 构建变速映射仿真器（缺口位置随种子变化）。
            mapping = VariableSpeedMapping(320.0, 300.0, seed=seed)

            # 依据种子推导缺口目标位置。
            gap_x = 80.0 + (seed * 37) % 180

            # 构建闭环控制器并执行拖动。
            result = ClosedLoopController(HumanTrajectoryEngine(seed=seed + 500), gap_x, mapping.piece_position, seed=seed).run()

            # 断言闭环收敛成功。
            self.assertTrue(result.success, f"种子 {seed} 未收敛，最终误差 {result.final_error}px")

            # 断言最终误差在容差内。
            self.assertLessEqual(result.final_error, 3.0, f"种子 {seed} 误差越界")

            # 断言指针行程未越出滑条右界。
            self.assertLessEqual(max(result.pointer_path), 320.0, f"种子 {seed} 指针越界")

            # 断言步数受守卫约束。
            self.assertLessEqual(len(result.steps), 480, f"种子 {seed} 步数超限")

    def test_extreme_slope_mapping_convergence(self):
        """
        验证手工构造的极端斜率映射（前段极缓后段极陡）仍可收敛。

        :return: None。
        :rtype: None
        """

        # 手工构建前缓后陡的极端映射。
        mapping = VariableSpeedMapping(320.0, 300.0, seed=7)

        # 覆盖锚点为极端形态（前 70% 行程只走 15%，后 30% 走完 85%）。
        mapping.anchor_points = [(0.0, 0.0), (0.7, 0.15), (1.0, 1.0)]

        # 构建闭环控制器并执行拖动。
        result = ClosedLoopController(HumanTrajectoryEngine(seed=11), 210.0, mapping.piece_position, seed=11).run()

        # 断言极端映射下收敛成功。
        self.assertTrue(result.success, f"极端映射未收敛，最终误差 {result.final_error}px")

    def test_overshoot_pull_back(self):
        """
        验证拼图块过冲时控制器以负向步回拉并收敛。

        :return: None。
        :rtype: None
        """

        # 构建贴缺口斜率跳变的映射函数（指针 150px 前恒等映射，之后拼图 6 倍速冲刺）。
        def steep_mapping(pointer_x):

            # 前段恒等映射（增益 1，与控制器初始假设一致）。
            if pointer_x <= 150.0:

                # 返回前段拼图位置。
                return pointer_x

            # 后段 6 倍速冲刺并夹紧上界。
            return min(150.0 + (pointer_x - 150.0) * 6.0, 400.0)

        # 构建闭环控制器（缺口 175 位于陡坡段，主段一步即可越过容差形成过冲）。
        result = ClosedLoopController(HumanTrajectoryEngine(seed=3), 175.0, steep_mapping, seed=3).run()

        # 断言实际发生了过冲（拼图路径峰值越过容差）。
        self.assertGreater(max(result.piece_path), 175.0 + 2.5, "测试场景未触发过冲")

        # 断言存在负向回拉步。
        self.assertTrue(any(step.dx < 0 for step in result.steps), "过冲场景缺失回拉步")

        # 断言回拉后收敛成功。
        self.assertTrue(result.success, f"过冲回拉未收敛，最终误差 {result.final_error}px")

    def test_already_aligned_degenerate_path(self):
        """
        验证缺口已在容差内时返回零步退化结果。

        :return: None。
        :rtype: None
        """

        # 构建恒等映射回调（拼图位置即指针位置）。
        identity_mapping = lambda pointer_x: pointer_x

        # 构建缺口恰在起点的闭环控制器。
        result = ClosedLoopController(HumanTrajectoryEngine(seed=1), 1.0, identity_mapping, seed=1).run()

        # 断言退化路径直接成功。
        self.assertTrue(result.success)

        # 断言无轨迹步。
        self.assertEqual(len(result.steps), 0)

    def test_main_phase_tremor_preserved(self):
        """
        验证闭环轨迹保留纵向手抖特征。

        :return: None。
        :rtype: None
        """

        # 构建线性映射回调。
        linear_mapping = lambda pointer_x: pointer_x * 0.9

        # 执行闭环拖动。
        result = ClosedLoopController(HumanTrajectoryEngine(seed=5), 180.0, linear_mapping, seed=5).run()

        # 断言闭环轨迹存在手抖。
        self.assertGreater(TrajectoryMetrics.y_std(result.steps), 0.1, "闭环轨迹缺失手抖")

        # 断言闭环轨迹非匀速。
        self.assertGreater(TrajectoryMetrics.speed_cv(result.steps), 0.3, "闭环轨迹疑似匀速")


class FineAlignmentGainTest(unittest.TestCase):
    """收敛段异常增益回归测试。"""

    def test_single_speed_spike_does_not_stall_alignment(self):
        """一次异常高增益不得让后续微步停滞。"""

        controller = ClosedLoopController(HumanTrajectoryEngine(seed=1), 100.0, lambda pointer: pointer * 0.8)
        steps = []
        pointer_path = [0.0]
        piece_path = [0.0]

        controller._run_fine_alignment(steps, pointer_path, piece_path, 0.0, 0.0, 1000.0, 0.0)

        self.assertLessEqual(abs(100.0 - piece_path[-1]), controller.tolerance_px)
        self.assertLessEqual(len(steps), 300)


class TemplateTrajectoryEngineTest(unittest.TestCase):
    """真人模板轨迹的位移、节奏与纵向往复测试。"""

    def test_template_scales_distance_without_copying_piece_position(self):
        """模板只缩放手柄轨迹，并保留真人时间与纵向移动。"""

        template = {
            "distance_px": 100.0,
            "events": [
                {"t": 90, "type": "pointerdown", "x": 10.0, "y": 20.0},
                {"t": 90, "type": "pointermove", "x": 10.0, "y": 20.0},
                {"t": 140, "type": "pointermove", "x": 40.0, "y": 22.0},
                {"t": 260, "type": "pointermove", "x": 110.0, "y": 18.0},
                {"t": 300, "type": "pointerup", "x": 110.0, "y": 18.0},
            ],
        }

        plan = TemplateTrajectoryEngine(template).build_drag(50.0)

        self.assertEqual(plan.leading_pause_ms, 90.0)
        self.assertEqual([step.dt_ms for step in plan.steps], [50.0, 120.0])
        self.assertAlmostEqual(sum(step.dx for step in plan.steps), 50.0)
        self.assertEqual(sum(step.dy for step in plan.steps), -2.0)
        self.assertEqual(plan.duration_ms, 260.0)


if __name__ == "__main__":

    # 直接运行时执行全部测试。
    unittest.main()
