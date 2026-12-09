# -*- coding: utf-8 -*-
"""
阿里云验证码 2.0 浏览器登录模块。

本模块以 CDP（DevTools 协议）驱动系统 Edge 完成含阿里二代滑块的登录页全流程：
填表、预校验、唤起滑块、仿人轨迹拖动、会话 Cookie 回收；
内置防封号频率闸门（每日额度、最小间隔、熔断响亮报错）。
"""

# 导入系统接口模块。
import os

# 导入随机数模块。
import random

# 导入 JSON 编解码模块。
import json

# 导入时间模块。
import time

# 导入套接字模块（探测空闲调试端口）。
import socket

# 导入子进程模块（托管 Edge 生命周期）。
import subprocess

# 导入临时目录模块。
import tempfile

# 导入 base64 编解码模块。
import base64

# 导入 HTTP 请求模块（读取调试端点）。
import urllib.request

# 导入异常类型。
from urllib.error import URLError

# 导入 WebSocket 客户端。
from websocket import create_connection

# 导入日期工具。
from datetime import date

# 导入类型标注对象。
from typing import Any, Callable, Dict, List, Optional, Tuple

# 导入人手轨迹引擎。
from ddi_framework.human_trajectory import ClosedLoopController, HumanTrajectoryEngine, TemplateTrajectoryEngine


class CaptchaFrequencyGuard:
    """
    防封号频率闸门。

    以本机台账文件记录当日页面加载与滑块提交次数，硬性执行额度上限与最小间隔，
    超限即熔断并响亮报错，杜绝高频访问触发平台风控封禁。

    :param ledger_path: 台账文件路径。
    :type ledger_path: str
    :param daily_page_limit: 每日页面加载次数上限。
    :type daily_page_limit: int
    :param daily_slide_limit: 每日滑块提交次数上限。
    :type daily_slide_limit: int
    :param min_slide_interval_sec: 相邻两次滑块提交的最小间隔（秒）。
    :type min_slide_interval_sec: float
    :return: 频率闸门实例。
    :rtype: CaptchaFrequencyGuard
    """

    def __init__(self, ledger_path, daily_page_limit=0, daily_slide_limit=0, min_slide_interval_sec=120.0):

        # 保存台账文件路径。
        self.ledger_path = str(ledger_path)

        # 保存每日页面加载上限。
        self.daily_page_limit = int(daily_page_limit)

        # 保存每日滑块提交上限。
        self.daily_slide_limit = int(daily_slide_limit)

        # 保存滑块提交最小间隔。
        self.min_slide_interval_sec = float(min_slide_interval_sec)

    def _load_ledger(self):
        """
        读取当日台账记录。

        :return: 当日计数字典。
        :rtype: Dict[str, Any]
        """

        # 构造当日默认计数。
        default_entry = {"page_loads": 0, "slide_submits": 0, "last_slide_ts": 0.0}

        # 台账文件不存在时返回默认计数。
        if not os.path.exists(self.ledger_path):

            # 返回默认计数。
            return dict(default_entry)

        # 捕获台账读取异常（损坏文件按空台账处理）。
        try:

            # 读取台账全文。
            with open(self.ledger_path, "r", encoding="utf-8") as file_obj:

                # 解析台账 JSON。
                ledger_data = json.load(file_obj)

        # 读取失败时回退默认计数。
        except Exception:

            # 返回默认计数。
            return dict(default_entry)

        # 读取当日键并校验是否为当日数据。
        entry = ledger_data.get(date.today().isoformat())

        # 非当日数据一律视为空台账（台账按日滚动）。
        if not isinstance(entry, dict):

            # 返回默认计数。
            return dict(default_entry)

        # 合并缺失字段保证键完整。
        merged_entry = dict(default_entry)

        # 覆盖已存在的计数字段。
        merged_entry.update({key: entry[key] for key in default_entry if key in entry})

        # 返回合并后的当日计数。
        return merged_entry

    def _save_ledger(self, entry):
        """
        写回当日台账记录。

        :param entry: 当日计数字典。
        :type entry: Dict[str, Any]
        :return: None。
        :rtype: None
        """

        # 确保台账目录存在。
        os.makedirs(os.path.dirname(os.path.abspath(self.ledger_path)) or ".", exist_ok=True)

        # 读取既有台账全文以保留历史日期。
        ledger_data = {}

        # 台账文件存在时读取历史。
        if os.path.exists(self.ledger_path):

            # 捕获历史读取异常（损坏文件按空台账重建）。
            try:

                # 读取台账全文。
                with open(self.ledger_path, "r", encoding="utf-8") as file_obj:

                    # 解析台账 JSON。
                    ledger_data = json.load(file_obj)

            # 读取失败时按空台账重建。
            except Exception:

                # 重置为空台账。
                ledger_data = {}

        # 校验历史台账为字典结构。
        if not isinstance(ledger_data, dict):

            # 重置为空台账。
            ledger_data = {}

        # 写入当日计数。
        ledger_data[date.today().isoformat()] = entry

        # 写回台账文件。
        with open(self.ledger_path, "w", encoding="utf-8") as file_obj:

            # 序列化写入台账。
            json.dump(ledger_data, file_obj, ensure_ascii=False, indent=2)

    def ensure_page_load_allowed(self):
        """
        校验当日页面加载额度是否允许，超限熔断。

        :return: None。
        :rtype: None
        :raises RuntimeError: 当日页面加载额度耗尽时抛出。
        """

        # 读取当日计数。
        entry = self._load_ledger()

        # 额度耗尽时响亮熔断。
        if self.daily_page_limit > 0 and entry["page_loads"] >= self.daily_page_limit:

            # 抛出熔断异常并说明原因与解除方式。
            raise RuntimeError(f"防封号闸门熔断：今日验证码页面加载已达上限 {self.daily_page_limit} 次，请明日再试或手动清理台账 {self.ledger_path}")

    def record_page_load(self):
        """
        记录一次页面加载。

        :return: None。
        :rtype: None
        """

        # 读取当日计数。
        entry = self._load_ledger()

        # 页面加载计数加一。
        entry["page_loads"] += 1

        # 写回台账。
        self._save_ledger(entry)

    def wait_window_for_slide(self, status_printer=None):
        """
        等待至滑块提交窗口开放（满足最小间隔）。

        :param status_printer: 状态输出回调（可选）。
        :type status_printer: Callable[[str], None] | None
        :return: 实际等待秒数。
        :rtype: float
        """

        # 读取当日计数。
        entry = self._load_ledger()

        # 计算距上次滑块提交的经过秒数。
        elapsed_sec = time.time() - float(entry.get("last_slide_ts") or 0.0)

        # 计算仍需等待秒数。
        wait_sec = self.min_slide_interval_sec - elapsed_sec

        # 满足间隔时直接返回。
        if wait_sec <= 0:

            # 返回零等待。
            return 0.0

        # 有状态输出回调时提示等待。
        if status_printer:

            # 输出防封等待提示。
            status_printer(f"防封号间隔等待 {int(wait_sec)} 秒后提交滑块")

        # 休眠至窗口开放。
        time.sleep(wait_sec)

        # 返回实际等待秒数。
        return wait_sec

    def ensure_slide_allowed(self):
        """
        校验当日滑块提交额度是否允许，超限熔断。

        :return: None。
        :rtype: None
        :raises RuntimeError: 当日滑块提交额度耗尽时抛出。
        """

        # 读取当日计数。
        entry = self._load_ledger()

        # 额度耗尽时响亮熔断。
        if self.daily_slide_limit > 0 and entry["slide_submits"] >= self.daily_slide_limit:

            # 抛出熔断异常并说明原因与解除方式。
            raise RuntimeError(f"防封号闸门熔断：今日滑块提交已达上限 {self.daily_slide_limit} 次，请明日再试或手动清理台账 {self.ledger_path}")

    def record_slide_submit(self):
        """
        记录一次滑块提交并刷新时间戳。

        :return: None。
        :rtype: None
        """

        # 读取当日计数。
        entry = self._load_ledger()

        # 滑块提交计数加一。
        entry["slide_submits"] += 1

        # 刷新最后提交时间戳。
        entry["last_slide_ts"] = time.time()

        # 写回台账。
        self._save_ledger(entry)


class CdpBrowser:
    """
    CDP 浏览器驱动器。

    以独立临时配置目录启动系统 Edge 并经 DevTools 协议控制；
    Input 域注入的鼠标事件具备 isTrusted=true，为通过行为风控的关键前提。

    :param edge_path: Edge 可执行文件路径，None 表示自动探测。
    :type edge_path: str | None
    :param headless: 是否无头模式（默认有头，指纹更真实）。
    :type headless: bool
    :param window_size: 窗口尺寸（宽, 高）。
    :type window_size: Tuple[int, int]
    :return: CDP 浏览器驱动器实例。
    :rtype: CdpBrowser
    """

    # 定义常见 Edge 安装路径候选。
    EDGE_PATH_CANDIDATES = [
        r"C:\Program Files (x86)\Microsoft\Edge\Application\msedge.exe",
        r"C:\Program Files\Microsoft\Edge\Application\msedge.exe",
    ]

    def __init__(self, edge_path=None, headless=False, window_size=(1280, 900)):

        # 解析 Edge 可执行路径。
        self.edge_path = edge_path or self._detect_edge_path()

        # 保存无头模式开关。
        self.headless = bool(headless)

        # 保存窗口尺寸。
        self.window_size = window_size

        # 初始化浏览器子进程句柄。
        self.process = None

        # 初始化调试端口。
        self.debug_port = 0

        # 初始化临时配置目录。
        self.profile_dir = ""

        # 初始化调试 WebSocket 连接。
        self.ws = None

        # 初始化命令自增编号。
        self.command_id = 0

    def _detect_edge_path(self):
        """
        探测系统 Edge 安装路径。

        :return: Edge 可执行文件路径。
        :rtype: str
        :raises RuntimeError: 未找到 Edge 时抛出。
        """

        # 遍历候选路径取第一个存在者。
        for candidate in self.EDGE_PATH_CANDIDATES:

            # 命中存在路径时返回。
            if os.path.exists(candidate):

                # 返回 Edge 路径。
                return candidate

        # 未找到时响亮报错。
        raise RuntimeError("未找到系统 Edge，请安装 Edge 或显式传入 edge_path")

    @staticmethod
    def find_free_port():
        """
        申请一个空闲的本机调试端口。

        :return: 空闲端口号。
        :rtype: int
        """

        # 创建临时套接字。
        probe_socket = socket.socket(socket.AF_INET, socket.SOCK_STREAM)

        # 绑定随机空闲端口。
        probe_socket.bind(("127.0.0.1", 0))

        # 读取分配的端口号。
        free_port = probe_socket.getsockname()[1]

        # 关闭临时套接字。
        probe_socket.close()

        # 返回空闲端口。
        return free_port

    def start(self, url):
        """
        启动 Edge 并附着到目标页面。

        :param url: 启动时打开的页面地址。
        :type url: str
        :return: None。
        :rtype: None
        :raises RuntimeError: 调试端点连接失败时抛出。
        """

        # 申请空闲调试端口。
        self.debug_port = self.find_free_port()

        # 创建一次性临时配置目录（隔离用户正在用的浏览器，红线合规）。
        self.profile_dir = tempfile.mkdtemp(prefix="ddi_cdp_profile_")

        # 组装启动参数（真实指纹：默认有头、标准窗口、中文语言）。
        launch_args = [
            self.edge_path,
            f"--remote-debugging-port={self.debug_port}",
            f"--user-data-dir={self.profile_dir}",
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-session-crashed-bubble",
            f"--window-size={self.window_size[0]},{self.window_size[1]}",
            "--lang=zh-CN",
        ]

        # 无头模式追加开关；有头模式使用独立前台窗口完成真实交互验证。
        if self.headless:

            # 追加新无头模式开关。
            launch_args.append("--headless=new")

        # 无头模式先打开空白页，设置正常 UA 后再进入目标页面。
        initial_url = "about:blank" if self.headless else url

        # 追加起始地址。
        launch_args.append(initial_url)

        # 启动 Edge 子进程。
        self.process = subprocess.Popen(launch_args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

        # 轮询等待调试端点就绪并附着页面。
        self._attach_page_target(initial_url)

        # 无头模式移除 UA 中的 HeadlessChrome 标记，再执行首次目标导航。
        if self.headless:

            # 读取当前 UA 并替换无头标记。
            current_ua = str(self.evaluate("navigator.userAgent") or "")
            normal_ua = current_ua.replace("HeadlessChrome", "Chrome")
            self._cmd("Network.setUserAgentOverride", userAgent=normal_ua)

            # 在目标页首次加载前完成 UA 设置。
            self._cmd("Page.navigate", url=url)

    def _attach_page_target(self, url):
        """
        轮询调试端点并附着到页面目标。

        :param url: 期望匹配的页面地址前缀。
        :type url: str
        :return: None。
        :rtype: None
        :raises RuntimeError: 等待超时或连接失败时抛出。
        """

        # 构造绕过系统代理的请求 opener（调试端点必须直连本机）。
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))

        # 初始化等待截止时刻。
        deadline = time.time() + 30.0

        # 初始化页面调试地址。
        page_ws_url = ""

        # 轮询直至超时。
        while time.time() < deadline and not page_ws_url:

            # 捕获端点探测异常（浏览器尚未就绪）。
            try:

                # 读取目标列表。
                with opener.open(f"http://127.0.0.1:{self.debug_port}/json/list", timeout=2) as response_obj:

                    # 解析目标列表 JSON。
                    targets = json.loads(response_obj.read().decode("utf-8"))

                # 遍历目标挑选页面类型。
                for target in targets:

                    # 匹配页面类型。
                    if target.get("type") == "page":

                        # 优先取与期望地址匹配的页面。
                        if url.split("#")[0] in target.get("url", "") or not page_ws_url:

                            # 记录页面调试地址。
                            page_ws_url = target.get("webSocketDebuggerUrl", "")

            # 端点未就绪时短暂休眠重试。
            except (URLError, OSError, ValueError):

                # 休眠后重试。
                time.sleep(0.5)

                # 继续轮询。
                continue

            # 未拿到地址时休眠重试。
            if not page_ws_url:

                # 休眠后重试。
                time.sleep(0.5)

        # 超时未附着时响亮报错。
        if not page_ws_url:

            # 抛出附着失败异常。
            raise RuntimeError(f"Edge 调试端点连接超时（端口 {self.debug_port}）")

        # 建立调试 WebSocket 连接。
        self.ws = create_connection(page_ws_url, timeout=30)

    def _cmd(self, method, **params):
        """
        发送 CDP 命令并等待同编号响应。

        :param method: CDP 方法名。
        :type method: str
        :param params: 命令参数。
        :param params: Dict[str, Any]
        :return: 响应 result 字段。
        :rtype: Dict[str, Any]
        :raises RuntimeError: 命令执行失败时抛出。
        """

        # 自增命令编号。
        self.command_id += 1

        # 记录本次命令编号。
        current_id = self.command_id

        # 组装命令帧。
        frame = {"id": current_id, "method": method, "params": params}

        # 发送命令帧。
        self.ws.send(json.dumps(frame))

        # 计算响应等待截止时刻。
        deadline = time.time() + 30.0

        # 循环读取直至命中同编号响应。
        while time.time() < deadline:

            # 读取一帧消息。
            message = json.loads(self.ws.recv())

            # 跳过事件帧（无编号或非本命令编号）。
            if message.get("id") != current_id:

                # 继续读取下一帧。
                continue

            # 响应携带异常时响亮报错。
            if "error" in message:

                # 抛出命令失败异常。
                raise RuntimeError(f"CDP 命令 {method} 失败：{message['error'].get('message')}")

            # 返回响应结果。
            return message.get("result", {})

        # 超时响亮报错。
        raise RuntimeError(f"CDP 命令 {method} 响应超时")

    def evaluate(self, expression, await_promise=False):
        """
        在页面执行 JavaScript 并返回结果值。

        :param expression: JavaScript 表达式。
        :type expression: str
        :param await_promise: 是否等待 Promise 完成。
        :type await_promise: bool
        :return: 表达式结果值，异常时返回 None。
        :rtype: Any
        """

        # 执行运行时求值命令。
        result = self._cmd("Runtime.evaluate", expression=expression, returnByValue=True, awaitPromise=await_promise)

        # 响应携带页面异常时返回空值。
        if result.get("exceptionDetails"):

            # 返回空值交由调用方兜底。
            return None

        # 返回求值结果值。
        return result.get("result", {}).get("value")

    def screenshot_bytes(self, clip=None):
        """
        截取页面（或指定区域）为 PNG 字节流。

        :param clip: 截取区域 {x, y, width, height}（CSS 像素），None 表示整页。
        :type clip: Dict[str, float] | None
        :return: PNG 字节流。
        :rtype: bytes
        """

        # 组装截图参数。
        params = {"format": "png"}

        # 携带区域参数时追加。
        if clip:

            # 追加区域参数。
            params["clip"] = {**clip, "scale": 1.0}

        # 执行截图命令并解码字节。
        return base64.b64decode(self._cmd("Page.captureScreenshot", **params).get("data", ""))

    def mouse_move(self, x, y, buttons=0):
        """
        注入鼠标移动事件（可信事件）。

        :param x: 视口横坐标。
        :type x: float
        :param y: 视口纵坐标。
        :type y: float
        :param buttons: 当前按下的按钮位图，拖动左键时传 1，普通移动默认 0。
        :type buttons: int
        :return: None。
        :rtype: None
        """

        # 派发鼠标移动输入事件。
        self._cmd("Input.dispatchMouseEvent", type="mouseMoved", x=x, y=y, buttons=buttons)

    def mouse_press(self, x, y):
        """
        注入鼠标按下事件（可信事件）。

        :param x: 视口横坐标。
        :type x: float
        :param y: 视口纵坐标。
        :type y: float
        :return: None。
        :rtype: None
        """

        # 派发鼠标按下输入事件。
        self._cmd("Input.dispatchMouseEvent", type="mousePressed", x=x, y=y, button="left", buttons=1, clickCount=1)

    def mouse_release(self, x, y):
        """
        注入鼠标释放事件（可信事件）。

        :param x: 视口横坐标。
        :type x: float
        :param y: 视口纵坐标。
        :type y: float
        :return: None。
        :rtype: None
        """

        # 派发鼠标释放输入事件。
        self._cmd("Input.dispatchMouseEvent", type="mouseReleased", x=x, y=y, button="left", buttons=0, clickCount=1)

    def get_cookies(self, urls):
        """
        读取指定来源的会话 Cookie。

        :param urls: Cookie 来源地址列表。
        :type urls: List[str]
        :return: Cookie 字典列表。
        :rtype: List[Dict[str, Any]]
        """

        # 执行 Cookie 读取命令。
        result = self._cmd("Network.getCookies", urls=urls)

        # 返回 Cookie 列表。
        return result.get("cookies", [])

    def current_url(self):
        """
        读取当前页面地址。

        :return: 页面地址。
        :rtype: str
        """

        # 求值读取地址。
        return str(self.evaluate("window.location.href") or "")

    def close(self):
        """
        关闭浏览器并清理进程。

        :return: None。
        :rtype: None
        """

        # 捕获关闭阶段异常（进程可能已退出）。
        try:

            # 存在调试连接时优雅关闭浏览器。
            if self.ws:

                # 发送浏览器关闭命令。
                self._cmd("Browser.close")

        # 忽略关闭阶段一切异常。
        except Exception:

            # 忽略并继续兜底清理。
            pass

        # 捕获连接关闭异常。
        try:

            # 关闭调试连接。
            if self.ws:

                # 关闭 WebSocket。
                self.ws.close()

        # 忽略连接关闭异常。
        except Exception:

            # 忽略连接清理失败。
            pass

        # 捕获进程清理异常。
        try:

            # 存活进程等待退出。
            if self.process and self.process.poll() is None:

                # 等待进程退出（最多 10 秒）。
                self.process.wait(timeout=10)

        # 超时未退出时强杀。
        except Exception:

            # 强制终止进程。
            if self.process:

                # 终止子进程。
                self.process.kill()

        # 捕获临时目录清理异常。
        try:

            # 存在临时配置目录时递归删除。
            if self.profile_dir and os.path.isdir(self.profile_dir):

                # 递归删除临时配置目录。
                import shutil

                # 执行递归删除。
                shutil.rmtree(self.profile_dir, ignore_errors=True)

        # 忽略目录清理失败。
        except Exception:

            # 忽略临时目录残留。
            pass


class AliyunCaptchaLoginFlow:
    """
    阿里云验证码 2.0 登录流程编排器。

    负责 登录页打开 → 填表 → 预校验 → 滑块弹窗 → 仿人轨迹拖动 → 登录成功判定 → Cookie 回收
    的全流程编排；验证码通过后页面自身完成正式登录，本模块只回收会话。

    :param login_page_url: 登录页地址。
    :type login_page_url: str
    :param login_name: 登录账号明文。
    :type login_name: str
    :param login_password: 登录密码明文（仅在页面内经 RSA 加密提交，不留存）。
    :type login_password: str
    :param status_printer: 状态输出回调（可选）。
    :type status_printer: Callable[[str], None] | None
    :param edge_path: Edge 可执行路径（可选）。
    :type edge_path: str | None
    :param headless: 是否无头模式。
    :type headless: bool
    :param guard_ledger_path: 防封闸门台账路径。
    :type guard_ledger_path: str
    :return: 登录流程编排器实例。
    :rtype: AliyunCaptchaLoginFlow
    """

    # 定义阿里二代验证码页面特征标记。
    ALIYUN_MARKERS = ("initAliyunCaptcha", "AliyunCaptcha.js", "captchaVerifyParam")

    # 定义登录成功后的跳转路径标记。
    SUCCESS_PATH_MARK = "/index.html"

    # 真实提交使用亚像素级对齐容差。
    ALIGN_TOLERANCE_PX = 0.75

    def __init__(self, login_page_url, login_name, login_password, status_printer=None, edge_path=None, headless=False, guard_ledger_path=None, daily_page_limit=0, daily_slide_limit=0, min_slide_interval_sec=120.0):

        # 保存登录页地址。
        self.login_page_url = login_page_url

        # 保存登录账号。
        self.login_name = login_name

        # 保存登录密码。
        self.login_password = login_password

        # 保存状态输出回调。
        self.status_printer = status_printer or (lambda message: None)

        # 解析 Edge 路径。
        self.edge_path = edge_path

        # 保存无头模式开关。
        self.headless = headless

        # 初始化防封闸门（台账默认落在 runtime 目录）。
        self.guard = CaptchaFrequencyGuard(
            guard_ledger_path or os.path.join("runtime", "aliyun_captcha_guard.json"),
            daily_page_limit=daily_page_limit,
            daily_slide_limit=daily_slide_limit,
            min_slide_interval_sec=min_slide_interval_sec,
        )

        # 保存最近一次缺口定位依据，供实测证据审查。
        self.last_gap_detection = None

        # 延迟加载第三路滑块模型识别器。
        self.slide_ocr = None

        # 每次登录最多补载一次官方验证码脚本。
        self.sdk_fallback_attempted = False

    @classmethod
    def page_has_aliyun_captcha(cls, html_text):
        """
        判定登录页 HTML 是否集成阿里二代验证码。

        :param html_text: 登录页 HTML 全文。
        :type html_text: str
        :return: 是否为阿里二代验证码页面。
        :rtype: bool
        """

        # 遍历特征标记任一命中即判定成立。
        return any(marker in html_text for marker in cls.ALIYUN_MARKERS)

    def _probe_captcha_dom(self, browser):
        """
        探测阿里二代滑块弹窗的背景图、拼图块、手柄与滑轨几何。

        弹窗由阿里 SDK 直接挂载在 body 层（#aliyunCaptcha-window-popup），
        不在页面预留的 #captcha-element 容器内渲染。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :return: 探测结果字典。
        :rtype: Optional[Dict[str, Any]]
        """

        # 组装探测脚本：一次求值返回弹窗全部关键几何信息。
        probe_js = """
        (function () {
            var popup = document.querySelector('#aliyunCaptcha-window-popup');
            if (!popup || String(popup.className).indexOf('window-show') === -1) { return {ok: false, reason: 'popup 未显示'}; }
            var bg = document.querySelector('#aliyunCaptcha-img');
            var piece = document.querySelector('#aliyunCaptcha-puzzle');
            var handle = document.querySelector('#aliyunCaptcha-sliding-slider');
            var track = document.querySelector('#aliyunCaptcha-sliding-body');
            if (!bg || !piece || !handle || !track) { return {ok: false, reason: '弹窗元素不全'}; }
            if (!bg.complete || !piece.complete || !bg.naturalWidth || !piece.naturalWidth) { return {ok: false, reason: '验证码图片未加载完成'}; }
            function rect(el) { var r = el.getBoundingClientRect(); return {x: r.x, y: r.y, w: r.width, h: r.height}; }
            return {
                ok: true,
                popup: rect(popup),
                background: rect(bg),
                piece: rect(piece),
                handle: rect(handle),
                track: rect(track),
                piece_offset: piece.getBoundingClientRect().x - bg.getBoundingClientRect().x
            };
        })()
        """

        # 执行探测脚本。
        return browser.evaluate(probe_js)

    def _read_captcha_image(self, browser, element_id):
        """
        读取验证码图片的内嵌 PNG 字节。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :param element_id: 图片元素 ID。
        :type element_id: str
        :return: PNG 字节，非内嵌图片或读取失败返回 None。
        :rtype: bytes | None
        """

        # 读取图片元素的内嵌地址，不重新请求验证码资源。
        source = browser.evaluate(
            "(function (id) {var image = document.querySelector('#' + id);"
            "return image ? image.src : '';})(" + json.dumps(element_id) + ")"
        )

        # 校验内嵌 PNG 数据格式。
        if not isinstance(source, str) or not source.startswith("data:image/png;base64,"):

            # 返回不可识别结果。
            return None

        # 捕获图片解码异常。
        try:

            # 解码并返回原始图片字节。
            return base64.b64decode(source.split(",", 1)[1])

        # 图片内容损坏时返回空值。
        except Exception:

            # 返回不可识别结果。
            return None

    def _detect_gap_x(self, browser, background_rect):
        """
        根据缺口浅色填充区域与拼图外形定位拼图左缘目标。

        缺口填充近似均匀浅色，与背景自然纹理不同；候选区域再与拼图透明
        轮廓做形状匹配。结果按背景天然宽度换算为 DOM 相对 CSS 坐标。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :param background_rect: 背景图区域。
        :type background_rect: Dict[str, float]
        :return: 拼图图片左缘目标（相对背景图左缘，CSS 像素），失败返回 None。
        :rtype: Optional[float]
        """

        # 读取同轮背景图与拼图原始字节。
        background_bytes = self._read_captcha_image(browser, "aliyunCaptcha-img")
        piece_bytes = self._read_captcha_image(browser, "aliyunCaptcha-puzzle")

        # 原始图片缺失时直接失败，不用不稳定截图结果提交验证码。
        if not background_bytes or not piece_bytes:

            # 返回定位失败。
            return None

        # 捕获图像识别异常。
        try:

            # 导入 OpenCV 模块。
            import cv2

            # 导入 NumPy 模块。
            import numpy as np

            # 解码背景图和带透明通道的拼图。
            background_array = cv2.imdecode(np.frombuffer(background_bytes, np.uint8), cv2.IMREAD_COLOR)
            piece_array = cv2.imdecode(np.frombuffer(piece_bytes, np.uint8), cv2.IMREAD_UNCHANGED)

            # 校验图片尺寸与透明通道。
            if background_array is None or piece_array is None or piece_array.ndim != 3 or piece_array.shape[2] != 4:

                # 返回定位失败。
                return None

            # 提取拼图实际不透明轮廓。
            alpha_mask = (piece_array[:, :, 3] > 16).astype(np.uint8) * 255
            alpha_points = cv2.findNonZero(alpha_mask)

            # 拼图透明内容为空时无法识别。
            if alpha_points is None:

                # 返回定位失败。
                return None

            # 读取拼图轮廓边界与主轮廓。
            piece_x, piece_y, piece_w, piece_h = cv2.boundingRect(alpha_points)
            piece_contours = cv2.findContours(alpha_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]

            # 拼图主轮廓缺失时返回失败。
            if not piece_contours:

                # 返回定位失败。
                return None

            # 取面积最大的拼图轮廓作为形状基准。
            piece_contour = max(piece_contours, key=cv2.contourArea)

            # 备用识别只使用拼图透明外形，不把拼图内部风景纹理参与匹配。
            background_edges = cv2.Canny(background_array, 80, 180)
            piece_outline = cv2.Canny(alpha_mask[piece_y:piece_y + piece_h, piece_x:piece_x + piece_w], 50, 150)
            outline_response = cv2.matchTemplate(background_edges, piece_outline, cv2.TM_CCOEFF_NORMED)
            _, outline_score, _, outline_location = cv2.minMaxLoc(outline_response)
            outline_target = float(outline_location[0] - piece_x)
            if not 0 < outline_target <= background_array.shape[1] - piece_array.shape[1]:
                outline_target = None

            # 第三路使用滑块模型匹配裁剪后的真实拼图。
            model_target = None
            try:
                encode_ok, crop_buffer = cv2.imencode(".png", piece_array[piece_y:piece_y + piece_h, piece_x:piece_x + piece_w])
                if encode_ok:
                    if self.slide_ocr is None:
                        import ddddocr
                        self.slide_ocr = ddddocr.DdddOcr(det=False, ocr=False, show_ad=False)
                    match_result = self.slide_ocr.slide_match(target_bytes=crop_buffer.tobytes(), background_bytes=background_bytes, simple_target=True)
                    target_box = match_result.get("target") or []
                    if len(target_box) == 4:
                        candidate_target = float(target_box[0] - piece_x)
                        if 0 < candidate_target <= background_array.shape[1] - piece_array.shape[1]:
                            model_target = candidate_target
            except Exception:
                model_target = None

            # 提取近似均匀的浅色区域，排除大部分自然风景纹理。
            channel_range = background_array.max(axis=2).astype(np.int16) - background_array.min(axis=2).astype(np.int16)
            channel_mean = background_array.mean(axis=2)
            light_mask = ((channel_range < 30) & (channel_mean > 160)).astype(np.uint8)

            # 查找浅色区域的连通块及几何边界。
            component_count, labels, stats, _ = cv2.connectedComponentsWithStats(light_mask, 8)
            candidates = []

            # 遍历候选区域并按拼图形状相似度排序。
            for component_index in range(1, component_count):

                # 读取候选区域边界与面积。
                gap_x, gap_y, gap_w, gap_h, gap_area = stats[component_index]

                # 过滤与拼图尺寸明显不符或面积过小的区域。
                if not (piece_w * 0.55 <= gap_w <= piece_w * 1.5 and piece_h * 0.55 <= gap_h <= piece_h * 1.5):
                    continue
                if gap_area < piece_w * piece_h * 0.2:
                    continue

                # 提取当前候选的独立轮廓。
                component_mask = (labels[gap_y:gap_y + gap_h, gap_x:gap_x + gap_w] == component_index).astype(np.uint8) * 255
                component_contours = cv2.findContours(component_mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)[0]
                if not component_contours:
                    continue

                # 计算候选轮廓与拼图轮廓的相似度。
                component_contour = max(component_contours, key=cv2.contourArea)
                shape_score = cv2.matchShapes(piece_contour, component_contour, cv2.CONTOURS_MATCH_I1, 0.0)

                # 浅色填充位于描边内侧，换算到拼图外轮廓左缘。
                outline_offset = max(2, int(round(piece_w * 0.06)))
                piece_left_natural = float(gap_x - outline_offset - piece_x)

                # 保存合法候选。
                if 0 < piece_left_natural <= background_array.shape[1] - piece_array.shape[1]:
                    candidates.append((shape_score, piece_left_natural, [int(gap_x), int(gap_y), int(gap_w), int(gap_h)]))

            # 取形状最相似的浅色候选。
            candidates.sort(key=lambda item: item[0])
            light_candidate = candidates[0] if candidates and candidates[0][0] <= 0.6 else None

            # 高相似浅色轮廓优先，弱候选必须与模型或纯外形结果相互印证。
            if light_candidate and light_candidate[0] <= 0.15:
                shape_score, piece_left_natural, light_box = light_candidate
                detection_method = "light_shape_strong"
            elif light_candidate and model_target is not None and abs(light_candidate[1] - model_target) <= 10.0:
                shape_score, piece_left_natural, light_box = light_candidate
                detection_method = "light_model_consensus"
            elif light_candidate and outline_target is not None and abs(light_candidate[1] - outline_target) <= 10.0:
                shape_score, piece_left_natural, light_box = light_candidate
                detection_method = "light_outline_consensus"
            elif light_candidate and light_candidate[0] > 0.3 and model_target is not None:
                shape_score = light_candidate[0]
                piece_left_natural = model_target
                light_box = light_candidate[2]
                detection_method = "model_after_weak_light"
            elif not light_candidate and model_target is not None:
                shape_score = None
                piece_left_natural = model_target
                light_box = []
                detection_method = "slide_model"
            elif not light_candidate and outline_target is not None and outline_score >= 0.12:
                shape_score = None
                piece_left_natural = outline_target
                light_box = []
                detection_method = "alpha_outline"
            else:
                return None

            # 记录可审查的定位依据。
            self.last_gap_detection = {"method": detection_method, "light_box": light_box, "shape_score": shape_score, "outline_score": outline_score, "model_target": model_target, "piece_left_natural": piece_left_natural}

            # 按背景图天然像素与 CSS 宽度比例换算目标。
            css_scale = float(background_rect["w"]) / float(background_array.shape[1])

            # 返回与 DOM piece_offset 同一坐标系的目标位置。
            return piece_left_natural * css_scale

        # 任何识别异常均不提交本轮验证码。
        except Exception:

            # 返回定位失败。
            return None

    def _wait_captcha_popup(self, browser, timeout_sec=20.0):
        """
        等待滑块弹窗渲染完成。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :param timeout_sec: 等待超时（秒）。
        :type timeout_sec: float
        :return: 弹窗探测结果。
        :rtype: Dict[str, Any]
        :raises RuntimeError: 弹窗等待超时时抛出。
        """

        # 计算等待截止时刻。
        deadline = time.time() + timeout_sec

        # 轮询探测弹窗。
        while time.time() < deadline:

            # 预校验已过关但实例未就绪时，等待实例并调用页面官方 show()。
            browser.evaluate(
                "(function(){var error=document.querySelector('#errorinfo');"
                "if(error && error.textContent.indexOf('验证码尚未加载完成') !== -1 && window.captchaInstance){"
                "error.textContent='';window.captchaInstance.show();}})()"
            )

            # 执行弹窗探测。
            probe_result = self._probe_captcha_dom(browser)

            # 探测成功且弹窗可见时返回。
            if probe_result and probe_result.get("ok"):

                # 返回探测结果。
                return probe_result

            # 按人手节奏休眠后重试。
            time.sleep(0.6)

        # 超时响亮报错（保存现场证据辅助判别风控升级或结构变化）。
        self._capture_failure_evidence(browser, "popup_timeout")

        # 抛出弹窗等待超时异常。
        raise RuntimeError("滑块弹窗等待超时（验证码未渲染或页面结构变化）")

    def _capture_failure_evidence(self, browser, evidence_tag):
        """
        保存失败现场证据（整页截图与页面状态 JSON）。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :param evidence_tag: 证据标签（用于文件命名）。
        :type evidence_tag: str
        :return: None。
        :rtype: None
        """

        # 捕获取证阶段异常（取证失败不掩盖原始故障）。
        try:

            # 确保运行目录存在。
            os.makedirs("runtime", exist_ok=True)

            # 生成时间戳后缀。
            timestamp_mark = time.strftime("%H%M%S")

            # 截取整页画面。
            png_bytes = browser.screenshot_bytes()

            # 写入现场截图。
            with open(os.path.join("runtime", f"aliyun_fail_{evidence_tag}_{timestamp_mark}.png"), "wb") as file_obj:

                # 写入 PNG 字节。
                file_obj.write(png_bytes)

            # 同轮原始图片一并留证，供离线复核识别坐标。
            for image_name, element_id in (("background", "aliyunCaptcha-img"), ("piece", "aliyunCaptcha-puzzle")):
                image_bytes = self._read_captcha_image(browser, element_id)
                if image_bytes:
                    with open(os.path.join("runtime", f"aliyun_fail_{evidence_tag}_{timestamp_mark}_{image_name}.png"), "wb") as image_file:
                        image_file.write(image_bytes)

            # 读取页面状态快照。
            page_state = browser.evaluate(
                "(function () {"
                "  return {url: window.location.href,"
                "    errorinfo: (document.querySelector('#errorinfo') || {}).textContent || '',"
                "    popup_visible: !!document.querySelector('#aliyunCaptcha-window-popup.window-show'),"
                "    user_agent: navigator.userAgent,"
                "    webdriver: navigator.webdriver,"
                "    login_responses: window.__ddiLoginResponses || [],"
                "    form_state: {ready: document.readyState, jquery_ready: !!(window.jQuery && window.jQuery.isReady),"
                "      init_captcha: typeof window.initAliyunCaptcha, captcha_instance: !!window.captchaInstance,"
                "      name_input: !!document.querySelector('#loginName'), password_input: !!document.querySelector('#loginPwd')},"
                "    title: document.title};"
                "})()"
            )

            # 写入现场状态。
            with open(os.path.join("runtime", f"aliyun_fail_{evidence_tag}_{timestamp_mark}.json"), "w", encoding="utf-8") as file_obj:

                # 写入状态 JSON。
                json.dump(page_state, file_obj, ensure_ascii=False, indent=2)

            # 输出证据位置。
            self.status_printer(f"失败现场证据已保存：runtime/aliyun_fail_{evidence_tag}_{timestamp_mark}.png/.json")

        # 取证失败时静默（不干扰主流程异常）。
        except Exception:

            # 忽略取证异常。
            pass

    def _load_official_captcha_sdk(self, browser):
        """
        在官方 CDN 脚本加载缓慢时补载同一份公开验证码代码。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :return: 官方初始化函数是否已就绪。
        :rtype: bool
        """

        # 已加载或已补载过时不重复请求。
        if self.sdk_fallback_attempted or browser.evaluate("typeof window.initAliyunCaptcha === 'function'"):

            # 返回当前加载状态。
            return bool(browser.evaluate("typeof window.initAliyunCaptcha === 'function'"))

        # 标记本轮已尝试补载。
        self.sdk_fallback_attempted = True
        sdk_url = "https://o.alicdn.com/captcha-frontend/aliyunCaptcha/AliyunCaptcha.js"

        # 捕获官方脚本下载与注入异常。
        try:

            # 输出补载状态。
            self.status_printer("官方验证码脚本加载缓慢，使用阿里官方源码补载")

            # 直连官方 CDN 下载公开脚本，携带业务页 Referer。
            request = urllib.request.Request(sdk_url, headers={"Referer": self.login_page_url})
            opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
            with opener.open(request, timeout=20) as response:
                sdk_source = response.read().decode("utf-8")
            self.status_printer(f"官方验证码源码下载完成，大小 {len(sdk_source)} 字符")

            # 校验响应确为预期验证码脚本。
            if len(sdk_source) < 10000 or "initAliyunCaptcha" not in sdk_source:

                # 返回补载失败。
                return False

            # 注入时保留官方脚本地址，供 SDK 推导自身资源路径。
            injection_js = """
            (function (source, officialUrl) {
                var descriptor = Object.getOwnPropertyDescriptor(document, 'currentScript');
                try {
                    Object.defineProperty(document, 'currentScript', {configurable: true, value: {src: officialUrl}});
                    var script = document.createElement('script');
                    script.textContent = source;
                    (document.head || document.documentElement).appendChild(script);
                } finally {
                    if (descriptor) { Object.defineProperty(document, 'currentScript', descriptor); }
                    else { delete document.currentScript; }
                }
                return typeof window.initAliyunCaptcha === 'function';
            })(""" + json.dumps(sdk_source) + ", " + json.dumps(sdk_url) + ")"

            # 执行补载并返回初始化函数状态。
            injected = bool(browser.evaluate(injection_js))
            self.status_printer(f"官方验证码源码补载{'完成' if injected else '未完成'}")
            return injected

        # 补载失败时保留原页面等待流程。
        except Exception:

            # 返回补载失败。
            return False

    def _fill_and_submit(self, browser):
        """
        填写账号密码并点击登录触发预校验。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :return: None。
        :rtype: None
        :raises RuntimeError: 表单填写或预校验唤起失败时抛出。
        """

        # 轮询等待表单就绪（页面加载慢或被风控插页时留足余量）。
        deadline = time.time() + 60.0
        sdk_fallback_time = time.time() + 10.0

        # 初始化表单就绪标记。
        form_ready = False

        # 轮询检测表单存在性。
        while time.time() < deadline:

            # 校验表单元素存在性。
            form_ready = browser.evaluate(
                "(function () {"
                "  var n = document.querySelector('#loginName, input[name=\"loginName\"], input[placeholder=\"登录账号\"]');"
                "  var p = document.querySelector('#loginPwd, input[name=\"loginPwd\"], input[type=\"password\"]');"
                "  return !!(n && p && window.jQuery && window.jQuery.isReady && typeof window.initAliyunCaptcha === 'function');"
                "})()"
            )

            # 表单就绪时终止轮询。
            if form_ready:

                # 跳出轮询。
                break

            # 官方脚本超过 10 秒未加载时补载一次。
            if time.time() >= sdk_fallback_time:
                self._load_official_captcha_sdk(browser)

            # 短歇后重试。
            time.sleep(0.5)

        # 表单元素缺失时保存现场证据并响亮报错。
        if not form_ready:

            # 保存现场证据。
            self._capture_failure_evidence(browser, "form_missing")

            # 抛出表单缺失异常。
            raise RuntimeError("登录页账号或密码输入框未就绪")

        # 填写账号与密码并派发输入事件（触发站点可能的监听）。
        fill_result = browser.evaluate(
            "(function (name, pwd) {"
            "  var n = document.querySelector('#loginName, input[name=\"loginName\"], input[placeholder=\"登录账号\"]');"
            "  var p = document.querySelector('#loginPwd, input[name=\"loginPwd\"], input[type=\"password\"]');"
            "  if (!n || !p) { return false; }"
            "  n.value = name; p.value = pwd;"
            "  n.dispatchEvent(new Event('input', {bubbles: true}));"
            "  p.dispatchEvent(new Event('input', {bubbles: true}));"
            "  return true;"
            "})(" + json.dumps(self.login_name) + ", " + json.dumps(self.login_password) + ")"
        )

        # 填写失败时立即终止，不点击一个空表单。
        if not fill_result:

            # 抛出表单填写异常。
            raise RuntimeError("登录账号或密码输入框写入失败")

        # 定位登录提交按钮。
        submit_rect = browser.evaluate(
            "(function () {"
            "  var b = document.querySelector('#form button[type=submit], #form input[type=submit], .session-login__form button, button[type=submit], input[type=submit]');"
            "  if (!b) { b = Array.prototype.find.call(document.querySelectorAll('button'), function (item) { return item.textContent.indexOf('登录') !== -1; }); }"
            "  if (!b) { return null; }"
            "  var r = b.getBoundingClientRect();"
            "  return {x: r.x + r.width / 2, y: r.y + r.height / 2};"
            "})()"
        )

        # 提交按钮缺失时响亮报错。
        if not submit_rect:

            # 抛出提交按钮缺失异常。
            raise RuntimeError("登录提交按钮定位失败")

        # 先把鼠标移到按钮附近再可信点击（贴近真人操作）。
        browser.mouse_move(submit_rect["x"] - 18, submit_rect["y"] + 9)

        # 短歇后移动到按钮中心。
        time.sleep(0.18)

        # 移动到按钮中心。
        browser.mouse_move(submit_rect["x"], submit_rect["y"])

        # 按下鼠标。
        browser.mouse_press(submit_rect["x"], submit_rect["y"])

        # 人手节奏停顿。
        time.sleep(0.09)

        # 释放鼠标完成点击。
        browser.mouse_release(submit_rect["x"], submit_rect["y"])

        # 等待点击触发预校验；无响应时才调用页面原生表单提交，避免重复请求。
        time.sleep(0.8)
        request_observed = browser.evaluate(
            "(window.__ddiLoginPending > 0) || (window.__ddiLoginResponses || []).some(function (item) { return String(item.url).indexOf('/user/login/check') !== -1; })"
        )
        if not request_observed:

            # 使用页面自身 submit 处理器触发同一条预校验链路。
            browser.evaluate("document.querySelector('#form').requestSubmit()")

    def _build_trajectory_engine(self):
        """
        优先使用真人轨迹模板，模板缺失或损坏时回退通用仿人轨迹。

        :return: 闭环控制器使用的轨迹引擎。
        :rtype: HumanTrajectoryEngine
        """

        # 导入路径与打包运行标识。
        from pathlib import Path
        import sys

        # 打包后读取内嵌模板，源码运行读取 tools 目录。
        if getattr(sys, "frozen", False):
            template_path = Path(getattr(sys, "_MEIPASS", "")) / "human_slide_trail.json"
        else:
            template_path = Path(__file__).resolve().parents[1] / "tools" / "human_slide_trail.json"

        # 捕获模板读取异常。
        try:

            # 读取模板并构建轨迹引擎。
            with open(template_path, "r", encoding="utf-8") as template_file:
                template_data = json.load(template_file)
            return TemplateTrajectoryEngine(template_data)

        # 模板不可用时使用通用轨迹。
        except Exception:

            # 返回通用仿人轨迹引擎。
            return HumanTrajectoryEngine()

    def _read_piece_x(self, browser):
        """
        读取拼图块当前横坐标（相对背景图左缘）。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :return: 拼图块横坐标（CSS 像素），读取失败返回 None。
        :rtype: Optional[float]
        """

        # 重新探测弹窗几何。
        probe_result = self._probe_captcha_dom(browser)

        # 探测失败时返回空。
        if not probe_result or not probe_result.get("ok"):

            # 返回读取失败。
            return None

        # 返回拼图块相对背景图左缘的横坐标。
        return probe_result.get("piece_offset")

    def login(self, max_slide_attempts=3):
        """
        执行完整浏览器登录并回收会话 Cookie。

        :param max_slide_attempts: 最大滑块尝试次数（防封纪律硬顶）。
        :type max_slide_attempts: int
        :return: 登录结果（含 Cookie 列表与浏览器 UA）。
        :rtype: Dict[str, Any]
        :raises RuntimeError: 连续失败达上限或触发防封熔断时抛出。
        """

        # 校验滑块尝试上限不得超过防封纪律。
        effective_attempts = min(max(1, int(max_slide_attempts)), 3)

        # 初始化最近一次失败原因。
        last_error = ""

        # 按尝试轮次执行。
        for attempt_index in range(effective_attempts):

            # 捕获单轮失败（失败退避后重试）。
            try:

                # 执行单轮登录尝试。
                return self._login_once()

            # 捕获防封熔断异常直接上抛（不可重试）。
            except RuntimeError as error:

                # 熔断类异常关键词命中时直接上抛。
                if "防封号闸门熔断" in str(error):

                    # 原样上抛熔断异常。
                    raise

                # 记录失败原因。
                last_error = str(error)

            # 输出本轮失败提示。
            self.status_printer(f"第 {attempt_index + 1}/{effective_attempts} 轮登录失败：{last_error}")

            # 未到最后一轮时按指数退避等待。
            if attempt_index < effective_attempts - 1:

                # 计算指数退避秒数（120/240 秒底长）。
                backoff_sec = self.guard.min_slide_interval_sec * (2 ** attempt_index)

                # 输出退避提示。
                self.status_printer(f"指数退避 {int(backoff_sec)} 秒后重试")

                # 退避休眠。
                time.sleep(backoff_sec)

        # 连续失败响亮报错。
        raise RuntimeError(f"浏览器登录连续 {effective_attempts} 轮失败，最后一轮原因：{last_error}")

    def _login_once(self):
        """
        执行单轮登录尝试（页面加载至 Cookie 回收）。

        :return: 登录结果（含 Cookie 列表与浏览器 UA）。
        :rtype: Dict[str, Any]
        """

        # 校验页面加载额度。
        self.guard.ensure_page_load_allowed()

        # 记录页面加载。
        self.guard.record_page_load()

        # 初始化浏览器驱动器。
        browser = CdpBrowser(edge_path=self.edge_path, headless=self.headless)

        # 捕获全流程异常保证浏览器必然清理。
        try:

            # 打开登录页。
            browser.start(self.login_page_url)

            # 使用 CDP 注入可信鼠标事件。
            mouse = browser

            # 输出阶段状态。
            self.status_printer("登录页已打开，填写表单并触发预校验")

            # 人手节奏等待页面稳定。
            time.sleep(1.2)

            # 记录本轮开始前已有的会话令牌，后续只接受本轮新签发的令牌。
            initial_flow_tokens = {
                str(item.get("value") or "")
                for item in browser.get_cookies([self.login_page_url])
                if item.get("name") == "FLOW_TOKEN" and item.get("value")
            }

            # 安装只读响应观察器，不记录密码、验证码参数或令牌内容。
            browser.evaluate(
                "(function(){window.__ddiLoginResponses=[];window.__ddiLoginPending=0;"
                "var open=XMLHttpRequest.prototype.open;var send=XMLHttpRequest.prototype.send;"
                "XMLHttpRequest.prototype.open=function(method,url){this.__ddiUrl=url;return open.apply(this,arguments);};"
                "XMLHttpRequest.prototype.send=function(){var xhr=this;if(String(xhr.__ddiUrl||'').indexOf('/user/login')!==-1){window.__ddiLoginPending++;}"
                "this.addEventListener('loadend',function(){"
                "if(String(xhr.__ddiUrl||'').indexOf('/user/login')!==-1){window.__ddiLoginPending--;"
                "var body={};try{body=JSON.parse(xhr.responseText||'{}');}catch(e){}"
                "window.__ddiLoginResponses.push({url:xhr.__ddiUrl,status:xhr.status,success:body.success,msg:body.msg||'',token_present:!!(body.data&&body.data.token)});"
                "}});return send.apply(this,arguments);};})()"
            )

            # 填表并点击登录。
            self._fill_and_submit(browser)

            # 等待预校验通过并唤起滑块弹窗。
            popup_probe = self._wait_captcha_popup(browser)

            # 输出阶段状态。
            self.status_printer("滑块弹窗已唤起，定位缺口")

            # 读取背景图几何。
            background_rect = popup_probe.get("background")

            # 背景图缺失时响亮报错。
            if not background_rect:

                # 抛出背景图缺失异常。
                raise RuntimeError("滑块弹窗内未探测到背景图")

            # 定位拼图左缘目标（与 DOM 的 piece_offset 使用同一相对坐标系）。
            piece_target_x = self._detect_gap_x(browser, background_rect)

            # 缺口定位失败时响亮报错。
            if piece_target_x is None:

                # 保存本轮原始图片与弹窗现场。
                self._capture_failure_evidence(browser, "gap_detection")

                # 抛出缺口定位失败异常。
                raise RuntimeError("缺口定位失败（原始图片读取或轮廓匹配异常）")

            # 输出左缘目标坐标。
            self.status_printer(f"拼图块左缘目标 x={piece_target_x:.1f}px")

            # 读取滑块手柄几何。
            button_center = popup_probe["handle"]

            # 计算手柄中心视口横坐标。
            press_x = button_center["x"] + button_center["w"] / 2

            # 计算手柄中心视口纵坐标。
            press_y = button_center["y"] + button_center["h"] / 2

            # 计算手柄最大行程（滑轨宽度减手柄宽度）。
            slider_max = popup_probe["track"]["w"] - button_center["w"]

            # 读取拼图块初始横坐标。
            initial_piece_x = popup_probe.get("piece_offset")

            # 拼图位置读取失败时按零处理。
            initial_piece_x = initial_piece_x if initial_piece_x is not None else 0.0

            # 校验滑块提交额度（先熔断判断再等待，避免额度耗尽时白等间隔）。
            self.guard.ensure_slide_allowed()

            # 等待滑块提交窗口开放（防封最小间隔）。
            self.guard.wait_window_for_slide(self.status_printer)

            # 记录滑块提交。
            self.guard.record_slide_submit()

            # 使用绝对时间调度，吸收 CDP 往返耗时，避免实际拖动越来越慢。
            planned_elapsed_ms = 0.0
            drag_start_monotonic = time.monotonic()

            # 定义单步执行回调（按碎片实测位置闭环修正，不假定固定速度映射）。
            def on_step(pointer_x, dy_step, dt_ms):
                """
                执行单步鼠标派发。

                :param pointer_x: 累计指针横坐标。
                :type pointer_x: float
                :param dy_step: 本步纵向位移。
                :type dy_step: float
                :param dt_ms: 本步耗时（毫秒）。
                :type dt_ms: float
                :return: None。
                :rtype: None
                """

                # 声明并推进累计计划时刻。
                nonlocal planned_elapsed_ms
                planned_elapsed_ms += dt_ms

                # 派发可信移动事件。
                mouse.mouse_move(press_x + pointer_x, press_y + dy_step, buttons=1)

                # 仅当计划领先于实际耗时才等待。
                drift_ms = planned_elapsed_ms - (time.monotonic() - drag_start_monotonic) * 1000.0
                time.sleep(max(0.004, drift_ms / 1000.0))

            # 定义拼图位置测量回调（读取页面实时几何）。
            def measure_piece_x(pointer_x_value):
                """
                读取拼图块实时横坐标。

                :param pointer_x_value: 当前指针横坐标（未使用，保持接口一致）。
                :type pointer_x_value: float
                :return: 拼图块横坐标。
                :rtype: float
                """

                # 给浏览器留出固定渲染时间，避免后台标签的帧回调永不返回。
                time.sleep(0.02)

                # 读取拼图位置。
                piece_x_value = self._read_piece_x(browser)

                # 读取失败时沿用上次位置（感知为静止）。
                if piece_x_value is None:

                    # 返回最近已知位置。
                    return measure_piece_x.last_known

                # 更新最近已知位置。
                measure_piece_x.last_known = piece_x_value

                # 返回拼图位置。
                return piece_x_value

            # 初始化测量回调的位置缓存。
            measure_piece_x.last_known = initial_piece_x

            # 先把鼠标移到滑块按钮附近（贴近真人取位）。
            mouse.mouse_move(press_x - 14, press_y + 7)

            # 短歇后移动到按钮中心。
            time.sleep(0.16)

            # 移动到按钮中心。
            mouse.mouse_move(press_x, press_y)

            # 按下滑块按钮。
            mouse.mouse_press(press_x, press_y)

            # 人手节奏停顿（起手迟滞随机化）。
            time.sleep(0.17 + random.uniform(0.0, 0.16))

            # 执行闭环拖动（派发与测量共用主循环，保证所见即所拖；目标为拼图块左缘位置）。
            drag_result = ClosedLoopController(self._build_trajectory_engine(), float(piece_target_x), measure_piece_x, slider_max=float(slider_max), tolerance_px=self.ALIGN_TOLERANCE_PX, seed=None).run(on_step=on_step, initial_piece_x=float(initial_piece_x))

            # 松手前重新读取碎片位置，禁止把控制器自报结果当作真实对齐。
            final_piece_x = self._read_piece_x(browser)
            final_error = abs(float(piece_target_x) - float(final_piece_x)) if final_piece_x is not None else float("inf")

            # 输出拖动结果。
            self.status_printer(f"拖动完成：步数 {len(drag_result.steps)}，实测误差 {final_error:.1f}px")

            # 未实测对齐时保留现场并终止本轮，绝不松开滑块提交错误坐标。
            if not drag_result.success or not drag_result.pointer_path or final_error > self.ALIGN_TOLERANCE_PX:

                # 保存未对齐现场。
                self._capture_failure_evidence(browser, "not_aligned")

                # 响亮报告真实误差。
                raise RuntimeError(f"滑块未实测对齐，误差 {final_error:.1f}px，本轮未松手提交")

            # 留存松手前真实对齐画面。
            os.makedirs("runtime", exist_ok=True)
            aligned_stamp = time.strftime("%H%M%S")
            with open(os.path.join("runtime", f"aliyun_aligned_{aligned_stamp}.png"), "wb") as image_file:
                image_file.write(browser.screenshot_bytes())
            with open(os.path.join("runtime", f"aliyun_aligned_{aligned_stamp}.json"), "w", encoding="utf-8") as state_file:
                json.dump({"target_piece_x": piece_target_x, "actual_piece_x": final_piece_x, "error_px": final_error, "pointer_offset": drag_result.pointer_path[-1], "detection": self.last_gap_detection}, state_file, ensure_ascii=False, indent=2)

            # 凝视停顿后在当前手柄位置释放按钮。
            time.sleep(0.2 + random.uniform(0.0, 0.2))
            mouse.mouse_release(press_x + drag_result.pointer_path[-1], press_y)

            # 等待登录结果（页面回调自动提交正式登录）。
            login_success = self._wait_login_result(browser, excluded_flow_tokens=initial_flow_tokens)

            # 输出登录判定结果。
            self.status_printer(f"登录判定：{'成功' if login_success else '未通过'}")

            # 登录失败时保存现场证据并抛出可重试异常。
            if not login_success:

                # 保存失败现场证据。
                self._capture_failure_evidence(browser, "login_rejected")

                # 抛出登录未通过异常。
                raise RuntimeError("滑块提交后登录未通过（风控判定或账号校验失败）")

            # 回收会话 Cookie。
            cookies = browser.get_cookies([self.login_page_url.split("/user/")[0]])

            # 读取浏览器 UA。
            user_agent = str(browser.evaluate("navigator.userAgent") or "")

            # 返回登录结果。
            return {"cookies": cookies, "user_agent": user_agent}

        # 兜底清理浏览器。
        finally:

            # 关闭浏览器并清理临时配置。
            browser.close()

    def _wait_login_result(self, browser, timeout_sec=18.0, excluded_flow_tokens=None):
        """
        等待正式登录后的首页跳转与本轮新签发会话令牌。

        预校验接口的 success=true 不代表验证码或正式登录成功，不参与判定。

        :param browser: CDP 浏览器驱动器。
        :type browser: CdpBrowser
        :param timeout_sec: 等待超时（秒）。
        :type timeout_sec: float
        :param excluded_flow_tokens: 本轮开始前已经存在的令牌值。
        :type excluded_flow_tokens: set[str] | None
        :return: 登录是否成功。
        :rtype: bool
        """

        # 初始化本轮开始前的旧令牌集合。
        old_tokens = excluded_flow_tokens or set()

        # 计算等待截止时刻。
        deadline = time.time() + timeout_sec

        # 轮询登录结果。
        while time.time() < deadline:

            # 捕获页面状态读取异常（跳转瞬间可能求值失败）。
            try:

                # 读取当前路径与站点 Cookie。
                current_path = str(browser.evaluate("window.location.pathname") or "")
                cookies = browser.get_cookies([self.login_page_url])

                # 提取非本轮旧值的 FLOW_TOKEN。
                fresh_tokens = {
                    str(item.get("value") or "")
                    for item in cookies
                    if item.get("name") == "FLOW_TOKEN" and item.get("value") and str(item.get("value")) not in old_tokens
                }

                # 首页跳转与新会话令牌同时成立才判定成功。
                if self.SUCCESS_PATH_MARK in current_path and fresh_tokens:

                    # 判定登录成功。
                    return True

            # 状态读取异常时按轮询继续。
            except Exception:

                # 继续轮询。
                pass

            # 人手节奏休眠后重试。
            time.sleep(0.8)

        # 超时判定登录失败。
        return False
