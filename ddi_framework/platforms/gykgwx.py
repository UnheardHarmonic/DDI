# -*- coding: utf-8 -*-
"""
国药控股无锡数据查询系统平台协议适配器。

本模块负责国药控股无锡有限公司供应商数据查询系统（61.177.117.158:9098，
ASP.NET WebForms 全页回传）的图形验证码登录、供应商品种流向分页查询、
供应商品种库存快照读取与原始字段 Excel 落地。

平台特征：IIS/ASP.NET 4.0 站点，登录页通过 __VIEWSTATE/__EVENTVALIDATION
整页回传（loginButton 坐标回发），验证码为会话绑定的四位字母数字图片；
流向查询由 WebGXLS.aspx 的 searchButton 回发提交日期范围，服务端以
GridView 服务端分页返回（每页固定 10 行，请求无每页条数参数），翻页通过
__EVENTTARGET=GridViewEh 与 __EVENTARGUMENT=Page$N 逐页回传；库存由
DBKCList.aspx 页面直接渲染当前快照，无查询参数与分页。
当前接入商业：国药控股无锡有限公司。
"""

# 导入操作系统接口模块。
import os

# 导入正则表达式模块。
import re

# 导入 HTML 实体反转义函数。
from html import unescape

# 导入平台适配器基类。
from ddi_framework import BasePlatform

# 导入协议请求客户端。
from ddi_framework import ProtocolHttpClient

# 导入验证码识别器。
from ddi_framework import CaptchaSolver

# 导入日志打印器。
from ddi_framework import PrintHandler


# 定义登录页路径常量。
LOGIN_PAGE_PATH = "/"

# 定义验证码图片路径常量。
CAPTCHA_PAGE_PATH = "/admin/saveCode.ashx"

# 定义库存查询页路径常量（供应商品种库存）。
STOCK_PAGE_PATH = "/DBKCList.aspx"

# 定义流向查询页路径常量（供应商品种流向）。
FLOW_PAGE_PATH = "/WebGXLS.aspx"

# 定义登录页隐藏字段提取模式。
HIDDEN_FIELD_PATTERN = r'<input[^>]*type="hidden"[^>]*name="(__[^"]+)"[^>]*value="([^"]*)"'

# 定义数据表格定位模式。
GRID_TABLE_PATTERN = r'<table[^>]*id="GridViewEh"[^>]*>(.*?)</table>'

# 定义分页链接页码提取模式。
PAGER_PAGE_PATTERN = r"Page\$(\d+)"

# 定义服务端登录失败提示提取模式。
LOGIN_ALERT_PATTERN = r"alert\('([^']*)'\)"

# 定义账户凭据错误的服务端提示文本。
CREDENTIAL_ERROR_TEXT = "用户不存在或者密码错误"

# 定义验证码错误的服务端提示文本。
CAPTCHA_ERROR_TEXT = "验证码错误"

# 定义登录验证码最大识别尝试次数。
MAX_LOGIN_ATTEMPTS = 8

# 定义流向分页安全上限页数。
MAX_PAGES = 500

# 定义每页条数说明文本（GridView 服务端固定分页，请求无每页条数参数）。
PAGE_SIZE_TEXT = "10 行/页（服务端固定分页）"


# 定义国药控股无锡数据查询系统平台适配器。
class GykgwxPlatform(BasePlatform):

    """
    国药控股无锡数据查询系统平台协议适配器。

    :param company_name: 商业公司名称。
    :type company_name: str
    :param account: 商业账号配置。
    :type account: dict
    :param printer: 日志打印器。
    :type printer: PrintHandler | None
    :return: 国药控股无锡平台适配器实例。
    :rtype: GykgwxPlatform
    """

    # 定义平台支持的接入数据类型。
    SUPPORTED_TYPES = ["纯销流向", "库存"]

    # 定义流向类数据类型清单。
    FLOW_TYPES = ["纯销流向"]

    # 定义平台适配器初始化方法。
    def __init__(self, company_name, account, printer=None):

        """
        初始化站点地址、协议客户端与验证码识别器。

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

        # 初始化验证码识别器。
        self.captcha_solver = CaptchaSolver()

        # 初始化登录态标记。
        self.logged_in = False

        # 初始化最近一次查询解析的页面列标题序列。
        self.last_grid_headers = []

    # 定义数据类型校验方法。
    def validate_data_type(self, data_type):

        """
        校验数据类型存在于平台接入清单。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: None。
        :rtype: None
        """

        # 判断数据类型已配置。
        if data_type in self.SUPPORTED_TYPES:

            # 校验通过。
            return

        # 抛出未接入数据类型异常。
        raise NotImplementedError(f"{self.company_name} 平台暂未接入数据类型：{data_type}（该平台供应商侧仅提供供应商品种流向与供应商品种库存，无购进、配送页面）")

    # 定义日期区间要求判断方法。
    def requires_date_range(self, data_type):

        """
        判断当前数据类型是否要求传入日期区间。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 是否要求日期区间。
        :rtype: bool
        """

        # 返回流向类数据的日期区间要求。
        return data_type in self.FLOW_TYPES

    # 定义平台登录方法。
    def login(self):

        """
        完成登录页解析、验证码识别与整页回传登录。

        :return: 不含凭据的登录结果摘要。
        :rtype: dict
        """

        # 打印登录阶段分隔线。
        self.ph.section("国药无锡数据查询系统登录", self.ph.kv("商业", self.company_name, "cyan"))

        # 拉取登录页并解析隐藏字段。
        hidden_fields = self.fetch_login_hidden_fields()

        # 循环识别验证码并提交登录。
        for attempt_index in range(1, MAX_LOGIN_ATTEMPTS + 1):

            # 拉取会话绑定的图形验证码。
            captcha_image = self.http.request("GET", self.base_url + CAPTCHA_PAGE_PATH, headers=self.build_captcha_headers(), timeout=30).body

            # 识别验证码文本（四位字母数字混合，过滤符号后须满四位）。
            captcha_code = self.captcha_solver.solve_text_image(captcha_image, min_length=4)

            # 判断识别结果是否有效。
            if not captcha_code:

                # 记录识别失败并换码重试。
                self.ph.warning(self.ph.kv(f"验证码识别未通过（第 {attempt_index} 次）", "识别值不足四位", "yellow"))

                # 进入下一次验证码尝试。
                continue

            # 构建整页回传表单（登录按钮按图片坐标回发语义提交）。
            payload = dict(hidden_fields)

            # 写入账号、密码、验证码与登录按钮坐标。
            payload.update({"userNameTextBox": self.clean_login_name(), "userPassTextBox": self.clean_login_password(), "saveCodeTextBox": captcha_code, "loginButton.x": "11", "loginButton.y": "8"})

            # 提交登录回传（不跟随重定向以便观察跳转结果）。
            result = self.http.request("POST", self.base_url + LOGIN_PAGE_PATH, headers=self.build_login_headers(), data=self.build_form_body(payload), timeout=30, allow_http_error=True, follow_redirects=False)

            # 判断登录成功（服务端下发 302 跳转到库存首页）。
            if result.status_code == 302:

                # 访问库存首页完成会话升级。
                self.http.request("GET", self.base_url + STOCK_PAGE_PATH, headers=self.build_page_headers(), timeout=30)

                # 标记当前协议会话已登录。
                self.logged_in = True

                # 打印登录成功日志。
                self.ph.success(self.ph.join(self.ph.kv("登录状态", "成功", "green"), self.ph.kv("验证码通过", f"第 {attempt_index} 次", "cyan")))

                # 返回不含敏感字段的登录结果。
                return {"登录状态": "成功", "验证码尝试次数": attempt_index}

            # 解析服务端失败提示文本。
            alert_text = self.parse_alert_text(result.body.decode("utf-8", "replace"))

            # 判断账户凭据错误并直接终止登录。
            if CREDENTIAL_ERROR_TEXT in alert_text:

                # 抛出凭据异常（账密错误重试无意义）。
                raise RuntimeError(f"{self.company_name} 登录未通过：{alert_text}")

            # 记录验证码未通过原因并换码重试。
            self.ph.warning(self.ph.kv(f"登录未通过（第 {attempt_index} 次）", alert_text or f"HTTP {result.status_code}", "yellow"))

        # 抛出登录失败异常。
        raise RuntimeError(f"{self.company_name} 登录失败：验证码识别连续 {MAX_LOGIN_ATTEMPTS} 次未通过")

    # 定义登录页隐藏字段拉取方法。
    def fetch_login_hidden_fields(self):

        """
        拉取登录页并提取整页回传必需的隐藏字段。

        :return: 隐藏字段字典（__VIEWSTATE、__EVENTVALIDATION 等）。
        :rtype: dict
        """

        # 发起登录页请求。
        result = self.http.request("GET", self.base_url + LOGIN_PAGE_PATH, headers=self.build_page_headers(), timeout=30)

        # 提取隐藏字段集合。
        hidden_fields = self.extract_hidden_fields(result.body.decode("utf-8", "replace"))

        # 校验视图状态存在。
        if "__VIEWSTATE" not in hidden_fields:

            # 抛出登录页结构异常。
            raise RuntimeError(f"{self.company_name} 登录页未渲染 __VIEWSTATE，无法构造回传表单")

        # 返回隐藏字段字典。
        return hidden_fields

    # 定义页面隐藏字段提取方法。
    def extract_hidden_fields(self, page_text):

        """
        从页面 HTML 提取 ASP.NET 隐藏字段集合。

        :param page_text: 页面 HTML 文本。
        :type page_text: str
        :return: 隐藏字段字典。
        :rtype: dict
        """

        # 初始化字段字典。
        hidden_fields = {}

        # 遍历隐藏输入标签。
        for field_match in re.finditer(HIDDEN_FIELD_PATTERN, page_text):

            # 记录字段名与实体反转义后的值。
            hidden_fields[field_match.group(1)] = unescape(field_match.group(2))

        # 返回字段字典。
        return hidden_fields

    # 定义服务端提示解析方法。
    def parse_alert_text(self, page_text):

        """
        从响应页面提取服务端 alert 提示文本。

        :param page_text: 响应页面文本。
        :type page_text: str
        :return: 服务端提示文本（未命中时返回空文本）。
        :rtype: str
        """

        # 检索 alert 文本。
        alert_match = re.search(LOGIN_ALERT_PATTERN, page_text)

        # 返回提示文本。
        return alert_match.group(1) if alert_match else ""

    # 定义流向数据查询方法。
    def query_flow(self, data_type, start_date=None, end_date=None):

        """
        查询指定数据类型并返回原始记录。

        :param data_type: 数据类型名称。
        :type data_type: str
        :param start_date: 查询开始日期。
        :type start_date: str | None
        :param end_date: 查询结束日期。
        :type end_date: str | None
        :return: 原始记录列表（键为页面列标题文本）。
        :rtype: list[dict]
        """

        # 校验数据类型已接入。
        self.validate_data_type(data_type)

        # 确保当前会话已经登录。
        self.ensure_login()

        # 打印数据类型查询分隔线。
        self.print_query_section(data_type, start_date or "", end_date or "")

        # 判断当前类型为流向查询。
        if self.requires_date_range(data_type):

            # 校验查询日期范围顺序。
            self.validate_query_range(start_date, end_date)

            # 提交流向查询并逐页汇聚。
            rows = self.fetch_flow_rows(start_date, end_date)

            # 打印协议查询完成摘要。
            self.ph.success(self.ph.join(self.ph.kv(f"{data_type}行数", len(rows), "green"), self.ph.kv("每页条数", PAGE_SIZE_TEXT, "cyan")))

            # 校验流向记录的业务日期处于请求范围。
            self.validate_result_date_range(rows, start_date, end_date)

            # 返回汇聚后的原始记录。
            return rows

        # 读取库存当前快照。
        rows = self.fetch_stock_rows()

        # 打印库存查询完成摘要。
        self.ph.success(self.ph.join(self.ph.kv("库存快照行数", len(rows), "green"), self.ph.kv("快照类型", "当前可售库存", "cyan")))

        # 返回库存快照记录。
        return rows

    # 定义流向分页查询方法。
    def fetch_flow_rows(self, start_date, end_date):

        """
        提交流向查询回发并逐页翻页汇聚全部数据行。

        服务端为 GridView 服务端固定分页（每页 10 行），翻页通过
        __EVENTTARGET=GridViewEh 与 __EVENTARGUMENT=Page$N 逐页回传，
        直到响应中不再出现更大页码链接。

        :param start_date: 查询开始日期。
        :type start_date: str
        :param end_date: 查询结束日期。
        :type end_date: str
        :return: 全部数据行（键为页面列标题文本）。
        :rtype: list[dict]
        """

        # 拉取流向查询页。
        page_text = self.fetch_page_text(FLOW_PAGE_PATH)

        # 构建查询回发表单。
        payload = self.extract_hidden_fields(page_text)

        # 写入商品筛选（置空表示全量）与日期范围。
        payload.update({"searchBHTextBox": "", "searchDateStartTextBox": start_date, "searchDateEndTextBox": end_date, "searchButton.x": "12", "searchButton.y": "9"})

        # 提交首页查询回发。
        page_text = self.submit_postback(payload, referer_path=FLOW_PAGE_PATH)

        # 解析首页表头与数据行。
        headers, rows = self.parse_grid_table(page_text)

        # 校验流向表头结构。
        self.validate_grid_headers(headers, expected_column_count=15)

        # 保存本次查询的真实列标题（与数据行同源，供 Excel 落地使用）。
        self.last_grid_headers = list(headers)

        # 初始化累计数据行。
        all_rows = list(rows)

        # 打印首页完成日志。
        self.ph.success(self.ph.join(self.ph.kv("第 1 页解析完成", f"{len(rows)} 条", "green"), self.ph.kv("累计", f"{len(all_rows)} 条", "cyan")))

        # 初始化当前页码。
        page_number = 1

        # 逐页翻页直到没有更大页码链接。
        while page_number < MAX_PAGES:

            # 读取响应中的最大链接页码。
            max_page = self.extract_max_page(page_text)

            # 无更大页码说明已到末页。
            if max_page is None or max_page <= page_number:

                # 结束翻页遍历。
                break

            # 推进到下一页。
            page_number += 1

            # 构建翻页回发表单（携带最新视图状态与查询上下文）。
            payload = self.extract_hidden_fields(page_text)

            # 写入回发目标与查询条件。
            payload.update({"__EVENTTARGET": "GridViewEh", "__EVENTARGUMENT": f"Page${page_number}", "searchBHTextBox": "", "searchDateStartTextBox": start_date, "searchDateEndTextBox": end_date})

            # 提交翻页回发。
            page_text = self.submit_postback(payload, referer_path=FLOW_PAGE_PATH)

            # 解析当前页数据行。
            _, rows = self.parse_grid_table(page_text)

            # 累加当前页数据行。
            all_rows.extend(rows)

            # 打印当前页完成日志。
            self.ph.success(self.ph.join(self.ph.kv(f"第 {page_number} 页解析完成", f"{len(rows)} 条", "green"), self.ph.kv("累计", f"{len(all_rows)} 条", "cyan")))

        # 返回全部数据行。
        return all_rows

    # 定义库存快照读取方法。
    def fetch_stock_rows(self):

        """
        读取库存页当前快照数据行。

        库存页由服务端直接渲染当前可售库存，无查询参数与分页。

        :return: 库存数据行（键为页面列标题文本）。
        :rtype: list[dict]
        """

        # 拉取库存查询页。
        page_text = self.fetch_page_text(STOCK_PAGE_PATH)

        # 解析库存表头与数据行。
        headers, rows = self.parse_grid_table(page_text)

        # 校验库存表头结构。
        self.validate_grid_headers(headers, expected_column_count=9)

        # 保存本次读取的真实列标题（与数据行同源，供 Excel 落地使用）。
        self.last_grid_headers = list(headers)

        # 返回库存快照数据行。
        return rows

    # 定义页面文本拉取方法。
    def fetch_page_text(self, page_path):

        """
        拉取指定页面并返回 HTML 文本。

        :param page_path: 页面路径。
        :type page_path: str
        :return: 页面 HTML 文本。
        :rtype: str
        """

        # 发起页面请求。
        result = self.http.request("GET", self.base_url + page_path, headers=self.build_page_headers(), timeout=60)

        # 返回页面文本。
        return result.body.decode("utf-8", "replace")

    # 定义回传提交方法。
    def submit_postback(self, payload, referer_path):

        """
        提交整页回传请求并返回响应页面文本。

        :param payload: 回传表单字段字典。
        :type payload: dict
        :param referer_path: 回传来源页面路径。
        :type referer_path: str
        :return: 响应页面文本。
        :rtype: str
        """

        # 发起回传请求。
        result = self.http.request("POST", self.base_url + referer_path, headers=self.build_postback_headers(referer_path), data=self.build_form_body(payload), timeout=120, allow_http_error=True)

        # 校验响应状态。
        if result.status_code != 200:

            # 抛出查询被拒异常。
            raise RuntimeError(f"{self.company_name} 数据查询被服务端拒绝（HTTP {result.status_code}）")

        # 返回响应文本。
        return result.body.decode("utf-8", "replace")

    # 定义数据表格解析方法。
    def parse_grid_table(self, page_text):

        """
        解析页面数据表格的表头与数据行。

        :param page_text: 页面 HTML 文本。
        :type page_text: str
        :return: 表头标题列表与数据行列表（行键为列标题文本）。
        :rtype: tuple[list[str], list[dict]]
        """

        # 定位数据表格。
        table_match = re.search(GRID_TABLE_PATTERN, page_text, re.S)

        # 校验表格存在。
        if not table_match:

            # 抛出表格缺失异常。
            raise RuntimeError(f"{self.company_name} 页面未渲染数据表格（GridViewEh）")

        # 提取表格主体。
        table_text = table_match.group(1)

        # 提取表头标题序列。
        headers = [self.clean_cell_text(cell_text) for cell_text in re.findall(r"<th[^>]*>(.*?)</th>", table_text, re.S)]

        # 初始化数据行集合。
        rows = []

        # 按行拆分表格主体。
        for row_text in re.split(r"<tr", table_text):

            # 提取当前行单元格。
            cells = re.findall(r"<td[^>]*>(.*?)</td>", row_text, re.S)

            # 无单元格的行（表头行与分页行）跳过。
            if not cells:

                # 继续处理下一行。
                continue

            # 清洗单元格文本序列。
            texts = [self.clean_cell_text(cell_text) for cell_text in cells]

            # 按列数与单元格数量一致的行视为数据行。
            if len(texts) != len(headers):

                # 继续处理下一行。
                continue

            # 按表头标题组装数据行。
            rows.append(dict(zip(headers, texts)))

        # 返回表头与数据行。
        return headers, rows

    # 定义表头结构校验方法。
    def validate_grid_headers(self, headers, expected_column_count):

        """
        校验解析出的表头列数与结构完整。

        :param headers: 表头标题列表。
        :type headers: list[str]
        :param expected_column_count: 期望列数。
        :type expected_column_count: int
        :return: None。
        :rtype: None
        """

        # 校验列数一致。
        if len(headers) != expected_column_count or any(not header for header in headers):

            # 抛出表头结构异常。
            raise RuntimeError(f"{self.company_name} 数据表头结构异常：{headers}")

    # 定义翻页最大页码提取方法。
    def extract_max_page(self, page_text):

        """
        提取响应中分页链接的最大页码。

        :param page_text: 页面 HTML 文本。
        :type page_text: str
        :return: 最大链接页码（无分页链接时返回 None）。
        :rtype: int | None
        """

        # 提取全部链接页码。
        pages = [int(page_item) for page_item in re.findall(PAGER_PAGE_PATTERN, page_text)]

        # 返回最大页码。
        return max(pages) if pages else None

    # 定义结果日期范围校验方法。
    def validate_result_date_range(self, rows, start_date, end_date):

        """
        校验流向记录日期未超出提交的查询范围。

        :param rows: 原始记录列表。
        :type rows: list[dict]
        :param start_date: 查询开始日期。
        :type start_date: str
        :param end_date: 查询结束日期。
        :type end_date: str
        :return: None。
        :rtype: None
        """

        # 遍历返回的原始记录。
        for row in rows:

            # 读取当前记录的日期文本。
            date_text = str(row.get("日期", "") or "").strip()

            # 跳过空日期记录。
            if not date_text:

                # 继续校验下一条记录。
                continue

            # 校验记录日期处于请求范围（页面日期为 yyyy-mm-dd 文本，可直接比较）。
            if not (str(start_date) <= date_text <= str(end_date)):

                # 抛出业务日期越界异常。
                raise RuntimeError(f"{self.company_name} 纯销流向返回日期超出查询范围：{date_text}")

    # 定义单元格文本清洗方法。
    def clean_cell_text(self, cell_text):

        """
        清洗单元格 HTML 文本（去标签、反转义、裁剪空白）。

        :param cell_text: 单元格原始 HTML 片段。
        :type cell_text: str
        :return: 清洗后的单元格文本。
        :rtype: str
        """

        # 去除内嵌标签并反转义实体后裁剪空白。
        return unescape(re.sub(r"<[^>]+>", "", cell_text)).strip()

    # 定义回传表单体构建方法。
    def build_form_body(self, payload):

        """
        按浏览器表单序列化口径编码回传表单体。

        :param payload: 表单字段字典。
        :type payload: dict
        :return: URL 编码后的表单体字节流。
        :rtype: bytes
        """

        # 导入表单编码函数。
        from urllib.parse import urlencode

        # 返回编码后的表单体。
        return urlencode(payload).encode("utf-8")

    # 定义页面请求头构建方法。
    def build_page_headers(self):

        """
        构建页面访问请求头。

        :return: 请求头字典。
        :rtype: dict
        """

        # 组装浏览器同款页面请求头。
        return {

            "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,image/avif,image/webp,*/*;q=0.8",

            "Referer": self.base_url + STOCK_PAGE_PATH,

            "User-Agent": self.http.user_agent_text,

        }

    # 定义验证码请求头构建方法。
    def build_captcha_headers(self):

        """
        构建验证码图片请求头（服务端校验 Referer，缺失时返回空响应）。

        :return: 请求头字典。
        :rtype: dict
        """

        # 组装验证码图片请求头。
        return {

            "Accept": "image/avif,image/webp,image/apng,image/*,*/*;q=0.8",

            "Referer": self.base_url + LOGIN_PAGE_PATH,

            "User-Agent": self.http.user_agent_text,

        }

    # 定义登录回传请求头构建方法。
    def build_login_headers(self):

        """
        构建登录整页回传请求头。

        :return: 请求头字典。
        :rtype: dict
        """

        # 组装登录回传请求头。
        return {

            "Content-Type": "application/x-www-form-urlencoded",

            "Origin": self.base_url,

            "Referer": self.base_url + LOGIN_PAGE_PATH,

            "User-Agent": self.http.user_agent_text,

        }

    # 定义数据回传请求头构建方法。
    def build_postback_headers(self, referer_path):

        """
        构建查询与翻页整页回传请求头。

        :param referer_path: 回传来源页面路径。
        :type referer_path: str
        :return: 请求头字典。
        :rtype: dict
        """

        # 组装数据回传请求头。
        return {

            "Content-Type": "application/x-www-form-urlencoded",

            "Origin": self.base_url,

            "Referer": self.base_url + referer_path,

            "User-Agent": self.http.user_agent_text,

        }

    # 定义流向查询并生成 Excel 方法。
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

        # 查询当前数据类型的原始记录。
        rows = self.query_flow(data_type, start_date, end_date)

        # 读取本次查询解析的真实列标题（表头与数据行同源）。
        headers = [(column_title, column_title) for column_title in self.last_grid_headers]

        # 校验列标题与查询类型匹配。
        self.validate_grid_headers(self.last_grid_headers, expected_column_count=15 if self.requires_date_range(data_type) else 9)

        # 解析默认 Excel 输出目录。
        target_directory = output_dir or os.getcwd()

        # 创建 Excel 输出目录。
        os.makedirs(target_directory, exist_ok=True)

        # 构建公共标准 Excel 文件名（库存类自动使用导出当天日期）。
        file_name = self.build_output_file_name(data_type, start_date, end_date)

        # 拼接 Excel 完整输出路径。
        output_path = os.path.join(target_directory, file_name)

        # 写入原始字段 Excel。
        self.write_rows_to_excel(rows, headers, output_path, data_type)

        # 打印 Excel 落地结果摘要。
        self.ph.success(self.ph.join(self.ph.kv(f"{data_type} Excel已生成", self.ph.path(output_path), "green"), self.ph.kv("记录数", f"{len(rows)} 条", "cyan"), self.ph.kv("字段数", len(headers), "cyan")))

        # 返回 Excel 输出路径。
        return output_path

    # 定义导出表头解析方法。
    def resolve_last_headers(self, data_type):

        """
        解析导出使用的页面列标题序列。

        返回最近一次数据查询从平台真实响应解析的列标题，
        保证正式原始 Excel 的列标题与列顺序始终来自平台当前渲染结果。

        :param data_type: 数据类型名称。
        :type data_type: str
        :return: 页面列标题列表。
        :rtype: list[str]
        """

        # 返回最近一次查询保存的列标题。
        return self.last_grid_headers
