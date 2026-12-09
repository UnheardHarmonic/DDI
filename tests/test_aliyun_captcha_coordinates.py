# -*- coding: utf-8 -*-
"""阿里滑块坐标、真实对齐与登录成功判定测试。"""

import base64
import os
import tempfile
import unittest
from unittest.mock import MagicMock, Mock, mock_open, patch

import cv2
import numpy as np

from ddi_framework.aliyun_captcha_login import AliyunCaptchaLoginFlow, CdpBrowser
from ddi_framework.human_trajectory import ClosedLoopResult, TemplateTrajectoryEngine


class FakeImageBrowser:
    """提供内嵌验证码图片的离线浏览器桩。"""

    def __init__(self, sources):
        self.sources = sources

    def evaluate(self, expression, await_promise=False):
        """按表达式中的元素 ID 返回图片地址。"""

        for element_id, source in self.sources.items():
            if json_string(element_id) in expression:
                return source
        return ""


def json_string(value):
    """生成 JavaScript 双引号字符串。"""

    import json

    return json.dumps(value)


def png_source(image):
    """将 OpenCV 图片编码为页面内嵌 PNG 地址。"""

    encode_ok, buffer = cv2.imencode(".png", image)
    if not encode_ok:
        raise RuntimeError("测试图片编码失败")
    return "data:image/png;base64," + base64.b64encode(buffer.tobytes()).decode("ascii")


class CoordinateDetectionTest(unittest.TestCase):
    """验证轮廓坐标到 DOM 相对坐标的唯一换算口径。"""

    def setUp(self):
        """构造背景图与带透明空白的拼图。"""

        self.background = np.full((200, 296, 3), 120, dtype=np.uint8)
        self.piece = np.zeros((200, 52, 4), dtype=np.uint8)
        self.piece[138:188, 2:51, :3] = 180
        self.piece[138:188, 2:51, 3] = 255
        light_region = self.background[140:190, 204:253]
        light_region[self.piece[138:188, 2:51, 3] > 16] = [220, 220, 220]
        self.browser = FakeImageBrowser({
            "aliyunCaptcha-img": png_source(self.background),
            "aliyunCaptcha-puzzle": png_source(self.piece),
        })
        self.flow = AliyunCaptchaLoginFlow("https://example.invalid/login", "u", "p")

    def test_piece_left_uses_alpha_offset_and_css_scale(self):
        """模型返回轮廓左缘时须扣除透明偏移并换算 CSS 宽度。"""

        target = self.flow._detect_gap_x(self.browser, {"w": 300.0})

        self.assertAlmostEqual(target, (204.0 - 3.0 - 2.0) * 300.0 / 296.0)
        self.assertEqual(self.flow.last_gap_detection["light_box"], [204, 140, 49, 50])

    def test_background_without_light_gap_is_rejected(self):
        """没有浅色缺口时不得进入拖动流程。"""

        self.background[:] = 120
        self.browser = FakeImageBrowser({
            "aliyunCaptcha-img": png_source(self.background),
            "aliyunCaptcha-puzzle": png_source(self.piece),
        })

        self.assertIsNone(self.flow._detect_gap_x(self.browser, {"w": 300.0}))


class LoginResultTest(unittest.TestCase):
    """验证只接受本轮新令牌与首页跳转的组合信号。"""

    def setUp(self):
        """创建登录流程桩。"""

        self.flow = AliyunCaptchaLoginFlow("https://example.invalid/login", "u", "p")
        self.browser = Mock()

    def test_precheck_success_without_token_is_not_login(self):
        """预校验成功但没有新令牌时不得判登录成功。"""

        self.browser.evaluate.return_value = "/user/login.html"
        self.browser.get_cookies.return_value = []
        with patch("ddi_framework.aliyun_captcha_login.time.time", side_effect=[0.0, 0.0, 2.0]), patch("ddi_framework.aliyun_captcha_login.time.sleep"):
            result = self.flow._wait_login_result(self.browser, timeout_sec=1.0)
        self.assertFalse(result)

    def test_old_token_is_not_login(self):
        """浏览器已有旧令牌不得冒充本轮登录成功。"""

        self.browser.evaluate.return_value = "/index.html"
        self.browser.get_cookies.return_value = [{"name": "FLOW_TOKEN", "value": "old"}]
        with patch("ddi_framework.aliyun_captcha_login.time.time", side_effect=[0.0, 0.0, 2.0]), patch("ddi_framework.aliyun_captcha_login.time.sleep"):
            result = self.flow._wait_login_result(self.browser, timeout_sec=1.0, excluded_flow_tokens={"old"})
        self.assertFalse(result)

    def test_fresh_token_and_index_path_pass(self):
        """新令牌与首页跳转同时出现才通过。"""

        self.browser.evaluate.return_value = "/index.html"
        self.browser.get_cookies.return_value = [{"name": "FLOW_TOKEN", "value": "fresh"}]

        self.assertTrue(self.flow._wait_login_result(self.browser, excluded_flow_tokens={"old"}))


class ReleaseGuardTest(unittest.TestCase):
    """验证松手前实测门禁与视口坐标。"""

    def setUp(self):
        """准备浏览器、弹窗与频率闸门桩。"""

        self.temp_dir = tempfile.TemporaryDirectory()
        self.flow = AliyunCaptchaLoginFlow(
            "https://example.invalid/user/login.html",
            "u",
            "p",
            guard_ledger_path=os.path.join(self.temp_dir.name, "guard.json"),
        )
        self.flow.headless = True
        self.flow.guard = Mock()
        self.flow._fill_and_submit = Mock()
        self.flow._wait_captcha_popup = Mock(return_value={
            "background": {"x": 100.0, "y": 100.0, "w": 300.0, "h": 200.0},
            "handle": {"x": 300.0, "y": 500.0, "w": 40.0, "h": 40.0},
            "track": {"x": 300.0, "y": 500.0, "w": 300.0, "h": 40.0},
            "piece_offset": 0.0,
        })
        self.flow._detect_gap_x = Mock(return_value=100.0)
        self.flow._capture_failure_evidence = Mock()
        self.browser = Mock()
        self.browser.get_cookies.return_value = []
        self.browser.evaluate.return_value = "ua"
        self.browser.screenshot_bytes.return_value = b"png"

    def tearDown(self):
        """清理测试临时目录。"""

        self.temp_dir.cleanup()

    def run_once(self, drag_result, final_piece_x):
        """以指定闭环结果执行一次离线登录。"""

        controller = Mock()
        controller.run.return_value = drag_result
        self.flow._read_piece_x = Mock(return_value=final_piece_x)
        with patch("ddi_framework.aliyun_captcha_login.CdpBrowser", return_value=self.browser), patch("ddi_framework.aliyun_captcha_login.ClosedLoopController", return_value=controller), patch("ddi_framework.aliyun_captcha_login.time.sleep"), patch("ddi_framework.aliyun_captcha_login.os.makedirs"), patch("builtins.open", mock_open()):
            return self.flow._login_once()

    def test_misaligned_piece_is_never_released(self):
        """碎片未对齐时不得发送松手事件。"""

        drag_result = ClosedLoopResult([], [50.0], [90.0], 10.0, False, {})

        with self.assertRaisesRegex(RuntimeError, "未实测对齐"):
            self.run_once(drag_result, 90.0)

        self.browser.mouse_release.assert_not_called()

    def test_release_uses_handle_origin_plus_pointer_offset(self):
        """松手视口坐标必须等于手柄起点加相对拖动距离。"""

        drag_result = ClosedLoopResult([], [80.0], [100.0], 0.0, True, {})
        self.flow._wait_login_result = Mock(return_value=True)

        self.run_once(drag_result, 100.0)

        self.browser.mouse_release.assert_called_once_with(400.0, 520.0)


class CookieInjectionTest(unittest.TestCase):
    """浏览器会话回注协议客户端测试。"""

    def test_browser_cookie_is_injected(self):
        """真实浏览器回收的 Cookie 必须能写入协议容器。"""

        from ddi_framework.platforms.jzt import JztPlatform

        platform = JztPlatform("测试商业", {"登录页": "https://flow.jztit.com/user/login.html"})
        platform.inject_browser_cookies([{
            "name": "FLOW_TOKEN",
            "value": "stub",
            "domain": "flow.jztit.com",
            "path": "/",
            "secure": True,
        }])

        self.assertTrue(any(cookie.name == "FLOW_TOKEN" and cookie.value == "stub" for cookie in platform.http.cookie_jar))


class TemplateResourceTest(unittest.TestCase):
    """打包后的真人模板资源路径测试。"""

    def test_frozen_runtime_reads_embedded_template(self):
        """冻结运行环境必须读取 exe 内嵌模板。"""

        template = {
            "distance_px": 100.0,
            "events": [
                {"t": 0, "type": "pointermove", "x": 0, "y": 0},
                {"t": 50, "type": "pointermove", "x": 100, "y": 0},
            ],
        }
        with tempfile.TemporaryDirectory() as temp_dir:
            template_path = os.path.join(temp_dir, "human_slide_trail.json")
            with open(template_path, "w", encoding="utf-8") as file_obj:
                import json
                json.dump(template, file_obj)
            with patch("sys.frozen", True, create=True), patch("sys._MEIPASS", temp_dir, create=True):
                flow = AliyunCaptchaLoginFlow("https://example.invalid", "u", "p")
                engine = flow._build_trajectory_engine()

        self.assertIsInstance(engine, TemplateTrajectoryEngine)


class MouseButtonStateTest(unittest.TestCase):
    """鼠标移动按钮状态测试。"""

    def test_hover_and_drag_use_distinct_button_states(self):
        """悬停不得带左键，拖动必须带左键。"""

        browser = CdpBrowser()
        browser._cmd = Mock()

        browser.mouse_move(10.0, 20.0)
        browser.mouse_move(30.0, 40.0, buttons=1)

        self.assertEqual(browser._cmd.call_args_list[0].kwargs["buttons"], 0)
        self.assertEqual(browser._cmd.call_args_list[1].kwargs["buttons"], 1)


class SdkFallbackTest(unittest.TestCase):
    """官方验证码脚本补载测试。"""

    def test_official_sdk_is_loaded_at_most_once(self):
        """首次补载成功后，后续调用不得再次请求 CDN。"""

        flow = AliyunCaptchaLoginFlow("https://flow.jztit.com/user/login.html", "u", "p")
        browser = Mock()
        browser.injected = False

        def evaluate(expression, await_promise=False):
            """按官方初始化函数与注入表达式返回状态。"""

            if "function (source, officialUrl)" in expression:
                browser.injected = True
                return True
            return browser.injected

        browser.evaluate.side_effect = evaluate
        response = MagicMock()
        response.read.return_value = ("function initAliyunCaptcha(){};" + "x" * 10000).encode("utf-8")
        response.__enter__.return_value = response
        opener = Mock()
        opener.open.return_value = response

        with patch("ddi_framework.aliyun_captcha_login.urllib.request.build_opener", return_value=opener) as opener_factory:
            self.assertTrue(flow._load_official_captcha_sdk(browser))
            self.assertTrue(flow._load_official_captcha_sdk(browser))

        opener_factory.assert_called_once()
        opener.open.assert_called_once()


if __name__ == "__main__":
    unittest.main()
