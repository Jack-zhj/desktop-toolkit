"""打包脚本。

python build.py            → dist/桌面小工具/桌面小工具.exe（onedir，推荐日常使用）
python build.py --onefile  → dist/桌面小工具_单文件.exe（单文件，便于分发）

已内建的优化（对应升级路线阶段 3）：
- onedir 优先：冷启动 <1s，且比 onefile 更不容易被杀软启发式误报；
- 只带 psutil / pycryptodome，显式排除 PIL、pystray、PyPDF2、numpy 等无关包；
- 图标 + 版本信息（右键属性里能看到产品名/版本/版权）；
- --noconsole，但日志仍写 %LOCALAPPDATA%\\DeskTool\\logs。
"""
from __future__ import annotations

import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
NAME = "桌面小工具"
ICON = HERE / "assets" / "app.ico"
VERSION_FILE = HERE / "assets" / "version_info.txt"


def main() -> int:
    try:
        import PyInstaller.__main__ as pyi
    except ImportError:
        print("请先安装打包依赖：pip install pyinstaller")
        return 1

    onefile = "--onefile" in sys.argv
    exe_name = f"{NAME}_单文件" if onefile else NAME

    if not ICON.exists():
        print("图标缺失，先生成：python tools/make_icon.py")

    args = [
        str(HERE / "run.py"),
        "--name", exe_name,
        "--onefile" if onefile else "--onedir",
        "--noconsole",
        "--noconfirm",
        "--clean",
        "--distpath", str(HERE / "dist"),
        "--workpath", str(HERE / "build"),
        "--specpath", str(HERE / "build"),
        "--add-data", f"{HERE / 'assets'};assets",
        # 页签是运行期 importlib 懒加载的，静态分析看不到，必须显式收集子模块
        "--collect-submodules", "desktool",
        "--exclude-module", "PIL",
        "--exclude-module", "pystray",
        "--exclude-module", "PyPDF2",
        "--exclude-module", "matplotlib",
        "--exclude-module", "numpy",
        "--exclude-module", "pytest",
        "--exclude-module", "pip",
    ]
    if ICON.exists():
        args += ["--icon", str(ICON)]
    if VERSION_FILE.exists():
        args += ["--version-file", str(VERSION_FILE)]

    pyi.run(args)

    if onefile:
        exe = HERE / "dist" / f"{exe_name}.exe"
        if exe.exists():
            print(f"\n单文件：{exe}  {exe.stat().st_size / 1024**2:.1f} MB")
    else:
        out = HERE / "dist" / NAME
        if out.exists():
            total = sum(f.stat().st_size for f in out.rglob("*") if f.is_file())
            exe = out / f"{NAME}.exe"
            print(f"\n目录版：{out}")
            print(f"  主程序 {exe.stat().st_size / 1024**2:.1f} MB / 整目录 {total / 1024**2:.1f} MB")
            print("  分发时整个目录一起打包；做安装包可用 NSIS / Inno Setup。")
    print("自检：在产物目录执行 `桌面小工具.exe --selftest` 会写 _selftest.txt")
    return 0


if __name__ == "__main__":
    sys.exit(main())
