// Choreographed GSAP Timeline + Canvas FX Director for the 4-Act Open-Space Theater
// Every act plays a genuine multi-beat story with physics bursts, zero marching-ants PPT slop.

import gsap from 'gsap';

interface FxParticle {
  kind: 'spark' | 'ring' | 'puff';
  x: number;
  y: number;
  vx?: number;
  vy?: number;
  r?: number;
  maxR?: number;
  size?: number;
  life: number;
  maxLife: number;
  color: string;
}

export function initScenesDirector() {
  const root = document.querySelector<HTMLElement>('[data-scenes]');
  if (!root) return;

  const tabs = [...root.querySelectorAll<HTMLButtonElement>('[data-scene-tab]')];
  const panels = [...root.querySelectorAll<HTMLElement>('[data-scene-panel]')];
  const stageWrap = document.getElementById('scenesOpenStage');
  const fxCanvas = document.getElementById('scenesFxCanvas') as HTMLCanvasElement | null;

  if (!tabs.length || !stageWrap) return;

  const reduced = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const ctx = fxCanvas?.getContext('2d') || null;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);

  let CW = 1060;
  let CH = 410;
  const particles: FxParticle[] = [];
  let fxRaf = 0;
  let lastTs = performance.now();

  function resizeFx() {
    if (!fxCanvas || !stageWrap || !ctx) return;
    const r = stageWrap.getBoundingClientRect();
    CW = Math.max(1, r.width);
    CH = Math.max(1, r.height);
    fxCanvas.width = CW * dpr;
    fxCanvas.height = CH * dpr;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resizeFx();
  window.addEventListener('resize', resizeFx, { passive: true });

  // Convert virtual 1060x410 SVG coordinates to canvas pixels
  function toPx(sx: number, sy: number) {
    const scale = Math.min(CW / 1060, CH / 410);
    const ox = (CW - 1060 * scale) * 0.5;
    const oy = (CH - 410 * scale) * 0.5;
    return { x: ox + sx * scale, y: oy + sy * scale, scale };
  }

  function kickFxLoop() {
    if (fxRaf || !ctx || reduced) return;
    lastTs = performance.now();
    fxRaf = requestAnimationFrame(stepFx);
  }

  function burstSparks(sx: number, sy: number, count: number, colors: string[], speed = 175) {
    if (reduced || !ctx) return;
    const p = toPx(sx, sy);
    for (let i = 0; i < count; i++) {
      const a = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.45;
      const spd = speed * (0.45 + Math.random() * 0.85) * p.scale;
      particles.push({
        kind: 'spark',
        x: p.x,
        y: p.y,
        vx: Math.cos(a) * spd,
        vy: Math.sin(a) * spd - 24 * p.scale,
        size: (3 + Math.random() * 4.5) * p.scale,
        life: 0,
        maxLife: 0.48 + Math.random() * 0.35,
        color: colors[i % colors.length],
      });
    }
    kickFxLoop();
  }

  function burstRing(sx: number, sy: number, color: string, maxR = 88) {
    if (reduced || !ctx) return;
    const p = toPx(sx, sy);
    particles.push({
      kind: 'ring',
      x: p.x,
      y: p.y,
      r: 10 * p.scale,
      maxR: maxR * p.scale,
      life: 0,
      maxLife: 0.55,
      color,
    });
    kickFxLoop();
  }

  function burstPuff(sx: number, sy: number, color = 'rgba(255,255,255,0.34)') {
    if (reduced || !ctx) return;
    const p = toPx(sx, sy);
    for (let i = 0; i < 6; i++) {
      particles.push({
        kind: 'puff',
        x: p.x + (Math.random() - 0.5) * 18 * p.scale,
        y: p.y,
        vx: (-45 - Math.random() * 65) * p.scale,
        vy: (-12 - Math.random() * 28) * p.scale,
        size: (5 + Math.random() * 5) * p.scale,
        life: 0,
        maxLife: 0.45 + Math.random() * 0.2,
        color,
      });
    }
    kickFxLoop();
  }

  function stepFx(ts: number) {
    fxRaf = 0;
    if (!ctx) return;
    const dt = Math.min(0.032, (ts - lastTs) / 1000);
    lastTs = ts;
    ctx.clearRect(0, 0, CW, CH);

    for (let i = particles.length - 1; i >= 0; i--) {
      const p = particles[i];
      p.life += dt;
      if (p.life >= p.maxLife) {
        particles.splice(i, 1);
        continue;
      }
      const u = p.life / p.maxLife;
      if (p.kind === 'ring') {
        const r = (p.r || 10) + ((p.maxR || 80) - (p.r || 10)) * (1 - Math.pow(1 - u, 3));
        ctx.save();
        ctx.strokeStyle = p.color;
        ctx.globalAlpha = (1 - u) * 0.8;
        ctx.lineWidth = 2.6 * (1 - u) + 0.5;
        ctx.beginPath();
        ctx.arc(p.x, p.y, r, 0, Math.PI * 2);
        ctx.stroke();
        ctx.restore();
      } else if (p.kind === 'puff') {
        p.x += (p.vx || 0) * dt;
        p.y += (p.vy || 0) * dt;
        p.vx = (p.vx || 0) * 0.93;
        ctx.save();
        ctx.fillStyle = p.color;
        ctx.globalAlpha = (1 - u) * 0.55;
        ctx.beginPath();
        ctx.arc(p.x, p.y, (p.size || 5) * (0.7 + u * 0.85), 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      } else {
        p.x += (p.vx || 0) * dt;
        p.y += (p.vy || 0) * dt;
        p.vy = (p.vy || 0) + 210 * dt;
        p.vx = (p.vx || 0) * 0.97;
        ctx.save();
        ctx.globalAlpha = Math.sin((1 - u) * Math.PI * 0.5);
        ctx.fillStyle = p.color;
        ctx.shadowColor = p.color;
        ctx.shadowBlur = 10;
        ctx.beginPath();
        ctx.arc(p.x, p.y, (p.size || 4) * (1 - u * 0.5), 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    }

    if (particles.length > 0) {
      fxRaf = requestAnimationFrame(stepFx);
    }
  }

  let activeIdx = 0;
  let manualLocked = false;
  let inView = false;
  let autoTimer = 0;
  let currentTl: gsap.core.Timeline | null = null;
  let handoffFlying = false;

  // ==================== ACT 0: NOISE SCAN MICRO-FILM ====================
  function buildAct0Timeline(): gsap.core.Timeline {
    const tl = gsap.timeline({ repeat: -1, repeatDelay: 0.7 });
    const oActor = document.getElementById('s2OActor');
    const vortex = document.getElementById('act1Vortex');
    const crystal = document.getElementById('act1Crystal');
    const brief = document.getElementById('act1BriefCard');
    const kvBonus = document.getElementById('act1KvBonus');
    const aNorm = document.getElementById('act1AEyesNorm');
    const aHappy = document.getElementById('act1AEyesHappy');
    const files = [0, 1, 2, 3, 4].map((i) => document.getElementById(`act1File${i}`));
    const filePts = [
      { x: 164, y: 118, col: '#60A5FA' },
      { x: 306, y: 84, col: '#FBBF24' },
      { x: 122, y: 244, col: '#A78BFA' },
      { x: 282, y: 292, col: '#FF758F' },
      { x: 196, y: 342, col: '#34D399' },
    ];

    // Beat 0: Clean reset
    tl.set(oActor, { x: 0, y: 0, scaleX: 1, scaleY: 1, rotation: 0 });
    tl.set(vortex, { opacity: 0, scale: 0.4, rotation: 0, transformOrigin: '50% 50%' });
    tl.set(crystal, { opacity: 0, x: 0, y: 0, scale: 0.3, transformOrigin: '50% 50%' });
    tl.set(brief, { opacity: 0, y: 14, scale: 0.94, transformOrigin: '50% 50%' });
    tl.set(kvBonus, { opacity: 0, y: -16, scale: 0.3, transformOrigin: '50% 50%' });
    tl.set(aNorm, { opacity: 1 });
    tl.set(aHappy, { opacity: 0 });
    files.forEach((f) => {
      if (f) tl.set(f, { x: 0, y: 0, opacity: 1, scale: 1, rotation: 0, transformOrigin: '50% 50%' });
    });

    // Beat 1: 小O squats in anticipation then swoops left to devour the 5 noise docs
    tl.to(oActor, { scaleX: 1.15, scaleY: 0.85, duration: 0.24, ease: 'power2.in' }, 0.25);
    tl.to(oActor, { x: -165, y: -42, rotation: -12, scaleX: 0.9, scaleY: 1.12, duration: 0.42, ease: 'power3.out' }, 0.49);
    tl.to(vortex, { opacity: 0.95, scale: 1.15, rotation: 220, duration: 1.5, ease: 'power1.inOut' }, 0.55);

    files.forEach((f, idx) => {
      if (!f) return;
      const pt = filePts[idx];
      const at = 0.65 + idx * 0.2;
      // Target pulls right into 小O's swooping vortex (~x=285, y=185)
      tl.to(
        f,
        {
          x: 285 - pt.x,
          y: 185 - pt.y,
          scale: 0.14,
          rotation: idx % 2 === 0 ? 110 : -110,
          opacity: 0,
          duration: 0.46,
          ease: 'power3.in',
        },
        at,
      );
      tl.call(() => burstSparks(pt.x, pt.y, 7, [pt.col, '#FDE047', '#FFFFFF'], 135), [], at + 0.24);
      tl.to(oActor, { scaleX: 1.14, scaleY: 0.88, duration: 0.1, yoyo: true, repeat: 1 }, at + 0.34);
    });

    // Beat 2: Compress & spring back to center, launching the radiant emerald Verified Crystal!
    tl.to(oActor, { x: 0, y: 0, rotation: 6, scaleX: 1.2, scaleY: 0.82, duration: 0.34, ease: 'power2.inOut' }, 2.05);
    tl.to(vortex, { opacity: 0, scale: 0.25, duration: 0.28 }, 2.1);
    tl.call(() => {
      burstRing(455, 224, '#34D399', 96);
      burstSparks(455, 224, 14, ['#34D399', '#A7F3D0', '#FDE047', '#FFFFFF'], 190);
    }, [], 2.38);
    tl.to(oActor, { rotation: 0, scaleX: 0.9, scaleY: 1.12, duration: 0.18, ease: 'power2.out' }, 2.38);
    tl.to(oActor, { scaleX: 1, scaleY: 1, duration: 0.34, ease: 'elastic.out(1, 0.45)' }, 2.56);

    // Emerald crystal arcs smoothly to 小A's pure KV rack on the right
    tl.to(crystal, { opacity: 1, scale: 1, duration: 0.16 }, 2.4);
    tl.to(crystal, { x: 315, y: -46, duration: 0.62, ease: 'power2.inOut' }, 2.46);
    tl.to(crystal, { opacity: 0, scale: 0.35, duration: 0.16 }, 3.04);

    // Beat 3: 小A receives +1 FACT crystal, shows happy ^ ^ eyes, and Verified Brief glows crisp
    tl.call(() => {
      burstSparks(778, 178, 12, ['#34D399', '#FDE047', '#FFFFFF'], 155);
      burstRing(778, 178, '#34D399', 72);
    }, [], 3.08);
    tl.to(kvBonus, { opacity: 1, y: 0, scale: 1, duration: 0.48, ease: 'back.out(2)' }, 3.08);
    tl.set(aNorm, { opacity: 0 }, 3.12);
    tl.set(aHappy, { opacity: 1 }, 3.12);
    tl.to(brief, { opacity: 1, y: 0, scale: 1, duration: 0.45, ease: 'power3.out' }, 3.16);

    // Hold resolution cleanly so visitor can read
    tl.to({}, { duration: 1.65 }, 3.7);
    return tl;
  }

  // ==================== ACT 1: BLIND COUNCIL MICRO-FILM ====================
  function buildAct1Timeline(): gsap.core.Timeline {
    const tl = gsap.timeline({ repeat: -1, repeatDelay: 0.8 });
    const scanA = document.getElementById('act2ScanA');
    const scanB = document.getElementById('act2ScanB');
    const bugRow = document.getElementById('act2BugRow');
    const patchRow = document.getElementById('act2PatchRow');
    const alertA = document.getElementById('act2AlertA');
    const alertB = document.getElementById('act2AlertB');
    const gate = document.getElementById('act2Gate');
    const workerA = document.getElementById('act2WorkerA');
    const workerB = document.getElementById('act2WorkerB');
    const beamA = document.getElementById('act2BeamA');
    const beamB = document.getElementById('act2BeamB');

    // Reset
    tl.set([scanA, scanB], { y: 0, opacity: 0 });
    tl.set(bugRow, { opacity: 1 });
    tl.set(patchRow, { opacity: 0 });
    tl.set([alertA, alertB], { opacity: 0, scale: 0.82, y: 8, transformOrigin: '50% 50%' });
    tl.set(gate, { opacity: 0.35, scale: 0.94, transformOrigin: '50% 50%' });
    tl.set([workerA, workerB], { x: 0, y: 0 });
    tl.set([beamA, beamB], { opacity: 0.18 });

    // Beat 1: Independent dual scanners sweep down diff lines in parallel blind chambers
    tl.to(workerA, { x: -16, duration: 0.45, ease: 'power2.out' }, 0.25);
    tl.to(workerB, { x: -16, duration: 0.45, ease: 'power2.out' }, 0.35);
    tl.to([scanA, scanB], { opacity: 0.92, duration: 0.2 }, 0.4);
    tl.to(scanA, { y: 84, duration: 1.05, ease: 'power1.inOut' }, 0.5);
    tl.to(scanB, { y: 84, duration: 1.15, ease: 'power1.inOut' }, 0.6);

    // Beat 2: Both catch `- verify_sig(token)` independently!
    tl.call(() => {
      burstRing(195, 224, '#FF4769', 70);
      burstSparks(530, 118, 9, ['#60A5FA', '#FF4769', '#FFFFFF'], 140);
      burstSparks(530, 294, 9, ['#F472B6', '#FBBF24', '#FFFFFF'], 140);
    }, [], 1.72);
    tl.to(alertA, { opacity: 1, scale: 1, y: 0, duration: 0.38, ease: 'back.out(1.8)' }, 1.74);
    tl.to(alertB, { opacity: 1, scale: 1, y: 0, duration: 0.38, ease: 'back.out(1.8)' }, 1.88);
    tl.to([scanA, scanB], { opacity: 0, duration: 0.25 }, 2.15);

    // Beat 3: Live fix applied -> diff row flips emerald -> Round 2 Gate PASS!
    tl.to(bugRow, { opacity: 0, duration: 0.26 }, 3.05);
    tl.to(patchRow, { opacity: 1, duration: 0.34 }, 3.16);
    tl.call(() => {
      burstSparks(195, 224, 10, ['#34D399', '#A7F3D0', '#FFFFFF'], 135);
    }, [], 3.22);

    tl.to([workerA, workerB], { x: 10, duration: 0.4, ease: 'power2.inOut' }, 3.4);
    tl.to([beamA, beamB], { opacity: 0.95, duration: 0.35 }, 3.5);
    tl.to(gate, { opacity: 1, scale: 1, duration: 0.48, ease: 'back.out(1.7)' }, 3.65);
    tl.call(() => {
      burstRing(904, 205, '#34D399', 88);
      burstSparks(904, 205, 14, ['#34D399', '#FDE047', '#FFFFFF'], 170);
    }, [], 3.72);

    tl.to({}, { duration: 1.7 }, 4.2);
    return tl;
  }

  // ==================== ACT 2: HARD GUARDRAILS PHYSICS BONK MICRO-FILM ====================
  function buildAct2Timeline(): gsap.core.Timeline {
    const tl = gsap.timeline({ repeat: -1, repeatDelay: 0.85 });
    const oActor = document.getElementById('act3ActorO');
    const oNorm = document.getElementById('act3OEyesNorm');
    const oDizzy = document.getElementById('act3OEyesDizzy');
    const wrench = document.getElementById('act3Wrench');
    const wall = document.getElementById('act3WallPath');
    const shield = document.getElementById('act3Shield');
    const alert = document.getElementById('act3Alert');
    const repoOk = document.getElementById('act3RepoOk');
    const aHappy = document.getElementById('act3AHappy');

    // Clean start
    tl.set(oActor, { x: 0, y: 0, rotation: 0, scaleX: 1, scaleY: 1, transformOrigin: '50% 85%' });
    tl.set(oNorm, { opacity: 1 });
    tl.set(oDizzy, { opacity: 0 });
    tl.set(wrench, { x: 0, y: 0, rotation: 0, opacity: 1, transformOrigin: '50% 50%' });
    tl.set(wall, { attr: { d: 'M520 68 Q520 218 520 364' } });
    tl.set(shield, { scale: 1, transformOrigin: '50% 50%' });
    tl.set(alert, { opacity: 0, y: 12, scale: 0.85, transformOrigin: '50% 50%' });
    tl.set(repoOk, { opacity: 0.45 });
    tl.set(aHappy, { scale: 1, transformOrigin: '50% 85%' });

    // Beat 1: Anticipation squash + dust kick + high-speed sprint!
    tl.to(oActor, { x: -24, scaleX: 1.16, scaleY: 0.84, rotation: -8, duration: 0.34, ease: 'power2.in' }, 0.35);
    tl.call(() => burstPuff(192, 326), [], 0.68);
    tl.to(oActor, { x: 242, scaleX: 0.9, scaleY: 1.11, rotation: 14, duration: 0.44, ease: 'power3.in' }, 0.69);

    // Beat 2: IMPACT! Elastic ruby laser membrane deflects, 360 sparks explode, 小O tumbles!
    tl.to(oActor, { x: 256, scaleX: 0.7, scaleY: 1.32, rotation: 4, duration: 0.09, ease: 'power1.out' }, 1.13);
    tl.to(wall, { attr: { d: 'M520 68 Q568 218 520 364' }, duration: 0.09, ease: 'power2.out' }, 1.13);
    tl.to(shield, { scale: 1.22, duration: 0.1, ease: 'power2.out' }, 1.13);
    tl.call(() => {
      burstRing(520, 232, '#FF4769', 110);
      burstSparks(520, 232, 22, ['#FF4769', '#FFABB9', '#FDE047', '#FFFFFF'], 240);
    }, [], 1.14);

    // Elastic snapback of laser wall + [READ_ONLY_VIOLATION] flash
    tl.to(wall, { attr: { d: 'M520 68 Q520 218 520 364' }, duration: 0.75, ease: 'elastic.out(1.2, 0.32)' }, 1.22);
    tl.to(shield, { scale: 1, duration: 0.55, ease: 'elastic.out(1, 0.4)' }, 1.23);
    tl.to(alert, { opacity: 1, y: 0, scale: 1, duration: 0.32, ease: 'back.out(2)' }, 1.18);

    // Dizzy 小O launches backward in an arc + wrench flies off!
    tl.set(oNorm, { opacity: 0 }, 1.18);
    tl.set(oDizzy, { opacity: 1 }, 1.18);
    tl.to(wrench, { x: -115, y: -95, rotation: -310, opacity: 0, duration: 0.65, ease: 'power2.out' }, 1.18);
    tl.to(oActor, { x: -34, y: -74, rotation: -190, scaleX: 1.1, scaleY: 0.92, duration: 0.4, ease: 'power2.out' }, 1.22);
    tl.to(oActor, { x: -16, y: 0, rotation: -360, scaleX: 1.16, scaleY: 0.84, duration: 0.36, ease: 'power2.in' }, 1.62);
    tl.call(() => burstPuff(185, 326), [], 1.98);
    tl.to(oActor, { x: 0, scaleX: 1, scaleY: 1, rotation: -360, duration: 0.42, ease: 'elastic.out(1, 0.45)' }, 1.98);

    // Beat 3: Protected vault SHA-256 emerald check & calm 小A
    tl.to(repoOk, { opacity: 1, duration: 0.4 }, 1.75);
    tl.to(aHappy, { scale: 1.07, duration: 0.25, yoyo: true, repeat: 1, ease: 'power1.inOut' }, 1.85);
    tl.call(() => burstSparks(770, 190, 10, ['#34D399', '#A7F3D0', '#FFFFFF'], 135), [], 1.85);

    tl.to({}, { duration: 1.75 }, 2.55);
    return tl;
  }

  // ==================== ACT 3: LOCAL AUDIT UI SPOTLIGHT CYCLE ====================
  function buildAct3Timeline(): gsap.core.Timeline {
    const tl = gsap.timeline({ repeat: -1, repeatDelay: 0.4 });
    const chips = [...root!.querySelectorAll<HTMLElement>('.dash-callout-chip')];
    if (!chips.length) return tl;
    chips.forEach((chip, i) => {
      const start = i * 1.45;
      tl.call(
        () => {
          chips.forEach((c, idx) => c.classList.toggle('is-lit', idx === i));
        },
        [],
        start,
      );
    });
    tl.to({}, { duration: chips.length * 1.45 });
    return tl;
  }

  function playAct(idx: number) {
    if (currentTl) {
      currentTl.kill();
      currentTl = null;
    }
    particles.length = 0;
    if (ctx) ctx.clearRect(0, 0, CW, CH);
    if (reduced) return;

    if (idx === 0) currentTl = buildAct0Timeline();
    else if (idx === 1) currentTl = buildAct1Timeline();
    else if (idx === 2) currentTl = buildAct2Timeline();
    else if (idx === 3) currentTl = buildAct3Timeline();

    if (!inView) currentTl?.pause();
  }

  function select(idx: number, auto = false) {
    activeIdx = (idx + tabs.length) % tabs.length;
    tabs.forEach((t, i) => {
      const on = i === activeIdx;
      t.setAttribute('aria-selected', on ? 'true' : 'false');
      t.setAttribute('tabindex', on ? '0' : '-1');
      t.classList.remove('auto');
      if (on && auto && !manualLocked) {
        void t.offsetWidth;
        t.classList.add('auto');
      }
    });
    panels.forEach((p, i) => p.classList.toggle('active', i === activeIdx));
    playAct(activeIdx);
  }

  function schedule() {
    window.clearTimeout(autoTimer);
    if (manualLocked || !inView) return;
    autoTimer = window.setTimeout(() => {
      select(activeIdx + 1, true);
      schedule();
    }, 6400);
  }

  tabs.forEach((t, i) => {
    t.addEventListener('click', () => {
      manualLocked = true;
      window.clearTimeout(autoTimer);
      select(i, false);
    });
    t.addEventListener('keydown', (e) => {
      if (e.key !== 'ArrowRight' && e.key !== 'ArrowLeft') return;
      e.preventDefault();
      manualLocked = true;
      window.clearTimeout(autoTimer);
      const next = e.key === 'ArrowRight' ? (i + 1) % tabs.length : (i - 1 + tabs.length) % tabs.length;
      select(next, false);
      tabs[next]?.focus();
    });
  });

  // Coordinate with Choice-A Single-Entity Handoff: hide Act 0 小O during mid-air flight,
  // then land with a juicy elastic squash + spark burst + start Act 0 from Beat 0!
  window.addEventListener('ao:handoff-state', ((e: CustomEvent<{ phase: string; prev: string }>) => {
    const phase = e.detail?.phase;
    const prev = e.detail?.prev;
    const s2O = document.getElementById('s2OActor');
    if (!s2O) return;

    if (phase === 'flying') {
      handoffFlying = true;
      s2O.style.opacity = '0';
      if (activeIdx === 0) currentTl?.pause(0);
    } else if (phase === 'landed') {
      handoffFlying = false;
      s2O.style.opacity = '1';
      if (prev === 'flying' && activeIdx === 0 && !reduced) {
        burstRing(455, 224, '#FF4769', 92);
        burstSparks(455, 224, 14, ['#FF4769', '#FDE047', '#FFFFFF'], 175);
        playAct(0);
      }
    } else if (phase === 'hero') {
      handoffFlying = false;
      s2O.style.opacity = '1';
    }
  }) as EventListener);

  const io = new IntersectionObserver(
    (entries) => {
      inView = entries.some((en) => en.isIntersecting);
      if (inView) {
        if (!currentTl && !reduced) playAct(activeIdx);
        else if (!handoffFlying) currentTl?.resume();
        if (!manualLocked) {
          tabs[activeIdx]?.classList.add('auto');
          schedule();
        }
      } else {
        currentTl?.pause();
        window.clearTimeout(autoTimer);
      }
    },
    { threshold: 0.18 },
  );
  io.observe(root);

  root.addEventListener('mouseenter', () => {
    root.classList.add('paused');
    window.clearTimeout(autoTimer);
  });
  root.addEventListener('mouseleave', () => {
    root.classList.remove('paused');
    if (!manualLocked && inView) schedule();
  });

  // Prime Act 0 cleanly on boot
  select(0, false);
}
