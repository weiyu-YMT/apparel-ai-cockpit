---
version: alpha
name: Atelier Jewel
description: 服装多渠道 AI 协同驾驶舱设计规范 v2 —— 石灰底 + 白色圆角卡片 + 深炭主卡的中性界面骨架，配合「宝石色」高饱和数据配色、平滑曲线图表与克制的功能性动效。
colors:
  primary: "#1F1F1F"
  on-primary: "#FFFFFF"
  canvas: "#ECEAE6"
  surface: "#FFFFFF"
  surface-sunken: "#F6F5F2"
  surface-hover: "#FAF9F7"
  ink: "#1F1F1F"
  ink-secondary: "#5F5A53"
  ink-tertiary: "#78736B"
  line: "#E6E3DE"
  line-strong: "#D6D2CB"
  hero: "#1C1D1F"
  on-hero: "#FFFFFF"
  on-hero-secondary: "#A8A39B"
  sidebar: "#1C1D1F"
  champagne: "#C9A86A"
  cobalt: "#2D5BFF"
  cobalt-tint: "#E8EEFF"
  cobalt-ink: "#1F45D6"
  emerald: "#00A67E"
  emerald-tint: "#E0F5EF"
  emerald-ink: "#00785B"
  tangerine: "#FF6B2C"
  tangerine-tint: "#FFEDE5"
  tangerine-ink: "#C2410C"
  violet: "#7B5CFF"
  violet-tint: "#EFEBFF"
  violet-ink: "#5B3FE0"
  fuchsia: "#E8458B"
  fuchsia-tint: "#FCE8F1"
  fuchsia-ink: "#C02668"
  sun: "#FFB800"
  sun-tint: "#FFF6DB"
  sun-ink: "#8A6100"
  risk-high: "#E5484D"
  risk-high-tint: "#FDECEC"
  risk-high-ink: "#B42318"
  focus: "#2D5BFF"
typography:
  kpi-hero:
    fontFamily: "SF Pro Display, Segoe UI Variable Display, PingFang SC, sans-serif"
    fontSize: 34px
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: -0.02em
    fontFeature: '"tnum" 1'
  kpi:
    fontFamily: "SF Pro Display, Segoe UI Variable Display, PingFang SC, sans-serif"
    fontSize: 30px
    fontWeight: 600
    lineHeight: 1.1
    letterSpacing: -0.02em
    fontFeature: '"tnum" 1'
  page-title:
    fontFamily: "PingFang SC, HarmonyOS Sans SC, Microsoft YaHei, sans-serif"
    fontSize: 24px
    fontWeight: 600
    lineHeight: 1.3
    letterSpacing: 0em
  card-title:
    fontFamily: "PingFang SC, HarmonyOS Sans SC, Microsoft YaHei, sans-serif"
    fontSize: 16px
    fontWeight: 600
    lineHeight: 1.4
  body:
    fontFamily: "PingFang SC, HarmonyOS Sans SC, Microsoft YaHei, sans-serif"
    fontSize: 14px
    fontWeight: 400
    lineHeight: 1.57
  body-strong:
    fontFamily: "PingFang SC, HarmonyOS Sans SC, Microsoft YaHei, sans-serif"
    fontSize: 14px
    fontWeight: 500
    lineHeight: 1.57
  table-num:
    fontFamily: "SF Pro Text, Segoe UI Variable Text, PingFang SC, sans-serif"
    fontSize: 14px
    fontWeight: 500
    lineHeight: 1.4
    fontFeature: '"tnum" 1'
  label:
    fontFamily: "PingFang SC, HarmonyOS Sans SC, Microsoft YaHei, sans-serif"
    fontSize: 13px
    fontWeight: 400
    lineHeight: 1.4
  caption:
    fontFamily: "PingFang SC, HarmonyOS Sans SC, Microsoft YaHei, sans-serif"
    fontSize: 12px
    fontWeight: 400
    lineHeight: 1.4
rounded:
  xs: 4px
  sm: 6px
  md: 10px
  lg: 16px
  xl: 20px
  full: 9999px
spacing:
  base: 4px
  xxs: 4px
  xs: 8px
  sm: 12px
  md: 16px
  lg: 20px
  xl: 24px
  xxl: 32px
  xxxl: 40px
  sidebar-width: 68px
  page-padding: 32px
  grid-gap: 16px
  card-padding: 20px
  row-comfortable: 52px
  row-compact: 44px
  columns: 12
motion:
  press:
    duration: 100ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  hover:
    duration: 160ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  state-change:
    duration: 240ms
    delay: 0ms
    timingFunction: cubic-bezier(0.2, 0, 0, 1)
  surface-enter:
    duration: 320ms
    delay: 0ms
    timingFunction: cubic-bezier(0.16, 1, 0.3, 1)
  surface-exit:
    duration: 200ms
    delay: 0ms
    timingFunction: cubic-bezier(0.4, 0, 1, 1)
  page-enter:
    duration: 480ms
    delay: 0ms
    timingFunction: cubic-bezier(0.16, 1, 0.3, 1)
  page-enter-stagger:
    duration: 480ms
    delay: 40ms
    timingFunction: cubic-bezier(0.16, 1, 0.3, 1)
  data-enter:
    duration: 700ms
    delay: 30ms
    timingFunction: cubic-bezier(0.33, 1, 0.68, 1)
  data-update:
    duration: 450ms
    delay: 0ms
    timingFunction: cubic-bezier(0.33, 1, 0.68, 1)
  count-up:
    duration: 900ms
    delay: 0ms
    timingFunction: cubic-bezier(0.16, 1, 0.3, 1)
  alert-breathe:
    duration: 2400ms
    delay: 0ms
    timingFunction: ease-out
  skeleton:
    duration: 1400ms
    delay: 0ms
    timingFunction: linear
components:
  button-primary:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    typography: "{typography.body-strong}"
    rounded: "{rounded.md}"
    height: 36px
    padding: 0 16px
  button-secondary:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.body-strong}"
    rounded: "{rounded.md}"
    height: 36px
    padding: 0 14px
  page-canvas:
    backgroundColor: "{colors.canvas}"
    textColor: "{colors.ink}"
  sidebar:
    backgroundColor: "{colors.sidebar}"
    textColor: "{colors.on-hero}"
    width: "{spacing.sidebar-width}"
  kpi-card-hero:
    backgroundColor: "{colors.hero}"
    textColor: "{colors.on-hero}"
    typography: "{typography.kpi-hero}"
    rounded: "{rounded.lg}"
    padding: "{spacing.card-padding}"
  kpi-card-hero-label:
    backgroundColor: "{colors.hero}"
    textColor: "{colors.on-hero-secondary}"
    typography: "{typography.label}"
  kpi-card-hero-accent:
    backgroundColor: "{colors.hero}"
    textColor: "{colors.champagne}"
    typography: "{typography.label}"
  kpi-card:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.kpi}"
    rounded: "{rounded.lg}"
    padding: "{spacing.card-padding}"
  panel:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.lg}"
    padding: "{spacing.card-padding}"
  table-header:
    backgroundColor: "{colors.surface-sunken}"
    textColor: "{colors.ink-secondary}"
    typography: "{typography.label}"
    height: 40px
  table-row:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    height: "{spacing.row-comfortable}"
  table-row-hover:
    backgroundColor: "{colors.surface-hover}"
    textColor: "{colors.ink}"
  table-row-compact:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    height: "{spacing.row-compact}"
  input:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    typography: "{typography.body}"
    rounded: "{rounded.md}"
    height: 36px
  input-placeholder:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink-tertiary}"
  segmented-track:
    backgroundColor: "{colors.surface-sunken}"
    textColor: "{colors.ink-secondary}"
    rounded: "{rounded.full}"
    height: 34px
  segmented-thumb:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.full}"
  segmented-thumb-dark:
    backgroundColor: "{colors.primary}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.full}"
  divider:
    backgroundColor: "{colors.line}"
    textColor: "{colors.ink-secondary}"
  divider-strong:
    backgroundColor: "{colors.line-strong}"
    textColor: "{colors.ink}"
  focus-ring:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.focus}"
  channel-tmall:
    backgroundColor: "{colors.tangerine-ink}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.sm}"
  channel-douyin:
    backgroundColor: "{colors.fuchsia-ink}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.sm}"
  channel-jd:
    backgroundColor: "{colors.cobalt}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.sm}"
  channel-xhs:
    backgroundColor: "{colors.violet-ink}"
    textColor: "{colors.on-primary}"
    rounded: "{rounded.sm}"
  pill-risk-high:
    backgroundColor: "{colors.risk-high-tint}"
    textColor: "{colors.risk-high-ink}"
    rounded: "{rounded.full}"
  pill-risk-high-dot:
    backgroundColor: "{colors.risk-high}"
    size: 6px
  pill-risk-medium:
    backgroundColor: "{colors.sun-tint}"
    textColor: "{colors.sun-ink}"
    rounded: "{rounded.full}"
  pill-risk-medium-dot:
    backgroundColor: "{colors.sun}"
    size: 6px
  pill-risk-low:
    backgroundColor: "{colors.cobalt-tint}"
    textColor: "{colors.cobalt-ink}"
    rounded: "{rounded.full}"
  pill-success:
    backgroundColor: "{colors.emerald-tint}"
    textColor: "{colors.emerald-ink}"
    rounded: "{rounded.full}"
  pill-success-dot:
    backgroundColor: "{colors.emerald}"
    size: 6px
  pill-violet:
    backgroundColor: "{colors.violet-tint}"
    textColor: "{colors.violet-ink}"
    rounded: "{rounded.full}"
  pill-fuchsia:
    backgroundColor: "{colors.fuchsia-tint}"
    textColor: "{colors.fuchsia-ink}"
    rounded: "{rounded.full}"
  pill-tangerine:
    backgroundColor: "{colors.tangerine-tint}"
    textColor: "{colors.tangerine-ink}"
    rounded: "{rounded.full}"
  bulk-action-bar:
    backgroundColor: "{colors.hero}"
    textColor: "{colors.on-hero}"
    rounded: "{rounded.full}"
    height: 44px
  chart-tooltip:
    backgroundColor: "{colors.hero}"
    textColor: "{colors.on-hero}"
    typography: "{typography.label}"
    rounded: "{rounded.md}"
  drawer:
    backgroundColor: "{colors.surface}"
    textColor: "{colors.ink}"
    rounded: "{rounded.xl}"
    width: 720px
---

# Atelier Jewel — 服装多渠道 AI 协同驾驶舱设计规范 v2

> **状态：** 已与产品负责人确认的视觉方向（2026-12-28）。本文件取代根目录 `DESIGN.md`（Apple HIG 版）作为后续前端改造的唯一依据。
> **参考效果图：** `@references/sales-dashboard.jpg`、`@references/roi-report.jpg`、`@references/cockpit.jpg`、`@references/inventory.jpg`
> **可交互样张（含动效）：** `@showcase.html`　**CSS 变量：** `@tokens.css`

## Overview

**一句话：** 中性、安静的界面骨架，让鲜艳的数据和真实的商品照片成为主角。

**三条核心原则：**

1. **骨架中性，数据鲜艳。** 页面外框（画布、卡片、侧栏、按钮）只用石灰、白、炭黑三种中性色；高饱和的「宝石色」只出现在图表、数据和标签上。彩色因此显得是刻意的设计，而不是装饰。
2. **一页一个主角。** 每页只有一张深炭色主卡（核心指标），其余卡片都是白底。用户 1 秒内知道先看哪里。
3. **中等密度，信息分层。** 表格最多 8 列、行高 52px；次要操作在悬停时才出现；详情放进抽屉或行内展开，不在主表里堆。

**品牌气质：** 中高端女装买手工作室 —— 精致、可信、有温度。参考 Stripe、Linear 的数据清晰度，Apple 健身 / 钱包的卡片质感，以及 SSENSE 等时装网站对商品图的尊重。

**工程红线（继承 `GEMINI.md`，设计不得突破）：** 成本字段由后端物理剥离，前端不做"灰色隐藏列"；实拍原图只读，界面上用锁形图标 + "已锁定"标注；AI 结论一律标注"AI 预检"，并保留人工复核入口。

## Colors

### 1. 中性骨架

| Token | 色值 | 用途 |
| :--- | :--- | :--- |
| `canvas` | `#ECEAE6` | 页面画布（暖石灰） |
| `surface` | `#FFFFFF` | 卡片、面板、表格、抽屉 |
| `surface-sunken` | `#F6F5F2` | 表头、分段控件轨道、输入框禁用底 |
| `surface-hover` | `#FAF9F7` | 表格行悬停 |
| `ink` | `#1F1F1F` | 主文字、主按钮（白底对比度 16.1:1） |
| `ink-secondary` | `#5F5A53` | 次要文字、表头、标签（白底 6.6:1） |
| `ink-tertiary` | `#78736B` | 占位符、坐标轴刻度、时间戳（白底 4.7:1） |
| `line` / `line-strong` | `#E6E3DE` / `#D6D2CB` | 细分隔线 / 合计行、输入框边框 |
| `hero` | `#1C1D1F` | 每页唯一的深炭主卡、浮动批量操作条、图表提示框 |
| `sidebar` | `#1C1D1F` | 左侧图标栏 |
| `champagne` | `#C9A86A` | 主卡上的涨跌幅文字、选中强调；**每屏最多 2 处** |

### 2. 宝石色（数据色）

六种颜色鲜艳程度一致（OKLCH 亮度约 0.62～0.78），任何一种都不会特别"跳"。

| 名称 | 实色（图表/实心标签） | 浅底（12%，标签底色） | 深字（浅底上的文字，AA） |
| :--- | :--- | :--- | :--- |
| 钴蓝 cobalt | `#2D5BFF` | `#E8EEFF` | `#1F45D6` |
| 翡翠 emerald | `#00A67E` | `#E0F5EF` | `#00785B` |
| 橘橙 tangerine | `#FF6B2C` | `#FFEDE5` | `#C2410C` |
| 紫罗兰 violet | `#7B5CFF` | `#EFEBFF` | `#5B3FE0` |
| 玫红 fuchsia | `#E8458B` | `#FCE8F1` | `#C02668` |
| 明黄 sun | `#FFB800` | `#FFF6DB` | `#8A6100` |

**系列取色顺序（无业务含义时）：** 钴蓝 → 橘橙 → 翡翠 → 紫罗兰 → 玫红 → 明黄。**单张图最多 4 种颜色**，超过就合并为"其他"（`#D6D2CB`）。

### 3. 业务固定映射（全站一致，不得挪用）

| 含义 | 颜色 | 形态 |
| :--- | :--- | :--- |
| 天猫 | 橘橙 `#FF6B2C` | 实心标签 + 白字 / 图表系列 |
| 抖音 | 玫红 `#E8458B` | 同上 |
| 京东 | 钴蓝 `#2D5BFF` | 同上 |
| 小红书 | 紫罗兰 `#7B5CFF` | 同上 |
| 高风险（红灯） | `#E5484D` | 浅底 + 圆点 + 深字的胶囊标签 |
| 中风险（黄灯） | 明黄 `#FFB800` | 同上 |
| 低风险（蓝灯） | 钴蓝 `#2D5BFF` | 同上 |
| 正常 / 达标 / 已通过 | 翡翠 `#00A67E` | 同上 |
| 待确认 / AI 处理中 | 紫罗兰 `#7B5CFF` | 同上 |

> **渠道和风险靠"形态"区分：** 渠道一律是**实心**小标签，风险一律是**浅底 + 圆点**胶囊。京东（钴蓝实心）与低风险（钴蓝浅底）因此不会混淆。

### 4. 可视化规则（ECharts 5）

- **柱状图：** 顶部圆角 `[6,6,0,0]`（窄柱 `[4,4,0,0]`），`barMaxWidth: 28`，`barCategoryGap: '45%'`；填充用同色竖向渐变（顶部 100% → 底部 82%）。对比柱（如"花费 vs GMV"）用同色的浅色版（实色 45%）表示次要系列。
- **堆叠柱：** 只有最上层系列带圆角，系列之间 1.5px 白色描边。
- **折线 / 走势线：** **一律平滑曲线**（`smooth: 0.4`），线宽 2.5px（迷你走势线 1.75px），`lineCap: 'round'`、`lineJoin: 'round'`；面积填充为同色渐变，透明度 16% → 0%。数据点默认隐藏，悬停或标注时显示为**白芯彩圈**（直径 8px，环宽 2px）。
- **环形图：** `radius: ['62%','82%']`，`padAngle: 2`，`borderRadius: 6`，中心放总值。
- **目标线 / 去年同期：** 1px 虚线，颜色 `ink-tertiary`；标签贴在线的右端。
- **网格线：** 只保留水平线，1px `#EFEDE9`；坐标轴刻度 12px `ink-tertiary`；不画坐标轴线。
- **提示框：** 深炭底 `hero`，圆角 10px，内边距 10×12；每行"色点 + 名称 + 右对齐数值"，末行加粗合计。
- **热力图：** 单一色相（钴蓝）5 级浓度，异常格用玫红单独高亮。

## Typography

- **中文：** `PingFang SC` → `HarmonyOS Sans SC` → `Microsoft YaHei`（Windows 兜底）。
- **数字：** `SF Pro Display/Text` → `Segoe UI Variable` 兜底，**全站强制等宽数字**（`font-variant-numeric: tabular-nums`）。表格数字右对齐，金额统一 `¥ 1,284.6万` 格式（¥ 后加半角空格）。
- **不使用等宽代码字体**展示指标和金额，仅 SHA-256、Trace ID 例外。

| Token | 规格 | 用途 |
| :--- | :--- | :--- |
| `kpi-hero` | 34 / 600 / -0.02em | 深炭主卡数字 |
| `kpi` | 30 / 600 / -0.02em | 白卡数字 |
| `page-title` | 24 / 600 | 页面标题 |
| `card-title` | 16 / 600 | 卡片 / 面板标题 |
| `body` / `body-strong` | 14 / 400、500 | 正文、表格内容 |
| `table-num` | 14 / 500 等宽 | 表格数字 |
| `label` | 13 / 400 | 指标标签、表头、按钮内辅助说明 |
| `caption` | 12 / 400 | **仅限**坐标轴刻度、时间戳、快捷键提示 |

## Layout

### 页面骨架

```
┌──68──┬───────────────────────────────────────────────────────────┐
│ 图标 │ 页面标题  一句话状态说明                 [分段] [次要] [主按钮] │
│ 侧栏 ├──────────┬────────┬────────┬────────┬────────────────────────┤
│      │ 深炭主卡  │ 白卡    │ 白卡    │ 白卡    │  ← 指标行 4~5 张，等宽      │
│      ├──────────┴────────┴────┬───┴────────┴────────────────────────┤
│      │ 主图表（约 65%）           │ 辅助面板（约 35%）                  │
│      ├────────────────────────┴────────────────────────────────────┤
│      │ 数据表（全宽）                                                  │
└──────┴─────────────────────────────────────────────────────────────┘
```

- **栅格：** 12 列，间距 16px；页面内边距 32px（≤1440 宽时 24px）；内容最大宽度 1680px。
- **指标行：** 4～5 张卡片等宽；第一张永远是深炭主卡。**只有驾驶舱、看板、预警、报表类页面有指标行**；表单、详情、审核类页面不放。
- **页头：** 标题 + 一句话状态（如"今天有 2 项红灯需要在 18:00 前处理"）；右侧最多 1 个分段控件、2 个次要按钮、1 个主按钮。

### 密度两档

| 档位 | 行高 | 适用页面 |
| :--- | :--- | :--- |
| 舒适（默认） | 52px | 驾驶舱、看板、报表、商品、审核 |
| 紧凑 | 44px | 库存、订单、采购测算等高频操作页（用户可切换） |

**单表最多 8 列**；超过时把次要列收进行内展开或详情抽屉。一屏内同时出现的筛选控件不超过 1 组。

## Elevation & Depth

| 层级 | 阴影 | 用途 |
| :--- | :--- | :--- |
| e0 | 无 | 表格内元素、分段控件轨道 |
| e1 | `0 1px 2px rgba(31,31,31,.04), 0 4px 16px rgba(31,31,31,.04)` | 卡片、面板（静止） |
| e2 | `0 8px 24px rgba(31,31,31,.08)` | 可点击卡片悬停 |
| e3 | `0 12px 32px rgba(31,31,31,.14)` | 下拉菜单、列头菜单、提示框、浮动批量操作条 |
| e4 | `0 24px 64px rgba(31,31,31,.18)` | 抽屉、对话框 |

- 遮罩：`rgba(28,29,31,.28)`，不加模糊。
- **不使用毛玻璃**（性能与可读性考虑），唯一例外是白底图对比画布上的浮动工具条。

## Shapes

- **圆角层级：** 柱顶 4～6px，标签 6px，按钮 / 输入框 10px，卡片 16px，抽屉 / 对话框 20px，分段控件和状态胶囊 9999px。
- 商品缩略图统一 3:4 比例，圆角 8px，带 1px `line` 内描边（防止白底商品图和白卡片融在一起）。
- 头像：圆形，背景 `#E9E5DE`，文字 `ink-secondary`，显示姓氏单字。
- 图标：1.6px 线性图标，尺寸 16 / 18 / 20 三档，颜色跟随文字。

## Motion & Micro-interaction

**原则：动效只回答三个问题 —— "哪里变了""数据从哪来""我的操作生效了吗"。** 不做纯装饰动画，不做循环动画（唯一例外：活跃红灯的呼吸圆点）。

### 动效令牌

| 令牌 | 时长 | 曲线 | 用途 |
| :--- | :--- | :--- | :--- |
| `press` | 100ms | standard | 按钮按下缩放 0.97 |
| `hover` | 160ms | standard | 颜色、背景、阴影变化 |
| `state-change` | 240ms | standard | 分段控件滑块、开关、展开箭头、标签切换 |
| `surface-enter` | 320ms | emphasized | 抽屉滑入、下拉菜单、批量操作条升起 |
| `surface-exit` | 200ms | accelerate | 所有浮层退出（退出比进入快） |
| `page-enter` | 480ms，卡片间隔 40ms | emphasized | 首次进入页面时指标卡依次浮现（位移 8px） |
| `data-enter` | 700ms，系列间隔 30ms | ease-out-cubic | 柱子从底部长出、曲线从左向右描绘、环形图顺时针展开 |
| `data-update` | 450ms | ease-out-cubic | 切换时间范围 / 渠道时，图表在新旧数据之间平滑过渡 |
| `count-up` | 900ms | emphasized | 指标数字从 0 滚动到目标值（仅首次加载） |
| `alert-breathe` | 2400ms 循环 | ease-out | 仅活跃红灯的圆点光晕 |
| `skeleton` | 1400ms 循环 | linear | 加载占位的微光扫过 |

> 曲线：standard = `cubic-bezier(.2,0,0,1)`；emphasized = `cubic-bezier(.16,1,.3,1)`；accelerate = `cubic-bezier(.4,0,1,1)`；ease-out-cubic = `cubic-bezier(.33,1,.68,1)`。

### 场景清单

| 场景 | 动效 |
| :--- | :--- |
| 首次进入页面 | 指标卡依次上浮 + 数字滚动 → 图表生长（同一次编排，总时长 ≤ 1s）。**路由切换回来时不重播** |
| 悬停可点击卡片 | 上移 2px + 阴影 e1→e2 |
| 悬停表格行 | 背景变 `surface-hover`；行末操作按钮淡入（160ms） |
| 悬停图表 | 当前柱子以外的柱子降到 45% 透明度；曲线上显示白芯彩圈数据点；提示框跟随，淡入 120ms |
| 切换分段控件 | 白色滑块平移到新选项（240ms），下方图表执行 `data-update`，表格内容淡入 |
| 勾选表格行 | 底部深炭批量操作条从下方升起 16px + 淡入（320ms）；取消全部勾选时下沉退出 |
| 打开详情抽屉 | 抽屉从右侧滑入 40px + 淡入，遮罩淡入；关闭后焦点回到原来那一行 |
| 展开行 | 箭头旋转 90°，展开区高度过渡（240ms） |
| 点击"督办" | 按钮进入加载态（圆环），成功后变为"已督办 ✓"并保持 2s，该行左侧闪一下翡翠色细条 |
| 提交成功 / 失败 | 右上角 Toast 下滑进入，3s 后淡出；失败 Toast 不自动消失 |
| 数据刷新 | 变化的数字做一次 count-up，背景闪一下浅黄（`sun-tint`，600ms） |
| 加载中 | 骨架屏微光；超过 10s 显示"仍在加载，可稍后再来"并提供重试按钮 |

### 性能与无障碍

- 只对 `transform` 和 `opacity` 做动画；禁止 `transition: all`。
- `prefers-reduced-motion: reduce` 时：关闭所有位移、数字滚动、图表生长和循环动画，状态直接切换到结果；保留颜色变化。
- 同屏图表超过 6 个时，`data-enter` 只对首屏可见的图表执行。

## Voice & Content Strategy

- **页头一句话：** 告诉用户"现在有什么事"，而不是介绍页面功能。✅"5 款可能在 7 天内断货" ❌"本页面用于展示库存预警信息"。
- **按钮用动词：** "督办""调拨""提交复核""通过，进入上架"。同一个动作全流程叫同一个名字（按钮"督办" → Toast"已督办"）。
- **数字带单位和对比：** "37 单""+12.4% 较上月"。
- **错误提示说清原因和办法：** "工单已被他人更新，请刷新后重试（你的整改说明已保存为草稿）"。
- **AI 内容标注：** 统一前缀"AI 预检"，并配"认为是 AI 误报"的申诉入口。
- **空状态是行动邀请：** "暂无断货风险商品 · 查看全部库存"。

## Components

### 指标卡 KpiCard
- **主卡（hero）：** 深炭底，标签 13px `on-hero-secondary`，数字 34px 白色，涨跌幅用香槟金文字，下方一条白色平滑走势线（面积渐变 24% → 0%）。每页仅一张。
- **白卡：** 标签前可加 6px 状态圆点；数字 30px；涨跌幅用胶囊（`emerald-tint` / `risk-high-tint` 浅底 + 深字）；右下角迷你图三选一：平滑走势线、6 根迷你柱、进度环。迷你图颜色用对应业务色。
- 可点击时整卡可点，悬停上移 2px；不可点击时没有悬停效果。

### 数据表 DataTable（基于 Element Plus `el-table` 定制）
- 表头 `surface-sunken` 底，13px `ink-secondary`；可排序列悬停时显示排序箭头；列头菜单（升序 / 降序 / 筛选 / 隐藏列）用 e3 下拉。
- 行：52px（紧凑 44px），1px `line` 分隔，无斑马纹；选中行背景 `cobalt-tint` 的 50%。
- 第一列为"商品"复合列：3:4 缩略图 40×52 + 款名（`body-strong`）+ 货号（`label`，`ink-secondary`）。
- 行内元素：平滑迷你走势线（80×24）、细进度条（高 6px，圆角满，按阈值变色：<7 天 `risk-high`、7～14 天 `sun`、>14 天 `emerald`）、渠道实心标签、状态胶囊、头像 + 姓名。
- 行末操作：最多 2 个文字按钮；更多操作收进 `⋯` 菜单；非关键操作仅悬停时显示。
- 底部：左侧快捷键提示（`caption`），右侧"共 142 条 · 1/8 页"分页。
- 勾选后出现**浮动批量操作条**：深炭胶囊，居中悬浮于表格底部，"已选 3 · 调拨 · 发起督办 · 导出 · ×"。

### 状态胶囊 StatusPill
高 24px，内边距 0 10px，6px 圆点 + 13px 文字，浅底深字（见 Colors 第 3 节映射）。**禁止实心彩色胶囊**（实心只留给渠道标签）。

### 渠道标签 ChannelChip
高 22px，圆角 6px，实色底 + 白字 12px 加粗。为保证白字对比度达到 AA（≥4.5:1），标签底色使用各渠道的**深字色**：天猫 `#C2410C`、抖音 `#C02668`、京东 `#2D5BFF`、小红书 `#5B3FE0`；图表中的同一渠道仍使用明亮实色。

### 分段控件 Segmented
胶囊轨道 `surface-sunken`，白色滑块带 e1 阴影；计数用 `ink-tertiary` 跟在文字后（"高风险 18"）。时间范围类切换（今日 / 本周 / 本月）使用深炭滑块 + 白字的变体。

### 按钮 Button
| 类型 | 样式 |
| :--- | :--- |
| 主按钮 | 炭黑底白字，每个区域最多 1 个 |
| 次要 | 白底 + 1px `line-strong` 描边 |
| 文字按钮 | 无边框，`ink-secondary`，悬停变 `ink` |
| 危险 | 白底 + `risk-high-ink` 文字，二次确认后执行 |

高度 36px（小号 30px），圆角 10px，按下缩放 0.97，加载态用 14px 圆环替换图标。

### 详情抽屉 Drawer
宽 720px（≤1440 屏 640px），圆角 20px，离视口边缘 12px 悬浮；头部固定（标题 + 状态胶囊 + 倒计时 + 关闭），底部固定操作区；内容区按"证据 → 我的操作 → 复核人 → 过程记录"排序。

### 图表面板 ChartPanel
标题 16px + 右侧分段控件 / 图例；图例用 8px 圆点 + 13px 文字放在标题行右侧，不放图表底部。图表规则见 Colors 第 4 节。

### 其他
- **进度步骤 Stepper：** 已完成为炭黑实心对勾，当前步骤为炭黑胶囊，未开始为空心圈。
- **时间线 Timeline：** 左侧 1.5px 竖线 + 8px 圆点，时间用等宽数字。
- **白底图对比 CompareSlider：** 中间白色分割线 + 38px 圆形拖拽柄；放大镜圆形 120px；下方工具条（滑动比对 / 叠影 / 色差热力）。
- **Toast：** 深炭底白字，圆角 12px，右上角。
- **骨架屏：** `surface-sunken` 色块 + 白色微光扫过。

### Element Plus 映射
在 `element-overrides.css` 中覆盖：`--el-color-primary: #1F1F1F`、`--el-border-radius-base: 10px`、`--el-border-color: #E6E3DE`、`--el-text-color-regular: #5F5A53`、`--el-fill-color-light: #F6F5F2`、`--el-color-success: #00A67E`、`--el-color-warning: #FFB800`、`--el-color-danger: #E5484D`、`--el-color-info: #7B5CFF`。

## Do's and Don'ts

| ✅ 要 | ❌ 不要 |
| :--- | :--- |
| 页面骨架只用中性色，彩色只给数据 | 给卡片、背景、侧栏铺马卡龙色或渐变 |
| 每页只有一张深炭主卡 | 一排卡片全部深色或全部彩色 |
| 所有折线、走势线用平滑曲线 | 直角折线、带锯齿的连线 |
| 渠道用实心标签，风险用浅底圆点胶囊 | 两者都用同一种样式，导致京东与低风险混淆 |
| 单张图最多 4 种颜色，渠道色全站固定 | 同一渠道在不同页面换颜色 |
| 表格最多 8 列，次要信息进抽屉 / 行内展开 | 一张表塞 12 列，靠横向滚动 |
| 动效只用于反馈和数据进场，退出比进入快 | 循环装饰动画、弹跳、路由切换反复重播进场动画 |
| 数字等宽、右对齐，带单位和对比 | 用等宽代码字体显示金额；数字左对齐 |
| 尊重 `prefers-reduced-motion` | 只对部分组件做降级 |
| 成本字段由后端剥离 | 前端用灰色或 `****` 假装隐藏敏感数据 |
