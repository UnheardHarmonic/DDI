# -*- coding: utf-8 -*-
"""
国药控股常州流向系统协议适配器。

本模块负责国药控股常州有限公司流向查询平台（218.93.53.116:8086/sinopharmcz）的
字符验证码识别登录、购进流向/纯销流向/库存快照协议查询与原始字段 Excel 落地。

平台特征：经典 JSP Servlet 表格站，登录与查询均以 UTF-8 表单提交返回整页 HTML，
数据表格随单次响应全量返回，协议无分页参数；正式原始 Excel 表头以响应页面
数据表格的表头行为唯一来源（购进 17 列、纯销 22 列、库存 20 列）。
"""

# 导入操作系统路径模块。
import os

# 导入 HTML 解析器基类。
from html.parser import HTMLParser

# 导入正则表达式模块。
import re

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


# 定义数据类型与协议端点、业务页及表头契约映射。
DATA_TYPE_CONFIG = {

    "购进流向": {"端点": "/sinopharmcz/servlet/purDetailServlet", "业务页": "/sinopharmcz/client/user_purdtl.jsp", "需要日期": True, "表头首列": "日期", "表头签名列": "供应商编码", "日期列": "日期"},

    "纯销流向": {"端点": "/sinopharmcz/servlet/salDetailServlet", "业务页": "/sinopharmcz/client/user_saldtl.jsp", "需要日期": True, "表头首列": "日期", "表头签名列": "单位编码", "日期列": "日期"},

    "库存": {"端点": "/sinopharmcz/servlet/invDetailServlet", "业务页": "/sinopharmcz/client/user_invdtl.jsp", "需要日期": False, "表头首列": "商品编码", "表头签名列": "货品状态", "日期列": ""},

}

# 定义登录页地址。
LOGIN_PAGE_PATH = "/sinopharmcz/client/userlogin.jsp"

# 定义登录提交端点。
LOGIN_ACTION_PATH = "/sinopharmcz/servlet/userLoginServletn"

# 定义验证码图片端点。
CAPTCHA_IMAGE_PATH = "/sinopharmcz/servlet/servletDemo4"

# 定义登录成功响应中的横幅标记。
LOGIN_SUCCESS_MARKER = "已登录"

# 定义登录单次会话最大验证码拉取次数。
MAX_CAPTCHA_ROUNDS = 20

# 定义登录连续错误答案上限（防账号锁定）。
MAX_WRONG_ANSWERS = 4

# 定义查询表单的固定提交值。
QUERY_SUBMIT_VALUE = "查询"


# 定义常州平台表格解析器。
class CzTableParser(HTMLParser):

    """
    解析常州平台响应页面中的全部表格，供筛选业务数据表。

    :return: 常州平台表格解析器实例。
    :rtype: CzTableParser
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


# 定义国药控股常州流向系统平台适配器。
class SinopharmczPlatform(BasePlatform):

    """
    国药控股常州流向系统协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药控股常州流向系统适配器实例。
    :rtype: SinopharmczPlatform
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

        # 延迟初始化验证码识别引擎。
        self.captcha_engine = None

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
        self.ph.section("国药控股常州流向系统登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 初始化验证码识别引擎。
        self.captcha_engine = self.build_captcha_engine()

        # 初始化连续错误答案计数。
        wrong_answers = 0

        # 循环拉取验证码识别并提交登录。
        for round_index in range(1, MAX_CAPTCHA_ROUNDS + 1):

            # 拉取验证码图片。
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
            response_text = self.submit_login(code)

            # 判断登录成功。
            if LOGIN_SUCCESS_MARKER in response_text:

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

        # 抛出验证码轮次耗尽异常。
        raise RuntimeError(f"{self.company_name} 登录失败：验证码 {MAX_CAPTCHA_ROUNDS} 轮内未能成功登录")

    # 定义验证码识别引擎构建方法。
    def build_captcha_engine(self):

        """
        构建字符验证码识别引擎。

        :return: 识别引擎实例。
        :rtype: object
        """

        # 导入 ddddocr 识别引擎。
        import ddddocr

        # 返回识别引擎实例。
        return ddddocr.DdddOcr(show_ad=False)

    # 定义验证码图片拉取方法。
    def fetch_captcha_image(self, round_index):

        """
        拉取验证码图片字节。

        :param round_index: 当前验证码轮次（用于刷新缓存）。
        :type round_index: int
        :return: 验证码图片字节。
        :rtype: bytes
        """

        # 拼接验证码请求地址（时间戳防缓存）。
        captcha_url = f"{self.base_url}{CAPTCHA_IMAGE_PATH}?d={round_index}"

        # 发起验证码请求。
        result = self.http.get(captcha_url, referer=f"{self.base_url}{LOGIN_PAGE_PATH}")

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
        return str(self.captcha_engine.classification(image_body)).strip()

    # 定义登录请求提交方法。
    def submit_login(self, code):

        """
        提交登录请求并返回响应文本。

        :param code: 验证码识别文本。
        :type code: str
        :return: 登录响应 HTML 文本。
        :rtype: str
        """

        # 构建登录请求头。
        headers = self.http.browser_headers(f"{self.base_url}{LOGIN_PAGE_PATH}")

        # 追加表单类型与来源站点字段。
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = self.base_url

        # 构建登录表单体。
        payload = f"usercode={self.clean_login_name()}&pwd={self.clean_login_password()}&checkCode={code}"

        # 提交登录请求（登录失败时服务端返回 200 告警页面而非错误码）。
        result = self.http.request("POST", f"{self.base_url}{LOGIN_ACTION_PATH}", headers=headers, data=payload.encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解码并返回响应文本。
        return result.body.decode("utf-8", "replace")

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
        messages = re.findall(r"alert\((?:'|\")?([^'\")]*)", response_text)

        # 返回告警摘要或未知错误。
        return "、".join(dict.fromkeys(messages)) if messages else "未知错误"

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的协议端点与表头契约配置。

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
        self.ph.section(f"{data_type}查询", self.ph.join(self.ph.kv("开始日期", resolved_start_date if config["需要日期"] else "当前快照", "cyan"), self.ph.kv("结束日期", resolved_end_date if config["需要日期"] else "当前快照", "cyan")))

        # 构建查询表单体。
        payload = self.build_query_payload(data_type, resolved_start_date, resolved_end_date)

        # 提交查询请求并解码响应文本。
        page_text = self.request_query(config, payload)

        # 判断业务响应为登录页（会话已失效）。
        if LOGIN_ACTION_PATH in page_text and LOGIN_SUCCESS_MARKER not in page_text:

            # 抛出会话失效异常。
            raise RuntimeError(f"{self.company_name} 会话已失效，查询响应为登录页，请重新登录")

        # 解析业务数据表格。
        table_headers, table_rows = self.parse_response_table(page_text, data_type)

        # 判断表头缺失。
        if not table_headers:

            # 抛出查询响应异常。
            raise RuntimeError(f"{self.company_name} {data_type} 查询响应未包含数据表格")

        # 保存页面原始表头供空结果时保持字段契约。
        self.last_headers = table_headers

        # 按表头装配全部原始记录字典。
        rows = [dict(zip(table_headers, cells)) for cells in table_rows]

        # 校验流向记录的业务日期处于请求范围。
        self.validate_result_date_range(data_type, rows, resolved_start_date, resolved_end_date)

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("查询端点", config["端点"], "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(table_headers), "cyan")))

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

    # 定义查询负载构建方法。
    def build_query_payload(self, data_type, start_date, end_date):

        """
        构建指定数据类型的查询表单体。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 已解析的开始日期。
        :type start_date: str
        :param end_date: 已解析的结束日期。
        :type end_date: str
        :return: URL 编码前的表单文本。
        :rtype: str
        """

        # 读取当前类型的协议配置。
        config = self.resolve_config(data_type)

        # 判断当前类型为日期区间查询。
        if config["需要日期"]:

            # 返回带日期范围的表单文本（日期输入为浏览器 date 类型，提交 YYYY-MM-DD 格式）。
            return f"startrq={start_date}&endrq={end_date}&goods=&name=&cstcode=&dname=&query={QUERY_SUBMIT_VALUE}"

        # 返回库存快照的表单文本（无日期参数）。
        return f"goods=&name=&cstcode=&dname=&query={QUERY_SUBMIT_VALUE}"

    # 定义查询请求提交方法。
    def request_query(self, config, payload):

        """
        提交查询表单并返回响应文本。

        :param config: 当前类型的协议配置。
        :type config: dict
        :param payload: 查询表单文本。
        :type payload: str
        :return: 响应 HTML 文本。
        :rtype: str
        """

        # 构建查询请求头（Referer 指向当前类型的业务页）。
        headers = self.http.browser_headers(f"{self.base_url}{config['业务页']}")

        # 追加表单类型与来源站点字段。
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = self.base_url

        # 提交查询请求。
        result = self.http.request("POST", f"{self.base_url}{config['端点']}", headers=headers, data=payload.encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解码并返回响应文本。
        return result.body.decode("utf-8", "replace")

    # 定义响应表格解析方法。
    def parse_response_table(self, page_text, data_type):

        """
        解析响应页面中业务数据表格的表头与数据行。

        数据表按当前类型的表头契约定位：首列表头与签名列表头同时命中才算业务表，
        避免把菜单表格、样式表格误认为数据表。

        :param page_text: 响应 HTML 文本。
        :type page_text: str
        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 表头列表和数据行集合。
        :rtype: tuple[list[str], list[list[str]]]
        """

        # 构建表格解析器。
        parser = CzTableParser()

        # 解析页面。
        parser.feed(page_text)

        # 关闭解析器。
        parser.close()

        # 读取当前类型的表头契约。
        config = self.resolve_config(data_type)

        # 遍历全部表格筛选业务数据表。
        best_headers, best_rows = None, []
        for rows in parser.tables:

            # 判断当前表格存在表头行。
            if not rows or not rows[0]:

                # 继续检查下一张表格。
                continue

            # 读取当前表格表头行。
            header_row = rows[0]

            # 判断首列与签名列同时命中当前类型的表头契约。
            if header_row[0] == config["表头首列"] and config["表头签名列"] in header_row:

                # 选取行数更多的候选表格。
                if len(rows) > len(best_rows):
                    best_headers, best_rows = header_row, rows[1:]

        # 返回数据表的表头与数据行。
        return best_headers, best_rows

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
