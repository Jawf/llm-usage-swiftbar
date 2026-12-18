# llm-usage-swiftbar

在 macOS 菜单栏（SwiftBar）里展示大模型订阅的额度用量与本地 Token 消耗，订阅额度当前接入 **Qoder CN**，本地统计覆盖 **Qoder CN** 与 **Claude Code**，带进度条、额度明细和下拉菜单交互。

![llm-usage-swiftbar 菜单栏标题与下拉面板](docs/screenshot.png)

## 特性

- 菜单栏标题：`Qoder 45%`，仅百分比按用量档位上色（绿 <60% → 橙 60%–80% → 红 ≥80% 或耗尽），其余文字跟随系统外观；可切换为已用百分比与额度（`45% · 4.5k/10k`）/ 剩余百分比 / 剩余额度 / 仅图标
- 下拉面板、进度条与图标使用莫奈风低饱和色板（light / dark 两套配色）：鼠尾草绿与睡莲蓝、杏橘与赭金、陶土玫瑰与灰紫
- 说明：SwiftBar 2.1.1 的状态栏局部 ANSI 上色仅支持 16/256 色（`ansi=true` + `sfimage`），无法输出任意莫奈十六进制色；标题百分比使用最接近的绿 / 琥珀 / 红 ANSI 色，面板与进度条呈现完整莫奈配色
- 下拉面板：套餐与额度包名称、大号百分比、渐变圆角进度条、已用/总量、剩余额度、重置倒计时
- 支持多个额度桶（套餐额度、组织额度包、加量包、专属资源包）
- 下拉面板新增「本地 Token 用量」区块：按来源、模型、时间窗口和 Token 类型统计本机模型消耗，并附带近 14 天每日 Token 堆叠柱状图（青绿 Qoder CN · 杏橘 Claude Code，左旧右新）
- 菜单内直接切换刷新间隔（30 秒 / 1 分钟 / 5 分钟 / 15 分钟）与菜单栏显示方式
- 额度 <60% 绿色、60%–80% 橙色、≥80% 或耗尽红色（标题百分比、面板百分比、进度条一致）
- 纯 Python 3 标准库实现（加系统自带 `openssl` / `security`），无第三方依赖
- API 拉取失败时自动回退到最近一次缓存并标注「缓存」

## 本地 Token 统计

下拉面板中每个「模型 · 来源」展示以下维度：

| 维度 | 说明 |
| --- | --- |
| 来源 | `Qoder CN`（本地会话库）、`Claude Code`（本地会话 JSONL） |
| 模型 | Qoder CN 的模型别名映射为展示名（`dfmodel` → DeepSeek-Flash、`jmodel` → Step-5、`mmodel_latest` → MiniMax-M4、`qmodel_latest_preview` → Qwen4-Max-Preview）；Claude Code 使用 `message.model`（如 `claude-opus-5.5`） |
| 时间窗口 | 今日 / 近 7 天 / 近 14 天，按本机本地时区的自然日滚动统计（含今天） |
| Token 类型 | Claude Code 拆分输入、输出、缓存写入、缓存读取，总计为四者之和；Qoder CN 仅有 `turn_total_tokens`，展示总量 |
| 次数 | Qoder CN 为带 token 的轮次数；Claude Code 为按 `message.id` 去重后的响应条数 |

数据源与去重规则：

- **Qoder CN**：只读查询 `~/Library/Application Support/com.qodercn.app.stable/main.sqlite`，汇总 `chat_session_messages.turn_total_tokens`（关联 `chat_sessions.model`），按 `created_at` 换算本地时间归日
- **Claude Code**：扫描 `~/.claude/projects/**/*.jsonl` 中 `type=assistant` 且包含 `message.usage` 的记录；按 `message.id` 全局去重（跨文件、跨流式更新行只计一次），忽略 `<synthetic>` 和 0 token 记录，使用 `timestamp` 换算本地时间归日
- 本地统计结果缓存 20 秒，避免菜单每次打开都全量扫描 250MB+ 的 JSONL；缓存只包含聚合数字，不含对话内容

图表展示：

- 「本地 Token 用量」标题下方渲染一张 **近 14 天每日 Token 堆叠柱状图**（2x PNG，随浅/深色外观切换），横轴为本地日期「日」，从旧到新共 14 根柱
- 每根柱按来源堆叠：底层青绿为 Qoder CN，上层杏橘为 Claude Code；纵轴按窗口内单日峰值自动缩放，并绘制 0 / 50% / 100% 参考线
- 图表由 `llm_usage/pngbar.py` 用 Python 标准库直接绘制（zlib + struct + 5×3 点阵数字），不依赖第三方图形库；每日聚合数据同时写入 `local_stats.json`，`--json` 的 `local_stats.daily` 可直接查看

## 安装

```bash
cd llm-usage-swiftbar
./install.sh
```

脚本会读取 SwiftBar 的 `PluginDirectory`（默认 `~/Library/Application Support/SwiftBar/Plugins`，或当前 `defaults` 里配置的目录），把启动器安装为 `llm-usage.1m.sh`。SwiftBar 会自动发现新插件；若未立即出现，在 SwiftBar 菜单里选「Refresh All Plugins」。

## 使用

首次运行需要读取 Qoder CN 本地登录凭据：

- 插件会调用 `/usr/bin/security` 读取钥匙串条目 `Qoder CN App Safe Storage` / `Qoder CN App Key`
- **首次可能弹出系统钥匙串授权窗口，请选择「允许」**（如反复弹窗，可在「钥匙串访问」里把该条目的访问控制设为始终允许）
- 若提示登录过期，打开并重新登录 Qoder CN 即可

下拉菜单底部操作：

| 操作 | 说明 |
| --- | --- |
| 立即刷新 | 强制重新执行插件 |
| 刷新间隔 | 重命名插件文件改变 SwiftBar 调度周期，并记录到 `~/.config/llm-usage-swiftbar/interval` |
| 菜单栏显示 | 已用百分比 / 已用百分比与额度 / 剩余百分比 / 剩余额度 / 仅显示图标，写入 `~/.config/llm-usage-swiftbar/config.json` |
| 打开 Qoder CN | 打开应用 |
| 在网页中查看用量 | 打开 Qoder CN 用量页面 |

## 配置与数据位置

| 路径 | 内容 |
| --- | --- |
| `~/.config/llm-usage-swiftbar/config.json` | 菜单栏标题模式 |
| `~/.config/llm-usage-swiftbar/interval` | 最近选择的刷新间隔 |
| `~/Library/Caches/llm-usage-swiftbar/<provider>.json` | 最近一次额度用量快照（缓存，权限 600） |
| `~/Library/Caches/llm-usage-swiftbar/local_stats.json` | 本地 Token 聚合统计缓存（权限 600，不含对话内容） |

缓存只保存用量数据，不保存令牌或对话内容。联网/扫描后 20 秒内重复打开菜单会直接使用缓存结果，避免频繁请求接口、触发钥匙串弹窗或重复扫描 JSONL。

调试：

```bash
python3 bin/llm-usage-swiftbar --json        # 查看结构化数据（providers + local_stats）
LLM_USAGE_DEBUG=1 python3 bin/llm-usage-swiftbar  # stderr 诊断日志
```

环境变量（测试/定制用）：`QODERCN_AUTH_FILE`、`QODERCN_OPENAPI_BASE`、`QODERCN_KEYCHAIN_SERVICE`、`QODERCN_KEYCHAIN_ACCOUNT`、`LLM_USAGE_CONFIG_DIR`、`LLM_USAGE_CACHE_DIR`、`LLM_USAGE_QODER_DB`、`LLM_USAGE_CLAUDE_DIR`。

## 工作原理

1. 读取 `~/Library/Application Support/com.qodercn.app*/auth.v1.dat`（Electron `safeStorage` 格式：`v10` 前缀 + AES-128-CBC）
2. 通过 `/usr/bin/security` 取钥匙串密钥，用 PBKDF2-HMAC-SHA1（`saltysalt`, 1003 次, 16 字节）派生密钥，`/usr/bin/openssl` 在内存中解密得到令牌
3. 携带 `Authorization: Bearer <token>` 请求 `GET https://openapi.qoder.com.cn/sash/api/v2/me/usage`
4. 将响应归一化为 `UsageSnapshot`，由渲染器输出 SwiftBar 菜单协议文本

令牌只在内存中短暂存在，不落盘、不打印、不调用刷新接口，不会改动 Qoder CN 自身登录状态。

## 项目结构

```
bin/llm-usage-swiftbar        # CLI 入口（SwiftBar 调用）
plugin/llm-usage.1m.sh        # SwiftBar 启动器模板（安装时写入项目路径）
install.sh                    # 安装/更新到 SwiftBar 插件目录
llm_usage/
  models.py                   # QuotaWindow / UsageSnapshot / ProviderResult
  providers/qodercn.py        # Qoder CN 凭据读取、API 请求、响应映射
  providers/__init__.py       # Provider 注册表
  service.py                  # TTL 缓存与失败回退
  cache.py                    # 额度快照与本地统计缓存
  local_stats.py              # 本地 Qoder CN / Claude Code Token 统计
  config.py                   # 用户配置
  pngbar.py                   # 纯标准库 PNG 进度条与每日 Token 堆叠柱状图渲染
  render.py                   # SwiftBar 菜单文本渲染
  cli.py                      # 参数、JSON 输出、异常兜底
tests/test_llm_usage.py       # 单元测试
```

## 接入新的模型订阅

1. 在 `llm_usage/providers/` 新建模块，提供 `id / name / short_name / icon / app_name / usage_url / error_hint` 和 `fetch(now) -> UsageSnapshot`
2. 在 `llm_usage/providers/__init__.py` 的 `get_providers()` 中注册
3. 渲染层与缓存按 provider 自动处理，多 provider 之间自动用分隔线隔开

## 测试

```bash
python3 -m unittest discover -s tests -v
```

## 已知限制

- 仅支持 macOS（SwiftBar 与 Qoder CN 凭据存储均依赖 macOS 钥匙串）
- Qoder CN 应用更新若调整凭据格式或接口字段，可能需要在 `providers/qodercn.py` 跟进
- 企业版 `displayMode == "enterprise"` 时接口只返回后台入口，插件会提示前往管理后台
- 本地统计依赖 Qoder CN 主库表结构（`chat_session_messages.turn_total_tokens`、`chat_sessions.model`）与 Claude Code JSONL 字段；应用升级若调整格式需在 `local_stats.py` 跟进
- 未在 Qoder CN 未登录、登录过期、网络异常、本地库缺失或 JSONL 损坏等场景下逐一做实机 UI 验证（逻辑有单元测试覆盖）
