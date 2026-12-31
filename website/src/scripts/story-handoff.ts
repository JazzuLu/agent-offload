// Scheme A1: One-Shot Physical Parabolic Leap Handoff (Zero Mid-Air Freeze, 1:1 Scale)
// + True 3D Perspective Elliptical Orbit Engine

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
  const scenesSec = document.getElementById('scenes');

  if (!layer || !actorEl || !fxCanvas || !scenesSec || reducedMotion) return;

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

  function emitTrail(x: number, y: number, vx: number, vy: number, count = 2) {
    const colors = ['#FDE047', '#FF758F', '#6EE7B7', '#FFFFFF'];
    for (let i = 0; i < count; i++) {
      sparks.push({
        x: x + (Math.random() - 0.5) * 18,
        y: y + (Math.random() - 0.5) * 18,
        vx: -vx * 0.06 + (Math.random() - 0.5) * 38,
        vy: -vy * 0.06 + (Math.random() - 0.5) * 38,
        r: 2.2 + Math.random() * 3.4,
        life: 0,
        maxLife: 0.42 + Math.random() * 0.24,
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
      ctx!.globalAlpha = (1 - u) * 0.86;
      ctx!.fillStyle = s.color;
      ctx!.shadowColor = s.color;
      ctx!.shadowBlur = 8;
      ctx!.beginPath();
      ctx!.arc(s.x, s.y, s.r * (1 - u * 0.5), 0, Math.PI * 2);
      ctx!.fill();
      ctx!.restore();
    }

    if (sparks.length > 0) fxRaf = requestAnimationFrame(stepFx);
  }

  let location: 'hero' | 'scenes' = 'hero';
  let activeTween: gsap.core.Tween | null = null;

  function broadcast(phase: 'hero' | 'windup' | 'flying' | 'landed', prev: string) {
    window.dispatchEvent(new CustomEvent('ao:handoff-state', { detail: { phase, prev } }));
  }

  // Measure EXACT real rendered sphere diameter of Hero 小O so handoff is 1:1 with ZERO shrink!
  function getExactScale(): number {
    const heroBall = document.getElementById('hOBall');
    if (heroBall) {
      const br = heroBall.getBoundingClientRect();
      if (br.width > 30) {
        // #aoSingleO SVG is 112x118 with ball diameter 72px -> ratio 72/112 = 0.642857
        // At CSS size 136x143, ball diameter is ~87.4px; scale to match real br.width 1:1!
        return Math.max(0.75, Math.min(1.45, br.width / 87.4));
      }
    }
    return 1.05;
  }

  function launchLeap(to: 'scenes' | 'hero') {
    if (location === to) return;
    const prevLoc = location;
    location = to;
    activeTween?.kill();

    const heroBall = document.getElementById('hOBall') || document.getElementById('hOAnchor');
    const scenesAnchor = document.getElementById('s2ActorAnchor');
    if (!heroBall || !scenesAnchor) {
      actorEl!.style.opacity = '0';
      broadcast(to === 'scenes' ? 'landed' : 'hero', prevLoc);
      return;
    }

    const baseScale = getExactScale();
    const hr = heroBall.getBoundingClientRect();
    const sr = scenesAnchor.getBoundingClientRect();

    const heroPt = {
      x: hr.left + hr.width * 0.5,
      y: Math.max(88, Math.min(VH - 80, hr.top + hr.height * 0.5)),
    };
    const scenesPt = {
      x: sr.left + sr.width * 0.5,
      y: Math.max(170, Math.min(VH - 120, sr.top + sr.height * 0.5)),
    };

    const start = to === 'scenes' ? heroPt : scenesPt;
    const end = to === 'scenes' ? scenesPt : heroPt;

    // Sweeping right-side open-space channel — NEVER touches centered title or tabs!
    const rightLane = Math.min(VW - 96, Math.max(start.x, end.x) + 170);
    const c1 = { x: rightLane, y: start.y - 70 };
    const c2 = { x: rightLane, y: end.y - 30 };

    // Brief 0.1s anticipation before takeoff when jumping down from Hero
    const kickoff = () => {
      broadcast('flying', prevLoc);
      let lastX = start.x;
      let lastY = start.y;
      const proxy = { t: 0 };

      activeTween = gsap.to(proxy, {
        t: 1,
        duration: to === 'scenes' ? 0.54 : 0.48,
        ease: 'power2.inOut',
        onUpdate: () => {
          // Dynamically re-read live destination so even fast user scrolling lands on the exact target!
          const curTargetEl = to === 'scenes' ? scenesAnchor : heroBall;
          const tr = curTargetEl.getBoundingClientRect();
          const liveEndX = tr.left + tr.width * 0.5;
          const liveEndY = Math.max(96, Math.min(VH - 100, tr.top + tr.height * 0.5));

          const t = proxy.t;
          const inv = 1 - t;
          const x =
            inv * inv * inv * start.x +
            3 * inv * inv * t * c1.x +
            3 * inv * t * t * c2.x +
            t * t * t * liveEndX;
          const y =
            inv * inv * inv * start.y +
            3 * inv * inv * t * c1.y +
            3 * inv * t * t * c2.y +
            t * t * t * liveEndY;

          // Velocity-driven subtle stretch ONLY (±6% max, returns to 1:1 pure circle at endpoints!)
          const vx = x - lastX;
          const vy = y - lastY;
          const spd = Math.hypot(vx, vy);
          const velStretch = Math.min(0.065, spd * 0.0022);
          const sx = 1 - velStretch * 0.55;
          const sy = 1 + velStretch;
          const tilt = Math.max(-14, Math.min(14, vx * 0.35));

          // Match exact size smoothly (Hero 1:1 -> Scenes 1:1)
          const targetScale = to === 'scenes' ? baseScale * (1 - t * 0.08) : baseScale * (0.92 + t * 0.08);

          actorEl!.style.opacity = '1';
          actorEl!.style.transform = `translate3d(${(x - 68).toFixed(1)}px, ${(y - 74).toFixed(1)}px, 0) rotate(${tilt.toFixed(1)}deg) scale(${(sx * targetScale).toFixed(3)}, ${(sy * targetScale).toFixed(3)})`;

          if (spd > 4) {
            emitTrail(x, y, vx, vy, 2);
            lastX = x;
            lastY = y;
          }
        },
        onComplete: () => {
          actorEl!.style.opacity = '0';
          if (to === 'scenes') {
            broadcast('landed', 'flying');
          } else {
            broadcast('hero', 'flying');
            emitMeshRipple({ nx: 0.7, ny: 0.5, color: 'coral', strength: 15, target: 'hero' });
          }
        },
      });
    };

    if (to === 'scenes') {
      broadcast('windup', 'hero');
      window.setTimeout(() => {
        if (location === 'scenes') kickoff();
      }, 95);
    } else {
      kickoff();
    }
  }

  const mm = gsap.matchMedia();
  mm.add('(min-width: 1024px)', () => {
    const st = ScrollTrigger.create({
      trigger: scenesSec,
      start: 'top 72%',
      onEnter: () => launchLeap('scenes'),
      onLeaveBack: () => launchLeap('hero'),
    });

    return () => {
      st.kill();
      activeTween?.kill();
      actorEl!.style.opacity = '0';
      location = 'hero';
      broadcast('hero', 'scenes');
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
    if (!reduced) rafId = requestAnimationFrame(tick);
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

  stage.addEventListener('mouseenter', () => { state.hovered = true; });
  stage.addEventListener('mouseleave', () => { state.hovered = false; });
  window.addEventListener('resize', layout3D, { passive: true });
  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop();
    else start();
  });

  chips.forEach((ch, idx) => {
    ch.addEventListener('click', () => {
      const targetAngle = Math.PI * 0.5 - (idx / N) * Math.PI * 2;
      let delta = ((targetAngle - state.angle + Math.PI) % (Math.PI * 2)) - Math.PI;
      if (delta < -Math.PI) delta += Math.PI * 2;
      if (reduced) {
        state.angle += delta;
        layout3D();
      } else {
        gsap.to(state, { angle: state.angle + delta, duration: 0.85, ease: 'power3.out', onUpdate: layout3D });
      }
    });
  });

  btns.forEach((btn, idx) => {
    btn.addEventListener('click', () => {
      const tab = tabs[idx];
      if (!tab) return;
      btns.forEach((b, i) => b.setAttribute('aria-selected', i === idx ? 'true' : 'false'));
      chips.forEach((ch, ci) => { ch.textContent = tab.chips[ci] || ''; });
      if (desc) desc.textContent = tab.desc;
      if (cmdText) cmdText.textContent = tab.cmd;
      if (copyBtn) copyBtn.setAttribute('data-copy', tab.cmd);
      if (moreLink) {
        moreLink.href = tab.moreHref;
        const sp = moreLink.querySelector('span');
        if (sp) sp.textContent = tab.moreLabel;
      }
      if (!reduced) {
        gsap.to(state, { angle: state.angle + Math.PI * 0.65, duration: 0.9, ease: 'power3.out', onUpdate: layout3D });
      } else {
        layout3D();
      }
    });
  });

  layout3D();
}
