# RuleFlow Design System

> 版本：1.1 · 2026-11-18 · 状态：设计提案，待实施。视觉深化见第 15 节及静态设计稿。
> 目标：Modern AI Healthcare SaaS / Research Workspace，面向 NAACL / ACL Demo 演示与研究审阅。
> 本阶段仅分析与设计；不修改业务页面、不安装 UI 框架。文中新增文件、组件和样式均为后续实施建议。

## 1. Design Direction

**视觉评审入口：[Rule Compilation 静态设计稿](design/ruleflow-compilation-concept.svg)。** 这是使用示例内容绘制的 SVG 概念排版，不是现有系统截图，不连接业务。第 15 节明确哪些变化仅涉及外观；与前文有冲突时，以第 15 节本轮收敛方案为准。

### 1.1 核心方向：清晰、可信、可追溯的研究工作台

RuleFlow 的品牌表达来自政策编译和审核证据的可解释性。以浅灰蓝画布、白色内容面板、深色标题、明确的蓝色操作构建秩序；以青色的数据来源、靛色的编译结构、可定位的证据高亮增加辨识度。保留信息密度，但将“现在操作什么、当前对象是什么、系统得出什么、依据在哪里”分成明确层级。

整体视觉原则：

- 页面级：一个标题区、一条上下文信息带、一个主要工作区域。主操作集中在当前任务工具栏。
- 模块级：标题＋简短说明＋状态／计数；正文通过分隔线、分组和留白组织，避免每层都套卡片。
- 数据级：原始政策、编译结果、执行结论、病历证据有不同容器语义，沿用一致的 ID、来源标签与定位操作。
- 色彩面积建议：中性色约 85%，品牌蓝约 10%，辅助色和状态色约 5%；不把比例当作硬性像素指标。
- 演示优先：默认亮色，桌面 1440×900 与 1366×768 为主要验证尺寸，同时兼容窄屏与 200% 缩放。
- 禁用装饰：大面积玻璃模糊、霓虹渐变、循环漂浮、无业务意义的仪表盘、AI 置信度装饰数字。

建议品牌锁定：32×32px 蓝色标识＋20px/600 的 RuleFlow 字标；标识采用三个相连节点表达 Discovery / Compilation / Execution，可用项目自有 SVG 实现。副标题“Policy Compilation & Audit”用 12px 次级文字。避免把通用医疗十字用作唯一识别符，也不添加任何会议认证或临床验证暗示。

### 1.2 已检查的项目与技术栈

以下路径相对仓库根目录；下文 `APP` 指 `medical-insurance-system-front/vue-vben-admin/apps/web-ele/src`，`VBEN` 指 `medical-insurance-system-front/vue-vben-admin`。

| 层级 | 当前事实 | 设计落地方式 |
|---|---|---|
| 主应用 | `@vben/web-ele`，Vben 5.5.9；Vue SFC、TypeScript、Composition API | Vue 展示组件＋现有 Element Plus 控件 |
| 依赖声明 | workspace catalog：Vue `^3.5.24`、Element Plus `^2.10.2`、Tailwind `^3.4.18`、TypeScript `^5.9.3` | 这是声明范围，不代表本机精确安装版本；不以升级依赖为前提 |
| 路由与状态 | Vue Router、Pinia；`store/modules/ruleFlow.ts` | 不改变路由参数、状态生命周期、业务 API |
| 外壳 | `layouts/basic.vue` 使用 `BasicLayout`；`preferences.ts` 已指定亮色及隐藏若干控件 | 从应用层外壳与偏好设置入手，不全面重做 Vben |
| 样式 | Tailwind 工具类＋大量页面 scoped CSS；`styles/global.css` 提前在 `main.ts` 引入 | 新增应用级语义 tokens 与 Element Plus 适配层，明确导入顺序 |
| 图标 | `@vben/icons` → `@vben-core/icons`；底层已声明 `lucide-vue-next`、Iconify | 复用既有图标依赖与导出链，无需新 UI 框架 |
| 动效 | `bootstrap.ts` 注册 MotionPlugin | 轻量交互优先 CSS / Vue Transition，不新增 GSAP |

当前分析来自源代码、路由、样式和本地 Skill 检索，未启动浏览器、未做截图或像素级视觉验收。以下是可实施提案，实际渲染、遮挡和对比度组合须在实施阶段验证。现有工作区已有页面及后端未提交改动，后续实施须基于这些改动继续，不回退它们。

### 1.3 现状诊断与设计响应

| 已观察到的代码证据 | 问题／风险 | 对应设计 |
|---|---|---|
| `RuleBatchConvert.vue` 标题 18px，外层内容卡＋border-card tabs＋内层 table-card | 工作台主标题与模块层级接近；容器嵌套较多 | 28px 页标题，独立 tabs，工作区分组，减少重复边框 |
| `RuleCompile.vue` 存在大量独立蓝灰色值、13px/12px 提示，以及多层 pipeline-section | 色阶与密度难统一，复杂内容浏览负担高 | 统一语义 tokens、16px 节标题、14px 数据、稳定阶段定位 |
| `RuleExecutionWorkbench.vue` 标题为 Task Execution，配置、回放、结果共用同页 | 运行前后重点不够鲜明 | 统一展示标题为 Task Execution，保留路由名和两个工作模式；配置→进度→结果层次化 |
| `AuditDetail.vue` 已有条件按钮、来源表、原文高亮及病历滚动实现 | 已具备证据联动基础，应增强其可见性；字号／行距变化可能影响定位 | 原子条件与原文共用选中 ID，双栏证据布局，单独验证滚动几何 |
| `offline-icons.ts` 为列表内多个名称统一注册同一个 fallbackIcon，`main.ts` 启动即调用 | 导航语义图标可能统一显示成占位图形 | 本地真实 Lucide SVG／组件注册，断网验收，禁止以占位图作为最终图标 |
| `styles/global.css` 用宽泛 header 后代选择器及 `!important` 隐藏操作区域；Logo 标题 12px | 外壳样式依赖内部 DOM，品牌标题弱 | 优先已有配置／外壳插槽；应用专属类限定样式；恢复品牌字号 |

### 1.4 ui-ux-pro-max 的使用与取舍

已读取 `.agents/skills/ui-ux-pro-max/SKILL.md`，使用本地标准库脚本检索设计系统与栈规则；结果来源包括 `styles.csv`、`colors.csv`、`typography.csv`、`ui-reasoning.csv`、`stacks/vue.csv`、`ux-guidelines.csv`。

可复现命令（仓库根目录执行）：

```powershell
python -B .agents/skills/ui-ux-pro-max/scripts/search.py "healthcare SaaS research workspace" --design-system -p RuleFlow -f markdown
python -B .agents/skills/ui-ux-pro-max/scripts/search.py "enterprise analytics dashboard" --design-system -p RuleFlow -f markdown
python -B .agents/skills/ui-ux-pro-max/scripts/search.py "props slots composables" --stack vue
python -B .agents/skills/ui-ux-pro-max/scripts/search.py "long token wrapping" --domain ux -n 2
```

首轮返回 Neumorphism 与 Hero / Testimonials 营销页模式，不适合高密度研究工具，未采用。按 Skill 要求重检后获得 Data-Dense Dashboard 风格：采用清晰网格、行高亮、蓝灰基底和局部加载；其 Enterprise Gateway 营销结构仍不适用，不纳入方案。Vue 首次检索 `component styling accessibility` 无结果，改用 props / slots / composables 后命中类型化 props、事件更新等相关规则。

长文本检索命中 `min-inline-size: 0`、`overflow-wrap: anywhere`、截断需可展开。结合 Quick Reference 采用键盘可达、非纯颜色状态、可见焦点、reduced-motion 和 4/8px 间距。字体采用系统字体作为可离线实施的基线；不照搬结果中的远程字体导入。Lucide 按用户要求及当前 Vue 依赖采用；Skill 中原生 App 章节的 Phosphor React 默认建议不适用于此 Vue Web 项目。

本文件为本次唯一设计规范，按用户指定路径保存，不另行生成脚本默认的 MASTER.md。以下具体尺寸、配色、组件边界是结合项目作出的设计决策，不声称全部来自知识库原始输出。

## 2. Color Palette / Design Tokens

### 2.1 颜色角色

| Token（统一 `--rf-` 前缀） | 色值 | 用途 |
|---|---|---|
| `canvas` | `#F5F7FB` | 主画布 |
| `surface` | `#FFFFFF` | 卡片、表格、弹窗 |
| `surface-subtle` | `#F8FAFC` | 表头、来源块、次级区域 |
| `text` | `#0F172A` | 标题、关键结论 |
| `text-secondary` | `#475569` | 正文、说明 |
| `text-muted` | `#64748B` | 时间、辅助标签，必须在实际背景验证 |
| `border` | `#E2E8F0` | 装饰分隔线，不单独承担控件边界识别 |
| `control-border` | `#7C8CA3` | 输入框及需可辨认的控件边界 |
| `primary` | `#2563EB` | 主按钮、链接、选中指示 |
| `primary-hover` / `primary-active` | `#1D4ED8` / `#1E40AF` | hover / pressed |
| `primary-soft` / `primary-text` | `#EFF6FF` / `#1D4ED8` | 选中背景／浅蓝标签文字 |
| `source` / `source-soft` | `#0E7490` / `#ECFEFF` | 政策、病历来源与绑定字段 |
| `logic` / `logic-soft` | `#4338CA` / `#EEF2FF` | 原子约束、逻辑树、编译结构 |
| `success` / `success-soft` | `#15803D` / `#F0FDF4` | 已完成／满足条件 |
| `warning` / `warning-soft` | `#92400E` / `#FFFBEB` | 待复核、证据不足、需重新编译 |
| `danger` / `danger-soft` | `#B91C1C` / `#FEF2F2` | 违规结论、运行错误；以文字区分两种含义 |
| `neutral` / `neutral-soft` | `#475569` / `#F1F5F9` | 草稿、未执行、未评估 |
| `evidence-bg` / `evidence-text` | `#FEF3C7` / `#78350F` | 原文证据高亮；不能表示违规程度 |
| `focus` | `#1D4ED8` | 焦点外框 |
| `code-bg` / `code-text` | `#0F172A` / `#E2E8F0` | Python / JSON 预览 |

品牌色与状态色分开命名：青色表示来源，不表示审核通过；靛色表示编译，不表示待审核；蓝色选择态可以出现在红色违规项上，两者不能相互覆盖。

白字主按钮使用 `#2563EB`（白字对比度约 5.2:1），不可直接沿用浅蓝 `#409EFF` 配小号白字作为新的规范。普通正文目标 ≥4.5:1，信息图标与需识别的控件轮廓 ≥3:1；浅色装饰边框不要求承担此语义。所有实际组合，包括 hover、disabled 周边说明、teleport 弹层及高亮文本，在后续渲染中复测。

### 2.2 可执行 token 草案

建议新增 `APP/styles/ruleflow-tokens.css`。原始颜色仅在 token 层出现，组件引用语义变量；全量颜色采用上表，本段示范核心映射。

```css
:root {
  --rf-canvas: #f5f7fb;
  --rf-surface: #fff;
  --rf-surface-subtle: #f8fafc;
  --rf-text: #0f172a;
  --rf-text-secondary: #475569;
  --rf-text-muted: #64748b;
  --rf-border: #e2e8f0;
  --rf-control-border: #7c8ca3;
  --rf-primary: #2563eb;
  --rf-primary-hover: #1d4ed8;
  --rf-primary-active: #1e40af;
  --rf-primary-soft: #eff6ff;
  --rf-focus: #1d4ed8;
  --rf-radius-sm: 6px;
  --rf-radius-control: 8px;
  --rf-radius-card: 12px;
  --rf-radius-dialog: 16px;
  --rf-shadow-card: 0 1px 2px rgb(15 23 42 / 4%), 0 4px 16px rgb(15 23 42 / 3%);
  --rf-shadow-overlay: 0 16px 48px rgb(15 23 42 / 16%);
  --rf-space-1: 4px;
  --rf-space-2: 8px;
  --rf-space-3: 12px;
  --rf-space-4: 16px;
  --rf-space-5: 20px;
  --rf-space-6: 24px;
  --rf-space-8: 32px;
  --rf-space-10: 40px;
  --rf-space-12: 48px;
  --rf-duration-fast: 120ms;
  --rf-duration-base: 180ms;
  --rf-duration-enter: 220ms;
  --rf-ease: cubic-bezier(.2, 0, 0, 1);
}
```

Element Plus 适配建议放 `APP/styles/ruleflow-element.css`；在 `bootstrap.ts` 的框架／Element CSS 之后统一引入 tokens 与适配层，检查 Vben 运行时主题变量的优先级。Vben 外壳主色同步到同一来源，避免菜单和按钮出现两套蓝色。

```css
.rf-theme {
  --el-color-primary: var(--rf-primary);
  --el-color-primary-dark-2: var(--rf-primary-active);
  --el-color-primary-light-3: #6692f1;
  --el-color-primary-light-5: #92b1f5;
  --el-color-primary-light-7: #bed0f9;
  --el-color-primary-light-8: #d3e0fb;
  --el-color-primary-light-9: var(--rf-primary-soft);
  --el-text-color-primary: var(--rf-text);
  --el-text-color-regular: var(--rf-text-secondary);
  --el-text-color-secondary: var(--rf-text-muted);
  --el-border-color: var(--rf-border);
  --el-border-radius-base: var(--rf-radius-control);
}
.rf-theme .el-input__wrapper {
  box-shadow: 0 0 0 1px var(--rf-control-border) inset;
}
.rf-theme .el-input__wrapper.is-focus {
  box-shadow: 0 0 0 2px var(--rf-focus) inset;
}
.rf-theme .el-button--primary:not(.is-plain):not(.is-disabled):hover {
  background: var(--rf-primary-hover);
  border-color: var(--rf-primary-hover);
}
.rf-theme :focus-visible {
  outline: 2px solid var(--rf-focus);
  outline-offset: 3px;
}
```

这不是可直接覆盖全部控件的完整主题文件。实施时同样处理 select、textarea、checkbox 的边界／焦点和按钮 active / disabled。主题 class 建议附在应用的 document 根级，覆盖 teleport 至 body 的 Dialog / Select / Tooltip；组件特定样式用 `rf-dialog`、`rf-select-popper` 等专属类。不要为每个页面堆叠全局 `.el-* !important`。

注意 `VBEN/packages/styles/src/ele/index.css` 已对 `.el-card` 的 `--el-card-border-radius` 使用 `var(--radius) !important`。优先让 `RfPanel` 使用自有 section 容器；保留 ElCard 时在其局部设置 `--radius: 12px` 并验证，避免直接改全局 `--radius` 影响其他控件。

暗色模式不在本轮实施范围，当前配置本身为亮色。保持语义 token 架构以便未来独立设计暗色，而非未经验证地自动反色。

## 3. Typography

默认字体：`Inter, ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif`。Inter 仅在已有本地资源时使用；第一阶段依赖系统 fallback，演示不加载 Google Fonts。代码：`"Cascadia Code", "SFMono-Regular", Consolas, "Liberation Mono", monospace`。

| 角色 | 字号 / 行高 | 字重 | 规则 |
|---|---|---|---|
| 品牌字标 | 20 / 28px | 600 | 单行，不再缩至 12px |
| 页面 H1 | 28 / 36px | 650（无对应字重时 600） | 手机 24 / 32px；一页一个 H1 |
| 页面说明 | 14 / 22px | 400 | 最多两行自然换行 |
| 区域 H2 | 18 / 26px | 600 | 如 Audit Results |
| 卡片 H3 | 16 / 24px | 600 | 如 Atomic Constraints |
| 表格／控件正文 | 14 / 22px | 400–500 | 中文、英文数据均适用 |
| 政策／病历正文 | 16 / 28px | 400 | 中文约 32–44 字／行，英文约 60–75 字符 |
| 标签／元信息 | 12 / 18px | 500 | 不用于关键约束、证据、错误说明 |
| 状态标签 | 12 / 18px | 600 | 长状态可换行 |
| KPI 数字 | 28 / 36px | 650 | 使用 tabular-nums |
| Python / JSON / 字段路径 | 13 / 22px | 400 | 复杂病历阅读区见第 12 节单独约束 |

英文章节名使用 Title Case，短技术标识如 IRR / EMR 保留大写。正文不统一设置负字距；英文 H1 可用 `letter-spacing: -0.02em`，中文保持默认。后台未提供英文译文时保留中文原文并标注 Original (Chinese)，不自动把缺失译文当空数据。

## 4. Spacing and Layout

- 采用 4px 基础节奏：4 / 8 / 12 / 16 / 20 / 24 / 32 / 40 / 48。
- 外壳：侧栏 232px、折叠 64px；顶栏 56px；侧栏白底、1px 分隔线。菜单高 44px、左右内边距 12px、间距 4px、图标 20px。
- 当前菜单：浅蓝底＋蓝色文字＋左侧 3px 指示线；使用 `aria-current="page"`，不能只靠图标颜色。
- 内容：常规页最大 1440px 居中；左右 padding 32px（≥1440）、24px（1024–1439）、16px（<1024）。数据工作区可在超宽屏扩到 1600px，段落仍限阅读宽度。
- 标题区：下间距 24px；标题与说明间距 8px；主按钮对齐标题区或当前模块工具栏，避免两处重复。
- 卡片间距 24px；同一任务内区块间距 16px；表单标签与控件 8px；图标与文字 8px。
- 1024px 以下编译／证据双栏变单栏：对象选择在上、正文在下；768px 以下侧栏抽屉化；375px 下工具栏换行、主按钮可占满宽度。
- 宽表仅在带名称的表格容器内横向滚动；整页不横向滚动。普通文本与 grid/flex 子项均允许收缩。
- 大屏列表＋正文允许独立滚动，但每面板仅一层主滚动。移动端以文档自然滚动为主；病历专用阅读器保留明确边界。
- 层级建议：普通内容 0，面板 sticky 10，外壳 30；弹窗沿用 Element Plus 当前弹层管理与默认 2000 起始层级，不另设巨大 z-index；局部 loading 限制在所属面板内。

双栏结构草案：

```css
.rf-workspace {
  display: grid;
  grid-template-columns: minmax(260px, 300px) minmax(0, 1fr);
  gap: var(--rf-space-6);
  align-items: start;
}
.rf-workspace > * { min-width: 0; }
.rf-long-text { overflow-wrap: anywhere; word-break: normal; }
@media (max-width: 1023px) {
  .rf-workspace { grid-template-columns: minmax(0, 1fr); }
}
```

## 5. Cards and Containers

| 类型 | 规格 | 行为 |
|---|---|---|
| 标准工作面板 | 白底、1px border、12px radius、24px padding、card shadow | 静态面板不 hover 浮起 |
| 紧凑面板 | 16px padding；内部 gap 12px | 用于规则摘要、来源信息 |
| 面板标题 | 最小 56px 高、16px 标题、右侧计数／操作 | 长标题换行，允许高度增长 |
| 可选列表项 | 最小 64px、12px padding、8px radius、1px 透明边框 | hover subtle；selected 蓝底、蓝边、选中控件 |
| 来源块 | source-soft 底、左侧 3px source 边、16px padding | 显示原文类型、位置及查看来源入口 |
| 逻辑块 | logic-soft 底、8px radius、16px padding | ID 与 AND / OR 节点清晰分开 |
| 结论块 | 状态浅底＋3px 状态边、16px padding | 先结论后原因，不给整张页面染红 |
| 弹窗 | 16px radius、24px padding、overlay shadow | 常规 640px，来源 800px，病历最大 1100px；宽度不超过视口减 32px |

已有 Dialog 继续使用其焦点管理；Escape、关闭按钮、关闭后回到触发点必须保留。有未提交修订时沿用现有保护逻辑，不因重构容器丢失草稿。长内容弹窗 body 上限 `calc(100dvh - 160px)`，标题与 footer 可见。

## 6. Buttons and Inputs

| 控件 | 规格 | 状态 |
|---|---|---|
| 主按钮 | 40px 高、16px 水平 padding、8px radius、14px/600、蓝底白字 | hover #1D4ED8，active #1E40AF；触屏高 44px |
| 次按钮 | 同尺寸、白底、control-border、text-secondary | hover surface-subtle；不与主按钮竞争 |
| 轻操作 | 32px 最小高、8px padding；蓝色或灰色文字 | 不仅 hover 才显示；需明确可操作名称 |
| 图标按钮 | 36×36px；触屏 44×44px；图标 18px | 必须 aria-label，Tooltip 同时支持 focus |
| 输入／选择 | 40px 高、12px 水平 padding、8px radius、14px | hover 加深边界，focus 2px 蓝圈；触屏字号 16px |
| 多行输入 | 至少 112px、12px padding、22px 行高 | 可纵向扩展；错误在字段下方 |
| Tabs | 44px 行高、20px 水平间距、2px 蓝下划线 | 选中 600 字重；键盘语义沿用 ElTabs |

单次任务路径仅有一个实心主按钮：Discovery 当前阶段的 Convert／Import，Compilation 当前阶段的 Compile／Recompile，Execution 的 Run Audit／Run Inspection Replay。Save、Validate、Request Revision 等保持可见，次级或 outline 表达。

Loading：保持按钮宽度，左侧 16px LoaderCircle＋动作文案（如 Compiling…）；阻止重复提交，但允许现有的其他独立操作。Disabled 使用控件原生 disabled，不仅降低 opacity；无法运行时显示原因，例如“Select at least one case and one rule”。只读输入保留可选中复制的文字，与禁用状态区分。

上传区：最小高 160px、1px dashed control-border、12px radius、24px padding；选中后转为紧凑文件条（图标、完整可访问文件名、大小／类型、替换）。用真实文件选择按钮提供键盘入口；只有实现了 drop 处理才显示“拖放文件”，不得仅凭虚线边框暗示支持。

## 7. Tables and Statistics

### 7.1 表格

默认表头 44px、正文行最小 52px、单元格水平 16px／垂直 12px；两行摘要自然增高到约 68px。技术绑定表可用紧凑密度：表头 40px、正文最小 44px，但不能把关键文本降到 12px。以单元格 padding 实现最小密度，不固定长文本行高。

表头 surface-subtle、14px/600；正文 white；底部分隔 1px border；hover `#F8FAFC`，selected `#EFF6FF`＋左侧指示或 checkbox。默认不同时使用深色表头、隔行强底色和单元格全边框。横向滚动时固定身份列及末尾操作列须有不透明底色。

建议列宽：ID 120–160px，规则名 200–280px，分类 140–180px，状态 140–180px，摘要 min 280px，操作 120–160px。不要把 Imported / Status 的长英文标签硬塞进 80px 列。

数值右对齐、tabular-nums；金额明确币种与小数，时间明确格式和时区上下文；缺失显示“—”并可见说明，不能伪装成 0。长规则名最多两行＋可展开；原子约束和关键结论默认换行，不能依赖鼠标 Tooltip 才能读全。已有排序、筛选、分页能力保留；只有实际支持排序的列显示排序控件。

加载时保留列头与约 5 行 skeleton；无数据、筛选无结果、请求失败分别显示说明、清除筛选或重试。页尾分页与总数右对齐，窄屏换行。

### 7.2 统计面板

每组 3–4 个指标；最小宽度 160px、padding 20px、radius 12px。顶部 12px 标签、中部 28px 数值、底部 12px 范围说明；小图标 20px 置于 36px 浅色底块，不放巨大背景水印。

- Discovery：提取规则数、已导入数、待处理数，仅使用实际任务数据。
- Compilation：总数／成功／失败／已处理，沿用当前 batch 数据；失败数量不混入未处理数量。
- Execution：已审核病例数、执行规则数、违规条目数，注明条目与病例的计数单位。
- Replay：Historical records / Ready / Unavailable，以及已有对比结果数量；分母、过滤范围必须一致。

未知或加载中的指标显示占位符，不瞬间显示 0。禁止编造准确率、节省工时、模型置信度和趋势。若未来确需分布图，优先带标签的水平条形图且保留原数据表，本轮不新增图表依赖。

## 8. Icons

统一 Lucide outline；使用 `currentColor`、24×24 viewBox、默认 stroke-width 1.75（同层保持一致）。导航 20px、按钮 16–18px、章节 20px、空状态 40px。图标与文字 gap 8px，禁止 emoji 和 Unicode 箭头作为最终控件图标。

| 语义 | Lucide 候选 |
|---|---|
| Discovery／政策原文 | FileSearch / FileText |
| Compilation／原子约束 | Workflow / ListTree |
| Execution／运行 | Play / ClipboardCheck |
| Historical Replay | History |
| 数据源／字段绑定 | Database / Link |
| Python Preview | CodeXml |
| 上传／下载／复制 | Upload / Download / Copy |
| 病历／查看证据 | FileHeart / ScanText |
| 成功／提示／错误 | CircleCheck / TriangleAlert / CircleX |
| 等待／未评估 | Clock / CircleMinus |
| 返回／展开 | ArrowLeft / ChevronDown |

名称是语义选择表；实施前核对当前锁定版本的实际导出。`VBEN/packages/@core/base/icons/src/lucide.ts` 当前只导出一个子集，不能假设全部候选已能从 `@vben/icons` 导入。优先扩充既有导出层；不在 web-ele 隐式依赖 pnpm 的传递包解析。

路由的字符串 Iconify 名称与 Vue 组件使用同一套 Lucide 视觉。修复 `APP/offline-icons.ts` 时，逐个注册真实本地 SVG 数据或使用布局支持的组件映射；真实 SVG 不依赖远程 Iconify 服务。不要继续把多种名称映射到同一 fallback。上线前断网检查三个主导航及全部常用操作图标。

紧邻可见文字的装饰图标 `aria-hidden="true"`；独立图标控件有可访问名称与 selected / expanded 状态。图标仅补充文字，不替代临床／审核结论。

## 9. Status Indicators

标签基础：最小高 24px、左右 padding 8px、上下 3px、radius 6px、12px/600、图标 14px、gap 4px。完整状态优先，长英文允许换行；不要把一切都做圆形胶囊。

| 语义层 | 状态示例 | 色彩与图标 | 注意事项 |
|---|---|---|---|
| 任务生命周期 | Queued / Running / Completed / Failed | neutral＋Clock / blue＋Loader / green＋Check / red＋X | Completed 仅代表任务结束 |
| 规则产物 | Draft / Compiled / Saved / Modified | neutral / logic / success / warning | Modified 必须保留 Recompile required |
| 审核结果 | Violation / Needs review / No violations detected | danger / warning / success | 零违规只在成功完成后显示，不代表医疗诊断 |
| 原子条件 | Satisfied / Not satisfied / Insufficient evidence / Not evaluated | success / danger / warning / neutral | 不满足条件与最终违规不能等同，仍以决策逻辑为准 |
| 历史对比 | Agreement / Disagreement / Partial / Unmatched | source / warning / warning / neutral | 一致性不代表正确性，不直接用绿色“审核通过” |
| 记录可执行性 | Ready / Unavailable | primary / neutral＋原因 | 不可执行不是违规 |

展示组件接收 `domain + status` 或先经显式映射得到视觉 variant；不要把不同业务枚举直接交给一套同名颜色。未知枚举显示中性状态及原始可读文本，不默认映射 success。列表选中态与状态 badge 独立。

## 10. Motion and Interaction

| 场景 | 时长与实现 | 约束 |
|---|---|---|
| hover / focus | 120ms，color / background / border-color | 立即可操作，不移动布局 |
| tab 内容切换 | 180ms opacity | 高度由内容决定；快速切换可打断 |
| Dialog 入场／退场 | 220ms / 140ms，opacity＋translateY(8px) | 沿用原弹层焦点与 Escape 逻辑 |
| 证据定位 | 短距离平滑滚动；落点持久高亮 | 选中内容可见，不连续闪烁 |
| 加载图标 | 约 900ms linear 旋转 | 仅真实运行时启用 |
| Skeleton | 静态或 1200ms 轻微 opacity | 不做整页反复 shimmer |

只对低成本颜色或 transform / opacity 做过渡，禁止 `transition: all`、动画 width / height、大批表格行错峰进场。每个视图最多 1–2 处运动焦点。

操作后立即反馈；持续操作显示已知阶段或真实处理计数。后端没有分阶段进度时显示“Compiling…”及不确定进度，不生成假百分比，也不假装 Semantic Decomposition 等阶段已完成。错误保留当前输入、已选病例和规则，并提供现有重试入口。长任务完成后通过一处 `role="status"`／polite live region 通知，不在每次轮询移动焦点。

```css
@media (prefers-reduced-motion: reduce) {
  .rf-theme *, .rf-theme *::before, .rf-theme *::after {
    animation: none !important;
    transition: none !important;
    scroll-behavior: auto !important;
  }
}
```

JS 中显式 `scrollIntoView({ behavior: 'smooth' })` 也须读取 reduced-motion 偏好，改用 `auto`；不能只靠上述 CSS。关闭旋转后保留文字 Running…。折叠面板支持键盘；hover 操作始终有 focus 或可见按钮等价入口。

## 11. 公共组件与实现边界

建议在 `APP/components/ruleflow/` 增加小型展示组件，不引入另一套 UI 框架，不把业务请求搬入展示层。

| 组件 | 主要接口建议 | 职责 |
|---|---|---|
| `RfPageHeader` | title / description；context / actions slots | 唯一 H1、页说明和上下文 |
| `RfPanel` | title / description / density；actions / default slots | 容器、标题、内边距 |
| `RfStatusBadge` | domain / status / label | 集中状态映射、文字＋图标 |
| `RfMetricCard` | label / value / unit / loading / tone | 明确计数口径、等宽数字 |
| `RfEmptyState` | title / description；action slot | 空、未选择、失败说明 |
| `RfSourceBlock` | sourceType / location；内容 slot，locate 事件 | 原文与来源，不修改源数据 |
| `RfCodePanel` | label / code / language | 预览、复制反馈、换行选项 |
| `RfStageNav` | items / active；select 事件 | 现有内容的阶段定位，不虚构运行阶段 |

按钮、输入、表格、Tabs、Dialog 继续使用 Element Plus，统一 theme／class；不为每个控件再封装一层。类型化 props 和 emits；保持 props 只读。现有父页面负责选择、请求、轮询、保存、修订和路由跳转。

## 12. Page-specific Visual Improvements

### 12.1 Rule Discovery

真实主页面是 `APP/views/rule/flow/RuleBatchConvert.vue`，主导航 `/rule-discovery` 重定向 `/rule/import/batch-convert`；不要误把 `RuleImport.vue` 当作此次主入口。

目标布局：

```text
Rule Discovery                          [当前阶段主操作]
Policy documents → extracted rules → IRR
[Upload & Convert] [Conversion History]
┌ 文件选择 / 文件摘要 ────────┬ 文档预览 ─────────────────┐
└───────────────────────────┴──────────────────────────┘
[Current Task / 真实进度 / 状态]
[Extracted Rules 标题]  [类型过滤] [已有导入操作]
[规则表：类别 | 对象 | 条件 | Trace | Imported]
```

去除整页大白卡套 border-card tabs 的双层结构。上传与预览在宽屏各占一半，未选择时可仅展示上传提示；上传后区域高度稳定，预览保留现有格式支持。Current Task 从普通文本堆叠改为紧凑进度带，任务名、状态、真实计数分层。

提取结果中的 IRR 用固定字段顺序：Rule Category、Constraint Object、Constraint Condition。对象加粗、条件 14/22px 自然换行；Trace 改为 FileSearch＋View source。来源弹窗采用 source 样式，完整保留原始政策记录与位置；没有来源位置时明确说明，不能伪造页码。

Conversion History 使用同一表格体系；重新打开历史任务保持原交互，不因样式修改触发再次转换或导入。

### 12.2 Rule Compilation

页面：`APP/views/rule/flow/RuleCompile.vue`，地址 `/rule/import/compile`。保留单条／批量模式及所有修订、验证、保存入口。

宽屏左侧 280–300px 规则选择列表，右侧 `minmax(0, 1fr)`。左侧规则项显示名字、类别、产物状态，选中为蓝底蓝边；搜索与分页固定在各自区域，长规则名至少两行。右侧顶部显示当前规则 ID、名称、IRR 摘要、Modified 或 Saved Compilation 状态。

内容保持现有顺序：IRR → 操作区 → Constraint-to-EMR Bindings → Decision Logic → Python Preview。本轮通过区域材质和标题层级表达语义拆解、原子约束与执行绑定，不新增阶段导航、强制多步表单或重复数据展示；详细视觉规格见第 15 节。

- 原子约束：ID 使用等宽 12px 标签，规范化约束 14/22px；来源句子放来源块，与规范化结果明确区分。
- Decision Logic：保留现有 logical_expression 的完整文本，在独立靛色逻辑条中展示；本轮不增加逻辑树、折叠或表达式解析交互。
- Execution Binding：现有 Atomic ID / Normalized Constraint / EMR Data Source / EMR Field / Audit Function 列统一密度；字段路径等宽并可换行；来源入口采用青色语义。
- Python Preview：深色 code panel、40px 标题条、13/22px 代码；长行局部横滚。保留当前“readable explanation / not standalone executable code”的说明及 Execution Plan 折叠；本轮不增加复制、换行切换等新操作。
- Revision：保留已有上下文、原子条目、差异与错误；差异用 Added / Removed 文本与符号补充颜色。Modified 警告位于工具栏前，维持 recompile 限制。
- Batch：将总数／成功／失败／处理进度做成紧凑指标带；逐条错误紧邻结果行，可展开，不用一个总红色横幅替代详情。

### 12.3 Task Execution — Case-based Audit

页面：`APP/views/task/RuleExecutionWorkbench.vue`，主地址 `/task/manage/execution`。展示名统一为 Task Execution；不改变既有 route name、别名和导航跳转。

保留 Case-based Audit / Historical Inspection Replay 两个模式。Case 模式以“选择病例＋选择规则”的两栏配置呈现，使用真实 checkbox 及明显选中样式；病例上传、全选、清空、规则搜索都保留。选择摘要置于 footer 左侧，Run Audit 位于右侧；表单不完整时在摘要旁显示缺少什么。

运行中配置保留可读上下文；在其下显示任务状态和真实处理信息。完成后 Audit Results 提升为主要阅读区域：指标带→结果表→详情。进入详情保持现有返回入口及所选上下文；返回后恢复列表位置与筛选，不再次运行。

结果行展示病例 ID、规则、分类、Finding Summary、View Details；摘要允许两行并支持完整展开。无违规成功态仅在任务 completed 后出现；失败与没有发现违规必须视觉和文字均不同。

### 12.4 Task Execution — Historical Inspection Replay

仍在同一页面，沿用现有上传、Analyze File、Review Column Mapping、Confirm Import、Run Inspection Replay、人工复核流程。

- Excel 文件条与 Discovery 使用同一上传样式；Download Example 为次操作。
- 列映射采用“Required field → Spreadsheet column → Detection”表格，完整字段名优先；已有 confidence 只标明映射检测置信度，不扩大解释为审核置信度。
- 导入后显示 Historical records / Ready / Unavailable 三个统计块；Unavailable 可展开原因，不隐藏它们。
- 对比结果表用稳定列组区分历史发现与 RuleFlow 输出；Agreement / Disagreement / Partial / Unmatched 使用文字＋状态，禁止把 Disagreement 直接标成模型错误或系统违规。
- 无对应结果时保留 View medical record；人工复核 dialog 延续“不会改变历史发现或 RuleFlow 决策”的现有说明。缺少证据与对比不一致不能合并成同一种红色错误。

### 12.5 审核详情、长病历与证据

页面：`APP/views/result/AuditDetail.vue`。必须覆盖 standalone、embedded、conditionRecordView 分支；embedded 不再叠加一个 H1 或整页 padding。

宽屏条件区约 38%、病历约 62%，间距 24px；1024px 以下上下排列。条件区保持 Rule → Branch → Atomic condition 的层级，Selected 用蓝色背景／描边，Satisfied 等状态保留独立 badge。病历标题常驻显示 Original (Chinese)，来源路径作为次级元信息。

结论按“结论 → 关键数值／原因 → 支撑证据 → 原文”顺序呈现。每条证据显示来源名称／路径、原文摘录、已有定位动作；英文解释与中文原文分段展示。点击原子条件后，条件选中、来源说明与病历落点共用同一关联对象，不凭字符串相似度生成新的证据映射。

原文高亮采用 amber evidence-bg＋深色字，当前落点可加蓝色 2px outline；不整段染红。定位失败、没有保存摘录、条件未评估各有独立说明。没有定位数据时不制造“已找到证据”的视觉结果。

阅读建议：普通政策段落 16/28px；病历 JSON 阅读器初期保持现有 24px 行节奏，先统一前景、背景、高亮与工具栏。`AuditDetail.vue` 内存在 `defaultItemHeight = 24`、容器宽度减 48px 的估算、ResizeObserver、line.content 和 DOM 定位；不能仅修改 CSS 字号或 padding 就假设定位仍准确。升级病历字体时必须同步检查折行／高度计算与 `data-record-line` 定位，缩放和 resize 后复测；本提案不要求引入新虚拟列表库。

在代码证据面板显示完整数据路径，允许 `overflow-wrap: anywhere`；普通中文段落不要使用 `word-break: break-all`。避免切换规则后旧证据高亮仍残留。长病例与特殊字符必须保留文本转义／现有安全处理，视觉标记不得改变证据内容。

### 12.6 辅助页面的一致性

主路径完成后再盘点 `RuleDetail.vue`、`AllRules.vue`、`TaskExecutionAddNewTask.vue`、`TaskResultOverview.vue`、`SpecificTaskResult.vue`、`ViolationResultQuery.vue` 等实际可达页面，按使用到的组件统一标题、表格、状态和间距。`RuleImport.vue`、`RuleCompileGenerate.vue`、`RuleTestRun.vue` 等旧文件先确认可达性；不因文件存在就优先重构，也不删除旧入口。

## 13. 分阶段实施计划

以下工作属于后续实施，不在本次文档交付中执行。顺序按“公共视觉基础 → 完整示范页 → 复杂任务页 → 证据页 → 回归”安排。

| 阶段 | 修改顺序与目标文件 | 交付与验收门槛 |
|---|---|---|
| P0：基线 | 确认当前工作区改动；记录主路由与分支；截图 1440×900、1366×768；整理真实演示数据 | 基线包含上传、提取、单条／批量编译、修订、两种执行模式、独立／嵌入详情；不依赖空页面验收 |
| P1：视觉基础 | `styles/ruleflow-tokens.css` → `ruleflow-element.css` → `bootstrap.ts` 导入顺序 → `preferences.ts` / `layouts/basic.vue` → 收敛 `global.css` | 统一外壳、品牌、焦点、控件及弹层；现有主题缓存需检查，不粗暴清空业务 localStorage |
| P2：图标与公共组件 | 既有 icons 导出层／`offline-icons.ts` → RfPageHeader / RfPanel / RfStatusBadge → RfMetricCard / RfEmptyState → RfSourceBlock / RfCodePanel / RfStageNav | 真实离线图标；组件展示页覆盖 hover、selected、loading、error、empty；不新增 UI 框架 |
| P3：Discovery 示范页 | `RuleBatchConvert.vue`：标题／tabs → 上传预览 → Current Task → 提取表 → Trace → History | 完成首个全链路视觉样板，验证转换与导入行为保持一致；收敛公共组件 API 后再推广 |
| P4：Compilation | `RuleCompile.vue`：规则列表 → IRR／工具栏 → 绑定／逻辑 → Preview → Revision → Batch | 单条与批量、已保存与未保存、Modified／失败分支均完整，所有操作可达 |
| P5：Execution | `RuleExecutionWorkbench.vue`：Case 配置 → 运行与结果 → Replay 上传／映射 → 对比表／复核 dialog | 两种模式沿用业务流程；数量与状态语义准确；不重复执行／提交 |
| P6：Evidence | `AuditDetail.vue`：结论／条件 → 原文来源 → 高亮／定位 → standalone / embedded / conditionRecordView | 复杂病例、缩放、窗口变化后定位正确，无旧证据残留；再统一其他可达辅助页面 |
| P7：交互与视觉验收 | 跨页间距、图标、文案、移动布局、loading / error、键盘、reduced-motion、断网资源 | 完整 Demo 路径回归通过，记录前后截图和已知限制，再交付视觉升级 |

每阶段保持小范围可回退提交；共享 tokens 不先一次性改坏所有页面。不要触及 `web-antd`、`web-naive` 等未使用应用；只有图标导出确需复用时才修改共享包并验证现有消费者。页面中现有后端状态、API payload、规则逻辑、证据内容与历史对比计算应保持不变。

## 14. 实施验收标准

### 视觉与可读性

- 三个主页面同一 H1 尺寸、内容起点、工作区间距、控件高度与状态词汇。
- 1440×900 与 1366×768 可清楚看见页标题、当前任务及主要操作；不依赖大面积装饰头图。
- 375、768、1024、1440px 及 200% 缩放无整页横向溢出、按钮裁切、状态标签截断；宽表和代码仅局部滚动。
- 长规则名、多个 AND / OR、超长 EMR 路径、中文病历、无英文翻译均可完整阅读。
- 字体、图标不依赖演示现场外网；断网测试真实图标是否被 fallback 覆盖。

### 交互与业务回归

- 只用键盘完成上传选择、规则选择、模式切换、打开／关闭来源与查看证据；焦点不被 sticky 标题遮住。
- loading、empty、error、disabled、selected 均有可区分的视觉与文字；reduced-motion 下仍能理解状态。
- 编译修订后仍要求重编译，Saved Compilation 与当前修改不混淆；Python Preview 说明完整保留。
- 当前病例／规则／任务选择及返回位置不因布局组件重构丢失；轮询更新不抢焦点。
- Replay 的缺少数据、对比不一致与无违规分别呈现；Request Manual Review 行为不变。
- 病历定位在长内容、换行、缩放、窗口变宽／变窄后仍对应准确原文；未找到时显示真实状态。

### 工程检查

实施阶段在 `VBEN` 根目录使用现有命令 `pnpm --filter @vben/web-ele typecheck` 与 `pnpm --filter @vben/web-ele build`，结合项目已有测试完成相关检查；不把构建成功当作视觉验收。针对证据定位、修订禁用条件和回放状态保留必要回归测试，纯间距／颜色修改使用截图与人工核对即可。本次仅新增规范文档，因此未执行应用构建或宣称上述验收已经通过。

## 15. 视觉深化：Rule Compilation 编译工作台

### 15.1 先看效果：这版要呈现什么

[打开完整静态设计稿](design/ruleflow-compilation-concept.svg)。画板为 1600×1220，展示完整纵向构图；不是 900px 高视口的首屏截图。示例规则、字段、函数和代码均仅用于排版，不代表真实医疗政策或当前程序输出。图标为线性示意，实施必须换成第 15.5 节指定的真实 Lucide 资源。

**方向：Clinical Clarity / Compiler Studio。** 白色主体、冷灰蓝背景、精细分隔线；大标题与小型模块图标形成品牌；右侧工作对象有“摘要封面”，下方技术信息逐步增加密度，最后用深色代码区域收束。希望第一眼看到产品身份，第二眼识别正在处理的规则，第三眼理解约束如何关联数据。

ui-ux-pro-max 本轮新增检索：`"minimal workspace subtle depth" --domain style` 命中 Minimalism & Swiss Style，采用网格与字重层级；`"soft ui evolution" --domain style` 命中 Soft UI Evolution，采用清晰轮廓与低强度层次阴影。保留原有 Data-Dense Dashboard 的数据呈现能力，不采用拟物凹凸、粉彩整页背景或营销 Hero。图标检索 `"icon button accessible label" --domain icons` 命中上下文语义规则，仅采用其可访问性建议，图标库按用户要求统一 Lucide。

### 15.2 从现状到新视觉：六个能看出来的变化

| 当前代码中的外观 | 改造后的具体外观 | 视觉收益 |
|---|---|---|
| 18px 页标题旁一条 4px 蓝竖线 | 48px 靛色图标底座＋30/38px 标题＋一行说明；底部细线 | 形成明确的模块身份和品牌页头 |
| 左右两个近似等权的 ElCard | 左侧轻边框规则库；右侧无大外框，摘要／技术块各有层次 | 视线集中到当前规则，减少套盒感 |
| 规则列表多张灰底小卡片 | 白底列表行、细分隔，选中项浅蓝底＋3px 内侧蓝线 | 列表更安静，选择更明确 |
| IRR 各字段同一视觉权重 | 规则名 20px；类别与对象并列；条件全宽独立阅读区 | 主体、标签与正文一眼可分 |
| 绑定表单纯按列平铺 | 表头分为约束／数据／函数三类，少量靛青图标；ID 与函数小型标签 | 不新增交互即可看出语义转换方向 |
| 逻辑表达式与预览都是普通内层区块 | 独立靛色逻辑条＋深色代码面板；白色说明区保留 | 技术结果有鲜明轮廓和终点感 |

这版不通过增加卡片数量或功能数量提升丰富度。静态画面中允许的色彩重点只有：模块图标、当前选中项、主按钮、数据／逻辑微标签、代码面板。

### 15.3 布局与区域逐一落地

**A. 页头：有身份的工作台标题。** 页头不是大色块卡片：直接放在 canvas 上，padding-bottom 20px、底部 1px `#DFE5EF`。左侧 48×48px、14px 圆角图标底座，底 `#EEF2FF`、边 `#DDE3FF`、Workflow 24px／`#4338CA`；右侧上方“RULEFLOW / COMPILATION”11px/600、字距 0.08em，下方 30/38px H1，说明 14/22px。说明可以精简为“Turn policy constraints into inspectable execution logic.”，不改变真实功能描述。全区约 108–124px，自然增长，不能固定高度裁切文字。

Single Rule / Batch Compilation 保持现有 radio-group 及 change handler，视觉变为 40px 高的浅灰槽：外层 `#E9EEF5`、padding 4px、radius 10px；选中按钮白底、1px `#DCE3EE`、轻微 1px 阴影；未选中灰字。保持在页头下方左侧，不塞入规则库。它表示工作模式，不用流程箭头或步骤编号。

**B. 左侧规则库：轻量索引。** 宽屏 272–288px，右侧 `minmax(0, 1fr)`，gap 24px；不再使用当前 `25% + 75% + gap` 的列宽组合，避免总宽度加 gap 溢出。白底、12px radius、1px border，无常驻大阴影。标题 BookOpenText 18px＋Rule Library；Refresh 保留文字和 RotateCw 16px。搜索、Search、Reset、批量分类和全选、分页均保留，搜索按钮只降为蓝色 outline，不改变 Enter／clear／reset 行为。

列表项白底，padding 14px 12px、标题 14/21px/600、类别 12/18px；行号保留。不新增未经数据支持的规则状态。选中项 `#EFF6FF`，左侧 inset 3px `#2563EB`，名称 `#1E40AF`，类别 `#475569`；非选中 hover `#F8FAFC`。选中不弹起、不扩大。分页可拆成两行显示，保留总数、page size、所有原有翻页功能。

**C. 右侧顶端：工作对象封面。** 保留 Compilation Workspace 标题和其右侧现有 Compiled / Not Compiled / No Rule Selected 标签。下面的 IRR 独立作为唯一“重点卡”：16px radius、白底、1px `#DDE4F0`、阴影 `0 4px 20px rgb(15 23 42 / 5%)`。卡片左上“Intermediate Rule Representation”14px/600＋Layers 18px；当前规则名称作为20/28px/600主文本（复用现有 ruleNameDisplay）；不重复一条无意义的介绍。

IRR 正文 padding 20px：上排 Rule Category 与 Constraint Object 两列，宽度约 40% / 60%；标签12px灰，值14px深色。类别是轻描边标签，不用大块彩色底。下排 Constraint Condition 全宽，16/26px正文置于 `#F8FAFC` 阅读区，padding 16px、radius 8px；内容完整展示，不固定高度。没有条件时沿用缺失说明，不填示例条件。

**D. 操作区：两组工具，不合并动作。** 与 IRR 间距 16px，与结果区间距 20px。一组为 Compile Rule / Recompile（实心蓝＋Play）及 View Saved Compilation（白底描边＋Archive）；另一组为 Request Revision / Validate Program / Save（轻描边＋各自小图标）。宽度足够时同一行并以16px留白分组；不足时第二组另起一行，所有文字完整显示，不能藏到 More 菜单。每个按钮40px高，图标16px；长的 View Saved Compilation 自适应文字宽度。

Modified 提示继续在操作区前显示：TriangleAlert 16px、浅琥珀底、左3px边、正文14px，Discard changes 保留。Saved Compilation 提示继续在操作区后出现，使用 Archive＋蓝灰中性来源条，文字“Previously compiled and saved result”完整保留；它表示查看的是已存结果，不是本次编译成功提示。

**E. 绑定结果：具有分组感的数据表。** 白色技术面板、12px radius、1px border，阴影弱于 IRR 或无阴影。标题区56px，左侧32px浅靛图标底座＋Workflow 18px，标题16px/600；“Atomic condition → EMR → Audit function”作为12px说明，窄屏换行。只有现有 compilationResult 条件成立才显示，不能提前画出假完成阶段。

保留五列及其内容：Atomic ID（88px）、Normalized Constraint（min 240px）、EMR Data Source（min 170px）、EMR Field（min 190px）、Audit Function（min 190px）。总最小宽度约878px；右侧区域不足时仅表格横滚，不能通过把字体缩到11px解决。首列可在后续实现中保持可见，但不增加新选择行为。表头 `#F8FAFC`／40px；行高至少64px、正文14/22px。

Atomic ID：浅靛底、靛字、6px圆角、小号等宽；Source：Database 16px青色＋普通文字，不给整格染色；EMR Field：TableProperties 16px灰青色，现有 Multiple Fields 与 View 按钮保持；Audit Function：Braces 14px＋等宽函数名，浅灰底小块，长名称可自然换行。不每个单元格都加底座，不每行都画连线。

**F. Decision Logic：一条完整可读的表达式。** 位于绑定表下面，与表格间隔16px；背景 `#F5F3FF`、边框 `#E4DFFB`、8px radius、padding16px。左上 GitBranch 16px＋Decision Logic 13px/600；表达式14/24px等宽、`#3730A3`，换行或局部横滚，保留全部符号。直接展示 logical_expression，不新解析、不重排 AND / OR、不添加真假状态点。

**G. Python Preview：整个页面的深色视觉锚点。** 保留现有 Executable Logic Preview／Previous compilation 标题与 READABLE PYTHON 提示；白色标题和说明区置于深色代码体上方。代码体 `#111C30`，边 `#24324A`，底部12px圆角，padding20px，文字 `#DCE6F3`，13/22px。代码体初始可见高度约220–300px，内容更长时明确局部滚动。无需新的编辑器、运行按钮或代码高亮依赖；可用纯文本达到对比效果。Execution Plan 折叠仍在下面，沿用现有 v-model、条件和内容。

**H. Batch 与弹窗也使用这套视觉。** 批量模式保留原布局流程：已选数量／操作 → 统计／进度 → 结果表。四项指标改为一条白色统计带（padding20px），项目之间1px竖分隔，数字28px；Total为深灰、Compiled为原有成功色、Failed为原有危险色、Processed为蓝色。只着色数字旁的小图标和局部文字，不使用四块全彩KPI卡。数据继续取 batchRows / batchCompiled / batchFailed / batchProcessed；没开始时明确保持现有0状态，不凭选中数声称已编译。

来源弹窗标题旁用Database青色图标，各source group是浅灰分组，路径等宽；修订弹窗用PencilLine，保持原有尺寸、输入、错误、提交及关闭限制。本轮不会重新组织弹窗交互。

### 15.4 三个模块如何统一且各有性格

| 模块 | 固定模块图标 | 局部强调色／浅底／边 | 着色位置 |
|---|---|---|---|
| Rule Discovery | FileSearch | `#0E7490` / `#ECFEFF` / `#C8EAF0` | 页头图标底座、文件来源小图标、Trace 区标题 |
| Rule Compilation | Workflow | `#4338CA` / `#EEF2FF` / `#DDE3FF` | 页头底座、IRR／绑定标题图标、Atomic ID |
| Task Execution | ClipboardCheck | `#1D4ED8` / `#EFF6FF` / `#D6E5FC` | 页头底座、运行配置标题、数量说明 |

三者共享字标、页头构图、白色主体、蓝色主按钮、选中样式、统计带、圆角和边框。侧栏选中始终是品牌蓝，不随模块变色。青色仍可用于任何页面的来源字段，靛色仍可用于逻辑结构。执行结果、原子状态和历史对比颜色严格沿用第9节语义，不被模块强调色覆盖。整页不增加渐变；真正大面积的深色仅用于代码内容。

卡片层次仅三档：**索引层**（白底＋边框）、**当前对象层**（16px圆角＋较明显但柔和阴影）、**技术内容层**（12px圆角＋细分隔／局部深底）。状态组件分三种外观：生命周期为24px小标签，来源说明为横向低强调条，需处理的问题为带图标和左边线的提示；相同色值不等于相同业务含义。

### 15.5 Lucide：落实到真实界面元素

| 实际位置 | Lucide | 尺寸／颜色 | 添加方式 |
|---|---|---|---|
| 三页 Header | FileSearch / Workflow / ClipboardCheck | 24px，模块色 | 48px底座，旁边保留标题 |
| Rule Library / Refresh | BookOpenText / RotateCw | 18 / 16px，灰／蓝 | 标题前／现有按钮前 |
| Search 输入／Search 按钮 | Search | 16px，灰／蓝 | 优先仅输入前缀，避免相邻重复 |
| Single Rule / Batch Compilation | 不加 | — | 文字已足够清晰，避免所有元素都图标化 |
| IRR 标题 | Layers | 18px，靛色 | 小图标，不再加大底座 |
| Compile Rule / Recompile | Play / RotateCw | 16px，白 | 与 loading 图标互斥，避免两个旋转符 |
| View Saved Compilation | Archive | 16px，灰蓝 | 保留完整按钮文案，不改为自动加载 |
| Request Revision / Validate Program / Save | PencilLine / ShieldCheck / Save | 16px，灰蓝 | 仅按钮图标，ShieldCheck不代表已经验证通过 |
| 绑定表标题／源／字段／函数 | Workflow / Database / TableProperties / Braces | 18 / 16 / 16 / 14px | 用于区分结构、数据来源和函数 |
| Decision Logic／Python 标题 | GitBranch / CodeXml | 16 / 18px | 不新增可点击行为 |
| Modified／Saved 来源条 | TriangleAlert / Archive | 16px，琥珀／灰蓝 | 必须与现有文字同时显示 |
| Discovery 文件／查看来源 | FileText / FileSearch | 18 / 16px，青色 | 上传文件条与已有 Trace 入口 |
| Execution 运行／Replay 模式说明 | Play / History | 16 / 18px，蓝／灰蓝 | 现有运行按钮与回放区域标题 |
| 已有 View Details／病历入口 | ScanText / FileHeart | 16px，灰蓝 | 仅现有入口，不添加新动作 |

保持24px viewBox、1.75描边；统计图标底座32px、表内图标无底座、按钮图标不带独立背景。真实 Lucide 命名与包导出由实施时核实，静态设计稿不作为 SVG 源码拷贝到生产。禁止给每个表头、每个分类标签、每个列表行都重复放图标。

### 15.6 交互不变清单（优先于此前扩展建议）

| 控件／区域 | 必须原样保留的条件与行为 |
|---|---|
| Compile Rule / Recompile | `disabled=!canCompile`、`loading=compiling`、`handleCompile`；文案仍由 modified 决定 |
| View Saved Compilation | 仅 `hasCode(selectedRule.ruleCode) && !batchDetail` 显示；`disabled=compiling || modified`；仍执行 `loadSaved(selectedRule, ++selectionEpoch)` |
| Request Revision | `!workingDraft || compiling || saving || revising` 禁用；仍 openRevision；保留弹窗提交和关闭限制 |
| Validate Program | `!generatedCode.trim() || modified || compiling` 禁用；testing loading；仍 handleValidate |
| Save | `!canSave` 禁用；saving loading；仍 handleSave |
| 规则选择／模式切换 | handleSelectRule / toggleBatchRule / changeCompileMode 保留，不自动编译或自动加载Saved |
| 批量操作 | startBatch / validateBatch / saveBatch / retryFailed / retryRow / viewBatchDetail / backToBatch 及其条件保留 |
| 结果区 | compilationResult、compilationSource、modified、compiled_plan 等条件保留；不改默认展开状态 |

本轮不新增 StageNav、复制代码、逻辑树、浮动运行栏、搜索即时触发或更多菜单。此前公共组件表是长期候选，不要求为这次视觉改造实现全部组件。只需要现有容器 class、图标、主题适配及少量展示抽取即可。

### 15.7 评审方式与实施优先级

先评审静态稿的四个感知结果：Header是否比蓝竖线更有品牌、右侧是否比左侧更突出、规则／绑定／逻辑／代码是否能一眼分层、按钮是否仍一眼找到。若这四项不成立，先调整构图，不继续增加规范或动画。

后续实施顺序：**Header与两栏骨架 → IRR封面和按钮组 → 绑定表／逻辑条／代码面板 → 左侧列表细节 → 批量统计／来源与修订弹窗 → 跨模块推广**。沿用P0的基线截图做同一规则、同一状态、同一视口的对照。

1440px下右侧绑定表可能需要局部横滚；1366×768首屏优先出现页头、模式、当前规则摘要与两组操作，结果可在下方自然滚动，不承诺将全部内容塞入首屏。1024px以下单栏，按钮换行，复杂表格保留局部滚动。长规则名与条件必须使卡片自然增长。

本轮未启动应用浏览器，也未做截图验证。SVG是独立设计资产、示意交互不可点击；最终Element Plus渲染、字体差异、滚动与禁用态需实施后验证。本轮不修改任何业务页面或状态语义。
