# -*- coding: utf-8 -*-
"""
保定康平医药销售有限公司数据港云商管理系统协议适配器。

本模块负责时空智友 DHERP 平台的 SHA256 表单登录、菜单程序定位、
db.select 命名 SQL 查询（一次全量返回、无分页参数）及原始字段 Excel 落地。
"""

# 导入哈希库用于密码摘要计算。
import hashlib

# 导入 JSON 编解码模块。
import json

# 导入操作系统接口模块。
import os

# 导入正则模块用于解析页面配置。
import re

# 导入 UUID 模块用于生成事务标识。
import uuid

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


# 定义数据类型与查询 SQL 配置。
DATA_TYPE_CONFIG = {
    "纯销流向": {"SQL": "uf_djmx_sql", "菜单关键词": "销售流向", "说明": "销售综合查询（单厂家）明细，一次全量返回"},
}


# 定义登录页路径常量。
LOGIN_PAGE_PATH = "/login.jsp"


# 定义平台页面字段中文标题映射。

# 标题来源为本平台表单页数据集 ds_djmx 与 ds_cgdjhz 的字段 cp 定义，
# 键统一为大写接口字段名，页面未定义的字段不走本映射。
PLATFORM_FIELD_TITLES = {
    "DATES": "日期",
    "BILLNO": "单据ID",
    "BILLSN": "序号",
    "ENTID": "企业ID",
    "GOODSID": "商品ID",
    "OWNERID": "货主ID",
    "PACKID": "商品包装ID",
    "LOCATID": "存货位置ID",
    "ANGLEID": "维度ID",
    "DEDRATE": "扣率",
    "WHID": "库房ID",
    "WHORGID": "库房对应机构ID",
    "OWNERNAME": "计划员",
    "WHORGNAME": "库存组织",
    "CLIENTID": "客户ID",
    "SALECLIENTID": "开票客户ID",
    "ONTIME": "时间",
    "BILLCODE": "单据编号",
    "GOODSCODE": "商品编号",
    "GOODSNAME": "商品名称",
    "GOODSSPEC": "商品规格",
    "MANUFACTURER": "生产厂家",
    "UNIT": "单位",
    "SUPPLYNAME": "供应商商名称",
    "CLIENTCODE": "客户编号",
    "BUSINESSNAME": "客户名称",
    "NUM": "数量",
    "TAXPRICE": "含税价",
    "TAXAMOUNT": "含税金额",
    "BATCHCODE": "批号",
    "PRODUCEDATE": "生产日期",
    "VALDATE": "有效期至",
    "APPROVALNO": "批准文号",
    "SALEMANNAME": "业务员",
    "KK_LJHSJE": "核算含税金额",
    "KK_ZDJE": "指导含税金额",
    "ZDTAXPRICE": "指导价",
    "ACTTAXPRICE": "裸价",
    "PRICE": "单价",
    "AMOUNT": "金额",
    "RATE": "税率",
    "TAX": "税额",
    "COSTAMT": "成本金额",
    "PROFIT": "毛利",
    "KK_HSPROFIT": "核算毛利",
    "KK_ZDPROFIT": "指导毛利",
    "KK_CGPROFIT": "采购毛利",
    "ACTPRICE": "考核采购单价",
    "ACTPROFIT": "考核毛利",
    "CAOZYNAME": "开票员",
    "ORGNAME": "机构名称",
    "REMARK": "备注",
    "MEAS": "计量规格",
    "WHNAME": "库房名称",
    "LOCATNAME": "货位名称",
    "STERILCODE": "灭菌批号",
    "BASENUM": "基本数量",
    "KK_YWYTYPECO": "单据类型",
    "DEPARTMENT": "部门名称",
    "ADDRESS": "地址",
    "CONTRACTCODE": "合同号",
    "INVOICE": "发票号",
    "PAYTYPE": "付款方式",
    "DELIVERY": "送货方式",
}


# 定义登录提交路径常量。
LOGIN_SUBMIT_PATH = "/login"


# 定义主菜单框架页路径常量。
MENU_FRAME_PATH = "/workspace/menumdi.thtml"


# 定义 db.select 服务路径前缀常量。
DB_SELECT_PATH = "/formservice?service=db.select"


# 定义计算前端登录密码摘要函数。
def build_dherp_password(plain_password, salt):

    """
    按前端登录脚本口径计算密码摘要。

    前端算法为 SHA256($.md5(明文) + salt)，其中 MD5 为 32 位小写。

    :param plain_password: 明文密码。
    :type plain_password: str
    :param salt: 登录页下发的 salt 隐藏字段值。
    :type salt: str
    :return: SHA256 摘要十六进制文本。
    :rtype: str
    """

    # 计算明文密码的小写 MD5 摘要。
    md5_digest = hashlib.md5(plain_password.encode("utf-8")).hexdigest()

    # 拼接盐值后计算 SHA256 摘要。
    return hashlib.sha256((md5_digest + salt).encode("utf-8")).hexdigest()


# 定义保定康平 DHERP 平台适配器。
class BdkpPlatform(BasePlatform):

    """
    保定康平医药销售有限公司数据港云商管理系统协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 保定康平平台适配器实例。
    :rtype: BdkpPlatform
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
        self.query_timeout_seconds = int(account.get("查询超时秒", 180))

        # 初始化带 Cookie 管理的协议客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化登录状态标识。
        self.logged_in = False

        # 初始化登录账号名称。
        self.login_name = ""

        # 初始化登录用户上下文字典。
        self.user_context = {}

        # 初始化表单查询上下文字典。
        self.form_context = {}

        # 初始化最近一次查询的字段定义列表。
        self.last_fields = []

    # 定义登录页 salt 提取方法。
    def fetch_login_salt(self):

        """
        请求登录页并提取 salt 隐藏字段值。

        :return: 登录页下发的 salt 值。
        :rtype: str
        """

        # 请求登录页。
        result = self.http.get(self.base_url + LOGIN_PAGE_PATH)

        # 校验登录页响应状态。
        if result.status_code != 200:

            # 抛出登录页访问异常。
            raise RuntimeError(f"{self.company_name} 登录页访问失败：HTTP {result.status_code}")

        # 解码登录页文本。
        page_text = result.body.decode("utf-8", "replace")

        # 提取 salt 隐藏字段值。
        salt_match = re.search(r'name="salt"[^>]*value="([^"]+)"', page_text)

        # 校验 salt 字段存在。
        if not salt_match:

            # 抛出 salt 缺失异常。
            raise RuntimeError(f"{self.company_name} 登录页未返回 salt 字段")

        # 返回 salt 值。
        return salt_match.group(1)

    # 定义平台字段标题解析方法。
    def resolve_field_display_title(self, field_name):

        """
        按页面标题、集中映射、原始字段名的顺序解析字段展示标题。

        :param field_name: 接口返回的字段名。
        :type field_name: str
        :return: 字段展示标题。
        :rtype: str
        """

        # 优先取平台页面字段定义的中文标题。
        page_title = PLATFORM_FIELD_TITLES.get(field_name.upper())

        # 页面标题存在时直接返回。
        if page_title:

            # 返回页面标题。
            return page_title

        # 走集中字段中文标题映射兜底。
        return resolve_field_title(field_name, field_name)

    # 定义平台登录方法。
    def login(self):

        """
        完成 SHA256 表单登录并解析菜单与表单上下文。

        登录链路：登录页取 salt -> 表单登录 -> check.jsp 会话激活 ->
        主菜单页解析用户上下文与菜单树 -> 表单页解析查询参数上下文。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段标题。
        self.ph.section("DHERP数据港云商登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 读取登录账号与密码。
        login_name = self.clean_login_name()
        login_password = self.clean_login_password()

        # 请求登录页提取 salt。
        salt = self.fetch_login_salt()

        # 按前端口径计算密码摘要。
        password_digest = build_dherp_password(login_password, salt)

        # 组装登录表单（字段与页面隐藏域保持一致）。
        login_form = {
            "pid": "",
            "op": "verify|login",
            "salt": salt,
            "valkey": "",
            "targetpage": "",
            "errorpage": "login.jsp?login=",
            "mark": "",
            "tzo": "480",
            "username": login_name,
            "password": password_digest,
        }

        # 提交登录请求并禁止自动跟随重定向（302 视为正常登录响应处理）。
        login_result = self.http.request("POST", self.base_url + LOGIN_SUBMIT_PATH, headers=self.http.browser_headers(self.base_url + LOGIN_PAGE_PATH), data=self.encode_form_body(login_form), timeout=self.query_timeout_seconds, follow_redirects=False, allow_http_error=True)

        # 校验登录响应与跳转地址。
        location = str((login_result.headers or {}).get("Location", ""))
        if login_result.status_code != 302 or "check.jsp" not in location:

            # 抛出不含凭据的登录失败异常。
            raise RuntimeError(f"{self.company_name} 登录失败：HTTP {login_result.status_code}")

        # 跟随 check.jsp 完成会话激活。
        self.http.get(location, referer=self.base_url + LOGIN_PAGE_PATH)

        # 打开主菜单框架页并解析用户上下文。
        self.resolve_user_context()

        # 打开表单页解析查询上下文。
        self.resolve_form_context()

        # 标记当前协议会话已登录。
        self.logged_in = True

        # 读取登录企业名称。
        org_name = str(self.user_context.get("orgname", ""))

        # 打印登录成功日志。
        self.ph.success(self.ph.join(self.ph.kv("登录状态", "成功", "green"), self.ph.kv("登录企业", org_name or "-", "cyan"), self.ph.kv("账号", login_name, "cyan")))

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

        # 导入 URL 编码模块。
        import urllib.parse

        # 返回表单编码字节流。
        return urllib.parse.urlencode(payload).encode("utf-8")

    # 定义用户上下文解析方法。
    def resolve_user_context(self):

        """
        从主菜单页解析用户上下文与销售流向查询菜单程序标识。

        :return: None。
        :rtype: None
        """

        # 请求主菜单框架页。
        menu_result = self.http.get(self.base_url + MENU_FRAME_PATH, referer=self.base_url + "/")

        # 校验主菜单页响应状态。
        if menu_result.status_code != 200:

            # 抛出主菜单页访问异常。
            raise RuntimeError(f"{self.company_name} 主菜单页访问失败：HTTP {menu_result.status_code}")

        # 解码主菜单页文本。
        page_text = menu_result.body.decode("utf-8", "replace")

        # 提取用户上下文 JSON。
        context_match = re.search(r'race_config\.userContext = (\{.*?\})\s*\n', page_text)

        # 校验用户上下文存在。
        if not context_match:

            # 抛出用户上下文缺失异常。
            raise RuntimeError(f"{self.company_name} 主菜单页未返回用户上下文，登录态可能失效")

        # 保存用户上下文字典。
        self.user_context = json.loads(context_match.group(1))

        # 提取菜单树 JSON。
        trees_match = re.search(r'race_config\.trees = (\[.*?\]);', page_text, re.S)

        # 校验菜单树存在。
        if not trees_match:

            # 抛出菜单树缺失异常。
            raise RuntimeError(f"{self.company_name} 主菜单页未返回菜单树")

        # 解析菜单树数据。
        trees = json.loads(trees_match.group(1))

        # 初始化程序标识为空。
        program_id = ""

        # 遍历菜单树匹配销售流向查询菜单。
        for node in trees:

            # 判断菜单名称包含关键词。
            if node.get("name") and node.get("actions") == "all" and "销售流向" in str(node.get("description", "")):

                # 保存菜单程序标识。
                program_id = str(node.get("name", ""))

                # 结束菜单遍历。
                break

        # 校验菜单程序标识存在。
        if not program_id:

            # 抛出菜单缺失异常。
            raise RuntimeError(f"{self.company_name} 菜单树中未找到销售流向查询（单厂家）菜单")

        # 保存登录账号名称。
        self.login_name = str(self.user_context.get("username", ""))

        # 保存程序标识到表单上下文。
        self.form_context["progid"] = program_id

        # 打印用户上下文解析结果。
        self.ph.success(self.ph.join(self.ph.kv("登录企业", str(self.user_context.get("orgname", "")), "cyan"), self.ph.kv("查询程序", program_id, "green")))

    # 定义表单上下文解析方法。
    def resolve_form_context(self):

        """
        打开销售流向查询表单页并解析查询所需上下文参数。

        :return: None。
        :rtype: None
        """

        # 读取菜单程序标识。
        program_id = self.form_context["progid"]

        # 请求表单页。
        form_result = self.http.get(self.base_url + "/" + program_id + ".prog?_tm=workspace.frame", referer=self.base_url + MENU_FRAME_PATH)

        # 校验表单页响应状态。
        if form_result.status_code != 200:

            # 抛出表单页访问异常。
            raise RuntimeError(f"{self.company_name} 表单页访问失败：HTTP {form_result.status_code}")

        # 解码表单页文本。
        page_text = form_result.body.decode("utf-8", "replace")

        # 提取表单定义参数 JSON。
        params_match = re.search(r'form\.parameters = (\{.*?\});', page_text, re.S)

        # 校验表单参数存在。
        if not params_match:

            # 抛出表单参数缺失异常。
            raise RuntimeError(f"{self.company_name} 表单页未返回查询参数定义")

        # 解析表单参数字典。
        form_parameters = json.loads(params_match.group(1))

        # 提取表单标识。
        form_match = re.search(r'new Form\("([^"]+)"', page_text)

        # 保存表单上下文参数。
        self.form_context["formid"] = form_match.group(1) if form_match else ""
        self.form_context["moduleid"] = str(form_parameters.get("moduleid", ""))
        self.form_context["action"] = str(form_parameters.get("action", "new"))

        # 校验表单上下文完整性。
        if not self.form_context["formid"] or not self.form_context["moduleid"]:

            # 抛出表单上下文缺失异常。
            raise RuntimeError(f"{self.company_name} 表单页参数解析不完整")

    # 定义 db.select 服务请求方法。
    def db_select(self, sql_name, variables):

        """
        调用 Artery 平台 db.select 服务执行命名 SQL 查询。

        :param sql_name: 服务端命名 SQL 标识。
        :type sql_name: str
        :param variables: SQL 变量字典。
        :type variables: dict
        :return: 解析后的数据对象（含 fields 与 values）。
        :rtype: dict
        """

        # 按 Form.updateServicePrefix 口径组装表单上下文前缀。
        prefix = (
            "&_tranid=" + uuid.uuid4().hex
            + "&_moduleid=" + self.form_context.get("moduleid", "")
            + "&_action=" + self.form_context.get("action", "new")
            + "&_formid=" + self.form_context.get("formid", "")
            + "&_langid=" + str(self.user_context.get("locale", "zh_CN"))
            + "&_progid=" + self.form_context.get("progid", "")
        )

        # 组装 db.select 服务请求地址。
        request_url = self.base_url + DB_SELECT_PATH + prefix

        # 组装 JSON 请求体。
        request_body = json.dumps({"sql": sql_name, "variables": variables}, ensure_ascii=False).encode("utf-8")

        # 构建表单请求头。
        request_headers = self.http.browser_headers(self.base_url + "/" + self.form_context.get("progid", "") + ".prog?_tm=workspace.frame")
        request_headers["Content-Type"] = "text/xml;charset=UTF-8"
        request_headers["X-Requested-With"] = "XMLHttpRequest"

        # 提交查询请求。
        result = self.http.request("POST", request_url, headers=request_headers, data=request_body, timeout=self.query_timeout_seconds)

        # 解码响应文本。
        response_text = result.body.decode("utf-8", "replace")

        # 提取对象包装的数据段。
        object_match = re.search(r"<object>(\{.*\})</object>", response_text, re.S)

        # 处理服务端错误响应。
        if not object_match:

            # 提取错误消息节点。
            error_match = re.search(r"<errmsg>(.*?)</errmsg>", response_text, re.S)

            # 抛出带错误内容的查询异常。
            raise RuntimeError(f"{self.company_name} db.select 查询失败：{(error_match.group(1) if error_match else response_text[:160])}")

        # 解析数据 JSON。
        return json.loads(object_match.group(1))

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的查询 SQL 配置。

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
        按命名 SQL 查询全部原始业务记录。

        平台 db.select 协议不携带分页参数，服务端按账号权限一次返回
        全量明细（2026-12-24 实测三年范围 30 行一次返回无截断）。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表（键为接口字段名，重复字段带序号后缀）。
        :rtype: list[dict]
        """

        # 确保当前会话已经登录。
        self.ensure_login()

        # 解析协议配置。
        config = self.resolve_config(data_type)

        # 打印数据类型查询分隔线。
        self.print_query_section(data_type, start_date or "", end_date or "")

        # 解析查询日期。
        resolved_start, resolved_end = self.resolve_query_dates(start_date, end_date)

        # 组装查询变量（口径与页面 uf_query 一致，服务端按账号权限过滤）。
        variables = {
            "StartDate": resolved_start,
            "EndDate": resolved_end,
            "goodsid": "",
            "staffid": str(self.user_context.get("staffid", "")),
            "manufacturer": "",
            "kk_goods": "",
            "kk_manu": "",
        }

        # 提交命名 SQL 查询。
        data_object = self.db_select(config["SQL"], variables)

        # 读取字段定义与数据行。
        fields = [str(item) for item in data_object.get("fields", [])]
        values = data_object.get("values", [])

        # 校验字段定义存在。
        if not fields:

            # 抛出字段缺失异常。
            raise RuntimeError(f"{self.company_name} {data_type} 查询返回字段定义缺失")

        # 构建字段唯一键列表（重复字段名追加序号后缀）。
        unique_keys = []
        seen_names = {}

        # 遍历字段定义生成唯一键。
        for field_name in fields:

            # 判断字段名首次出现。
            if field_name not in seen_names:

                # 登记字段出现次数。
                seen_names[field_name] = 1

                # 使用原始字段名作为键。
                unique_keys.append(field_name)

                # 处理后续重复字段。
                continue

            # 累计字段出现次数。
            seen_names[field_name] += 1

            # 追加带序号后缀的唯一键。
            unique_keys.append(f"{field_name}#{seen_names[field_name]}")

        # 保存字段定义供 Excel 落地使用。
        self.last_fields = fields

        # 转换数据行为字典列表。
        rows = []

        # 遍历数据行按位置组装字典。
        for row_values in values:

            # 构建当前行字典。
            row_dict = {}

            # 遍历唯一键按位置取值。
            for index, key in enumerate(unique_keys):

                # 读取位置数值并处理越界。
                row_dict[key] = row_values[index] if index < len(row_values) else ""

            # 追加当前行记录。
            rows.append(row_dict)

        # 打印查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("查询端点", "/formservice?service=db.select", "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(fields), "cyan")))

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

        # 导入 Excel 工作簿对象。
        from openpyxl import Workbook

        # 导入列宽工具函数。
        from openpyxl.utils import get_column_letter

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

        # 删除已有同名文件。
        self.remove_existing_file(output_path)

        # 构建唯一字段键列表（与查询结果的字典键一致）。
        unique_keys = []
        seen_names = {}

        # 遍历字段定义生成唯一键。
        for field_name in self.last_fields:

            # 判断字段名首次出现。
            if field_name not in seen_names:

                # 登记字段出现次数。
                seen_names[field_name] = 1

                # 使用原始字段名作为键。
                unique_keys.append(field_name)

                # 处理后续重复字段。
                continue

            # 累计字段出现次数。
            seen_names[field_name] += 1

            # 追加带序号后缀的唯一键。
            unique_keys.append(f"{field_name}#{seen_names[field_name]}")

        # 创建 Excel 工作簿。
        workbook = Workbook()

        # 获取默认工作表。
        worksheet = workbook.active

        # 设置工作表名称。
        worksheet.title = data_type[:31]

        # 写入表头行（按页面标题、集中映射、原始字段名的顺序解析）。
        worksheet.append([self.resolve_field_display_title(field_name) for field_name in self.last_fields])

        # 遍历记录按字段顺序写入数据行。
        for row in rows:

            # 按唯一键顺序组装当前行数据。
            worksheet.append([row.get(key, "") for key in unique_keys])

        # 遍历全部导出列设置列宽。
        for column_index in range(1, len(self.last_fields) + 1):

            # 读取当前列字母。
            column_letter = get_column_letter(column_index)

            # 设置当前列宽。
            worksheet.column_dimensions[column_letter].width = 16

        # 冻结表头行。
        worksheet.freeze_panes = "A2"

        # 启用自动筛选。
        worksheet.auto_filter.ref = worksheet.dimensions

        # 保存 Excel 文件。
        workbook.save(output_path)

        # 关闭工作簿句柄。
        workbook.close()

        # 应用项目统一 Excel 视觉样式。
        apply_standard_excel_style(output_path)

        # 打印 Excel 落地结果摘要。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(self.last_fields), "cyan")))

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
