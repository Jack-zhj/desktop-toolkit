"""core 层单测：python -m pytest tests 或直接 python tests/test_core.py"""
from __future__ import annotations

import os
import tempfile

os.environ.setdefault("DESKTOOL_DATA_DIR", tempfile.mkdtemp(prefix="desktool_test_"))

import os
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from desktool.core import dctf, dpapi, safe_delete, scanner, uninstaller
from desktool.core.models import InstalledApp
from desktool.core.organizer import Organizer, OrganizeOptions, category_of
from desktool.paths import human_size, is_admin, program_files, user_profile


def test_category():
    assert category_of("a.PNG") == "图片"
    assert category_of("备份.tar.gz") == "压缩包"
    assert category_of("x.unknownext") == "其他"
    assert category_of("报表.xlsx") == "表格"


def _mksample(root: Path):
    (root / "照片.jpg").write_bytes(b"x" * 100)
    (root / "合同.pdf").write_bytes(b"y" * 200)
    (root / "安装包.exe").write_bytes(b"z" * 300)
    (root / "快捷.lnk").write_bytes(b"\0" * 10)
    (root / "子文件夹").mkdir()
    (root / "子文件夹" / "inner.txt").write_text("inner", "utf-8")
    (root / "desktop.ini").write_text("x", "utf-8")


def test_organize_flow():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        _mksample(root)
        opt = OrganizeOptions(root=root, target_root=root / "桌面整理")
        org = Organizer(opt)
        actions = org.plan()
        by_name = {a.src.name: a for a in actions}
        assert by_name["照片.jpg"].category == "图片"
        assert by_name["合同.pdf"].category == "文档"
        assert by_name["快捷.lnk"].is_skip, "快捷方式默认保留"
        assert by_name["子文件夹"].is_skip, "文件夹默认保留"
        assert by_name["desktop.ini"].is_skip

        res = org.execute(actions)
        assert len(res.moved) == 3, res.moved
        assert (root / "桌面整理" / "图片" / "照片.jpg").exists()
        assert (root / "桌面整理" / "文档" / "合同.pdf").exists()
        assert res.journal and Path(res.journal).exists()

        # 再跑一次不应产生重复
        res2 = org.execute(org.plan())
        assert not res2.moved, res2.moved

        ok, failed = Organizer.undo(res.journal)
        assert ok == 3 and not failed, (ok, failed)
        assert (root / "照片.jpg").exists()


def test_recent_guard():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "新文件.zip").write_bytes(b"z" * 10)
        opt = OrganizeOptions(root=root, target_root=root / "s", keep_recent_days=7)
        acts = Organizer(opt).plan()
        assert acts[0].is_skip and "最近" in acts[0].reason


def test_copy_mode():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "a.mp3").write_bytes(b"1" * 5)
        opt = OrganizeOptions(root=root, target_root=root / "out", mode="copy")
        res = Organizer(opt).execute(Organizer(opt).plan())
        assert (root / "a.mp3").exists() and (root / "out" / "音频" / "a.mp3").exists()
        organizer_undo = Organizer.undo(res.journal)
        assert organizer_undo[0] == 1


def test_conflict_rename():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "d.txt").write_bytes(b"1")
        target = root / "out"
        (target / "文档").mkdir(parents=True)
        (target / "文档" / "d.txt").write_bytes(b"old")
        opt = OrganizeOptions(root=root, target_root=target)
        res = Organizer(opt).execute(Organizer(opt).plan())
        assert (target / "文档" / "d (2).txt").exists(), res


def test_dctf_v2():
    data = "中文内容 mixed with ascii 😀".encode() * 100
    blob = dctf.encrypt_bytes(data, "p@ss-中文")
    assert blob[:5] == b"DCTF\x02"
    assert dctf.decrypt_bytes(blob, "p@ss-中文") == data
    # 密码错
    try:
        dctf.decrypt_bytes(blob, "wrong")
        raise AssertionError("错误密码必须失败")
    except ValueError:
        pass
    # 篡改
    bad = bytearray(blob)
    bad[40] ^= 0xFF
    try:
        dctf.decrypt_bytes(bytes(bad), "p@ss-中文")
        raise AssertionError("篡改必须被检出")
    except ValueError:
        pass
    # 同明文两次密文不同（随机盐）
    assert dctf.encrypt_bytes(data, "p@ss-中文") != blob


def test_dctf_v1_compat():
    import hashlib

    from Crypto.Cipher import AES

    key = hashlib.md5(b"oldpwd").digest()
    iv = os.urandom(16)
    plain = b"legacy content"
    pad = 16 - len(plain) % 16
    ct = AES.new(key, AES.MODE_CBC, iv=iv).encrypt(plain + bytes([pad]) * pad)
    assert dctf.decrypt_bytes(iv + ct, "oldpwd") == plain


def test_file_roundtrip():
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "report.docx"
        p.write_bytes(b"hello docx" * 50)
        enc = dctf.encrypt_file(p, "k1")
        assert enc.suffix == ".dctf" and dctf.is_encrypted(enc)
        dec = dctf.decrypt_file(enc, "k1")
        assert dec.read_bytes() == b"hello docx" * 50


def test_dpapi():
    token = "秘密密码-123"
    blob = dpapi.protect(token.encode())
    assert blob != token.encode()
    assert dpapi.unprotect(blob).decode() == token
    name = "__test_secret__"
    dpapi.save_secret(name, token)
    raw = (Path(os.environ["LOCALAPPDATA"]) / "DeskTool" / "secrets.dat").read_text("utf-8")
    assert token not in raw, "落盘内容不得含明文"
    assert dpapi.load_secret(name) == token
    dpapi.forget_secret(name)


def test_dangerous_guard():
    assert safe_delete.is_dangerous(Path("C:/"))
    assert safe_delete.is_dangerous(os.environ["SystemRoot"])
    assert safe_delete.is_dangerous(Path(os.environ["USERPROFILE"]))
    assert not safe_delete.is_dangerous(Path(tempfile.gettempdir()) / "x")
    try:
        safe_delete.delete_path(Path("C:/"), to_recycle=False)
        raise AssertionError("必须拒绝")
    except PermissionError:
        pass


def test_search_patterns_and_budget():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        for n in ("a.txt", "b.LOG", "c.png", "报告.docx", "abc1.log"):
            (root / n).write_bytes(b"0" * 10)
        (root / "sub" / "deep").mkdir(parents=True)
        (root / "sub" / "deep" / "d.txt").write_bytes(b"1" * 10)

        res = scanner.search_files(root, "*.txt;*.log")
        names = {e.path.name for e in res.entries}
        assert names == {"a.txt", "b.LOG", "d.txt", "abc1.log"}, names
        assert not res.truncated

        m = scanner.compile_matcher("*.TXT;报告*;abc?.log")
        assert m("x.txt") and m("报告2026.docx") and m("abc9.log")
        assert not m("abc12.log")

        # 极小预算必须准时返回，且标记 timed_out
        quick = scanner.search_files(Path(os.environ["SystemDrive"] + "\\"), "*.zzz_no_ext", budget_sec=0.05)
        assert quick.timed_out, quick
        assert quick.elapsed < 2.0, quick.elapsed

        # 结果上限
        capped = scanner.search_files(root, "*", limit=2)
        assert len(capped.entries) == 2 and capped.hit_limit


def test_size_map_skips_links():
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "a").mkdir()
        (root / "a" / "x.bin").write_bytes(b"0" * 1000)
        (root / "b.bin").write_bytes(b"1" * 500)
        rows = scanner.size_map(root)
        by = {e.path.name: e for e in rows}
        assert by["a"].is_dir and by["a"].size == 1000
        assert by["b.bin"].size == 500


def test_size_format():
    assert human_size(0) == "0 B"
    assert human_size(1536) == "1.50 KB"
    assert human_size(3 * 1024**3).endswith("GB")


def test_uninstall_protected_paths():
    """卸载清理必须拒绝系统路径、厂商公共目录。"""
    assert uninstaller._skip_reason(user_profile())
    assert uninstaller._skip_reason(user_profile() / "Desktop")
    assert uninstaller._skip_reason(program_files()[0]) == "受保护的系统路径"
    assert uninstaller._skip_reason(program_files()[0] / "Microsoft") == "疑似厂商/运行库公共目录"
    with tempfile.TemporaryDirectory() as td:
        assert uninstaller._skip_reason(Path(td) / "MyApp") == ""


def test_uninstall_plan_and_apply():
    """临时安装目录 + HKCU 测试卸载项：计划、删除目录、清注册表子树。"""
    import winreg

    sub = r"Software\DeskToolTest\Uninstall\CoreAuditApp"
    td = tempfile.mkdtemp(prefix="unin_core_")
    root = Path(td)
    try:
        (root / "应用.exe").write_bytes(b"0" * 4000)
        (root / "logs").mkdir()
        (root / "logs" / "a.log").write_bytes(b"1" * 600)

        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, sub) as k:
            winreg.SetValueEx(k, "DisplayName", 0, winreg.REG_SZ, "核心审计测试程序")
            winreg.SetValueEx(k, "DisplayVersion", 0, winreg.REG_SZ, "9.9")
        with winreg.CreateKey(winreg.HKEY_CURRENT_USER, sub + r"\Child") as k:
            winreg.SetValueEx(k, "x", 0, winreg.REG_SZ, "y")

        app = InstalledApp(
            name="核心审计测试程序", version="9.9", location=str(root),
            hive="HKCU", reg_path=sub,
        )
        plan = uninstaller.make_plan(app)
        assert [d.path for d in plan.dir_targets] == [root], plan.dirs
        assert plan.total_size >= 4600

        report = uninstaller.apply_plan(plan)
        assert not root.exists(), "安装目录必须被删除"
        assert report.dirs_removed and not report.dirs_failed
        assert report.freed >= 4600
        assert report.reg_deleted, report
        try:
            winreg.OpenKey(winreg.HKEY_CURRENT_USER, sub)
            raise AssertionError("注册表卸载项仍在")
        except FileNotFoundError:
            pass
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, sub)
        except OSError:
            pass
        import shutil

        shutil.rmtree(td, ignore_errors=True)


def test_uninstall_dirs_collapse():
    """install 目录与卸载程序目录嵌套时，只保留最上层。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td) / "DemoApp"
        (root / "bin").mkdir(parents=True)
        (root / "bin" / "unins.exe").write_bytes(b"0" * 10)
        app = InstalledApp(
            name="DemoApp", location=str(root),
            uninstall=f'"{root / "bin" / "unins.exe"}" /S',
        )
        dirs, skipped = uninstaller.install_dirs_of(app)
        assert dirs == [root], (dirs, skipped)


if __name__ == "__main__":
    fns = [v for k, v in sorted(globals().items()) if k.startswith("test_")]
    bad = 0
    for fn in fns:
        try:
            fn()
            print(f"PASS {fn.__name__}")
        except Exception as exc:  # noqa: BLE001
            bad += 1
            print(f"FAIL {fn.__name__}: {type(exc).__name__}: {exc}")
    print(f"\n{len(fns) - bad}/{len(fns)} passed | admin={is_admin()}")
    sys.exit(1 if bad else 0)
