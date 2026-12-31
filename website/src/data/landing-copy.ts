export type Lang = 'en' | 'zh';

export interface MatrixNodeCopy {
  code: string;
  title: string;
  desc: string;
  cmd: string;
  receipt: string;
  guards: string[];
}

export function getLandingCopy(lang: Lang, version: string, pluginTotal: number, roleCount: number) {
  const isZh = lang === 'zh';

  const nav = isZh
    ? {
        scenes: '场景',
        routing: '核心机制',
        ecosystem: '生态',
        plugins: '插件市场',
        docs: '文档',
        langSwitch: 'EN',
        themeAria: '切换明暗主题',
        menuAria: '打开导航菜单',
      }
    : {
        scenes: 'Scenes',
        routing: 'Architecture',
        ecosystem: 'Ecosystem',
        plugins: 'Plugins',
        docs: 'Docs',
        langSwitch: '中文',
        themeAria: 'Toggle light and dark theme',
        menuAria: 'Open navigation menu',
      };

  const hero = isZh
    ? {
        metaTitle: `agent-offload (v${version}) — 锁死旗舰缓存，把噪音丢给小O`,
        metaDesc:
          '100% Python 标准库零依赖的大脑-手脚（Brain-Hands）任务卸载引擎。锁死旗舰前缀 KV Cache，用代码级机械护栏把大仓扫描、Diff 盲审与限定编辑卸载给便宜手脚。',
        h1Line1: '锁死旗舰缓存，',
        h1Accent: '把噪音丢给小O。',
        lead: '中途切模型会瞬间击穿 Prefix Cache，裸跑子代理会静默烧旗舰。把 30 秒大扫描、盲审与限定编辑交给机械护栏约束的便宜手脚。',
        ctaPrimary: '60 秒接入',
        cliCmd: 'npx skills add JazzuLu/agent-offload',
        copyDone: '已复制',
        copyAria: '复制命令',
        docsLink: '阅读文档',
        btnOffload: '⚡ 派活卸载',
        btnSwitch: '❄️ 试试中途切模型',
        soundOn: '关闭音效',
        soundOff: '开启音效',
        kvWarmVal: '96.5% WARM',
        kvBoostVal: '97.8% WARM',
        kvColdVal: '0.0% COLD!',
        receiptIdle: 'KV 96.5% WARM · 0 依赖 stdlib · 7.4× 省流',
        receiptRunning: '小O 正在隔离 85k token 噪音...',
        receiptDone: 'research → pi/worker · 4.4s · 6.9k tok（7.4× 省流）',
        receiptBroken: 'CACHE SHATTERED · 0% HIT · 冷重算惩罚',
        amnesiaText: '我是谁?',
        billTitle: 'COLD PREFILL',
        billTag: '烧钱中',
        billSubSuffix: 'k tok 冷重算',
        capsuleText: '✓ 3 行验真事实',
        switchOld: 'Opus / Pro',
        switchNew: 'Switched!',
      }
    : {
        metaTitle: `agent-offload (v${version}) — Keep Your Brain Warm. Offload the Noise.`,
        metaDesc:
          'Zero-dependency Python stdlib Brain-Hands offloading engine for Antigravity, Claude Code, Codex, and Cursor. Protect prefix KV cache with deterministic guardrails.',
        h1Line1: 'Keep your Brain warm.',
        h1Accent: 'Offload the noise.',
        lead: 'Mid-session model toggles shatter prefix KV cache; bare subagents burn flagships silently. Dispatch 30s scans, blind diff reviews & scoped edits under code-enforced guardrails.',
        ctaPrimary: 'Get Started',
        cliCmd: 'npx skills add JazzuLu/agent-offload',
        copyDone: 'Copied',
        copyAria: 'Copy command',
        docsLink: 'Read docs',
        btnOffload: '⚡ Offload noise',
        btnSwitch: '❄️ Switch model mid-chat',
        soundOn: 'Mute sound',
        soundOff: 'Enable sound',
        kvWarmVal: '96.5% WARM',
        kvBoostVal: '97.8% WARM',
        kvColdVal: '0.0% COLD!',
        receiptIdle: 'KV 96.5% WARM · 0-dep stdlib · 7.4× leaner',
        receiptRunning: 'O squad isolating 85k tokens of repo noise...',
        receiptDone: 'research → pi/worker · 4.4s · 6.9k tok (7.4× saved)',
        receiptBroken: 'CACHE SHATTERED · 0% HIT · cold prefill penalty',
        amnesiaText: 'Who am I?',
        billTitle: 'COLD PREFILL',
        billTag: 'BURNING',
        billSubSuffix: 'k tok recompute',
        capsuleText: '✓ 3 verified lines',
        switchOld: 'Opus / Pro',
        switchNew: 'Switched!',
      };

  const scenes = isZh
    ? {
        title: '应用场景',
        visual: {
          briefTitle: '✓ 验真简报',
          savedTag: '7.4× 省流',
          kvSafeTag: 'KV 0 污染',
          blindDivider: '隔离盲审沙箱 · 互不可见',
          workerALabel: '小O-A · 盲审',
          workerAFind: '1 HIGH · 鉴权绕过',
          workerBLabel: '小O-B · 交叉',
          workerBFind: '二次实锤 · 缺签名',
          roundLabel: 'ROUND 2',
          roundCap: '硬限 2 轮',
          guardTag: '机械拦截 · 0 误伤',
          repoSafe: '✓ 0 diff · SHA-256 完整',
          uiCallouts: ['959k 主脑免耗 Token', '92.6% 缓存命中', `${pluginTotal} 插件 · ${roleCount} 角色`],
        },
        items: [
          {
            key: 'research',
            tab: '噪音扫描',
            badge: '4.4s · 7.4× 省流',
            caption: '85k token 仓内噪音留在廉价手脚沙箱，只吐出 3 行带行号验真事实送回小A。',
            cmd: "offload.py run -s research -p '追踪鉴权中间件调用链'",
            receipt: '⚡ research → pi/worker · 4.4s · 6.9k tok · RO-guard PASS',
          },
          {
            key: 'council',
            tab: '双模盲审',
            badge: 'max_rounds=2',
            caption: '两个异构廉价模型在隔离盲审沙箱交叉审查 Diff，实抓隐藏安全绕过，硬限 2 轮不死循环。',
            cmd: 'offload.py run -s review-diff --council',
            receipt: '⚡ review-diff → council(2) · caught 1 HIGH · Round-2 PASS',
          },
          {
            key: 'guard',
            tab: '只读红线',
            badge: 'fail-closed · SHA-256',
            caption: '越权改文件、偷调旗舰模型或重试死循环，直接撞上代码级物理红线弹回，仓库 0 误伤。',
            cmd: '[READ_ONLY_VIOLATION] → fail-closed · src/auth.py SHA-256 OK',
            receipt: '⛔ 0 静默升级 · 0 越界写入 · 100% 确定性拦截',
          },
          {
            key: 'ui',
            tab: '本地审计台',
            badge: '127.0.0.1:8765',
            caption: `按需拉起零依赖本地审计面板，实时观测省流漏斗、任务 Trace 与 ${pluginTotal} 个官方插件。`,
            cmd: 'offload.py ui  # http://127.0.0.1:8765',
            receipt: `⚡ local UI · 0 third-party deps · ${pluginTotal} plugins ready`,
          },
        ],
      }
    : {
        title: 'Live Offload Theater',
        visual: {
          briefTitle: '✓ VERIFIED BRIEF',
          savedTag: '7.4× FEWER TOK',
          kvSafeTag: 'KV PURE',
          blindDivider: 'ISOLATED BLIND SANDBOX',
          workerALabel: 'O-A · Auditor',
          workerAFind: '1 HIGH · auth bypass',
          workerBLabel: 'O-B · Verifier',
          workerBFind: 'Confirmed · sig skip',
          roundLabel: 'ROUND 2',
          roundCap: 'max=2 cap',
          guardTag: 'HARD GATE · 0 DRIFT',
          repoSafe: '✓ 0 diff · SHA-256 OK',
          uiCallouts: ['959k Brain Tokens Saved', '92.6% Cache Hit', `${pluginTotal} Plugins · ${roleCount} Roles`],
        },
        items: [
          {
            key: 'research',
            tab: 'Noise Scan',
            badge: '4.4s · 7.4× leaner',
            caption: '85k tokens of repo noise stay trapped in a cheap worker; only 3 verified file:line facts reach your Brain.',
            cmd: "offload.py run -s research -p 'Trace auth middleware flow'",
            receipt: '⚡ research → pi/worker · 4.4s · 6.9k tok · RO-guard PASS',
          },
          {
            key: 'council',
            tab: 'Blind Council',
            badge: 'max_rounds=2',
            caption: 'Two distinct cheap models audit diffs blindly in isolated sandboxes, catching real bugs under a hard 2-round cap.',
            cmd: 'offload.py run -s review-diff --council',
            receipt: '⚡ review-diff → council(2) · caught 1 HIGH · Round-2 PASS',
          },
          {
            key: 'guard',
            tab: 'Hard Guardrails',
            badge: 'fail-closed · SHA-256',
            caption: 'Unauthorized edits, silent flagship leaks, and retry loops bounce off code-enforced gates with zero repo drift.',
            cmd: '[READ_ONLY_VIOLATION] → fail-closed · src/auth.py SHA-256 OK',
            receipt: '⛔ 0 silent upgrades · 0 stray writes · deterministic gate',
          },
          {
            key: 'ui',
            tab: 'Local Audit UI',
            badge: '127.0.0.1:8765',
            caption: `Launch an on-demand zero-dep local dashboard for token funnels, trace chains, and ${pluginTotal} plugins.`,
            cmd: 'offload.py ui  # http://127.0.0.1:8765',
            receipt: `⚡ local UI · 0 third-party deps · ${pluginTotal} plugins ready`,
          },
        ],
      };

  const routing = isZh
    ? {
        sectionTitle: '核心机制',
        band1Title: '实证 2×2 路由，热路径 ≤5ms',
        band1Sub: '热路径本地零额外 LLM 确定性拦截；冷路径按 14 天衰减 Beta 后验分动态解锁灰区。点击象限或拖动滑块实测。',
        archLink: '阅读冷热双路径架构 →',
        matrixLink: '完整 2×2 兼容矩阵 →',
        xHigh: '高噪音 / 上下文污染 →',
        xLow: '← 低噪音',
        yHigh: '▲ 高判断（大脑留守）',
        yLow: '▼ 可机械验证',
        qTopLeft: 'Q2 · Brain 留守',
        qBottomLeft: 'Q3 · 极小直办',
        qBottomRight: 'Q4 · 默认卸载',
        betaLabel: 'Beta 后验分',
        trustedLabel: 'G-trusted · 解锁直派',
        splitLabel: 'G-split · 强制先拆',
        band2Title: '代码级零信任，不靠 Prompt 祈祷',
        band2Sub: '只读场景用文件树 SHA-256 机械验真，写操作用白名单锁死路径，任何偷调旗舰或卡死循环直接 fail-closed 熔断。',
        band2Link: '查看全部机械护栏 →',
        band2Pills: ['SHA-256 只读验真', 'max_rounds=2 硬限', '零静默升级旗舰'],
        band2Diagram: {
          zoneLabel: '旗舰大脑安全域 · Prefix KV 锁定',
          workerLabel: '廉价手脚沙箱',
          blockedLabel: '物理拦截',
          blockedList: ['偷调旗舰模型', '越权修改仓库', '无限重试死循环'],
        },
        nodes: {
          l1: {
            code: 'L1-noise · 默认卸载',
            title: '多文件只读扫描 / 日志排障 / 事实核查',
            desc: '读 >2 文件或 >200 行源码，派给只读便宜手脚，阻止噪音冲刷小A缓存。',
            cmd: "offload.py run -s research -p '追踪鉴权调用链'",
            receipt: '⚡ research → pi/worker · 4.4s · 6.9k tok · [L1-noise]',
            guards: ['shell_explore_burst', 'SHA-256 只读核查', '[UNVERIFIED_PATH]'],
          },
          l2: {
            code: 'L2-exec · 默认卸载',
            title: '可机械验证的限定编辑与单测闭环',
            desc: '用 --files 锁死改写白名单，用 --verify-cmd 跑单测验真，越界即 fail-closed。',
            cmd: "offload.py run -s exec --files src/a.py --verify-cmd 'pytest -q'",
            receipt: '⚡ exec → pi/worker · 28s · [L2-exec] · 14 passed',
            guards: ['[TRUST_VIOLATION]', 'max_rounds=2', '[STALL_DETECTED]'],
          },
          l0: {
            code: 'L0-tiny · 大脑直办',
            title: '极小无歧义动作（交接成本 > 执行成本）',
            desc: '单次 git status 或 ≤10 行修改由小A直办；15 分钟超阈值自动触发 l0_drift 提醒。',
            cmd: '# Brain direct — 0 spawn overhead',
            receipt: '⚡ brain-direct · [L0-tiny] · l0_drift 1/4',
            guards: ['l0_drift (15m >=4 files)', 'edit_burst 去重'],
          },
          l3: {
            code: 'L3-arch · 旗舰留守',
            title: '架构权衡 / 并发安全 / 核心文风与一手 PRD',
            desc: '验证成本等于亲自解决的任务必须留在大脑，防止便宜模型有损压缩丢掉 framing。',
            cmd: '# Brain direct — primary spec uncompressed',
            receipt: '⚡ brain-direct · [L3-arch] · primary read',
            guards: ['[DIRECT_READ_RECOMMENDED]', '[NEEDS_BRAIN_DECISION]'],
          },
          gray: {
            code: 'G-split / G-trusted · 动态灰区',
            title: '高噪音 + 高判断：默认先拆，仅实证高分直派',
            desc: '默认拆为「L1 收集 → L3 决策 → L2 执行」；仅当 14 天衰减 Beta ≥ 80 且 n_eff ≥ 5 解锁直派。',
            cmd: "offload.py run -s independent-plan -p '盲拟缓存重构方案'",
            receipt: '⚡ gray-zone · beta=72 < 80 → [G-split]',
            guards: ['14d Beta Posterior', 'scene@gray 分桶', '零静默升级旗舰'],
          },
        } as Record<string, MatrixNodeCopy>,
      }
    : {
        sectionTitle: 'Core Architecture',
        band1Title: 'Empirical 2×2 Routing in ≤5ms',
        band1Sub: 'Deterministic local hot path with zero extra LLM calls; 14-day decayed Beta posterior unlocks gray zones strictly by proof.',
        archLink: 'Read hot/cold architecture →',
        matrixLink: 'Full 2×2 compatibility matrix →',
        xHigh: 'High Noise / Context Bloat →',
        xLow: '← Low Noise',
        yHigh: '▲ High Judgment (Brain)',
        yLow: '▼ Mechanically Verifiable',
        qTopLeft: 'Q2 · Brain Only',
        qBottomLeft: 'Q3 · Direct Tiny',
        qBottomRight: 'Q4 · Offload First',
        betaLabel: 'Beta Posterior',
        trustedLabel: 'G-trusted · Direct',
        splitLabel: 'G-split · Split First',
        band2Title: 'Code-Enforced Trust, Not Prompt Wishes',
        band2Sub: 'Read-only scenes verify SHA-256 tree integrity, edits lock strict path allowlists, and flagship leaks or retry loops fail closed.',
        band2Link: 'Explore mechanical guardrails →',
        band2Pills: ['SHA-256 RO Proof', 'max_rounds=2 Cap', 'Zero Silent Upgrades'],
        band2Diagram: {
          zoneLabel: 'Flagship Brain Sanctuary · Warm KV',
          workerLabel: 'Cheap Worker Sandbox',
          blockedLabel: 'BLOCKED',
          blockedList: ['Flagship leak', 'Out-of-scope write', 'Infinite retry loop'],
        },
        nodes: {
          l1: {
            code: 'L1-noise · Offload Default',
            title: 'Multi-File Scans / Log Triage / Fact-Check',
            desc: 'Scans >2 files or >200 lines run in read-only cheap workers so noise never bloats Brain.',
            cmd: "offload.py run -s research -p 'Trace auth call graph'",
            receipt: '⚡ research → pi/worker · 4.4s · 6.9k tok · [L1-noise]',
            guards: ['shell_explore_burst', 'SHA-256 RO check', '[UNVERIFIED_PATH]'],
          },
          l2: {
            code: 'L2-exec · Offload Default',
            title: 'Scoped Edits & Automated Test Loops',
            desc: 'Constrained by --files allowlist and verified via --verify-cmd; out-of-scope edits fail closed.',
            cmd: "offload.py run -s exec --files src/a.py --verify-cmd 'pytest -q'",
            receipt: '⚡ exec → pi/worker · 28s · [L2-exec] · 14 passed',
            guards: ['[TRUST_VIOLATION]', 'max_rounds=2', '[STALL_DETECTED]'],
          },
          l0: {
            code: 'L0-tiny · Brain Direct',
            title: 'Tiny Unambiguous Actions',
            desc: 'Single git status or <=10-line edit stays direct; >=4 files in 15m triggers l0_drift.',
            cmd: '# Brain direct — 0 spawn overhead',
            receipt: '⚡ brain-direct · [L0-tiny] · l0_drift 1/4',
            guards: ['l0_drift (15m >=4 files)', 'deduped with edit_burst'],
          },
          l3: {
            code: 'L3-arch · Brain Mandatory',
            title: 'Architecture, Security & Primary Specs',
            desc: 'Tasks where checking equals solving stay uncompressed in your flagship Brain.',
            cmd: '# Brain direct — primary spec uncompressed',
            receipt: '⚡ brain-direct · [L3-arch] · primary read',
            guards: ['[DIRECT_READ_RECOMMENDED]', '[NEEDS_BRAIN_DECISION]'],
          },
          gray: {
            code: 'G-split / G-trusted · Dynamic Gray Zone',
            title: 'High Noise + High Judgment: Split Until Proven',
            desc: 'Splits into L1 gather → L3 decide → L2 exec by default; unlocks G-trusted only at Beta >= 80 & n_eff >= 5.',
            cmd: "offload.py run -s independent-plan -p 'Blind cache refactor proposal'",
            receipt: '⚡ gray-zone · beta=72 < 80 → [G-split]',
            guards: ['14d Beta Posterior', 'scene@gray bucket', '0 silent flagship upgrades'],
          },
        } as Record<string, MatrixNodeCopy>,
      };

  const ecosystem = isZh
    ? {
        title: '任意大脑，任意手脚',
        subtitle: '不绑死供应商、不抢占宿主。点击轨道节点或切换接入方式。',
        tabs: [
          {
            key: 'cli',
            label: 'CLI-First（默认）',
            desc: '0 常驻 MCP 进程、0 schema token 税，一键把主流宿主接入本机便宜 CLI、HTTP API 与 ACP。',
            cmd: 'npx skills add JazzuLu/agent-offload',
            moreLabel: 'CLI 速查手册',
            moreHref: '/zh/docs/cli-reference/',
            chips: ['Claude Code', 'Cursor', 'Codex', 'Antigravity', 'pi', 'opencode', 'grok', 'HTTP API', 'ACP'],
          },
          {
            key: 'native',
            label: '宿主原生子代理',
            desc: '无需额外 API Key，一条命令编译只读廉价子代理（ao-research / ao-review-diff），自带 SHA-256 防劫持。',
            cmd: 'offload.py init-host cursor --mode native',
            moreLabel: '对比三种派发模式',
            moreHref: '/zh/docs/modes/',
            chips: ['ao-research', 'ao-review-diff', 'ao-plan', '0 Extra Keys', 'SHA-256 Pin', 'Cursor', 'Claude Code', 'Codex', 'Antigravity'],
          },
          {
            key: 'plugins',
            label: `插件微内核 (${pluginTotal})`,
            desc: `已上线 ${pluginTotal} 个插件、${roleCount} 个专家角色与免 API 额度 Personal Agent，全站公开目录一行启用。`,
            cmd: 'offload.py plugin on builtin/ux-ui-reviewer',
            moreLabel: '浏览插件市场',
            moreHref: '/zh/plugins/',
            chips: ['ux-ui-reviewer', 'architect', 'security', 'grok-bot', 'websearch', 'Personal Agents', 'Council', `${pluginTotal} 插件`, `${roleCount} 角色`],
          },
        ],
      }
    : {
        title: 'Any Brain. Any Worker.',
        subtitle: 'Zero vendor lock-in. Click any node on the 3D orbit or switch dispatch modes.',
        tabs: [
          {
            key: 'cli',
            label: 'CLI-First',
            desc: '0 idle MCP daemons, 0 schema token tax. Connect your flagship IDE to any local CLI, fast API, or ACP.',
            cmd: 'npx skills add JazzuLu/agent-offload',
            moreLabel: 'CLI reference',
            moreHref: '/docs/cli-reference/',
            chips: ['Claude Code', 'Cursor', 'Codex', 'Antigravity', 'pi', 'opencode', 'grok', 'HTTP API', 'ACP'],
          },
          {
            key: 'native',
            label: 'Host-Native',
            desc: 'Zero extra API keys. Compile read-only cheap native subagents with SHA-256 anti-shadowing.',
            cmd: 'offload.py init-host cursor --mode native',
            moreLabel: 'Compare 3 modes',
            moreHref: '/docs/modes/',
            chips: ['ao-research', 'ao-review-diff', 'ao-plan', '0 Extra Keys', 'SHA-256 Pin', 'Cursor', 'Claude Code', 'Codex', 'Antigravity'],
          },
          {
            key: 'plugins',
            label: `Plugins (${pluginTotal})`,
            desc: `${pluginTotal} live plugins, ${roleCount} specialist roles, and quota-aware Personal Agents ready in one command.`,
            cmd: 'offload.py plugin on builtin/ux-ui-reviewer',
            moreLabel: 'Browse Marketplace',
            moreHref: '/plugins/',
            chips: ['ux-ui-reviewer', 'architect', 'security', 'grok-bot', 'websearch', 'Personal Agents', 'Council', `${pluginTotal} Plugins`, `${roleCount} Roles`],
          },
        ],
      };

  const closing = isZh
    ? {
        title: '锁住大脑，卸载噪音。',
        sub: '开源免费、100% Python 标准库零依赖，一条命令即可接入。',
        wakeHint: '轻点唤醒小A与小O',
        tabs: [
          {
            key: 'cli',
            label: '命令行',
            code: 'curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash',
          },
          {
            key: 'ai',
            label: '让 AI 自己装',
            code: '请阅读 https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md 为我安装并配置 agent-offload：仅向我确认一次便宜 worker/fast 模型绑定与宿主 Hook 设置，随后运行 offload.py doctor 验收并汇报结果。',
          },
          {
            key: 'win',
            label: 'Windows',
            code: 'irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1 | iex',
          },
        ],
        ctaDocs: '开始使用',
        ctaPlugins: '插件市场',
        footerDocs: '文档',
        footerPlugins: '插件市场',
        footerChangelog: '更新日志',
      }
    : {
        title: 'Keep the Brain. Offload the noise.',
        sub: 'Open-source, 100% Python stdlib zero dependencies. Live in one command.',
        wakeHint: 'Click to wake A & O',
        tabs: [
          {
            key: 'cli',
            label: 'Shell',
            code: 'curl -fsSL https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.sh | bash',
          },
          {
            key: 'ai',
            label: 'Let AI Install',
            code: 'Install and configure agent-offload by following https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md — ask me once to confirm cheap worker/fast bindings and host hooks, verify with `offload.py doctor`, and summarize.',
          },
          {
            key: 'win',
            label: 'Windows',
            code: 'irm https://raw.githubusercontent.com/JazzuLu/agent-offload/main/scripts/install.ps1 | iex',
          },
        ],
        ctaDocs: 'Get Started',
        ctaPlugins: 'Plugins',
        footerDocs: 'Docs',
        footerPlugins: 'Plugins',
        footerChangelog: 'Changelog',
      };

  return { isZh, nav, hero, scenes, routing, ecosystem, closing };
}
