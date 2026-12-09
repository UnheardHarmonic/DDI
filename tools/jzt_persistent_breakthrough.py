# -*- coding: utf-8 -*-
"""九州通阿里滑块单次受控验证入口。"""

import json
import os
import sys
from pathlib import Path


PROJECT_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(PROJECT_ROOT))
os.chdir(PROJECT_ROOT)

from ddi_framework.account_config_local import ACCOUNTS
from ddi_framework.platforms.jzt import JztPlatform


def main():
    """通过正式适配器执行一次登录，不循环试错、不导出会话明文。"""

    company_name = os.environ.get("DDI_JZT_COMPANY", "辽宁九州通医药有限公司")
    account = dict(ACCOUNTS[company_name])
    account["浏览器无头"] = os.environ.get("DDI_ALIYUN_HEADLESS") == "1"
    account["滑块最大尝试"] = int(os.environ.get("DDI_ALIYUN_MAX_ATTEMPTS", "1"))
    account["每日页面上限"] = int(os.environ.get("DDI_ALIYUN_PAGE_LIMIT", "0"))
    account["每日滑块上限"] = int(os.environ.get("DDI_ALIYUN_SLIDE_LIMIT", "0"))
    if os.environ.get("DDI_BROWSER_EXE"):
        account["浏览器路径"] = os.environ["DDI_BROWSER_EXE"]
    platform = JztPlatform(company_name, account)
    result = platform.login()
    print(json.dumps({"success": bool(result.get("success")), "msg": result.get("msg")}, ensure_ascii=False))


if __name__ == "__main__":
    main()
