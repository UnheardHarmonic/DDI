# -*- coding: utf-8 -*-
"""
大德浙江医药 ASP 流向查询平台协议适配器。

本模块负责大德浙江医药股份有限公司流向查询系统（经典 ASP 表格站）的
账密登录、纯销/购进流向混合单据拆分、库存快照查询及原始字段 Excel 落地。
"""

# 导入操作系统路径模块。
import os

# 导入 HTML 解析器基类。
from html.parser import HTMLParser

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


# 定义数据类型与协议端点及单据类型拆分映射。
DATA_TYPE_CONFIG = {
    "纯销流向": {"端点": "ywmanage.asp", "单据类型": ("销售出库", "销售退货"), "需要日期": True},
    "购进流向": {"端点": "ywmanage.asp", "单据类型": ("采购入库",), "需要日期": True},
    "库存": {"端点": "jdmanage.asp", "单据类型": None, "需要日期": False},
}


# 定义大德平台表格解析器。
class DadeTableParser(HTMLParser):

    """
    解析大德平台响应页面中的全部表格，供筛选业务数据表。

    :return: 大德平台表格解析器实例。
    :rtype: DadeTableParser
    """

    # 定义解析器初始化方法。
    def __init__(self):

        """
        初始化表格集合与单元格缓冲。

        :return: None。
        :rtype: None
        """

        # 调用父类初始化逻辑。
        super().__init__()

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

        :param tag: 标签名。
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

        :param tag: 标签名。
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


# 定义大德浙江医药平台适配器。
class ChinadadePlatform(BasePlatform):

    """
    大德浙江医药 ASP 流向查询平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 大德浙江医药平台适配器实例。
    :rtype: ChinadadePlatform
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

        # 读取站点根地址。
        self.base_url = str(account.get("接口根地址", "")).rstrip("/")

        # 读取查询请求超时时间。
        self.query_timeout_seconds = int(account.get("查询超时秒", 180))

        # 初始化带 Cookie 管理的协议客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化登录状态标识。
        self.logged_in = False

        # 初始化最近一次解析的页面原始表头。
        self.last_headers = []

    # 定义平台登录方法。
    def login(self):

        """
        完成登录页会话建立与账密登录。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("大德浙江流向系统登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 访问登录页建立 ASP 会话。
        self.http.get(f"{self.base_url}/cn/login.asp", referer=f"{self.base_url}/cn/login.asp")

        # 构建登录表单（lx 取流向表查询模块入口）。
        payload = f"username={self.account.get('账号', '')}&userPassword={self.account.get('密码', '')}&lx=2&Login=%B5%C7%C2%BD"

        # 构建登录请求头（沿用浏览器头补全 Accept 族字段，站点 WAF 拦截头不全的脚本特征请求）。
        headers = self.http.browser_headers(f"{self.base_url}/cn/login.asp")

        # 追加表单类型与来源站点字段。
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = self.base_url

        # 提交账密登录（登录失败时服务端返回 200 告警脚本而非错误码）。
        result = self.http.request("POST", f"{self.base_url}/cn/check.asp", headers=headers, data=payload.encode("gb2312"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解析响应文本（GB2312）。
        response_text = result.body.decode("gb2312", "replace")

        # 校验登录响应。
        self.validate_login_response(response_text)

        # 复查登录后会话在业务页的有效性。
        self.ensure_session_valid()

        # 标记当前协议会话已登录。
        self.logged_in = True

        # 打印不含敏感值的登录成功日志。
        self.ph.success(self.ph.kv("登录状态", "成功", "green"))

        # 返回不含敏感字段的登录结果。
        return {"登录状态": "成功"}

    # 定义登录响应校验方法。
    def validate_login_response(self, response_text):

        """
        校验登录响应不含失败告警脚本。

        :param response_text: 登录响应文本。
        :type response_text: str
        :return: None。
        :rtype: None
        """

        # 判断响应含失败告警脚本。
        if "alert(" in response_text:

            # 提取告警文本。
            import re

            # 读取告警内容。
            match = re.search(r"alert\('([^']*)'\)", response_text)
            message = match.group(1) if match else "未知错误"

            # 抛出不含凭据的登录失败异常。
            raise RuntimeError(f"{self.company_name} 登录失败：{message}")

    # 定义会话有效性复查方法。
    def ensure_session_valid(self):

        """
        复查当前会话访问业务页不含未登录告警。

        :return: None。
        :rtype: None
        """

        # 访问流向表业务页确认会话有效。
        result = self.http.get(f"{self.base_url}/cn/ywmanage.asp", referer=f"{self.base_url}/cn/content.asp")

        # 解码业务页文本。
        page_text = result.body.decode("gb2312", "replace")

        # 判断业务页要求重新登录。
        if "请先登录" in page_text:

            # 抛出会话无效异常。
            raise RuntimeError(f"{self.company_name} 登录后会话无效，业务页要求重新登录")

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的协议端点与单据类型配置。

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
        raise ValueError(f"{self.company_name} 暂不支持数据类型：{data_type}")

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

        # 判断当前数据类型为库存快照。
        if config["单据类型"] is None:

            # 请求库存快照页面。
            result = self.http.get(f"{self.base_url}/cn/{config['端点']}", referer=f"{self.base_url}/cn/content.asp")

            # 解码库存页面文本。
            page_text = result.body.decode("gb2312", "replace")

            # 打印库存快照查询完成摘要。
            self.ph.success(self.ph.join(self.ph.kv("查询端点", config["端点"], "green"), self.ph.kv("快照类型", "当前库存全量", "cyan")))

        # 判断当前数据类型为流向明细。
        else:

            # 解析查询日期（YYYY-M-D 不补零格式，服务端按日期范围过滤）。
            query_begin, query_end = self.resolve_query_dates(start_date, end_date)

            # 构建查询表单体。
            payload = f"start={query_begin}&end={query_end}&Submit=%B2%E9%D1%AF"

            # 构建查询请求头（沿用浏览器头补全 Accept 族字段，站点 WAF 拦截头不全的脚本特征请求）。
            headers = self.http.browser_headers(f"{self.base_url}/cn/{config['端点']}")

            # 追加表单类型与来源站点字段。
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["Origin"] = self.base_url

            # 提交流向表查询请求。
            result = self.http.request("POST", f"{self.base_url}/cn/{config['端点']}?username=", headers=headers, data=payload.encode("gb2312"), timeout=self.query_timeout_seconds, allow_http_error=True)

            # 解码流向页面文本。
            page_text = result.body.decode("gb2312", "replace")

        # 判断业务页会话已失效。
        if "请先登录" in page_text:

            # 抛出会话失效异常。
            raise RuntimeError(f"{self.company_name} 会话已失效，业务页要求重新登录")

        # 解析数据表格。
        table_headers, table_rows = self.parse_table(page_text)

        # 判断表头缺失。
        if not table_headers:

            # 抛出查询响应异常。
            raise RuntimeError(f"{self.company_name} {data_type} 查询响应未包含数据表格")

        # 保存页面原始表头供空结果时保持字段契约。
        self.last_headers = table_headers

        # 按表头装配全部原始记录字典。
        all_rows = [dict(zip(table_headers, cells)) for cells in table_rows]

        # 判断当前数据类型需要按单据类型拆分。
        if config["单据类型"] is not None:

            # 初始化拆分前类型分布统计。
            distribution = {}

            # 遍历全部记录统计原始类型分布。
            for row in all_rows:

                # 读取当前行的单据类型。
                row_type = row.get("类型", "")

                # 累计当前类型的行数。
                distribution[row_type] = distribution.get(row_type, 0) + 1

            # 按声明单据类型拆分目标记录。
            rows = [row for row in all_rows if row.get("类型", "") in config["单据类型"]]

            # 打印拆分前分布与拆分后行数摘要。
            self.ph.success(self.ph.join(self.ph.kv("查询端点", config["端点"], "green"), self.ph.kv("原始记录数", f"{len(all_rows)} 条", "cyan"), self.ph.kv("类型分布", "、".join(f"{key}{value}条" for key, value in distribution.items()), "cyan"), self.ph.kv(f"{data_type}拆分后", f"{len(rows)} 条", "cyan")))

            # 返回拆分后的原始记录列表。
            return rows

        # 打印快照查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("查询端点", config["端点"], "green"), self.ph.kv("记录数", f"{len(all_rows)} 条", "cyan"), self.ph.kv("字段数", len(table_headers), "cyan")))

        # 返回库存快照的原始记录列表。
        return all_rows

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
        resolved_start_date, resolved_end_date = self.resolve_query_dates(start_date, end_date)

        # 解析默认 Excel 输出目录。
        target_directory = output_dir or os.getcwd()

        # 创建 Excel 输出目录。
        os.makedirs(target_directory, exist_ok=True)

        # 构建公共标准 Excel 文件名。
        file_name = self.build_output_file_name(data_type, resolved_start_date, resolved_end_date)

        # 拼接 Excel 完整输出路径。
        output_path = os.path.join(target_directory, file_name)

        # 优先沿用最近解析的页面原始表头。
        merged = list(self.last_headers)

        # 遍历记录补充后页新出现的字段。
        for row in rows:

            # 遍历字段名。
            for key in row.keys():

                # 追加新字段。
                if key not in merged:
                    merged.append(key)

        # 装配字段定义列表。
        field_headers = [{"key": title, "title": title} for title in merged]

        # 写入原始字段 Excel。
        write_formal_raw_excel(output_path, field_headers, rows, sheet_name=data_type)

        # 应用项目统一 Excel 视觉样式。
        apply_standard_excel_style(output_path)

        # 打印 Excel 落地结果摘要。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(merged), "cyan")))

        # 返回 Excel 输出路径。
        return output_path

    # 定义查询日期解析方法。
    def resolve_query_dates(self, start_date, end_date):

        """
        解析查询日期并转换为平台要求的 YYYY-M-D 不补零格式。

        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 不补零格式的开始日期和结束日期。
        :rtype: tuple[str, str]
        """

        # 导入日期时间模块。
        from datetime import datetime

        # 解析当前日期文本。
        today_text = datetime.now().strftime("%Y-%m-%d")

        # 解析开始日期。
        resolved_start_date = str(start_date or today_text)

        # 解析结束日期。
        resolved_end_date = str(end_date or today_text)

        # 校验日期范围顺序。
        self.validate_query_range(resolved_start_date, resolved_end_date)

        # 按年月日整数重组为不补零格式并返回。
        return self.format_loose_date(resolved_start_date), self.format_loose_date(resolved_end_date)

    # 定义不补零日期格式化方法。
    def format_loose_date(self, date_text):

        """
        将连字符日期文本转换为年月日不补零格式。

        :param date_text: 连字符分隔的日期文本。
        :type date_text: str
        :return: YYYY-M-D 不补零格式的日期文本。
        :rtype: str
        """

        # 拆分年月日片段并去除前导零。
        year, month, day = (int(part) for part in date_text.split("-"))

        # 返回不补零格式的日期文本。
        return f"{year}-{month}-{day}"

    # 定义表格解析方法。
    def parse_table(self, page_text):

        """
        解析响应页面中业务数据表格的表头与数据行。

        :param page_text: 响应 HTML 文本。
        :type page_text: str
        :return: 表头列表和数据行集合。
        :rtype: tuple[list[str], list[list[str]]]
        """

        # 构建表格解析器。
        parser = DadeTableParser()

        # 解析页面。
        parser.feed(page_text)

        # 关闭解析器。
        parser.close()

        # 选择业务数据表：首行含日期表头单元格的表格。
        best_headers, best_rows = None, []
        for rows in parser.tables:

            # 判断当前表格存在数据行且首行以日期表头开头。
            if rows and rows[0] and rows[0][0] == "日期" and len(rows[0]) >= 8:

                # 选取行数更多的候选表格。
                if len(rows) > len(best_rows):
                    best_headers, best_rows = rows[0], rows[1:]

        # 返回数据表的表头与数据行。
        return best_headers, best_rows
