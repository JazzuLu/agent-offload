import gsap from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { initHeroPhysics } from './hero-physics';

gsap.registerPlugin(ScrollTrigger);

interface MatrixNode {
  code: string;
  title: string;
  desc: string;
  cmd: string;
  receipt: string;
  guards: string[];
}

interface OrbitTab {
  key: string;
  label: string;
  desc: string;
  cmd: string;
  moreLabel: string;
  moreHref: string;
  chips: string[];
}

interface InstallTab {
  key: string;
  label: string;
  code: string;
}

function initThemeToggle() {
  const btn = document.getElementById('aoThemeToggle');
  if (!btn) return;
  const apply = (theme: 'dark' | 'light') => {
    document.documentElement.dataset.theme = theme;
    try {
      localStorage.setItem('ao-theme', theme);
      localStorage.setItem('starlight-theme', theme);
    } catch {
      /* ignore storage blocks */
    }
  };
  btn.addEventListener('click', () => {
    const cur = document.documentElement.dataset.theme === 'light' ? 'light' : 'dark';
    apply(cur === 'light' ? 'dark' : 'light');
  });
}

function initAnchorSmoothScroll() {
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  document.querySelectorAll<HTMLAnchorElement>('a[href^="#"]').forEach((link) => {
    link.addEventListener('click', (e) => {
      const href = link.getAttribute('href') || '';
      if (href.length < 2) return;
      const target = document.querySelector<HTMLElement>(href);
      if (!target) return;
      e.preventDefault();
      target.scrollIntoView({ behavior: reduced ? 'auto' : 'smooth', block: 'start' });
    });
  });
}

function initRippleBackground() {
  const canvas = document.getElementById('aoRippleBg') as HTMLCanvasElement | null;
  if (!canvas) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  let W = 0;
  let H = 0;
  let tint = '52,211,153';
  const pointer = { x: -999, y: -999 };
  const pulses: { x: number; y: number; r: number; maxR: number; alpha: number; color: string }[] = [];

  function resize() {
    W = window.innerWidth;
    H = window.innerHeight;
    canvas!.width = W * dpr;
    canvas!.height = H * dpr;
    ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();
  window.addEventListener('resize', resize, { passive: true });
  window.addEventListener('pointermove', (e) => {
    pointer.x = e.clientX;
    pointer.y = e.clientY;
  }, { passive: true });

  window.addEventListener('ao:hero-atmo', ((e: CustomEvent<{ atmo: string }>) => {
    const atmo = e.detail?.atmo || 'warm';
    const heroEl = document.getElementById('heroSection');
    const kvEl = document.getElementById('heroEyebrowKv');
    if (heroEl) heroEl.dataset.atmo = atmo;
    if (kvEl) {
      kvEl.textContent = atmo === 'cold' ? (kvEl.dataset.cold || '0% COLD') : (kvEl.dataset.warm || '96.5% warm KV');
    }
    tint = atmo === 'cold' ? '56,189,248' : '52,211,153';
    pulses.push({ x: W * 0.65, y: H * 0.42, r: 16, maxR: 520, alpha: 0.42, color: tint });
  }) as EventListener);

  let rafId = 0;
  function stopDraw() {
    if (!rafId) return;
    cancelAnimationFrame(rafId);
    rafId = 0;
  }
  function startDraw() {
    if (rafId || document.hidden) return;
    rafId = requestAnimationFrame(draw);
  }
  function draw() {
    rafId = 0;
    if (document.hidden) return;
    ctx!.clearRect(0, 0, W, H);
    const isLight = document.documentElement.dataset.theme === 'light';
    const gap = 46;
    const cols = Math.ceil(W / gap) + 1;
    const rows = Math.ceil(H / gap) + 1;

    for (let i = pulses.length - 1; i >= 0; i--) {
      const p = pulses[i];
      p.r += 7.5;
      p.alpha *= 0.962;
      if (p.alpha < 0.015 || p.r > p.maxR) pulses.splice(i, 1);
    }

    const baseDot = isLight ? 'rgba(22,23,27,0.08)' : 'rgba(255,255,255,0.065)';
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        let x = c * gap;
        let y = r * gap;
        const dx = x - pointer.x;
        const dy = y - pointer.y;
        const dist = Math.hypot(dx, dy);
        let glow = 0;
        let col = tint;

        if (dist < 165 && dist > 0.1) {
          const f = (1 - dist / 165) * 9;
          x += (dx / dist) * f;
          y += (dy / dist) * f;
          glow = Math.max(glow, (1 - dist / 165) * 0.42);
        }
        for (const p of pulses) {
          const pd = Math.hypot(x - p.x, y - p.y);
          const band = Math.abs(pd - p.r);
          if (band < 48) {
            const w = (1 - band / 48) * p.alpha;
            const ang = Math.atan2(y - p.y, x - p.x);
            x += Math.cos(ang) * w * 13;
            y += Math.sin(ang) * w * 13;
            glow = Math.max(glow, w * 0.9);
            col = p.color;
          }
        }
        ctx!.fillStyle = glow > 0.04 ? `rgba(${col},${(isLight ? 0.2 : 0.14) + glow * 0.65})` : baseDot;
        ctx!.beginPath();
        ctx!.arc(x, y, 1.15 + glow * 1.4, 0, Math.PI * 2);
        ctx!.fill();
      }
    }
    rafId = requestAnimationFrame(draw);
  }

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopDraw();
    else startDraw();
  });
  startDraw();
}

function initScenesTheater() {
  const root = document.querySelector<HTMLElement>('[data-scenes]');
  if (!root) return;
  const tabs = [...root.querySelectorAll<HTMLButtonElement>('[data-scene-tab]')];
  const panels = [...root.querySelectorAll<HTMLElement>('[data-scene-panel]')];
  if (!tabs.length) return;

  let active = 0;
  let manualLocked = false;
  let inView = false;
  let timer = 0;

  function select(idx: number, auto = false) {
    active = (idx + tabs.length) % tabs.length;
    tabs.forEach((t, i) => {
      const on = i === active;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      t.setAttribute('tabindex', on ? '0' : '-1');
      t.classList.remove('auto');
      if (on && auto && !manualLocked) {
        void t.offsetWidth;
        t.classList.add('auto');
      }
    });
    panels.forEach((p, i) => p.classList.toggle('active', i === active));
  }

  function schedule() {
    window.clearTimeout(timer);
    if (manualLocked || !inView) return;
    timer = window.setTimeout(() => {
      select(active + 1, true);
      schedule();
    }, 6000);
  }

  tabs.forEach((t, i) => {
    t.addEventListener('click', () => {
      manualLocked = true;
      window.clearTimeout(timer);
      select(i, false);
    });
    t.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      e.preventDefault();
      manualLocked = true;
      window.clearTimeout(timer);
      const next = e.key === 'ArrowRight' ? (i + 1) % tabs.length : (i - 1 + tabs.length) % tabs.length;
      select(next, false);
      tabs[next]?.focus();
    });
  });

  root.addEventListener('mouseenter', () => {
    root.classList.add('paused');
    window.clearTimeout(timer);
  });
  root.addEventListener('mouseleave', () => {
    root.classList.remove('paused');
    if (!manualLocked && inView) schedule();
  });

  const io = new IntersectionObserver((entries) => {
    inView = entries.some((en) => en.isIntersecting);
    if (inView && !manualLocked) {
      select(active, true);
      schedule();
    } else {
      window.clearTimeout(timer);
    }
  }, { threshold: 0.2 });
  io.observe(root);

  const dash = document.getElementById('dashShowcase');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  if (dash && !reduced) {
    dash.addEventListener('pointermove', (e) => {
      if (e.pointerType !== 'mouse') return;
      const r = dash.getBoundingClientRect();
      const nx = (e.clientX - r.left) / r.width - 0.5;
      const ny = (e.clientY - r.top) / r.height - 0.5;
      dash.style.transform = `perspective(900px) rotateY(${(nx * 5).toFixed(2)}deg) rotateX(${(-ny * 4).toFixed(2)}deg)`;
    });
    dash.addEventListener('pointerleave', () => {
      dash.style.transform = '';
    });
  }
}

function initMatrix() {
  const root = document.querySelector<HTMLElement>('[data-matrix]');
  if (!root) return;
  const nodes: Record<string, MatrixNode> = JSON.parse(root.dataset.nodes || '{}');
  const meta: { trustedLabel: string; splitLabel: string } = JSON.parse(root.dataset.meta || '{}');

  const miCode = document.getElementById('miCode');
  const miTitle = document.getElementById('miTitle');
  const miDesc = document.getElementById('miDesc');
  const miCmd = document.getElementById('miCmd');
  const miReceipt = document.getElementById('miReceipt');
  const miGuards = document.getElementById('miGuards');
  const slider = document.getElementById('betaSlider') as HTMLInputElement | null;
  const betaScore = document.getElementById('betaScore');
  const betaBadge = document.getElementById('betaBadge');
  const grayQuad = document.getElementById('grayQuad');
  const grayCore = document.getElementById('grayCore');
  const grayHalo = document.getElementById('grayHalo');
  const grayLabel = document.getElementById('grayNodeLabel');

  const mascotA = document.getElementById('archMascotA');
  const mascotO = document.getElementById('archMascotO');
  const splitBeam = document.getElementById('archSplitBeam');
  const crown = document.getElementById('archCrown');
  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;

  let currentKey = 'l1';

  function moveMascotsFor(key: string, score: number) {
    if (!mascotA || !mascotO) return;
    const trusted = score >= 80;

    let ax = 114;
    let ay = 104;
    let ox = 410;
    let oy = 240;
    let showSplit = false;
    let showCrown = false;

    if (key === 'l3') {
      ax = 176;
      ay = 72;
      ox = 448;
      oy = 266;
    } else if (key === 'l0') {
      ax = 176;
      ay = 258;
      ox = 448;
      oy = 266;
    } else if (key === 'l1') {
      ax = 114;
      ay = 104;
      ox = 410;
      oy = 240;
    } else if (key === 'l2') {
      ax = 114;
      ay = 104;
      ox = 520;
      oy = 278;
    } else if (key === 'gray') {
      if (trusted) {
        ax = 114;
        ay = 104;
        ox = 468;
        oy = 74;
        showCrown = true;
      } else {
        ax = 216;
        ay = 112;
        ox = 428;
        oy = 112;
        showSplit = true;
      }
    }

    if (reduced) {
      mascotA.setAttribute('transform', `translate(${ax}, ${ay})`);
      mascotO.setAttribute('transform', `translate(${ox}, ${oy})`);
      splitBeam?.setAttribute('opacity', showSplit ? '0.85' : '0');
      crown?.setAttribute('opacity', showCrown ? '1' : '0');
      return;
    }

    gsap.to(mascotA, {
      attr: { transform: `translate(${ax}, ${ay})` },
      duration: 0.58,
      ease: 'back.out(1.5)',
      overwrite: 'auto',
    });
    gsap.to(mascotO, {
      attr: { transform: `translate(${ox}, ${oy})` },
      duration: 0.62,
      ease: 'back.out(1.7)',
      overwrite: 'auto',
    });
    if (splitBeam) {
      gsap.to(splitBeam, { attr: { opacity: showSplit ? 0.85 : 0 }, duration: 0.3, overwrite: 'auto' });
    }
    if (crown) {
      gsap.to(crown, { attr: { opacity: showCrown ? 1 : 0 }, duration: 0.35, overwrite: 'auto' });
    }
  }

  function renderNode(key: string) {
    const n = nodes[key];
    if (!n) return;
    currentKey = key;
    root!.querySelectorAll('.coord-node').forEach((el) => {
      el.classList.toggle('active', el.getAttribute('data-node') === key);
    });
    const score = Number(slider?.value ?? 72);
    const trusted = score >= 80;
    if (miCode) miCode.textContent = key === 'gray' ? `${trusted ? 'G-trusted' : 'G-split'} · Beta ${score}` : n.code;
    if (miTitle) miTitle.textContent = n.title;
    if (miDesc) miDesc.textContent = n.desc;
    if (miCmd) miCmd.textContent = n.cmd.startsWith('#') ? n.cmd : `$ ${n.cmd}`;
    if (miReceipt) {
      miReceipt.textContent = key === 'gray'
        ? n.receipt
            .replace(/beta=\d+\s*(<|>=)\s*80/, `beta=${score} ${trusted ? '>=' : '<'} 80`)
            .replace(/\[G-(split|trusted)\]/, trusted ? '[G-trusted]' : '[G-split]')
        : n.receipt;
    }
    if (miGuards) {
      miGuards.innerHTML = '';
      n.guards.forEach((g) => {
        const sp = document.createElement('span');
        sp.textContent = g;
        miGuards.appendChild(sp);
      });
    }
    moveMascotsFor(key, score);
  }

  root.querySelectorAll<SVGGElement>('.coord-node').forEach((g) => {
    const key = g.getAttribute('data-node') || 'l1';
    g.addEventListener('click', () => renderNode(key));
    g.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        renderNode(key);
      }
    });
  });

  function updateBeta() {
    if (!slider) return;
    const score = Number(slider.value);
    const trusted = score >= 80;
    if (betaScore) betaScore.textContent = `${score} / 100`;
    if (betaBadge) {
      betaBadge.textContent = trusted ? meta.trustedLabel : meta.splitLabel;
      betaBadge.classList.toggle('trusted', trusted);
    }
    if (grayQuad) {
      grayQuad.setAttribute('fill', trusted ? 'url(#arch-trustedHatch)' : 'url(#arch-grayHatch)');
      grayQuad.setAttribute('stroke', trusted ? 'rgba(52,211,153,0.48)' : 'rgba(251,191,36,0.34)');
    }
    const color = trusted ? '#34d399' : '#fbbf24';
    grayCore?.setAttribute('fill', color);
    grayHalo?.setAttribute('fill', color);
    if (grayLabel) grayLabel.textContent = `${trusted ? 'G-trusted' : 'G-split'} (Beta ${score})`;
    if (currentKey === 'gray') renderNode('gray');
  }

  slider?.addEventListener('input', () => {
    renderNode('gray');
    updateBeta();
  });
  updateBeta();
}

function initStoryChoreography() {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const path12 = document.getElementById('conduitPath12') as SVGPathElement | null;
  const dot12 = document.getElementById('conduitDot12');
  if (path12) {
    const len = path12.getTotalLength();
    gsap.set(path12, { strokeDasharray: len, strokeDashoffset: len });
    gsap.to(path12, {
      strokeDashoffset: 0,
      ease: 'none',
      scrollTrigger: {
        trigger: '#conduitHeroScenes',
        start: 'top 92%',
        end: 'bottom 45%',
        scrub: 0.4,
      },
    });
    if (dot12) {
      gsap.fromTo(
        dot12,
        { attr: { cy: 6 } },
        {
          attr: { cy: 66 },
          ease: 'none',
          scrollTrigger: {
            trigger: '#conduitHeroScenes',
            start: 'top 92%',
            end: 'bottom 45%',
            scrub: 0.4,
          },
        },
      );
    }
  }

  const path23A = document.getElementById('conduitPath23A') as SVGPathElement | null;
  const path23O = document.getElementById('conduitPath23O') as SVGPathElement | null;
  [path23A, path23O].forEach((p) => {
    if (!p) return;
    const len = p.getTotalLength();
    gsap.set(p, { strokeDasharray: len, strokeDashoffset: len });
    gsap.to(p, {
      strokeDashoffset: 0,
      ease: 'none',
      scrollTrigger: {
        trigger: '#conduitScenesArch',
        start: 'top 92%',
        end: 'bottom 42%',
        scrub: 0.45,
      },
    });
  });

  const actor = document.getElementById('travelerActor');
  const ripple = document.getElementById('scenesLandingRipple');
  const heroSec = document.getElementById('heroSection');
  const scenesSec = document.getElementById('scenes');

  if (actor && heroSec && scenesSec) {
    const mm = gsap.matchMedia();
    mm.add('(min-width: 1100px)', () => {
      let landed = false;
      const triggerRipple = () => {
        if (!ripple) return;
        ripple.classList.remove('ripple-hit');
        void ripple.offsetWidth;
        ripple.classList.add('ripple-hit');
      };

      const st = ScrollTrigger.create({
        trigger: heroSec,
        start: 'bottom 92%',
        endTrigger: scenesSec,
        end: 'top 24%',
        scrub: true,
        onUpdate: (self) => {
          const p = self.progress;
          if (p <= 0.02 || p >= 0.98) {
            actor.style.opacity = '0';
            if (p >= 0.95 && !landed) {
              landed = true;
              triggerRipple();
            } else if (p < 0.25) {
              landed = false;
            }
            return;
          }

          const vw = window.innerWidth;
          const vh = window.innerHeight;
          const startX = vw * 0.7;
          const endX = vw * 0.44;
          const x = startX + (endX - startX) * p + Math.sin(p * Math.PI) * 54;
          const baseY = vh * 0.46 - p * (vh * 0.1);
          const arcLift = -Math.sin(p * Math.PI) * Math.min(130, vh * 0.16);
          const y = baseY + arcLift;

          const stretch = Math.sin(p * Math.PI) * 0.14;
          const sx = (1 - stretch * 0.65).toFixed(3);
          const sy = (1 + stretch).toFixed(3);
          const rot = (-18 + p * 34).toFixed(1);

          const fadeIn = Math.min(1, p / 0.16);
          const fadeOut = Math.min(1, (1 - p) / 0.18);
          const alpha = Math.min(fadeIn, fadeOut);

          actor.style.opacity = alpha.toFixed(3);
          actor.style.transform = `translate3d(${(x - 38).toFixed(1)}px, ${(y - 44).toFixed(1)}px, 0) rotate(${rot}deg) scale(${sx}, ${sy})`;

          if (p > 0.86 && !landed) {
            landed = true;
            triggerRipple();
          }
        },
        onLeaveBack: () => {
          actor.style.opacity = '0';
          landed = false;
        },
      });

      return () => {
        st.kill();
        actor.style.opacity = '0';
      };
    });
  }
}

function initOrbit() {
  const root = document.querySelector<HTMLElement>('[data-orbit]');
  if (!root) return;
  const tabs: OrbitTab[] = JSON.parse(root.dataset.orbitTabs || '[]');
  const btns = [...root.querySelectorAll<HTMLButtonElement>('[data-orbit-tab]')];
  const chips = [...root.querySelectorAll<HTMLElement>('[data-orbit-chip]')];
  const desc = document.getElementById('orbitDesc');
  const cmdText = document.getElementById('orbitCmdText');
  const copyBtn = document.getElementById('orbitCopyBtn');
  const moreLink = document.getElementById('orbitMoreLink') as HTMLAnchorElement | null;

  btns.forEach((btn, idx) => {
    btn.addEventListener('click', () => {
      const tab = tabs[idx];
      if (!tab) return;
      btns.forEach((b, i) => b.setAttribute('aria-selected', i === idx ? 'true' : 'false'));
      chips.forEach((ch, ci) => {
        ch.textContent = tab.chips[ci] || '';
        ch.classList.toggle('hi', ci < 4);
      });
      if (desc) desc.textContent = tab.desc;
      if (cmdText) cmdText.textContent = tab.cmd;
      if (copyBtn) copyBtn.setAttribute('data-copy', tab.cmd);
      if (moreLink) {
        moreLink.href = tab.moreHref;
        const sp = moreLink.querySelector('span');
        if (sp) sp.textContent = tab.moreLabel;
      }
    });
  });
}

function initClosingInstallAndMascot() {
  const box = document.querySelector<HTMLElement>('[data-install]');
  if (box) {
    const tabs: InstallTab[] = JSON.parse(box.dataset.installTabs || '[]');
    const btns = [...box.querySelectorAll<HTMLButtonElement>('[data-install-tab]')];
    const pre = document.getElementById('installCodePre');
    const copyBtn = document.getElementById('installCopyBtn');
    btns.forEach((btn, idx) => {
      btn.addEventListener('click', () => {
        const tab = tabs[idx];
        if (!tab) return;
        btns.forEach((b, i) => b.setAttribute('aria-selected', i === idx ? 'true' : 'false'));
        if (pre) pre.textContent = tab.code;
        if (copyBtn) copyBtn.setAttribute('data-copy', tab.code);
      });
    });
  }

  const sleepBtn = document.getElementById('sleepMascotBtn');
  if (sleepBtn) {
    let sleepBack = 0;
    const wake = () => {
      sleepBtn.classList.add('awake');
      window.clearTimeout(sleepBack);
      sleepBack = window.setTimeout(() => sleepBtn.classList.remove('awake'), 3200);
    };
    sleepBtn.addEventListener('click', wake);
    sleepBtn.addEventListener('mouseenter', wake);
  }
}

function initCopyButtons() {
  document.querySelectorAll<HTMLButtonElement>('[data-copy]').forEach((btn) => {
    const original = btn.textContent || '';
    let resetTimer = 0;
    btn.addEventListener('click', async () => {
      const txt = btn.getAttribute('data-copy') || '';
      try {
        await navigator.clipboard.writeText(txt);
      } catch {
        return;
      }
      window.clearTimeout(resetTimer);
      btn.classList.add('done');
      btn.textContent = btn.getAttribute('data-done') || 'Copied';
      resetTimer = window.setTimeout(() => {
        btn.classList.remove('done');
        btn.textContent = original;
      }, 1500);
    });
  });
}

function initMobileDrawer() {
  const burger = document.getElementById('aoBurger');
  const drawer = document.getElementById('aoDrawer');
  if (!burger || !drawer) return;
  burger.addEventListener('click', () => {
    const open = drawer.classList.toggle('open');
    burger.setAttribute('aria-expanded', open ? 'true' : 'false');
  });
  drawer.querySelectorAll('a').forEach((a) => {
    a.addEventListener('click', () => {
      drawer.classList.remove('open');
      burger.setAttribute('aria-expanded', 'false');
    });
  });
}

function initOffscreenIdlePause() {
  const targets = document.querySelectorAll<HTMLElement>('[data-observe-idle]');
  if (!targets.length) return;
  const io = new IntersectionObserver((entries) => {
    for (const en of entries) {
      en.target.classList.toggle('idle', !en.isIntersecting);
    }
  });
  targets.forEach((el) => io.observe(el));
}

function boot() {
  initThemeToggle();
  initAnchorSmoothScroll();
  initRippleBackground();
  initHeroPhysics();
  initScenesTheater();
  initMatrix();
  initStoryChoreography();
  initOrbit();
  initClosingInstallAndMascot();
  initCopyButtons();
  initMobileDrawer();
  initOffscreenIdlePause();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot, { once: true });
} else {
  boot();
}
