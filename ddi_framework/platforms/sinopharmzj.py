# -*- coding: utf-8 -*-
"""
国药控股镇江销售流向查询系统协议适配器。

本模块负责国药控股镇江有限公司流向查询平台（flow.sinopharm-yz.com:8083）的
WebForms 整页回发登录、购进流向/纯销流向/库存快照协议查询与原始字段 Excel 落地。

平台特征：ASP.NET WebForms + DevExpress ASPxGridView（Glass 主题）。登录页以
__VIEWSTATE/__EVENTVALIDATION 状态和图片按钮回发完成认证，登录后站点仅凭
ASP.NET_SessionId 会话 Cookie 维持登录态；查询页以 btnQuery 表单回发按日期刷新
GridView，每页条数由 txtPagesize 控制且实测服务端接受 10000 的大页参数；数据
网格为「产品信息头 + 流向明细」拼接块结构，产品维度（商品代码、商品名称、规格、
生产厂家、销售合计）取自块头行并展开到该块每条明细行；购进与纯销明细为 15 列
宽表（含单据外码、单据类型、发票日期、历史库存、无税单价），库存明细为 11 列
且包含批号与库存日期均为空的无批次商品维度行，全部行均保留；分页翻页通过
__EVENTTARGET=gv 与 PAGERONCLICK|PN<页序> 的服务端回发通道逐页回传汇聚；
本站点大范围日期查询实测正常返回，流向类型仍统一按自然月分段查询以规避
大结果集服务端中断风险。
"""

# 导入日历模块用于自然月天数计算。
import calendar

# 导入操作系统路径模块。
import os

# 导入 HTML 解析器基类。
from html.parser import HTMLParser

# 导入正则表达式模块。
import re

# 导入 URL 编码函数。
from urllib.parse import urlencode

# 导入平台适配器基类。
from ddi_framework import BasePlatform

# 导入 Excel 统一样式函数。
from ddi_framework import apply_standard_excel_style

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入日志打印器。
from ddi_framework import PrintHandler

# 导入正式原始 Excel 写入函数。
from ddi_framework.raw_fields import write_formal_raw_excel


# 定义登录页地址。
LOGIN_PAGE_PATH = "/login.aspx"

# 定义登录后主框架页地址。
MAIN_FRAME_PATH = "/default.aspx"

# 定义数据类型与业务页路径及表头契约映射。
DATA_TYPE_CONFIG = {

    "购进流向": {"业务页": "/right2.aspx", "需要日期": True, "明细列数": 15, "明细起始列": 2, "明细字段": ["制单日期", "单据外码", "单据类型", "采购员", "供应商代码", "供应商名称", "数量", "批号信息", "含税单价", "含税金额", "发票日期", "历史库存", "无税单价"], "日期字段": "制单日期"},

    "纯销流向": {"业务页": "/right.aspx", "需要日期": True, "明细列数": 15, "明细起始列": 2, "明细字段": ["制单日期", "单据外码", "单据类型", "销售代表", "客户代码", "客户名称", "销售数量", "批号信息", "含税单价", "含税金额", "发票日期", "历史库存", "无税单价"], "日期字段": "制单日期"},

    "库存": {"业务页": "/Lot_list.aspx", "需要日期": False, "明细列数": 11, "明细起始列": 1, "明细字段": ["商品代码", "商品名称", "规格", "包装数量", "包装单位", "生产厂家", "批号", "库存数量", "有效期", "库存日期"], "日期字段": ""},

}

# 定义登录页特征输入框名称（业务页不含该输入框，用于会话失效识别）。
LOGIN_PAGE_MARKER_INPUT = "txtUser"

# 定义产品信息头的文本标记。
PRODUCT_HEAD_MARKER = "商品信息:"

# 定义产品信息头的字段分隔符。
PRODUCT_FIELD_SEPARATOR = "￡ˉ"

# 定义产品信息头中销售合计括号注的提取模式。
PRODUCT_TOTAL_PATTERN = re.compile(r"\((?:销售|采购)合计：([+-]?\d+)\)")

# 定义分页器摘要的解析模式（Page 当前页 of 总页数 (总行数 items)）。
PAGER_SUMMARY_PATTERN = re.compile(r"Page (\d+) of (\d+) \((\d+) items\)")

# 定义登录页状态字段的特征值（__VIEWSTATEGENERATOR，用于登录页识别）。
LOGIN_PAGE_VIEWSTATE_GENERATOR = "C2EE9ABB"

# 定义登录页公司下拉的固定提交值（站点唯一选项「国药控股镇江有限公司」）。
COMPANY_OPTION_VALUE = "1"

# 定义查询与翻页使用的每页条数（实测服务端接受 10000 的大页参数，配置取同体系生产验证值并留足余量）。
QUERY_PAGE_SIZE = "1000"

# 定义查询按钮的提交文本。
QUERY_BUTTON_TEXT = "查询"

# 定义主数据表格容器标识（解析起点边界）。
GRID_MAIN_TABLE_ID = 'id="gv_DXMainTable"'

# 定义主数据表格样式副本标识（解析终点边界）。
GRID_STYLE_TABLE_ID = "gv_DXStyleTable"

# 定义翻页回发的目标控件名。
GRID_EVENT_TARGET = "gv"


# 定义镇江平台数据网格解析器。
class ZjGridParser(HTMLParser):

    """
    解析 DevExpress 主数据表格段的全部行与单元格文本。

    :return: 镇江平台数据网格解析器实例。
    :rtype: ZjGridParser
    """

    # 定义解析器初始化方法。
    def __init__(self):

        """
        初始化行集合与单元格缓冲。

        :return: None。
        :rtype: None
        """

        # 调用父类初始化逻辑。
        super().__init__()

        # 初始化全部数据行集合（元素为单元格文本列表）。
        self.rows = []

        # 初始化当前行单元格集合。
        self.cells = []

        # 初始化当前单元格文本缓冲。
        self.text_parts = []

        # 初始化当前是否处于单元格内。
        self.in_cell = False

    # 定义开始标签处理方法。
    def handle_starttag(self, tag, attrs):

        """
        捕获行与单元格的开始标签。

        :param tag: 标签名。
        :type tag: str
        :param attrs: 标签属性列表。
        :type attrs: list[tuple[str, str | None]]
        :return: None。
        :rtype: None
        """

        # 判断进入表格行。
        if tag == "tr":
            self.cells = []

            # 结束处理。
            return

        # 判断进入单元格。
        if tag in ("td", "th"):
            self.in_cell = True
            self.text_parts = []

    # 定义结束标签处理方法。
    def handle_endtag(self, tag):

        """
        捕获单元格与行的结束标签并装配数据。

        :param tag: 标签名。
        :type tag: str
        :return: None。
        :rtype: None
        """

        # 判断退出单元格。
        if tag in ("td", "th") and self.in_cell:
            self.cells.append("".join(self.text_parts).replace("\xa0", " ").strip())
            self.in_cell = False

            # 结束处理。
            return

        # 判断退出表格行。
        if tag == "tr" and self.cells:
            self.rows.append(self.cells)
            self.cells = []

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


# 定义国药控股镇江销售流向查询系统平台适配器。
class SinopharmzjPlatform(BasePlatform):

    """
    国药控股镇江销售流向查询系统协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药控股镇江销售流向查询系统适配器实例。
    :rtype: SinopharmzjPlatform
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
        self.base_url = str(account.get("接口根地址", "")).rstrip("/")

        # 读取查询请求超时时间。
        self.query_timeout_seconds = int(account.get("查询超时秒", 180))

        # 初始化带 Cookie 管理的协议客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化登录状态标识。
        self.logged_in = False

    # 定义平台登录方法。
    def login(self):

        """
        完成登录页状态获取、图片按钮回发认证与会话确认。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("国药控股镇江销售流向查询系统登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 拉取登录页并收集本次加载的全部隐藏字段。
        login_form = self.fetch_page_form(f"{self.base_url}{LOGIN_PAGE_PATH}")

        # 判断登录页状态字段缺失。
        if "__VIEWSTATE" not in login_form or "__EVENTVALIDATION" not in login_form:

            # 抛出登录页状态缺失异常。
            raise RuntimeError(f"{self.company_name} 登录页未返回 __VIEWSTATE/__EVENTVALIDATION 状态字段")

        # 组装图片按钮回发的登录表单。
        login_form["txtUser"] = self.clean_login_name()
        login_form["txtPass"] = self.clean_login_password()
        login_form["DrpCompany1$drp"] = COMPANY_OPTION_VALUE
        login_form["Ibtn_ok.x"] = "10"
        login_form["Ibtn_ok.y"] = "10"

        # 提交登录回发（禁止自动重定向以便按状态码判定登录结果）。
        result = self.post_form_fields(f"{self.base_url}{LOGIN_PAGE_PATH}", login_form, referer=f"{self.base_url}{LOGIN_PAGE_PATH}")

        # 判断登录回发未被服务端重定向（登录失败直接返回告警页）。
        if result.status_code not in (301, 302, 303):

            # 抛出登录失败异常。
            raise RuntimeError(f"{self.company_name} 登录失败：{self.extract_alert_message(result.body.decode('utf-8', 'replace')) or '账号或密码不正确'}")

        # 请求主框架页确认登录态已经建立。
        main_result = self.http.get(f"{self.base_url}{MAIN_FRAME_PATH}", referer=f"{self.base_url}{LOGIN_PAGE_PATH}")

        # 判断主框架页仍跳回退出页。
        if "exit.aspx" in main_result.body.decode("utf-8", "replace"):

            # 抛出登录失败异常。
            raise RuntimeError(f"{self.company_name} 登录失败：会话未建立，主框架页被跳回退出页")

        # 标记当前协议会话已登录。
        self.logged_in = True

        # 打印不含敏感值的登录成功日志。
        self.ph.success(self.ph.kv("登录状态", "成功", "green"))

        # 返回不含敏感字段的登录结果。
        return {"登录状态": "成功"}

    # 定义告警文本提取方法。
    def extract_alert_message(self, response_text):

        """
        从登录响应中提取告警脚本文本作为失败原因。

        :param response_text: 登录响应文本。
        :type response_text: str
        :return: 告警文本摘要。
        :rtype: str
        """

        # 提取全部告警文本。
        messages = re.findall(r"alert\('([^']*)'\)", response_text)

        # 返回告警摘要。
        return "、".join(dict.fromkeys(messages))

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

        # 确保当前 HTTP 会话已经登录。
        self.ensure_login()

        # 解析协议配置。
        config = self.resolve_config(data_type)

        # 解析当前查询的日期范围。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(data_type, start_date, end_date)

        # 打印数据类型查询分隔线。
        self.print_query_section(data_type, resolved_start_date if config["需要日期"] else "当前快照", resolved_end_date if config["需要日期"] else "当前快照")

        # 初始化原始记录列表。
        rows = []

        # 判断当前类型为库存快照。
        if not config["需要日期"]:

            # 读取库存当前快照的单页记录。
            rows = self.collect_business_page(data_type, None, None)

        # 处理流向类型的按月分段查询。
        else:

            # 按自然月拆分查询范围。
            month_ranges = self.split_query_months(resolved_start_date, resolved_end_date)

            # 遍历自然月分段逐月查询汇聚。
            for month_start, month_end in month_ranges:

                # 读取当前月分段的数据页记录。
                month_rows = self.collect_business_page(data_type, month_start, month_end)

                # 汇总当前月记录。
                rows.extend(month_rows)

                # 打印当前月分段摘要。
                self.ph.info(self.ph.join(self.ph.kv("月分段", f"{month_start}~{month_end}", "cyan"), self.ph.kv("本月记录", f"{len(month_rows)} 条", "cyan")))

        # 校验流向记录的业务日期处于请求范围。
        self.validate_result_date_range(data_type, rows, resolved_start_date, resolved_end_date)

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("业务页", config["业务页"], "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(self.build_field_headers(data_type)), "cyan")))

        # 返回原始记录列表。
        return rows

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

        # 按拼接块展开后的页面原始字段契约装配表头定义。
        field_headers = [{"key": title, "title": title} for title in self.build_field_headers(data_type)]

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

        # 导入日期时间模块。
        from datetime import datetime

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

    # 定义查询范围自然月拆分方法。
    def split_query_months(self, start_date, end_date):

        """
        把查询范围按自然月拆分为逐月分段列表。

        本站点大范围查询实测可正常返回，流向类型仍统一按自然月分段提交，
        以规避大结果集服务端中断风险并保持与同体系站点一致的查询口径。

        :param start_date: 查询开始日期。
        :type start_date: str
        :param end_date: 查询结束日期。
        :type end_date: str
        :return: 自然月分段列表（元素为每月开始日期与结束日期）。
        :rtype: list[tuple[str, str]]
        """

        # 导入日期时间模块。
        from datetime import datetime

        # 解析请求开始日期对象。
        start_value = datetime.strptime(start_date, "%Y-%m-%d").date()

        # 解析请求结束日期对象。
        end_value = datetime.strptime(end_date, "%Y-%m-%d").date()

        # 初始化自然月分段列表。
        month_ranges = []

        # 以游标月份推进拆分自然月。
        cursor = start_value
        while cursor <= end_value:

            # 计算当前游标月份的天数。
            month_days = calendar.monthrange(cursor.year, cursor.month)[1]

            # 计算当前月最后一天。
            month_end = cursor.replace(day=month_days)

            # 计算当前月分段实际结束日（不超过请求结束日）。
            segment_end = min(month_end, end_value)

            # 登记当前月分段。
            month_ranges.append((cursor.strftime("%Y-%m-%d"), segment_end.strftime("%Y-%m-%d")))

            # 推进游标到下个月第一天。
            if month_end.month == 12:
                cursor = month_end.replace(year=month_end.year + 1, month=1, day=1)
            else:
                cursor = month_end.replace(month=month_end.month + 1, day=1)

        # 返回自然月分段列表。
        return month_ranges

    # 定义单业务页数据汇聚方法。
    def collect_business_page(self, data_type, month_start, month_end):

        """
        查询单个业务页并汇聚全部分页数据行。

        首次以 btnQuery 表单回发提交查询条件；响应分页器显示多页时，通过
        __EVENTTARGET=gv 与 PAGERONCLICK|PN<页序> 的服务端回发逐页回传汇聚，
        并以分页器总行数校验拼接块行完整性。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param month_start: 查询开始日期（库存快照传 None）。
        :type month_start: str | None
        :param month_end: 查询结束日期（库存快照传 None）。
        :type month_end: str | None
        :return: 拼接块展开后的原始记录列表。
        :rtype: list[dict]
        """

        # 读取当前类型的协议配置。
        config = self.resolve_config(data_type)

        # 解析当前类型的业务页地址。
        page_url = f"{self.base_url}{config['业务页']}"

        # 初始化汇聚的拼接块条目列表。
        collected_items = []

        # 初始化汇总行数（拼接块头行与明细行合计）。
        total_items = None

        # 拉取业务页并收集本次加载的全部隐藏字段。
        form = self.fetch_page_form(page_url)

        # 判断业务页响应为登录页（会话已失效）。
        if LOGIN_PAGE_MARKER_INPUT in form and form.get("__VIEWSTATEGENERATOR") == LOGIN_PAGE_VIEWSTATE_GENERATOR:

            # 抛出会话失效异常。
            raise RuntimeError(f"{self.company_name} 会话已失效，业务页响应为登录页，请重新登录")

        # 填充查询条件的公共字段。
        form["txtPagesize"] = QUERY_PAGE_SIZE
        form["txtPro"] = ""

        # 按流向类型补充日期区间字段。
        if month_start:

            # 填充日期区间字段（ASPxDateEdit 文本提交格式 yyyy/M/d）。
            form["staDate"] = self.format_submit_date(month_start)
            form["endDate"] = self.format_submit_date(month_end)

        # 按库存类型补充批号条件字段。
        if "txtLotno" in form:
            form["txtLotno"] = ""

        # 填充查询按钮提交文本。
        form["btnQuery"] = QUERY_BUTTON_TEXT

        # 提交查询回发并读取响应文本。
        response_text = self.post_form_fields(page_url, form, referer=page_url).body.decode("utf-8", "replace")

        # 判断查询响应为登录页（会话已失效）。
        if LOGIN_PAGE_MARKER_INPUT in response_text and LOGIN_PAGE_VIEWSTATE_GENERATOR in response_text:

            # 抛出会话失效异常。
            raise RuntimeError(f"{self.company_name} 会话已失效，查询响应为登录页，请重新登录")

        # 解析当前页拼接块条目与分页状态。
        page_items, page_index, page_count, page_total = self.parse_grid_response(data_type, response_text)

        # 汇总当前页条目。
        collected_items.extend(page_items)

        # 登记分页器总行数。
        total_items = page_total

        # 打印当前页回传摘要。
        self.ph.info(self.ph.kv(f"第 {page_index} 页", f"拼接块行 {len(page_items)} 条", "cyan"))

        # 按分页器页数逐页回发翻页汇聚。
        for target_page in range(page_index + 1, page_count + 1):

            # 取最新响应文本里的表单状态并追加翻页回发字段。
            flip_form = self.extract_hidden_fields(response_text)
            flip_form["__EVENTTARGET"] = GRID_EVENT_TARGET
            flip_form["__EVENTARGUMENT"] = f"PAGERONCLICK|PN{target_page - 1}"

            # 提交翻页回发并读取响应文本。
            response_text = self.post_form_fields(page_url, flip_form, referer=page_url).body.decode("utf-8", "replace")

            # 解析翻页后的拼接块条目与分页状态。
            page_items, page_index, page_count, page_total = self.parse_grid_response(data_type, response_text)

            # 汇总当前页条目。
            collected_items.extend(page_items)

            # 打印当前页回传摘要。
            self.ph.info(self.ph.kv(f"第 {page_index} 页", f"拼接块行 {len(page_items)} 条", "cyan"))

        # 校验明细行数与去重后块头行数之和与分页器汇总一致。
        # 说明：服务端分页按明细数据行计数，块头行在跨页块边界会重复渲染，
        # 因此汇总行数 = 去重后的块头数 + 全部明细行数。
        if total_items is not None:

            # 统计实收明细行数。
            detail_count = sum(1 for kind, _ in collected_items if kind == "DET")

            # 统计去重后的块头商品代码集合。
            head_codes = {self.extract_head_code(text) for kind, text in collected_items if kind == "HEAD"}

            # 判断汇总行数与实收结构不一致。
            if detail_count + len(head_codes) != total_items:

                # 抛出拼接块行完整性异常。
                raise RuntimeError(f"{self.company_name} {data_type} 拼接块行数不完整：分页器汇总 {total_items} 行（块头 {len(head_codes)} + 明细 {detail_count} 实收）")

        # 将拼接块条目展开为原始记录。
        rows = self.expand_grid_items(config, collected_items)

        # 返回展开后的原始记录列表。
        return rows

    # 定义拼接块条目展开方法。
    def expand_grid_items(self, config, items):

        """
        把拼接块条目序列展开为带产品维度的原始记录列表。

        展开规则：产品信息头行提供商品维度并写入其后每条明细行，块头状态跨页
        延续；服务端分页会在块边界重复渲染块头行，因此商品代码与当前块头一致
        的头行按重复渲染忽略，其余头行切换当前块。

        :param config: 当前类型的协议配置。
        :type config: dict
        :param items: 拼接块条目序列（元素为 ("HEAD", 文本) 或 ("DET", 单元格列表)）。
        :type items: list[tuple[str, object]]
        :return: 展开后的原始记录列表。
        :rtype: list[dict]
        """

        # 初始化当前块头的产品维度字典。
        current_head = {}

        # 初始化当前块头的商品代码。
        current_head_code = None

        # 初始化展开后的原始记录列表。
        rows = []

        # 遍历拼接块条目逐条展开。
        for kind, payload in items:

            # 处理产品信息头行。
            if kind == "HEAD":

                # 解析当前块头文本的商品代码。
                head_code = self.extract_head_code(payload)

                # 判断头行商品代码与当前块头一致（跨页重复渲染）。
                if head_code == current_head_code:

                    # 忽略重复块头。
                    continue

                # 解析新块头的产品维度。
                current_head = self.parse_product_head(payload)

                # 登记当前块头商品代码。
                current_head_code = head_code

                # 结束当前条目处理。
                continue

            # 初始化当前明细记录为块头产品维度副本。
            row = dict(current_head)

            # 按位置对齐写入明细业务字段。
            row.update(payload)

            # 登记当前原始记录。
            rows.append(row)

        # 返回展开后的原始记录列表。
        return rows

    # 定义块头商品代码提取方法。
    def extract_head_code(self, head_text):

        """
        从产品信息头文本中提取商品代码。

        :param head_text: 产品信息头行全文。
        :type head_text: str
        :return: 商品代码。
        :rtype: str
        """

        # 取分隔符前的第一段并去除标记前缀。
        return head_text.split(PRODUCT_FIELD_SEPARATOR, 1)[0].replace(PRODUCT_HEAD_MARKER, "").strip()

    # 定义产品信息头解析方法。
    def parse_product_head(self, head_text):

        """
        解析产品信息头文本为产品维度字典。

        头行文本形态：商品信息: <商品代码>￡ˉ<商品名称>￡ˉ<规格>￡ˉ<生产厂家>  (销售合计：<数量>)

        :param head_text: 产品信息头行全文。
        :type head_text: str
        :return: 产品维度字典（商品代码、商品名称、规格、生产厂家、销售合计）。
        :rtype: dict
        """

        # 去除头行标记前缀。
        body = head_text.split(PRODUCT_HEAD_MARKER, 1)[1].strip()

        # 按字段分隔符拆分头行四段。
        parts = body.split(PRODUCT_FIELD_SEPARATOR)

        # 判断头行分段数量不足（结构异常）。
        if len(parts) < 4:

            # 抛出头行结构异常。
            raise RuntimeError(f"{self.company_name} 产品信息头结构异常：{head_text[:60]}")

        # 初始化产品维度字典并写入前三段。
        head = {"商品代码": parts[0].strip(), "商品名称": parts[1].strip(), "规格": parts[2].strip(), "生产厂家": "", "销售合计": ""}

        # 拆分第四段中的生产厂家与销售合计注。
        tail_match = PRODUCT_TOTAL_PATTERN.search(parts[3])

        # 判断命中合计注时剥离括号文本。
        if tail_match:

            # 写入生产厂家（去除合计括号注后的文本）。
            head["生产厂家"] = parts[3][: tail_match.start()].strip()

            # 写入销售合计数值文本。
            head["销售合计"] = tail_match.group(1)

        # 未命中合计注时整段作为生产厂家。
        else:
            head["生产厂家"] = parts[3].strip()

        # 返回产品维度字典。
        return head

    # 定义数据网格响应解析方法。
    def parse_grid_response(self, data_type, page_text):

        """
        解析查询或翻页响应的主数据网格与分页器状态。

        拼接块条目分类规则：含产品信息标记的行记为块头；列数与当前类型站点
        固定结构一致且首个业务列非空的行按当前类型明细契约对齐为明细行；库存
        页存在批号与库存日期均为空的无批次商品维度行，同样按明细行保留。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param page_text: 响应 HTML 文本。
        :type page_text: str
        :return: 拼接块条目、当前页号、总页数与汇总行数。
        :rtype: tuple[list[tuple[str, object]], int, int, int | None]
        """

        # 读取当前类型的协议配置。
        config = self.resolve_config(data_type)

        # 定位主数据表格段起点。
        table_start = page_text.find(GRID_MAIN_TABLE_ID)

        # 判断响应中缺失主数据表格。
        if table_start < 0:

            # 抛出主数据表格缺失异常。
            raise RuntimeError(f"{self.company_name} {data_type} 响应中未找到主数据表格 gv_DXMainTable")

        # 定位主数据表格段终点。
        table_end = page_text.find(GRID_STYLE_TABLE_ID, table_start)

        # 截取主数据表格段文本。
        grid_text = page_text[table_start: table_end if table_end > 0 else len(page_text)]

        # 构建数据网格解析器。
        parser = ZjGridParser()

        # 解析主数据表格段。
        parser.feed(grid_text)
        parser.close()

        # 初始化拼接块条目列表。
        items = []

        # 遍历网格数据行分类拼接块条目。
        for cells in parser.rows:

            # 合并当前行单元格文本用于分类判断。
            joined = " ".join(cells)

            # 判断当前行为产品信息头行。
            if PRODUCT_HEAD_MARKER in joined:

                # 登记块头条目。
                items.append(("HEAD", joined))

                # 结束当前行处理。
                continue

            # 判断当前行列数不符当前类型站点固定结构（表头装饰行、过滤行等）。
            if len(cells) != config["明细列数"]:

                # 跳过非数据行。
                continue

            # 判断当前行首个业务列为空（全空占位行）。
            if not cells[config["明细起始列"]].strip():

                # 跳过空白数据行。
                continue

            # 按当前类型契约的起始列位置对齐明细业务字段。
            detail = {field: cells[config["明细起始列"] + index].strip() for index, field in enumerate(config["明细字段"])}

            # 登记明细条目。
            items.append(("DET", detail))

        # 解析分页器摘要。
        pager_match = PAGER_SUMMARY_PATTERN.search(page_text)

        # 判断响应携带分页器摘要。
        if pager_match:

            # 返回当前页号、总页数与汇总行数。
            return items, int(pager_match.group(1)), int(pager_match.group(2)), int(pager_match.group(3))

        # 返回单页状态（无分页器时汇总行数按实收计）。
        return items, 1, 1, len(items)

    # 定义页面表单字段拉取方法。
    def fetch_page_form(self, page_url):

        """
        拉取页面并收集本次加载的全部表单字段。

        :param page_url: 页面地址。
        :type page_url: str
        :return: 表单字段字典。
        :rtype: dict
        """

        # 发起页面 GET 请求。
        result = self.http.get(page_url, referer=self.base_url + MAIN_FRAME_PATH)

        # 解析响应文本并收集表单字段。
        return self.extract_hidden_fields(result.body.decode("utf-8", "replace"))

    # 定义表单字段收集方法。
    def extract_hidden_fields(self, page_text):

        """
        收集页面全部 hidden/text 输入框的名称与当前值。

        WebForms 整页回发要求携带同一次页面加载的 __VIEWSTATE、
        __EVENTVALIDATION 与全部控件状态字段，否则服务端按状态不匹配拒绝。

        :param page_text: 页面 HTML 文本。
        :type page_text: str
        :return: 表单字段字典。
        :rtype: dict
        """

        # 初始化表单字段字典。
        fields = {}

        # 遍历页面全部输入框标签。
        for match in re.finditer(r'<input[^>]*name="([^"]+)"[^>]*value="([^"]*)"[^>]*/?>', page_text):

            # 跳过图片与提交类型按钮（按钮以 btnQuery=查询 显式提交）。
            if 'type="image"' in match.group(0) or 'type="submit"' in match.group(0):

                # 继续处理下一标签。
                continue

            # 登记当前字段名称与值。
            fields[match.group(1)] = match.group(2)

        # 返回表单字段字典。
        return fields

    # 定义表单回发提交方法。
    def post_form_fields(self, page_url, fields, referer):

        """
        以完整表单字段提交整页回发请求。

        :param page_url: 回发目标地址。
        :type page_url: str
        :param fields: 表单字段字典。
        :type fields: dict
        :param referer: 来源页面地址。
        :type referer: str
        :return: HTTP 响应结果。
        :rtype: HttpResult
        """

        # 构建回发请求头。
        headers = self.http.browser_headers(referer)

        # 追加表单类型与来源站点字段。
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = self.base_url

        # URL 编码表单字段。
        payload = urlencode(fields)

        # 提交回发请求（服务端 500 作为结果返回以便上层带上下文报错）。
        return self.http.request("POST", page_url, headers=headers, data=payload.encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True, follow_redirects=False)

    # 定义提交日期格式化方法。
    def format_submit_date(self, date_text):

        """
        把标准日期文本转换为站点提交使用的 yyyy/M/d 格式。

        :param date_text: 标准 YYYY-MM-DD 日期文本。
        :type date_text: str
        :return: 站点提交格式日期文本。
        :rtype: str
        """

        # 导入日期时间模块。
        from datetime import datetime

        # 解析标准日期对象。
        date_value = datetime.strptime(date_text, "%Y-%m-%d").date()

        # 按站点提交格式输出（月与日不保留前导零）。
        return f"{date_value.year}/{date_value.month}/{date_value.day}"

    # 定义字段表头构建方法。
    def build_field_headers(self, data_type):

        """
        构建拼接块展开后的正式原始 Excel 字段标题列表。

        展开后的字段 = 产品信息头维度字段 + 当前类型明细业务字段，全部沿用
        页面真实标题文本；库存类型无产品信息头，明细字段即页面全量原始字段。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 原始字段标题列表。
        :rtype: list[str]
        """

        # 读取当前类型的明细字段契约。
        config = self.resolve_config(data_type)

        # 判断当前类型为流向拼接块（展开后先写产品信息头维度字段）。
        if config["需要日期"]:

            # 返回产品维度字段与明细字段合并列表。
            return ["商品代码", "商品名称", "规格", "生产厂家", "销售合计"] + list(config["明细字段"])

        # 库存类型无产品信息头，明细字段即页面全量原始字段。
        return list(config["明细字段"])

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
        date_column = self.resolve_config(data_type)["日期字段"]

        # 判断当前类型无日期列（库存快照）。
        if not date_column:

            # 结束库存日期范围校验。
            return

        # 导入日期解析函数。
        from datetime import datetime

        # 解析请求开始日期对象。
        start_value = datetime.strptime(str(start_date), "%Y-%m-%d").date()

        # 解析请求结束日期对象。
        end_value = datetime.strptime(str(end_date), "%Y-%m-%d").date()

        # 遍历返回的原始记录。
        for row in rows:

            # 读取当前记录的业务日期文本。
            date_text = str(row.get(date_column, "") or "").strip()

            # 跳过空日期字段记录。
            if not date_text:

                # 继续校验下一条记录。
                continue

            # 解析业务日期对象（响应日期列为 YYYY-MM-DD 格式）。
            record_date = datetime.strptime(date_text[:10], "%Y-%m-%d").date()

            # 判断记录日期是否处于请求范围。
            if start_value <= record_date <= end_value:

                # 继续校验下一条记录。
                continue

            # 抛出业务日期越界异常。
            raise RuntimeError(f"{self.company_name} {data_type} 返回日期超出查询范围：{date_text}")
