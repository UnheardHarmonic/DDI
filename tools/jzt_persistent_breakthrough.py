# -*- coding: utf-8 -*-
"""
九州通阿里滑块常驻浏览器突破脚本。

单次启动 Edge 常驻复用（固定调试端口与固定 profile，不再反复开关），
在同一标签页内持续循环试错：触发滑块 → 截图定位缺口 → 按住拖动
闭环收敛 → 重合确认 → 释放验证 → 失败刷新滑块重试，直至登录突破。
"""

# 导入标准库。
import json
import os
import sys
import time

# 追加项目根到模块路径。
sys.path.insert(0, r"D:\PycharmProjects\pythonProject\King_Code\DDI\DDI V15.0")

# 导入图像处理库。
import cv2
import numpy as np
import urllib.request

# 导入本地账号配置。
from ddi_framework.account_config_local import ACCOUNTS as LOCAL_ACCOUNTS

# 导入阿里滑块登录编排器（复用填表/等弹窗/缺口检测/拼图测量方法）。
from ddi_framework.aliyun_captcha_login import AliyunCaptchaLoginFlow

# 导入轨迹引擎与闭环控制器。
from ddi_framework.human_trajectory import ClosedLoopController, HumanTrajectoryEngine

# 读取辽宁九州通账号。
account = LOCAL_ACCOUNTS["辽宁九州通医药有限公司"]
LOGIN_NAME = str(account.get("账号", "")).strip()
LOGIN_PASSWORD = str(account.get("密码", "")).strip()

# 常驻浏览器固定参数。
FIXED_DEBUG_PORT = 9222
PROFILE_DIR = r"C:/Users/Admin/AppData/Local/Temp/zcode_batches/edge_profile"
LOGIN_URL = "https://flow.jztit.com/user/login.html"

# 轨迹调优参数（100Hz 事件率 + 拟人曲线）。
TOTAL_STEPS = 80
DRAG_MS = 800


# 定义调试端点就绪检测函数。
def debug_endpoint_alive():

    """
    探测固定调试端口是否已有可用的 Edge 调试实例。

    :return: 端点存活返回 True。
    :rtype: bool
    """

    # 捕获探测异常。
    try:

        resp = urllib.request.urlopen("http://127.0.0.1:%d/json/version" % FIXED_DEBUG_PORT, timeout=2)

        # 存活。
        return resp.status == 200

    # 处理失败。
    except Exception:

        # 不存活。
        return False


# 定义浏览器实例获取函数。
def get_browser():

    """
    复用或启动常驻 Edge 并附着登录页标签。

    :return: CDP 浏览器驱动器。
    :rtype: CdpBrowser
    """

    # 懒加载浏览器类。
    from ddi_framework.aliyun_captcha_login import CdpBrowser

    # 构建驱动器（关闭自动清理进程）。
    browser = CdpBrowser(edge_path=None, headless=False, window_size=(1280, 720))

    # 判断调试端点存活（复用已启动的常驻实例）。
    if debug_endpoint_alive():

        # 复用固定端口。
        browser.debug_port = FIXED_DEBUG_PORT

        # 附着登录页标签。
        browser._attach_page_target(LOGIN_URL)

        # 返回驱动器。
        return browser

    # 初始化浏览器内部启动方法重写（固定端口与固定 profile + 抑制同步弹窗）。
    def patched_start(inner_browser, url):

        """
        以固定端口与固定 profile 启动 Edge。

        :param inner_browser: 驱动器实例。
        :type inner_browser: CdpBrowser
        :param url: 启动页面地址。
        :type url: str
        :return: None。
        :rtype: None
        """

        # 固定调试端口。
        inner_browser.debug_port = FIXED_DEBUG_PORT

        # 组装启动参数（固定 profile 保留状态，抑制微软同步弹窗）。
        launch_args = [
            inner_browser.edge_path,
            "--remote-debugging-port=%d" % FIXED_DEBUG_PORT,
            "--user-data-dir=" + PROFILE_DIR.replace("/", "\\"),
            "--no-first-run",
            "--no-default-browser-check",
            "--disable-session-crashed-bubble",
            "--disable-features=msImplicitSignin,msEdgeSyncPromo,msSyncDialog",
            "--window-size=1280,720",
            "--lang=zh-CN",
            url,
        ]

        # 启动 Edge 子进程。
        inner_browser.process = __import__("subprocess").Popen(launch_args, stdout=__import__("subprocess").DEVNULL, stderr=__import__("subprocess").DEVNULL)

        # 等待调试端点就绪并附着。
        time.sleep(2.0)
        inner_browser._attach_page_target(url)

    # 替换驱动器启动方法。
    browser.start = lambda url: patched_start(browser, url)

    # 首次启动（固定 profile 目录确保存在）。
    os.makedirs(PROFILE_DIR, exist_ok=True)
    browser.start(LOGIN_URL)

    # 预热等待。
    time.sleep(1.5)

    # 返回驱动器。
    return browser


# 实例化流程编排器（复用填表/等弹窗方法）。
flow = AliyunCaptchaLoginFlow(
    LOGIN_URL,
    LOGIN_NAME,
    LOGIN_PASSWORD,
    status_printer=lambda m: print("[阶段]", m, flush=True),
    guard_ledger_path=os.path.join(r"C:/Users/Admin/AppData/Local/Temp/zcode_batches", "aliyun_guard.json"),
)


# 定义缺口定位函数（隐藏拼图截图 + 窄带 Canny 双峰组合）。
def detect_gap(browser):

    """
    隐藏拼图块截图并定位缺口左缘 CSS 横坐标。

    :param browser: CDP 浏览器驱动器。
    :type browser: CdpBrowser
    :return: 缺口左缘 CSS 横坐标，定位失败返回 -1。
    :rtype: float
    """

    # 读取背景图几何与隐藏拼图。
    rect = browser.evaluate(
        "JSON.stringify((function(){var p=document.querySelector('#aliyunCaptcha-puzzle');"
        "if(p)p.style.visibility='hidden';"
        "var b=document.querySelector('#aliyunCaptcha-img').getBoundingClientRect();"
        "return {x:b.x,y:b.y,w:b.width,h:b.height};})())"
    )
    rect_data = json.loads(rect)

    # 区域截图。
    png_bytes = browser.screenshot_bytes(clip={"x": rect_data["x"], "y": rect_data["y"], "width": rect_data["w"], "height": rect_data["h"]})

    # 恢复拼图块显示。
    browser.evaluate("document.querySelector('#aliyunCaptcha-puzzle').style.visibility='visible'")

    # 缺口检测截图落盘（供目视核对定位准确性）。
    stamp = time.strftime("%H%M%S")
    with open(r"C:/Users/Admin/AppData/Local/Temp/zcode_batches/gap_detect_" + stamp + ".png", "wb") as img_out:
        img_out.write(png_bytes)

    # 解码截图。
    raw = cv2.imdecode(np.frombuffer(png_bytes, np.uint8), cv2.IMREAD_COLOR)

    # 转灰度并取拼图行窄带。
    gray = cv2.cvtColor(raw, cv2.COLOR_BGR2GRAY)
    band = cv2.Canny(gray[120:200, :], 60, 170)

    # 按列统计边缘密度并收集密度峰。
    col = band.mean(axis=0)
    cand = [(float(col[i:i + 2].mean()), i) for i in range(30, raw.shape[1] - 12)]
    cand.sort(reverse=True)
    top = [i for v, i in cand[:18]]

    # 找间隔 34~54 的双峰组合（缺口左右缘）。
    pairs = []
    for a in top:
        for b in top:
            if 34 <= b - a <= 54:
                pairs.append((float(col[a]) + float(col[b]), a, b))
    pairs.sort(reverse=True)

    # 无组合返回失败。
    if not pairs:
        return -1.0

    # 返回缺口左缘 CSS 横坐标。
    return rect_data["x"] + pairs[0][1]


# 获取常驻浏览器。
browser = get_browser()
print("[常驻] 浏览器就绪", flush=True)

# 主循环：同一浏览器内持续试错。
attempt = 0
while True:
    attempt += 1
    print(f"===== 第 {attempt} 轮 =====", flush=True)

    # 捕获单轮异常（浏览器不关闭，继续下一轮）。
    try:

        # 回到登录页（同标签导航，不新开窗口）。
        browser.evaluate("location.href='" + LOGIN_URL + "'")
        time.sleep(1.5)

        # 填表并触发预校验。
        flow._fill_and_submit(browser)

        # 等待滑块弹窗。
        popup_probe = flow._wait_captcha_popup(browser)

        # 定位缺口。
        gap_left_css = detect_gap(browser)
        print("[缺口]", round(gap_left_css, 1), flush=True)

        # 缺口失败换图重来。
        if gap_left_css < 0:
            print("[失败] 缺口定位失败，刷新滑块", flush=True)
            browser.evaluate("document.querySelector('#aliyunCaptcha-btn-refresh') && document.querySelector('#aliyunCaptcha-btn-refresh').click()")
            time.sleep(2.0)
            continue

        # 读取手柄与拼图几何。
        slider_probe = browser.evaluate(
            "JSON.stringify((function(){var s=document.querySelector('#aliyunCaptcha-sliding-slider').getBoundingClientRect();"
            "var p=document.querySelector('#aliyunCaptcha-puzzle').getBoundingClientRect();"
            "var t=document.querySelector('#aliyunCaptcha-sliding-body').getBoundingClientRect();"
            "return {sx:s.x+20,sy:s.y+20,tw:t.width-40,px:p.x};})())"
        )
        geo = json.loads(slider_probe)

        # 拼图剪影起点。
        piece_start_css = geo["px"] + 2.0

        # 拼图需移动距离。
        piece_move = gap_left_css - piece_start_css

        # 手柄拖动距离（行程比例修正）。
        handle_move = piece_move * (260.0 / 248.0)
        print("[计划] 拼图", round(piece_move, 1), "| 手柄", round(handle_move, 1), flush=True)

        # 生成 80 点拟人路径（100Hz 事件率）。
        start_x = geo["sx"]
        start_y = geo["sy"]
        path = []
        for i in range(1, TOTAL_STEPS + 1):
            ratio = i / TOTAL_STEPS
            eased = 10 * ratio ** 3 - 15 * ratio ** 4 + 6 * ratio ** 5
            jitter_y = __import__("math").sin(i * 0.9) * 1.2 + (__import__("random").random() - 0.5) * 0.8
            path.append({"x": round(start_x + eased * handle_move + (__import__("random").random() - 0.5) * 0.8), "y": round(start_y + jitter_y)})
        path[TOTAL_STEPS - 1] = {"x": round(start_x + handle_move), "y": start_y}

        # 定义拼图测量回调（DOM 实时读拼图 IMG 左缘）。
        def measure_piece_x(pointer_x_value):

            # 读取拼图块当前视口横坐标。
            current = browser.evaluate("document.querySelector('#aliyunCaptcha-puzzle').getBoundingClientRect().x")

            # 返回浮点值。
            return float(current)

        # 按下滑块手柄。
        browser.mouse_press(start_x, start_y)

        # 起手迟滞。
        time.sleep(0.24)

        # 闭环拖动（拖到拼图左缘对齐缺口左缘，容差 2.5px 内自动收敛）。
        drag_result = ClosedLoopController(
            HumanTrajectoryEngine(),
            float(gap_left_css),
            measure_piece_x,
            slider_max=float(geo["tw"]),
            seed=None,
        ).run(on_step=lambda px, dy, dt: (browser.mouse_move(start_x + px, start_y + dy), time.sleep(max(0.004, dt / 1000.0))), initial_piece_x=2.0)
        print("[拖动] 步数", len(drag_result.steps), "| 最终误差", round(drag_result.final_error, 2), flush=True)

        # 凝视停顿。
        time.sleep(0.25)

        # 释放滑块（触发验证与正式登录）。
        last_x = drag_result.pointer_path[-1] if drag_result.pointer_path else (start_x + handle_move)
        browser.mouse_release(last_x, start_y)

        # 等待登录判定。
        time.sleep(3.0)

        # 读取页面判定结果。
        result_text = browser.evaluate(
            "JSON.stringify({url:location.href,err:(document.querySelector('#errorinfo')||{textContent:''}).textContent,ck:(document.cookie.match(/FLOW_TOKEN=([^;]+)/)||[])[1]||''})"
        )
        result_data = json.loads(result_text)
        print("[结果]", result_data["url"][:60], "| err:", result_data["err"][:50], "| FLOW_TOKEN:", "有" if result_data["ck"] else "无", flush=True)

        # 判定突破。
        if result_data["ck"] or "/index.html" in result_data["url"]:
            print("===== 突破：登录成功，导出会话 Cookie =====", flush=True)
            cookies = browser.get_cookies(["https://flow.jztit.com"])
            with open(r"C:/Users/Admin/AppData/Local/Temp/zcode_batches/jzt_cookies_breakthrough.json", "w", encoding="utf-8") as cookie_out:
                json.dump(cookies, cookie_out, ensure_ascii=False, indent=2)
            print("Cookie 已导出，脚本结束", flush=True)
            sys.exit(0)

        # 未通过：刷新滑块进入下一轮。
        browser.evaluate("document.querySelector('#aliyunCaptcha-btn-refresh') && document.querySelector('#aliyunCaptcha-btn-refresh').click()")
        time.sleep(2.0)

    # 异常兜底（浏览器不关闭）。
    except Exception as error:
        print("[异常]", str(error)[:200], flush=True)
        time.sleep(5.0)
