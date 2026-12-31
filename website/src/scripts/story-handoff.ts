// Choice-A Single-Entity Cross-Screen Handoff Director + True 3D Perspective Orbit
// Guarantee: ONLY ONE 小O exists visually at any scroll frame. Zero double-vision, zero text overlap.

import gsap from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { emitMeshRipple } from './gravity-mesh';

gsap.registerPlugin(ScrollTrigger);

interface Stardust {
  x: number;
  y: number;
  vx: number;
  vy: number;
  r: number;
  life: number;
  maxLife: number;
  color: string;
}

export function initSingleEntityHandoff() {
  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const layer = document.getElementById('aoSingleActorLayer');
  const actorEl = document.getElementById('aoSingleO');
  const fxCanvas = document.getElementById('aoHandoffFx') as HTMLCanvasElement | null;
  const heroSec = document.getElementById('heroSection');
  const scenesSec = document.getElementById('scenes');

  if (!layer || !actorEl || !fxCanvas || !heroSec || !scenesSec || reducedMotion) return;

  const ctx = fxCanvas.getContext('2d');
  if (!ctx) return;

  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  let VW = window.innerWidth;
  let VH = window.innerHeight;

  function resizeFx() {
    VW = window.innerWidth;
    VH = window.innerHeight;
    fxCanvas!.width = VW * dpr;
    fxCanvas!.height = VH * dpr;
    ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resizeFx();
  window.addEventListener('resize', resizeFx, { passive: true });

  const sparks: Stardust[] = [];
  let fxRaf = 0;
  let lastFxTs = performance.now();

  function emitTrail(x: number, y: number, vx: number, vy: number) {
    const colors = ['#FDE047', '#FF758F', '#6EE7B7', '#FFFFFF'];
    for (let i = 0; i < 2; i++) {
      sparks.push({
        x: x + (Math.random() - 0.5) * 20,
        y: y + (Math.random() - 0.5) * 20,
        vx: -vx * 0.08 + (Math.random() - 0.5) * 34,
        vy: -vy * 0.08 + (Math.random() - 0.5) * 34,
        r: 2 + Math.random() * 3.4,
        life: 0,
        maxLife: 0.42 + Math.random() * 0.25,
        color: colors[Math.floor(Math.random() * colors.length)],
      });
    }
    if (sparks.length > 90) sparks.splice(0, sparks.length - 90);
    if (!fxRaf) {
      lastFxTs = performance.now();
      fxRaf = requestAnimationFrame(stepFx);
    }
  }

  function stepFx(ts: number) {
    fxRaf = 0;
    const dt = Math.min(0.032, (ts - lastFxTs) / 1000);
    lastFxTs = ts;
    ctx!.clearRect(0, 0, VW, VH);

    for (let i = sparks.length - 1; i >= 0; i--) {
      const s = sparks[i];
      s.life += dt;
      if (s.life >= s.maxLife) {
        sparks.splice(i, 1);
        continue;
      }
      const u = s.life / s.maxLife;
      s.x += s.vx * dt;
      s.y += s.vy * dt;
      ctx!.save();
      ctx!.globalAlpha = (1 - u) * 0.85;
      ctx!.fillStyle = s.color;
      ctx!.shadowColor = s.color;
      ctx!.shadowBlur = 8;
      ctx!.beginPath();
      ctx!.arc(s.x, s.y, s.r * (1 - u * 0.5), 0, Math.PI * 2);
      ctx!.fill();
      ctx!.restore();
    }

    if (sparks.length > 0) {
      fxRaf = requestAnimationFrame(stepFx);
    }
  }

  let currentPhase: 'hero' | 'flying' | 'landed' = 'hero';
  let lastX = 0;
  let lastY = 0;

  function setPhase(phase: 'hero' | 'flying' | 'landed', x = 0, y = 0) {
    if (phase !== currentPhase || phase === 'flying') {
      const prev = currentPhase;
      currentPhase = phase;
      window.dispatchEvent(
        new CustomEvent('ao:handoff-state', {
          detail: { phase, prev, x, y },
        }),
      );
      if (phase === 'landed' && prev === 'flying') {
        emitMeshRipple({ nx: 0.5, ny: 0.95, color: 'coral', strength: 18, target: 'hero' });
      }
    }
  }

  const mm = gsap.matchMedia();
  mm.add('(min-width: 1024px)', () => {
    const st = ScrollTrigger.create({
      trigger: heroSec,
      start: 'top -36px',
      endTrigger: scenesSec,
      end: 'top 22%',
      scrub: true,
      onUpdate: (self) => {
        const p = self.progress;

        // Strict single-entity state transitions
        if (p <= 0.015) {
          actorEl.style.opacity = '0';
          setPhase('hero');
          return;
        }
        if (p >= 0.95) {
          actorEl.style.opacity = '0';
          setPhase('landed');
          return;
        }

        // Measure LIVE real viewport anchors (zero hardcoded guess!)
        const heroO = document.getElementById('hOAnchor') || document.getElementById('hNodeO');
        const scenesAnchor = document.getElementById('s2ActorAnchor');
        if (!heroO || !scenesAnchor) return;

        const hr = heroO.getBoundingClientRect();
        const sr = scenesAnchor.getBoundingClientRect();

        // P0: Exact real position of Hero's 小O right now (clamped gracefully on screen)
        const p0x = hr.left + hr.width * 0.5;
        const p0y = Math.max(96, hr.top + hr.height * 0.45);

        // P2: Exact landing spot inside Section 2's open theatrical stage
        const p2x = sr.left + sr.width * 0.5;
        const p2y = Math.min(VH - 120, Math.max(180, sr.top + sr.height * 0.5));

        // Cubic Bezier sweeps wide down the open right channel past Section 2's
        // centered title & tab pills, then hooks cleanly leftward BELOW the tab bar onto s2ActorAnchor!
        const rightLane = Math.min(VW - 88, Math.max(p0x + 120, VW * 0.8));
        const c1x = rightLane;
        const c1y = p0y + (p2y - p0y) * 0.35;
        const c2x = rightLane;
        const c2y = Math.max(p2y + 24, VH * 0.62);

        const t = p < 0.5 ? 2 * p * p : 1 - Math.pow(-2 * p + 2, 2) / 2;
        const inv = 1 - t;

        const x =
          inv * inv * inv * p0x +
          3 * inv * inv * t * c1x +
          3 * inv * t * t * c2x +
          t * t * t * p2x;
        const y =
          inv * inv * inv * p0y +
          3 * inv * inv * t * c1y +
          3 * inv * t * t * c2y +
          t * t * t * p2y;

        const dx =
          3 * inv * inv * (c1x - p0x) +
          6 * inv * t * (c2x - c1x) +
          3 * t * t * (p2x - c2x);
        const dy =
          3 * inv * inv * (c1y - p0y) +
          6 * inv * t * (c2y - c1y) +
          3 * t * t * (p2y - c2y);
        const speed = Math.hypot(dx, dy);
        const lean = Math.max(-22, Math.min(22, (dx / Math.max(120, speed)) * 22));
        const stretch = Math.sin(p * Math.PI) * 0.14;
        const sx = 1 - stretch * 0.58;
        const sy = 1 + stretch;

        // Scale matches Hero size (1.0) -> gracefully adjusts to Section 2 size (~0.88)
        const baseScale = 1.0 - t * 0.12;

        actorEl.style.opacity = '1';
        actorEl.style.transform = `translate3d(${(x - 46).toFixed(1)}px, ${(y - 52).toFixed(1)}px, 0) rotate(${lean.toFixed(1)}deg) scale(${(sx * baseScale).toFixed(3)}, ${(sy * baseScale).toFixed(3)})`;

        if (Math.hypot(x - lastX, y - lastY) > 6) {
          emitTrail(x, y, x - lastX, y - lastY);
          lastX = x;
          lastY = y;
        }

        setPhase('flying', x, y);
      },
      onLeaveBack: () => {
        actorEl.style.opacity = '0';
        setPhase('hero');
      },
      onLeave: () => {
        actorEl.style.opacity = '0';
        setPhase('landed');
      },
    });

    return () => {
      st.kill();
      actorEl.style.opacity = '0';
      setPhase('hero');
    };
  });
}

// ==================== TRUE 3D PERSPECTIVE ELLIPTICAL ORBIT ====================
interface OrbitTab {
  key: string;
  label: string;
  desc: string;
  cmd: string;
  moreLabel: string;
  moreHref: string;
  chips: string[];
}

export function init3DOrbit() {
  const root = document.querySelector<HTMLElement>('[data-orbit]');
  if (!root) return;

  const tabs: OrbitTab[] = JSON.parse(root.dataset.orbitTabs || '[]');
  const btns = [...root.querySelectorAll<HTMLButtonElement>('[data-orbit-tab]')];
  const stage = root.querySelector<HTMLElement>('.orbit-stage');
  const chips = [...root.querySelectorAll<HTMLButtonElement>('[data-orbit-chip]')];
  const desc = document.getElementById('orbitDesc');
  const cmdText = document.getElementById('orbitCmdText');
  const copyBtn = document.getElementById('orbitCopyBtn');
  const moreLink = document.getElementById('orbitMoreLink') as HTMLAnchorElement | null;

  if (!stage || !chips.length) return;

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const N = chips.length;
  const state = { angle: Math.PI * 0.5, hovered: false, visible: false };
  let rafId = 0;
  let lastTs = performance.now();

  function layout3D() {
    if (window.innerWidth <= 820) {
      chips.forEach((ch, idx) => {
        ch.style.transform = '';
        ch.style.opacity = '';
        ch.style.filter = '';
        ch.style.zIndex = '';
        ch.classList.toggle('is-front', idx === 0);
      });
      return;
    }

    const r = stage!.getBoundingClientRect();
    const rx = Math.min(360, Math.max(220, r.width * 0.41));
    const ry = Math.min(116, Math.max(82, r.height * 0.34));

    let bestIdx = 0;
    let bestSin = -2;

    for (let i = 0; i < N; i++) {
      const theta = state.angle + (i / N) * Math.PI * 2;
      const sinT = Math.sin(theta);
      if (sinT > bestSin) {
        bestSin = sinT;
        bestIdx = i;
      }
      const cosT = Math.cos(theta);
      // depth 0 = far back top, 1 = front spotlight bottom
      const depth = (sinT + 1) * 0.5;
      const x = cosT * rx;
      const y = sinT * ry;
      const scale = 0.68 + depth * 0.54;
      const opacity = 0.24 + Math.pow(depth, 1.35) * 0.76;
      const blur = depth < 0.32 ? (0.32 - depth) * 2.4 : 0;

      const ch = chips[i];
      ch.style.transform = `translate3d(calc(-50% + ${x.toFixed(1)}px), calc(-50% + ${y.toFixed(1)}px), 0) scale(${scale.toFixed(3)})`;
      ch.style.opacity = opacity.toFixed(3);
      ch.style.zIndex = String(Math.round(depth * 40) + 5);
      ch.style.filter = blur > 0.15 ? `blur(${blur.toFixed(2)}px)` : 'none';
    }

    chips.forEach((ch, idx) => {
      ch.classList.toggle('is-front', idx === bestIdx);
    });
  }

  function tick(ts: number) {
    rafId = 0;
    if (!state.visible || document.hidden) return;
    const dt = Math.min(0.032, (ts - lastTs) / 1000);
    lastTs = ts;
    if (!state.hovered && !reduced && window.innerWidth > 820) {
      state.angle += dt * 0.22;
    }
    layout3D();
    if (!reduced) {
      rafId = requestAnimationFrame(tick);
    }
  }

  function start() {
    if (rafId || !state.visible || document.hidden) return;
    lastTs = performance.now();
    layout3D();
    if (!reduced) rafId = requestAnimationFrame(tick);
  }

  function stop() {
    if (!rafId) return;
    cancelAnimationFrame(rafId);
    rafId = 0;
  }

  const io = new IntersectionObserver(
    (entries) => {
      state.visible = entries.some((en) => en.isIntersecting);
      if (state.visible) start();
      else stop();
    },
    { threshold: 0.05 },
  );
  io.observe(stage);

  stage.addEventListener('mouseenter', () => {
    state.hovered = true;
  });
  stage.addEventListener('mouseleave', () => {
    state.hovered = false;
  });
  window.addEventListener('resize', layout3D, { passive: true });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop();
    else start();
  });

  // Clicking any chip rotates it smoothly to the front bottom spotlight (theta = PI/2)
  chips.forEach((ch, idx) => {
    ch.addEventListener('click', () => {
      const targetAngle = Math.PI * 0.5 - (idx / N) * Math.PI * 2;
      // Find shortest angular delta
      let delta = ((targetAngle - state.angle + Math.PI) % (Math.PI * 2)) - Math.PI;
      if (delta < -Math.PI) delta += Math.PI * 2;
      if (reduced) {
        state.angle += delta;
        layout3D();
      } else {
        gsap.to(state, {
          angle: state.angle + delta,
          duration: 0.85,
          ease: 'power3.out',
          onUpdate: layout3D,
        });
      }
    });
  });

  // Mode tab switches spin the orbit cleanly into the new ecosystem set
  btns.forEach((btn, idx) => {
    btn.addEventListener('click', () => {
      const tab = tabs[idx];
      if (!tab) return;
      btns.forEach((b, i) => b.setAttribute('aria-selected', i === idx ? 'true' : 'false'));
      chips.forEach((ch, ci) => {
        ch.textContent = tab.chips[ci] || '';
      });
      if (desc) desc.textContent = tab.desc;
      if (cmdText) cmdText.textContent = tab.cmd;
      if (copyBtn) copyBtn.setAttribute('data-copy', tab.cmd);
      if (moreLink) {
        moreLink.href = tab.moreHref;
        const sp = moreLink.querySelector('span');
        if (sp) sp.textContent = tab.moreLabel;
      }
      if (!reduced) {
        gsap.to(state, {
          angle: state.angle + Math.PI * 0.65,
          duration: 0.9,
          ease: 'power3.out',
          onUpdate: layout3D,
        });
      } else {
        layout3D();
      }
    });
  });

  layout3D();
}
