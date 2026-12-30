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
        routing: '路由',
        ecosystem: '生态',
        plugins: '插件市场',
        docs: '文档',
        langSwitch: 'EN',
        themeAria: '切换明暗主题',
        menuAria: '打开导航菜单',
      }
    : {
        scenes: 'Scenes',
        routing: 'Routing',
        ecosystem: 'Ecosystem',
        plugins: 'Plugins',
        docs: 'Docs',
        langSwitch: '中文',
        themeAria: 'Toggle light and dark theme',
        menuAria: 'Open navigation menu',
      };

  const hero = isZh
    ? {
        metaTitle: `agent-offload (v${version}) — 锁死旗舰大脑缓存，把噪音丢给小O`,
        metaDesc:
          '100% Python 标准库零依赖的大脑-手脚（Brain-Hands）任务卸载引擎。锁死旗舰前缀 KV Cache，用代码级机械护栏把大仓扫描、Diff 盲审与限定编辑卸载给便宜手脚。',
        eyebrowPrefix: `v${version} · 0 deps · `,
        eyebrowKvWarm: '96.5% 暖 KV',
        eyebrowKvCold: '0% 缓存击穿!',
        eyebrowSuffix: ' · 7.4× 省流',
        h1Line1: '锁死旗舰大脑缓存，',
        h1Accent: '把噪音丢给小O。',
        lead: '中途切模型会瞬间击穿 Prefix Cache，裸跑子代理会静默烧旗舰。把 30 秒大扫描、盲审与限定编辑交给机械护栏约束的便宜手脚。',
        ctaPrimary: '60 秒接入',
        cliCmd: 'npx skills add JazzuLu/agent-offload',
        copyDone: '已复制',
        copyAria: '复制',
        docsLink: '阅读完整文档',
        scrollCue: '向下滑动 · 看小O跳进实战剧场',
        btnOffload: '⚡ 派活卸载',
        btnSwitch: '❄️ 试试中途切模型',
        soundOn: '关闭音效',
        soundOff: '开启音效',
        dragHint: '可拖拽小O · 可轻戳小A',
        kvLabel: '小A Prefix Cache',
        kvWarmVal: '96.5% WARM',
        kvBoostVal: '97.8% WARM',
        kvColdVal: '0.0% COLD!',
        receiptIdle: '⚡ AO: standby · KV 4/4 WARM · 0% noise leak',
        receiptRunning: '⚡ AO: research → 小O squad isolating 85k tok noise...',
        receiptDone: '⚡ AO: research → pi/worker · 4.4s · 6.9k tok (7.4× saved)',
        receiptBroken: '⚠ CACHE SHATTERED · 0% HIT · cold prefill penalty',
        amnesiaText: '我是谁?',
        billTitle: 'COLD PREFILL',
        billTag: '烧钱中',
        billSubSuffix: 'k tok 冷重算',
        capsuleText: '✓ 3 lines 事实',
        switchOld: 'Opus / Pro',
        switchNew: 'Switched!',
      }
    : {
        metaTitle: `agent-offload (v${version}) — Keep Your Brain's Cache. Offload the Noise.`,
        metaDesc:
          'Zero-dependency Python stdlib Brain-Hands offloading engine for Antigravity, Claude Code, Codex, and Cursor. Protect prefix KV cache with deterministic guardrails.',
        eyebrowPrefix: `v${version} · 0 deps · `,
        eyebrowKvWarm: '96.5% warm KV',
        eyebrowKvCold: '0% CACHE HIT!',
        eyebrowSuffix: ' · 7.4× lean',
        h1Line1: 'Keep your Brain warm.',
        h1Accent: 'Offload the noise.',
        lead: 'Mid-session model toggles shatter prefix KV cache; bare subagents burn flagships silently. Dispatch 30s scans, blind diff reviews & scoped edits under code-enforced guardrails.',
        ctaPrimary: 'Get Started',
        cliCmd: 'npx skills add JazzuLu/agent-offload',
        copyDone: 'Copied',
        copyAria: 'Copy',
        docsLink: 'Read docs',
        scrollCue: 'Scroll · Watch O leap into action',
        btnOffload: '⚡ Offload noise',
        btnSwitch: '❄️ Switch model mid-chat',
        soundOn: 'Mute sound',
        soundOff: 'Enable sound',
        dragHint: 'Drag O · Poke A',
        kvLabel: 'Brain Prefix Cache',
        kvWarmVal: '96.5% WARM',
        kvBoostVal: '97.8% WARM',
        kvColdVal: '0.0% COLD!',
        receiptIdle: '⚡ AO: standby · KV 4/4 WARM · 0% noise leak',
        receiptRunning: '⚡ AO: research → O squad isolating 85k tok noise...',
        receiptDone: '⚡ AO: research → pi/worker · 4.4s · 6.9k tok (7.4× saved)',
        receiptBroken: '⚠ CACHE SHATTERED · 0% HIT · cold prefill penalty',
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
        index: '01 / SCENES',
        title: '高噪音外包，确定性交付',
        subtitle: '每一幕都跑在独立廉价子进程里，带着机器验证过的回执回来。',
        visual: {
          briefTitle: '✓ 验真简报',
          savedTag: '7.4× 省流',
          kvSafeTag: 'KV 0 污染',
          blindDivider: '隔离盲审沙箱 · 互不可见',
          workerALabel: '小O-A · 盲审',
          workerAFind: '抓出 1 HIGH 绕过',
          workerBLabel: '小O-B · 交叉',
          workerBFind: '二次交叉实锤',
          roundLabel: '第 2 轮门禁',
          roundCap: '硬限 2 轮',
          guardTag: '机械拦回 · 0 误伤',
          repoSafe: '✓ 0 diff · SHA-256 完整',
          uiCallouts: ['7.4× 省流漏斗', '实时 Trace 链', `${pluginTotal} 插件 · ${roleCount} 角色`],
        },
        items: [
          {
            key: 'research',
            tab: '噪音扫描',
            badge: 'research · 4.4s · 7.4× 省流',
            caption: '12 个文件、85k token 噪音留在便宜手脚沙箱，只回传 3 行带行号 [VERIFIED] 证据。',
            cmd: "$ offload.py run -s research -p '追踪鉴权中间件调用链'",
            receipt: '⚡ AO: research → pi/worker · 4.4s · 6.9k tok · RO-guard PASS',
          },
          {
            key: 'council',
            tab: '双模盲审',
            badge: 'review-diff --council · max_rounds=2',
            caption: '两个异构廉价模型在只读沙箱交叉盲审 Diff，实抓隐藏安全绕过，代码硬限最多 2 轮不死循环。',
            cmd: '$ offload.py run -s review-diff --council',
            receipt: '⚡ AO: review-diff → council(2) · caught 1 HIGH · Round-2 PASS',
          },
          {
            key: 'guard',
            tab: '只读红线',
            badge: 'fail-closed · SHA-256 机械拦截',
            caption: '不靠 Prompt 祈祷：越权改文件、偷调旗舰模型或卡死循环，直接撞上物理红线弹回，仓库 0 误伤。',
            cmd: '[READ_ONLY_VIOLATION] → fail-closed · src/auth.py SHA-256 OK',
            receipt: '⛔ [FLAGSHIP_LEAK_DETECTED] · [MAX_ROUNDS_EXCEEDED] · 0 静默升级',
          },
          {
            key: 'ui',
            tab: '本地审计台',
            badge: '127.0.0.1:8765 · 0 依赖标准库',
            caption: `按需拉起本地审计面板：查看订阅省流漏斗、实时任务链、以及 ${pluginTotal} 个插件与 ${roleCount} 个专家角色。`,
            cmd: '$ offload.py ui  # http://127.0.0.1:8765',
            receipt: `⚡ AO: local UI · 0 third-party deps · ${pluginTotal} plugins ready`,
          },
        ],
      }
    : {
        index: '01 / SCENES',
        title: 'Offload the noise. Keep the proof.',
        subtitle: 'Every high-noise task runs in an isolated cheap worker and returns a verified brief.',
        visual: {
          briefTitle: '✓ VERIFIED BRIEF',
          savedTag: '7.4× FEWER TOK',
          kvSafeTag: 'KV PURE',
          blindDivider: 'ISOLATED BLIND SANDBOX',
          workerALabel: 'O-A · Auditor',
          workerAFind: '1 HIGH auth bypass',
          workerBLabel: 'O-B · Verifier',
          workerBFind: 'Confirmed sig skip',
          roundLabel: 'ROUND 2 GATE',
          roundCap: 'max=2 hard cap',
          guardTag: 'HARD GATE · 0 DRIFT',
          repoSafe: '✓ 0 diff · SHA-256 OK',
          uiCallouts: ['7.4× Token Funnel', 'Live Trace Chain', `${pluginTotal} Plugins · ${roleCount} Roles`],
        },
        items: [
          {
            key: 'research',
            tab: 'Noise Scan',
            badge: 'research · 4.4s · 7.4× leaner',
            caption: '85k tokens of repo noise stay trapped in a read-only worker; only 3 [VERIFIED] file:line facts enter your Brain.',
            cmd: "$ offload.py run -s research -p 'Trace auth middleware flow'",
            receipt: '⚡ AO: research → pi/worker · 4.4s · 6.9k tok · RO-guard PASS',
          },
          {
            key: 'council',
            tab: 'Blind Council',
            badge: 'review-diff --council · max_rounds=2',
            caption: 'Two distinct cheap models cross-audit diffs in read-only sandboxes, catching real security bugs under a hard 2-round cap.',
            cmd: '$ offload.py run -s review-diff --council',
            receipt: '⚡ AO: review-diff → council(2) · caught 1 HIGH · Round-2 PASS',
          },
          {
            key: 'guard',
            tab: 'Hard Guardrails',
            badge: 'fail-closed · SHA-256 verified',
            caption: 'Code-enforced boundaries, not prompt wishes: unauthorized edits, flagship leaks, and retry loops bounce off hard gates.',
            cmd: '[READ_ONLY_VIOLATION] → fail-closed · src/auth.py SHA-256 OK',
            receipt: '⛔ [FLAGSHIP_LEAK_DETECTED] · [MAX_ROUNDS_EXCEEDED] · 0 silent upgrades',
          },
          {
            key: 'ui',
            tab: 'Local Audit UI',
            badge: '127.0.0.1:8765 · zero-dep stdlib',
            caption: `Launch an on-demand loopback dashboard for quota funnels, trace chains, and ${pluginTotal} plugins + ${roleCount} specialist roles.`,
            cmd: '$ offload.py ui  # http://127.0.0.1:8765',
            receipt: `⚡ AO: local UI · 0 third-party deps · ${pluginTotal} plugins ready`,
          },
        ],
      };

  const routing = isZh
    ? {
        index: '02 / ROUTING ENGINE',
        title: '实证 2×2 路由坐标系',
        subtitle: '热路径 ≤5ms 本地确定性拦截，冷路径按 14 天衰减 Beta 后验分动态解锁灰区。点节点或拖动滑块实测。',
        hotBadge: '热路径 ≤5ms · 0 额外 LLM · 离线 CAS 调优',
        archLink: '查看冷热双路径架构 →',
        matrixLink: '完整 2×2 与兼容矩阵 →',
        xHigh: '高噪音 / 上下文污染 →',
        xLow: '← 低噪音',
        yHigh: '▲ 高判断成本（Brain 留守）',
        yLow: '▼ 低判断成本（可机械验证）',
        qTopLeft: 'Q2 · Brain 留守',
        qBottomLeft: 'Q3 · 极小直办',
        qBottomRight: 'Q4 · 默认卸载',
        betaLabel: 'scene@gray Beta 后验分',
        trustedLabel: 'G-trusted（解锁直派）',
        splitLabel: 'G-split（强制先拆）',
        nodes: {
          l1: {
            code: 'L1-noise · 默认卸载',
            title: '多文件只读扫描 / 日志排障 / 事实核查',
            desc: '读 >2 文件或 >200 行源码，派给只读便宜手脚，阻止噪音冲刷小A缓存。',
            cmd: "offload.py run -s research -p '追踪鉴权调用链'",
            receipt: '⚡ AO: research → pi/worker · 4.4s · 6.9k tok · [L1-noise]',
            guards: ['shell_explore_burst', 'SHA-256 只读核查', '[UNVERIFIED_PATH]'],
          },
          l2: {
            code: 'L2-exec · 默认卸载',
            title: '可机械验证的限定编辑与单测闭环',
            desc: '用 --files 锁死改写白名单，用 --verify-cmd 跑单测验真，越界即 fail-closed。',
            cmd: "offload.py run -s exec --files src/a.py --verify-cmd 'pytest -q'",
            receipt: '⚡ AO: exec → pi/worker · 28s · [L2-exec] · 14 passed',
            guards: ['[TRUST_VIOLATION]', 'max_rounds=2', '[STALL_DETECTED]'],
          },
          l0: {
            code: 'L0-tiny · 大脑直办',
            title: '极小无歧义动作（交接成本 > 执行成本）',
            desc: '单次 git status 或 ≤10 行修改由小A直办；15 分钟超阈值自动触发 l0_drift 提醒。',
            cmd: '# Brain direct — 0 spawn overhead',
            receipt: '⚡ AO: brain-direct · [L0-tiny] · l0_drift 1/4',
            guards: ['l0_drift (15m >=4 files)', 'edit_burst 去重'],
          },
          l3: {
            code: 'L3-arch · 旗舰留守',
            title: '架构权衡 / 并发安全 / 核心文风与一手 PRD',
            desc: '验证成本等于亲自解决的任务必须留在大脑，防止便宜模型有损压缩丢掉 framing。',
            cmd: '# Brain direct — primary spec uncompressed',
            receipt: '⚡ AO: brain-direct · [L3-arch] · primary read',
            guards: ['[DIRECT_READ_RECOMMENDED]', '[NEEDS_BRAIN_DECISION]'],
          },
          gray: {
            code: 'G-split / G-trusted · 动态灰区',
            title: '高噪音 + 高判断：默认先拆，仅实证高分直派',
            desc: '默认拆为「L1 收集 → L3 决策 → L2 执行」；仅当 14 天衰减 Beta ≥ 80 且 n_eff ≥ 5 解锁直派。',
            cmd: "offload.py run -s independent-plan -p '盲拟缓存重构方案'",
            receipt: '⚡ AO: gray-zone · beta=72 < 80 → [G-split]',
            guards: ['14d Beta Posterior', 'scene@gray 独立分桶', '零静默升级旗舰'],
          },
        } as Record<string, MatrixNodeCopy>,
      }
    : {
        index: '02 / ROUTING ENGINE',
        title: 'Empirical 2×2 Routing Matrix',
        subtitle: '≤5ms local deterministic hot path + 14-day decayed Beta posterior unlocking gray zones by proof. Click nodes or drag Beta.',
        hotBadge: 'Hot Path ≤5ms · 0 Extra LLM · Offline CAS Tune',
        archLink: 'Read hot/cold architecture →',
        matrixLink: 'Full 2×2 & host matrix →',
        xHigh: 'High Noise / Context Bloat →',
        xLow: '← Low Noise',
        yHigh: '▲ High Judgment Cost (Keep in Brain)',
        yLow: '▼ Mechanically Verifiable (Tests / Lint)',
        qTopLeft: 'Q2 · Brain Only',
        qBottomLeft: 'Q3 · Direct Tiny',
        qBottomRight: 'Q4 · Offload First',
        betaLabel: 'scene@gray Beta Posterior',
        trustedLabel: 'G-trusted (Direct)',
        splitLabel: 'G-split (Split First)',
        nodes: {
          l1: {
            code: 'L1-noise · Offload Default',
            title: 'Multi-File Scans / Log Triage / Fact-Check',
            desc: 'Scans >2 files or >200 lines run in read-only cheap workers so noise never bloats Brain.',
            cmd: "offload.py run -s research -p 'Trace auth call graph'",
            receipt: '⚡ AO: research → pi/worker · 4.4s · 6.9k tok · [L1-noise]',
            guards: ['shell_explore_burst', 'SHA-256 RO check', '[UNVERIFIED_PATH]'],
          },
          l2: {
            code: 'L2-exec · Offload Default',
            title: 'Scoped Edits & Automated Test Loops',
            desc: 'Constrained by --files allowlist and verified via --verify-cmd; out-of-scope edits fail closed.',
            cmd: "offload.py run -s exec --files src/a.py --verify-cmd 'pytest -q'",
            receipt: '⚡ AO: exec → pi/worker · 28s · [L2-exec] · 14 passed',
            guards: ['[TRUST_VIOLATION]', 'max_rounds=2', '[STALL_DETECTED]'],
          },
          l0: {
            code: 'L0-tiny · Brain Direct',
            title: 'Tiny Unambiguous Actions',
            desc: 'Single git status or <=10-line edit stays direct; >=4 files in 15m triggers l0_drift.',
            cmd: '# Brain direct — 0 spawn overhead',
            receipt: '⚡ AO: brain-direct · [L0-tiny] · l0_drift 1/4',
            guards: ['l0_drift (15m >=4 files)', 'deduped with edit_burst'],
          },
          l3: {
            code: 'L3-arch · Brain Mandatory',
            title: 'Architecture, Security & Primary Specs',
            desc: 'Tasks where checking equals solving stay uncompressed in your flagship Brain.',
            cmd: '# Brain direct — primary spec uncompressed',
            receipt: '⚡ AO: brain-direct · [L3-arch] · primary read',
            guards: ['[DIRECT_READ_RECOMMENDED]', '[NEEDS_BRAIN_DECISION]'],
          },
          gray: {
            code: 'G-split / G-trusted · Dynamic Gray Zone',
            title: 'High Noise + High Judgment: Split Until Proven',
            desc: 'Splits into L1 gather → L3 decide → L2 exec by default; unlocks G-trusted only at Beta >= 80 & n_eff >= 5.',
            cmd: "offload.py run -s independent-plan -p 'Blind cache refactor proposal'",
            receipt: '⚡ AO: gray-zone · beta=72 < 80 → [G-split]',
            guards: ['14d Beta Posterior', 'scene@gray bucket', '0 silent flagship upgrades'],
          },
        } as Record<string, MatrixNodeCopy>,
      };

  const ecosystem = isZh
    ? {
        index: '03 / ANY BRAIN × ANY WORKER',
        title: '任意旗舰大脑，任意便宜手脚',
        subtitle: '不绑死供应商、不抢占宿主。按你的订阅和本机 CLI 自由组合。',
        tabs: [
          {
            key: 'cli',
            label: 'CLI-First（默认）',
            desc: '0 常驻 MCP 进程、0 schema token 税，一键把 Claude Code / Cursor / Codex / Antigravity 接入本机便宜 CLI、HTTP API 与 ACP。',
            cmd: 'npx skills add JazzuLu/agent-offload',
            moreLabel: '查看 CLI 速查手册',
            moreHref: '/zh/docs/cli-reference/',
            chips: ['Claude Code', 'Cursor', 'Codex', 'Antigravity', 'pi', 'opencode', 'grok', 'HTTP API', 'ACP'],
          },
          {
            key: 'native',
            label: '宿主原生便宜子代理',
            desc: '无需额外 API Key，一条命令编译只读廉价子代理（ao-research / ao-review-diff），自带 SHA-256 防劫持与 2 轮硬限。',
            cmd: 'offload.py init-host cursor --mode native',
            moreLabel: '了解三种派发模式',
            moreHref: '/zh/docs/modes/',
            chips: ['ao-research', 'ao-review-diff', 'ao-plan', '0 Extra Keys', 'SHA-256 Pin', 'Cursor', 'Claude Code', 'Codex', 'Antigravity'],
          },
          {
            key: 'plugins',
            label: `插件微内核 (${pluginTotal})`,
            desc: `已上线 ${pluginTotal} 个插件、${roleCount} 个专家角色与免 API 额度 Personal Agent，全站公开目录支持 1 行安装。`,
            cmd: 'offload.py plugin on builtin/ux-ui-reviewer',
            moreLabel: '逛逛插件市场',
            moreHref: '/zh/plugins/',
            chips: ['ux-ui-reviewer', 'architect', 'security', 'grok-bot', 'websearch', 'Personal Agents', 'Council', `${pluginTotal} 插件`, `${roleCount} 角色`],
          },
        ],
      }
    : {
        index: '03 / ANY BRAIN × ANY WORKER',
        title: 'Any Brain. Any cheap Worker.',
        subtitle: 'Zero vendor lock-in. Mix your flagship IDE with any local CLI, API, ACP, or native subagent.',
        tabs: [
          {
            key: 'cli',
            label: 'CLI-First (Default)',
            desc: '0 idle MCP daemons, 0 schema token tax. Pair Claude Code, Cursor, Codex, or Antigravity with local CLIs, fast HTTP APIs, or ACP.',
            cmd: 'npx skills add JazzuLu/agent-offload',
            moreLabel: 'CLI reference',
            moreHref: '/docs/cli-reference/',
            chips: ['Claude Code', 'Cursor', 'Codex', 'Antigravity', 'pi', 'opencode', 'grok', 'HTTP API', 'ACP'],
          },
          {
            key: 'native',
            label: 'Host-Native Subagents',
            desc: 'Zero extra API keys. Compile read-only cheap native subagents (ao-research / ao-review-diff) with SHA-256 anti-shadowing.',
            cmd: 'offload.py init-host cursor --mode native',
            moreLabel: 'Compare 3 modes',
            moreHref: '/docs/modes/',
            chips: ['ao-research', 'ao-review-diff', 'ao-plan', '0 Extra Keys', 'SHA-256 Pin', 'Cursor', 'Claude Code', 'Codex', 'Antigravity'],
          },
          {
            key: 'plugins',
            label: `Plugin Kernel (${pluginTotal})`,
            desc: `${pluginTotal} live plugins, ${roleCount} specialist roles, and quota-aware Personal Agents ready to enable in one command.`,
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
        sub: '开源免费、100% Python 标准库零依赖，一条命令 60 秒跑通。',
        wakeHint: '点一下叫醒打盹的小A与小O',
        tabs: [
          {
            key: 'cli',
            label: '命令行（推荐）',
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
        ctaDocs: '开始阅读文档',
        ctaPlugins: '浏览插件市场',
        footerNote: `100% Python stdlib 零依赖 · MIT · 自动同步自 SSOT (v${version})`,
        footerDocs: '文档',
        footerPlugins: '插件市场',
        footerChangelog: '更新日志',
      }
    : {
        title: 'Keep the Brain. Offload the noise.',
        sub: 'Open-source, 100% Python stdlib zero dependencies. Live in 60 seconds.',
        wakeHint: 'Click to wake up A & O',
        tabs: [
          {
            key: 'cli',
            label: 'CLI (Recommended)',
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
        ctaDocs: 'Read Quickstart',
        ctaPlugins: 'Browse Plugins',
        footerNote: `100% Python stdlib zero-dep · MIT · SSOT synced (v${version})`,
        footerDocs: 'Docs',
        footerPlugins: 'Plugins',
        footerChangelog: 'Changelog',
      };

  const story = isZh
    ? {
        leapTag: '接单！我去扫噪音 →',
        splitBrain: '小A 留守高判断',
        splitWorker: '小O 接管高噪音',
      }
    : {
        leapTag: 'On it! Isolating noise →',
        splitBrain: 'A guards judgment',
        splitWorker: 'O takes the noise',
      };

  return { isZh, nav, hero, story, scenes, routing, ecosystem, closing };
}
