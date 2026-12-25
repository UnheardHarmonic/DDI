# -*- coding: utf-8 -*-
"""
河南华夏神农医药物流有限公司流向平台协议适配器。

本模块负责河南华夏神农医药物流有限公司流向平台的图片验证码登录、查询参数
AES 加密、响应密文解密、按月分段查询和 Excel 落地。
"""

# 导入 Base64 编解码模块。
import base64

# 导入 JSON 编解码模块。
import json

# 导入操作系统路径模块。
import os

# 导入随机数模块。
import random

# 导入时间模块。
import time

# 导入日期时间对象。
from datetime import datetime, timedelta

# 导入 urllib 地址解析模块。
from urllib.parse import urlparse, quote

# 导入 AES 加密组件。
from Crypto.Cipher import AES

# 导入验证码处理器。
from ddi_framework import CaptchaSolver

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入平台基类。
from ddi_framework import BasePlatform

# 导入日志打印器。
from ddi_framework import PrintHandler


# 定义华夏神农平台查询参数与响应体的 AES 密钥，与初始向量相同。
HJSN_AES_KEY = b"zjq1213hxsn75369"

# 定义华夏神农平台数据类型到响应数据键的映射。
HJSN_DATA_TYPE_KEYS = {"购进流向": "cg", "纯销流向": "xs", "库存": "store"}

# 定义华夏神农平台页面列定义表头配置。
HJSN_COLUMN_HEADERS = {
    "购进流向": [
        ("入库日期", "sysdates"),
        ("商品编码", "goodscode"),
        ("商品名称", "goodsname"),
        ("规格", "goodsspec"),
        ("单位", "unit"),
        ("批号", "batchcode"),
        ("数量", "num"),
        ("含税价格", "taxprice"),
        ("含税金额", "taxamount"),
        ("不含税价格", "price"),
        ("不含税金额", "amount"),
        ("生产日期", "producedate"),
        ("有效期", "valdate"),
        ("供应商名称", "businessname"),
        ("生产厂家", "manufacturer"),
        ("id", "id"),
        ("owner", "owner"),
    ],
    "纯销流向": [
        ("销售日期", "sysdates"),
        ("商品编码", "goodscode"),
        ("商品名称", "goodsname"),
        ("规格", "goodsspec"),
        ("单位", "unit"),
        ("生产厂家", "manufacturer"),
        ("批号", "batchcode"),
        ("数量", "num"),
        ("含税价格", "taxprice"),
        ("含税金额", "taxamount"),
        ("生产日期", "producedate"),
        ("有效期", "valdate"),
        ("客户名称", "businessname"),
        ("客户类型", "khlx"),
        ("销售类型", "summaries"),
        ("dftAddress", "dftAddress"),
    ],
    "库存": [
        ("库存日期", "rq"),
        ("商品编码", "goodscode"),
        ("商品名称", "goodsname"),
        ("规格", "goodsspec"),
        ("生产厂家", "manufacturer"),
        ("单位", "unit"),
        ("批号", "batchcode"),
        ("数量", "placenum"),
        ("单价", "gebjj"),
        ("生产日期", "producedate"),
        ("有效期", "valdate"),
        ("供应商名称", "supplyname"),
    ],
}


# 定义华夏神农平台查询参数加密函数。
def encrypt_hxsnyy_param(plain_text):

    """
    按平台前端 Encrypt 语义加密查询参数并输出 Base64 密文。

    平台使用 AES-128-CBC 加密，密钥与初始向量相同，填充方式为零填充。

    :param plain_text: 查询参数明文。
    :type plain_text: str
    :return: Base64 编码的加密密文。
    :rtype: str
    """

    # 编码明文字节。
    data_bytes = plain_text.encode("utf-8")

    # 计算对齐 16 字节块所需的零填充字节数。
    remain_size = AES.block_size - len(data_bytes) % AES.block_size

    # 拼接零填充得到待加密数据。
    padded_bytes = data_bytes + b"\x00" * remain_size

    # 构建 AES-CBC 加密器。
    cipher = AES.new(HJSN_AES_KEY, AES.MODE_CBC, HJSN_AES_KEY)

    # 返回 Base64 编码的加密结果。
    return base64.b64encode(cipher.encrypt(padded_bytes)).decode("utf-8")


# 定义华夏神农平台响应结果解密函数。
def decrypt_hxsnyy_result(cipher_text):

    """
    按平台前端 Decrypt 语义解密响应密文并返回明文。

    :param cipher_text: Base64 编码的响应密文。
    :type cipher_text: str
    :return: 解密后的明文文本。
    :rtype: str
    """

    # 解码 Base64 密文字节。
    data_bytes = base64.b64decode(cipher_text)

    # 构建 AES-CBC 解密器。
    cipher = AES.new(HJSN_AES_KEY, AES.MODE_CBC, HJSN_AES_KEY)

    # 解密并去除尾部零填充。
    plain_bytes = cipher.decrypt(data_bytes).rstrip(b"\x00")

    # 返回明文文本。
    return plain_bytes.decode("utf-8", errors="replace")


# 定义河南华夏神农流向平台协议适配器。
class HxsnyyPlatform(BasePlatform):

    """
    河南华夏神农医药物流有限公司流向平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 河南华夏神农平台适配器实例。
    :rtype: HxsnyyPlatform
    """

    # 定义河南华夏神农适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化河南华夏神农平台适配器。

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
        self.login_page_url = account.get("登录页", "http://www.hxsnyy.com:7018/")

        # 保存接口根地址。
        self.api_base_url = account.get("接口根地址", "http://www.hxsnyy.com:7018/hxsn")

        # 保存验证码接口地址模板。
        self.captcha_api_url = account.get("验证码接口", self.api_base_url + "/sys/randomImage")

        # 保存登录接口地址。
        self.login_api_url = account.get("登录接口", self.api_base_url + "/sys/login")

        # 保存流向查询接口地址。
        self.query_api_url = account.get("查询接口", self.api_base_url + "/erp/lx/search")

        # 保存平台页面根地址。
        self.base_url = self.build_origin(self.login_page_url)

        # 初始化协议请求客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化验证码处理器。
        self.captcha_solver = CaptchaSolver()

        # 初始化登录响应。
        self.login_result = {}

        # 初始化登录令牌。
        self.login_token = ""

    # 定义河南华夏神农登录方法。
    def login(self):

        """
        执行河南华夏神农协议登录。

        :return: 登录响应数据。
        :rtype: dict
        """

        # 打印登录阶段标题。
        self.ph.section("河南华夏神农登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 打印登录页访问日志。
        self.ph.info(self.ph.kv("访问登录页", self.login_page_url, "cyan"))

        # 请求登录页并初始化站点 Cookie。
        self.http.get(self.login_page_url)

        # 打印登录页访问完成日志。
        self.ph.success(self.ph.kv("登录页访问完成，当前 Cookie 数", len(list(self.http.cookie_jar)), "green"))

        # 执行带验证码重试的登录流程。
        return self.login_with_captcha_retry()

    # 定义带验证码重试的登录方法。
    def login_with_captcha_retry(self, max_retries=8):

        """
        使用验证码识别重试机制执行登录。

        :param max_retries: 最大验证码刷新次数。
        :type max_retries: int
        :return: 登录响应数据。
        :rtype: dict
        """

        # 初始化最后一次失败原因。
        last_error = ""

        # 循环获取验证码并提交登录。
        for retry_index in range(max_retries):

            # 打印验证码尝试日志。
            self.ph.info(self.ph.kv("图片验证码尝试", f"第 {retry_index + 1}/{max_retries} 次", "cyan"))

            # 捕获当前验证码登录异常。
            try:

                # 获取验证码上下文。
                captcha_context = self.get_captcha_context()

                # 识别验证码答案。
                captcha_code = self.solve_captcha_code(captcha_context["image_bytes"])

                # 打印验证码识别完成日志。
                self.ph.info(self.ph.kv("图片验证码识别完成", f"长度={len(captcha_code)}", "cyan"))

                # 构建登录请求体。
                payload = self.build_login_payload(captcha_context["check_key"], captcha_code)

                # 打印正式登录请求日志。
                self.ph.info("提交正式登录请求: /sys/login")

                # 提交登录请求。
                result = self.post_login(payload)

                # 解析登录响应。
                login_result = self.decode_json_response(result)

                # 判断登录响应是否成功。
                if self.is_login_success(login_result):

                    # 保存登录响应。
                    self.login_result = login_result

                    # 保存登录令牌。
                    self.login_token = self.extract_login_token(login_result)

                    # 打印登录成功日志。
                    self.ph.success(self.ph.kv("正式登录成功", "token", "green"))

                    # 返回登录响应。
                    return login_result

                # 记录登录失败原因。
                last_error = self.extract_response_message(login_result)

                # 打印验证码或登录失败日志。
                self.ph.warning("登录校验未通过，准备刷新验证码")

            # 处理验证码识别或登录提交异常。
            except Exception as error:

                # 记录当前异常原因。
                last_error = str(error)

                # 打印验证码处理失败日志。
                self.ph.warning("图片验证码识别或登录校验未通过，准备刷新验证码")

            # 最后一轮失败后跳过等待。
            if retry_index >= max_retries - 1:

                # 进入失败处理。
                continue

            # 计算失败后的等待秒数。
            delay_seconds = random.uniform(2.2, 4.4)

            # 打印等待日志。
            self.ph.wait(self.ph.kv("验证码失败后等待，预计", f"{delay_seconds:.1f} 秒", "cyan"))

            # 等待后再刷新验证码。
            time.sleep(delay_seconds)

        # 抛出登录失败异常。
        raise RuntimeError(f"{self.company_name} 登录失败：{last_error}")

    # 定义验证码上下文获取方法。
    def get_captcha_context(self):

        """
        获取登录验证码图片与验证码会话键。

        :return: 验证码上下文字典。
        :rtype: dict
        """

        # 生成毫秒时间戳作为验证码会话键。
        check_key = str(int(time.time() * 1000))

        # 拼接验证码接口地址。
        request_url = f"{self.captcha_api_url}/{check_key}"

        # 打印验证码请求日志。
        self.ph.info("请求图片验证码: /sys/randomImage")

        # 请求验证码接口。
        result = self.http.request("GET", request_url, headers=self.build_json_headers(self.login_page_url))

        # 解析验证码响应。
        response_data = self.decode_json_response(result)

        # 读取验证码图片文本。
        image_text = str(response_data.get("result") or "")

        # 校验验证码图片文本。
        if not image_text:

            # 抛出验证码图片缺失异常。
            raise RuntimeError(f"验证码接口未返回图片：{self.extract_response_message(response_data)}")

        # 剥离 data URL 前缀。
        if "," in image_text:

            # 取逗号后的 Base64 主体。
            image_text = image_text.split(",", 1)[1]

        # 解码验证码图片字节。
        image_bytes = base64.b64decode(image_text)

        # 返回验证码上下文。
        return {"image_bytes": image_bytes, "check_key": check_key}

    # 定义验证码识别方法。
    def solve_captcha_code(self, image_bytes):

        """
        识别图片验证码文本。

        :param image_bytes: 验证码图片字节。
        :type image_bytes: bytes
        :return: 验证码文本。
        :rtype: str
        """

        # 使用 OCR 识别验证码。
        captcha_code = self.captcha_solver.solve_text_image(image_bytes, min_length=4)

        # 校验验证码识别结果。
        if not captcha_code:

            # 抛出验证码识别失败异常。
            raise RuntimeError("图片验证码识别为空")

        # 返回验证码识别结果。
        return captcha_code

    # 定义登录请求体构建方法。
    def build_login_payload(self, check_key, captcha_code):

        """
        构建河南华夏神农登录请求体。

        :param check_key: 验证码会话键。
        :type check_key: str
        :param captcha_code: 验证码识别文本。
        :type captcha_code: str
        :return: 登录请求体。
        :rtype: dict
        """

        # 返回登录 JSON 字段。
        return {"username": self.clean_login_name(), "password": self.clean_login_password(), "captcha": captcha_code, "checkKey": int(check_key)}

    # 定义登录提交方法。
    def post_login(self, payload):

        """
        提交河南华夏神农登录请求。

        :param payload: 登录请求体。
        :type payload: dict
        :return: HTTP 响应结果。
        :rtype: HttpResult
        """

        # 序列化登录请求体。
        body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")

        # 构建登录请求头。
        headers = self.build_json_headers(self.login_page_url)

        # 发送登录请求。
        return self.http.request("POST", self.login_api_url, headers=headers, data=body)

    # 定义登录成功判断方法。
    def is_login_success(self, login_result):

        """
        判断登录响应是否成功。

        :param login_result: 登录响应数据。
        :type login_result: dict
        :return: 是否登录成功。
        :rtype: bool
        """

        # 返回令牌字段存在状态。
        return bool(isinstance(login_result.get("result"), dict) and login_result.get("result").get("token"))

    # 定义登录令牌提取方法。
    def extract_login_token(self, login_result):

        """
        提取登录令牌。

        :param login_result: 登录响应数据。
        :type login_result: dict
        :return: 登录令牌。
        :rtype: str
        """

        # 返回登录响应中的令牌字段。
        return str((login_result.get("result") or {}).get("token") or "")

    # 定义响应消息提取方法。
    def extract_response_message(self, response_data):

        """
        提取接口响应消息。

        :param response_data: 接口响应数据。
        :type response_data: dict
        :return: 接口消息或原始响应摘要。
        :rtype: str
        """

        # 返回接口消息或原始响应摘要。
        return str(response_data.get("message") or response_data.get("msg") or response_data)

    # 定义流向查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        查询河南华夏神农业务数据。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 查询结果行。
        :rtype: list[dict]
        """

        # 查询指定类型完整数据。
        query_result = self.query_platform_data(data_type, start_date, end_date)

        # 返回查询结果行。
        return query_result["rows"]

    # 定义流向查询落地 Excel 方法。
    def query_flow_to_excel(self, data_type, start_date=None, end_date=None, output_dir=None):

        """
        查询河南华夏神农业务数据并生成 Excel。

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

        # 查询指定业务数据。
        query_result = self.query_platform_data(data_type, start_date, end_date)

        # 使用调用方指定目录或默认下载目录。
        output_dir = output_dir or os.path.join(os.getcwd(), "downloads")

        # 创建输出目录。
        os.makedirs(output_dir, exist_ok=True)

        # 构建 Excel 文件名。
        file_name = self.build_output_file_name(data_type, start_date, end_date)

        # 构建 Excel 输出路径。
        output_path = os.path.join(output_dir, file_name)

        # 写入 Excel 文件。
        self.write_rows_to_excel(query_result["rows"], query_result["headers"], output_path, data_type)

        # 打印 Excel 保存日志。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel 已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(query_result['rows'])} 条", "cyan")))

        # 返回 Excel 文件路径。
        return output_path

    # 定义平台数据查询方法。
    def query_platform_data(self, data_type, start_date, end_date):

        """
        查询河南华夏神农指定类型数据。

        平台查询接口单次只接受一个月内的日期范围，跨月范围自动拆分为
        逐月分段查询后合并结果。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 查询结果与表头。
        :rtype: dict
        """

        # 校验数据类型是否已接入。
        self.validate_data_type(data_type)

        # 规范化查询起止日期。
        query_start, query_end = self.resolve_query_dates(start_date, end_date)

        # 校验查询日期范围。
        self.validate_query_range(query_start, query_end)

        # 确保当前会话已经登录。
        self.ensure_login()

        # 打印查询阶段标题。
        self.print_query_section(data_type, query_start, query_end)

        # 按月拆分查询日期段。
        month_ranges = self.split_query_ranges_by_month(query_start, query_end)

        # 初始化累计数据行。
        all_rows = []

        # 遍历日期段逐段查询。
        for range_index, (segment_start, segment_end) in enumerate(month_ranges, start=1):

            # 打印分段请求日志。
            self.ph.info(self.ph.kv(f"请求{data_type}分段", f"{segment_start} ~ {segment_end}（第 {range_index}/{len(month_ranges)} 段）", "cyan"))

            # 请求当前日期段数据。
            segment_rows = self.query_segment_rows(data_type, segment_start, segment_end)

            # 追加当前段数据行。
            all_rows.extend(segment_rows)

            # 打印当前段解析完成日志。
            self.ph.success(self.ph.join(self.ph.kv("当前段解析完成", f"{len(segment_rows)} 条", "green"), self.ph.kv("累计", f"{len(all_rows)} 条", "cyan")))

        # 返回查询数据与表头。
        return {"rows": all_rows, "headers": self.build_headers(data_type)}

    # 定义登录状态校验方法。
    def ensure_login(self):

        """
        确保当前适配器已经完成登录。

        :return: None。
        :rtype: None
        """

        # 判断登录令牌是否已经存在。
        if self.login_token:

            # 已登录时直接返回。
            return

        # 执行登录流程。
        self.login()

    # 定义查询日期规范化方法。
    def resolve_query_dates(self, start_date, end_date):

        """
        规范化查询起止日期，缺省时回退到最近一个月。

        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 规范化后的起止日期。
        :rtype: tuple[str, str]
        """

        # 读取规范化结束日期，缺省使用当天。
        query_end = str(end_date or datetime.now().strftime("%Y-%m-%d"))

        # 读取规范化开始日期，缺省使用结束日期往前一个月。
        if start_date:

            # 使用调用方指定的开始日期。
            query_start = str(start_date)

        else:

            # 以结束日期回退一个月作为默认开始日期。
            query_start = (datetime.strptime(query_end, "%Y-%m-%d") - timedelta(days=30)).strftime("%Y-%m-%d")

        # 返回规范化起止日期。
        return query_start, query_end

    # 定义按月拆分查询日期段方法。
    def split_query_ranges_by_month(self, start_date, end_date):

        """
        将查询日期范围按自然月拆分为分段范围。

        平台服务端限制单次查询日期不能超过一个月，跨月范围拆分为逐月
        分段后逐段请求。

        :param start_date: 查询开始日期。
        :type start_date: str
        :param end_date: 查询结束日期。
        :type end_date: str
        :return: 分段日期范围列表。
        :rtype: list[tuple[str, str]]
        """

        # 解析查询开始日期。
        current_date = datetime.strptime(start_date, "%Y-%m-%d")

        # 解析查询结束日期。
        final_date = datetime.strptime(end_date, "%Y-%m-%d")

        # 初始化分段范围列表。
        month_ranges = []

        # 逐月推进生成分段范围。
        while current_date <= final_date:

            # 计算当前自然月最后一天。
            if current_date.month == 12:

                # 12 月末为当年最后一天。
                month_end = current_date.replace(day=31)

            else:

                # 其余月份末为下月一号前一天。
                month_end = current_date.replace(month=current_date.month + 1, day=1) - timedelta(days=1)

            # 截断段末日期不超过查询结束日期。
            segment_end = min(month_end, final_date)

            # 追加当前分段范围。
            month_ranges.append((current_date.strftime("%Y-%m-%d"), segment_end.strftime("%Y-%m-%d")))

            # 推进到下月一号。
            current_date = month_end + timedelta(days=1)

        # 返回分段范围列表。
        return month_ranges

    # 定义单段查询方法。
    def query_segment_rows(self, data_type, segment_start, segment_end, retry_login=True):

        """
        查询单个日期段的指定类型数据。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param segment_start: 分段开始日期。
        :type segment_start: str
        :param segment_end: 分段结束日期。
        :type segment_end: str
        :param retry_login: 令牌失效时是否重新登录后重试。
        :type retry_login: bool
        :return: 当前段数据行。
        :rtype: list[dict]
        """

        # 构建查询参数明文。
        query_payload = {"beginrq": segment_start, "endrq": segment_end}

        # 加密查询参数。
        data_cipher = encrypt_hxsnyy_param(json.dumps(query_payload, ensure_ascii=False, separators=(",", ":")))

        # 构建查询请求地址。
        request_url = f"{self.query_api_url}?data={quote(data_cipher, safe='')}&_t={int(time.time() * 1000)}"

        # 打印查询请求日志。
        self.ph.info("请求流向查询接口: /erp/lx/search")

        # 发送查询请求。
        result = self.http.request("GET", request_url, headers=self.build_query_headers(), timeout=120)

        # 解析查询外层响应。
        response_data = self.decode_json_response(result)

        # 判断响应是否成功。
        if not response_data.get("success"):

            # 判断令牌失效且允许重登重试。
            if retry_login and "Token失效" in self.extract_response_message(response_data):

                # 打印令牌失效重登日志。
                self.ph.warning("登录令牌已失效，重新登录后重试当前分段")

                # 清空登录令牌触发重新登录。
                self.login_token = ""

                # 重新执行登录。
                self.login()

                # 递归重试当前分段查询。
                return self.query_segment_rows(data_type, segment_start, segment_end, retry_login=False)

            # 抛出查询失败异常。
            raise RuntimeError(f"{self.company_name} {data_type}查询失败：{self.extract_response_message(response_data)}")

        # 读取响应密文。
        cipher_result = str(response_data.get("result") or "")

        # 校验响应密文存在。
        if not cipher_result:

            # 抛出响应密文缺失异常。
            raise RuntimeError(f"{self.company_name} {data_type}查询响应缺少加密结果")

        # 解密响应密文为明文 JSON。
        plain_result = decrypt_hxsnyy_result(cipher_result)

        # 解析明文数据结构。
        payload_data = json.loads(plain_result)

        # 读取当前数据类型对应的数据键。
        data_key = HJSN_DATA_TYPE_KEYS[data_type]

        # 返回当前段数据行。
        return list(payload_data.get(data_key) or [])

    # 定义查询请求头构建方法。
    def build_query_headers(self):

        """
        构建流向查询请求头。

        :return: 流向查询请求头。
        :rtype: dict
        """

        # 构建 JSON 请求头。
        headers = self.build_json_headers(f"{self.base_url}/")

        # 写入平台令牌请求头。
        headers["X-Access-Token"] = self.login_token

        # 返回查询请求头。
        return headers

    # 定义 JSON 请求头构建方法。
    def build_json_headers(self, referer):

        """
        构建平台 JSON 请求头。

        :param referer: 来源页面地址。
        :type referer: str
        :return: JSON 请求头。
        :rtype: dict
        """

        # 返回平台 JSON 请求头。
        return {"Accept": "application/json, text/plain, */*", "Accept-Language": "zh-CN,zh;q=0.9,en;q=0.8", "Connection": "keep-alive", "Content-Type": "application/json;charset=UTF-8", "Origin": self.base_url, "Referer": referer, "User-Agent": self.http.user_agent()}

    # 定义 JSON 响应解析方法。
    def decode_json_response(self, result):

        """
        解析 JSON 响应。

        :param result: HTTP 响应结果。
        :type result: HttpResult
        :return: JSON 响应数据。
        :rtype: dict
        """

        # 解码响应文本。
        response_text = result.body.decode("utf-8", errors="replace").strip()

        # 处理空响应。
        if not response_text:

            # 返回空响应错误结构。
            return {"message": "接口返回空响应"}

        # 返回 JSON 响应数据。
        return json.loads(response_text)

    # 定义数据类型校验方法。
    def validate_data_type(self, data_type):

        """
        校验河南华夏神农数据类型。

        平台流向查询页面仅提供采购、销售、库存三类数据入口，配送流向
        在该平台没有数据入口。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: None。
        :rtype: None
        """

        # 判断数据类型是否已接入。
        if data_type not in HJSN_DATA_TYPE_KEYS:

            # 抛出数据类型未接入异常。
            raise NotImplementedError(f"当前河南华夏神农暂未接入: {data_type}")

    # 定义表头构建方法。
    def build_headers(self, data_type):

        """
        构建输出表头配置。

        表头按平台页面列定义的标题与顺序输出，接口返回中页面未展示的
        原始字段按接口顺序追加保留。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 表头配置。
        :rtype: list[tuple[str, str]]
        """

        # 返回当前数据类型表头配置。
        return list(HJSN_COLUMN_HEADERS[data_type])
