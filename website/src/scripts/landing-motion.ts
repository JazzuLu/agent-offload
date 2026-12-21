import gsap from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { TextPlugin } from 'gsap/TextPlugin';

gsap.registerPlugin(ScrollTrigger, TextPlugin);

export function initLandingExperience() {
  const root = document.documentElement;
  const lang = root.dataset.lang === 'zh' ? 'zh' : 'en';
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  // 1. Theme persistence
  const savedTheme = localStorage.getItem('ao-theme');
  if (savedTheme === 'light' || savedTheme === 'dark') {
    root.dataset.theme = savedTheme;
  }
  const themeBtn = document.getElementById('themeToggle');
  themeBtn?.addEventListener('click', () => {
    const next = root.dataset.theme === 'light' ? 'dark' : 'light';
    root.dataset.theme = next;
    localStorage.setItem('ao-theme', next);
  });

  // 2. Toast helper
  const toastEl = document.getElementById('aoToast');
  let toastTimer: number | undefined;
  const showToast = (msg: string) => {
    if (!toastEl) return;
    toastEl.textContent = msg;
    toastEl.classList.add('show');
    window.clearTimeout(toastTimer);
    toastTimer = window.setTimeout(() => toastEl.classList.remove('show'), 1900);
  };

  // 3. GSAP Hero Typewriter Slogan (crawlable static H1 preserved via sr-only + progressive target)
  const twLine1 = document.getElementById('twLine1');
  const twLine2 = document.getElementById('twLine2');
  const line1Text = twLine1?.dataset.text || '';
  const line2Text = twLine2?.dataset.text || '';

  if (twLine1 && twLine2) {
    if (reduced) {
      twLine1.textContent = line1Text;
      twLine2.textContent = line2Text;
    } else {
      twLine1.textContent = '';
      twLine2.textContent = '';
      const heroTl = gsap.timeline({ defaults: { ease: 'none' } });
      heroTl
        .to(twLine1, { duration: 0.75, text: line1Text })
        .to(twLine2, { duration: 0.65, text: line2Text }, '+=0.08');
    }
  }

  // 4. GSAP ScrollTrigger Bidirectional Animations (Vertical Reverse + SVG Scrub + Horizontal Pinned Scroll)
  if (!reduced) {
    const mm = gsap.matchMedia();

    // 4a. Vertical bidirectional reveals (scroll down -> play, scroll back up -> reverse cleanly)
    gsap.utils.toArray<HTMLElement>('.v-reveal').forEach((el) => {
      gsap.fromTo(
        el,
        { y: 28, opacity: 0 },
        {
          y: 0,
          opacity: 1,
          duration: 0.65,
          ease: 'power3.out',
          scrollTrigger: {
            trigger: el,
            start: 'top 84%',
            end: 'top 35%',
            toggleActions: 'play none none reverse',
          },
        }
      );
    });

    // 4b. SVG Architecture Circuit Paths — Scrubbed Bidirectionally with Scroll!
    const svgPaths = gsap.utils.toArray<SVGGeometryElement>('.scrub-draw-path');
    svgPaths.forEach((p) => {
      const len = p.getTotalLength();
      gsap.set(p, { strokeDasharray: len, strokeDashoffset: len });
    });

    const archTrigger = document.getElementById('archScrubTrigger');
    if (archTrigger && svgPaths.length > 0) {
      const archTl = gsap.timeline({
        scrollTrigger: {
          trigger: archTrigger,
          start: 'top 78%',
          end: 'bottom 42%',
          scrub: 0.7,
        },
      });
      archTl
        .to('.scrub-draw-hot', { strokeDashoffset: 0, stagger: 0.12, ease: 'none' }, 0)
        .fromTo(
          '.scrub-node-hot',
          { opacity: 0.35, scale: 0.96, transformOrigin: 'center center' },
          { opacity: 1, scale: 1, stagger: 0.12, ease: 'power2.out' },
          0.08
        )
        .to('.scrub-draw-cold', { strokeDashoffset: 0, stagger: 0.12, ease: 'none' }, 0.35)
        .fromTo(
          '.scrub-node-cold',
          { opacity: 0.35, scale: 0.96, transformOrigin: 'center center' },
          { opacity: 1, scale: 1, stagger: 0.12, ease: 'power2.out' },
          0.42
        );
    }

    // 4c. 2x2 Coordinate System SVG Axes — Scrubbed Bidirectionally on Scroll!
    const axisPaths = gsap.utils.toArray<SVGGeometryElement>('.coord-axis-draw');
    axisPaths.forEach((p) => {
      const len = p.getTotalLength();
      gsap.set(p, { strokeDasharray: len, strokeDashoffset: len });
    });
    const matrixTrigger = document.getElementById('matrix');
    if (matrixTrigger && axisPaths.length > 0) {
      const mTl = gsap.timeline({
        scrollTrigger: {
          trigger: matrixTrigger,
          start: 'top 76%',
          end: 'top 25%',
          scrub: 0.6,
        },
      });
      mTl
        .to('.coord-axis-draw', { strokeDashoffset: 0, stagger: 0.15, ease: 'none' }, 0)
        .fromTo(
          '.coord-node',
          { opacity: 0.25, scale: 0.75, transformOrigin: 'center center' },
          { opacity: 1, scale: 1, stagger: 0.08, ease: 'back.out(1.4)' },
          0.2
        );
    }

    // 4d. Benchmark bars — Play on scroll down, Reverse on scroll up
    gsap.utils.toArray<HTMLElement>('.bench-bar-fill').forEach((bar) => {
      gsap.fromTo(
        bar,
        { scaleX: 0 },
        {
          scaleX: 1,
          duration: 0.8,
          ease: 'power3.out',
          scrollTrigger: {
            trigger: bar,
            start: 'top 88%',
            toggleActions: 'play none none reverse',
          },
        }
      );
    });

    // 4e. Desktop Horizontal Pinned Scroll Track (scroll down -> slide right, scroll up -> rewind!)
    mm.add('(min-width: 961px)', () => {
      const section = document.getElementById('hscrollSection');
      const track = document.getElementById('hscrollTrack');
      const fill = document.getElementById('hscrollFill');
      const counter = document.getElementById('hscrollCounter');
      if (!section || !track) return;

      const getDistance = () => Math.max(0, track.scrollWidth - window.innerWidth + 140);
      const totalCards = track.querySelectorAll('.h-card').length;

      gsap.to(track, {
        x: () => -getDistance(),
        ease: 'none',
        scrollTrigger: {
          trigger: section,
          start: 'top top+=60',
          end: () => `+=${getDistance()}`,
          pin: true,
          scrub: 0.9,
          invalidateOnRefresh: true,
          onUpdate: (self) => {
            if (fill) fill.style.width = `${Math.max(12, Math.round(self.progress * 100))}%`;
            if (counter) {
              const cur = Math.min(totalCards, Math.max(1, Math.round(self.progress * (totalCards - 1)) + 1));
              counter.textContent = `${String(cur).padStart(2, '0')} / ${String(totalCards).padStart(2, '0')}`;
            }
          },
        },
      });
    });
  }

  // 5. Interactive Hero CLI Terminal
  const termBody = document.getElementById('termBody');
  const kvGoodBar = document.getElementById('kvGoodBar');
  const kvGoodVal = document.getElementById('kvGoodVal');
  const kvBadBar = document.getElementById('kvBadBar');
  const kvBadVal = document.getElementById('kvBadVal');
  const scenesDataRaw = document.getElementById('aoScenesData')?.textContent;
  const scenesMap = scenesDataRaw ? JSON.parse(scenesDataRaw) : {};
  let timers: number[] = [];

  const renderTerminal = (sceneKey: string) => {
    timers.forEach((id) => window.clearTimeout(id));
    timers = [];
    document.querySelectorAll<HTMLButtonElement>('.term-tab').forEach((btn) => {
      btn.classList.toggle('active', btn.dataset.scene === sceneKey);
    });
    const sc = scenesMap[sceneKey];
    if (!sc || !termBody) return;
    termBody.innerHTML = '';
    if (kvGoodBar) kvGoodBar.style.width = `${sc.good[0]}%`;
    if (kvGoodVal) kvGoodVal.textContent = sc.good[1];
    if (kvBadBar) kvBadBar.style.width = `${sc.bad[0]}%`;
    if (kvBadVal) kvBadVal.textContent = sc.bad[1];

    sc.lines.forEach((line: { cls: string; pre?: string; text: string }, idx: number) => {
      const appendLine = () => {
        const div = document.createElement('div');
        div.className = `t-line ${line.cls}`;
        if (line.pre) {
          const sp = document.createElement('span');
          sp.className = 't-p';
          sp.textContent = line.pre;
          div.appendChild(sp);
        }
        div.appendChild(document.createTextNode(line.text));
        termBody.appendChild(div);
      };
      if (reduced) appendLine();
      else timers.push(window.setTimeout(appendLine, idx * 160));
    });
  };

  document.querySelectorAll<HTMLButtonElement>('.term-tab').forEach((tab) => {
    tab.addEventListener('click', () => {
      if (tab.dataset.scene) renderTerminal(tab.dataset.scene);
    });
  });

  window.addEventListener('keydown', (e) => {
    const tag = (e.target as HTMLElement)?.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA') return;
    if (e.key === '1') renderTerminal('research');
    if (e.key === '2') renderTerminal('guard');
    if (e.key === '3') renderTerminal('council');
  });
  renderTerminal('research');

  // 6. Interactive 2x2 Coordinate System + Live Beta Slider
  const nodesRaw = document.getElementById('aoNodesData')?.textContent;
  const nodesMap = nodesRaw ? JSON.parse(nodesRaw) : {};
  let activeNode = 'l1';

  const renderNode = (key: string) => {
    activeNode = key;
    document.querySelectorAll<SVGGElement>('.coord-node').forEach((n) => {
      n.classList.toggle('active', n.dataset.node === key);
    });
    const d = nodesMap[key];
    if (!d) return;
    const setText = (id: string, val: string) => {
      const el = document.getElementById(id);
      if (el) el.textContent = val;
    };
    setText('insCode', d.code);
    setText('insTitle', d.title);
    setText('insDesc', d.desc);
    setText('insCmd', d.cmd);
    setText('insReceipt', d.receipt);
    const wrap = document.getElementById('insGuards');
    if (wrap) {
      wrap.innerHTML = '';
      d.guards.forEach((g: string) => {
        const span = document.createElement('span');
        span.className = 'tag';
        span.textContent = g;
        wrap.appendChild(span);
      });
    }
  };

  document.querySelectorAll<SVGGElement>('.coord-node').forEach((node) => {
    node.addEventListener('click', () => {
      if (node.dataset.node) renderNode(node.dataset.node);
    });
  });

  const betaSlider = document.getElementById('betaSlider') as HTMLInputElement | null;
  const updateBeta = (val: number, focusGray: boolean) => {
    const trusted = val >= 80;
    const numEl = document.getElementById('betaNum');
    const badgeEl = document.getElementById('betaBadge');
    const core = document.getElementById('grayCore');
    const ring = document.getElementById('grayRing');
    const lbl = document.getElementById('grayLabel');
    const color = trusted ? '#10b981' : '#f59e0b';

    if (numEl) numEl.textContent = `${val} / 100`;
    if (badgeEl) {
      badgeEl.className = `beta-pill ${trusted ? 'trusted' : 'split'}`;
      badgeEl.textContent = trusted
        ? lang === 'zh'
          ? 'G-trusted（解锁直派）'
          : 'G-trusted (Direct OK)'
        : lang === 'zh'
          ? 'G-split（强制先拆）'
          : 'G-split (Split First)';
    }
    core?.setAttribute('fill', color);
    ring?.setAttribute('stroke', color);
    if (lbl) lbl.textContent = trusted ? `G-trusted (Beta ${val})` : `G-split (Beta ${val})`;

    if (nodesMap.gray) {
      nodesMap.gray.receipt = trusted
        ? lang === 'zh'
          ? `⚡ AO: gray-zone · beta=${val} (n_eff=6.2 >= 5) -> [G-trusted] 直派 cheap worker`
          : `⚡ AO: gray-zone · beta=${val} (n_eff=6.2 >= 5) -> [G-trusted] direct worker dispatch`
        : lang === 'zh'
          ? `⚡ AO: gray-zone · beta=${val} (n_eff=6.2) < 80 -> [G-split] 先 L1 收集再交旗舰大脑`
          : `⚡ AO: gray-zone · beta=${val} (n_eff=6.2) < 80 -> [G-split] gather L1 -> decide L3`;
    }
    if (focusGray) renderNode('gray');
    else if (activeNode === 'gray' && nodesMap.gray) {
      const rEl = document.getElementById('insReceipt');
      if (rEl) rEl.textContent = nodesMap.gray.receipt;
    }
  };

  betaSlider?.addEventListener('input', () => updateBeta(Number(betaSlider.value), true));
  renderNode('l1');
  if (betaSlider) updateBeta(Number(betaSlider.value), false);

  // 7. Quickstart Install Tabs & Copy Prompt CTA
  const qsCode = document.getElementById('qsCode');
  const qsRaw = document.getElementById('aoQuickstartData')?.textContent;
  const qsMap = qsRaw ? JSON.parse(qsRaw) : {};
  let activeQs = 'ai';

  const setQsTab = (key: string) => {
    activeQs = key;
    document.querySelectorAll<HTMLButtonElement>('.qs-tab').forEach((b) => {
      b.classList.toggle('active', b.dataset.qs === key);
    });
    if (qsCode && qsMap[key]) qsCode.textContent = qsMap[key];
  };
  document.querySelectorAll<HTMLButtonElement>('.qs-tab').forEach((btn) => {
    btn.addEventListener('click', () => {
      if (btn.dataset.qs) setQsTab(btn.dataset.qs);
    });
  });
  setQsTab('ai');

  document.getElementById('qsCopyBtn')?.addEventListener('click', async () => {
    const txt = qsMap[activeQs] || '';
    try {
      await navigator.clipboard.writeText(txt);
      showToast(lang === 'zh' ? '✓ 已复制安装命令' : '✓ Copied command');
    } catch {
      showToast(lang === 'zh' ? '请手动复制代码块' : 'Copy manually');
    }
  });

  document.getElementById('copyAgentPromptBtn')?.addEventListener('click', async () => {
    const prompt =
      'Install and configure agent-offload by following https://raw.githubusercontent.com/JazzuLu/agent-offload/main/AGENT-INSTALL-PROMPT.md — ask me once to confirm cheap worker/fast model bindings and host MCP/hook setup, verify with `offload.py doctor`, and summarize the result.';
    try {
      await navigator.clipboard.writeText(prompt);
      showToast(lang === 'zh' ? '✓ 已复制 AI 自动安装指令' : '✓ Copied Agent Install Prompt');
    } catch {
      showToast(lang === 'zh' ? '请前往 Quickstart 复制' : 'See Quickstart section');
    }
  });
}
