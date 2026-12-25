# -*- coding: utf-8 -*-
"""
河南平煤神马医药供应商门户协议适配器。

本模块负责河南平煤神马医药有限公司英克 INCA 供应商网络服务平台（Tomcat JSP）
的登录、购进/纯销流向分页查询、库存快照查询及原始字段 Excel 落地。
"""

# 导入操作系统路径模块。
import os

# 导入 HTML 解析器基类。
from html.parser import HTMLParser

# 导入随机数模块。
import random

# 导入正则表达式模块。
import re

# 导入地址编码函数。
from urllib.parse import urlencode

# 导入日期时间模块。
from datetime import datetime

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


# 定义数据类型与查询端点、表格容器及日期条件的映射配置。
DATA_TYPE_CONFIG = {
    "购进流向": {"查询端点": "stockDetailsQty.action", "表格容器": "stockdetailstbody", "需要日期": True},
    "纯销流向": {"查询端点": "flowQuery.action", "表格容器": "supplytable", "需要日期": True},
    "库存": {"查询端点": "supplyDetailsQty.action", "表格容器": "supplytable", "需要日期": False},
}

# 定义每页条数配置（服务端实测接受 1000，已按生产验证值留余量）。
PAGE_SIZE = 1000

# 定义分页循环的保护上限页数。
MAX_PAGE_GUARD = 200


# 定义英克平台页面表格解析器。
class IncaPageParser(HTMLParser):

    """
    解析英克平台响应页面中目标表格的表头与数据行。

    :param tbody_id: 目标数据行容器的 id 属性值。
    :type tbody_id: str
    :return: 英克平台页面表格解析器实例。
    :rtype: IncaPageParser
    """

    # 定义解析器初始化方法。
    def __init__(self, tbody_id):

        """
        初始化表头、数据行与解析状态。

        :param tbody_id: 目标数据行容器的 id 属性值。
        :type tbody_id: str
        :return: None。
        :rtype: None
        """

        # 调用父类初始化逻辑。
        super().__init__()

        # 保存目标数据行容器 id。
        self.tbody_id = tbody_id

        # 初始化表头单元格集合。
        self.headers = []

        # 初始化数据行集合。
        self.rows = []

        # 初始化当前行单元格集合。
        self.cells = []

        # 初始化当前单元格文本缓冲。
        self.text_parts = []

        # 标记当前是否处于表头区域内。
        self.in_thead = False

        # 标记当前是否处于目标数据行容器内。
        self.in_tbody = False

        # 标记当前是否处于表头或数据单元格内。
        self.in_cell = False

    # 定义开始标签处理方法。
    def handle_starttag(self, tag, attrs):

        """
        捕获表头区、数据容器、行与单元格的开始标签。

        :param tag: 标签名。
        :type tag: str
        :param attrs: 标签属性列表。
        :type attrs: list[tuple[str, str | None]]
        :return: None。
        :rtype: None
        """

        # 判断进入表头区域。
        if tag == "thead":
            self.in_thead = True

            # 结束处理。
            return

        # 判断进入目标数据行容器。
        if tag == "tbody":
            attr_dict = dict(attrs)
            self.in_tbody = attr_dict.get("id", "").strip() == self.tbody_id

            # 结束处理。
            return

        # 判断进入表头单元格。
        if tag == "th" and self.in_thead:
            self.in_cell = True
            self.text_parts = []

            # 结束处理。
            return

        # 判断进入数据单元格。
        if tag == "td" and self.in_tbody:
            self.in_cell = True
            self.text_parts = []

            # 结束处理。
            return

        # 判断进入表格行。
        if tag == "tr" and self.in_tbody:
            self.cells = []

    # 定义结束标签处理方法。
    def handle_endtag(self, tag):

        """
        捕获单元格、行与区域的结束标签并装配数据。

        :param tag: 标签名。
        :type tag: str
        :return: None。
        :rtype: None
        """

        # 判断退出单元格。
        if tag in ("th", "td") and self.in_cell:
            self.in_cell = False

            # 判断当前处于表头区域时装配表头。
            if self.in_thead:
                self.headers.append("".join(self.text_parts).strip())

            # 判断当前处于数据容器时装配数据单元格。
            elif self.in_tbody:
                self.cells.append("".join(self.text_parts).strip())

            # 结束处理。
            return

        # 判断退出表格行。
        if tag == "tr" and self.in_tbody and self.cells:
            self.rows.append(self.cells)
            self.cells = []

            # 结束处理。
            return

        # 判断退出表头区域。
        if tag == "thead" and self.in_thead:
            self.in_thead = False

            # 结束处理。
            return

        # 判断退出数据行容器。
        if tag == "tbody" and self.in_tbody:
            self.in_tbody = False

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


# 定义河南平煤神马医药供应商门户平台适配器。
class PmsmyyPlatform(BasePlatform):

    """
    河南平煤神马医药供应商门户协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 河南平煤神马医药平台适配器实例。
    :rtype: PmsmyyPlatform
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

        # 读取站点根地址。
        self.base_url = str(account.get("接口根地址", "")).rstrip("/")

        # 读取查询请求超时时间。
        self.query_timeout_seconds = int(account.get("查询超时秒", 180))

        # 初始化带 Cookie 管理的协议客户端。
        self.http = ProtocolHttpClient(self.base_url)

        # 初始化登录状态标识。
        self.logged_in = False

        # 初始化最近一次解析的页面原始表头。
        self.last_headers = []

    # 定义平台登录方法。
    def login(self):

        """
        完成登录页会话建立、角色解析与验证码登录。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("平煤神马供应商门户登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 访问登录页建立 JSP 会话。
        self.http.get(f"{self.base_url}/ns_web/login.jsp", referer=f"{self.base_url}/ns_web/login.jsp")

        # 读取登录账号。
        login_name = self.clean_login_name()

        # 请求角色初始化接口解析当前账号可选角色。
        role_id = self.resolve_login_role(login_name)

        # 生成前端同源的明文验证码（服务端仅比对 captcha 与 sourcecode 一致性）。
        captcha_text = self.generate_captcha_text()

        # 构建登录表单字段（本商业为无密码登录，密码留空提交）。
        payload = {
            "employeeid": login_name,
            "webpass": self.clean_login_password(),
            "role": role_id,
            "captcha": captcha_text,
            "sourcecode": captcha_text,
        }

        # 构建登录请求头并补全表单类型与来源站点字段。
        headers = self.http.browser_headers(f"{self.base_url}/ns_web/login.jsp")
        headers["Content-Type"] = "application/x-www-form-urlencoded"
        headers["Origin"] = self.base_url

        # 提交登录表单（成功响应为跳转 index.action 的脚本）。
        result = self.http.request("POST", f"{self.base_url}/ns_web/login.action", headers=headers, data=urlencode(payload).encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

        # 解码登录响应文本。
        response_text = result.body.decode("utf-8", "replace")

        # 校验登录响应包含主页面跳转脚本。
        self.validate_login_response(response_text)

        # 复查登录后会话在主框架页的有效性。
        self.ensure_session_valid()

        # 标记当前协议会话已登录。
        self.logged_in = True

        # 打印不含敏感值的登录成功日志。
        self.ph.success(self.ph.kv("登录状态", "成功", "green"))

        # 返回不含敏感字段的登录结果。
        return {"登录状态": "成功"}

    # 定义登录角色解析方法。
    def resolve_login_role(self, login_name):

        """
        请求角色初始化接口并解析首个可选角色编号。

        :param login_name: 登录账号。
        :type login_name: str
        :return: 角色编号。
        :rtype: str
        """

        # 请求角色初始化接口（服务端按 userName 返回该账号可选角色）。
        result = self.http.get(f"{self.base_url}/ns_web/initlogin.action?userName={login_name}", referer=f"{self.base_url}/ns_web/login.jsp")

        # 解码角色选项文本。
        options_text = result.body.decode("utf-8", "replace")

        # 解析首个角色选项的编号。
        match = re.search(r'<option[^>]*value="([^"]*)"', options_text)

        # 判断角色选项缺失。
        if not match:

            # 抛出角色解析失败异常。
            raise RuntimeError(f"{self.company_name} 登录角色解析失败：账号 {login_name} 未返回可用角色")

        # 返回解析出的角色编号。
        return match.group(1).strip()

    # 定义明文验证码生成方法。
    def generate_captcha_text(self):

        """
        生成与前端 createCode 同源的 4 位字母数字验证码。

        :return: 验证码明文。
        :rtype: str
        """

        # 定义与前端一致的候选字符集。
        charset = "0123456789abcdefghijklmnopqrstuvwxyzABCDEFGHIJKLMNOPQRSTUVWXYZ"

        # 随机取 4 个字符拼装验证码明文。
        return "".join(random.choice(charset) for _ in range(4))

    # 定义登录响应校验方法。
    def validate_login_response(self, response_text):

        """
        校验登录响应包含主页面跳转脚本。

        :param response_text: 登录响应文本。
        :type response_text: str
        :return: None。
        :rtype: None
        """

        # 判断响应包含主页面跳转脚本。
        if "index.action" in response_text:

            # 登录成功时结束校验。
            return

        # 提取响应中的告警脚本文本作为失败原因。
        alert_match = re.search(r"alert\('([^']*)'\)", response_text)

        # 读取失败原因文本。
        message = alert_match.group(1) if alert_match else "响应未包含主页面跳转"

        # 抛出不含凭据的登录失败异常。
        raise RuntimeError(f"{self.company_name} 登录失败：{message}")

    # 定义会话有效性复查方法。
    def ensure_session_valid(self):

        """
        复查当前会话访问主框架页仍处于登录态。

        :return: None。
        :rtype: None
        """

        # 访问主框架页确认会话有效。
        result = self.http.get(f"{self.base_url}/ns_web/index.action", referer=f"{self.base_url}/ns_web/login.jsp")

        # 解码主框架页文本。
        page_text = result.body.decode("utf-8", "replace")

        # 判断主框架页退回登录页。
        if "login.action" in page_text and "indexdata" not in page_text:

            # 抛出会话无效异常。
            raise RuntimeError(f"{self.company_name} 登录后会话无效，主框架页要求重新登录")

    # 定义协议配置解析方法。
    def resolve_config(self, data_type):

        """
        读取数据类型的协议端点与表格容器配置。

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

        # 打印查询阶段分隔线。
        self.print_query_section(data_type, start_date, end_date)

        # 解析协议配置。
        config = self.resolve_config(data_type)

        # 构建基础查询端点地址。
        endpoint_url = f"{self.base_url}/ns_web/{config['查询端点']}"

        # 解析查询日期。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(start_date, end_date, config["需要日期"])

        # 初始化全部原始记录集合。
        all_rows = []

        # 初始化累计行数与当前页码。
        total_count, current_page = 0, 1

        # 按页循环拉取直至覆盖服务端总数。
        while current_page <= MAX_PAGE_GUARD:

            # 构建当前页查询表单。
            payload = self.build_query_payload(data_type, resolved_start_date, resolved_end_date, current_page)

            # 构建查询请求头。
            headers = self.http.browser_headers(endpoint_url)
            headers["Content-Type"] = "application/x-www-form-urlencoded"
            headers["Origin"] = self.base_url

            # 提交当前页查询请求。
            result = self.http.request("POST", endpoint_url, headers=headers, data=urlencode(payload).encode("utf-8"), timeout=self.query_timeout_seconds, allow_http_error=True)

            # 解码查询响应页面。
            page_text = result.body.decode("utf-8", "replace")

            # 判断业务页会话已失效。
            self.ensure_page_logged_in(page_text)

            # 解析页面表格。
            table_headers, table_rows = self.parse_page_table(page_text, config["表格容器"])

            # 判断表头缺失。
            if not table_headers:

                # 抛出查询响应异常。
                raise RuntimeError(f"{self.company_name} {data_type} 查询响应未包含数据表格")

            # 保存页面原始表头供空结果时保持字段契约。
            self.last_headers = table_headers

            # 校验当前页数据行列数与表头一致。
            mismatched_rows = [row_index for row_index, cells in enumerate(table_rows, start=1) if len(cells) != len(table_headers)]

            # 判断存在行列数不一致的差异行时停止交付。
            if mismatched_rows:

                # 抛出带差异行序号的异常以阻断字段截断。
                raise RuntimeError(f"{self.company_name} {data_type} 第 {current_page} 页存在行列数不一致差异行：行序 {mismatched_rows[:10]}（表头 {len(table_headers)} 列）")

            # 读取服务端声明的总条数。
            total_count = self.parse_total_count(page_text)

            # 累计当前页原始记录。
            all_rows.extend(dict(zip(table_headers, cells)) for cells in table_rows)

            # 打印当前页抓取进度摘要。
            self.ph.success(self.ph.join(self.ph.kv("查询端点", config["查询端点"], "green"), self.ph.kv("页码", f"{current_page}", "cyan"), self.ph.kv("本页行数", f"{len(table_rows)} 条", "cyan"), self.ph.kv("累计行数", f"{len(all_rows)} 条", "cyan"), self.ph.kv("服务端总数", f"{total_count} 条", "cyan")))

            # 判断已取满服务端总数或本页无数据时结束分页。
            if total_count and len(all_rows) >= total_count:

                # 达到终止条件时结束循环。
                break

            # 判断本页无数据时结束分页防止死循环。
            if not table_rows:

                # 本页无数据时结束循环。
                break

            # 递增页码继续拉取。
            current_page += 1

        # 打印查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type}记录数", f"{len(all_rows)} 条", "green"), self.ph.kv("字段数", len(self.last_headers), "cyan")))

        # 返回全部原始记录列表。
        return all_rows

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

        # 解析协议配置获取日期需求标记。
        config = self.resolve_config(data_type)

        # 解析查询日期。
        resolved_start_date, resolved_end_date = self.resolve_query_dates(start_date, end_date, config["需要日期"])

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

    # 定义查询表单构建方法。
    def build_query_payload(self, data_type, start_date, end_date, page):

        """
        按数据类型构建与页面提交一致的查询表单。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str
        :param end_date: 查询结束日期。
        :type end_date: str
        :param page: 当前页码。
        :type page: int
        :return: 查询表单字段字典。
        :rtype: dict
        """

        # 初始化公共分页与检索字段。
        payload = {"goodsmsg": "", "hidegoodsmsg": "", "pageSize": str(PAGE_SIZE), "page": str(page)}

        # 判断当前数据类型为购进流向。
        if data_type == "购进流向":

            # 启用业务日期范围条件并补全购进页全部表单字段。
            payload.update({"checkbox": "shijian", "condition": "shijianfanwei", "startdate": start_date, "enddate": end_date, "startgoodsid": "", "endgoodsid": "", "startgoodsname": "", "endgoodsname": "", "startsupplyername": "", "endsupplyername": "", "startlotno": "", "endlotno": "", "sutypeid": "", "usestatus": ""})

            # 返回购进查询表单。
            return payload

        # 判断当前数据类型为纯销流向。
        if data_type == "纯销流向":

            # 启用业务日期范围条件并补全纯销页全部表单字段。
            payload.update({"checkbox": "shijian", "condition": "shijianfanwei", "startdate": start_date, "enddate": end_date, "supplymsg": "", "startcustomid": "", "startcustomname": "", "startgoodsid": "", "startgoodsname": "", "startgoodsqty": "", "endgoodsqty": "", "startlotno": ""})

            # 返回纯销查询表单。
            return payload

        # 库存快照无日期条件，按页面提交携带全部条件默认值。
        payload.update({"condition": ["hpdengy", "tymdengy", "cjdengy", "phdengy", "zllj"], "startgoodsid": "", "endgoodsid": "", "startgoodsname": "", "endgoodsname": "", "startfactoryname": "", "endfactoryname": "", "startlotno": "", "endlotno": "", "qualitystatus": ""})

        # 返回库存查询表单。
        return payload

    # 定义查询日期解析方法。
    def resolve_query_dates(self, start_date, end_date, required):

        """
        解析查询日期并在流向类型下校验日期范围。

        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :param required: 当前数据类型是否需要日期条件。
        :type required: bool
        :return: 补零格式的开始日期和结束日期。
        :rtype: tuple[str, str]
        """

        # 读取当前日期文本作为默认值。
        today_text = datetime.now().strftime("%Y-%m-%d")

        # 解析开始日期。
        resolved_start_date = str(start_date or today_text)

        # 解析结束日期。
        resolved_end_date = str(end_date or today_text)

        # 判断当前数据类型需要日期条件。
        if required:

            # 校验日期范围顺序。
            self.validate_query_range(resolved_start_date, resolved_end_date)

        # 返回解析后的日期范围。
        return resolved_start_date, resolved_end_date

    # 定义会话失效检查方法。
    def ensure_page_logged_in(self, page_text):

        """
        校验查询响应页面未退回登录表单。

        :param page_text: 查询响应页面文本。
        :type page_text: str
        :return: None。
        :rtype: None
        """

        # 判断响应页面为登录页。
        if 'action="login.action"' in page_text or 'name="employeeid"' in page_text:

            # 抛出会话失效异常。
            raise RuntimeError(f"{self.company_name} 会话已失效，查询页要求重新登录")

    # 定义页面表格解析方法。
    def parse_page_table(self, page_text, tbody_id):

        """
        解析响应页面中目标表格的表头与数据行。

        :param page_text: 响应 HTML 文本。
        :type page_text: str
        :param tbody_id: 目标数据行容器的 id 属性值。
        :type tbody_id: str
        :return: 表头列表和数据行集合。
        :rtype: tuple[list[str], list[list[str]]]
        """

        # 构建页面表格解析器。
        parser = IncaPageParser(tbody_id)

        # 解析页面。
        parser.feed(page_text)

        # 关闭解析器。
        parser.close()

        # 返回表头与数据行。
        return parser.headers, parser.rows

    # 定义总条数解析方法。
    def parse_total_count(self, page_text):

        """
        从分页区域解析服务端声明的总条数。

        :param page_text: 响应 HTML 文本。
        :type page_text: str
        :return: 总条数（解析失败时返回 0）。
        :rtype: int
        """

        # 匹配分页区域的总条数文本。
        match = re.search(r"共<span>\s*(\d+)\s*</span>\s*条", page_text)

        # 判断匹配失败。
        if not match:

            # 返回 0 表示未知总数。
            return 0

        # 返回解析后的总条数。
        return int(match.group(1))
