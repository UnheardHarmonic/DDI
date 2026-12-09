# -*- coding: utf-8 -*-
"""
防封号频率闸门离线测试。

覆盖每日额度熔断、台账持久化、按日滚动与最小间隔窗口，全部离线运行，不产生任何网络访问。
"""

# 导入单元测试基类。
import unittest

# 导入临时目录工具。
import tempfile

# 导入操作系统接口模块。
import os

# 导入时间模块。
import time

# 导入日期工具。
from datetime import datetime, timedelta

# 导入防封号频率闸门。
from ddi_framework.aliyun_captcha_login import CaptchaFrequencyGuard


class CaptchaFrequencyGuardTest(unittest.TestCase):
    """
    防封号频率闸门测试。
    """

    # 定义测试前置准备。
    def setUp(self):
        """
        初始化独立台账文件。

        :return: None。
        :rtype: None
        """

        # 创建一次性临时目录。
        self.temp_dir = tempfile.mkdtemp(prefix="ddi_guard_test_")

        # 生成台账文件路径。
        self.ledger_path = os.path.join(self.temp_dir, "guard_ledger.json")

    # 定义测试后置清理。
    def tearDown(self):
        """
        清理临时台账目录。

        :return: None。
        :rtype: None
        """

        # 递归清理临时目录。
        import shutil

        # 执行清理。
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_page_load_limit_breaker(self):
        """
        验证页面加载达到每日上限后闸门熔断。

        :return: None。
        :rtype: None
        """

        # 构建上限为 2 次的闸门。
        guard = CaptchaFrequencyGuard(self.ledger_path, daily_page_limit=2)

        # 消耗首次额度。
        guard.record_page_load()

        # 消耗第二次额度。
        guard.record_page_load()

        # 第三次应触发熔断。
        with self.assertRaises(RuntimeError) as error_context:

            # 尝试越过额度校验。
            guard.ensure_page_load_allowed()

        # 断言熔断信息可辨识。
        self.assertIn("防封号闸门熔断", str(error_context.exception))

    def test_slide_limit_breaker(self):
        """
        验证滑块提交达到每日上限后闸门熔断。

        :return: None。
        :rtype: None
        """

        # 构建上限为 1 次的闸门。
        guard = CaptchaFrequencyGuard(self.ledger_path, daily_slide_limit=1, min_slide_interval_sec=0.0)

        # 消耗唯一额度。
        guard.record_slide_submit()

        # 第二次应触发熔断。
        with self.assertRaises(RuntimeError) as error_context:

            # 尝试越过额度校验。
            guard.ensure_slide_allowed()

        # 断言熔断信息包含滑块额度说明。
        self.assertIn("滑块提交已达上限", str(error_context.exception))

    def test_ledger_persistence_across_instances(self):
        """
        验证台账跨实例持久化（换实例计数延续）。

        :return: None。
        :rtype: None
        """

        # 构建上限为 1 次的第一实例。
        guard_first = CaptchaFrequencyGuard(self.ledger_path, daily_page_limit=1)

        # 第一实例消耗额度。
        guard_first.record_page_load()

        # 构建同路径第二实例。
        guard_second = CaptchaFrequencyGuard(self.ledger_path, daily_page_limit=1)

        # 第二实例应感知额度已耗尽。
        with self.assertRaises(RuntimeError):

            # 第二实例尝试越过额度校验。
            guard_second.ensure_page_load_allowed()

    def test_ledger_rotates_by_date(self):
        """
        验证台账按日滚动（昨日计数不影响今日额度）。

        :return: None。
        :rtype: None
        """

        # 构建上限为 1 次的闸门。
        guard = CaptchaFrequencyGuard(self.ledger_path, daily_page_limit=1)

        # 伪造昨日台账（计数已满）。
        yesterday_key = (datetime.now() - timedelta(days=1)).strftime("%Y-%m-%d")

        # 写入昨日满额台账。
        with open(self.ledger_path, "w", encoding="utf-8") as file_obj:

            # 写入伪造台账内容。
            file_obj.write('{"%s": {"page_loads": 9, "slide_submits": 9, "last_slide_ts": 0}}' % yesterday_key)

        # 今日额度校验应通过。
        guard.ensure_page_load_allowed()

    def test_min_slide_interval_window(self):
        """
        验证滑块提交最小间隔窗口生效。

        :return: None。
        :rtype: None
        """

        # 构建最小间隔 0.3 秒的闸门。
        guard = CaptchaFrequencyGuard(self.ledger_path, min_slide_interval_sec=0.3)

        # 记录一次滑块提交（刷新时间戳）。
        guard.record_slide_submit()

        # 捕获状态输出。
        captured_messages = []

        # 等待窗口开放并收集提示。
        waited_sec = guard.wait_window_for_slide(status_printer=captured_messages.append)

        # 断言实际等待大于零。
        self.assertGreater(waited_sec, 0.0, "最小间隔未产生等待")

        # 断言输出了防封等待提示。
        self.assertTrue(any("防封号间隔等待" in message for message in captured_messages))

        # 窗口开放后再次等待应为零。
        self.assertEqual(guard.wait_window_for_slide(), 0.0)

    def test_corrupted_ledger_fallback(self):
        """
        验证台账损坏时按空台账回退不崩溃。

        :return: None。
        :rtype: None
        """

        # 写入损坏台账内容。
        with open(self.ledger_path, "w", encoding="utf-8") as file_obj:

            # 写入非 JSON 内容。
            file_obj.write("这不是台账内容 {{{")

        # 构建闸门实例。
        guard = CaptchaFrequencyGuard(self.ledger_path, daily_page_limit=1)

        # 空台账下额度校验应通过。
        guard.ensure_page_load_allowed()

        # 记录页面加载应正常写回。
        guard.record_page_load()

        # 第二次应触发熔断（写回的台账生效）。
        with self.assertRaises(RuntimeError):

            # 尝试越过额度校验。
            guard.ensure_page_load_allowed()

    def test_zero_disables_daily_hard_limit(self):
        """未配置每日上限时只保留间隔保护，不按次数熔断。"""

        guard = CaptchaFrequencyGuard(self.ledger_path, daily_page_limit=0, daily_slide_limit=0, min_slide_interval_sec=0.0)
        guard.record_page_load()
        guard.record_slide_submit()

        guard.ensure_page_load_allowed()
        guard.ensure_slide_allowed()


if __name__ == "__main__":

    # 直接运行时执行全部测试。
    unittest.main()
