# -*- coding: utf-8 -*-
"""
国药控股湖北国大药房供应商数据平台协议适配器。

本模块负责国药控股湖北国大药房供应商数据平台的图片验证码登录、
异或密码编码、连锁视图分页查询及原始字段 Excel 落地。
"""

# 导入操作系统接口模块。
import os

# 导入唯一标识模块。
import uuid

# 导入平台适配器基类。
from ddi_framework import BasePlatform

# 导入 Excel 统一样式函数。
from ddi_framework import apply_standard_excel_style

# 导入验证码识别器。
from ddi_framework import CaptchaSolver

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入日志打印器。
from ddi_framework import PrintHandler

# 导入字段中文标题解析函数。
from ddi_framework.field_mapping import resolve_field_title

# 导入正式原始 Excel 写入函数。
from ddi_framework.raw_fields import write_formal_raw_excel


# 定义数据类型与连锁视图映射配置。
DATA_TYPE_CONFIG = {
    "配送流向": {"dataType": 13, "tableType": "gkyf.ld_sjzl_zb_psmx_v", "视图说明": "连锁总部配送明细"},
    "纯销流向": {"dataType": 14, "tableType": "gkyf.ld_sjzl_hbgd_xsmx_v", "视图说明": "湖北国大销售明细"},
    "库存": {"dataType": 11, "tableType": "gkyf.ld_sjzl_all_kcmx_v", "视图说明": "全部库存明细"},
}


# 定义密码异或编码函数。
def encode_xor_password(password):

    """
    按前端 pwdUtil.encode("0x12") 口径编码登录密码。

    编码规则：parseInt("0x12") 等于 18，依次写入长度异或 18、
    各字符码异或 18，末位补写 18，整体以 CV16 前缀加百分号拼接。

    :param password: 明文密码。
    :type password: str
    :return: CV16 编码后的密码文本。
    :rtype: str
    """

    # 初始化编码密钥值。
    key_value = 18

    # 初始化编码字节序列。
    encoded_parts = []

    # 写入密码长度异或值。
    encoded_parts.append(len(password) ^ key_value)

    # 遍历密码字符逐个写入异或字符码。
    for char in password:

        # 写入当前字符的异或字符码。
        encoded_parts.append(ord(char) ^ key_value)

    # 写入末位密钥值。
    encoded_parts.append(key_value)

    # 返回 CV16 前缀的百分号拼接文本。
    return "CV16" + "%".join(str(part) for part in encoded_parts)


# 定义国药控股湖北国大平台适配器。
class GykghbPlatform(BasePlatform):

    """
    国药控股湖北国大药房供应商数据平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药控股湖北国大平台适配器实例。
    :rtype: GykghbPlatform
    """

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化接口根地址、协议客户端、验证码识别器与登录状态。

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

        # 读取接口根地址。
        self.api_root = str(account.get("接口根地址", "")).rstrip("/")

        # 读取查询请求超时时间。
        self.query_timeout_seconds = int(account.get("查询超时秒", 120))

        # 读取单页查询数量。
        self.page_size = int(account.get("分页大小", 200))

        # 初始化带 Cookie 管理的协议客户端。
        self.http = ProtocolHttpClient("http://lslx.gykghb.com:18099")

        # 初始化验证码识别器。
        self.captcha_solver = CaptchaSolver()

        # 初始化登录会话令牌。
        self.session_id = ""

        # 初始化登录状态标识。
        self.logged_in = False

    # 定义平台登录方法。
    def login(self):

        """
        完成验证码获取、识别与账号登录并保存会话令牌。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段标题。
        self.ph.section("国药湖北国大登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 访问门户登录页初始化会话 Cookie。
        self.http.get("http://lslx.gykghb.com:18099/login")

        # 执行带验证码重试的登录流程。
        self.login_with_captcha_retry()

        # 返回不含敏感字段的登录结果。
        return {"登录状态": "成功"}

    # 定义带验证码重试的登录方法。
    def login_with_captcha_retry(self, max_retries=8):

        """
        循环获取验证码并提交登录直至成功或重试耗尽。

        :param max_retries: 最大验证码刷新次数。
        :type max_retries: int
        :return: None。
        :rtype: None
        :raises RuntimeError: 账号或密码被服务端拒绝时抛出。
        """

        # 初始化最后一次失败原因。
        last_error = ""

        # 循环执行验证码获取与登录提交。
        for retry_index in range(max_retries):

            # 打印验证码尝试日志。
            self.ph.info(self.ph.kv("图片验证码尝试", f"第 {retry_index + 1}/{max_retries} 次", "cyan"))

            # 捕获本轮验证码登录异常。
            try:

                # 获取验证码上下文。
                captcha_context = self.get_captcha_context()

                # 识别验证码文本。
                captcha_code = self.captcha_solver.solve_text_image(captcha_context["image_bytes"], min_length=1)

                # 判断识别结果为空。
                if not captcha_code:

                    # 记录失败原因并进入下一轮。
                    last_error = "验证码识别结果为空"

                    # 结束本轮重试。
                    continue

                # 打印验证码识别结果。
                self.ph.info(self.ph.kv("图片验证码候选", captcha_code, "cyan"))

                # 构建登录请求体。
                payload = {"account": self.clean_login_name(), "pwd": encode_xor_password(self.clean_login_password()), "yzm": captcha_code, "yzmkey": captcha_context["yzmkey"]}

                # 提交登录请求。
                login_data = self.post_json("/user/login", payload)

                # 判断登录是否成功。
                if isinstance(login_data, dict) and login_data.get("code") == 0:

                    # 保存会话令牌。
                    self.session_id = str((login_data.get("data") or {}).get("SESSIONID") or "")

                    # 标记当前协议会话已登录。
                    self.logged_in = True

                    # 打印登录成功日志。
                    self.ph.success(self.ph.kv("正式登录成功", str(login_data.get("info") or "操作成功"), "green"))

                    # 结束重试循环。
                    return

                # 读取服务端返回消息。
                message = str(login_data.get("info") or login_data.get("msg") or "")

                # 记录失败原因。
                last_error = message or "未知登录失败"

                # 判断服务端提示账号密码错误。
                if any(keyword in message for keyword in ["密码", "账号不存在", "用户不存在"]):

                    # 抛出不含凭据的登录失败异常。
                    raise RuntimeError(f"{self.company_name} 登录失败：{message}")

                # 打印候选未通过日志。
                self.ph.warning(self.ph.kv("验证码候选未通过", captcha_code, "yellow"))

            # 处理验证码登录异常。
            except RuntimeError:

                # 账号密码类错误直接向上抛出。
                raise

            # 处理其余异常。
            except Exception as error:

                # 记录异常原因。
                last_error = str(error)

                # 打印验证码处理失败日志。
                self.ph.warning(self.ph.kv("验证码处理未通过", last_error[:120], "yellow"))

        # 重试耗尽后抛出登录失败异常。
        raise RuntimeError(f"{self.company_name} 登录失败：验证码重试耗尽（{last_error}）")

    # 定义验证码上下文获取方法。
    def get_captcha_context(self):

        """
        生成验证码键并获取验证码图片字节。

        :return: 含验证码图片与键的上下文字典。
        :rtype: dict
        """

        # 生成前端口径的验证码键。
        yzmkey = uuid.uuid4().hex

        # 请求验证码图片字节。
        image_bytes = self.post_binary("/user/verifyCode", {"yzmkey": yzmkey})

        # 返回验证码上下文。
        return {"image_bytes": image_bytes, "yzmkey": yzmkey}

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

    # 定义 JSON 登录与查询请求方法。
    def post_json(self, path, payload):

        """
        向接口根地址提交 JSON 请求并解析 JSON 响应。

        :param path: 接口相对路径。
        :type path: str
        :param payload: 请求体字典。
        :type payload: dict
        :return: 解析后的响应字典。
        :rtype: dict
        """

        # 构建请求头。
        headers = {"Content-Type": "application/json;charset=UTF-8"}

        # 判断已持有会话令牌。
        if self.session_id:

            # 写入会话令牌请求头。
            headers["SESSIONID"] = self.session_id

        # 提交 POST 请求。
        result = self.http.request("POST", self.api_root + path, headers=headers, data=self.encode_json_body(payload), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解析 JSON 响应文本。
        return self.parse_json_bytes(result.body)

    # 定义二进制响应请求方法。
    def post_binary(self, path, payload):

        """
        向接口根地址提交 JSON 请求并返回原始响应字节。

        :param path: 接口相对路径。
        :type path: str
        :param payload: 请求体字典。
        :type payload: dict
        :return: 响应原始字节流。
        :rtype: bytes
        """

        # 构建请求头。
        headers = {"Content-Type": "application/json;charset=UTF-8"}

        # 提交 POST 请求。
        result = self.http.request("POST", self.api_root + path, headers=headers, data=self.encode_json_body(payload), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 返回原始响应字节。
        return result.body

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

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的连锁视图配置。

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
        按连锁视图分页查询全部原始业务记录。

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

        # 导入日期时间模块。
        from datetime import datetime

        # 转换开始日期为当日零点的毫秒时间戳。
        start_milliseconds = int(datetime.strptime(resolved_start, "%Y-%m-%d").timestamp() * 1000)

        # 转换结束日期为当日末尾的毫秒时间戳。
        end_milliseconds = int(datetime.strptime(resolved_end, "%Y-%m-%d").replace(hour=23, minute=59, second=59).timestamp() * 1000)

        # 初始化汇总记录列表。
        rows = []

        # 初始化页码。
        page = 1

        # 循环拉取分页数据。
        while True:

            # 构建分页查询请求体。
            payload = {"page": page, "limit": self.page_size, "dataType": config["dataType"], "tableType": config["tableType"], "startTime": start_milliseconds, "endTime": end_milliseconds, "owernname": None, "goodscode": None, "dealerName": None, "purchaseName": None, "sellName": None, "name": None, "producer": None, "usertype": None}

            # 提交分页查询请求。
            response = self.post_json("/newData/getNewDataList", payload)

            # 判断响应非成功状态。
            if not isinstance(response, dict) or response.get("code") != 0:

                # 抛出查询响应异常。
                raise RuntimeError(f"{self.company_name} {data_type} 查询失败：{str(response)[:160]}")

            # 读取当前页记录。
            page_rows = response.get("list") or []

            # 判断当前页为空。
            if not page_rows:

                # 结束分页循环。
                break

            # 追加当前页记录。
            rows.extend(page_rows)

            # 打印分页进度日志。
            self.ph.success(self.ph.join(self.ph.kv("当前页解析完成", f"{len(page_rows)} 条", "green"), self.ph.kv("累计", f"{len(rows)} 条", "cyan"), self.ph.kv("总数", str(response.get("totals") or ""), "cyan")))

            # 判断已拉满总量。
            if response.get("totals") and len(rows) >= int(response["totals"]):

                # 结束分页循环。
                break

            # 页码递增。
            page += 1

        # 打印协议查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("查询视图", config["tableType"], "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan")))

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
