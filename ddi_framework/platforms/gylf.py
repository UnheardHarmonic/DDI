# -*- coding: utf-8 -*-
"""
国药集团临汾有限公司企业管理系统平台协议适配器。

本模块负责山西索维斯「企业管理系统+」平台（60.221.64.77:8020）的表单登录、
流向查询设计器存储过程调用与原始字段 Excel 落地。

平台特征：ASP.NET Core MVC 应用，登录需携带模块编号；流向查询由设计器
表单提交存储过程调用文本（msp_lxcx），服务端一次返回全部单据行（无分页），
按「单据类型」字段拆分购进、纯销与库存快照。
"""

# 导入操作系统接口模块。
import os

# 导入正则表达式模块。
import re

# 导入 JSON 编解码模块。
import json

# 导入 urllib 编码工具。
from urllib.parse import quote

# 导入 urllib 编码工具。
from urllib.parse import urlencode

# 导入平台适配器基类。
from ddi_framework import BasePlatform

# 导入 Excel 统一样式函数。
from ddi_framework import apply_standard_excel_style

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入日志打印器。
from ddi_framework import PrintHandler


# 定义登录页路径常量。
LOGIN_PAGE_PATH = "/Login"

# 定义登录提交路径常量。
LOGIN_SUBMIT_PATH = "/Loginhome"

# 定义模块清单接口路径常量。
MODULE_LIST_PATH = "/GetModule"

# 定义功能菜单接口路径常量。
MENU_LIST_PATH = "/gnmenus"

# 定义设计器功能页路径常量。
DESIGN_PAGE_PATH = "/home/Design_index"

# 定义设计数据接口路径常量。
DESIGN_DATA_PATH = "/getDesignData"

# 定义设计查询接口路径常量。
DESIGN_QUERY_PATH = "/designquerydata"

# 定义流向查询功能名称常量。
LIUX_MENU_NAME = "流向查询"

# 定义设备标识从登录页 HTML 的提取模式。
REG_IDENTIFIER_PATTERN = r"uniqueIdentifier\s*=\s*'([^']+)'"

# 定义帐套数量从登录页 HTML 的提取模式。
ZIXT_PATTERN = r"var\s+zixt\s*=\s*'([^']+)'"

# 定义数据类型与单据类型取值的拆分映射（取值以服务端 flowname 字段实际返回为准，含「库存：」尾部冒号）。
FLOW_TYPE_MAP = {

    "购进流向": ("采购订单",),

    "纯销流向": ("正常销售订单", "销售退货订单"),

    "库存": ("库存：",),

}

# 定义单据类型拆分列的接口字段名。
TYPE_COLUMN = "flowname"

# 定义流向业务日期列的接口字段名。
DATE_COLUMN = "bizcreatedate"

# 定义服务端停用提示列的标题文本。
SYSTEM_NOTICE_TITLE = "系统提示"

# 定义流向查询请求的每页条数（服务端存储过程无分页参数，单次返回全量，实测一年范围 243 行无截断）。
PAGE_SIZE_TEXT = "全量"


# 定义国药集团临汾企业管理系统平台适配器。
class GylfPlatform(BasePlatform):

    """
    国药集团临汾企业管理系统平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药集团临汾平台适配器实例。
    :rtype: GylfPlatform
    """

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化站点地址、协议客户端与设计器查询上下文。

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
        self.base_url = str(account.get("站点地址", "") or account.get("接口根地址", "")).rstrip("/")

        # 初始化协议请求客户端（Cookie 由容器自动管理）。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化查询请求超时时间。
        self.query_timeout_seconds = int(account.get("查询超时秒", 300))

        # 初始化登录态标记。
        self.logged_in = False

        # 初始化登录页渲染的设备唯一标识。
        self.reg_identifier = ""

        # 初始化登录页渲染的帐套数量文本。
        self.zixt_text = ""

        # 初始化登录提交使用的模块编号。
        self.module_code = ""

        # 初始化流向查询功能编号。
        self.liux_gnbh = ""

        # 初始化流向查询存储过程调用文本。
        self.liux_sql = ""

        # 初始化流向查询存储过程模板编号。
        self.liux_tempid = ""

        # 初始化最近一次查询返回的列定义序列。
        self.last_columns = []

    # 定义平台登录方法。
    def login(self):

        """
        完成登录页解析、模块定位与登录提交。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("国药临汾企业管理系统登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 拉取登录页并解析设备标识与帐套数量。
        self.load_login_context()

        # 拉取模块清单并确定登录模块编号。
        self.load_module_code()

        # 提交登录表单。
        self.submit_login()

        # 定位流向查询功能并加载设计器存储过程配置。
        self.load_liux_design()

        # 打印不含敏感值的登录成功日志。
        self.ph.success(self.ph.join(self.ph.kv("登录状态", "成功", "green"), self.ph.kv("登录模块", self.module_code, "cyan"), self.ph.kv("流向功能编号", self.liux_gnbh, "cyan")))

        # 返回不含敏感字段的登录结果。
        return {"登录状态": "成功", "登录模块": self.module_code}

    # 定义登录页上下文加载方法。
    def load_login_context(self):

        """
        拉取登录页并提取设备标识与帐套数量。

        :return: None。
        :rtype: None
        """

        # 发起登录页请求。
        result = self.http.request("GET", self.base_url + LOGIN_PAGE_PATH, headers=self.build_common_headers(), timeout=30)

        # 解码登录页 HTML。
        page_text = result.body.decode("utf-8", "replace")

        # 提取设备唯一标识。
        identifier_match = re.search(REG_IDENTIFIER_PATTERN, page_text)

        # 校验设备标识存在。
        if not identifier_match:

            # 抛出登录页结构异常。
            raise RuntimeError(f"{self.company_name} 登录页未渲染设备唯一标识，无法构造查询请求")

        # 保存设备唯一标识。
        self.reg_identifier = identifier_match.group(1)

        # 提取帐套数量文本。
        zixt_match = re.search(ZIXT_PATTERN, page_text)

        # 保存帐套数量（缺失时按单帐套处理）。
        self.zixt_text = zixt_match.group(1) if zixt_match else "1"

    # 定义登录模块编号解析方法。
    def load_module_code(self):

        """
        拉取模块清单并确定登录提交使用的模块编号。

        :return: None。
        :rtype: None
        """

        # 发起模块清单请求。
        result = self.http.request("GET", self.base_url + MODULE_LIST_PATH, headers=self.build_common_headers(), timeout=30)

        # 解析模块清单 JSON。
        modules = json.loads(result.body.decode("utf-8", "replace"))

        # 校验模块清单非空。
        if not modules:

            # 抛出模块缺失异常。
            raise RuntimeError(f"{self.company_name} 平台未返回可用登录模块")

        # 校验帐套数量与模块清单一致（多帐套需人工确认模块选择）。
        if str(modules[0].get("mkbh", "")) == "" or (self.zixt_text not in ("", "1") and int(self.zixt_text) > 1 and len(modules) > 1):

            # 抛出多模块待确认异常。
            raise RuntimeError(f"{self.company_name} 平台存在多个登录模块，需人工确认模块编号后接入")

        # 保存首个模块编号（单帐套场景与页面默认选中项一致）。
        self.module_code = str(modules[0].get("mkbh", ""))

    # 定义登录表单提交方法。
    def submit_login(self):

        """
        提交登录表单并校验会话 Cookie 下发。

        :return: None。
        :rtype: None
        """

        # 构建登录表单负载（isphone 与模块编号与浏览器提交口径一致）。
        login_payload = urlencode({

            "UserName": self.clean_login_name(),

            "Password": self.clean_login_password(),

            "isphone": "0",

            "mkbh": self.module_code,

        })

        # 构建登录请求头。
        login_headers = self.build_common_headers()

        # 写入表单内容类型与来源页。
        login_headers.update({"Content-Type": "application/x-www-form-urlencoded", "Referer": self.base_url + LOGIN_PAGE_PATH, "Origin": self.base_url})

        # 提交登录请求（禁止跟随重定向，保留 302 与下发 Cookie 供成功判定）。
        result = self.http.request("POST", self.base_url + LOGIN_SUBMIT_PATH, headers=login_headers, data=login_payload.encode("utf-8"), timeout=30, allow_http_error=True, follow_redirects=False)

        # 校验响应为重定向。
        if result.status_code != 302 or str(result.headers.get("Location", "")) not in ("/", self.base_url + "/"):

            # 抛出登录失败异常（不携带凭据与完整响应体）。
            raise RuntimeError(f"{self.company_name} 登录未通过：服务端未下发主页重定向")

        # 校验认证 Cookie 已下发。
        if not any("validates" in cookie.name for cookie in self.http.cookie_jar):

            # 抛出会话缺失异常。
            raise RuntimeError(f"{self.company_name} 登录未通过：服务端未下发认证 Cookie")

        # 标记当前协议会话已登录。
        self.logged_in = True

    # 定义设计器功能页地址构建方法。
    def build_design_page_url(self):

        """
        构建设计器功能页地址（中文功能名按浏览器口径编码）。

        :return: 设计器功能页完整地址。
        :rtype: str
        """

        # 拼接功能编号与编码后的功能名。
        return f"{self.base_url}{DESIGN_PAGE_PATH}?gnbh={self.liux_gnbh}&gnmch={quote(LIUX_MENU_NAME)}"

    # 定义流向查询设计加载方法。
    def load_liux_design(self):

        """
        定位流向查询功能并加载设计器存储过程调用配置。

        :return: None。
        :rtype: None
        """

        # 发起功能菜单请求。
        menu_result = self.http.request("GET", self.base_url + MENU_LIST_PATH, headers=self.build_common_headers(), timeout=30)

        # 解析功能菜单 JSON。
        menu_items = json.loads(menu_result.body.decode("utf-8", "replace"))

        # 遍历菜单项定位流向查询功能。
        for item in menu_items:

            # 判断当前菜单项为目标功能。
            if LIUX_MENU_NAME in str(item.get("menumch", "")):

                # 保存功能编号。
                self.liux_gnbh = str(item.get("gnbh", ""))

                # 结束定位。
                break

        # 校验功能编号已定位。
        if not self.liux_gnbh:

            # 抛出功能缺失异常。
            raise RuntimeError(f"{self.company_name} 功能菜单中未找到{LIUX_MENU_NAME}入口")

        # 发起设计器功能页请求（预热页面上下文）。
        design_page_url = self.build_design_page_url()

        # 请求设计器页面。
        self.http.request("GET", design_page_url, headers=self.build_common_headers(), timeout=30)

        # 提交设计数据请求。
        design_result = self.http.request("POST", self.base_url + DESIGN_DATA_PATH, headers=self.build_ajax_headers(design_page_url), data=urlencode({"gnbh": self.liux_gnbh, "pcStatus": "true"}).encode("utf-8"), timeout=30)

        # 解析设计数据响应。
        design_items = json.loads(design_result.body.decode("utf-8", "replace"))

        # 校验设计数据非空。
        if not design_items:

            # 抛出设计数据缺失异常。
            raise RuntimeError(f"{self.company_name} 流向查询设计数据为空")

        # 读取设计元素集合（服务端返回的 element 文本首尾带包裹括号）。
        element_text = str(design_items[0].get("element", ""))

        # 还原设计元素 JSON 数组。
        design_elements = json.loads(element_text[1: len(element_text) - 1])

        # 遍历设计元素定位数据表格。
        for element in design_elements:

            # 判断当前元素为流向数据表格。
            if str(element.get("thisid", "")) == "table_1":

                # 读取表格数据定义。
                table_data = element.get("data") or {}

                # 读取存储过程调用配置。
                sql_items = table_data.get("sqls") or []

                # 校验存储过程配置存在。
                if not sql_items:

                    # 抛出存储过程缺失异常。
                    raise RuntimeError(f"{self.company_name} 流向查询表格未配置查询语句")

                # 保存存储过程调用文本（占位换行还原为真实换行）。
                self.liux_sql = str(sql_items[0].get("sql", "")).replace("nwgEnter", "\r\n")

                # 保存存储过程模板编号。
                self.liux_tempid = str(sql_items[0].get("tempid", "") or "")

                # 结束定位。
                break

        # 校验存储过程文本已加载。
        if not self.liux_sql:

            # 抛出存储过程缺失异常。
            raise RuntimeError(f"{self.company_name} 流向查询设计数据中未找到数据表格查询语句")

    # 定义公共请求头构建方法。
    def build_common_headers(self):

        """
        构建平台公共请求头。

        :return: 请求头字典。
        :rtype: dict
        """

        # 组装浏览器同款基础请求头。
        return {

            "User-Agent": self.http.user_agent_text,

            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",

        }

    # 定义 AJAX 请求头构建方法。
    def build_ajax_headers(self, referer_url):

        """
        构建设计器接口的 AJAX 请求头。

        :param referer_url: 来源设计器页面地址。
        :type referer_url: str
        :return: 请求头字典。
        :rtype: dict
        """

        # 在公共请求头上追加 AJAX 识别与来源。
        headers = self.build_common_headers()

        # 追加 AJAX 特征头。
        headers.update({"X-Requested-With": "XMLHttpRequest", "Accept": "application/json, text/javascript, */*; q=0.01", "Referer": referer_url})

        # 返回请求头。
        return headers

    # 定义原始数据查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        查询指定数据类型并返回拆分后的原始记录。

        平台设计器存储过程无分页参数，服务端按查询范围一次返回全部单据行
        （2026-12-24 实测一年范围 243 行无截断），由单据类型字段完成拆分。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表（键为接口字段名）。
        :rtype: list[dict]
        """

        # 校验数据类型已接入。
        self.validate_data_type(data_type)

        # 确保当前会话已经登录。
        self.ensure_login()

        # 打印数据类型查询分隔线。
        self.print_query_section(data_type, start_date or "", end_date or "")

        # 解析查询日期范围。
        resolved_start, resolved_end = self.resolve_query_dates(data_type, start_date, end_date)

        # 请求存储过程全量数据。
        rows = self.fetch_design_rows(resolved_start, resolved_end)

        # 按单据类型拆分当前数据类型记录。
        filtered_rows = self.split_by_flow_type(data_type, rows)

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("服务端总行数", len(rows), "cyan"), self.ph.kv(f"{data_type}行数", len(filtered_rows), "green"), self.ph.kv("拆分字段", TYPE_COLUMN, "cyan"), self.ph.kv("每页条数", PAGE_SIZE_TEXT, "cyan")))

        # 校验流向记录的业务日期处于请求范围（库存为当日快照，无单据日期）。
        if data_type != "库存":

            # 执行日期范围校验。
            self.validate_result_date_range(data_type, filtered_rows, resolved_start, resolved_end)

        # 返回拆分后的原始记录。
        return filtered_rows

    # 定义设计器全量数据请求方法。
    def fetch_design_rows(self, start_date, end_date):

        """
        按深层表单编码提交存储过程查询并返回全部数据行。

        服务端按表单字段名（querydata[下标][键名]）绑定查询载荷，
        与浏览器 jQuery 表单序列化口径一致。

        :param start_date: 已解析的查询开始日期。
        :type start_date: str
        :param end_date: 已解析的查询结束日期。
        :type end_date: str
        :return: 服务端返回的原始记录列表。
        :rtype: list[dict]
        """

        # 构建设计器查询载荷键值对。
        payload_pairs = self.build_design_payload(start_date, end_date)

        # 构建查询请求头（来源页为设计器功能页）。
        query_headers = self.build_ajax_headers(self.build_design_page_url())

        # 写入表单内容类型。
        query_headers["Content-Type"] = "application/x-www-form-urlencoded"

        # 提交设计查询请求。
        result = self.http.request("POST", self.base_url + DESIGN_QUERY_PATH, headers=query_headers, data=urlencode(payload_pairs).encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 校验响应状态。
        if result.status_code != 200:

            # 抛出查询被拒异常。
            raise RuntimeError(f"{self.company_name} 流向查询被服务端拒绝（HTTP {result.status}）")

        # 解析查询响应 JSON。
        response_data = json.loads(result.body.decode("utf-8", "replace"))

        # 读取数据块集合。
        blocks = response_data.get("result") or []

        # 校验数据块非空。
        if not blocks:

            # 抛出响应结构异常。
            raise RuntimeError(f"{self.company_name} 流向查询响应缺少数据块")

        # 读取首个数据块。
        block = blocks[0]

        # 校验服务端执行结果。
        if block.get("result") != 1:

            # 抛出服务端执行失败异常。
            raise RuntimeError(f"{self.company_name} 流向查询执行失败：{block.get('message')}")

        # 保存本次返回的列定义序列。
        self.last_columns = list(block.get("columns") or [])

        # 校验列定义非空。
        if not self.last_columns:

            # 抛出列定义缺失异常。
            raise RuntimeError(f"{self.company_name} 流向查询响应缺少列定义")

        # 校验服务端未返回停用提示列。
        if any(str(column.get("title", "")) == SYSTEM_NOTICE_TITLE for column in self.last_columns):

            # 抛出单位停用异常。
            raise RuntimeError(f"{self.company_name} 服务端返回{SYSTEM_NOTICE_TITLE}：单位状态停用，不允许查询")

        # 返回数据行列表。
        return list(block.get("data") or [])

    # 定义设计器查询载荷构建方法。
    def build_design_payload(self, start_date, end_date):

        """
        构建与浏览器表单序列化一致的深层编码载荷。

        :param start_date: 已解析的查询开始日期。
        :type start_date: str
        :param end_date: 已解析的查询结束日期。
        :type end_date: str
        :return: 按请求顺序排列的 (表单键, 值) 元组列表。
        :rtype: list[tuple[str, str]]
        """

        # 按浏览器捕获的键序组装主记录集与数据表格载荷。
        return [

            # 主记录集连接标识。
            ("querydata[0][con]", "nwg"),

            # 主记录集元素名称。
            ("querydata[0][elementName]", "dsmain"),

            # 查询起始日期。
            ("querydata[0][data][0][start_rq]", start_date),

            # 查询终止日期。
            ("querydata[0][data][0][end_rq]", end_date),

            # 商品编号筛选（全量查询置空）。
            ("querydata[0][data][0][spbh]", ""),

            # 商品名称筛选（全量查询置空）。
            ("querydata[0][data][0][spmch]", ""),

            # 商品内码筛选（全量查询置空）。
            ("querydata[0][data][0][spid]", ""),

            # 主记录集设备标识。
            ("querydata[0][regUniqueIdentifier]", self.reg_identifier),

            # 数据表格连接应用标记。
            ("querydata[1][applyLink]", "false"),

            # 数据表格连接标识。
            ("querydata[1][con]", "cms6"),

            # 数据表格元素名称。
            ("querydata[1][elementName]", "table_1"),

            # 存储过程配置预留键。
            ("querydata[1][sqls][0][sqls]", ""),

            # 存储过程配置名称键。
            ("querydata[1][sqls][0][name]", ""),

            # 存储过程配置类型。
            ("querydata[1][sqls][0][type]", "selectsql"),

            # 存储过程调用文本（登录阶段从设计数据动态加载）。
            ("querydata[1][sqls][0][sql]", self.liux_sql),

            # 存储过程模板编号。
            ("querydata[1][sqls][0][tempid]", self.liux_tempid),

            # 数据展示标记。
            ("querydata[1][showData]", "true"),

            # 数据表格设备标识。
            ("querydata[1][regUniqueIdentifier]", self.reg_identifier),

        ]

    # 定义单据类型拆分方法。
    def split_by_flow_type(self, data_type, rows):

        """
        按单据类型字段拆分出当前数据类型的记录。

        取值匹配前统一清洗首尾与全角空格，拆分映射以模块常量为准。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param rows: 服务端返回的全部原始记录。
        :type rows: list[dict]
        :return: 当前数据类型的记录列表。
        :rtype: list[dict]
        """

        # 读取当前数据类型的单据类型取值集合。
        expected_types = FLOW_TYPE_MAP[data_type]

        # 按取值集合精确匹配拆分。
        return [row for row in rows if str(row.get(TYPE_COLUMN, "") or "").strip().replace("\u3000", "") in expected_types]

    # 定义数据类型校验方法。
    def validate_data_type(self, data_type):

        """
        校验数据类型存在于平台拆分映射。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: None。
        :rtype: None
        """

        # 判断数据类型已配置。
        if data_type in FLOW_TYPE_MAP:

            # 校验通过。
            return

        # 抛出未接入数据类型异常。
        raise ValueError(f"{self.company_name} 暂不支持数据类型：{data_type}（该平台提供购进流向、纯销流向与库存，无配送单据类型）")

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
        today_text = self.resolve_today_text()

        # 判断当前类型为库存快照。
        if data_type == "库存":

            # 库存查询仍提交当天范围（服务端按当日快照返回），命名使用导出当天日期。
            return today_text, today_text

        # 解析流向查询开始日期。
        resolved_start = str(start_date or today_text)

        # 解析流向查询结束日期。
        resolved_end = str(end_date or resolved_start)

        # 校验流向日期范围顺序。
        self.validate_query_range(resolved_start, resolved_end)

        # 返回流向查询日期范围。
        return resolved_start, resolved_end

    # 定义当天日期解析方法。
    def resolve_today_text(self):

        """
        生成当前导出日期文本。

        :return: 当天日期文本。
        :rtype: str
        """

        # 导入日期时间模块。
        from datetime import datetime

        # 返回当天日期文本。
        return datetime.now().strftime("%Y-%m-%d")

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

        # 导入日期解析函数。
        from datetime import datetime

        # 解析请求开始日期对象。
        start_value = datetime.strptime(str(start_date), "%Y-%m-%d").date()

        # 解析请求结束日期对象。
        end_value = datetime.strptime(str(end_date), "%Y-%m-%d").date()

        # 遍历返回的原始记录。
        for row in rows:

            # 读取当前记录的业务日期文本。
            date_text = str(row.get(DATE_COLUMN, "") or "").strip()

            # 跳过空日期字段记录。
            if not date_text:

                # 继续校验下一条记录。
                continue

            # 解析日期文本前十位。
            record_date = datetime.strptime(date_text[:10], "%Y-%m-%d").date()

            # 判断记录日期是否处于请求范围。
            if start_value <= record_date <= end_value:

                # 继续校验下一条记录。
                continue

            # 抛出业务日期越界异常。
            raise RuntimeError(f"{self.company_name} {data_type} 返回日期超出查询范围：{date_text}")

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

        # 导入 Excel 工作簿对象。
        from openpyxl import Workbook

        # 导入列宽工具函数。
        from openpyxl.utils import get_column_letter

        # 查询当前数据类型的原始记录。
        rows = self.query_flow(data_type, start_date, end_date)

        # 解析当前查询的日期范围。
        resolved_start, resolved_end = self.resolve_query_dates(data_type, start_date, end_date)

        # 解析默认 Excel 输出目录。
        target_directory = output_dir or os.getcwd()

        # 创建 Excel 输出目录。
        os.makedirs(target_directory, exist_ok=True)

        # 构建公共标准 Excel 文件名。
        file_name = self.build_output_file_name(data_type, resolved_start, resolved_end)

        # 拼接 Excel 完整输出路径。
        output_path = os.path.join(target_directory, file_name)

        # 按服务端列定义组装表头（页面显示标题口径）。
        column_titles = [str(column.get("title") or column.get("field") or "") for column in self.last_columns]

        # 按服务端列定义组装字段键序列。
        column_fields = [str(column.get("field") or "") for column in self.last_columns]

        # 创建 Excel 工作簿。
        workbook = Workbook()

        # 获取默认工作表。
        worksheet = workbook.active

        # 设置工作表名称。
        worksheet.title = data_type[:31]

        # 写入表头行。
        worksheet.append(column_titles)

        # 遍历记录按列定义顺序写入数据行。
        for row in rows:

            # 按字段键顺序组装当前行数据。
            worksheet.append([row.get(field_name, "") if row.get(field_name, "") is not None else "" for field_name in column_fields])

        # 遍历全部导出列设置列宽。
        for column_index, title_text in enumerate(column_titles, start=1):

            # 读取当前列字母。
            column_letter = get_column_letter(column_index)

            # 设置当前列宽。
            worksheet.column_dimensions[column_letter].width = max(12, min(34, len(title_text) + 10))

        # 冻结表头行。
        worksheet.freeze_panes = "A2"

        # 删除已有同名文件。
        self.remove_existing_file(output_path)

        # 保存 Excel 文件。
        try:

            # 将工作簿保存到目标路径。
            workbook.save(output_path)

        # 处理文件被占用导致的保存异常。
        except PermissionError as error:

            # 抛出带业务路径的文件占用异常。
            raise PermissionError(f"无法覆盖文件，请先关闭已打开的 Excel 文件：{output_path}") from error

        # 应用项目统一 Excel 视觉样式。
        apply_standard_excel_style(output_path)

        # 打印 Excel 落地结果摘要。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(column_fields), "cyan")))

        # 返回 Excel 输出路径。
        return output_path
