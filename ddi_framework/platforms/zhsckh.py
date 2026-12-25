# -*- coding: utf-8 -*-
"""
通用技术中国医药小通订货系统协议适配器。

本模块负责小通订货系统（BladeX/Saber 前后端分离架构）的图形验证码登录、
三类业务数据分页查询和原始字段 Excel 落地。认证链路为标准 BladeX OAuth：
验证码接口取得会话键与图片，识别后以查询串承载账号、MD5 密码与授权参数
提交令牌接口，访问令牌以 Blade-Auth 承载访问业务网关。
"""

# 导入 JSON 编解码模块。
import json

# 导入操作系统路径模块。
import os

# 导入时间模块。
import time

# 导入随机数模块。
import random

# 导入 Base64 解码模块。
import base64

# 导入日期时间模块。
from datetime import datetime

# 导入 URL 查询串编码函数。
from urllib.parse import urlencode

# 导入平台基类。
from ddi_framework import BasePlatform

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入验证码识别器。
from ddi_framework import CaptchaSolver

# 导入日志打印器。
from ddi_framework import PrintHandler

# 导入通用摘要函数。
from ddi_framework import md5_hex


# 定义小通订货平台站点地址常量。
BASE_URL = "https://zhsckh.gt.cn"

# 定义验证码接口路径常量。
CAPTCHA_API_PATH = "/api/blade-auth/oauth/captcha"

# 定义登录令牌接口路径常量。
TOKEN_API_PATH = "/api/blade-auth/oauth/token"

# 定义 OAuth 客户端编号常量。
OAUTH_CLIENT_ID = "saber"

# 定义 OAuth 客户端密钥常量。
OAUTH_CLIENT_SECRET = "saber_secret"

# 定义默认租户编号常量。
DEFAULT_TENANT_ID = "000000"


# 定义小通订货平台协议适配器。
class ZhsckhPlatform(BasePlatform):

    """
    通用技术中国医药小通订货系统协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 小通订货平台适配器实例。
    :rtype: ZhsckhPlatform
    """

    # 定义平台支持的接入数据类型。
    SUPPORTED_TYPES = ["购进流向", "纯销流向", "库存"]

    # 定义数据类型到查询端点路径的映射。
    DATA_PATHS = {
        "购进流向": "/api/blade-inca/bmsSuflowImportV/querysuflow",
        "纯销流向": "/api/blade-inca/bmsBfsFlowQueryV/querysaflow",
        "库存": "/api/blade-inca/bmsGoodsqtyflowImportV/page",
    }

    # 定义每页条数（服务端分页上限实测值 500）。
    PAGE_SIZE = 500

    # 定义分页安全上限页数。
    MAX_PAGES = 500

    # 定义登录验证码最大识别尝试次数。
    MAX_LOGIN_ATTEMPTS = 8

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化小通订货平台适配器。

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

        # 初始化日志打印器。
        self.ph = printer or PrintHandler()

        # 保存登录页地址。
        self.login_page_url = str(account.get("登录页", BASE_URL + "/login"))

        # 保存验证码接口地址。
        self.captcha_api_url = str(account.get("验证码接口", BASE_URL + CAPTCHA_API_PATH))

        # 保存登录令牌接口地址。
        self.token_api_url = str(account.get("登录接口", BASE_URL + TOKEN_API_PATH))

        # 保存平台站点根地址。
        self.base_url = self.build_origin(self.login_page_url)

        # 保存租户编号。
        self.tenant_id = str(account.get("租户ID", DEFAULT_TENANT_ID))

        # 初始化协议请求客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化验证码识别器。
        self.captcha_solver = CaptchaSolver()

        # 初始化登录态标记。
        self.logged_in = False

        # 初始化访问令牌。
        self.access_token = ""

    # 定义数据类型校验方法。
    def validate_data_type(self, data_type):

        """
        校验平台数据类型。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: None。
        :rtype: None
        """

        # 判断数据类型是否已接入。
        if data_type not in self.SUPPORTED_TYPES:

            # 抛出数据类型未接入异常。
            raise NotImplementedError(f"小通订货平台暂未接入: {data_type}")

    # 定义 OAuth Basic 凭证构建方法。
    def build_basic_credentials(self):

        """
        构建 OAuth 客户端 Basic 认证凭证。

        :return: Basic 认证头取值。
        :rtype: str
        """

        # 读取账号配置声明的认证头或按客户端编号生成。
        configured_header = str(self.account.get("OAuth认证头", "")).strip()

        # 判断是否使用配置声明值。
        if configured_header:

            # 返回配置声明的认证头。
            return configured_header

        # 编码客户端编号与密钥生成认证头。
        encoded = base64.b64encode(f"{OAUTH_CLIENT_ID}:{OAUTH_CLIENT_SECRET}".encode("utf-8")).decode("utf-8")

        # 返回标准 Basic 认证头。
        return f"Basic {encoded}"

    # 定义验证码上下文获取方法。
    def get_captcha_context(self):

        """
        获取登录验证码会话键与图片字节流。

        :return: 验证码上下文字典。
        :rtype: dict
        """

        # 构建验证码接口请求头。
        headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Connection": "keep-alive",
            "Referer": self.login_page_url,
            "User-Agent": self.http.user_agent(),
        }

        # 请求验证码接口。
        result = self.http.request("GET", self.captcha_api_url, headers=headers, timeout=30)

        # 解析验证码响应。
        response_data = self.http.decode_json(result)

        # 读取业务数据块。
        captcha_block = response_data.get("data") if isinstance(response_data.get("data"), dict) else response_data

        # 读取验证码会话键。
        captcha_key = str((captcha_block or {}).get("key") or (captcha_block or {}).get("captchaKey") or "")

        # 读取验证码图片 Base64 文本。
        image_base64 = str((captcha_block or {}).get("image") or (captcha_block or {}).get("img") or "")

        # 校验验证码会话键与图片齐备。
        if not captcha_key or not image_base64:

            # 抛出验证码数据缺失异常。
            raise RuntimeError(f"{self.company_name} 验证码响应缺少图片或会话键")

        # 剥离数据头并补齐 Base64 填充。
        image_b64 = image_base64.split(",")[-1] + "=" * (-len(image_base64.split(",")[-1]) % 4)

        # 解码验证码图片字节流。
        image_bytes = base64.b64decode(image_b64)

        # 返回验证码上下文。
        return {"key": captcha_key, "image_bytes": image_bytes}

    # 定义验证码答案识别方法。
    def solve_captcha_code(self, image_bytes):

        """
        识别验证码图片文本。

        :param image_bytes: 验证码图片字节流。
        :type image_bytes: bytes
        :return: 清洗后的验证码答案。
        :rtype: str
        """

        # 按字母数字字符集识别原始文本。
        raw_text = self.captcha_solver.solve_raw_text_image_with_ranges(image_bytes, "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ") or ""

        # 清洗识别文本为小写字母数字。
        cleaned_text = "".join([char for char in str(raw_text).lower() if char.isalnum()])

        # 返回清洗后的验证码答案。
        return cleaned_text

    # 定义登录令牌提交方法。
    def post_login_token(self, captcha_key, captcha_code):

        """
        提交 BladeX OAuth 令牌登录请求。

        :param captcha_key: 验证码会话键。
        :type captcha_key: str
        :param captcha_code: 验证码答案。
        :type captcha_code: str
        :return: 登录响应数据。
        :rtype: dict
        """

        # 构建登录查询参数（平台以查询串承载账号与授权参数、POST 空体）。
        login_params = {
            "tenantId": self.tenant_id,
            "username": self.clean_login_name(),
            "password": md5_hex(self.clean_login_password()),
            "grant_type": "captcha",
            "scope": "all",
            "type": "account",
        }

        # 构建登录请求头。
        login_headers = {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Authorization": self.build_basic_credentials(),
            "Captcha-Code": captcha_code,
            "Captcha-Key": captcha_key,
            "Connection": "keep-alive",
            "Dept-Id": "",
            "Origin": self.base_url,
            "Referer": self.login_page_url,
            "Tenant-Id": self.tenant_id,
            "User-Agent": self.http.user_agent(),
        }

        # 拼接带查询串的登录地址。
        request_url = f"{self.token_api_url}?{urlencode(login_params)}"

        # 提交登录请求。
        result = self.http.request("POST", request_url, headers=login_headers, data=b"", timeout=60, allow_http_error=True)

        # 解析登录响应。
        return self.http.decode_json(result)

    # 定义平台登录方法。
    def login(self):

        """
        执行小通订货平台协议登录。

        以图形验证码识别重试机制提交 BladeX OAuth 令牌登录，
        验证码层失败自动换码重试，凭据层拒绝立即终止。

        :return: 登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段标题。
        self.ph.section("小通订货登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 访问登录页初始化站点 Cookie。
        self.http.get(self.login_page_url)

        # 初始化最后一次失败原因。
        last_message = ""

        # 循环验证码重试登录。
        for attempt_index in range(1, self.MAX_LOGIN_ATTEMPTS + 1):

            # 捕获本轮验证码识别与登录提交异常。
            try:

                # 获取验证码上下文。
                captcha_context = self.get_captcha_context()

                # 识别验证码答案。
                captcha_code = self.solve_captcha_code(captcha_context["image_bytes"])

                # 识别长度不足时换码重试。
                if len(captcha_code) < 4:

                    # 记录识别失败并进入下一轮。
                    self.ph.warning(self.ph.kv(f"验证码识别未通过（第 {attempt_index} 次）", f"识别值 {captcha_code!r}", "yellow"))

                    # 进入下一轮。
                    continue

                # 打印验证码识别完成日志。
                self.ph.info(self.ph.kv(f"验证码识别完成（第 {attempt_index} 次）", f"长度={len(captcha_code)}", "cyan"))

                # 提交登录请求并解析响应。
                login_data = self.post_login_token(captcha_context["key"], captcha_code)

                # 提取访问令牌（顶层或 data 嵌套）。
                token_value = str(login_data.get("access_token") or (login_data.get("data") or {}).get("access_token") or "")

                # 判断登录是否成功。
                if token_value:

                    # 保存访问令牌。
                    self.access_token = token_value

                    # 标记登录态。
                    self.logged_in = True

                    # 打印登录成功日志。
                    self.ph.success(self.ph.kv("登录成功", f"第 {attempt_index} 次尝试", "green"))

                    # 返回登录结果摘要。
                    return {"message": "登录成功", "attempts": attempt_index}

                # 读取平台拒绝消息。
                last_message = str(login_data.get("msg") or login_data.get("message") or login_data)

                # 判断是否为验证码层拒绝。
                if "验证码" not in last_message:

                    # 凭据层拒绝时终止重试。
                    self.ph.warning(self.ph.kv("凭据层拒绝", last_message, "yellow"))

                    # 跳出重试循环。
                    break

                # 记录验证码层失败。
                self.ph.warning(self.ph.kv(f"验证码层未通过（第 {attempt_index} 次）", last_message, "yellow"))

            # 处理本轮网络或解析异常。
            except Exception as error:

                # 记录当前异常原因。
                last_message = str(error)

                # 打印本轮失败日志。
                self.ph.warning(self.ph.kv(f"登录尝试异常（第 {attempt_index} 次）", last_message, "yellow"))

            # 判断是否还有后续尝试。
            if attempt_index < self.MAX_LOGIN_ATTEMPTS:

                # 计算失败后的等待秒数。
                delay_seconds = random.uniform(1.2, 2.6)

                # 等待后刷新验证码。
                time.sleep(delay_seconds)

        # 抛出登录失败异常。
        raise RuntimeError(f"{self.company_name} 小通订货平台登录失败：{last_message}")

    # 定义授权查询请求头构建方法。
    def build_authorized_headers(self):

        """
        构建携带访问令牌的业务查询请求头。

        :return: 请求头字典。
        :rtype: dict
        """

        # 返回授权查询请求头。
        return {
            "Accept": "application/json, text/plain, */*",
            "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8",
            "Authorization": self.build_basic_credentials(),
            "Blade-Auth": f"bearer {self.access_token}",
            "Connection": "keep-alive",
            "Referer": self.base_url + "/",
            "Tenant-Id": self.tenant_id,
            "User-Agent": self.http.user_agent(),
        }

    # 定义库存查询窗口解析方法。
    def resolve_stock_window(self, start_date, end_date):

        """
        解析库存查询使用的日期窗口。

        库存接口按日期区间检索库存流水，页面默认当月窗口且快照创建日期
        均为导出当天，此处与页面口径保持一致，使用当月一号至导出当天。

        :param start_date: 调用方传入的开始日期。
        :type start_date: str | None
        :param end_date: 调用方传入的结束日期。
        :type end_date: str | None
        :return: 库存查询窗口元组。
        :rtype: tuple[str, str]
        """

        # 读取当天日期文本。
        today_text = datetime.now().strftime("%Y-%m-%d")

        # 读取当月一号日期文本。
        month_first_text = datetime.now().strftime("%Y-%m-01")

        # 返回页面口径的库存查询窗口。
        return month_first_text, today_text

    # 定义单页查询方法。
    def query_one_page(self, data_type, start_date, end_date, page_number):

        """
        查询小通订货平台单页业务数据。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :param page_number: 页码。
        :type page_number: int
        :return: 平台原始分页响应。
        :rtype: dict
        """

        # 构建分页查询参数。
        page_params = {
            "current": page_number,
            "size": self.PAGE_SIZE,
            "startdate": start_date or "",
            "enddate": end_date or "",
        }

        # 拼接分页查询地址。
        request_url = f"{self.base_url}{self.DATA_PATHS[data_type]}?{urlencode(page_params)}"

        # 打印分页请求日志。
        self.ph.info(self.ph.join(self.ph.kv(f"请求{data_type}分页", f"current={page_number}", "cyan"), self.ph.kv("size", self.PAGE_SIZE, "yellow")))

        # 提交查询请求。
        result = self.http.request("GET", request_url, headers=self.build_authorized_headers(), timeout=180, allow_http_error=True)

        # 解析查询响应。
        response_data = self.http.decode_json(result)

        # 判断响应是否为业务成功。
        if str(response_data.get("code")) != "200":

            # 抛出查询响应异常并携带平台消息。
            raise RuntimeError(f"{data_type} 查询响应异常 code={response_data.get('code')} msg={response_data.get('msg') or response_data.get('message')}")

        # 返回业务数据块。
        return response_data.get("data") or {}

    # 定义数据查询方法。
    def query_data(self, data_type, start_date=None, end_date=None):

        """
        查询小通订货平台全量数据并汇聚原始字段。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 查询结果与动态表头。
        :rtype: dict
        """

        # 校验数据类型。
        self.validate_data_type(data_type)

        # 确保当前会话已经登录。
        self.ensure_logged_in()

        # 判断当前类型是否为库存快照查询。
        if data_type == "库存":

            # 解析库存页面口径查询窗口。
            start_date, end_date = self.resolve_stock_window(start_date, end_date)

        # 打印查询阶段标题。
        self.ph.section(f"{data_type}查询", self.ph.join(self.ph.kv("开始日期", start_date or "-", "cyan"), self.ph.kv("结束日期", end_date or "-", "cyan")))

        # 查询第一页数据。
        first_block = self.query_one_page(data_type, start_date, end_date, 1)

        # 读取当前页数据行。
        first_rows = first_block.get("records") or []

        # 读取总记录数。
        total_count = int(first_block.get("total") or 0)

        # 初始化累计数据行。
        all_rows = list(first_rows)

        # 打印首页完成日志。
        self.ph.success(self.ph.join(self.ph.kv("首页解析完成", f"{len(first_rows)} 条", "green"), self.ph.kv("总数", total_count, "cyan")))

        # 计算总页数。
        total_pages = (total_count + self.PAGE_SIZE - 1) // self.PAGE_SIZE if total_count else 1

        # 遍历剩余页码。
        for page_number in range(2, min(total_pages, self.MAX_PAGES) + 1):

            # 判断累计行数是否已满足总数。
            if len(all_rows) >= total_count:

                # 结束分页遍历。
                break

            # 查询当前页数据。
            page_block = self.query_one_page(data_type, start_date, end_date, page_number)

            # 读取当前页数据行。
            current_rows = page_block.get("records") or []

            # 判断当前页是否已无数据。
            if not current_rows:

                # 结束分页遍历。
                break

            # 累加当前页数据行。
            all_rows.extend(current_rows)

            # 打印当前页完成日志。
            self.ph.success(self.ph.join(self.ph.kv("当前页解析完成", f"{len(current_rows)} 条", "green"), self.ph.kv("累计", f"{len(all_rows)} 条", "cyan"), self.ph.kv("总数", total_count, "cyan")))

            # 分页请求之间保持轻量间隔。
            time.sleep(random.uniform(0.05, 0.15))

        # 按首次出现顺序汇聚跨页字段并集。
        columns = {}

        # 遍历全量数据行。
        for row in all_rows:

            # 遍历当前行字段。
            for field_name in row.keys():

                # 按首次出现顺序记录原名字段。
                columns.setdefault(field_name, field_name)

        # 打印汇聚完成日志。
        self.ph.success(self.ph.kv(f"{data_type} 查询完成", f"{len(all_rows)} 条 | {len(columns)} 列"))

        # 返回查询结果与动态表头。
        return {"rows": all_rows, "headers": [(field, field) for field in columns.keys()]}

    # 定义流向查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        查询小通订货平台流向数据。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 查询结果数据行。
        :rtype: list[dict]
        """

        # 查询指定类型完整数据。
        query_result = self.query_data(data_type, start_date, end_date)

        # 返回查询结果数据行。
        return query_result["rows"]

    # 定义查询落地 Excel 方法。
    def query_flow_to_excel(self, data_type, start_date=None, end_date=None, output_dir=None):

        """
        查询小通订货平台数据并生成原始字段 Excel。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :param output_dir: 输出目录。
        :type output_dir: str | None
        :return: Excel 文件路径。
        :rtype: str
        """

        # 使用调用方指定目录或默认下载目录。
        output_dir = output_dir or os.path.join(os.getcwd(), "downloads")

        # 创建输出目录。
        os.makedirs(output_dir, exist_ok=True)

        # 查询平台数据。
        query_result = self.query_data(data_type, start_date, end_date)

        # 构建标准输出文件名。
        file_name = self.build_output_file_name(data_type, start_date, end_date)

        # 构建 Excel 输出路径。
        output_path = os.path.join(output_dir, file_name)

        # 写入原始字段 Excel（动态表头按接口字段顺序）。
        self.write_rows_to_excel(query_result["rows"], query_result["headers"], output_path, data_type)

        # 打印 Excel 保存日志。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel 已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(query_result['rows'])} 条", "cyan")))

        # 返回 Excel 文件路径。
        return output_path

    # 定义导出方法。
    def export_flow(self, data_type, start_date=None, end_date=None, output_dir=None):

        """
        导出小通订货平台数据。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :param output_dir: 导出目录。
        :type output_dir: str | None
        :return: 导出文件路径。
        :rtype: str
        """

        # 委托查询落地方法生成 Excel。
        return self.query_flow_to_excel(data_type, start_date, end_date, output_dir)
