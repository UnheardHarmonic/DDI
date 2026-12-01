# -*- coding: utf-8 -*-
"""
越人药品流通平台接入契约测试。

本模块验证账号配置完整性、分页边界实测口径、数据类型端点映射、
平台注册表绑定与数据类型校验口径，全部离线执行不触网。
"""

# 导入单元测试工具。
import unittest

# 导入账号配置字典。
from ddi_framework.account_config import ACCOUNTS

# 导入越人药品流通平台适配器。
from ddi_framework.platforms.yueren import YuerenPlatform, DATA_TYPE_CONFIG

# 导入日志打印器。
from ddi_framework import PrintHandler

# 导入平台注册表。
from ddi_framework.platform_registry import PLATFORM_REGISTRY


# 定义越人平台接入测试套件。
class YuerenPlatformTests(unittest.TestCase):

    """
    越人药品流通平台接入契约测试。

    :return: 测试套件实例。
    :rtype: YuerenPlatformTests
    """

    # 定义类级商业名称引用。
    ACCOUNT_KEY = "河南省越人医药有限公司"

    # 定义类级站点地址引用。
    EXPECTED_SITE = "http://47.92.255.209:8888"

    # 定义类级数据类型清单引用。
    EXPECTED_TYPES = ["配送流向", "购进流向", "库存"]

    # 定义分页边界口径验证。
    def test_page_size_boundary_is_measured(self):

        """
        验证分页大小为实测钳制上限（配送 100）与无上限口径（500）。

        :return: None。
        :rtype: None
        """

        # 断言配送流向使用实测钳制上限 100。
        self.assertEqual(DATA_TYPE_CONFIG["配送流向"]["每页条数"], 100)

        # 断言购进流向使用无上限口径的稳健值 500。
        self.assertEqual(DATA_TYPE_CONFIG["购进流向"]["每页条数"], 500)

        # 断言库存使用无上限口径的稳健值 500。
        self.assertEqual(DATA_TYPE_CONFIG["库存"]["每页条数"], 500)

    # 定义端点映射验证。
    def test_endpoint_mapping_matches_capture(self):

        """
        验证三类型端点与方法与前端调用一致。

        :return: None。
        :rtype: None
        """

        # 断言配送流向为 POST 预览接口。
        self.assertEqual(DATA_TYPE_CONFIG["配送流向"]["路径"], "/api/preview")

        # 断言配送流向请求方法。
        self.assertEqual(DATA_TYPE_CONFIG["配送流向"]["方法"], "POST")

        # 断言购进流向为 GET 接口。
        self.assertEqual(DATA_TYPE_CONFIG["购进流向"]["路径"], "/api/purchase")

        # 断言库存为 GET 接口。
        self.assertEqual(DATA_TYPE_CONFIG["库存"]["路径"], "/api/stock")

    # 定义账号声明完整性验证。
    def test_account_declaration_is_complete(self):

        """
        验证账号声明平台归属、站点地址与数据类型口径。

        :return: None。
        :rtype: None
        """

        # 读取账号配置。
        account = ACCOUNTS[self.ACCOUNT_KEY]

        # 断言平台归属为 yueren。
        self.assertEqual(account["平台"], "yueren")

        # 断言站点地址与抓包一致。
        self.assertEqual(account["接口根地址"], self.EXPECTED_SITE)

        # 断言数据类型清单口径。
        self.assertEqual(account["数据类型列表"], self.EXPECTED_TYPES)

    # 定义数据类型校验验证。
    def test_validate_data_type_rejects_unknown(self):

        """
        验证未接入数据类型抛出值错误。

        :return: None。
        :rtype: None
        """

        # 构建平台适配器实例。
        platform = YuerenPlatform(self.ACCOUNT_KEY, {"平台": "yueren", "接口根地址": self.EXPECTED_SITE}, printer=PrintHandler())

        # 断言未接入类型抛出值错误。
        with self.assertRaises(ValueError):

            # 校验未接入的数据类型。
            platform.validate_data_type("纯销流向")

    # 定义平台注册表装配验证。
    def test_platform_registry_binds_adapter(self):

        """
        验证平台注册表已绑定 yueren 适配器。

        :return: None。
        :rtype: None
        """

        # 断言注册表绑定越人平台适配器。
        self.assertIs(PLATFORM_REGISTRY["yueren"], YuerenPlatform)


# 定义测试套件入口。
if __name__ == "__main__":

    # 按默认方式执行单元测试。
    unittest.main()
