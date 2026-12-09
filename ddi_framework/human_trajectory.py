# -*- coding: utf-8 -*-
"""
人手拖动轨迹引擎。

本模块提供滑块验证码拖动的仿人轨迹生成、变速缺口映射仿真与闭环对齐控制器，
全部计算离线完成，供浏览器注入类验证码攻坚共用。
"""

# 导入数学模块。
import math

# 导入随机数模块。
import random

# 导入轻量级记录类型。
from collections import namedtuple

# 导入类型标注对象。
from typing import Callable, Dict, List

# 定义单步轨迹记录：横向位移、纵向位移、耗时毫秒。
TrajectoryStep = namedtuple("TrajectoryStep", ["dx", "dy", "dt_ms"])

# 定义拖动计划记录：轨迹步、起手停顿、计划终点、过冲峰、总耗时。
DragPlan = namedtuple("DragPlan", ["steps", "leading_pause_ms", "target_pointer", "peak_pointer", "duration_ms"])

# 定义闭环运行结果记录：轨迹步、指针路径、拼图路径、最终误差、是否对齐、阶段标记。
ClosedLoopResult = namedtuple("ClosedLoopResult", ["steps", "pointer_path", "piece_path", "final_error", "success", "phase_marks"])


class VariableSpeedMapping:
    """
    变速缺口映射仿真器。

    以随机分段斜率的单调曲线模拟「拼图块移动速度 ≠ 指针拖动速度」的动态机制：
    指针匀速推进时拼图块时快时慢，与真人观察到的验证码行为一致。

    :param total_pointer: 指针行程总宽度（像素）。
    :type total_pointer: float
    :param total_piece: 拼图块行程总宽度（像素）。
    :type total_piece: float
    :param seed: 随机种子，None 表示系统熵源。
    :type seed: int | None
    :return: 变速映射仿真器实例。
    :rtype: VariableSpeedMapping
    """

    def __init__(self, total_pointer, total_piece, seed=None):

        # 保存指针行程总宽度。
        self.total_pointer = float(total_pointer)

        # 保存拼图块行程总宽度。
        self.total_piece = float(total_piece)

        # 初始化映射曲线锚点列表。
        self.anchor_points = [(0.0, 0.0)]

        # 初始化可复现随机源。
        self.random_source = random.Random(seed)

        # 构建随机分段斜率的映射曲线。
        self._build_curve()

    def _build_curve(self):
        """
        构建随机分段斜率的单调映射曲线。

        曲线满足 F(0)=0、F(1)=1 且全程单调不减，段间斜率差异即时快时慢的变速效果。

        :return: None。
        :rtype: None
        """

        # 随机划分 3 至 6 段斜率区。
        segment_count = self.random_source.randint(3, 6)

        # 生成区段边界比例点并排序。
        cut_points = sorted(self.random_source.uniform(0.1, 0.92) for _ in range(segment_count - 1))

        # 组合完整边界序列（首 0 尾 1）。
        boundaries = [0.0] + cut_points + [1.0]

        # 初始化各段原始斜率列表。
        raw_slopes = []

        # 遍历每段生成随机斜率，覆盖快慢谱系。
        for segment_index in range(segment_count):

            # 以幂次放大抽取斜率，制造数十倍的快慢差。
            slope_value = self.random_source.uniform(0.3, 2.6) ** 2.8

            # 保存当前段斜率并夹紧下界。
            raw_slopes.append(max(0.05, slope_value))

        # 计算每段的加权份额（宽度 × 斜率）。
        segment_weights = [(boundaries[index + 1] - boundaries[index]) * raw_slopes[index] for index in range(segment_count)]

        # 计算权重总和用于归一化。
        weight_total = sum(segment_weights) or 1.0

        # 初始化拼图累计比例。
        cumulative_ratio = 0.0

        # 遍历每段换算累计锚点。
        for segment_index in range(segment_count):

            # 累加归一化拼图比例。
            cumulative_ratio += segment_weights[segment_index] / weight_total

            # 追加映射曲线锚点（终点强制 1.0 兜底浮点误差）。
            self.anchor_points.append((boundaries[segment_index + 1], min(1.0, cumulative_ratio) if segment_index < segment_count - 1 else 1.0))

    def piece_position(self, pointer_x):
        """
        读取指定指针位置对应的拼图块位置。

        :param pointer_x: 当前指针横坐标（像素）。
        :type pointer_x: float
        :return: 拼图块横坐标（像素）。
        :rtype: float
        """

        # 归一化指针行程比例并夹紧。
        pointer_ratio = min(1.0, max(0.0, pointer_x / self.total_pointer)) if self.total_pointer > 0 else 1.0

        # 遍历锚点定位所在区段。
        for anchor_index in range(len(self.anchor_points) - 1):

            # 读取区段左右锚点。
            left_point = self.anchor_points[anchor_index]

            # 读取区段右锚点。
            right_point = self.anchor_points[anchor_index + 1]

            # 判断指针比例是否落在当前区段。
            if pointer_ratio <= right_point[0] + 1e-9:

                # 计算区段宽度并防除零。
                segment_span = (right_point[0] - left_point[0]) or 1e-9

                # 计算区段内插值比例并夹紧。
                local_ratio = min(1.0, max(0.0, (pointer_ratio - left_point[0]) / segment_span))

                # 线性插值拼图比例。
                piece_ratio = left_point[1] + (right_point[1] - left_point[1]) * local_ratio

                # 返回像素坐标拼图位置。
                return piece_ratio * self.total_piece

        # 越界兜底返回拼图行程终点。
        return self.total_piece


class HumanTrajectoryEngine:
    """
    仿人手拖动轨迹引擎。

    以最小急动度曲线为骨架，叠加速度扰动、手抖、起手迟滞、过冲回拉与随机停顿，
    生成符合人手运动学特征的拖动轨迹；支持指定随机种子实现可复现仿真。

    :param seed: 随机种子，None 表示系统熵源。
    :type seed: int | None
    :return: 轨迹引擎实例。
    :rtype: HumanTrajectoryEngine
    """

    def __init__(self, seed=None):

        # 保存可复现随机源。
        self.random_source = random.Random(seed)

    def _minimum_jerk_ratio(self, progress_ratio):
        """
        计算最小急动度运动曲线的位移比例。

        :param progress_ratio: 归一化时间进度，取值 0 至 1。
        :type progress_ratio: float
        :return: 归一化位移比例。
        :rtype: float
        """

        # 夹紧时间进度到合法区间。
        clamped_ratio = min(1.0, max(0.0, progress_ratio))

        # 计算 Flash-Hogan 五次多项式位移曲线。
        displacement_ratio = 10 * clamped_ratio ** 3 - 15 * clamped_ratio ** 4 + 6 * clamped_ratio ** 5

        # 返回位移比例。
        return displacement_ratio

    def _estimate_duration(self, pointer_distance):
        """
        依据拖动距离估算人手总耗时。

        :param pointer_distance: 指针计划行程（像素）。
        :type pointer_distance: float
        :return: 总耗时（毫秒）。
        :rtype: float
        """

        # 按距离线性放大基础耗时并叠加随机抖动。
        duration_ms = 420 + 3.4 * abs(pointer_distance) + self.random_source.gauss(0, 80)

        # 夹紧总耗时到人类合理区间。
        return min(1800.0, max(500.0, duration_ms))

    def build_drag(self, pointer_distance, duration_ms=None, overshoot=True):
        """
        构建全程仿人开环拖动轨迹。

        :param pointer_distance: 指针计划行程（像素，正值向右）。
        :type pointer_distance: float
        :param duration_ms: 总耗时（毫秒），None 表示按距离自动估算。
        :type duration_ms: float | None
        :param overshoot: 是否叠加过冲回拉段。
        :type overshoot: bool
        :return: 拖动计划。
        :rtype: DragPlan
        """

        # 按距离估算总耗时。
        total_ms = self._estimate_duration(pointer_distance) if duration_ms is None else float(duration_ms)

        # 初始化主段终点为计划终点。
        main_target = pointer_distance

        # 启用过冲且行程足够时外推主段终点。
        if overshoot and pointer_distance > 40:

            # 按 1.5% 至 4.5% 行程比例外推过冲峰。
            main_target = pointer_distance * (1.0 + self.random_source.uniform(0.015, 0.045))

        # 启用过冲时分配修正段耗时。
        correct_ms = total_ms * self.random_source.uniform(0.16, 0.26) if main_target != pointer_distance else 0.0

        # 计算主段净耗时。
        main_ms = total_ms - correct_ms

        # 生成主段轨迹步。
        steps = self._build_main_phase(main_target, main_ms)

        # 追加过冲回拉修正段。
        steps = steps + self._build_correction_phase(main_target, pointer_distance)

        # 抽取起手迟滞时长。
        leading_pause = round(self.random_source.uniform(90.0, 280.0), 1)

        # 返回完整拖动计划。
        return DragPlan(steps=steps, leading_pause_ms=leading_pause, target_pointer=round(pointer_distance, 2), peak_pointer=round(main_target, 2), duration_ms=round(total_ms, 1))

    def _build_main_phase(self, main_target, main_ms):
        """
        构建主段轨迹步（起手慢、中段快、临尾慢，含手抖、随机停顿与迟滞）。

        停顿与迟滞期间手保持原位（位移近似为零），运动仅发生在移动时间上，
        与真人「停顿不移动」的运动学特征一致。

        :param main_target: 主段指针终点（像素）。
        :type main_target: float
        :param main_ms: 主段耗时（毫秒）。
        :type main_ms: float
        :return: 主段轨迹步列表。
        :rtype: List[TrajectoryStep]
        """

        # 估算主段步数（平均步幅约 4 像素，保底 12 步）。
        step_count = max(12, int(abs(main_target) / 4.0))

        # 生成时间刻度与每步停顿配额。
        time_marks, pause_extras = self._build_time_marks(main_ms, step_count)

        # 抽取手抖频率（4 至 9 赫兹）。
        tremor_frequency = self.random_source.uniform(4.0, 9.0)

        # 抽取手抖初相。
        tremor_phase = self.random_source.uniform(0.0, 6.283)

        # 抽取整程纵向漂移倾向。
        y_drift_total = self.random_source.uniform(-0.9, 0.9)

        # 初始化纵向累计漂移。
        y_accumulated = 0.0

        # 初始化轨迹步暂存列表（先算位移后补耗时）。
        drafts = []

        # 初始化累计运动时间比例（仅移动时间推进位移）。
        motion_progress = 0.0

        # 初始化上一步位移比例。
        previous_ratio = 0.0

        # 遍历时间刻度生成每一步。
        for mark_index, mark_ms in enumerate(time_marks):

            # 读取本步停顿配额（毫秒）。
            pause_ms = pause_extras[mark_index]

            # 计算本步移动耗时（总耗时减停顿）。
            moving_ms = max(0.0, (mark_ms - (time_marks[mark_index - 1] if mark_index > 0 else 0.0)) - pause_ms)

            # 累计运动时间比例。
            motion_progress += moving_ms / main_ms if main_ms > 0 else 1.0

            # 读取当前运动进度对应的位移比例。
            current_ratio = self._minimum_jerk_ratio(motion_progress)

            # 计算本步名义位移。
            base_dx = (current_ratio - previous_ratio) * main_target

            # 判断本步是否处于移动状态。
            if moving_ms > 0.5:

                # 叠加速度扰动并夹紧（保形不破坏慢起快中慢尾）。
                step_dx = base_dx * min(1.55, max(0.6, 1.0 + self.random_source.gauss(0, 0.11)))

                # 叠加低幅手抖分量。
                step_dx += 0.35 * math.sin(tremor_frequency * motion_progress * 6.283 + tremor_phase)

                # 防止单步回退破坏单调推进。
                step_dx = max(0.05, step_dx)

            # 停顿步手保持原位，仅保留亚像素级静息微抖。
            else:

                # 静息微抖位移。
                step_dx = max(0.0, self.random_source.gauss(0.02, 0.02))

            # 生成纵向微抖并累计漂移。
            y_accumulated += self.random_source.gauss(0, 0.5) + y_drift_total / step_count

            # 夹紧纵向累计漂移到人手幅度。
            y_accumulated = min(6.5, max(-6.5, y_accumulated))

            # 保存本步位移与时刻。
            drafts.append((step_dx, y_accumulated, mark_ms))

            # 更新上一步位移比例。
            previous_ratio = current_ratio

        # 计算主段累计位移。
        sum_dx = sum(draft[0] for draft in drafts)

        # 累计位移有效时按计划终点整段等比缩放（形状与噪声特征保持，峰位精确钉死）。
        if drafts and sum_dx > 0:

            # 计算等比缩放系数。
            scale_factor = main_target / sum_dx

            # 逐份缩放步幅。
            drafts = [(draft[0] * scale_factor, draft[1], draft[2]) for draft in drafts]

        # 将累计时刻差分为每步耗时并落地轨迹步。
        steps = self._attach_durations(drafts)

        # 返回主段轨迹步。
        return steps

    def _build_time_marks(self, phase_ms, step_count):
        """
        构建递增时间刻度与每步停顿配额（含随机停顿与中间迟滞）。

        :param phase_ms: 阶段总耗时（毫秒）。
        :type phase_ms: float
        :param step_count: 步数。
        :type step_count: int
        :return: 累计时刻列表与每步停顿毫秒配额列表。
        :rtype: Tuple[List[float], List[float]]
        """

        # 初始化每步基础耗时列表。
        durations = []

        # 初始化每步停顿配额列表。
        pause_extras = [0.0] * step_count

        # 遍历生成每步基础耗时。
        for step_index in range(step_count):

            # 抽取基础步耗时（约 12 至 18 毫秒）。
            base_dt = min(34.0, max(7.0, self.random_source.gauss(15.0, 3.5)))

            # 以小概率注入短暂停顿。
            if self.random_source.random() < 0.055:

                # 记录停顿配额。
                pause_extras[step_index] += self.random_source.uniform(45.0, 170.0)

            # 保存本步耗时（基础与停顿合计）。
            durations.append(base_dt + pause_extras[step_index])

        # 步数足够时以大概率在中段注入一次较长的手迟滞。
        if step_count >= 8 and self.random_source.random() < 0.7:

            # 抽取迟滞插入位置（30% 至 70% 步程）。
            pause_index = self.random_source.randint(int(step_count * 0.3), int(step_count * 0.7))

            # 记录迟滞配额。
            pause_extras[pause_index] += self.random_source.uniform(140.0, 380.0)

            # 同步补足该步总耗时。
            durations[pause_index] += pause_extras[pause_index]

        # 计算归一化缩放系数。
        scale_factor = phase_ms / sum(durations) if sum(durations) > 0 else 1.0

        # 按比例缩放每步耗时与停顿配额。
        scaled_durations = [duration * scale_factor for duration in durations]

        # 同步缩放停顿配额。
        pause_extras = [extra * scale_factor for extra in pause_extras]

        # 初始化累计时刻列表。
        time_marks = []

        # 初始化累计运行时刻。
        running_ms = 0.0

        # 遍历生成累计时刻。
        for duration in scaled_durations:

            # 累加时刻。
            running_ms += duration

            # 保存累计时刻。
            time_marks.append(running_ms)

        # 返回累计时刻列表与停顿配额列表。
        return time_marks, pause_extras

    def _attach_durations(self, drafts):
        """
        将累计时刻差分为每步耗时并落地轨迹步。

        :param drafts: 位移与时刻暂存元组列表。
        :type drafts: List[Tuple[float, float, float]]
        :return: 轨迹步列表。
        :rtype: List[TrajectoryStep]
        """

        # 初始化输出轨迹步列表。
        steps = []

        # 初始化上一时刻起点。
        previous_mark = 0.0

        # 初始化上一步纵向累计漂移。
        previous_y = 0.0

        # 遍历暂存元组逐个落地。
        for step_dx, y_absolute, mark_ms in drafts:

            # 计算本步耗时。
            step_dt = mark_ms - previous_mark

            # 计算本步纵向位移（相邻累计漂移差分）。
            step_dy = y_absolute - previous_y

            # 追加轨迹步。
            steps.append(TrajectoryStep(round(step_dx, 2), round(step_dy, 2), round(step_dt, 2)))

            # 更新上一时刻。
            previous_mark = mark_ms

            # 更新上一步纵向累计漂移。
            previous_y = y_absolute

        # 返回轨迹步列表。
        return steps

    def _build_correction_phase(self, main_target, final_target):
        """
        构建过冲后的回拉修正段。

        :param main_target: 主段过冲峰位置（像素）。
        :type main_target: float
        :param final_target: 最终目标位置（像素）。
        :type final_target: float
        :return: 修正段轨迹步列表。
        :rtype: List[TrajectoryStep]
        """

        # 计算需要回拉的位移。
        pull_back = final_target - main_target

        # 无需回拉时返回空段。
        if abs(pull_back) < 0.5:

            # 返回空修正段。
            return []

        # 抽取修正步数（3 至 6 步）。
        correct_count = self.random_source.randint(3, 6)

        # 初始化修正段轨迹步。
        correct_steps = []

        # 遍历生成回拉步。
        for step_index in range(correct_count):

            # 按份额抽取本步回拉位移。
            step_dx = pull_back / correct_count * self.random_source.uniform(0.75, 1.25)

            # 最后一步用残差补齐落点。
            if step_index == correct_count - 1:

                # 计算剩余回拉残差。
                step_dx = pull_back - sum(step.dx for step in correct_steps)

            # 生成纵向微抖。
            step_dy = self.random_source.gauss(0, 0.4)

            # 追加慢速回拉步。
            correct_steps.append(TrajectoryStep(round(step_dx, 2), round(step_dy, 2), round(self.random_source.uniform(26.0, 62.0), 2)))

        # 返回修正段轨迹步。
        return correct_steps


class TemplateTrajectoryEngine(HumanTrajectoryEngine):
    """
    使用真人轨迹模板的轨迹引擎。

    模板提供每步时间与纵向往复，闭环控制器仍按碎片实测位置修正横向往复，
    不把模板位移当作碎片实际位移。

    :param template: 含 pointermove 事件序列的模板数据。
    :type template: Dict
    :param seed: 随机种子。
    :type seed: int | None
    :return: 模板轨迹引擎实例。
    :rtype: TemplateTrajectoryEngine
    """

    def __init__(self, template, seed=None):

        # 继承通用轨迹引擎的随机源。
        super().__init__(seed=seed)

        # 只保留真人移动事件，按下与松开由浏览器流程单独执行。
        self.events = [event for event in (template.get("events") or []) if event.get("type") == "pointermove"]
        self.template = template

    def build_drag(self, pointer_distance, duration_ms=None, overshoot=True):
        """
        按目标手柄距离缩放真人模板轨迹。

        :param pointer_distance: 手柄计划位移。
        :type pointer_distance: float
        :param duration_ms: 可选总耗时，默认保留真人节奏。
        :type duration_ms: float | None
        :param overshoot: 是否使用模板自带的过冲回拉。
        :type overshoot: bool
        :return: 真人模板拖动计划。
        :rtype: DragPlan
        """

        # 模板事件不足时回退通用仿人曲线。
        if len(self.events) < 2:

            # 调用通用轨迹生成。
            return super().build_drag(pointer_distance, duration_ms=duration_ms, overshoot=overshoot)

        # 读取真人移动事件的起始坐标与位移。
        first_event = self.events[0]
        base_x = float(first_event["x"])
        base_y = float(first_event["y"])
        template_distance = float(self.template.get("distance_px") or (float(self.events[-1]["x"]) - base_x))

        # 模板无有效位移时回退通用仿人曲线。
        if abs(template_distance) < 1e-6:

            # 调用通用轨迹生成。
            return super().build_drag(pointer_distance, duration_ms=duration_ms, overshoot=overshoot)

        # 计算横向缩放与可选时间缩放。
        distance_scale = float(pointer_distance) / template_distance
        template_duration = float(self.events[-1]["t"] or 1.0)
        time_scale = float(duration_ms) / template_duration if duration_ms is not None else 1.0

        # 初始化差分基准与输出轨迹。
        previous_x = base_x
        previous_y = base_y
        previous_t = float(first_event["t"])
        steps = []

        # 将真人绝对事件转换为控制器使用的逐步位移。
        for event in self.events[1:]:

            # 读取当前真人事件。
            current_x = float(event["x"])
            current_y = float(event["y"])
            current_t = float(event["t"])

            # 生成横向缩放位移、原始纵向往复与真人耗时。
            step_dx = (current_x - previous_x) * distance_scale
            step_dy = current_y - previous_y
            step_dt = (current_t - previous_t) * time_scale
            steps.append(TrajectoryStep(round(step_dx, 2), round(step_dy, 2), round(step_dt, 2)))

            # 更新差分基准。
            previous_x = current_x
            previous_y = current_y
            previous_t = current_t

        # 计算模板过冲峰值。
        peak_pointer = max((float(event["x"]) - base_x) * distance_scale for event in self.events)

        # 返回带真人起手停顿的轨迹计划。
        return DragPlan(
            steps=steps,
            leading_pause_ms=round(float(first_event["t"]) * time_scale, 2),
            target_pointer=round(float(pointer_distance), 2),
            peak_pointer=round(peak_pointer, 2),
            duration_ms=round(template_duration * time_scale, 2),
        )


class ClosedLoopController:
    """
    变速缺口闭环对齐控制器。

    以仿人开环轨迹为主推进段，逐帧测量拼图块实际位置，在线估计「指针-拼图」增益，
    主段步长按在线增益保守融合，收敛段以微步对齐，最终在容差内松开。

    :param engine: 仿人轨迹引擎实例。
    :type engine: HumanTrajectoryEngine
    :param gap_x: 缺口目标位置（拼图块需到达的横向坐标，像素）。
    :type gap_x: float
    :param measure_piece_x: 拼图块位置测量回调，入参当前指针横坐标，返回拼图块横坐标。
    :type measure_piece_x: Callable[[float], float]
    :param slider_max: 指针最大可用行程（像素）。
    :type slider_max: float
    :param tolerance_px: 对齐容差（像素）。
    :type tolerance_px: float
    :param seed: 随机种子，None 表示系统熵源。
    :type seed: int | None
    :return: 闭环控制器实例。
    :rtype: ClosedLoopController
    """

    # 定义单次闭环最大轨迹步数守卫。
    MAX_STEPS = 400

    def __init__(self, engine, gap_x, measure_piece_x, slider_max=320.0, tolerance_px=2.5, seed=None):

        # 保存轨迹引擎。
        self.engine = engine

        # 保存缺口目标位置。
        self.gap_x = float(gap_x)

        # 保存拼图位置测量回调。
        self.measure_piece_x = measure_piece_x

        # 保存指针最大行程。
        self.slider_max = float(slider_max)

        # 保存对齐容差。
        self.tolerance_px = float(tolerance_px)

        # 初始化控制器内部随机源。
        self.random_source = random.Random(seed)

    def run(self, on_step=None, initial_piece_x=None):
        """
        执行闭环拖动并输出完整轨迹。

        :param on_step: 单步执行回调（可选），签名为 (pointer_x, dy, dt_ms)，运行时用于派发真实鼠标事件；
            仿真场景传 None（不派发、不等待）。
        :type on_step: Callable[[float, float, float], None] | None
        :param initial_piece_x: 拼图块初始横坐标（可选），None 表示由测量回调读取。
        :type initial_piece_x: float | None
        :return: 闭环运行结果。
        :rtype: ClosedLoopResult
        """

        # 初始化在线增益估计（初始假设 1:1）。
        gain_estimate = 1.0

        # 初始化指针当前位置。
        pointer_x = 0.0

        # 读取拼图块初始位置（外部给定时不再测量）。
        piece_current = initial_piece_x if initial_piece_x is not None else self.measure_piece_x(pointer_x)

        # 计算拼图块需走完的净距离。
        piece_needed = self.gap_x - piece_current

        # 拼图初始位置已在容差内时直接返回退化结果。
        if abs(piece_needed) <= self.tolerance_px:

            # 返回零步退化结果。
            return ClosedLoopResult([], [pointer_x], [piece_current], abs(piece_needed), True, {"phase": "already_aligned"})

        # 按当前增益估计主推进距离（预留 4% 推进余量防欠冲）。
        planned_pointer = min(self.slider_max * 0.9, max(20.0, piece_needed / max(gain_estimate, 0.05) * 1.04))

        # 生成主推进段仿人轨迹计划（不带开环过冲回拉，闭环自行管理对齐）。
        plan = self.engine.build_drag(planned_pointer, overshoot=False)

        # 运行时存在步回调时先执行起手停顿。
        if on_step:

            # 按计划起手迟滞休眠（零位移回调）。
            on_step(0.0, 0.0, plan.leading_pause_ms)

        # 初始化轨迹步输出列表。
        steps: List[TrajectoryStep] = []

        # 初始化指针路径记录。
        pointer_path = [pointer_x]

        # 初始化拼图路径记录。
        piece_path = [piece_current]

        # 初始化阶段标记表。
        phase_marks: Dict[str, int] = {"main_start": 0}

        # 记录上一帧拼图位置用于增益测量。
        previous_piece = piece_current

        # 主推进段逐步执行。
        for plan_step in plan.steps:

            # 步数守卫熔断。
            if len(steps) >= self.MAX_STEPS:

                # 跳出主推进循环。
                break

            # 读取拼图块剩余距离。
            piece_remaining = self.gap_x - piece_current

            # 进入对齐容差时切出主推进段。
            if abs(piece_remaining) <= self.tolerance_px:

                # 跳出主推进循环。
                break

            # 拼图块过冲越过容差时立即切出，交由收敛段回拉。
            if piece_remaining < -self.tolerance_px:

                # 跳出主推进循环。
                break

            # 依据剩余距离与在线增益换算期望指针步幅。
            expected_pointer_step = piece_remaining / max(gain_estimate, 0.05)

            # 融合计划形状与在线期望，输出保守推进步长。
            step_dx = self._blend_step(plan_step.dx, expected_pointer_step, piece_remaining)

            # 计算推进后的指针位置并夹紧滑条右界。
            new_pointer_x = min(self.slider_max, pointer_x + step_dx)

            # 计算本步实际指针位移。
            pointer_delta = new_pointer_x - pointer_x

            # 更新指针位置。
            pointer_x = new_pointer_x

            # 存在步回调时先派发移动并按人手节奏等待。
            if on_step:

                # 派发单步移动事件。
                on_step(pointer_x, plan_step.dy, plan_step.dt_ms)

            # 测量推进后的拼图块位置。
            piece_current = self.measure_piece_x(pointer_x)

            # 计算本步拼图位移。
            piece_delta = piece_current - previous_piece

            # 指针有效位移时在线更新增益估计。
            if abs(pointer_delta) > 0.3:

                # 指数滑动平均融合新增益测量。
                gain_estimate = 0.7 * gain_estimate + 0.3 * (piece_delta / pointer_delta)

            # 追加轨迹步（步耗沿用计划的人手节奏）。
            steps.append(TrajectoryStep(round(pointer_delta, 2), plan_step.dy, plan_step.dt_ms))

            # 记录指针路径。
            pointer_path.append(pointer_x)

            # 记录拼图路径。
            piece_path.append(piece_current)

            # 更新上一帧拼图位置。
            previous_piece = piece_current

        # 标记收敛段起点。
        phase_marks["fine_start"] = len(steps)

        # 执行微步对齐直至容差内（以最近一次实测增益为准）。
        self._run_fine_alignment(steps, pointer_path, piece_path, pointer_x, piece_current, gain_estimate, previous_piece, on_step)

        # 抽取松手前凝视停顿时长。
        settle_dt_ms = round(self.random_source.uniform(140.0, 340.0), 2)

        # 运行时存在步回调时执行凝视停顿。
        if on_step:

            # 按凝视停顿时长休眠。
            on_step(pointer_path[-1], 0.0, settle_dt_ms)

        # 追加松手前凝视停顿步。
        steps.append(TrajectoryStep(0.0, 0.0, settle_dt_ms))

        # 读取最终对齐误差。
        final_error = abs(self.gap_x - piece_path[-1])

        # 判定闭环是否成功。
        success = final_error <= self.tolerance_px

        # 返回闭环运行结果。
        return ClosedLoopResult(steps=steps, pointer_path=pointer_path, piece_path=piece_path, final_error=round(final_error, 2), success=success, phase_marks=phase_marks)

    def _blend_step(self, plan_dx, expected_pointer_step, piece_remaining):
        """
        融合计划形状与在线期望步幅，输出保守推进步长。

        :param plan_dx: 开环计划步幅（像素）。
        :type plan_dx: float
        :param expected_pointer_step: 按增益换算的期望指针步幅（像素）。
        :type expected_pointer_step: float
        :param piece_remaining: 拼图块剩余距离（像素）。
        :type piece_remaining: float
        :return: 实际推进步长（像素）。
        :rtype: float
        """

        # 取计划步幅与期望步幅的较小值，防大步冲过缺口。
        conservative_step = min(plan_dx, max(0.6, expected_pointer_step))

        # 剩余距离不足 8 像素时切微步档。
        if abs(piece_remaining) < 8.0:

            # 输出微步推进。
            return min(1.6, max(0.35, conservative_step))

        # 常规推进时输出夹紧后的步长。
        return min(12.0, max(0.5, conservative_step))

    def _run_fine_alignment(self, steps, pointer_path, piece_path, pointer_x, piece_current, gain_estimate, previous_piece, on_step=None):
        """
        执行收敛段：以最近一次实测增益做比例阻尼微步对齐与超调回拉，直至拼图块进入容差。

        :param steps: 轨迹步输出列表（就地追加）。
        :type steps: List[TrajectoryStep]
        :param pointer_path: 指针路径记录（就地追加）。
        :type pointer_path: List[float]
        :param piece_path: 拼图路径记录（就地追加）。
        :type piece_path: List[float]
        :param pointer_x: 收敛段起始指针位置。
        :type pointer_x: float
        :param piece_current: 收敛段起始拼图位置。
        :type piece_current: float
        :param gain_estimate: 在线增益估计（历史融合值，兜底用）。
        :type gain_estimate: float
        :param previous_piece: 收敛段起始前一帧拼图位置。
        :type previous_piece: float
        :param on_step: 单步执行回调（可选），运行时派发真实鼠标事件。
        :type on_step: Callable[[float, float, float], None] | None
        :return: None。
        :rtype: None
        """

        # 初始化收敛段步数守卫。
        fine_guard = 0

        # 记录上一帧拼图位置。
        previous_piece_ref = previous_piece

        # 初始化最近一次实测增益（沿用历史估计兜底）。
        fresh_gain = gain_estimate if gain_estimate > 0.05 else 0.5

        # 收敛段循环直至容差内或守卫耗尽。
        while fine_guard < 300 and len(steps) < self.MAX_STEPS + 300:

            # 读取当前拼图剩余距离。
            piece_remaining = self.gap_x - piece_current

            # 容差内立即收尾。
            if abs(piece_remaining) <= self.tolerance_px:

                # 跳出收敛循环。
                break

            # 依据剩余方向计算本步符号。
            move_sign = 1.0 if piece_remaining > 0 else -1.0

            # 依据剩余距离与最新实测增益按比例阻尼换算期望微步（拼图空间走剩余的 45% 至 85%，杜绝反复过冲）。
            expected_step = abs(piece_remaining) / max(fresh_gain, 0.05) * self.random_source.uniform(0.45, 0.85)

            # 夹紧微步步长到人手微调幅度。
            micro_step = min(1.8, max(0.35, expected_step)) * move_sign

            # 计算推进后的指针位置并夹紧滑条边界。
            pointer_x = min(self.slider_max, max(0.0, pointer_x + micro_step))

            # 预抽本步纵向微抖（派发与记录共用同一值）。
            fine_dy = self.random_source.gauss(0, 0.35)

            # 预抽本步耗时（派发与记录共用同一值）。
            fine_dt = round(self.random_source.uniform(24.0, 58.0), 2)

            # 存在步回调时先派发移动并按人手节奏等待。
            if on_step:

                # 派发单步移动事件。
                on_step(pointer_x, fine_dy, fine_dt)

            # 测量推进后的拼图位置。
            piece_current = self.measure_piece_x(pointer_x)

            # 计算本步拼图位移。
            piece_delta = piece_current - previous_piece_ref

            # 计算本步指针位移。
            pointer_delta = pointer_x - (pointer_path[-1] if pointer_path else 0.0)

            # 微步也需纳入测量，避免高增益后一直原地小步挪动。
            if abs(pointer_delta) > 0.05:

                # 计算本步瞬时增益。
                instant_gain = piece_delta / pointer_delta

                # 校验瞬时增益方向有效时才采纳。
                if instant_gain > 0:

                    # 平滑融合瞬时增益并夹紧异常值，不让一次突然加速主导后续全程。
                    fresh_gain = min(2.0, max(0.2, 0.65 * fresh_gain + 0.35 * instant_gain))

                    # 指数滑动平均融合历史估计。
                    gain_estimate = 0.7 * gain_estimate + 0.3 * instant_gain

            # 追加微步轨迹（慢速人手节奏）。
            steps.append(TrajectoryStep(round(pointer_delta, 2), round(fine_dy, 2), fine_dt))

            # 记录指针路径。
            pointer_path.append(pointer_x)

            # 记录拼图路径。
            piece_path.append(piece_current)

            # 更新上一帧拼图位置。
            previous_piece_ref = piece_current

            # 累加守卫。
            fine_guard += 1


class TrajectoryMetrics:
    """
    轨迹人性化指标统计器。

    提供开环轨迹与闭环轨迹的人手特征度量，供离线自测与质量守门使用。

    :return: 指标统计器实例。
    :rtype: TrajectoryMetrics
    """

    @staticmethod
    def speed_values(steps):
        """
        计算每步速度序列（像素每毫秒）。

        :param steps: 轨迹步列表。
        :type steps: List[TrajectoryStep]
        :return: 速度序列。
        :rtype: List[float]
        """

        # 遍历计算每步速度。
        return [abs(step.dx) / step.dt_ms if step.dt_ms > 0 else 0.0 for step in steps]

    @staticmethod
    def speed_cv(steps):
        """
        计算速度变异系数（非匀速程度）。

        :param steps: 轨迹步列表。
        :type steps: List[TrajectoryStep]
        :return: 速度变异系数。
        :rtype: float
        """

        # 读取速度序列。
        speeds = TrajectoryMetrics.speed_values(steps)

        # 计算速度均值。
        mean_speed = sum(speeds) / len(speeds) if speeds else 0.0

        # 均值为零时返回零变异。
        if mean_speed <= 0:

            # 返回零变异。
            return 0.0

        # 计算速度方差。
        variance = sum((speed - mean_speed) ** 2 for speed in speeds) / len(speeds)

        # 返回变异系数。
        return (variance ** 0.5) / mean_speed

    @staticmethod
    def y_std(steps):
        """
        计算纵向位移标准差（手抖幅度）。

        :param steps: 轨迹步列表。
        :type steps: List[TrajectoryStep]
        :return: 纵向位移标准差。
        :rtype: float
        """

        # 提取纵向位移序列。
        y_values = [step.dy for step in steps]

        # 计算纵向均值。
        y_mean = sum(y_values) / len(y_values) if y_values else 0.0

        # 计算纵向方差。
        variance = sum((value - y_mean) ** 2 for value in y_values) / len(y_values) if y_values else 0.0

        # 返回标准差。
        return variance ** 0.5

    @staticmethod
    def total_duration_ms(steps):
        """
        计算轨迹总耗时。

        :param steps: 轨迹步列表。
        :type steps: List[TrajectoryStep]
        :return: 总耗时（毫秒）。
        :rtype: float
        """

        # 累加每步耗时。
        return sum(step.dt_ms for step in steps)

    @staticmethod
    def path_length(steps):
        """
        计算指针路径总长度。

        :param steps: 轨迹步列表。
        :type steps: List[TrajectoryStep]
        :return: 路径总长（像素）。
        :rtype: float
        """

        # 累加每步横向位移绝对值。
        return sum(abs(step.dx) for step in steps)

    @staticmethod
    def has_overshoot(steps, target_pointer):
        """
        判定轨迹是否越过目标后回拉（过冲特征）。

        :param steps: 轨迹步列表。
        :type steps: List[TrajectoryStep]
        :param target_pointer: 最终目标指针位置（像素）。
        :type target_pointer: float
        :return: 是否存在过冲回拉。
        :rtype: bool
        """

        # 初始化累计指针位置。
        pointer_x = 0.0

        # 初始化历史峰值。
        peak_x = 0.0

        # 遍历累计指针位置。
        for step in steps:

            # 累加横向位移。
            pointer_x += step.dx

            # 更新峰值。
            peak_x = max(peak_x, pointer_x)

        # 峰值越过目标且终点回落到目标附近时判定过冲成立。
        return peak_x > target_pointer + 0.5 and abs(pointer_x - target_pointer) <= 3.0
