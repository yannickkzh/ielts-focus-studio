<div align="center">
  <img src="assets/icon.png" width="88" alt="IELTS Focus Studio Icon" />
  <h1>IELTS Focus Studio（雅思专注台）</h1>
  <p>极简黑白 · 离线优先 · 面向所有备考雅思的人群，特别照顾到 ADHD 同学的 Windows 专注桌面工作台（通用公版 v2.5.1）</p>
  <p>
    <img src="https://img.shields.io/badge/Platform-Windows%2010%2F11-111111?style=flat-square" />
    <img src="https://img.shields.io/badge/Version-v2.5.1-111111?style=flat-square" />
    <img src="https://img.shields.io/badge/Python-3.10%2B-3776AB?style=flat-square" />
    <img src="https://img.shields.io/badge/Shell-pywebview%20(WebView2)-10B981?style=flat-square" />
    <img src="https://img.shields.io/badge/License-MIT-666668?style=flat-square" />
  </p>
</div>

<p align="center">
  <img src="assets/preview.png" alt="纯白昼间模式 与 炭黑夜间模式 双主题预览" width="100%" />
</p>

---

## 为所有雅思考生设计，特别照顾到 ADHD 同学

- **反任务瘫痪的极简黑白设计**：默认纯白纸感（`#FFFFFF`）与炭黑夜间（`#0C0C0E`）双主题一键切换；首屏只保留 **极简计时器 / 快速记录卡 / 今日作战清单**，砍掉压抑的红线警报与满屏焦虑图表。
- **全程零打字记录**：不靠复杂语法指令，鼠标点选科目、时长与对题数滑块即可 3 秒落分归档，并支持 **撤销**。
- **离线优先、永不丢数据**：基于 `pywebview`（Windows 原生 Edge WebView2）套壳，数据实时原子写入本地 `ielts_memory.json` + `tracker.csv` + `backups/` 每日自动备份。
- **人人可自定义（零预置私人数据）**：首次启动弹出 **30 秒初始化引导向导**，自由设定目标考试日期、考试类型（**学术类 A / 培训类 G**）、目标总分（**5.5–8.0**）、可选 **单科最低要求**、日常学习时长、换日时间（`00:00 / 02:00 / 04:00`）与起始四科水平。
- **刷题战绩一键导入（v2.5.1 新增，适配九分学长等）**：无需账号密码、不爬第三方服务器，提供两种零风险方式：
  1. **结果页文字一键粘贴解析**：复制对题数/用时文本，自动识别单篇/全套、换算 A/G 类雅思分并预览确认入库；
  2. **浏览器一键同步书签（Bookmarklet）**：做完题点一下收藏夹书签，通过本机 `127.0.0.1` 推送到软件待确认队列（断连自动复制剪贴板双保险）。
- **极简国产友好联网小工具（v2.5.0 重构，全可选、默认离线）**：在「数据与手册」页拆成 4 张独立折叠卡片，点哪张开哪张，彻底去掉复杂的黑话堆砌：
  1. **AI 助教（DeepSeek / 豆包火山方舟 / Kimi / 通义千问）**：支持 **免配置一键复制发网页版白嫖**，也支持 **直连 API** 在软件内生成今日作战清单、批改作文、生成口语素材（内置豆包 3 步连接教程）；
  2. **云备份（百度网盘 / 夸克 / 阿里云盘 / OneDrive / 坚果云）**：首推 **本地网盘同步文件夹** 加密备份（零 API 零密钥，网盘客户端自动上传），坚果云 WebDAV 收进折叠进阶项；
  3. **打卡提醒（钉钉 / 飞书 / 微信 Server酱 / Bark / Telegram / Discord）**：先点品牌按钮，只显示该品牌要填的 1–2 个框 + 30 秒图文步骤 + 一键发送测试；
  4. **雅思题库搜索与公开话题索引**：关键词一键直达 B站精听、知乎、小红书、IELTS Liz / Simon 与雅思官方样例（不含版权原题），内置公开口语/写作母题，点一下直接送给 AI 助教；
  5. **进阶选项（默认收起）**：保留 GitHub 私有 Gist、伴读/伴侣监督网页推送（AES-256-GCM 脱敏加密 + `viewer.html`）与静默更新检查。
- **纯离线智能排课引擎（v2.3.0 新增，零 AI / 零联网）**：根据引导填写的四科水平、目标分、考试类型（A/G 类）、剩余阶段与今日可用时长，自动生成分档分阶段的每日作战清单与剑桥真题游标；支持一键 **「60m 低电量保底」**，同时不覆盖手动/AI 写入的任务。
- **可联动 AI 助手的本地任务表**：如果使用本地 AI 工具，只需编辑 `daily_plan.json`，桌面端每 3 秒自动热刷新「今日作战清单」；完成计时后自动打勾回写。

---

## 核心功能

- **纯白 / 炭黑双主题**：记住上次偏好，无深色闪屏。
- **离线自动排课（`plan_generator.py`）**：
  - 自动按基础分为 4 档（**筑基 / 突破 / 冲高 / 稳分**）× 3 阶段（**S1 基础筑基 / S2 题型强攻 / S3 考前冲刺 + 每周全模日**），区分 **A 类图表** 与 **G 类书信**；
  - 剑桥真题册号游标（`C10–C19`）每日自动推进，并将最近 7 天高频 `top_error_tag` 自动写入对应任务达标线；
  - 右上角「**自动排课 ▾**」支持按今日时长重排、**60m 低电量保底** 与 **滚动重排未来 7 天**。
- **今日作战清单（不限 3 条）**：支持按 `上午 / 下午 / 晚间` 分组、切换 `保底 / 冲刺` 优先级、添加自定义任务及达标验收线，并支持双击原地修改文字或分钟数。
- **三步点选快速记录卡**：
  - 科目：`听力 / 阅读 / 写作 / 口语 / 背词 / 其他 / 睡眠`
  - **单篇练习 vs 全套 40 题模考严格分离**：单篇（10 / 13 / 14 / 20 / 自定义题数）仅作参考估算存入 `practice_logs`，绝不污染模考基线与达标概率。
  - **严格区分 A 类 / G 类阅读换算表**：例如做对 `30/40` 题时，A 类为 `7.0`，G 类为 `6.0`。
  - 背词支持非必填 **新学 / 复习词数**，睡眠自动切换 `6.0h–8.0h` 快捷档。
- **极简计时器 + 离线褐噪音**：
  - 支持 `15 / 25 / 40 / 60m`、正计时与自定义分钟。
  - 纯 Web Audio API 实时合成 **Brown Noise（褐噪音）**（380 Hz 低通滤波），离线零外部音频依赖。
  - **1 秒结算浮层**：倒计时结束原地弹出，可选对题数、专注状态（稳 / 一般 / 分心）及非必填头号错因标签。
- **高分屏迷你悬浮条（Mini Mode）**：一键缩小为逻辑 `380×76` 无边框置顶悬浮条（自动适配 100%–200% DPI），支持按住拖动与展开快捷补录。
- **防丢与防熬夜串天设计**：
  - **可配置换日时间**：设置里可选 `00:00 / 02:00 / 04:00`（默认 `04:00`，熬夜到凌晨不会串天）。
  - **单实例互斥锁**：防双击多开导致本地 JSON / CSV 相互覆盖（且与个人定制版物理隔离）。
  - **未完成倒计时自动恢复 + 退出二次防误触确认**。
- **通用动态蒙特卡洛估算引擎（`probability_model.py`）**：
  - 覆盖 `3.5–8.5` 分段递增提分曲线（高分段尤其是写作/口语 6.5+ 难度显著陡增）。
  - 支持任意目标总分（按雅思官方进位公式 `target_sum = target_overall × 4 - 1.0`）与可选 **单科最低分要求（`min_band`）**。
  - 自动读取 `tracker.csv` 最近 7 个有效学习日的真实学时与睡眠平滑校准；同时显示 **真实校准概率** 与 **理论计划概率**，并明确标注 *“基于工时与历史打卡的统计估算，仅供参考”*。

---

## 下载与快速开始（Windows）

### 方式一：下载免安装单文件版 / 便携版（推荐）

前往 [GitHub Releases](https://github.com/yannickkzh/ielts-focus-studio/releases) 下载 `v2.5.1`：

| 文件 | 适用场景 | 数据存储位置（自动识别） |
| --- | --- | --- |
| `IELTS-Focus-Studio-v2.5.1.exe` | 放桌面直接双击运行（不弄脏桌面） | `%LOCALAPPDATA%\IELTSFocusStudio\` |
| `IELTS-Focus-Studio-v2.5.1-Portable.zip` | 绿色便携包（含 `IELTS-Focus-Studio.exe` + 空 `portable.mode` + `README.md` + `LICENSE`，解压双击即用） | 同级 `.\data\` |

> **自动双模式存储规则**：程序启动时会自动检测同级目录是否存在 `portable.mode` 文件或 `data\` 文件夹。存在即进入**便携模式**写入 `.\data\`；否则进入**标准模式**写入 `%LOCALAPPDATA%\IELTSFocusStudio\`。在软件「数据与手册」页可随时点击 **「打开目录」** 查看文件。

#### Windows SmartScreen 提示说明
由于开源单文件 `.exe` 未购买商业代码签名证书，Windows Defender / SmartScreen 首次运行时可能弹出蓝框提示“Windows 已保护你的电脑”：
1. 核对 Release 页面附带的 **SHA256 校验值**（PowerShell 执行 `Get-FileHash .\IELTS-Focus-Studio-v2.5.1.exe -Algorithm SHA256`）；
2. 确认无误后，点击 **「更多信息」→「仍要运行」** 即可。

### 方式二：从源码运行（开发者推荐）

环境要求：Windows 10 / 11（自带 Edge WebView2 Runtime）、Python 3.10+。

```powershell
git clone https://github.com/yannickkzh/ielts-focus-studio.git
cd ielts-focus-studio
pip install -r requirements.txt
pythonw app_desktop.py
```

- **一键生成桌面快捷方式（可选）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\setup_shortcut.ps1
  ```
- **自行打包 `.exe`（可选）**：
  ```powershell
  powershell -ExecutionPolicy Bypass -File .\build_exe.ps1
  ```

---

## 与 AI 助手联动 `daily_plan.json`

任意本地 AI 编程助手（如 Antigravity / Cursor / Claude Code 等）只需更新数据目录下的 `daily_plan.json`，桌面端会在 3 秒内自动热刷新：

```json
{
  "updated_at": "2026-12-28T08:00:00",
  "source": "ai-coach",
  "plans": {
    "2026-12-28": [
      {
        "id": "d01-1",
        "slot": "上午",
        "priority": "must",
        "title": "听力限时练习 + 错句精听",
        "criteria": "完成后标出错因标签",
        "subject": "L",
        "minutes": 40,
        "done": false
      },
      {
        "id": "d01-2",
        "slot": "下午",
        "priority": "must",
        "title": "阅读限时 1 篇 + 同义替换摘录",
        "criteria": "严格计时并核对答案",
        "subject": "R",
        "minutes": 25,
        "done": false
      }
    ]
  }
}
```

- `subject` 支持：`L`（听力）/ `R`（阅读）/ `W`（写作）/ `S`（口语）/ `V`（背词）/ `T`（其他）。
- `slot` 支持：`上午` / `下午` / `晚间`（可留空）。
- `priority` 支持：`must`（保底必做）/ `boost`（冲刺加练）。
- 在软件中点击任务「开始」并完成结算后，会自动将对应任务的 `done` 设为 `true` 并写回文件。

---

## 隐私与本地数据说明

所有学习记录均**仅保存在你的本地电脑**，不联网、不遥测、不包含任何账号体系：
- `ielts_memory.json`：专注会话、单篇练习日志、模考成绩、设置与未完成倒计时状态
- `tracker.csv`：动态生成（自开始日至考试日）的每日追踪汇总表，可直接用 Excel 打开
- `daily_plan.json`：每日作战清单（支持 AI 热更新）
- `backups/`：自动按日备份（保留近 60 天）

## License

[MIT](LICENSE)
