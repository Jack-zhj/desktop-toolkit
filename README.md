# 桌面小工具 DesktopToolkit

[![License: MIT](https://img.shields.io/badge/License-MIT-green.svg)](LICENSE)
[![Platform](https://img.shields.io/badge/platform-Windows%2010%2F11-lightgrey.svg)](#已知限制)
[![Python](https://img.shields.io/badge/python-3.10%2B-blue.svg)](requirements.txt)

一款 Windows 桌面运维工具箱：整理桌面、清理垃圾、查空间占用、搜文件、卸载程序、看端口、测网络、加密文档。
纯 Python + Tkinter 实现，无第三方 UI 框架，打包后单文件即可分发。

- **零外部依赖 UI**：只用标准库 `tkinter`，启动快、体积小
- **安全优先**：删文件走回收站 API，不用 `shell=True` 拼命令，密码经 DPAPI 加密落盘
- **可撤销**：桌面/下载整理全程记录，一键按原路径回滚

---

## 功能一览

| 页签 | 能力 |
|---|---|
| **桌面整理** | 按 12 类（图片/视频/音频/文档/表格/演示/压缩包/安装包/代码/电子书/字体/镜像）归档到子文件夹；先预览方案再执行；快捷方式与文件夹留在桌面；可保留最近 N 天修改的文件；支持撤销 |
| **系统清理** | 22 个动态推导的清理目标（临时文件、缩略图缓存、回收站、浏览器缓存等），默认只勾选安全项，可逐项查看体积 |
| **空间清单** | 并行统计目录体积，可逐层下钻，快速定位大文件与大目录 |
| **文件搜索** | 按文件名通配符 / 大小 / 修改时间 / 内容匹配；可选指定盘符、全盘或自定义目录；硬性时间预算，超时明确提示 |
| **下载整理** | 与桌面整理同一引擎，默认作用于「下载」文件夹 |
| **程序卸载** | 读取三处注册表卸载项；支持右键「卸载并清理残留」——运行卸载程序后继续删除安装目录、清理 `Uninstall` / `App Paths` / `ARPCache` 残留，需管理员时走 UAC 重启自身 |
| **端口进程** | 基于 `psutil` 直读监听端口、连接与所属进程，支持结束进程、复制、筛选 |
| **网络测试** | TCP/UDP 连通性探测、端口扫描、域名解析、本机地址一览 |
| **文档加密** | DCTF v2 格式整文件加密（AES-256-GCM）；加密件按原目录结构集中存到你指定的位置（首次询问一次，之后沿用），原文件转为隐藏；解密时按记录还原回原路径并恢复显示 |

所有带表格的页签都支持右键菜单：打开、打开所在目录、资源管理器定位、重命名、移动到、复制路径、删除到回收站。

---

## 界面

| 桌面整理 | 系统清理 | 空间清单 |
|---|---|---|
| ![桌面整理](docs/tab_organize.png) | ![系统清理](docs/tab_cleanup.png) | ![空间清单](docs/tab_sizes.png) |

| 文件搜索 | 程序卸载 | 端口进程 |
|---|---|---|
| ![文件搜索](docs/tab_search.png) | ![程序卸载](docs/tab_installs.png) | ![端口进程](docs/tab_ports.png) |

| 网络测试 | 文档加密 | 下载整理 |
|---|---|---|
| ![网络测试](docs/tab_net.png) | ![文档加密](docs/tab_crypto.png) | ![下载整理](docs/tab_downloads.png) |

---

## 快速开始

环境：Windows 10/11，Python 3.10+（开发实测 3.14）。依赖只有两个：

```bash
pip install -r requirements.txt      # psutil, pycryptodome
python run.py                        # 开发运行
```

打包（PyInstaller）：

```bash
python build.py              # 目录版 → dist/桌面小工具/，启动快，推荐日常使用
python build.py --onefile    # 单文件 → dist/桌面小工具_单文件.exe，便于分发
python tools/make_icon.py    # 重新生成图标 assets/app.ico / app.png
```

打包后可自检，无需手动点界面：

```bash
dist\桌面小工具\桌面小工具.exe --selftest
# 输出 _selftest.txt：窗口就绪耗时 + 各页签加载结果
```

| 产物 | 体积 | 冷启动 |
|---|---|---|
| 目录版 `桌面小工具.exe` | 5.3 MB（整目录 33.5 MB） | 窗口就绪 ~160 ms |
| 单文件 `桌面小工具_单文件.exe` | 16.5 MB | 约 2 s（含自解压） |

---

## 架构

三层拆分，`core` 不依赖 Tk、可独立单测：

| 层 | 职责 | 模块 |
|---|---|---|
| `core/` | 纯逻辑：整理、清理、扫描、加解密、卸载残留、安全删除 | `organizer` `cleaner` `scanner` `uninstaller` `dctf` `dpapi` `safe_delete` `models` |
| `services/` | 系统信息编排：端口、进程、已装程序、网络 | `sysinfo` |
| `ui/` | 视图层：主题、任务调度、通用控件、9 个页签 | `app` `theme` `taskrunner` `widgets` `base` `fileops` `tabs/*` |

```
DeskTool/
├─ run.py                  启动入口
├─ build.py                PyInstaller 打包（onedir / onefile）
├─ desktool/
│  ├─ paths.py             路径/盘符/权限探测（不硬编码任何用户路径）
│  ├─ config.py            JSON 配置读写
│  ├─ log.py               滚动日志
│  ├─ core/                业务逻辑（无 UI 依赖）
│  ├─ services/            系统信息采集
│  └─ ui/                  界面与交互
├─ tests/                  单测 / 冒烟 / 交互体检 / 截图脚本
└─ tools/                  图标生成、窗口抓取、单页截图
```

**几个设计取向**

- **任务调度统一**：`TaskRunner` 用「线程池 + 队列 + 定时批量刷新」，所有耗时操作共用一套取消机制，界面线程不阻塞。
- **页签懒加载**：启动只构建当前页，其余按需 `import`，冷启动不做全量初始化。
- **长列表只重排可视行**：表格滚动时只更新视口内的十几行，几万条结果拖动也不卡。
- **危险操作先预览**：清理、整理、卸载、删除都在执行前列出影响清单并要求确认。

---

## 安全设计

| 关注点 | 做法 |
|---|---|
| 删除文件 | 统一走 `SHFileOperationW` 回收站，可找回；不使用 `del` / `rmdir` / `shell=True` |
| 危险路径 | 盘根、Windows、Program Files 根、用户目录、桌面、下载等直接拒绝删除；厂商公共目录（`Microsoft`/`Common Files` 等）拒绝自动删并说明原因 |
| 密码存储 | Windows DPAPI 加密后写入 `secrets.dat`，磁盘上不存在明文 |
| 文件加密 | AES-256-GCM + 随机盐/nonce，头部参与认证，密码错误与篡改同样报错 |
| 原文件 | 加密后只加隐藏属性、不删除；解密时写回原路径并一律清除隐藏位（无论加密前是否隐藏，解密后都可见） |
| 清理目标 | 全部由环境变量与系统 API 推导，不写任何注册表项 |
| 卸载残留 | 只处理与目标程序 `DisplayName`/`DisplayVersion` 匹配的项，不误删同厂商其它程序 |

---

## 加密格式 DCTF v2

```
[0:4]   "DCTF"
[4]     0x02                 版本
[5:21]  salt   (16B, 随机)
[21:33] nonce  (12B, 随机)
[33:]   AES-256-GCM 密文 + 16B tag
```

- 密钥 = `PBKDF2-HMAC-SHA256(密码, salt, 200000, 32B)`
- 前 33 字节头部作为 AAD 参与认证，改版本/盐/nonce 也会校验失败
- 密码错误与文件篡改统一抛 `密码错误或文件已被篡改`，不区分原因（避免泄露信息）
- 早期无 magic 的旧格式按 v1 读取（AES-CBC），**只读兼容**，新写入一律 v2

---

## 测试

```bash
python tests/test_core.py          # 核心逻辑单测，16 项
python tests/test_ui_smoke.py      # 9 个页签构建冒烟
python tests/test_organize_ui.py   # 桌面整理端到端：预览 → 执行 → 撤销
python tests/audit.py              # 交互体检：真实点击、右键菜单、文件操作、搜索预算
```

`audit.py` 不是「能 import 就算过」：它用 `event_generate` 模拟真实鼠标点击，逐个点各页主按钮，
验证整理三步骤、清理扫描、目录分析、文件搜索、程序列表、端口扫描、加解密往返，
并检查每个页签的右键菜单、重命名/移动/删除到回收站是否正常。

> 所有测试通过 `DESKTOOL_DATA_DIR` 指向临时目录，不会污染真实配置与整理记录。

**性能参考**（约 39 万条目的 C 盘）

| 场景 | 结果 |
|---|---|
| `*.txt` 搜索（上限 2000 条） | 0.58 s |
| `*.zzz` 无命中、扫完全盘 | 3.1–3.5 s |
| 强制 0.05 s 预算 | 0.06 s 返回并标记超时 |
| 进入 AppData 空间清单 | 0.85 s 出 97 个子项 |

全盘搜索默认跳过 `Windows / WinSxS / WindowsApps / AppData\Local\Packages / node_modules`
这类「文件极多但基本不会被搜」的目录，这是能在数秒内返回的关键；需要时可通过参数关闭。

---

## 数据目录

运行期文件集中在 `%LOCALAPPDATA%\DeskTool\`：

| 文件 | 用途 |
|---|---|
| `config.json` | 界面与整理偏好 |
| `secrets.dat` | DPAPI 加密后的密码（无明文） |
| `logs\desktool.log` | 滚动日志（1 MB × 3） |
| `journals\organize_*.json` | 整理操作记录，供撤销回滚 |
| `journals\crypto_index.json` | 加密件与原路径的对应关系，解密时据此还原 |

---

## 已知限制

1. 加解密整文件读入内存，**超过 2 GiB 直接拒绝**（文档场景足够，超大文件需分卷）
2. v1 旧格式解密为尽力兼容——旧格式无 MAC，无法校验完整性
3. UDP 探测「无响应」不等于端口关闭，界面已注明
4. 暂无托盘图标，为普通窗口程序
5. 提权仅用于卸载与「打开位置」（`ShellExecuteW runas`），其余操作在普通权限下提示管理员
6. 隐藏属性不等于脱密——加密后原文件只是被设为隐藏，在资源管理器打开「显示隐藏文件」后依然可见、也能被直接打开。本工具不提供「加密后删除原文件」的选项：如需让明文离开磁盘，请加密后自行删除原文件（索引仍记录着原路径，解密会按原路径写回）

仅在 Windows 上测试；界面依赖 Win32 API（DPI 感知、回收站、DPAPI），其他平台不可用。

---

## 许可

本项目基于 [MIT License](LICENSE) 开源，Copyright (c) 2026 Jack-zhj。

可以自由使用、修改、分发，包括商业用途，保留版权声明即可。软件按「现状」提供，不附带任何担保。
