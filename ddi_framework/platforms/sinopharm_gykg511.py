# -*- coding: utf-8 -*-
"""
国药控股数据服务平台协议适配器。

本模块负责国药控股股份有限公司数据服务平台（萨斯云CDM，sjfw.gyao511.com:19001）
的账号密码登录、Bearer 令牌会话管理、购进流向/纯销流向/库存协议查询与原始字段 Excel 落地。

平台特征：供应商租户账号数据天然按 enterpriseCode（登录账号）隔离，
返回数据全部属于本商业国药控股体系，无需二次归属过滤；
库存为按日快照表（inboundDate），导出取最近有数据的快照日。
"""

# 导入 JSON 编解码模块。
import json

# 导入操作系统路径模块。
import os

# 导入正则表达式模块。
import re

# 导入 URL 编码模块。
import urllib.parse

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

# 定义工作表非法字符模式（XML 1.0 不允许的控制字符，保留制表、换行、回车）。
ILLEGAL_WORKSHEET_CHARS = re.compile(r"[\000-\010\013\014\016-\037]")


# 定义数据类型与协议端点、日期参数键及业务日期列映射。
DATA_TYPE_CONFIG = {

    "购进流向": {
        "端点": "/cdmBiReport/getPurchaseBiReport",
        "日期列": "purchaseWarehouseDate",
        "开始日期键": "purchaseWarehouseTimes[0]",
        "结束日期键": "purchaseWarehouseTimes[1]",
        "辅助日期键": {"startWarehouseDate": "start", "endWarehouseDate": "end"},
    },

    "纯销流向": {
        "端点": "/cdmBiReport/getSalesBiReport",
        "日期列": "releaseDate",
        "开始日期键": "Times[0]",
        "结束日期键": "Times[1]",
        "辅助日期键": {"startRelease": "start", "endRelease": "end"},
    },

    "库存": {
        "端点": "/cdmBiReport/getStockBiReport",
        "日期列": "inboundDate",
        "开始日期键": "startiDate",
        "结束日期键": "endiDate",
        "辅助日期键": {},
    },

}

# 定义每页请求条数（分页边界实测：服务端 size=20000 可单页返回全量 8374 条且无 maxLimit 截断，取实测上限）。
PAGE_SIZE = 20000

# 定义库存快照日向前回退的最大天数。
STOCK_LOOKBACK_DAYS = 7


# 定义国药控股数据服务平台适配器。
class SinopharmGykg511Platform(BasePlatform):

    """
    国药控股数据服务平台（萨斯云CDM）协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药控股数据服务平台适配器实例。
    :rtype: SinopharmGykg511Platform
    """

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化站点地址、协议客户端与登录令牌。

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

        # 读取平台 API 服务根地址。
        self.base_url = str(account.get("接口根地址", "")).rstrip("/")

        # 读取查询请求超时时间。
        self.query_timeout_seconds = int(account.get("查询超时秒", 300))

        # 初始化禁用证书校验的 TLS 上下文（平台证书链未含本地信任根）。
        import ssl

        # 创建免验证上下文并注入协议客户端。
        self.http = ProtocolHttpClient(self.base_url, ssl_context=ssl._create_unverified_context())

        # 初始化登录令牌。
        self.auth_token = ""

        # 初始化登录返回的用户编号。
        self.user_id = ""

        # 初始化登录状态标识。
        self.logged_in = False

        # 初始化库存快照日缓存（单次任务内重复解析不再重复探测）。
        self.stock_snapshot_date = ""

    # 定义平台登录方法。
    def login(self):

        """
        完成账号密码登录并保存 Bearer 令牌。

        平台登录接口不参与验证码校验，凭据错误直接返回失败消息，
        为防账号锁定不做凭据重试。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("国药控股数据服务平台登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 构建登录请求头。
        headers = self.build_common_headers()

        # 追加 JSON 内容类型与来源站点。
        headers.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://sjfwweb.gyao511.com"})

        # 构建登录负载（台账账密明文表单提交）。
        payload = {"userCode": self.clean_login_name(), "password": self.clean_login_password()}

        # 提交登录请求。
        response_data = self.request_form("/user/login", payload, headers, 30)

        # 校验登录成功标识（success=1 为成功）。
        if response_data.get("success") == 1:

            # 读取登录数据体。
            inner = response_data.get("data", {}) or {}

            # 保存登录令牌。
            self.auth_token = str(inner.get("token", ""))

            # 保存用户编号。
            self.user_id = str(inner.get("userId", ""))

            # 标记当前协议会话已登录。
            self.logged_in = True

            # 打印不含敏感值的登录成功日志。
            self.ph.success(self.ph.join(self.ph.kv("登录状态", "成功", "green"), self.ph.kv("用户编号", self.user_id, "cyan")))

            # 返回不含敏感字段的登录结果。
            return {"登录状态": "成功"}

        # 抛出防锁定的登录失败异常（不重试凭据）。
        raise RuntimeError(f"{self.company_name} 登录失败：{response_data.get('msg', '未知原因')}（为防账号锁定未做凭据重试）")

    # 定义公共请求头构建方法。
    def build_common_headers(self):

        """
        构建携带浏览器指纹与登录令牌的公共请求头。

        :return: 请求头字典。
        :rtype: dict
        """

        # 组装浏览器同款基础请求头。
        headers = {

            "User-Agent": self.http.user_agent_text,

            "Accept": "application/json, text/plain, */*",

            "Accept-Language": "zh-CN,zh;q=0.9,en-GB;q=0.8,en;q=0.7",

            "Referer": "https://sjfwweb.gyao511.com/",

        }

        # 追加登录令牌。
        if self.auth_token:

            # 写入 Authorization 头（Bearer 前缀）。
            headers["Authorization"] = f"Bearer {self.auth_token}"

        # 返回请求头。
        return headers

    # 定义表单请求提交方法。
    def request_form(self, endpoint, payload, headers, timeout):

        """
        提交 form-urlencoded 请求并返回响应 JSON 对象。

        :param endpoint: 业务端点路径。
        :type endpoint: str
        :param payload: 负载字典。
        :type payload: dict
        :param headers: 请求头字典。
        :type headers: dict
        :param timeout: 请求超时秒数。
        :type timeout: int
        :return: 响应 JSON 对象。
        :rtype: dict
        """

        # 序列化表单负载（键值统一百分号编码，保证密码特殊字符安全传输）。
        body = urllib.parse.urlencode(payload)

        # 提交表单请求。
        result = self.http.request("POST", self.build_url(endpoint), headers=headers, data=body.encode("utf-8"), timeout=timeout, allow_http_error=True)

        # 解析并返回响应 JSON。
        return json.loads(result.body.decode("utf-8", "replace"))

    # 定义原始数据查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        查询指定数据类型并返回原始记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表。
        :rtype: list[dict]
        """

        # 请求当前类型的全量记录。
        rows = self.fetch_all_rows(data_type, start_date, end_date)

        # 解析当前查询实际使用的日期范围（库存为快照日）。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(data_type, start_date, end_date)

        # 按解析后的日期范围校验记录业务日期。
        self.validate_result_date_range(data_type, rows, resolved_start_date, resolved_end_date)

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

        # 请求当前类型的全量记录。
        rows = self.fetch_all_rows(data_type, start_date, end_date)

        # 解析当前查询的日期范围（库存解析为快照日）。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(data_type, start_date, end_date)

        # 按解析后的日期范围校验记录业务日期。
        self.validate_result_date_range(data_type, rows, resolved_start_date, resolved_end_date)

        # 解析默认 Excel 输出目录。
        target_directory = output_dir or os.getcwd()

        # 创建 Excel 输出目录。
        os.makedirs(target_directory, exist_ok=True)

        # 构建公共标准 Excel 文件名。
        file_name = self.build_output_file_name(data_type, resolved_start_date, resolved_end_date)

        # 拼接 Excel 完整输出路径。
        output_path = os.path.join(target_directory, file_name)

        # 装配字段定义（按行序合并服务端全部原始字段）。
        headers = self.resolve_headers(rows)

        # 写入原始字段 Excel。
        self.write_rows_to_excel(rows, headers, output_path, data_type)

        # 打印 Excel 落地结果摘要。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(headers), "cyan")))

        # 返回 Excel 输出路径。
        return output_path

    # 定义全量记录请求方法。
    def fetch_all_rows(self, data_type, start_date, end_date):

        """
        按分页循环请求协议端点并返回全量记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表。
        :rtype: list[dict]
        """

        # 读取当前类型的协议配置。
        config = self.resolve_config(data_type)

        # 确保当前 HTTP 会话已经登录。
        self.ensure_login()

        # 解析当前查询的日期范围（库存解析为快照日）。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(data_type, start_date, end_date)

        # 打印数据类型查询分隔线。
        self.ph.section(f"{data_type}查询", self.ph.join(self.ph.kv("开始日期", resolved_start_date, "cyan"), self.ph.kv("结束日期", resolved_end_date, "cyan")))

        # 初始化累计记录容器。
        all_rows = []

        # 初始化当前页码。
        current_page = 1

        # 初始化服务端总数。
        total_count = None

        # 循环翻页请求。
        while True:

            # 构建当前页查询负载。
            payload = self.build_query_payload(data_type, current_page, resolved_start_date, resolved_end_date)

            # 提交查询请求。
            response_data = self.request_query(config["端点"], payload)

            # 校验查询成功标识。
            if response_data.get("success") != 1:

                # 抛出查询失败异常。
                raise RuntimeError(f"{self.company_name} {data_type} 查询失败：{response_data.get('msg', '未知原因')}")

            # 读取分页数据体。
            page_body = response_data.get("data", {}) or {}

            # 读取当前页记录。
            rows = page_body.get("records") or []

            # 校验记录集合为数组。
            if not isinstance(rows, list):

                # 抛出响应结构异常。
                raise RuntimeError(f"{self.company_name} {data_type} 查询响应 records 字段不是数组")

            # 累计当前页记录。
            all_rows.extend(rows)

            # 读取服务端总数。
            total_count = int(page_body.get("total") or 0)

            # 打印当前页协议进度。
            self.ph.info(self.ph.join(self.ph.kv("查询端点", config["端点"], "green"), self.ph.kv("当前页", current_page, "cyan"), self.ph.kv("当前页行数", len(rows), "cyan"), self.ph.kv("累计行数", len(all_rows), "cyan"), self.ph.kv("服务端总数", total_count, "cyan")))

            # 判断已取满或当前页不足一页时结束翻页。
            if len(all_rows) >= total_count or not rows:

                # 结束翻页循环。
                break

            # 递增页码。
            current_page += 1

        # 打印协议查询完成摘要（库存场景附带实际快照日）。
        if data_type == "库存":

            # 打印库存快照日说明。
            self.ph.success(self.ph.join(self.ph.kv("总行数", len(all_rows), "green"), self.ph.kv("库存快照日", resolved_start_date, "cyan")))

        # 非库存场景打印常规摘要。
        else:

            # 打印常规完成摘要。
            self.ph.success(self.ph.kv("总行数", len(all_rows), "green"))

        # 返回全量记录。
        return all_rows

    # 定义查询负载构建方法。
    def build_query_payload(self, data_type, page, start_date, end_date):

        """
        构建指定数据类型与页码的查询负载。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param page: 当前页码。
        :type page: int
        :param start_date: 已解析的开始日期。
        :type start_date: str
        :param end_date: 已解析的结束日期。
        :type end_date: str
        :return: 查询负载字典。
        :rtype: dict
        """

        # 读取当前类型的协议配置。
        config = self.resolve_config(data_type)

        # 组装公共分页负载字段。
        payload = {

            "current": page,

            "size": PAGE_SIZE,

        }

        # 写入平台格式的开始日期参数。
        payload[config["开始日期键"]] = start_date

        # 写入平台格式的结束日期参数。
        payload[config["结束日期键"]] = end_date

        # 合并当前类型的辅助日期参数（服务端要求区间键与辅助键同时提交）。
        for key, side in config["辅助日期键"].items():

            # 按方位写入辅助日期值。
            payload[key] = start_date if side == "start" else end_date

        # 返回查询负载。
        return payload

    # 定义查询请求提交方法。
    def request_query(self, endpoint, payload):

        """
        提交表单查询请求并返回响应 JSON 对象。

        :param endpoint: 业务端点路径。
        :type endpoint: str
        :param payload: 查询负载字典。
        :type payload: dict
        :return: 响应 JSON 对象。
        :rtype: dict
        """

        # 构建查询请求头。
        headers = self.build_common_headers()

        # 追加表单内容类型与来源站点。
        headers.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://sjfwweb.gyao511.com"})

        # 提交表单查询请求。
        return self.request_form(endpoint, payload, headers, self.query_timeout_seconds)

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的协议配置。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 协议配置字典。
        :rtype: dict
        """

        # 判断数据类型已配置协议端点。
        if data_type in DATA_TYPE_CONFIG:

            # 返回协议配置字典。
            return DATA_TYPE_CONFIG[data_type]

        # 抛出未接入数据类型异常。
        raise ValueError(f"{self.company_name} 暂不支持数据类型：{data_type}（该平台提供购进流向、纯销流向与库存，无配送流向）")

    # 定义数据类型校验方法。
    def validate_data_type(self, data_type):

        """
        校验数据类型存在于平台协议映射。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: None。
        :rtype: None
        """

        # 调用协议配置解析完成校验。
        self.resolve_config(data_type)

    # 定义查询日期解析方法。
    def resolve_query_dates(self, data_type, start_date, end_date):

        """
        解析流向或库存查询使用的日期范围。

        库存类型按日快照查询：从导出当天向前回退寻找最近有数据的快照日，
        保证每次导出均能取得最近一日的库存快照。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 解析后的开始日期和结束日期。
        :rtype: tuple[str, str]
        """

        # 判断当前类型为库存快照。
        if data_type == "库存":

            # 返回库存快照查询日期（最近有数据的快照日）。
            return self.resolve_stock_snapshot_date(), self.resolve_stock_snapshot_date()

        # 读取当天日期文本。
        today_text = self.resolve_today_text()

        # 解析流向查询开始日期。
        resolved_start_date = str(start_date or today_text)

        # 解析流向查询结束日期。
        resolved_end_date = str(end_date or resolved_start_date)

        # 校验流向日期范围顺序。
        self.validate_query_range(resolved_start_date, resolved_end_date)

        # 返回流向查询日期范围。
        return resolved_start_date, resolved_end_date

    # 定义库存快照日解析方法。
    def resolve_stock_snapshot_date(self):

        """
        从导出当天向前回退寻找最近有库存数据的快照日。

        :return: 最近有数据的快照日期文本。
        :rtype: str
        """

        # 导入日期时间模块。
        from datetime import datetime, timedelta

        # 读取当前类型的协议配置。
        config = self.resolve_config("库存")

        # 构建库存查询请求头。
        headers = self.build_common_headers()

        # 追加表单内容类型与来源站点。
        headers.update({"Content-Type": "application/x-www-form-urlencoded", "Origin": "https://sjfwweb.gyao511.com"})

        # 判断快照日已缓存（同一会话内直接复用，避免重复探测）。
        if self.stock_snapshot_date:

            # 返回缓存快照日。
            return self.stock_snapshot_date

        # 从当天开始逐日回退探测。
        for offset in range(STOCK_LOOKBACK_DAYS + 1):

            # 计算候选快照日。
            candidate = (datetime.now() - timedelta(days=offset)).strftime("%Y-%m-%d")

            # 构建候选日探测负载。
            payload = {"current": 1, "size": 1, config["开始日期键"]: candidate, config["结束日期键"]: candidate}

            # 提交探测请求。
            response_data = self.request_query(config["端点"], payload)

            # 读取服务端总数。
            total_count = int(((response_data.get("data", {}) or {}).get("total")) or 0)

            # 判断候选日存在库存数据。
            if total_count > 0:

                # 打印快照日定位日志。
                self.ph.info(self.ph.kv("库存快照日定位", candidate, "cyan"))

                # 缓存本次定位结果。
                self.stock_snapshot_date = candidate

                # 返回候选快照日。
                return candidate

        # 抛出快照数据缺失异常。
        raise RuntimeError(f"{self.company_name} 库存查询失败：最近 {STOCK_LOOKBACK_DAYS} 天内未找到任何库存快照数据")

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
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: None。
        :rtype: None
        """

        # 判断当前查询未提供日期范围。
        if not start_date or not end_date:

            # 结束无日期范围的校验。
            return

        # 读取当前类型的业务日期列。
        date_column = self.resolve_config(data_type)["日期列"]

        # 判断当前类型无日期列。
        if not date_column:

            # 结束日期范围校验。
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

            # 解析日期文本前十位。
            record_date = datetime.strptime(date_text[:10], "%Y-%m-%d").date()

            # 判断记录日期是否处于请求范围。
            if start_value <= record_date <= end_value:

                # 继续校验下一条记录。
                continue

            # 抛出业务日期越界异常。
            raise RuntimeError(f"{self.company_name} {data_type} 返回日期超出查询范围：{date_text}")

    # 定义字段元数据解析方法。
    def resolve_headers(self, rows):

        """
        按行序合并全部原始字段定义。

        :param rows: 原始记录列表。
        :type rows: list[dict]
        :return: 字段标题列表。
        :rtype: list[str]
        """

        # 判断无记录时返回空字段。
        if not rows:

            # 返回空字段列表。
            return []

        # 按行序合并动态字段。
        merged = []

        # 遍历记录。
        for row in rows:

            # 遍历字段名。
            for key in row.keys():

                # 判断字段未收录。
                if key not in merged:

                    # 追加字段名。
                    merged.append(key)

        # 返回字段列表。
        return merged

    # 定义 Excel 写入方法。
    def write_rows_to_excel(self, rows, headers, output_path, sheet_name):

        """
        按字段标题与顺序写入原始字段 Excel。

        :param rows: 原始记录列表。
        :type rows: list[dict]
        :param headers: 字段标题列表。
        :type headers: list[str]
        :param output_path: Excel 输出文件路径。
        :type output_path: str
        :param sheet_name: 工作表名称。
        :type sheet_name: str
        :return: None。
        :rtype: None
        """

        # 装配字段定义列表。
        field_headers = [{"key": title, "title": title} for title in headers]

        # 展平嵌套结构并清洗工作表非法字符（dict/list 序列化为 JSON 文本，字符串剔除 XML 控制字符保证单元格可写）。
        flat_rows = [{key: (ILLEGAL_WORKSHEET_CHARS.sub("", json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else str(value)) if value is not None else value) for key, value in row.items()} for row in rows]

        # 写入原始字段。
        write_formal_raw_excel(output_path, field_headers, flat_rows, sheet_name=sheet_name)

        # 应用项目统一 Excel 视觉样式。
        apply_standard_excel_style(output_path)

    # 定义完整 URL 构建方法。
    def build_url(self, path):

        """
        将相对路径转换为平台完整 URL。

        :param path: 相对路径。
        :type path: str
        :return: 完整接口地址。
        :rtype: str
        """

        # 拼接根地址与路径。
        return f"{self.base_url}{path}"
