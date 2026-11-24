# -*- mode: python ; coding: utf-8 -*-
"""
DDI 授权签发工具单文件 PyInstaller 构建配置。

本 spec 将授权生成工具与签发公私钥打包为单个可执行文件，
私钥内嵌资源在运行时随用随取，便于在任意电脑上随时签发授权。
"""

# 导入路径对象。
from pathlib import Path

# 导入 PyInstaller 依赖收集函数。
from PyInstaller.utils.hooks import collect_all

# 解析 DDI 项目根目录。
project_root = Path(SPECPATH).resolve().parent

# 初始化数据文件集合。
datas = []

# 收集签发私钥到运行资源根目录。
datas.append((str(project_root / "ddi_license_private_key.pem"), "."))

# 收集验签公钥到运行资源根目录。
datas.append((str(project_root / "ddi_license_public_key.pem"), "."))

# 初始化二进制文件集合。
binaries = []

# 初始化隐藏导入集合。
hiddenimports = ["colorama", "bs4", "websocket"]

# 定义不参与打包的大体积无关依赖。
excludes = ["torch", "torchvision", "tensorboard", "huggingface_hub", "ddddocr", "onnxruntime", "rapidocr_onnxruntime", "cv2", "numpy", "PIL"]

# 收集签名运算运行依赖。
tmp_ret = collect_all("cryptography")
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# 收集 Excel 读写运行依赖。
tmp_ret = collect_all("openpyxl")
datas += tmp_ret[0]; binaries += tmp_ret[1]; hiddenimports += tmp_ret[2]

# 分析授权工具入口依赖。
a = Analysis(
    [str(project_root / "license_tool.py")],
    pathex=[str(project_root)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=[],
    excludes=excludes,
    noarchive=False,
    optimize=0,
)

# 构建 Python 模块归档。
pyz = PYZ(a.pure)

# 构建包含内嵌密钥的单文件签发工具可执行文件。
exe = EXE(
    pyz,
    a.scripts,
    a.binaries,
    a.datas,
    [],
    name="DDI_授权签发工具",
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=True,
    console=True,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=None,
)
