"""出分发包：NSIS 安装包 + 便携 zip + SHA256 校验值。

    python build.py            # 先出 onedir
    python tools/make_dist.py  # 再出安装包 / 便携包 / 校验值

为什么要专门做这一步：单文件 exe 是用 PyInstaller 的「尾部 PKG 自解压」实现的，
文件末尾 88 字节是它找到数据包的坐标。跨机器传输时（聊天工具改名/截断、网盘只下载了
一部分、安全软件给 exe 追加签名或重写文件），这个坐标一丢，启动就报
    Could not load PyInstaller's embedded PKG archive from the executable
而 onedir 版的主程序不依赖尾部数据，DLL 都在 _internal 目录里，同样的传输问题
也不会影响启动；用 zip 传还能顺带保住目录结构。所以对外分发走这两个产物。
"""
from __future__ import annotations

import hashlib
import shutil
import subprocess
import sys
import zipfile
from pathlib import Path

HERE = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(HERE))

from desktool import APP_NAME, __version__  # noqa: E402

DIST = HERE / "dist"
PORTABLE = DIST / APP_NAME
NSI = HERE / "installer" / "desktop_tool.nsi"
MAKENSIS = [
    Path(r"C:\Program Files (x86)\NSIS\makensis.exe"),
    Path(r"C:\Program Files\NSIS\makensis.exe"),
]

README_TXT = """{name} v{ver} 便携版
=================================

怎么用
------
1. 先把整个压缩包解压到一个固定目录（比如 D:\\{name}）。
   不要直接在压缩包里双击运行，也不要只把 exe 单独拷出来——
   程序依赖同目录的 _internal 文件夹和 {stub}。
2. 双击 {exe} 就是主界面。
3. 托盘图标由 {stub} 负责常驻（约 2 MB），关掉主窗口后可以从托盘再打开。

关于「Could not load PyInstaller's embedded PKG archive」
--------------------------------------------------------
这是单文件 exe 在跨机器传输后被截断/改写时的报错，与程序本身无关。
本包是目录版，没有这个问题。如果你确实需要单文件版，请用压缩包传输，
并在对方机器上核对文件大小与 SHA256（见发布页的 SHA256SUMS.txt）。

其它
----
- 首次运行会默认写入开机自启（指向托盘小程序），可在托盘菜单里取消。
- 配置、日志、加密索引都在 %LOCALAPPDATA%\\DeskTool，卸载/删除本目录不影响它们。
- 需要管理员权限的清理项（如系统临时目录）会在执行时单独提权。
"""


def sha256(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def build_zip() -> Path | None:
    if not PORTABLE.is_dir():
        print("  跳过便携包：缺少 dist/桌面小工具（先跑 python build.py）")
        return None
    out = DIST / f"{APP_NAME}_v{__version__}_便携版.zip"
    if out.exists():
        out.unlink()
    stub = next((p.name for p in PORTABLE.glob("*托盘*.exe")), "桌面小工具_托盘.exe")
    txt = README_TXT.format(
        name=APP_NAME, ver=__version__, stub=stub, exe=f"{APP_NAME}.exe"
    )
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED, compresslevel=9) as zf:
        zf.writestr(f"{APP_NAME}/使用说明.txt", txt.encode("utf-8"))
        for p in sorted(PORTABLE.rglob("*")):
            if p.is_file() and p.name != "_selftest.txt":
                zf.write(p, f"{APP_NAME}/{p.relative_to(PORTABLE).as_posix()}")
    print(f"  便携包：{out.name}  {out.stat().st_size / 1024**2:.1f} MB")
    return out


def build_installer() -> Path | None:
    exe = DIST / f"{APP_NAME}_安装包_v{__version__}.exe"
    if not NSI.is_file():
        print("  跳过安装包：缺少 installer/desktop_tool.nsi")
        return None
    if not PORTABLE.is_dir():
        print("  跳过安装包：缺少 dist/桌面小工具（先跑 python build.py）")
        return None
    makensis = next((p for p in MAKENSIS if p.is_file()), None) or shutil.which("makensis")
    if not makensis:
        print("  跳过安装包：没找到 makensis（装 NSIS 后重跑）")
        return None
    # /INPUTCHARSET 只对 makensis 3.x 有效；脚本本身是 UTF-8 无 BOM
    cmd = [str(makensis), "/INPUTCHARSET", "UTF8", str(NSI)]
    res = subprocess.run(cmd, cwd=str(HERE), capture_output=True, text=True,
                         encoding="mbcs", errors="ignore")
    tail = [ln for ln in (res.stdout or "").splitlines() if "Total size" in ln or "Error" in ln]
    if res.returncode != 0 or not exe.is_file():
        print("  安装包编译失败：")
        print((res.stdout or "")[-800:] + (res.stderr or "")[-400:])
        return None
    print(f"  安装包：{exe.name}  {exe.stat().st_size / 1024**2:.1f} MB  {' | '.join(tail)}")
    return exe


def write_sums(items: list[Path]) -> Path:
    out = DIST / "SHA256SUMS.txt"
    lines = [f"{sha256(p)}  {p.name}" for p in items if p.is_file()]
    out.write_text("\n".join(lines) + "\n", encoding="utf-8")
    print(f"  校验值：{out.name}（{len(lines)} 个文件）")
    return out


def main() -> int:
    print(f"{APP_NAME} v{__version__} 分发产物")
    items: list[Path] = []
    installer = build_installer()
    if installer:
        items.append(installer)
    portable = build_zip()
    if portable:
        items.append(portable)
    if not items:
        print("没有任何产物可出")
        return 1
    single = DIST / f"{APP_NAME}_单文件.exe"
    if single.is_file():
        print(f"  单文件：{single.name}  {single.stat().st_size / 1024**2:.1f} MB（仅限本机/压缩包传输）")
        items.append(single)
    write_sums(items)
    print("\n对方机器上核对方式（PowerShell）：")
    print("  Get-FileHash .\\%s_安装包_v%s.exe -Algorithm SHA256" % (APP_NAME, __version__))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
