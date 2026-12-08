# -*- coding: utf-8 -*-
"""
浏览器登录重试路径离线测试。

覆盖单次登录滑块尝试钳制、指数退避序列、熔断异常直通与最终响亮报错，
通过桩替换隔离网络与浏览器，全部离线运行。
"""

# 导入单元测试基类。
import unittest

# 导入模拟补丁工具。
from unittest.mock import patch

# 导入临时目录工具。
import tempfile

# 导入操作系统接口模块。
import os

# 导入浏览器登录流程编排器。
from ddi_framework.aliyun_captcha_login import AliyunCaptchaLoginFlow


class LoginRetryPathTest(unittest.TestCase):
    """
    登录重试路径测试（桩替 _login_once，不触网、不启浏览器）。
    """

    # 定义测试前置准备。
    def setUp(self):
        """
        构建带独立台账的流程编排器。

        :return: None。
        :rtype: None
        """

        # 创建一次性临时目录。
        self.temp_dir = tempfile.mkdtemp(prefix="ddi_retry_test_")

        # 生成台账文件路径。
        ledger_path = os.path.join(self.temp_dir, "guard_ledger.json")

        # 构建流程编排器（凭据为占位文本，仅走重试环）。
        self.flow = AliyunCaptchaLoginFlow("https://flow.jztit.com/user/login.html", "placeholder", "placeholder", guard_ledger_path=ledger_path)

    # 定义测试后置清理。
    def tearDown(self):
        """
        清理临时目录。

        :return: None。
        :rtype: None
        """

        # 递归清理临时目录。
        import shutil

        # 执行清理。
        shutil.rmtree(self.temp_dir, ignore_errors=True)

    def test_attempts_clamped_and_backoff_sequence(self):
        """
        验证外部传大尝试数被钳到 3 且退避序列恰为 120/240 秒。

        :return: None。
        :rtype: None
        """

        # 记录单轮调用次数。
        call_counter = {"count": 0}

        # 定义必然失败的单轮桩。
        def failing_once():
            """
            每次调用计数并抛非熔断失败。

            :return: None。
            :rtype: None
            """

            # 累加调用计数。
            call_counter["count"] += 1

            # 抛出普通失败异常。
            raise RuntimeError("模拟普通失败")

        # 替换单轮方法为失败桩。
        self.flow._login_once = failing_once

        # 捕获退避休眠序列。
        sleep_sequence = []

        # 打桩休眠并执行登录。
        with patch("ddi_framework.aliyun_captcha_login.time") as fake_time:

            # 记录休眠入参。
            fake_time.sleep.side_effect = sleep_sequence.append

            # 断言最终响亮报错。
            with self.assertRaises(RuntimeError) as error_context:

                # 以超额尝试数触发登录。
                self.flow.login(max_slide_attempts=9)

        # 断言单轮调用被钳到 3 次。
        self.assertEqual(call_counter["count"], 3, "尝试次数未被钳制到 3")

        # 断言退避序列恰为 120/240 秒。
        self.assertEqual(sleep_sequence, [120.0, 240.0], "指数退避序列不符")

        # 断言最终报错含连续轮数说明。
        self.assertIn("连续 3 轮失败", str(error_context.exception))

    def test_second_attempt_success(self):
        """
        验证首轮失败次轮成功时返回结果且仅退避一次。

        :return: None。
        :rtype: None
        """

        # 记录单轮调用次数。
        call_counter = {"count": 0}

        # 定义首轮失败次轮成功的桩。
        def recover_once():
            """
            首轮抛失败，次轮返回成功结果。

            :return: 登录结果字典。
            :rtype: dict
            """

            # 累加调用计数。
            call_counter["count"] += 1

            # 首轮抛出普通失败。
            if call_counter["count"] == 1:

                # 抛出普通失败异常。
                raise RuntimeError("首轮模拟失败")

            # 次轮返回成功结果。
            return {"cookies": [{"name": "stub"}], "user_agent": "stub-ua"}

        # 替换单轮方法。
        self.flow._login_once = recover_once

        # 捕获退避休眠序列。
        sleep_sequence = []

        # 打桩休眠并执行登录。
        with patch("ddi_framework.aliyun_captcha_login.time") as fake_time:

            # 记录休眠入参。
            fake_time.sleep.side_effect = sleep_sequence.append

            # 执行登录。
            result = self.flow.login(max_slide_attempts=3)

        # 断言结果原样返回。
        self.assertEqual(result["user_agent"], "stub-ua")

        # 断言只退避一次。
        self.assertEqual(sleep_sequence, [120.0], "成功路径退避次数不符")

    def test_breaker_exception_passthrough(self):
        """
        验证熔断异常直接上抛不重试。

        :return: None。
        :rtype: None
        """

        # 记录单轮调用次数。
        call_counter = {"count": 0}

        # 定义抛熔断异常的桩。
        def breaker_once():
            """
            每次调用计数并抛熔断异常。

            :return: None。
            :rtype: None
            """

            # 累加调用计数。
            call_counter["count"] += 1

            # 抛出熔断异常。
            raise RuntimeError("防封号闸门熔断：今日滑块提交已达上限 10 次")

        # 替换单轮方法。
        self.flow._login_once = breaker_once

        # 打桩休眠并执行登录。
        with patch("ddi_framework.aliyun_captcha_login.time") as fake_time:

            # 断言熔断异常原样上抛。
            with self.assertRaises(RuntimeError) as error_context:

                # 触发登录。
                self.flow.login(max_slide_attempts=3)

            # 断言未发生任何退避休眠。
            fake_time.sleep.assert_not_called()

        # 断言熔断信息原样透传。
        self.assertIn("防封号闸门熔断", str(error_context.exception))

        # 断言熔断后未重试。
        self.assertEqual(call_counter["count"], 1, "熔断后发生重试")

    def test_min_attempts_floor(self):
        """
        验证尝试数下限钳到 1（传 0 或负数也只跑一轮）。

        :return: None。
        :rtype: None
        """

        # 记录单轮调用次数。
        call_counter = {"count": 0}

        # 定义必然失败的单轮桩。
        def failing_once():
            """
            每次调用计数并抛非熔断失败。

            :return: None。
            :rtype: None
            """

            # 累加调用计数。
            call_counter["count"] += 1

            # 抛出普通失败异常。
            raise RuntimeError("模拟普通失败")

        # 替换单轮方法。
        self.flow._login_once = failing_once

        # 打桩休眠并执行登录。
        with patch("ddi_framework.aliyun_captcha_login.time") as fake_time:

            # 断言最终响亮报错。
            with self.assertRaises(RuntimeError) as error_context:

                # 以零尝试数触发登录。
                self.flow.login(max_slide_attempts=0)

            # 断言无任何退避休眠。
            fake_time.sleep.assert_not_called()

        # 断言单轮调用恰为 1 次。
        self.assertEqual(call_counter["count"], 1, "尝试数下限未钳到 1")

        # 断言最终报错含连续轮数说明。
        self.assertIn("连续 1 轮失败", str(error_context.exception))


if __name__ == "__main__":

    # 直接运行时执行全部测试。
    unittest.main()
