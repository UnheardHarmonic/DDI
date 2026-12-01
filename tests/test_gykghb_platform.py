# -*- coding: utf-8 -*-
"""
国药控股湖北国大平台接入契约测试。

本模块验证账号配置完整性、密码异或编码口径、连锁视图映射、
平台注册表绑定与数据类型校验口径，全部离线执行不触网。
"""

# 导入单元测试工具。
import unittest

# 导入账号配置字典。
from ddi_framework.account_config import ACCOUNTS

# 导入国药控股湖北国大平台适配器。
from ddi_framework.platforms.gykghb import GykghbPlatform, DATA_TYPE_CONFIG, encode_xor_password

# 导入日志打印器。
from ddi_framework import PrintHandler

# 导入平台注册表。
from ddi_framework.platform_registry import PLATFORM_REGISTRY


# 定义国药控股湖北国大接入测试套件。
class GykghbPlatformTests(unittest.TestCase):

    """
    国药控股湖北国大平台接入契约测试。

    :return: 测试套件实例。
    :rtype: GykghbPlatformTests
    """

    # 定义类级商业名称引用。
    ACCOUNT_KEY = "国药控股湖北国大药房有限公司"

    # 定义类级接口根地址引用。
    EXPECTED_API_ROOT = "http://58.48.62.246:18099/api"

    # 定义类级数据类型清单引用。
    EXPECTED_TYPES = ["配送流向", "纯销流向", "库存"]

    # 定义密码编码口径验证。
    def test_xor_password_encoding(self):

        """
        验证密码编码与前端 pwdUtil.encode("0x12") 口径一致。

        :return: None。
        :rtype: None
        """

        # 断言单字符编码结果。
        self.assertEqual(encode_xor_password("a"), "CV1619%115%18")

        # 断言空密码编码结果（长度 0 异或 18 得 18，末位补写 18）。
        self.assertEqual(encode_xor_password(""), "CV1618%18")

    # 定义账号声明完整性验证。
    def test_account_declaration_is_complete(self):

        """
        验证账号声明平台归属、接口根地址与数据类型口径。

        :return: None。
        :rtype: None
        """

        # 读取账号配置。
        account = ACCOUNTS[self.ACCOUNT_KEY]

        # 断言平台归属为 gykghb。
        self.assertEqual(account["平台"], "gykghb")

        # 断言接口根地址与侦察结果一致。
        self.assertEqual(account["接口根地址"], self.EXPECTED_API_ROOT)

        # 断言数据类型清单与董事长口径一致（调拨不接入）。
        self.assertEqual(account["数据类型列表"], self.EXPECTED_TYPES)

    # 定义连锁视图映射验证。
    def test_view_mapping_matches_capture(self):

        """
        验证数据类型与连锁视图编号和抓包一致。

        :return: None。
        :rtype: None
        """

        # 断言配送流向对应总部配送明细视图。
        self.assertEqual(DATA_TYPE_CONFIG["配送流向"]["dataType"], 13)

        # 断言配送流向对应总部配送视图名。
        self.assertEqual(DATA_TYPE_CONFIG["配送流向"]["tableType"], "gkyf.ld_sjzl_zb_psmx_v")

        # 断言纯销流向对应湖北国大销售明细视图。
        self.assertEqual(DATA_TYPE_CONFIG["纯销流向"]["dataType"], 14)

        # 断言库存对应全部库存明细视图。
        self.assertEqual(DATA_TYPE_CONFIG["库存"]["dataType"], 11)

    # 定义数据类型校验验证。
    def test_validate_data_type_rejects_unknown(self):

        """
        验证未接入数据类型抛出值错误。

        :return: None。
        :rtype: None
        """

        # 构建平台适配器实例。
        platform = GykghbPlatform(self.ACCOUNT_KEY, {"平台": "gykghb", "接口根地址": self.EXPECTED_API_ROOT}, printer=PrintHandler())

        # 断言未接入类型抛出值错误。
        with self.assertRaises(ValueError):

            # 校验未接入的数据类型。
            platform.validate_data_type("购进流向")

    # 定义平台注册表装配验证。
    def test_platform_registry_binds_adapter(self):

        """
        验证平台注册表已绑定 gykghb 适配器。

        :return: None。
        :rtype: None
        """

        # 断言注册表绑定国药控股湖北国大适配器。
        self.assertIs(PLATFORM_REGISTRY["gykghb"], GykghbPlatform)


# 定义测试套件入口。
if __name__ == "__main__":

    # 按默认方式执行单元测试。
    unittest.main()
