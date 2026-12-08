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

from desktool.core import crypto_vault, dctf, dpapi, safe_delete, scanner, uninstaller, winattr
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


def test_winattr_hidden():
    """隐藏属性可反复开关，且不破坏只读等其它属性位。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        p = Path(td) / "h.txt"
        p.write_text("x", encoding="utf-8")
        assert winattr.is_hidden(p) is False
        assert winattr.set_hidden(p, True)
        assert winattr.is_hidden(p) is True
        # 再设一次不应报错，也不该把属性搞乱
        assert winattr.set_hidden(p, True)
        winattr.set_attributes(p, winattr.FILE_ATTRIBUTE_READONLY)
        winattr.set_hidden(p, True)
        attrs = winattr.get_attributes(p)
        assert attrs & winattr.FILE_ATTRIBUTE_READONLY, "隐藏操作把只读位弄丢了"
        assert attrs & winattr.FILE_ATTRIBUTE_HIDDEN
        assert winattr.set_hidden(p, False)
        attrs = winattr.get_attributes(p)
        assert not attrs & winattr.FILE_ATTRIBUTE_HIDDEN
        assert attrs & winattr.FILE_ATTRIBUTE_READONLY
        winattr.set_attributes(p, 0x80)  # 恢复正常属性，便于临时目录清理
        # 不存在的文件不该抛异常
        assert winattr.is_hidden(Path(td) / "nope.txt") is False


def test_crypto_vault_roundtrip():
    """加密到指定目录 + 原文件隐藏 + 解密还原原路径并恢复可见。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        src = root / "docs"
        (src / "sub").mkdir(parents=True)
        a = src / "报告.txt"
        b = src / "sub" / "b.txt"
        a.write_text("机密 A", encoding="utf-8")
        b.write_text("机密 B", encoding="utf-8")
        store = root / "vault"

        res = crypto_vault.encrypt_paths([src], "pwd123456", store)
        assert len(res.ok) == 2 and not res.failed, res.failed
        # 保留相对目录结构
        assert (store / "报告.txt.dctf").is_file()
        assert (store / "sub" / "b.txt.dctf").is_file()
        # 原文件还在，只是被隐藏了
        assert a.exists() and winattr.is_hidden(a)
        assert b.exists() and winattr.is_hidden(b)
        # 密文里不该出现明文
        assert "机密 A".encode() not in (store / "报告.txt.dctf").read_bytes()
        # 索引记下了原路径
        origin, _ = crypto_vault.origin_of(store / "报告.txt.dctf")
        assert origin == a

        res2 = crypto_vault.decrypt_paths([store], "pwd123456")
        assert len(res2.ok) == 2 and not res2.failed, res2.failed
        # 回到原路径、恢复可见、加密件按还原语义删掉
        assert a.read_text("utf-8") == "机密 A"
        assert not winattr.is_hidden(a)
        assert not (store / "报告.txt.dctf").exists()
        assert b.read_text("utf-8") == "机密 B"


def test_crypto_vault_delete_mode():
    """选择删除原文件时，解密仍按索引写回原路径。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        f = root / "note.txt"
        f.write_text("原始内容", encoding="utf-8")
        store = root / "vault"

        res = crypto_vault.encrypt_paths([f], "pwd123456", store, hide_original=False)
        assert len(res.ok) == 1, res.failed
        assert not f.exists(), "删除模式下原文件应被移除"
        enc = store / "note.txt.dctf"
        assert enc.is_file()

        res2 = crypto_vault.decrypt_paths([enc], "pwd123456")
        assert len(res2.ok) == 1, res2.failed
        assert f.read_text("utf-8") == "原始内容"
        assert not winattr.is_hidden(f)


def test_crypto_vault_without_index():
    """索引丢失（换机器/清了 AppData）时退回就地解密，去掉 .dctf。"""
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        plain = root / "plain.txt"
        plain.write_text("fallback", encoding="utf-8")
        enc = dctf.encrypt_file(plain, "pwd123456")
        plain.unlink()  # 假装这是别处拷来的加密件，本机没有索引

        res = crypto_vault.decrypt_paths([enc], "pwd123456")
        assert len(res.ok) == 1, res.failed
        assert (root / "plain.txt").read_text("utf-8") == "fallback"


def test_crypto_vault_skips_own_store():
    """存放目录自身被选中时，不会把里面的加密产物再加密一遍。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        f = root / "a.txt"
        f.write_text("data", encoding="utf-8")
        store = root / "vault"
        crypto_vault.encrypt_paths([f], "pwd123456", store)
        enc1 = store / "a.txt.dctf"
        assert enc1.is_file()

        res = crypto_vault.encrypt_paths([store], "pwd123456", store)
        assert not res.ok, "存放目录内的加密件不该被再次加密"
        assert not (store / "a.txt.dctf.dctf").exists()
        assert enc1.is_file()


def test_crypto_vault_reencrypt_skipped():
    """已加密且尚未还原（隐藏中）的文件不会被再加密一份。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        f = root / "keep.txt"
        f.write_text("data", encoding="utf-8")
        store = root / "vault"

        first = crypto_vault.encrypt_paths([f], "pwd123456", store)
        assert len(first.ok) == 1, first.failed
        again = crypto_vault.encrypt_paths([f], "pwd123456", store)
        assert not again.ok, "隐藏中的原件被重复加密了"
        assert again.skipped and "已加密" in again.skipped[0][1]
        assert not (store / "keep.txt (2).dctf").exists()

        # 一次解密就能回到原路径并可见，且不残留副本
        res = crypto_vault.decrypt_paths([store], "pwd123456")
        assert len(res.ok) == 1 and not res.failed, res.failed
        assert f.read_text("utf-8") == "data"
        assert not winattr.is_hidden(f), "解密后原文件仍是隐藏的"


def test_crypto_vault_decrypt_always_visible():
    """加密前本来就是隐藏的文件，解密后也必须可见。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        f = root / "was_hidden.txt"
        f.write_text("秘密", encoding="utf-8")
        assert winattr.set_hidden(f, True)
        store = root / "vault"

        res = crypto_vault.encrypt_paths([f], "pwd123456", store)
        assert len(res.ok) == 1, res.failed
        assert winattr.is_hidden(f)

        res2 = crypto_vault.decrypt_paths([store / "was_hidden.txt.dctf"], "pwd123456")
        assert len(res2.ok) == 1, res2.failed
        assert f.read_text("utf-8") == "秘密"
        assert not winattr.is_hidden(f), "解密不该把原文件重新设成隐藏"


def test_search_substring_matching():
    """不带通配符的关键词按片段匹配：输入「发票」要能找到「增值税发票2024.pdf」。"""
    m = scanner.compile_matcher("发票")
    assert m("增值税发票2024.pdf")
    assert not m("报销单.pdf")
    # 多个词（空格/分号）表示同时包含
    m2 = scanner.compile_matcher("报告 2024")
    assert m2("2024年度报告.docx") and not m2("2024年度计划.docx")
    m3 = scanner.compile_matcher("发票;*.pdf")
    assert m3("增值税发票.pdf") and not m3("增值税发票.docx")
    # 空 / * 表示不过滤
    assert scanner.compile_matcher("")("任意名字.bin")
    assert scanner.compile_matcher("*")("任意名字.bin")

    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        (root / "增值税发票2024.pdf").write_bytes(b"0" * 8)
        (root / "年度报告 2024.docx").write_bytes(b"0" * 8)
        (root / "其他.txt").write_bytes(b"0" * 8)
        hit = scanner.search_files(root, "发票")
        assert [e.path.name for e in hit.entries] == ["增值税发票2024.pdf"], hit.entries
        # 流式回调必须真的被调用
        got: list[int] = []
        scanner.search_files(root, "*.txt", on_batch=lambda items: got.append(len(items)))
        assert got, "on_batch 没有被调用"


def test_crypto_vault_decrypt_selected_origin():
    """用户把「还藏着的原文件」加进列表点解密，也要能找到密文并还原。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        f = root / "原件.txt"
        f.write_text("hello", encoding="utf-8")
        store = root / "vault"

        assert crypto_vault.encrypt_paths([f], "pwd123456", store).ok
        assert winattr.is_hidden(f)

        # 直接选原路径解密（之前这里会静默返回 0 个，文件一直藏着）
        res = crypto_vault.decrypt_paths([f], "pwd123456")
        assert len(res.ok) == 1, (res.ok, res.failed, res.skipped)
        assert f.read_text("utf-8") == "hello"
        assert not winattr.is_hidden(f)
        assert not list(store.rglob("*.dctf"))


def test_crypto_vault_escape_hatches():
    """忘密码两条路：本机救援密钥免密解密 / 一键还原隐藏的原文件。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        f = root / "机密.txt"
        f.write_text("payload", encoding="utf-8")
        store = root / "vault"

        res = crypto_vault.encrypt_paths([f], "right-password", store)
        assert res.ok
        st = crypto_vault.vault_stats()
        assert st["total"] == 1 and st["hidden"] == 1 and st["rescue"] == 1, st

        # 1) 错密码解密必然失败，且文件仍隐藏（此时不该动它）
        bad = crypto_vault.decrypt_paths([store], "wrong-password")
        assert not bad.ok and bad.failed
        assert winattr.is_hidden(f)

        # 2) 本机救援：不需要密码
        rescue = crypto_vault.rescue_decrypt()
        assert len(rescue.ok) == 1, rescue.failed
        assert f.read_text("utf-8") == "payload"
        assert not winattr.is_hidden(f)

        # 3) 再加密一次，然后一键还原（此时没人记得密码）
        assert crypto_vault.encrypt_paths([f], "forgotten", store).ok
        assert winattr.is_hidden(f)
        back = crypto_vault.restore_originals()
        assert len(back.ok) == 1, back.failed
        assert not winattr.is_hidden(f)
        assert f.read_text("utf-8") == "payload"
        assert list(store.rglob("*.dctf")), "还原默认应保留密文"
        # 存放目录里要有可照抄的还原说明
        assert (store / "还原说明.txt").is_file()


def test_crypto_vault_no_rescue_key():
    """关掉救援密钥时，索引里不该留密钥，救援解密要明确失败。"""
    if os.name != "nt":
        return
    with tempfile.TemporaryDirectory() as td:
        root = Path(td)
        f = root / "x.txt"
        f.write_text("x", encoding="utf-8")
        store = root / "vault"
        assert crypto_vault.encrypt_paths([f], "pwd123456", store, keep_rescue=False).ok
        assert crypto_vault.vault_stats()["rescue"] == 0
        r = crypto_vault.rescue_decrypt()
        assert not r.ok and r.failed
        assert crypto_vault.restore_originals().ok


def test_autostart_command():
    """自启优先指向托盘守护（守护也带 --silent，重复启动不弹窗）。"""
    from desktool.services import autostart

    from pathlib import Path as _P

    stub = autostart.command(stub="C:/app/桌面小工具_托盘.exe")
    assert stub == f'"{_P("C:/app/桌面小工具_托盘.exe")}" --silent', stub

    frozen = autostart.command(frozen=True, exe="C:/app/桌面小工具.exe", stub=None)
    assert frozen == f'"{_P("C:/app/桌面小工具.exe")}" --silent', frozen

    dev = autostart.command(frozen=False, exe="C:/Py/python.exe",
                            script="C:/proj/run.py", stub=None)
    assert dev.endswith("--silent") and f'"{_P("C:/proj/run.py")}"' in dev, dev


def test_autostart_registry():
    """写/查/删注册表启动项 + 「用户已配置」标记（用测试键，不碰真实 Run 项）。"""
    if os.name != "nt":
        return
    import winreg

    from desktool.services import autostart

    key, value = r"Software\DeskToolSelfTest", "DeskToolSelfTest"
    try:
        assert autostart.disable(key, value)
        assert not autostart.is_enabled(key, value)
        assert autostart.enable(key, value, cmd='"C:////x////app.exe" --silent')
        assert autostart.is_enabled(key, value)
        assert autostart.enable(key, value, cmd='"C:////y////app.exe" --silent')
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, key) as handle:
            stored, _kind = winreg.QueryValueEx(handle, value)
        assert stored == '"C:////y////app.exe" --silent', stored
        assert autostart.disable(key, value)
        assert not autostart.is_enabled(key, value)
    finally:
        try:
            winreg.DeleteKey(winreg.HKEY_CURRENT_USER, key)
        except OSError:
            pass


def test_instance_window_mutex_and_signal():
    """窗口互斥体只放行一个界面；托盘发来的唤醒信号只触发一次。"""
    from desktool.services import instance

    assert instance.acquire_window() is True
    try:
        assert instance.acquire_window() is False, "第二个界面不该拿到互斥体"
        assert instance.window_running() is True, "互斥体在手上却没检测到界面在跑"
        assert instance.request_show() is True
        assert instance.poll_show() is True, "唤醒信号丢了"
        assert instance.poll_show() is False, "信号应当只触发一次"
    finally:
        instance.release()
    assert instance.window_running() is False


def test_launch_stub_uses_native_stub(tmp_path=None):
    """--silent 走的是原生托盘守护，而不是再起一个 Python 进程。"""
    import run as entry

    from desktool.services import autostart

    stub = autostart.stub_exe()
    if stub is None:
        return
    calls: list = []

    class _Fake:
        pass

    original = entry.subprocess.Popen
    entry.subprocess.Popen = lambda cmd, **kw: calls.append(cmd) or _Fake()
    try:
        assert entry._launch_stub() == 0
    finally:
        entry.subprocess.Popen = original
    assert calls and str(stub) in calls[0][0], calls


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
