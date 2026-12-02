# -*- coding: utf-8 -*-
"""
河南张仲景大药房流向查询系统协议适配器。

本模块负责张仲景流向查询系统的 MD5 表单登录、动态视图码解析、
通用视图分页查询（90 天跨度限制拆分、prepareConstant 中文表头）
及原始字段 Excel 落地。
"""

# 导入操作系统接口模块。
import json
import os
import urllib.parse

# 导入平台适配器基类。
from ddi_framework import BasePlatform

# 导入 Excel 统一样式函数。
from ddi_framework import apply_standard_excel_style

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入日志打印器。
from ddi_framework import PrintHandler

# 导入字段中文标题解析函数。
from ddi_framework.field_mapping import resolve_field_title

# 导入正式原始 Excel 写入函数。
from ddi_framework.raw_fields import write_formal_raw_excel


# 定义数据类型与菜单名称关键词映射配置。
DATA_TYPE_CONFIG = {
    "配送流向": {"菜单关键词": "出库", "日期参数": True, "说明": "物流出库流向明细"},
    "纯销流向": {"菜单关键词": "销售", "日期参数": True, "说明": "门店销售（实时）明细"},
    "库存": {"菜单关键词": "库存", "日期参数": False, "说明": "门店库存明细"},
}


# 定义单页查询条数。
QUERY_PAGE_SIZE = 500


# 定义单次查询最大日期跨度天数。
MAX_QUERY_SPAN_DAYS = 90


# 定义登录认证请求头常量。
AUTHORIZATION_HEADER_VALUE = "94a08da1fecbb6e8b46990538c7b50b2"


# 定义 MD5 大写摘要函数。
def md5_upper(text):

    """
    计算文本的 MD5 大写摘要（平台登录密码口径）。

    :param text: 原始文本。
    :type text: str
    :return: MD5 大写摘要。
    :rtype: str
    """

    # 导入哈希模块。
    import hashlib

    # 返回大写摘要。
    return hashlib.md5(text.encode("utf-8")).hexdigest().upper()


# 定义 JSON 序列化辅助函数。
def json_dumps(payload):

    """
    将参数映射字典序列化为 JSON 字符串。

    :param payload: 参数映射字典。
    :type payload: dict
    :return: JSON 字符串。
    :rtype: str
    """

    # 返回序列化字符串。
    return json.dumps(payload, ensure_ascii=False)


# 定义河南张仲景平台适配器。
class ZjjPlatform(BasePlatform):

    """
    河南张仲景大药房流向查询系统平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 河南张仲景平台适配器实例。
    :rtype: ZjjPlatform
    """

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化站点根地址、协议客户端与登录状态。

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
        self.query_timeout_seconds = int(account.get("查询超时秒", 120))

        # 初始化带 Cookie 管理的协议客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化登录状态标识。
        self.logged_in = False

        # 初始化登录企业名称。
        self.userinfo_name = ""

        # 初始化视图码缓存字典。
        self.view_codes = {}

        # 初始化最近一次查询的平台中文表头定义。
        self.last_prepare_constant = []

    # 定义平台登录方法。
    def login(self):

        """
        完成 MD5 表单登录并记录登录企业名称。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段标题。
        self.ph.section("张仲景流向系统登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 请求登录页预热站点会话。
        self.http.get(self.base_url + "/login")

        # 构建登录表单（密码按平台口径转 MD5 大写）。
        login_form = {"username": self.clean_login_name(), "password": md5_upper(self.clean_login_password())}

        # 提交登录请求。
        login_data = self.post_json("/report/user/login", login_form)

        # 校验登录响应状态码。
        if not isinstance(login_data, dict) or login_data.get("status") != 200:

            # 抛出不含凭据的登录失败异常。
            raise RuntimeError(f"{self.company_name} 登录失败：{str(login_data.get('message') or login_data)[:160]}")

        # 保存登录企业名称供权限菜单接口使用。
        self.userinfo_name = str((login_data.get("data") or {}).get("name") or "")

        # 标记当前协议会话已登录。
        self.logged_in = True

        # 打印登录成功日志。
        self.ph.success(self.ph.join(self.ph.kv("登录状态", "成功", "green"), self.ph.kv("登录企业", self.userinfo_name or "-", "cyan")))

        # 返回不含敏感字段的登录结果。
        return {"登录状态": "成功"}

    # 定义表单请求体编码方法。
    def encode_form_body(self, payload):

        """
        将请求体字典序列化为表单编码字节流。

        :param payload: 请求体字典。
        :type payload: dict
        :return: 表单编码字节流。
        :rtype: bytes
        """

        # 返回表单编码字节流。
        return urllib.parse.urlencode(payload).encode("utf-8")

    # 定义 JSON 字节解析方法。
    def parse_json_bytes(self, body_bytes):

        """
        将响应字节解析为字典，非 JSON 内容返回空字典。

        :param body_bytes: 响应字节流。
        :type body_bytes: bytes
        :return: 解析后的字典。
        :rtype: dict
        """

        # 捕获解析异常。
        try:

            # 解析响应文本。
            return json.loads(body_bytes.decode("utf-8", "replace"))

        # 处理解析失败。
        except Exception:

            # 返回空字典。
            return {}

    # 定义认证请求头构建方法。
    def build_auth_headers(self):

        """
        构建携带固定鉴权值与来源地址的请求头。

        :return: 请求头字典。
        :rtype: dict
        """

        # 返回认证请求头。
        return {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/157.0.0.0 Safari/537.36", "Content-Type": "application/x-www-form-urlencoded", "Authorization": AUTHORIZATION_HEADER_VALUE, "Origin": self.base_url, "Referer": self.base_url + "/home"}

    # 定义表单请求方法。
    def post_json(self, path, payload):

        """
        向接口根地址提交表单请求并解析 JSON 响应。

        :param path: 接口相对路径。
        :type path: str
        :param payload: 请求体字典。
        :type payload: dict
        :return: 解析后的响应字典。
        :rtype: dict
        """

        # 提交 POST 请求。
        result = self.http.request("POST", self.base_url + path, headers=self.build_auth_headers(), data=self.encode_form_body(payload), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解析 JSON 响应文本。
        return self.parse_json_bytes(result.body)

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的菜单关键词配置。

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

    # 定义动态视图码解析方法。
    def resolve_view_code(self, data_type):

        """
        从权限菜单接口按关键词解析数据类型的动态视图码。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 数据类型对应的视图码。
        :rtype: str
        """

        # 读取菜单关键词。
        menu_keyword = self.resolve_config(data_type)["菜单关键词"]

        # 判断视图码已缓存。
        if menu_keyword in self.view_codes:

            # 返回缓存的视图码。
            return self.view_codes[menu_keyword]

        # 请求权限菜单接口。
        menu_data = self.post_json("/report/bb/bbMenuQuery", {"userinfo": self.userinfo_name})

        # 遍历权限树按关键词匹配视图码。
        for top_item in (menu_data.get("data") or []):

            # 遍历子级菜单项。
            for child_item in (top_item.get("children") or []):

                # 判断菜单名包含关键词。
                if menu_keyword in str(child_item.get("name") or ""):

                    # 缓存视图码。
                    self.view_codes[menu_keyword] = str(child_item.get("code") or "")

                    # 打印视图码解析日志。
                    self.ph.success(self.ph.kv(f"{data_type}视图码", f"{child_item.get('name')} -> {self.view_codes[menu_keyword]}", "green"))

                    # 返回视图码。
                    return self.view_codes[menu_keyword]

        # 抛出视图码缺失异常。
        raise RuntimeError(f"{self.company_name} 未在权限菜单中找到含关键词 {menu_keyword} 的视图（{data_type}）")

    # 定义日期跨度拆分方法。
    def split_query_ranges(self, start_date, end_date):

        """
        按平台 90 天跨度限制拆分查询日期范围。

        :param start_date: 查询开始日期。
        :type start_date: str
        :param end_date: 查询结束日期。
        :type end_date: str
        :return: 拆分后的起止日期对列表。
        :rtype: list[tuple[str, str]]
        """

        # 导入日期时间模块。
        from datetime import datetime, timedelta

        # 解析开始日期对象。
        start_day = datetime.strptime(start_date, "%Y-%m-%d")

        # 解析结束日期对象。
        end_day = datetime.strptime(end_date, "%Y-%m-%d")

        # 初始化拆分结果列表。
        ranges = []

        # 初始化游标日期。
        cursor = start_day

        # 循环切分日期范围。
        while cursor <= end_day:

            # 计算当前块结束日期（90 天上限）。
            block_end = min(cursor + timedelta(days=MAX_QUERY_SPAN_DAYS - 1), end_day)

            # 追加当前块日期对。
            ranges.append((cursor.strftime("%Y-%m-%d"), block_end.strftime("%Y-%m-%d")))

            # 游标推进到下一块。
            cursor = block_end + timedelta(days=1)

        # 返回拆分结果。
        return ranges

    # 定义原始数据查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        按动态视图码分页查询全部原始业务记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表。
        :rtype: list[dict]
        """

        # 确保当前会话已经登录。
        self.ensure_login()

        # 解析协议配置。
        config = self.resolve_config(data_type)

        # 解析查询日期。
        resolved_start, resolved_end = self.resolve_query_dates(start_date, end_date)

        # 按平台 90 天跨度限制拆分日期范围。
        query_ranges = self.split_query_ranges(resolved_start, resolved_end)

        # 初始化汇总记录列表。
        rows = []

        # 重置平台中文表头定义缓存。
        self.last_prepare_constant = []

        # 遍历日期块逐块查询。
        for block_start, block_end in query_ranges:

            # 解析当前块的动态视图码。
            view_code = self.resolve_view_code(data_type)

            # 初始化页码。
            page_index = 1

            # 循环拉取当前块分页数据。
            while True:

                # 构建视图参数映射（库存视图不带日期参数）。
                parameter_map = {"tjbh": ""} if not config["日期参数"] else {"tjbh": "", "beginTime": block_start, "endTime": block_end}

                # 构建分页查询表单。
                query_form = {"csbs": view_code, "pageIndex": page_index, "pageSize": QUERY_PAGE_SIZE, "parameterMap": json_dumps(parameter_map)}

                # 提交分页查询请求。
                response = self.post_json("/report/bb/getDataByCsbs", query_form)

                # 判断响应为认证异常。
                if isinstance(response, dict) and response.get("status") == 1007:

                    # 重新执行平台登录。
                    self.login()

                    # 重新解析视图码。
                    view_code = self.resolve_view_code(data_type)

                    # 重试分页查询请求。
                    response = self.post_json("/report/bb/getDataByCsbs", query_form)

                # 判断响应非成功状态。
                if not isinstance(response, dict) or response.get("status") != 200:

                    # 抛出查询响应异常。
                    raise RuntimeError(f"{self.company_name} {data_type} 查询失败：{str(response)[:160]}")

                # 读取响应数据域。
                response_body = response.get("data") or {}

                # 判断响应携带平台中文表头定义。
                if response_body.get("prepareConstant") and not self.last_prepare_constant:

                    # 缓存平台中文表头定义。
                    self.last_prepare_constant = response_body.get("prepareConstant") or []

                # 读取当前页记录。
                page_rows = response_body.get("data") or []

                # 判断当前页为空。
                if not page_rows:

                    # 结束当前块分页循环。
                    break

                # 追加当前页记录。
                rows.extend(page_rows)

                # 读取服务端总量。
                total_count = (response_body.get("PageDetail") or {}).get("total")

                # 打印分页进度日志。
                self.ph.success(self.ph.join(self.ph.kv("当前页解析完成", f"{len(page_rows)} 条", "green"), self.ph.kv("累计", f"{len(rows)} 条", "cyan"), self.ph.kv("总数", str(total_count or ""), "cyan")))

                # 判断已拉满服务端总量。
                if total_count and len(rows) >= int(total_count):

                    # 结束当前块分页循环。
                    break

                # 判断当前页不足单页条数（已到末页）。
                if len(page_rows) < QUERY_PAGE_SIZE:

                    # 结束当前块分页循环。
                    break

                # 页码递增。
                page_index += 1

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("查询端点", "/report/bb/getDataByCsbs", "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan")))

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
        resolved_start, resolved_end = self.resolve_query_dates(start_date, end_date)

        # 解析默认 Excel 输出目录。
        target_directory = output_dir or os.getcwd()

        # 创建 Excel 输出目录。
        os.makedirs(target_directory, exist_ok=True)

        # 构建公共标准 Excel 文件名。
        file_name = self.build_output_file_name(data_type, resolved_start, resolved_end)

        # 拼接 Excel 完整输出路径。
        output_path = os.path.join(target_directory, file_name)

        # 判断平台已下发中文表头定义。
        if self.last_prepare_constant:

            # 装配平台中文表头定义列表。
            field_headers = [{"key": item.get("prop"), "title": str(item.get("label") or resolve_field_title(item.get("prop"), item.get("prop"))) } for item in self.last_prepare_constant if item.get("prop")]

        # 处理平台未下发表头的回退分支。
        else:

            # 按行序合并全部原始字段。
            merged = []

            # 遍历记录收集字段。
            for row in rows:

                # 判断记录为字典。
                if isinstance(row, dict):

                    # 遍历字段名。
                    for key in row.keys():

                        # 追加新字段。
                        if key not in merged:

                            # 追加字段。
                            merged.append(key)

            # 装配字段定义列表（英文键按映射表转中文标题）。
            field_headers = [{"key": key, "title": resolve_field_title(key, key)} for key in merged]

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
        解析查询日期并返回平台口径的日期文本。

        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 开始日期和结束日期文本。
        :rtype: tuple[str, str]
        """

        # 导入日期时间模块。
        from datetime import datetime

        # 解析当前日期文本。
        today_text = datetime.now().strftime("%Y-%m-%d")

        # 解析开始日期。
        resolved_start = str(start_date or today_text)

        # 解析结束日期。
        resolved_end = str(end_date or today_text)

        # 校验日期范围顺序。
        self.validate_query_range(resolved_start, resolved_end)

        # 返回日期文本。
        return resolved_start, resolved_end
