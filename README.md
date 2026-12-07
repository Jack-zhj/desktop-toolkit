# 桌面小工具 v2.0

对 `桌面小工具_Setup.exe`（PyInstaller + Python 3.14 + Tkinter，单文件 3818 行）的重构版。
源码已丢失，本次按《桌面小工具_代码分析报告》第六节「升级路线」重建代码基线，并在同一次改动里完成
**移除敏感信息扫描模块** 与 **新增一键整理桌面** 两项需求。

---

## 一、按升级路线落地情况

### 阶段 0 · 可维护基线 ✅
| 计划 | 落地 |
|---|---|
| 单文件拆成多个 .py | 拆为 **31 个模块文件 / 3 层**（core 8、services 2、ui 16，另含包初始化），最大单文件 400 行出头（原 843 行） |
| `build.py`（onedir + noconsole + 图标） | `build.py`，`--onedir` 输出 `dist/桌面小工具/` |
| requirements / git 基线 | `requirements.txt` 只留 `psutil`、`pycryptodome` |

### 阶段 1 · 快修包（P0/P1 全部内建）✅
| 优先级 | 原问题 | 现状 | 位置 |
|---|---|---|---|
| P0 | 密码明文写入 `~/.desk_crypto_config` | 改 **Windows DPAPI** 加密后落盘，配置文件里不再出现明文 | `core/dpapi.py` |
| P0 | `MD5(密码)` 作 AES-128-CBC 密钥，无盐无 MAC | **DCTF v2**：PBKDF2-HMAC-SHA256(200k) + AES-**256**-GCM，随机盐/nonce，头部作 AAD；v1 只读兼容 | `core/dctf.py` |
| P0 | 30 处 `shell=True` 拼 `rd /s /q "…"` | **0 处**；统一走 `safe_delete`（`SHFileOperationW` / `shutil.rmtree`），路径以参数传入 | `core/safe_delete.py` |
| P1 | 依赖 `wmic`（Win11 24H2 已移除） | 改 `psutil.Process(pid).exe()` + `net_connections()` | `services/sysinfo.py` |
| P1 | 硬编码 `C:\Users\Administrator\…` | 注册表读真实 **桌面/下载/文档**（兼容 OneDrive 重定向）、环境变量、动态枚举盘符 | `paths.py` |
| P1 | `rd /s /q` 删回收站目录、`cleanmgr` 写伪造注册表项 | 回收站改 `SHEmptyRecycleBinW`；清理目标全部由环境变量推导，不再写注册表 | `core/cleaner.py` |
| P1 | 高分屏发虚 | `SetProcessDpiAwareness(2)` + 字体回退（微软雅黑 → Segoe UI → Tahoma） | `ui/theme.py` |
| P1 | 无日志 | `RotatingFileHandler` → `%LOCALAPPDATA%\DeskTool\logs\desktool.log` | `log.py` |
| P2 | 单线程逐条 `stat`、静默 5 万截断 | `os.scandir` + 线程池 + 可取消 + 进度节流 | `core/scanner.py` |

### 阶段 2 · 分层重构 ✅
- `core/`（纯逻辑、无 Tk，可单测）：`organizer`、`cleaner`、`scanner`、`dctf`、`dpapi`、`safe_delete`、`models`、`paths`
- `services/`（业务编排）：`sysinfo`（端口/进程/已装程序/网络）
- `ui/`（视图）：`theme`、`taskrunner`、`widgets`、`base`、`app`、`tabs/*`
- **TaskRunner** 统一「线程池 + queue + `after(60)` 批量刷新」，替换原版 63 处散装 `after`；取消按钮统一生效
- `@dataclass CleanItem / OrganizeAction / PortRow / InstalledApp …` 替代 `sz/path/chk/del/ld` 短键字典

### 阶段 3 · 体验与体积（部分）
- ✅ `--onedir` + 标签页**懒加载**（`importlib` + 占位 Frame），冷启动不做全量 import
- ✅ 危险操作前预览 + 二次确认（清理/删除/卸载/加密均带影响清单）
- ✅ 依赖精简：去掉 **Pillow / pystray / PyPDF2**（敏感扫描与托盘移除后不再需要），打包体积显著下降
- ⬜ 未做：SQLite 扫描结果缓存、ttkbootstrap 换肤（留作下一步）

---

## 二、功能变更

### 已移除：敏感信息扫描模块
原版第 10 个页签（`SensitiveScanModule`，含 `_ss_scan_files` / `_ss_scan_registry_traces` /
`SENSITIVE_CONFIG_FILES` 注册表痕迹扫描）**整体删除**，v2 中不存在任何相关代码、配置或依赖
（`PyPDF2` 随之移除）。`grep -ri "sensitive|敏感"` 仅命中说明文字。

### 新增：桌面整理（原「一键整理桌面」）
`ui/tabs/organize.py` + `core/organizer.py`

- 桌面文件按 **12 类**归档：图片 / 视频 / 音频 / 文档 / 表格 / 演示文稿 / 压缩包 / 安装程序 / 代码 / 电子书 / 字体 / 镜像种子 / 其他
- 默认行为（可调）：移动到 `桌面\桌面整理\<类别>\`；**快捷方式与文件夹保留在桌面**；可选「保留最近 N 天修改的文件」
- 三步流程：**预览方案 → 开始整理 → 撤销上次整理**
  - 预览表格可逐项勾选/取消，所见即所得
  - 同名冲突自动追加 `(2) (3)`，绝不覆盖
  - 每次执行写 `%LOCALAPPDATA%\DeskTool\journals\organize_*.json`，撤销按记录**原路返回**
- 「下载整理」页复用同一引擎，只是默认目录为「下载」文件夹

### 保留并重做
系统清理（22 个动态目标，默认只勾安全项）、空间清单（并行目录体积、可下钻）、文件搜索（多通配符/大小/时间/内容）、
程序卸载（注册表三处、无 shell 启动）、端口进程（psutil 直读 + 结束进程）、网络测试（TCP/UDP/端口扫描/域名解析）、文档加解密。

---

## 三、目录结构

```
DeskTool/
├─ run.py                 启动入口
├─ build.py               PyInstaller 打包（onedir）
├─ requirements.txt
├─ desktool/
│  ├─ paths.py            路径/权限/盘符探测（无硬编码）
│  ├─ config.py           JSON 配置
│  ├─ log.py              滚动日志
│  ├─ core/
│  │  ├─ models.py        dataclass 模型
│  │  ├─ safe_delete.py   安全删除 + 危险路径拦截
│  │  ├─ organizer.py     桌面整理引擎（plan/execute/undo）
│  │  ├─ cleaner.py       清理目标生成
│  │  ├─ scanner.py       体积地图 / 搜索 / 查重
│  │  ├─ uninstaller.py   卸载残留清理（注册表 + 安装目录 + 提权任务）
│  │  ├─ dctf.py          DCTF v2 加解密
│  │  └─ dpapi.py         DPAPI 凭据
│  ├─ services/
│  │  └─ sysinfo.py       端口/进程/已装程序/网络测试
│  └─ ui/
│     ├─ app.py           主窗口（9 个页签，懒加载）
│     ├─ theme.py         DPI + ttk 样式
│     ├─ taskrunner.py    统一任务调度
│     ├─ widgets.py       带勾选表格（右键回调 / 空态 / 列宽自适应）
│     ├─ fileops.py       右键菜单：打开/定位/重命名/移动/删除
│     ├─ base.py          页签基类
│     └─ tabs/            organize / cleanup / sizes / search / downloads / installs / ports / net / crypto
└─ tests/
   ├─ test_core.py        16 项 core 单测（搜索预算/匹配器/卸载清理）
   ├─ test_ui_smoke.py    9 个页签构建冒烟
   ├─ test_organize_ui.py 桌面整理端到端（预览→整理→撤销）
   └─ audit.py            37 项交互体检（右键菜单/文件操作/5 秒搜索/卸载清理）
```

---

## 四、运行与打包

```bash
pip install -r requirements.txt
python run.py                # 开发运行（实测 Python 3.14）
python tools/make_icon.py    # 重新生成图标 assets/app.ico + app.png
python build.py              # 打包 → dist/桌面小工具/（目录版，推荐）
python build.py --onefile    # 打包 → dist/桌面小工具_单文件.exe（单文件，便于分发）
```

### 已产出的 exe（Python 3.14 + PyInstaller 6.20 实测）

| 产物 | 体积 | 冷启动 | 说明 |
|---|---|---|---|
| `dist/桌面小工具/桌面小工具.exe` | 5.3 MB（整目录 33.5 MB） | 窗口就绪 **159 ms**，9 页签全建好 **538 ms** | 日常使用首选，误报更少 |
| `dist/桌面小工具_单文件.exe` | **16.5 MB** | 约 2 s（含自解压） | 双击即用，适合发给别人 |

- **图标**：`assets/app.ico`（16/24/32/48/64/128/256 七种尺寸）同时嵌入 exe 资源与窗口标题栏/任务栏；
  需要换皮肤时改 `tools/make_icon.py` 后重新生成。
- **版本信息**：exe 右键属性可见「桌面小工具 / 2.0.0.0 / 兰志杰」，由 `assets/version_info.txt` 提供。
- **自检**：产物目录执行 `桌面小工具.exe --selftest`，会写 `_selftest.txt`（窗口耗时 + 9 页签加载结果），
  打包后无需人工点界面即可判断是否健康。

数据目录：`%LOCALAPPDATA%\DeskTool\`
| 文件 | 用途 |
|---|---|
| `config.json` | 界面与整理偏好 |
| `secrets.dat` | DPAPI 加密后的密码（无明文） |
| `logs\desktool.log` | 滚动日志（1MB × 3） |
| `journals\organize_*.json` | 整理操作记录，供撤销 |

---

## 五、加密格式（DCTF v2）

```
[0:4]   "DCTF"
[4]     0x02                    版本
[5:21]  salt (16B, 随机)
[21:33] nonce (12B, 随机)
[33:]   AES-256-GCM 密文 + 16B tag
```
- 密钥 = `PBKDF2-HMAC-SHA256(密码, salt, 200000, 32B)`
- 头部（前 33 字节）作为 AAD 参与认证 → 改版本/盐/nonce 也会校验失败
- 密码错误与文件篡改都会抛 `ValueError("密码错误或文件已被篡改")`
- 无 magic 的旧文件按 v1 处理（MD5 + AES-CBC，前 16 字节 IV）**只读兼容**

---

## 六、测试

```
python tests/test_core.py         → 16/16 passed
python tests/test_ui_smoke.py     → 全部标签页构建通过
python tests/test_organize_ui.py  → 桌面整理端到端通过
python tests/audit.py             → 37 项功能全通（真实点击/右键/文件操作，不是"能导入就算过"）
```

`test_core.py` 覆盖：类别判定、整理计划/执行/撤销、最近使用保护、复制模式、同名冲突、DCTF v2 往返/错密码/篡改检测、
DCTF v1 兼容、DPAPI 明文不落盘、危险路径拦截、体积格式化、搜索匹配器/时间预算/结果上限、体积统计。

`audit.py` 是**交互级**体检：用 `event_generate("<Button-1>")` 真按鼠标点勾选框，逐个点各页主按钮，
验证整理（预览/执行/撤销）、清理扫描、目录分析、文件搜索（含 C 盘整盘 5 秒上限）、下载整理、程序列表、
端口列表、端口扫描、加密解密往返，以及**每个页签的右键菜单条目**、**重命名/移动/删除到回收站**、进入空间清单不弹错误框，
共 33 项。改 UI 后先跑它，比看截图可靠。

> 所有测试与截图脚本都会设置 `DESKTOOL_DATA_DIR` 到临时目录，**不污染真实 config / journal**，
> 所以跑完不会让程序"记住"测试用的临时桌面路径。

---

## 七、已知限制

1. 加解密为整文件读入内存，**> 2 GiB 直接拒绝**（文档场景够用，超大文件需分卷）。
2. v1 解密是尽力兼容（旧格式无 MAC，无法校验正确性）。
3. UDP 探测「无响应」不代表端口关闭，界面已注明。
4. 托盘图标（原版 `pystray`）未迁移，当前为普通窗口程序。
5. 提权（UAC）只对卸载与「打开位置」做了 `ShellExecuteW runas`，其余按现状提示需管理员。

---

## 八、本轮界面返工记录（用户反馈"乱、用不了"）

### 一个真 bug（这就是"功能用不了"的主因）

`TreeTable._on_click` 里调用了 `event.identify_region(...)` / `event.identify_column(...)` ——
这两个是 **Treeview 的方法，Event 对象上没有**。所以**点表格任何一处勾选都会抛 AttributeError**，
表现就是"勾选框点不动、点了没反应"。已改为 `self.tree.identify_region(event.x, event.y)`。

### 界面重做（视觉层）

| 项 | 之前 | 现在 |
|---|---|---|
| 导航 | 顶部一排 9 个标签挤在一起 | 左侧分组侧栏（常用 / 工具），选中项有蓝条 + 浅蓝底 |
| 层级 | 全部平铺，靠边框硬分 | 页头（标题+说明）→ 卡片 → 表格三步，统一 16/12px 间距 |
| 表格 | 列宽写死，长路径冲出单元格 | 按容器宽度等比分配 + 逐列像素测量中间省略（`elide`） |
| 勾选 | 靠 `☑/☐` 字符且点击崩溃 | 首列字符 + 真实点击切换 + 全选/全不选 |
| 长说明 | 挤在表格最后一列（200 多字被切） | 移到表格下方随选中行变化的说明行 |
| 加密页 | 右栏 `sticky="new"` 缺 `s`，与左栏不等高 | `nsew` 撑满；处理记录横跨两栏 |
| 网络页 | 表单贴卡片边缘，"本机 IP"被右边框裁掉 | 加 14px 内边距，左右留白一致 |
| 窗口 | 状态栏被 Notebook 挤成 0 高度 | 先建状态栏再建 Notebook |

### 顺带修的配置污染

- 截图/测试会把临时桌面路径写进 `config.json`，导致下次启动「源目录」指向已删除的 `%TEMP%`。
  现在 `_pick_target()` 会检测目标是否在临时目录/已失效，是则回退默认；
  测试脚本统一用 `DESKTOOL_DATA_DIR` 隔离，真实配置不再被写脏。

---

## 九、打包踩坑记录（下次改代码别踩）

1. **页签是懒加载的，必须 `--collect-submodules desktool`**，否则 PyInstaller 静态分析看不到
   `desktool.ui.tabs.*`，exe 一启动就报 `No module named 'desktool.ui.tabs'`（本次已踩，已写入 build.py）。
2. `--add-data` 在 Windows 上分隔符是 `;`：`assets;assets`。
3. 打包后 `resource_path()` 走 `sys._MEIPASS`，图标要跟着 `assets` 一起打进去，否则窗口只有默认羽毛图标。
4. `--onedir` 与 `--onefile` 体积/启动差异明显（33.5 MB / 159 ms vs 16.5 MB / ~2 s），日常用目录版。
5. 单文件版每次启动都会解压到 `%TEMP%\_MEIxxxx`，若被杀软拦截，加白名单或改用目录版。

---

## 十、本轮改动（按反馈逐条落地）

| # | 反馈 | 做法 |
|---|---|---|
| 1 | 「一键整理桌面」改名「桌面整理」 | 侧栏项、页头标题、按钮（开始整理）、配置注释、README 同步；`OrganizeOptions` 行为不变 |
| 2 | 查询结果要能右键打开目录、文档双击打开、右键删除/重命名/移动 | 新增 `ui/fileops.py`：统一菜单（打开 / 打开所在目录 / 资源管理器定位 / 重命名 / 移动到 / 复制路径 / 删除到回收站），`TreeTable` 增加右键回调（先选中被点的行）；搜索、空间清单、清理、下载整理、程序卸载、端口进程全部接入；删除走 `SHFileOperationW` 回收站，移动同名自动 `(2)`，重命名先做 Windows 非法字符/保留名校验 |
| 3 | 搜索支持全盘/指定盘符（默认 C 盘），5 秒内必须出结果 | 搜索范围改为「指定盘符（默认 C:）/ 全盘（动态枚举本地盘）/ 自定义目录」三选一；`scanner.search_files` 重写为**目录批次并行（最多 16 线程）+ 编译期匹配（endswith/startswith 取代 fnmatch）+ 硬时间预算**；`as_completed(timeout)` + `shutdown(wait=False)` 保证卡住的网络盘也不会拖过预算；超时/撞上限在摘要里明确标注 |
| 4 | 空间清单默认 AppData，且切进来不能报错 | 默认 `%LOCALAPPDATA%`（配置里的旧路径失效时自动回退）；进入即后台统计，**只在页内给提示、不弹错误框**；`size_map` 权限失败逐目录跳过；两次统计用令牌丢弃旧结果；新增「AppData(Local) / AppData(Roaming) / 用户目录 / 系统盘 C:」快捷位置 |

### 实测数据（本机 C 盘，约 39 万条目）

| 场景 | 结果 |
|---|---|
| `*.txt` 搜索（命中上限 2000） | 0.58 s |
| `*.zzz` 无命中，扫完全盘 | 3.1–3.5 s（不触发超时） |
| 预算 0.05 s 强制测试 | 0.06 s 返回，`timed_out=True` |
| 空间清单进入 AppData | 0.85 s 出 97 个子项，无弹窗 |
| `audit.py` | **33/33 通过** |

> 说明：全盘搜索默认跳过 `Windows / WinSxS / WindowsApps / AppData\Local\Packages / node_modules` 等
> 「文件极多但用户基本不搜」的目录，这是 5 秒内能返回的关键；需要时可以取消 `skip_system`（API 参数）。

---

## 十一、程序卸载：右键卸载 + 清注册表 + 删安装目录

> 用户要求：卸载要支持右键卸载，卸载时清理注册表及安装目录，且安装目录必须删除。

### 交互

| 入口 | 行为 |
|---|---|
| 主按钮「卸载并清理」 | 启动卸载程序 → 等它退出 → 删安装目录 → 清注册表残留 → 汇总报告 |
| 右键「卸载并清理残留」 | 同上（右键会先选中被点的行） |
| 右键「仅运行卸载程序」 | 回到旧行为，只调卸载程序，不动文件与注册表 |
| 右键「清理残留（安装目录 + 注册表）」 | 卸载程序跑过但没清干净时补刀，不启动卸载程序 |
| 无 `UninstallString` 的程序 | 提示后直接走「只清理残留」 |

执行前有确认框，逐条列出：要运行的卸载命令、要删的目录（含体积）、被跳过的目录及原因、
要清掉的注册表项（标注「卸载项 / 应用路径 / 缓存项」）。删除不可恢复，所以必须显式确认。

### 清理范围（`core/uninstaller.py`）

1. **安装目录**：取 `InstallLocation`，为空则退到卸载程序所在目录；两者嵌套时只保留最上层；
   删除前先结束从该目录启动的进程（psutil），只读/隐藏/系统属性文件去属性后重试 3 次。
2. **注册表**：
   - 三处 `Uninstall`（HKLM 64、HKLM 32、HKCU）按 `DisplayName` + `DisplayVersion` 匹配，补删卸载程序没删掉的条目（含子键递归）；
   - `App Paths` 中默认值指向安装目录的项；
   - `App Management\ARPCache` 中同名缓存项（控制面板「已安装程序」残留的来源）。
3. **安全边界**：盘根、Windows、Program Files 根、用户目录、Desktop/Downloads 等直接拒绝；
   直接挂在 Program Files 下的 `Microsoft / Common Files / Google / Tencent …` 等厂商目录判定为公共目录，不自动删并说明原因。
4. **权限**：HKLM 与 Program Files 常需管理员。首次清理在普通权限下进行，
   收集失败项后询问是否提权；提权通过 `--cleanup-job <job.json> --cleanup-result <result.json>`
   重新启动自身（UAC），子进程只做清理、不建界面，结果写回 JSON 由主进程展示。

### 实测

| 场景 | 结果 |
|---|---|
| 临时安装目录（4.6 KB，含子目录） | 目录删除、释放字节正确 |
| HKCU 测试卸载项（含子键） | 键与子键全部删除 |
| 真实列表 | 读到 77 个程序，右键菜单 6 项 |
| `audit.py` | **37/37 通过** |
| 提权子进程（不弹 UAC 直接调 `apply_job`） | 目录与注册表均清理成功，结果 JSON 完整 |
