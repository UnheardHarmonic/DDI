# -*- coding: utf-8 -*-
"""
国药河南流向系统协议适配器。

本模块负责国药控股河南系共用流向平台（gylx.ypwang.com.cn:7777）的网关会话建立、
字符验证码识别登录、购进流向/纯销流向/实时库存协议查询与原始字段 Excel 落地。

平台特征：17 家国药控股河南系公司共用同一供应商账号，查询返回全部网点的明细行，
由账号配置中的「销售部门」字段（公司全名）对明细行做本商业归属过滤。
"""

# 导入基础解码模块。
import base64

# 导入 JSON 编解码模块。
import json

# 导入操作系统路径模块。
import os

# 导入正则表达式模块。
import re

# 导入随机数模块。
import random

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


# 定义数据类型与协议端点、日期列及归属列映射。
DATA_TYPE_CONFIG = {

    "购进流向": {"端点": "/LxSystem/lx/historyBill/list", "日期列": "createDate", "归属列": "deptSName", "附加负载": {"name": ""}},

    "纯销流向": {"端点": "/LxSystem/lx/sallBill", "日期列": "createDate", "归属列": "deptName", "附加负载": {"name": "", "dname": ""}},

    "库存": {"端点": "/LxSystem/lx/product/inventory", "日期列": "", "归属列": "deptName", "附加负载": {"goodName": "", "description": ""}},

}

# 定义每页请求条数（分页边界实测：服务端按 500 条尊重截断，取实测上限留余量）。
PAGE_SIZE = 500

# 定义登录单次会话最大验证码拉取次数。
MAX_CAPTCHA_ROUNDS = 20

# 定义登录连续错误答案上限（防账号锁定）。
MAX_WRONG_ANSWERS = 4

# 定义网关会话 Cookie 名称。
WAF_COOKIE_NAME = "emm_auth_session"


# 定义国药河南流向系统平台适配器。
class SinopharmHnLiuxPlatform(BasePlatform):

    """
    国药河南流向系统协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药河南流向系统适配器实例。
    :rtype: SinopharmHnLiuxPlatform
    """

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化站点地址、协议客户端、网关会话与验证码识别引擎。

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
        self.query_timeout_seconds = int(account.get("查询超时秒", 300))

        # 初始化禁用证书校验的 TLS 上下文（平台为自签名证书）。
        import ssl

        # 创建免验证上下文并注入协议客户端。
        self.http = ProtocolHttpClient(self.base_url, ssl_context=ssl._create_unverified_context())

        # 初始化网关会话 Cookie 值（网关下发的 Cookie 域为空，标准容器无法保存，需手工管理）。
        self.waf_cookie = ""

        # 初始化登录令牌。
        self.auth_token = ""

        # 初始化登录返回的货主编号。
        self.owner_id = ""

        # 初始化登录返回的用户类型。
        self.user_type = ""

        # 初始化登录状态标识。
        self.logged_in = False

        # 延迟初始化验证码识别引擎。
        self.captcha_engine = None

    # 定义平台登录方法。
    def login(self):

        """
        完成网关会话建立、验证码识别与登录提交。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("国药河南流向系统登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 初始化验证码识别引擎。
        self.captcha_engine = self.build_captcha_engine()

        # 初始化连续错误答案计数。
        wrong_answers = 0

        # 循环拉取验证码识别并提交登录。
        for round_index in range(1, MAX_CAPTCHA_ROUNDS + 1):

            # 拉取验证码图片与会话标识。
            image_body, captcha_uuid = self.fetch_captcha_image()

            # 识别验证码文本。
            text = self.read_captcha_text(image_body)

            # 判断识别结果为空直接换图重试。
            if not text:

                # 打印换图重试日志。
                self.ph.warning(self.ph.kv(f"验证码第 {round_index} 次不识别", "识别结果为空", "yellow"))

                # 进入下一次拉取。
                continue

            # 提交登录请求。
            response_data = self.submit_login(text, captcha_uuid)

            # 判断登录成功。
            if response_data.get("status") == "success":

                # 读取登录数据体。
                inner = response_data.get("data", {}) or {}

                # 保存登录令牌。
                self.auth_token = str(inner.get("sign", ""))

                # 保存货主编号。
                self.owner_id = str(inner.get("ownerId", ""))

                # 保存用户类型。
                self.user_type = str(inner.get("userType", ""))

                # 标记当前协议会话已登录。
                self.logged_in = True

                # 打印不含敏感值的登录成功日志。
                self.ph.success(self.ph.join(self.ph.kv("登录状态", "成功", "green"), self.ph.kv("验证码轮次", round_index, "cyan"), self.ph.kv("错误答案", wrong_answers, "cyan")))

                # 返回不含敏感字段的登录结果。
                return {"登录状态": "成功", "验证码轮次": round_index}

            # 累加连续错误答案计数。
            wrong_answers += 1

            # 打印登录失败日志（验证码错误或凭据问题由平台消息区分）。
            self.ph.warning(self.ph.kv(f"登录第 {round_index} 次未通过", str(response_data.get("message", "")), "yellow"))

            # 判断达到错误答案上限。
            if wrong_answers >= MAX_WRONG_ANSWERS:

                # 抛出防锁定的登录失败异常。
                raise RuntimeError(f"{self.company_name} 登录失败：连续未通过 {wrong_answers} 次，为防账号锁定已停止尝试")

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

    # 定义网关会话建立方法。
    def ensure_waf_session(self):

        """
        访问前端入口获取网关会话 Cookie。

        网关对首次访问下发 emm_auth_session Cookie 并重定向，该 Cookie 域为空，
        标准 Cookie 容器不保存，因此从响应头手工提取并在后续请求中显式携带。

        :return: None。
        :rtype: None
        """

        # 判断网关 Cookie 已存在。
        if self.waf_cookie:

            # 结束重复获取。
            return

        # 发起首跳请求（禁止重定向并允许 3xx 响应作为结果返回以读取下发 Cookie）。
        result = self.http.request("GET", f"{self.base_url}/liux/", headers={"User-Agent": self.http.user_agent_text}, timeout=30, allow_http_error=True, follow_redirects=False)

        # 从响应头提取网关 Cookie 值。
        match = re.search(rf"{WAF_COOKIE_NAME}=([^;]+)", str(result.headers.get("Set-Cookie", "")))

        # 判断提取成功。
        if match:

            # 保存网关 Cookie。
            self.waf_cookie = match.group(1)

            # 结束流程。
            return

        # 抛出网关会话建立失败异常。
        raise RuntimeError(f"{self.company_name} 未能获取网关会话 Cookie，无法继续访问平台")

    # 定义验证码图片拉取方法。
    def fetch_captcha_image(self):

        """
        拉取验证码图片与会话标识。

        :return: 验证码图片字节与会话标识。
        :rtype: tuple[bytes, str]
        """

        # 确保网关会话已建立。
        self.ensure_waf_session()

        # 拼接验证码接口地址（随机数防缓存）。
        captcha_url = f"{self.base_url}/LxSystem/lx/captchaImage?random={random.random()}"

        # 发起验证码请求。
        result = self.http.request("GET", captcha_url, headers=self.build_common_headers(), timeout=30)

        # 解析响应 JSON。
        response_data = json.loads(result.body.decode("utf-8", "replace"))

        # 读取数据载体。
        inner = response_data.get("map", {}) or {}

        # 读取图片数据地址。
        image_uri = str(inner.get("img", ""))

        # 剥离数据地址前缀。
        image_base64 = image_uri.split(",", 1)[1] if "," in image_uri else image_uri

        # 还原图片字节。
        image_body = base64.b64decode(image_base64)

        # 返回图片与会话标识。
        return image_body, str(inner.get("uuid", ""))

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
    def submit_login(self, code, captcha_uuid):

        """
        提交登录请求并返回响应 JSON 对象。

        :param code: 验证码识别文本。
        :type code: str
        :param captcha_uuid: 验证码会话标识。
        :type captcha_uuid: str
        :return: 登录响应 JSON 对象。
        :rtype: dict
        """

        # 构建登录请求头。
        headers = self.build_common_headers()

        # 追加 JSON 内容类型与来源。
        headers.update({"Content-Type": "application/json", "Origin": self.base_url})

        # 构建登录负载。
        payload = {"userId": self.clean_login_name(), "userPwd": self.clean_login_password(), "code": code, "uuid": captcha_uuid}

        # 提交登录请求。
        result = self.http.request("POST", self.build_url("/LxSystem/lx/userInfo/login"), headers=headers, data=json.dumps(payload).encode("utf-8"), timeout=30, allow_http_error=True)

        # 解析并返回响应 JSON。
        return json.loads(result.body.decode("utf-8", "replace"))

    # 定义公共请求头构建方法。
    def build_common_headers(self):

        """
        构建携带网关会话与登录令牌的公共请求头。

        :return: 请求头字典。
        :rtype: dict
        """

        # 组装浏览器同款基础请求头。
        headers = {

            "User-Agent": self.http.user_agent_text,

            "Accept": "application/json, text/javascript, */*; q=0.01",

            "Accept-Language": "zh-CN,zh;q=0.9,en-GB;q=0.8,en;q=0.7",

            "Referer": f"{self.base_url}/index.html",

        }

        # 追加网关会话 Cookie。
        if self.waf_cookie:

            # 写入 Cookie 头。
            headers["Cookie"] = f"{WAF_COOKIE_NAME}={self.waf_cookie}"

        # 追加登录令牌。
        if self.auth_token:

            # 写入 Authorization 头。
            headers["Authorization"] = self.auth_token

        # 返回请求头。
        return headers

    # 定义原始数据查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        查询指定数据类型并返回本商业归属的原始记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表。
        :rtype: list[dict]
        """

        # 请求当前类型的全量记录并做归属过滤。
        rows = self.fetch_all_rows(data_type, start_date, end_date)

        # 校验流向记录的业务日期处于请求范围。
        self.validate_result_date_range(data_type, rows, start_date, end_date)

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

        # 请求当前类型的全量记录并做归属过滤。
        rows = self.fetch_all_rows(data_type, start_date, end_date)

        # 校验流向记录的业务日期处于请求范围。
        self.validate_result_date_range(data_type, rows, start_date, end_date)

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
        按分页循环请求协议端点并返回本商业归属的记录。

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

        # 解析当前查询的日期范围。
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

            # 读取当前页记录。
            rows = response_data.get("data") or []

            # 校验记录集合为数组。
            if not isinstance(rows, list):

                # 抛出响应结构异常。
                raise RuntimeError(f"{self.company_name} {data_type} 查询响应 data 字段不是数组")

            # 累计当前页记录。
            all_rows.extend(rows)

            # 读取服务端总数。
            total_count = int(response_data.get("count") or 0)

            # 打印当前页协议进度。
            self.ph.info(self.ph.join(self.ph.kv("查询端点", config["端点"], "green"), self.ph.kv("当前页", current_page, "cyan"), self.ph.kv("当前页行数", len(rows), "cyan"), self.ph.kv("累计行数", len(all_rows), "cyan"), self.ph.kv("服务端总数", total_count, "cyan")))

            # 判断已取满或当前页不足一页时结束翻页。
            if len(all_rows) >= total_count or len(rows) < PAGE_SIZE:

                # 结束翻页循环。
                break

            # 递增页码。
            current_page += 1

        # 按销售部门过滤本商业归属记录。
        filtered_rows = self.filter_by_company(data_type, all_rows)

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("服务端总行数", len(all_rows), "cyan"), self.ph.kv("本商业归属行数", len(filtered_rows), "green"), self.ph.kv("归属字段", config["归属列"], "cyan"), self.ph.kv("归属取值", self.resolve_company_name(), "cyan")))

        # 返回归属过滤后的记录。
        return filtered_rows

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

        # 组装公共负载字段。
        payload = {

            "userType": self.user_type,

            "userId": self.clean_login_name(),

            "ownerId": self.owner_id,

            "page": page,

            "limit": PAGE_SIZE,

        }

        # 合并当前类型的附加筛选字段。
        payload.update(config["附加负载"])

        # 判断当前类型为日期区间查询。
        if config["日期列"]:

            # 写入平台格式的开始日期。
            payload["startTime"] = start_date.replace("-", "/")

            # 写入平台格式的结束日期。
            payload["endTime"] = end_date.replace("-", "/")

        # 返回查询负载。
        return payload

    # 定义查询请求提交方法。
    def request_query(self, endpoint, payload):

        """
        提交 JSON 查询请求并返回响应 JSON 对象。

        :param endpoint: 业务端点路径。
        :type endpoint: str
        :param payload: 查询负载字典。
        :type payload: dict
        :return: 响应 JSON 对象。
        :rtype: dict
        """

        # 构建查询请求头。
        headers = self.build_common_headers()

        # 追加 JSON 内容类型与来源。
        headers.update({"Content-Type": "application/json", "Origin": self.base_url})

        # 提交查询请求。
        result = self.http.request("POST", self.build_url(endpoint), headers=headers, data=json.dumps(payload).encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解析并返回响应 JSON。
        return json.loads(result.body.decode("utf-8", "replace"))

    # 定义商业归属过滤方法。
    def filter_by_company(self, data_type, rows):

        """
        按账号配置的销售部门过滤本商业归属记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param rows: 服务端返回的全部原始记录。
        :type rows: list[dict]
        :return: 本商业归属的记录列表。
        :rtype: list[dict]
        """

        # 读取本商业的归属取值。
        company_name = self.resolve_company_name()

        # 判断未配置归属取值时返回全部记录。
        if not company_name:

            # 返回全部原始记录。
            return rows

        # 读取当前类型的归属列。
        company_column = self.resolve_config(data_type)["归属列"]

        # 按归属取值精确匹配过滤。
        return [row for row in rows if str(row.get(company_column, "") or "").strip() == company_name]

    # 定义商业归属取值解析方法。
    def resolve_company_name(self):

        """
        读取账号配置的销售部门归属取值。

        :return: 归属取值（公司全名），未配置返回空文本。
        :rtype: str
        """

        # 返回清洗后的配置值。
        return str(self.account.get("销售部门", "") or "").strip()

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
        raise ValueError(f"{self.company_name} 暂不支持数据类型：{data_type}（该平台提供购进流向、纯销流向与实时库存）")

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

        # 展平嵌套结构（dict/list 序列化为 JSON 文本，保证单元格可写）。
        flat_rows = [{key: (json.dumps(value, ensure_ascii=False) if isinstance(value, (dict, list)) else value) for key, value in row.items()} for row in rows]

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
