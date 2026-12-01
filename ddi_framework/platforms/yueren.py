# -*- coding: utf-8 -*-
"""
越人药品流通方向数据查询管理平台协议适配器。

本模块负责越人药品流通平台的 JWT 登录、销售流向与购进库存
分页查询（含服务端分页钳制上限实测口径）及原始字段 Excel 落地。
"""

# 导入操作系统接口模块。
import os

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


# 定义数据类型与查询端点配置。
DATA_TYPE_CONFIG = {
    "配送流向": {"路径": "/api/preview", "方法": "POST", "每页条数": 100, "说明": "销售流向查询（服务端钳制每页 100 条，实测边界）"},
    "购进流向": {"路径": "/api/purchase", "方法": "GET", "每页条数": 500, "说明": "购进流向（服务端无每页上限，实测边界）"},
    "库存": {"路径": "/api/stock", "方法": "GET", "每页条数": 500, "说明": "商品库存（服务端无每页上限，实测边界）"},
}


# 定义越人药品流通平台适配器。
class YuerenPlatform(BasePlatform):

    """
    越人药品流通方向数据查询管理平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 越人药品流通平台适配器实例。
    :rtype: YuerenPlatform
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

        # 初始化登录令牌。
        self.token = ""

        # 初始化登录状态标识。
        self.logged_in = False

    # 定义平台登录方法。
    def login(self):

        """
        完成明文账号登录并保存 JWT 令牌。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段标题。
        self.ph.section("越人药品流通登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 构建登录请求体。
        payload = {"username": self.clean_login_name(), "password": self.clean_login_password()}

        # 提交登录请求。
        result = self.http.request("POST", self.base_url + "/api/user/login", headers={"Content-Type": "application/json;charset=UTF-8", "Origin": self.base_url, "Referer": self.base_url + "/login"}, data=self.encode_json_body(payload), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解析登录响应。
        login_data = self.parse_json_bytes(result.body)

        # 判断登录响应缺少令牌。
        if not isinstance(login_data, dict) or not login_data.get("token"):

            # 抛出不含凭据的登录失败异常。
            raise RuntimeError(f"{self.company_name} 登录失败：{str(login_data)[:160]}")

        # 保存登录令牌。
        self.token = str(login_data.get("token") or "")

        # 标记当前协议会话已登录。
        self.logged_in = True

        # 打印登录成功日志。
        self.ph.success(self.ph.kv("登录状态", "成功", "green"))

        # 返回不含敏感字段的登录结果。
        return {"登录状态": "成功"}

    # 定义 JSON 请求体序列化方法。
    def encode_json_body(self, payload):

        """
        将请求体字典序列化为 UTF-8 字节流。

        :param payload: 请求体字典。
        :type payload: dict
        :return: JSON 字节流。
        :rtype: bytes
        """

        # 导入 JSON 模块。
        import json

        # 返回序列化字节流。
        return json.dumps(payload, ensure_ascii=False).encode("utf-8")

    # 定义 JSON 字节解析方法。
    def parse_json_bytes(self, body_bytes):

        """
        将响应字节解析为字典，非 JSON 内容返回空字典。

        :param body_bytes: 响应字节流。
        :type body_bytes: bytes
        :return: 解析后的字典。
        :rtype: dict
        """

        # 导入 JSON 模块。
        import json

        # 捕获解析异常。
        try:

            # 解析响应文本。
            return json.loads(body_bytes.decode("utf-8", "replace"))

        # 处理解析失败。
        except Exception:

            # 返回空字典。
            return {}

    # 定义认证请求头构建方法。
    def build_auth_headers(self, json_body=False):

        """
        构建携带令牌的请求头。

        :param json_body: 是否为 JSON 请求体。
        :type json_body: bool
        :return: 请求头字典。
        :rtype: dict
        """

        # 初始化基础请求头。
        headers = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/157.0.0.0 Safari/537.36"}

        # 判断需要 JSON 请求头。
        if json_body:

            # 写入 JSON 内容类型。
            headers["Content-Type"] = "application/json;charset=UTF-8"

        # 判断已持有令牌。
        if self.token:

            # 写入令牌请求头。
            headers["X-Token"] = self.token

        # 返回请求头。
        return headers

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的端点与分页口径配置。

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
        按实测分页上限分页查询全部原始业务记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表。
        :rtype: list[dict]
        """

        # 确保当前会话已登录。
        self.ensure_login()

        # 解析协议配置。
        config = self.resolve_config(data_type)

        # 解析查询日期。
        resolved_start, resolved_end = self.resolve_query_dates(start_date, end_date)

        # 初始化汇总记录列表。
        rows = []

        # 初始化页码。
        page = 1

        # 循环拉取分页数据。
        while True:

            # 判断当前类型为 POST 请求。
            if config["方法"] == "POST":

                # 构建销售流向分页请求体。
                payload = {"page": page, "pages": config["每页条数"], "start_date": resolved_start, "end_date": resolved_end}

                # 提交 POST 请求。
                result = self.http.request("POST", self.base_url + config["路径"], headers=self.build_auth_headers(json_body=True), data=self.encode_json_body(payload), timeout=self.query_timeout_seconds, allow_http_error=True)

            # 处理 GET 请求类型。
            else:

                # 构建分页查询查询串。
                query_text = f"?page={page}&pages={config['每页条数']}"

                # 提交 GET 请求。
                result = self.http.request("GET", self.base_url + config["路径"] + query_text, headers=self.build_auth_headers(), timeout=self.query_timeout_seconds, allow_http_error=True)

            # 解析响应字典。
            response = self.parse_json_bytes(result.body)

            # 判断响应缺少数据键。
            if not isinstance(response, dict) or "invoice_list" not in response:

                # 抛出查询响应异常。
                raise RuntimeError(f"{self.company_name} {data_type} 查询失败：{str(response)[:160]}")

            # 读取当前页记录。
            page_rows = response.get("invoice_list") or []

            # 判断当前页为空。
            if not page_rows:

                # 结束分页循环。
                break

            # 追加当前页记录。
            rows.extend(page_rows)

            # 读取服务端总量。
            total_count = response.get("sum")

            # 打印分页进度日志。
            self.ph.success(self.ph.join(self.ph.kv("当前页解析完成", f"{len(page_rows)} 条", "green"), self.ph.kv("累计", f"{len(rows)} 条", "cyan"), self.ph.kv("总数", str(total_count or ""), "cyan")))

            # 判断已拉满服务端总量。
            if total_count and len(rows) >= int(total_count):

                # 结束分页循环。
                break

            # 判断当前页不足单页条数（已到末页）。
            if len(page_rows) < config["每页条数"]:

                # 结束分页循环。
                break

            # 页码递增。
            page += 1

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("查询端点", config["路径"], "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("每页条数", config["每页条数"], "cyan")))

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
