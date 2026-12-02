<div align="center">

<img src="web/assets/app.svg" alt="StarRailRunner" width="84" height="84" />

# ✦ StarRailRunner

**【StarRailHub 生态】崩坏：星穹铁道自动化刷本执行器前端**

零内置游戏数据 · 共享 StarRailCore 底库与 StarRailCalc 计划 · 安全原子配置三月七小助手 · 支持 Toolbox 多标签内嵌

[![Release](https://img.shields.io/github/v/release/MingShengZouZu/StarRailRunner?label=Release&color=e4c378&style=flat-square)](https://github.com/MingShengZouZu/StarRailRunner/releases)
[![Platform](https://img.shields.io/badge/Platform-Windows%2010%2F11-6ea8fe?style=flat-square)](#4-快速开始普通用户)
[![License](https://img.shields.io/badge/License-MIT-8f9bb2?style=flat-square)](LICENSE)

[界面预览](#1-界面预览) · [生态全家桶](#2-starrailhub-生态全家桶导航) · [核心功能与边界](#3-核心功能与解耦边界) · [快速开始](#4-快速开始普通用户) · [开发与打包](#5-目录结构与开发测试打包)

</div>

---

## 1. 界面预览

![StarRailRunner 主界面：星穹黑金无边框桌面端](docs/screenshots/main.png)

> 遵循 **StarRailHub Design System v1（星穹黑金智库）** 与 [CONTRACT.md v2.3.3](https://github.com/MingShengZouZu/StarRailCore/blob/main/docs/CONTRACT.md)，采用深空黑金暗色无边框桌面端与等宽数字排版，支持独立运行与 `StarRailToolbox` 多标签页无感内嵌。

---

## 2. StarRailHub 生态全家桶导航

```mermaid
flowchart TB
    Core["StarRailCore<br/>0 号纯数据底库与三层分包"]
    DataRoot[("<dataRoot><br/>data/ + user/inventory.json + user/farm_plan.json")]
    TB["StarRailToolbox :8730<br/>可选模块管家 / 多标签内嵌工作台"]
    MD["StarRailMagicData :8731<br/>纯视觉图鉴观察前端"]
    Calc["StarRailCalc :8732<br/>养成计算与刷取规划"]
    OCR["StarRailOCR :8733<br/>零点击背包与开拓力 OCR"]
    Runner["StarRailRunner :8734<br/>自动化刷本执行器（当前仓库）"]

    Core -->|按需分包同步| DataRoot
    TB -.->|管理 / 内嵌宿主| MD & Calc & OCR & Runner
    DataRoot --> MD & Calc & OCR & Runner
    Calc -->|farm_plan.json| DataRoot
    OCR -->|inventory.json| DataRoot
```

| 生态模块 | 仓库 | 职责定位 | 默认端口 |
| :--- | :--- | :--- | :--- |
| `StarRailCore` | [MingShengZouZu/StarRailCore](https://github.com/MingShengZouZu/StarRailCore) | 0 号纯数据底库与三层按需分包、全生态契约总源 | 无 |
| `StarRailToolbox` | [MingShengZouZu/StarRailToolbox](https://github.com/MingShengZouZu/StarRailToolbox) | 可选模块管家、多源下载器与多标签内嵌工作台 | `127.0.0.1:8730` |
| `StarRailMagicData` | [MingShengZouZu/StarRailMagicData](https://github.com/MingShengZouZu/StarRailMagicData) | 纯视觉图鉴观察前端（角色 / 光锥 / 遗器 / 行迹图） | `127.0.0.1:8731` |
| `StarRailCalc` | [MingShengZouZu/StarRailCalc](https://github.com/MingShengZouZu/StarRailCalc) | 独立养成材料计算与刷取规划工作台 | `127.0.0.1:8732` |
| `StarRailOCR` | [MingShengZouZu/StarRailOCR](https://github.com/MingShengZouZu/StarRailOCR) | 零点击背包材料与开拓力 OCR 识别工具 | `127.0.0.1:8733` |
| **`StarRailRunner`** | **[MingShengZouZu/StarRailRunner](https://github.com/MingShengZouZu/StarRailRunner)** | **自动化刷本执行器前端（驱动三月七小助手刷本）（当前仓库）** | **`127.0.0.1:8734`** |

> 全生态架构、共享目录协议、内嵌宿主规范与统一视觉语言均以唯一规范源 [StarRailCore/docs/CONTRACT.md](https://github.com/MingShengZouZu/StarRailCore/blob/main/docs/CONTRACT.md) 为准。

---

## 3. 核心功能与解耦边界

- **零内置游戏数据**：直接消费 `<dataRoot>/data/` 中的 `StarRailCore` 底库（`core-meta` + `icons-common`），缺底库时展示引导页与目录切换，不白屏、不崩溃。
- **跨模块无缝联动**：可直接导入 `<dataRoot>/user/farm_plan.json`（由 `StarRailCalc` 产出），并可选按 `<dataRoot>/user/inventory.json` 扣减背包已有材料、展示当前开拓力（上限 `300`）。
- **安全可恢复的小助手配置写入**：自动探测三月七小助手目录（完整兼容中文路径）；写 `config.yaml` 前强制检查小助手忙碌/GUI 占用态，保留原文件注释，先备份、校验再经同目录临时文件原子替换；若启动后立即异常退出则自动原子恢复旧配置。
- **管理员权限安全基线**：仅绑定 `127.0.0.1:8734`，高危写/执行接口强制校验本机 `Host`、`Origin`（放行自身与 `StarRailToolbox` `:8730`）、`Content-Type: application/json` 与同源随机会话令牌。
- **双模式运行与清晰边界**：专注刷本编排与外部小助手调度，不内置游戏素材、不做图鉴展示或 OCR 识别；支持独立无边框 `pywebview` 窗口与 `--no-gui` + `?embedded=1` 内嵌模式（内嵌态不依赖 `window.pywebview`）。

---

## 4. 快速开始（普通用户）

### 方式 A：通过 StarRailToolbox 一键安装（推荐）
1. 打开 **StarRailToolbox**，在「模块商店」中找到 **StarRailRunner（刷本执行器）** 点击安装。
2. Toolbox 会自动同步所需的 `StarRailCore` 底库分包（`core-meta`、`icons-common`），安装完成后即可在内嵌标签页或独立窗口中直接启动。

### 方式 B：独立绿色版运行
1. 前往 [Releases](https://github.com/MingShengZouZu/StarRailRunner/releases) 下载 `StarRailRunner-<版本号>-release.zip`（首次使用请下载完整包而非 `app-patch.zip`）。
2. 解压至任意非系统盘目录，双击 `StarRailRunner.exe` 启动。
3. 若本机尚未配置 `<dataRoot>`，在引导页指定共享总目录（如 `D:\StarRailHubData`）即可自动写入 `%LOCALAPPDATA%\StarRailHub\bootstrap.json` 与全生态共享。

---

## 5. 目录结构与开发、测试、打包

```text
StarRailRunner/
├── StarRailRunner.exe           # 主执行程序（位于根目录，双击即启动）
├── StarRailRunner.exe.config    # .NET 远程源加载配置 (防 Zone.Identifier 报错)
├── _internal/                   # PyInstaller --onedir 运行时目录
├── module.json                  # StarRailToolbox 模块清单 (id: runner, port: 8734)
├── AGENTS.md                    # 仓库开发铁律与生态规范门禁
├── scripts/                     # 启动脚本 (runner_app.py)、打包脚本 (build.py) 与依赖清单
├── starrail_runner/             # 轻 Hub 协议、领域计算、小助手适配器、安全 HTTP 服务
├── web/                         # StarRailHub Design System v1 前端与全家桶图标
└── tests/                       # 自动化单元测试与安全边界测试
```

```powershell
# 本地源码启动（独立无边框窗口）
python scripts/runner_app.py

# 本地无窗口模式启动（供 StarRailToolbox 多标签内嵌调试）
python scripts/runner_app.py --no-gui --port 8734

# 运行完整自动化测试
pytest -q

# 运行生态跨仓规范体检（发版前必跑）
python ../StarRailCore/scripts/check_repo_contract.py . --strict

# 构建根目录主程序与双包发行资产（release.zip + app-patch.zip + .sha256）
python scripts/build.py
```

---

## 6. 免责声明与开源协议

- 本项目所展示的游戏名称、角色、光锥、材料及图标版权均归 **米哈游（HoYoverse）** 所有，本项目仅作为非商业开源工具与自动化前端调度器使用。
- 自动化执行能力基于第三方开源项目 [March7thAssistant（三月七小助手）](https://github.com/moesnow/March7thAssistant)，请遵守相关使用条款。
- 本项目代码基于 [MIT License](LICENSE) 开源，生态架构遵循 [StarRailCore CONTRACT.md v2.3.3](https://github.com/MingShengZouZu/StarRailCore/blob/main/docs/CONTRACT.md)。
