# -*- coding: utf-8 -*-
"""
国药控股徐州在线流向平台协议适配器。

本模块负责国药控股徐州有限公司在线查询平台（www1.ybrdyy.com）的
WebForms 验证码登录、购进流向/纯销流向/库存快照协议查询与原始字段 Excel 落地。

平台特征：ASP.NET WebForms 整页回传站点，登录与查询共用页面路径 POST，
查询由业务区图片按钮坐标提交触发，响应为完整 HTML 页面；不勾选分页复选框时
服务端一次返回区间全量记录，单次查询跨度上限约 180 天，适配器按 180 天
自动分片循环汇聚；正式原始 Excel 表头以响应页面数据表格的表头行为唯一来源。
"""

# 导入操作系统路径模块。
import os

# 导入时间模块。
import time

# 导入正则表达式模块。
import re

# 导入日期解析对象。
from datetime import datetime, timedelta

# 导入 HTML 标准解析器。
from html.parser import HTMLParser

# 导入表单编码函数。
from urllib.parse import urlencode

# 导入平台适配器基类。
from ddi_framework import BasePlatform

# 导入 Excel 统一样式函数。
from ddi_framework import apply_standard_excel_style

# 导入验证码识别器。
from ddi_framework import CaptchaSolver

# 导入日志打印器。
from ddi_framework import PrintHandler

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入正式原始 Excel 写入函数。
from ddi_framework.raw_fields import write_formal_raw_excel


# 定义数据类型与业务页、日期需求及表头契约映射。
DATA_TYPE_CONFIG = {

    "购进流向": {"页面": "/WMArrival.aspx", "需要日期": True, "表头首列": "日期", "表头签名列": "件装量", "日期列": "日期"},

    "纯销流向": {"页面": "/WMSaleFlow.aspx", "需要日期": True, "表头首列": "日期", "表头签名列": "单据Id", "日期列": "日期"},

    "库存": {"页面": "/WMLeechdomSerial.aspx", "需要日期": False, "表头首列": "商品码", "表头签名列": "库存数", "日期列": ""},

}

# 定义单次查询最大跨度天数（服务端限制超出约 180 天的时间段会拒绝查询）。
MAX_QUERY_SPAN_DAYS = 180

# 定义登录单次会话最大验证码拉取次数。
MAX_LOGIN_ROUNDS = 12

# 定义登录连续错误答案上限（防账号锁定）。
MAX_WRONG_ANSWERS = 4

# 定义相邻查询分片之间的间隔秒数（降低连续提交触发风控的概率）。
QUERY_DELAY_SECONDS = 1.2

# 定义查询跨度超限的服务端告警文本特征。
SPAN_LIMIT_MARKER = "超出权限"


# 定义徐州平台表单解析器。
class GyxzFormParser(HTMLParser):

    """
    解析徐州平台页面的表单字段与图片按钮。

    :return: 徐州平台表单解析器实例。
    :rtype: GyxzFormParser
    """

    # 定义解析器初始化方法。
    def __init__(self):

        """
        初始化字段与按钮集合。

        :return: None。
        :rtype: None
        """

        # 调用父类初始化逻辑。
        super().__init__(convert_charrefs=True)

        # 初始化表单字段字典。
        self.fields = {}

        # 初始化提交按钮字典。
        self.buttons = {}

    # 定义开始标签处理方法。
    def handle_starttag(self, tag, attrs):

        """
        捕获输入控件字段与按钮。

        :param tag: 标签名称。
        :type tag: str
        :param attrs: 标签属性列表。
        :type attrs: list[tuple[str, str | None]]
        :return: None。
        :rtype: None
        """

        # 过滤非输入控件标签。
        if tag.lower() != "input":

            # 结束当前标签处理。
            return

        # 转换标签属性为字典。
        attr_map = {name: value or "" for name, value in attrs}

        # 读取输入控件名称。
        field_name = attr_map.get("name", "")

        # 跳过无名控件。
        if not field_name:

            # 结束当前控件处理。
            return

        # 读取输入控件类型与值。
        field_type = attr_map.get("type", "text").lower()
        field_value = attr_map.get("value", "")

        # 判断输入控件是否为提交类按钮。
        if field_type in ("submit", "button", "image"):

            # 保存按钮字段。
            self.buttons[field_name] = field_value

            # 结束按钮字段处理。
            return

        # 判断未选中的单选框或复选框。
        if field_type in ("radio", "checkbox") and "checked" not in attr_map:

            # 跳过未选中的选择控件。
            return

        # 保存普通输入控件字段。
        self.fields[field_name] = field_value

    # 定义表单字段校验方法。
    def require_viewstate(self):

        """
        校验当前页面携带 WebForms 状态字段。

        :return: None。
        :rtype: None
        """

        # 判断状态字段缺失。
        if "__VIEWSTATE" not in self.fields:

            # 抛出页面状态异常。
            raise RuntimeError("页面未返回 __VIEWSTATE，当前响应可能不是 WebForms 表单页")


# 定义徐州平台表格解析器。
class GyxzTableParser(HTMLParser):

    """
    解析徐州平台响应页面中的全部表格行列。

    :return: 徐州平台表格解析器实例。
    :rtype: GyxzTableParser
    """

    # 定义解析器初始化方法。
    def __init__(self):

        """
        初始化表格集合与行列缓冲。

        :return: None。
        :rtype: None
        """

        # 调用父类初始化逻辑。
        super().__init__(convert_charrefs=True)

        # 初始化全部表格集合（元素为数据行集合）。
        self.tables = []

        # 初始化当前表格的数据行集合。
        self.current_rows = []

        # 初始化当前行单元格集合。
        self.cells = []

        # 初始化当前单元格文本缓冲。
        self.text_parts = []

        # 初始化当前是否处于单元格内。
        self.in_cell = False

        # 初始化当前是否处于表格内。
        self.in_table = False

    # 定义开始标签处理方法。
    def handle_starttag(self, tag, attrs):

        """
        捕获表格、行与单元格的开始标签。

        :param tag: 标签名称。
        :type tag: str
        :param attrs: 标签属性列表。
        :type attrs: list[tuple[str, str | None]]
        :return: None。
        :rtype: None
        """

        # 判断进入表格。
        if tag == "table":
            self.in_table = True
            self.current_rows = []

            # 结束处理。
            return

        # 判断进入表头或数据单元格。
        if tag in ("th", "td") and self.in_table:
            self.in_cell = True
            self.text_parts = []

            # 结束处理。
            return

        # 判断进入表格行。
        if tag == "tr" and self.in_table:
            self.cells = []

    # 定义结束标签处理方法。
    def handle_endtag(self, tag):

        """
        捕获单元格、行与表格的结束标签并装配数据。

        :param tag: 标签名称。
        :type tag: str
        :return: None。
        :rtype: None
        """

        # 判断退出单元格。
        if tag in ("th", "td") and self.in_cell:
            self.cells.append("".join(self.text_parts).strip())
            self.in_cell = False

            # 结束处理。
            return

        # 判断退出表格行。
        if tag == "tr" and self.in_table and self.cells:
            self.current_rows.append(self.cells)
            self.cells = []

            # 结束处理。
            return

        # 判断退出表格。
        if tag == "table" and self.in_table:
            self.tables.append(self.current_rows)
            self.in_table = False

    # 定义文本片段处理方法。
    def handle_data(self, data):

        """
        累积当前单元格内的文本片段。

        :param data: 文本片段。
        :type data: str
        :return: None。
        :rtype: None
        """

        # 判断处于单元格内。
        if self.in_cell:
            self.text_parts.append(data)


# 定义国药控股徐州在线流向平台适配器。
class GyxzPlatform(BasePlatform):

    """
    国药控股徐州在线流向平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药控股徐州在线流向平台适配器实例。
    :rtype: GyxzPlatform
    """

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化站点地址、协议客户端与登录状态。

        :param company_name: 商业公司名称。
        :type company_name: str
        :param account: 商业账号配置。
        :type account: dict
        :param printer: 日志打印器。
        :type printer: PrintHandler | None
        :return: None。
        :rtype: None
        """

        # 调用父类初始化逻辑。
        super().__init__(company_name, account, printer=printer)

        # 初始化公共日志打印器。
        self.ph = printer or PrintHandler()

        # 读取平台 HTTP 服务根地址。
        self.base_url = str(account.get("接口根地址", "https://www1.ybrdyy.com")).rstrip("/")

        # 读取查询请求超时时间。
        self.query_timeout_seconds = int(account.get("查询超时秒", 180))

        # 初始化带 Cookie 管理的协议客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化验证码识别器。
        self.captcha_solver = CaptchaSolver()

        # 初始化登录状态标识。
        self.logged_in = False

        # 初始化最近一次解析的页面原始表头。
        self.last_headers = []

    # 定义平台登录方法。
    def login(self):

        """
        完成登录页会话建立、验证码识别与登录提交。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("国药控股徐州登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 初始化连续错误答案计数。
        wrong_answers = 0

        # 循环拉取验证码识别并提交登录。
        for round_index in range(1, MAX_LOGIN_ROUNDS + 1):

            # 拉取登录页并解析表单字段。
            form_fields = self.fetch_login_form()

            # 拉取验证码图片字节。
            image_body = self.fetch_captcha_image(round_index)

            # 识别验证码文本。
            code = self.read_captcha_text(image_body)

            # 判断识别结果无效直接换图重试。
            if len(code) < 3:

                # 打印换图重试日志。
                self.ph.warning(self.ph.kv(f"验证码第 {round_index} 次不识别", "识别结果为空或长度不足", "yellow"))

                # 进入下一次拉取。
                continue

            # 提交登录请求并读取响应文本。
            response_text = self.submit_login(form_fields, code)

            # 判断登录成功（响应不再是登录表单页）。
            if not self.is_login_page(response_text):

                # 标记当前协议会话已登录。
                self.logged_in = True

                # 打印不含敏感值的登录成功日志。
                self.ph.success(self.ph.join(self.ph.kv("登录状态", "成功", "green"), self.ph.kv("验证码轮次", round_index, "cyan"), self.ph.kv("错误答案", wrong_answers, "cyan")))

                # 返回不含敏感字段的登录结果。
                return {"登录状态": "成功", "验证码轮次": round_index}

            # 累加连续错误答案计数。
            wrong_answers += 1

            # 提取响应中的告警文本作为失败原因。
            message = self.extract_alert_message(response_text)

            # 打印登录失败日志。
            self.ph.warning(self.ph.kv(f"登录第 {round_index} 次未通过", message, "yellow"))

            # 判断达到错误答案上限。
            if wrong_answers >= MAX_WRONG_ANSWERS:

                # 抛出防锁定的登录失败异常。
                raise RuntimeError(f"{self.company_name} 登录失败：连续未通过 {wrong_answers} 次（{message}），为防账号锁定已停止尝试")

            # 等待后刷新验证码。
            time.sleep(0.8)

        # 抛出验证码轮次耗尽异常。
        raise RuntimeError(f"{self.company_name} 登录失败：验证码 {MAX_LOGIN_ROUNDS} 轮内未能成功登录")

    # 定义登录页表单拉取方法。
    def fetch_login_form(self):

        """
        请求登录页并解析 WebForms 表单字段。

        :return: 登录页全部表单字段。
        :rtype: dict
        """

        # 请求登录页。
        result = self.http.get(f"{self.base_url}/", referer=self.base_url)

        # 解码登录页文本。
        page_text = result.body.decode("utf-8", "replace")

        # 解析登录页表单。
        parser = GyxzFormParser()
        parser.feed(page_text)
        parser.close()

        # 校验 WebForms 状态字段。
        parser.require_viewstate()

        # 返回登录页表单字段。
        return parser.fields

    # 定义验证码图片拉取方法。
    def fetch_captcha_image(self, round_index):

        """
        拉取验证码图片字节。

        :param round_index: 当前验证码轮次（用于刷新缓存）。
        :type round_index: int
        :return: 验证码图片字节。
        :rtype: bytes
        """

        # 拼接验证码请求地址（时间参数防缓存）。
        captcha_url = f"{self.base_url}/GetCheckCode.aspx?r={round_index}"

        # 发起验证码请求。
        result = self.http.get(captcha_url, referer=f"{self.base_url}/")

        # 返回验证码图片字节。
        return result.body

    # 定义验证码文本识别方法。
    def read_captcha_text(self, image_body):

        """
        识别验证码图片中的字符文本。

        :param image_body: 验证码图片字节。
        :type image_body: bytes
        :return: 识别文本。
        :rtype: str
        """

        # 执行识别并返回清洗后的文本。
        return str(self.captcha_solver.solve_text_image(image_body, min_length=3)).strip()

    # 定义登录请求提交方法。
    def submit_login(self, form_fields, code):

        """
        提交登录请求并返回响应文本。

        :param form_fields: 登录页原始表单字段。
        :type form_fields: dict
        :param code: 验证码识别文本。
        :type code: str
        :return: 登录响应 HTML 文本。
        :rtype: str
        """

        # 复制登录页字段作为表单体。
        payload = dict(form_fields)

        # 写入登录账号。
        payload["txtLoginName"] = self.clean_login_name()

        # 写入登录密码。
        payload["txtPassWord"] = self.clean_login_password()

        # 写入验证码文本。
        payload["txtConfirm"] = code

        # 写入登录提交按钮。
        payload["btnLogin"] = "登录"

        # 构建登录请求头。
        headers = self.http.browser_headers(f"{self.base_url}/")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = self.base_url

        # 提交登录请求（失败时服务端返回 200 页面而非错误码）。
        result = self.http.request("POST", f"{self.base_url}/", headers=headers, data=urlencode(payload).encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解码并返回响应文本。
        return result.body.decode("utf-8", "replace")

    # 定义登录页判定方法。
    def is_login_page(self, page_text):

        """
        判断响应页面是否仍为登录表单页。

        :param page_text: 响应 HTML 文本。
        :type page_text: str
        :return: 是否为登录页。
        :rtype: bool
        """

        # 按登录输入框与业务区特征联合判定。
        return 'name="txtLoginName"' in page_text and "VMIContent" not in page_text

    # 定义告警文本提取方法。
    def extract_alert_message(self, response_text):

        """
        从响应中提取告警脚本文本作为失败原因。

        :param response_text: 响应文本。
        :type response_text: str
        :return: 告警文本摘要。
        :rtype: str
        """

        # 提取全部告警文本。
        messages = re.findall(r"alert\((?:'|\")?([^'\")]*)", response_text)

        # 返回告警摘要或未知错误。
        return "、".join(dict.fromkeys(messages)) if messages else "未知错误"

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的业务页与表头契约配置。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 协议配置字典。
        :rtype: dict
        """

        # 判断数据类型已配置。
        if data_type in DATA_TYPE_CONFIG:

            # 返回协议配置。
            return DATA_TYPE_CONFIG[data_type]

        # 抛出未接入数据类型异常。
        raise ValueError(f"{self.company_name} 暂不支持数据类型：{data_type}（该平台提供购进流向、纯销流向与库存快照）")

    # 定义数据类型校验方法。
    def validate_data_type(self, data_type):

        """
        校验数据类型存在协议映射。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: None。
        :rtype: None
        """

        # 调用协议配置解析完成校验。
        self.resolve_config(data_type)

    # 定义登录状态保障方法。
    def ensure_login(self):

        """
        确保当前协议会话已登录。

        :return: None。
        :rtype: None
        """

        # 判断当前尚未登录。
        if not self.logged_in:

            # 执行平台登录。
            self.login()

    # 定义原始数据查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        查询指定数据类型的全部原始业务记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表。
        :rtype: list[dict]
        """

        # 确保当前协议会话已登录。
        self.ensure_login()

        # 解析协议配置。
        config = self.resolve_config(data_type)

        # 解析当前查询的日期范围。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(data_type, start_date, end_date)

        # 打印数据类型查询分隔线。
        self.ph.section(f"{data_type}查询", self.ph.join(self.ph.kv("开始日期", resolved_start_date if config["需要日期"] else "当前快照", "cyan"), self.ph.kv("结束日期", resolved_end_date if config["需要日期"] else "当前快照", "cyan")))

        # 计算查询分片列表。
        spans = self.build_query_spans(data_type, resolved_start_date, resolved_end_date)

        # 初始化全部分片记录集合。
        rows = []

        # 遍历查询分片执行逐片查询。
        for span_index, (span_start, span_end) in enumerate(spans, start=1):

            # 判断当前为非首片时执行间隔等待。
            if span_index > 1:

                # 等待分片间隔。
                time.sleep(QUERY_DELAY_SECONDS)

            # 执行单片区间查询并追加记录。
            span_rows = self.query_single_span(config, span_start, span_end)

            # 合并当前分片记录。
            rows.extend(span_rows)

            # 打印当前分片完成摘要。
            self.ph.info(self.ph.join(self.ph.kv("分片", f"{span_index}/{len(spans)}", "cyan"), self.ph.kv("区间", f"{span_start} ~ {span_end}", "yellow"), self.ph.kv("本片记录", f"{len(span_rows)} 条", "cyan"), self.ph.kv("累计记录", f"{len(rows)} 条", "green")))

        # 校验流向记录的业务日期处于请求范围。
        self.validate_result_date_range(data_type, rows, resolved_start_date, resolved_end_date)

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("查询页面", config["页面"], "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(self.last_headers), "cyan")))

        # 返回原始记录列表。
        return rows

    # 定义查询分片构建方法。
    def build_query_spans(self, data_type, start_date, end_date):

        """
        按服务端跨度上限把日期范围切成多个查询分片。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 已解析的开始日期。
        :type start_date: str
        :param end_date: 已解析的结束日期。
        :type end_date: str
        :return: 分片区间列表。
        :rtype: list[tuple[str, str]]
        """

        # 判断当前类型无日期需求（库存快照单分片）。
        if not self.resolve_config(data_type)["需要日期"]:

            # 返回单分片占位区间。
            return [("", "")]

        # 解析开始日期对象。
        start_value = datetime.strptime(start_date, "%Y-%m-%d")

        # 解析结束日期对象。
        end_value = datetime.strptime(end_date, "%Y-%m-%d")

        # 初始化分片集合。
        spans = []

        # 初始化游标日期。
        cursor = start_value

        # 循环切分日期范围。
        while cursor <= end_value:

            # 计算当前分片结束日期（不超过整体结束日期）。
            span_end = min(cursor + timedelta(days=MAX_QUERY_SPAN_DAYS - 1), end_value)

            # 追加当前分片区间。
            spans.append((cursor.strftime("%Y-%m-%d"), span_end.strftime("%Y-%m-%d")))

            # 推进游标到下一分片。
            cursor = span_end + timedelta(days=1)

        # 返回分片集合。
        return spans

    # 定义单片区间查询方法。
    def query_single_span(self, config, start_date, end_date):

        """
        执行单个日期分片的查询并解析记录。

        :param config: 当前类型的协议配置。
        :type config: dict
        :param start_date: 分片开始日期。
        :type start_date: str
        :param end_date: 分片结束日期。
        :type end_date: str
        :return: 当前分片的原始记录列表。
        :rtype: list[dict]
        """

        # 构建业务页地址。
        page_url = f"{self.base_url}{config['页面']}"

        # 请求业务页面获取新鲜表单状态。
        page_text = self.fetch_page_text(page_url)

        # 判断业务响应为登录页（会话已失效）。
        if self.is_login_page(page_text):

            # 抛出会话失效异常。
            raise RuntimeError(f"{self.company_name} 会话已失效，业务页返回登录页，请重新登录")

        # 构建查询表单体。
        payload = self.build_query_payload(page_text, config, start_date, end_date)

        # 提交查询请求并解码响应文本。
        query_text = self.request_query(page_url, payload)

        # 判断服务端返回跨度超限告警。
        if SPAN_LIMIT_MARKER in query_text:

            # 抛出跨度超限异常。
            raise RuntimeError(f"{self.company_name} 查询区间 {start_date} ~ {end_date} 超出平台允许的时间段长度")

        # 判断业务响应为登录页（会话已失效）。
        if self.is_login_page(query_text):

            # 抛出会话失效异常。
            raise RuntimeError(f"{self.company_name} 会话已失效，查询响应为登录页，请重新登录")

        # 解析业务数据表格。
        table_headers, table_rows = self.parse_response_table(query_text, config)

        # 判断表头缺失。
        if not table_headers:

            # 抛出查询响应异常。
            raise RuntimeError(f"{self.company_name} 查询响应未包含数据表格（区间 {start_date} ~ {end_date}）")

        # 保存页面原始表头供空结果时保持字段契约。
        self.last_headers = table_headers

        # 按表头装配全部原始记录字典。
        rows = [self.build_row_data(table_headers, cells) for cells in table_rows]

        # 返回当前分片记录。
        return rows

    # 定义页面文本拉取方法。
    def fetch_page_text(self, page_url):

        """
        请求业务页面并返回解码文本。

        :param page_url: 业务页地址。
        :type page_url: str
        :return: 页面 HTML 文本。
        :rtype: str
        """

        # 请求业务页面。
        result = self.http.get(page_url, referer=f"{self.base_url}/WMDefault.aspx")

        # 解码并返回页面文本。
        return result.body.decode("utf-8", "replace")

    # 定义查询负载构建方法。
    def build_query_payload(self, page_text, config, start_date, end_date):

        """
        构建查询表单体。

        :param page_text: 业务页 HTML 文本。
        :type page_text: str
        :param config: 当前类型的协议配置。
        :type config: dict
        :param start_date: 分片开始日期。
        :type start_date: str
        :param end_date: 分片结束日期。
        :type end_date: str
        :return: URL 编码前的表单字段字典。
        :rtype: dict
        """

        # 解析业务页表单。
        parser = GyxzFormParser()
        parser.feed(page_text)
        parser.close()

        # 校验 WebForms 状态字段。
        parser.require_viewstate()

        # 复制页面全部表单字段。
        payload = dict(parser.fields)

        # 判断当前类型需要日期。
        if config["需要日期"]:

            # 遍历字段名写入日期值。
            for key in list(payload.keys()):

                # 判断当前字段为开始日期输入框。
                if key.endswith("StartDate"):

                    # 写入分片开始日期。
                    payload[key] = start_date

                # 继续判断当前字段为结束日期输入框。
                if key.endswith("ExpiryDate"):

                    # 写入分片结束日期。
                    payload[key] = end_date

        # 写入查询图片按钮横坐标。
        payload["ctl00$VMIContent$ImgBtnDemand.x"] = "10"

        # 写入查询图片按钮纵坐标。
        payload["ctl00$VMIContent$ImgBtnDemand.y"] = "10"

        # 返回查询表单字段。
        return payload

    # 定义查询请求提交方法。
    def request_query(self, page_url, payload):

        """
        提交查询表单并返回响应文本。

        :param page_url: 业务页地址。
        :type page_url: str
        :param payload: 查询表单字段。
        :type payload: dict
        :return: 响应 HTML 文本。
        :rtype: str
        """

        # 构建查询请求头（Referer 指向业务页自身）。
        headers = self.http.browser_headers(page_url)
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = self.base_url

        # 提交查询请求。
        result = self.http.request("POST", page_url, headers=headers, data=urlencode(payload).encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解码并返回响应文本。
        return result.body.decode("utf-8", "replace")

    # 定义响应表格解析方法。
    def parse_response_table(self, page_text, config):

        """
        解析响应页面中业务数据表格的表头与数据行。

        数据表按当前类型的表头契约定位：首列表头与签名列表头同时命中才算业务表，
        避免把菜单表格、样式表格误认为数据表。

        :param page_text: 响应 HTML 文本。
        :type page_text: str
        :param config: 当前类型的协议配置。
        :type config: dict
        :return: 表头列表和数据行集合。
        :rtype: tuple[list[str], list[list[str]]]
        """

        # 构建表格解析器。
        parser = GyxzTableParser()

        # 解析页面。
        parser.feed(page_text)

        # 关闭解析器。
        parser.close()

        # 遍历全部表格筛选业务数据表。
        best_headers, best_rows = None, []
        for rows in parser.tables:

            # 判断当前表格存在表头行。
            if not rows or not rows[0]:

                # 继续检查下一张表格。
                continue

            # 读取当前表格表头行。
            header_row = [cell.strip() for cell in rows[0]]

            # 判断首列与签名列同时命中当前类型的表头契约。
            if header_row[0] == config["表头首列"] and config["表头签名列"] in header_row:

                # 选取行数更多的候选表格。
                if len(rows) > len(best_rows):
                    best_headers, best_rows = header_row, rows[1:]

        # 判断业务表缺失但页面包含无数据标志。
        if best_headers is None and ("没有数据" in page_text or "查无数据" in page_text):

            # 返回空契约结果。
            return [], []

        # 返回数据表的表头与数据行。
        return best_headers or [], best_rows

    # 定义结果行构建方法。
    def build_row_data(self, headers, cells):

        """
        把原始表头与单元格序列装配为记录字典。

        空标题列按列序生成内部键，标题文本原样保留供 Excel 输出。

        :param headers: 原始表头列表。
        :type headers: list[str]
        :param cells: 当前行的单元格文本列表。
        :type cells: list[str]
        :return: 结果行字典。
        :rtype: dict
        """

        # 初始化结果行字典。
        row_data = {}

        # 遍历表头字段。
        for column_index, header_name in enumerate(headers):

            # 读取单元格值。
            cell_value = cells[column_index] if column_index < len(cells) else ""

            # 判断当前表头标题非空。
            if header_name:

                # 按原始标题写入字段值。
                row_data[header_name] = cell_value

                # 结束当前列处理。
                continue

            # 空标题列使用列序内部键。
            row_data[f"列{column_index + 1}"] = cell_value

        # 返回结果行字典。
        return row_data

    # 定义字段定义装配方法。
    def build_field_headers(self, headers, rows):

        """
        按原始标题装配 Excel 字段定义并合并后页新出现的字段。

        :param headers: 页面原始表头列表。
        :type headers: list[str]
        :param rows: 原始记录列表。
        :type rows: list[dict]
        :return: 字段定义列表。
        :rtype: list[dict]
        """

        # 初始化标题与内部键的有序映射。
        merged_keys = []

        # 遍历原始表头生成键序列。
        for column_index, header_name in enumerate(headers):

            # 判断当前标题非空。
            if header_name:

                # 使用原始标题作为内部键。
                merged_keys.append(header_name)

                # 结束当前列处理。
                continue

            # 空标题列使用列序内部键。
            merged_keys.append(f"列{column_index + 1}")

        # 遍历记录补充新出现的字段。
        for row in rows:

            # 遍历记录字段名。
            for key in row.keys():

                # 判断字段尚未登记。
                if key not in merged_keys:

                    # 追加新字段内部键。
                    merged_keys.append(key)

        # 装配字段定义列表（空标题保持原始空文本）。
        field_headers = [{"key": key, "title": "" if key.startswith("列") and key[1:].isdigit() else key} for key in merged_keys]

        # 返回字段定义列表。
        return field_headers

    # 定义查询并生成 Excel 方法。
    def query_flow_to_excel(self, data_type, start_date=None, end_date=None, output_dir=None):

        """
        查询指定数据类型并生成原始字段 Excel。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :param output_dir: Excel 输出目录。
        :type output_dir: str | None
        :return: Excel 文件路径。
        :rtype: str
        """

        # 查询原始记录。
        rows = self.query_flow(data_type, start_date, end_date)

        # 解析当前查询的日期范围。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(data_type, start_date, end_date)

        # 解析默认 Excel 输出目录。
        target_directory = output_dir or os.getcwd()

        # 创建 Excel 输出目录。
        os.makedirs(target_directory, exist_ok=True)

        # 构建公共标准 Excel 文件名。
        file_name = self.build_output_file_name(data_type, resolved_start_date, resolved_end_date)

        # 拼接 Excel 完整输出路径。
        output_path = os.path.join(target_directory, file_name)

        # 装配字段定义列表。
        field_headers = self.build_field_headers(self.last_headers, rows)

        # 写入原始字段 Excel。
        write_formal_raw_excel(output_path, field_headers, rows, sheet_name=data_type)

        # 应用项目统一 Excel 视觉样式。
        apply_standard_excel_style(output_path)

        # 打印 Excel 落地结果摘要。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(field_headers), "cyan")))

        # 返回 Excel 输出路径。
        return output_path

    # 定义查询日期解析方法。
    def resolve_query_dates(self, data_type, start_date, end_date):

        """
        解析流向或库存查询使用的日期范围。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 解析后的开始日期和结束日期。
        :rtype: tuple[str, str]
        """

        # 读取当天日期文本。
        today_text = datetime.now().strftime("%Y-%m-%d")

        # 判断当前类型为库存快照。
        if not self.resolve_config(data_type)["需要日期"]:

            # 返回库存文件命名使用的当天日期。
            return today_text, today_text

        # 解析流向查询开始日期。
        resolved_start_date = str(start_date or today_text)

        # 解析流向查询结束日期。
        resolved_end_date = str(end_date or resolved_start_date)

        # 校验流向日期范围顺序。
        self.validate_query_range(resolved_start_date, resolved_end_date)

        # 返回流向查询日期范围。
        return resolved_start_date, resolved_end_date

    # 定义结果日期范围校验方法。
    def validate_result_date_range(self, data_type, rows, start_date, end_date):

        """
        校验流向记录日期未超出提交的查询范围。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param rows: 原始记录列表。
        :type rows: list[dict]
        :param start_date: 查询开始日期。
        :type start_date: str
        :param end_date: 查询结束日期。
        :type end_date: str
        :return: None。
        :rtype: None
        """

        # 读取当前类型的业务日期列。
        date_column = self.resolve_config(data_type)["日期列"]

        # 判断当前类型无日期列（库存快照）。
        if not date_column:

            # 结束库存日期范围校验。
            return

        # 解析请求开始日期对象。
        start_value = datetime.strptime(str(start_date), "%Y-%m-%d").date()

        # 解析请求结束日期对象。
        end_value = datetime.strptime(str(end_date), "%Y-%m-%d").date()

        # 初始化结果日期集合。
        record_dates = []

        # 遍历返回的原始记录。
        for row in rows:

            # 解析当前记录的业务日期对象。
            record_date = self.parse_record_date(row.get(date_column, ""))

            # 判断日期解析成功。
            if record_date is not None:

                # 登记当前记录日期。
                record_dates.append(record_date)

        # 判断无有效日期记录。
        if not record_dates:

            # 结束无日期校验。
            return

        # 读取最小业务日期。
        min_date = min(record_dates)

        # 读取最大业务日期。
        max_date = max(record_dates)

        # 判断业务日期越界。
        if min_date < start_value or max_date > end_value:

            # 抛出业务日期越界异常。
            raise RuntimeError(f"{self.company_name} {data_type} 业务日期越界：{min_date} 至 {max_date}（请求范围 {start_date} ~ {end_date}）")

        # 打印业务日期范围日志。
        self.ph.info(self.ph.kv("业务日期", f"{min_date} 至 {max_date}", "cyan"))

    # 定义记录日期解析方法。
    def parse_record_date(self, date_text):

        """
        解析记录日期文本（兼容平台返回的斜杠与横杠两种格式）。

        :param date_text: 记录日期文本。
        :type date_text: object
        :return: 解析后的日期对象，无法解析时返回 None。
        :rtype: datetime.date | None
        """

        # 清理日期文本。
        clean_text = str(date_text or "").strip()[:10]

        # 判断日期文本为空。
        if not clean_text:

            # 返回解析失败。
            return None

        # 统一分隔符为横杠。
        normalized = clean_text.replace("/", "-")

        # 按分隔符切分年月日。
        parts = normalized.split("-")

        # 判断切分结果不足三段。
        if len(parts) != 3:

            # 返回解析失败。
            return None

        # 按整数解析年月日（平台斜杠格式日期无前导零）。
        try:

            # 返回解析后的日期对象。
            return datetime(int(parts[0]), int(parts[1]), int(parts[2])).date()

        # 捕获非法日期成分。
        except ValueError:

            # 返回解析失败。
            return None

    # 定义 Cookie 保存方法。
    def save_cookie(self, output_dir):

        """
        保存当前登录 Cookie。

        :param output_dir: Cookie 输出目录。
        :type output_dir: str
        :return: Cookie 文件路径。
        :rtype: str
        """

        # 创建 Cookie 输出目录。
        os.makedirs(output_dir, exist_ok=True)

        # 构建 Cookie 文件名。
        file_name = f"{self.company_name}_{self.account.get('平台', 'gyxz')}_cookie.json"

        # 构建 Cookie 文件路径。
        cookie_path = os.path.join(output_dir, file_name)

        # 保存 Cookie 文件。
        self.http.save_cookie_file(cookie_path)

        # 返回 Cookie 文件路径。
        return cookie_path
