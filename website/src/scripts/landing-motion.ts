import gsap from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { initGravityMesh, emitMeshRipple } from './gravity-mesh';
import { initHeroPhysics } from './hero-physics';
import { initScenesDirector } from './scenes-director';
import { initSingleEntityHandoff, init3DOrbit } from './story-handoff';

gsap.registerPlugin(ScrollTrigger);

interface MatrixNode {
  code: string;
  shortLabel?: string;
  title: string;
  desc: string;
  cmd: string;
  receipt: string;
  guards: string[];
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

function initHeroAtmoAndCopyEntrance() {
  const heroEl = document.getElementById('heroSection');
  window.addEventListener('ao:hero-atmo', ((e: CustomEvent<{ atmo: string }>) => {
    const atmo = e.detail?.atmo || 'warm';
    if (heroEl) heroEl.dataset.atmo = atmo;
  }) as EventListener);

  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  const copyCol = document.querySelector<HTMLElement>('.ao-hero-copy');
  if (copyCol) {
    gsap.from(copyCol.children, {
      y: 22,
      opacity: 0,
      duration: 0.65,
      stagger: 0.08,
      ease: 'power3.out',
      clearProps: 'transform,opacity',
    });
  }
}

// ==================== BAND 01: LIVING 2x2 SLIDER & UNLOCK THEATER ====================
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
  const grayProgressRing = document.getElementById('grayProgressRing');
  const grayLockBadge = document.getElementById('grayLockBadge');
  const beamA = document.getElementById('archBeamA') as SVGPathElement | null;
  const beamO = document.getElementById('archBeamO') as SVGPathElement | null;
  const orbA = document.getElementById('archOrbA');
  const orbO = document.getElementById('archOrbO');
  const waveRing = document.getElementById('archWaveRing');
  const cornerA = document.getElementById('archCornerABody');
  const cornerO = document.getElementById('archCornerOBody');
  const oSprout = document.getElementById('archOSprout');

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  let currentKey = 'l1';
  let wasTrusted = false;

  const coords: Record<string, [number, number]> = {
    l3: [196, 112],
    l0: [196, 292],
    l1: [406, 274],
    l2: [494, 312],
    gray: [456, 112],
  };

  // Continuous glowing energy orb loop riding along active trajectory beams
  let orbRaf = 0;
  let orbPhase = 0;
  let matrixVisible = false;

  function stepOrbs() {
    orbRaf = 0;
    if (!matrixVisible || document.hidden || reduced) return;
    orbPhase = (orbPhase + 0.014) % 1;

    if (beamA && orbA && parseFloat(beamA.getAttribute('opacity') || '0') > 0.1) {
      const len = beamA.getTotalLength();
      const pt = beamA.getPointAtLength(len * orbPhase);
      orbA.setAttribute('cx', pt.x.toFixed(1));
      orbA.setAttribute('cy', pt.y.toFixed(1));
      orbA.setAttribute('opacity', '0.95');
    } else if (orbA) {
      orbA.setAttribute('opacity', '0');
    }

    if (beamO && orbO && parseFloat(beamO.getAttribute('opacity') || '0') > 0.1) {
      const len = beamO.getTotalLength();
      const pt = beamO.getPointAtLength(len * orbPhase);
      orbO.setAttribute('cx', pt.x.toFixed(1));
      orbO.setAttribute('cy', pt.y.toFixed(1));
      orbO.setAttribute('opacity', '0.95');
    } else if (orbO) {
      orbO.setAttribute('opacity', '0');
    }

    orbRaf = requestAnimationFrame(stepOrbs);
  }

  const io = new IntersectionObserver(
    (entries) => {
      matrixVisible = entries.some((en) => en.isIntersecting);
      if (matrixVisible && !orbRaf && !reduced) orbRaf = requestAnimationFrame(stepOrbs);
      else if (!matrixVisible && orbRaf) {
        cancelAnimationFrame(orbRaf);
        orbRaf = 0;
      }
    },
    { threshold: 0.1 },
  );
  io.observe(root);

  function pulseWaveAt(cx: number, cy: number, color: string) {
    if (!waveRing || reduced) return;
    gsap.killTweensOf(waveRing);
    gsap.set(waveRing, { attr: { cx, cy, r: 14, stroke: color }, opacity: 0.92 });
    gsap.to(waveRing, { attr: { r: 62 }, opacity: 0, duration: 0.65, ease: 'power2.out' });
  }

  function updateBeams(key: string, score: number) {
    const pt = coords[key] || coords.l1;
    const trusted = score >= 80;

    // Brain sanctuary (74, 96) -> clean high arc avoiding all labels
    const dA =
      key === 'gray'
        ? `M74 96 Q268 48 ${pt[0]} ${pt[1]}`
        : `M74 96 Q${Math.round((74 + pt[0]) * 0.5)} ${Math.round((96 + pt[1]) * 0.5 - 24)} ${pt[0]} ${pt[1]}`;

    // Worker launchpad (572, 254) -> outer-right arc when heading to Q1 (NEVER crosses text labels!)
    const dO =
      key === 'gray'
        ? `M572 254 Q594 148 ${pt[0]} ${pt[1]}`
        : key === 'l1'
          ? `M572 254 Q490 242 ${pt[0]} ${pt[1]}`
          : `M572 254 Q544 304 ${pt[0]} ${pt[1]}`;

    beamA?.setAttribute('d', dA);
    beamO?.setAttribute('d', dO);

    const showA = key === 'l3' || key === 'l0' || (key === 'gray' && !trusted);
    const showO = key === 'l1' || key === 'l2' || key === 'gray';

    const colA = key === 'gray' ? 'var(--amber)' : 'var(--mint)';
    const colO = key === 'gray' ? (trusted ? 'var(--mint)' : 'var(--amber)') : 'var(--coral)';
    beamA?.setAttribute('stroke', colA);
    beamO?.setAttribute('stroke', colO);
    orbA?.setAttribute('fill', key === 'gray' ? 'var(--amber)' : 'var(--mint)');
    orbO?.setAttribute('fill', key === 'gray' ? (trusted ? 'var(--mint)' : 'var(--amber)') : 'var(--coral)');
    beamA?.setAttribute('opacity', showA ? '0.88' : '0');
    beamO?.setAttribute('opacity', showO ? '0.88' : '0');
  }

  function renderNode(key: string, fromUser = false) {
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
    updateBeams(key, score);

    if (fromUser && !reduced) {
      const pt = coords[key] || coords.l1;
      const col = key === 'l3' ? '#A78BFA' : key === 'l2' ? 'var(--coral)' : key === 'gray' ? (trusted ? 'var(--mint)' : 'var(--amber)') : 'var(--mint)';
      pulseWaveAt(pt[0], pt[1], col);
      // Living corner guardian reaction!
      if ((key === 'l3' || key === 'l0') && cornerA) {
        gsap.fromTo(cornerA, { y: 0, scale: 1 }, { y: -7, scale: 1.12, duration: 0.18, yoyo: true, repeat: 1, ease: 'power2.out', transformOrigin: '50% 80%' });
      } else if (cornerO) {
        gsap.fromTo(cornerO, { y: 0, scale: 1 }, { y: -9, scale: 1.14, duration: 0.18, yoyo: true, repeat: 1, ease: 'power2.out', transformOrigin: '50% 80%' });
      }
    }
  }

  root.querySelectorAll<SVGGElement>('.coord-node').forEach((g) => {
    const key = g.getAttribute('data-node') || 'l1';
    g.addEventListener('click', () => renderNode(key, true));
    g.addEventListener('keydown', (e) => {
      if (e.key === 'Enter' || e.key === ' ') {
        e.preventDefault();
        renderNode(key, true);
      }
    });
  });

  function updateBeta(fromInput = false) {
    if (!slider) return;
    const score = Number(slider.value);
    const trusted = score >= 80;
    const pct = Math.max(0, Math.min(1, (score - 45) / (92 - 45)));

    if (betaScore) betaScore.textContent = `${score} / 100`;
    if (betaBadge) {
      betaBadge.textContent = trusted ? meta.trustedLabel : meta.splitLabel;
      betaBadge.classList.toggle('trusted', trusted);
    }

    // Continuous smooth live feedback on EVERY slider tick!
    const color = trusted ? 'var(--mint)' : 'var(--amber)';
    if (grayProgressRing) {
      const circ = 220;
      const offset = circ * (1 - score / 100);
      grayProgressRing.setAttribute('stroke-dashoffset', offset.toFixed(1));
      grayProgressRing.setAttribute('stroke', color);
    }
    if (grayHalo) {
      grayHalo.setAttribute('fill', color);
      grayHalo.setAttribute('r', (22 + pct * 10).toFixed(1));
    }
    grayCore?.setAttribute('fill', color);
    if (grayQuad) {
      grayQuad.setAttribute('fill', trusted ? 'url(#arch-trustedHatch)' : 'url(#arch-grayHatch)');
      grayQuad.setAttribute('stroke', trusted ? 'rgba(var(--mint-rgb),0.58)' : 'rgba(var(--amber-rgb),0.45)');
    }
    if (grayLabel) grayLabel.textContent = `${trusted ? 'G-trusted' : 'G-split'} (${score})`;

    // Subtle anticipation lean on 小O as slider climbs toward 80!
    if (cornerO && !reduced && fromInput) {
      const lean = -pct * 12;
      gsap.to(cornerO, { rotation: lean, y: -pct * 5, duration: 0.14, overwrite: 'auto', transformOrigin: '50% 80%' });
      if (oSprout) {
        gsap.to(oSprout, { rotation: (pct - 0.5) * 24, duration: 0.14, overwrite: 'auto', transformOrigin: '40% 95%' });
      }
    }

    // Dramatic Threshold Crossing Event at Beta = 80 (Unlock Burst vs Lock Snapback!)
    if (fromInput && trusted !== wasTrusted && !reduced) {
      if (trusted) {
        pulseWaveAt(456, 112, '#4AD8A8');
        if (grayLockBadge) {
          gsap.to(grayLockBadge, { scale: 0.2, opacity: 0, duration: 0.28, ease: 'back.in(2)', transformOrigin: '50% 50%' });
        }
        if (cornerO) {
          gsap.fromTo(
            cornerO,
            { scaleX: 1.18, scaleY: 0.84, y: 0 },
            { scaleX: 1, scaleY: 1, y: -14, duration: 0.26, yoyo: true, repeat: 1, ease: 'power2.out', transformOrigin: '50% 90%' },
          );
        }
      } else {
        pulseWaveAt(456, 112, 'var(--amber)');
        if (grayLockBadge) {
          gsap.to(grayLockBadge, { scale: 1, opacity: 1, duration: 0.36, ease: 'back.out(2)', transformOrigin: '50% 50%' });
        }
      }
    } else if (!fromInput && grayLockBadge) {
      grayLockBadge.style.opacity = trusted ? '0' : '1';
    }
    wasTrusted = trusted;

    if (currentKey === 'gray') renderNode('gray', false);
  }

  slider?.addEventListener('input', () => {
    renderNode('gray', false);
    updateBeta(true);
  });
  updateBeta(false);
}

// ==================== BAND 02: LIVING ATTACK-VS-INTERCEPTION THEATER ====================
function initGuardBandTheater() {
  const band = document.getElementById('guardBand');
  if (!band) return;
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;

  const goodOrb = document.getElementById('arch2GoodOrb');
  const badOrb = document.getElementById('arch2BadOrb');
  const barrier = document.getElementById('arch2Barrier');
  const barrierWave = document.getElementById('arch2BarrierWave');
  const kvStack = document.getElementById('arch2KvStack');
  const heroA = document.getElementById('arch2HeroA');
  const workerO = document.getElementById('arch2WorkerO');
  const shards = [0, 1, 2].map((i) => document.getElementById(`arch2Shard${i}`));
  const threats = [0, 1, 2].map((i) => document.getElementById(`arch2Threat${i}`));
  const sealPills = [...document.querySelectorAll<HTMLElement>('#arch2SealPills .ed-seal-pill')];

  if (!goodOrb || !badOrb || !barrier) return;

  // 1) Continuous Upper Track: Verified clean mint orbs calmly feeding 小A's KV stack
  const goodTl = gsap.timeline({ repeat: -1, repeatDelay: 0.9, paused: true });
  goodTl
    .set(goodOrb, { attr: { cx: 380, cy: 124 }, opacity: 0 })
    .to(goodOrb, { opacity: 1, duration: 0.16 })
    .to(goodOrb, { attr: { cx: 288 }, duration: 1.05, ease: 'power1.inOut' })
    .to(goodOrb, { opacity: 0, duration: 0.16 })
    .to(kvStack, { scale: 1.08, duration: 0.18, yoyo: true, repeat: 1, ease: 'power1.inOut', transformOrigin: '50% 50%' }, '-=0.1')
    .to(heroA, { y: -3, duration: 0.22, yoyo: true, repeat: 1, ease: 'power1.inOut' }, '-=0.25');

  // 2) Continuous Lower Track: 3 threats sequentially launch & shatter on Ruby X Barrier!
  const badTl = gsap.timeline({ repeat: -1, repeatDelay: 0.4, paused: true });
  [0, 1, 2].forEach((idx) => {
    const start = idx * 2.15;
    const tEl = threats[idx];
    const tBg = tEl?.querySelector('.threat-bg');
    // Map threat idx -> matching seal pill (0: flagship leak -> pill 2, 1: repo write -> pill 0, 2: retry loop -> pill 1)
    const pillIdx = idx === 0 ? 2 : idx === 1 ? 0 : 1;

    badTl.call(
      () => {
        threats.forEach((el, i) => {
          const r = el?.querySelector('.threat-bg');
          if (r) r.setAttribute('fill', i === idx ? 'rgba(255,71,105,0.28)' : 'rgba(255,71,105,0.1)');
          if (r) r.setAttribute('stroke', i === idx ? 'rgba(255,71,105,0.85)' : 'rgba(255,71,105,0.3)');
        });
      },
      [],
      start,
    );

    badTl.to(workerO, { x: -5, rotation: -6, duration: 0.16, yoyo: true, repeat: 1, transformOrigin: '50% 50%' }, start + 0.08);
    badTl.set(badOrb, { attr: { cx: 382, cy: 218 }, opacity: 0 }, start + 0.12);
    badTl.to(badOrb, { opacity: 1, duration: 0.1 }, start + 0.14);
    badTl.to(badOrb, { attr: { cx: 350 }, duration: 0.42, ease: 'power2.in' }, start + 0.22);

    // IMPACT ON RUBY X BARRIER!
    badTl.to(badOrb, { opacity: 0, duration: 0.06 }, start + 0.64);
    badTl.fromTo(
      barrier,
      { scale: 1 },
      { scale: 1.24, duration: 0.12, yoyo: true, repeat: 1, ease: 'power2.out', transformOrigin: '50% 50%' },
      start + 0.64,
    );
    badTl.fromTo(
      barrierWave,
      { attr: { r: 15 }, opacity: 0.95 },
      { attr: { r: 46 }, opacity: 0, duration: 0.48, ease: 'power2.out' },
      start + 0.64,
    );
    // 3 recoil sparks scatter rightward off the shield
    const dirs = [
      [356, 198],
      [362, 236],
      [352, 212],
    ];
    shards.forEach((sh, si) => {
      if (!sh) return;
      badTl.fromTo(
        sh,
        { attr: { cx: 342, cy: 218 }, opacity: 1 },
        { attr: { cx: dirs[si][0], cy: dirs[si][1] }, opacity: 0, duration: 0.36, ease: 'power2.out' },
        start + 0.64,
      );
    });

    // Illuminate corresponding mechanical seal pill on left!
    badTl.call(
      () => {
        sealPills.forEach((p, pi) => p.classList.toggle('is-lit', pi === pillIdx));
      },
      [],
      start + 0.72,
    );

    if (tBg) {
      badTl.to({}, { duration: 0.2 }, start + 1.9);
    }
  });

  const io = new IntersectionObserver(
    (entries) => {
      const on = entries.some((en) => en.isIntersecting);
      if (on) {
        goodTl.play();
        badTl.play();
      } else {
        goodTl.pause();
        badTl.pause();
      }
    },
    { threshold: 0.15 },
  );
  io.observe(band);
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
        if (pre) {
          pre.textContent = '';
          const sigil = document.createElement('span');
          sigil.className = 'sigil';
          sigil.textContent = tab.key === 'ai' ? 'AI' : '$';
          pre.appendChild(sigil);
          pre.appendChild(document.createTextNode(tab.code));
        }
        if (copyBtn) copyBtn.setAttribute('data-copy', tab.code);
      });
    });
  }

  const sleepBtn = document.getElementById('sleepMascotBtn');
  if (sleepBtn) {
    let sleepBack = 0;
    const wake = () => {
      sleepBtn.classList.add('awake');
      emitMeshRipple({ nx: 0.5, ny: 0.36, color: 'mint', strength: 18, target: 'closing' });
      window.clearTimeout(sleepBack);
      sleepBack = window.setTimeout(() => sleepBtn.classList.remove('awake'), 3200);
    };
    sleepBtn.addEventListener('click', wake);
    sleepBtn.addEventListener('mouseenter', wake);
  }
}

function initCopyButtons() {
  document.querySelectorAll<HTMLButtonElement>('[data-copy]').forEach((btn) => {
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
      resetTimer = window.setTimeout(() => {
        btn.classList.remove('done');
      }, 1400);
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

function initEditorialReveals() {
  if (window.matchMedia('(prefers-reduced-motion: reduce)').matches) return;
  document.querySelectorAll<HTMLElement>('.ed-band').forEach((band) => {
    gsap.from(band.children, {
      y: 28,
      opacity: 0,
      duration: 0.72,
      stagger: 0.12,
      ease: 'power3.out',
      clearProps: 'transform,opacity',
      scrollTrigger: {
        trigger: band,
        start: 'top 82%',
        once: true,
      },
    });
  });
}

function boot() {
  initThemeToggle();
  initAnchorSmoothScroll();
  initHeroAtmoAndCopyEntrance();
  initGravityMesh('aoHeroMesh', 'hero');
  initGravityMesh('aoClosingMesh', 'closing');
  initHeroPhysics();
  initScenesDirector();
  initSingleEntityHandoff();
  initMatrix();
  initGuardBandTheater();
  init3DOrbit();
  initClosingInstallAndMascot();
  initCopyButtons();
  initMobileDrawer();
  initEditorialReveals();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', boot, { once: true });
} else {
  boot();
}
