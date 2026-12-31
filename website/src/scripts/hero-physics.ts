// 60fps Hooke's Law Spring-Physics Engine for 小A & 小O Open-Air Hero Theater
// Unified 700x460 virtual SVG coordinates · Gravity mesh ripples · Single-entity handoff safe

import { emitMeshRipple } from './gravity-mesh';

class Spring {
  x: number;
  v = 0;
  target: number;
  k: number;
  d: number;
  constructor(val = 0, k = 180, d = 16) {
    this.x = val;
    this.target = val;
    this.k = k;
    this.d = d;
  }
  step(dt: number) {
    const a = -this.k * (this.x - this.target) - this.d * this.v;
    this.v += a * dt;
    this.x += this.v * dt;
    return this.x;
  }
  kick(imp: number) {
    this.v += imp;
  }
  snap(val: number) {
    this.x = val;
    this.target = val;
    this.v = 0;
  }
}

interface HeroConfig {
  kvWarmVal: string;
  kvBoostVal: string;
  kvColdVal: string;
  receiptIdle: string;
  receiptRunning: string;
  receiptDone: string;
  receiptBroken: string;
  billSubSuffix: string;
  soundOn: string;
  soundOff: string;
}

interface Particle {
  kind: 'star' | 'dot' | 'puff' | 'ring' | 'shard' | 'dollar';
  x: number;
  y: number;
  vx?: number;
  vy?: number;
  size?: number;
  rot?: number;
  vrot?: number;
  r?: number;
  maxR?: number;
  floorY?: number;
  text?: string;
  life: number;
  maxLife: number;
  color: string;
}

export function initHeroPhysics() {
  const wrap = document.querySelector<HTMLElement>('[data-hero-theater]');
  const stage = document.getElementById('heroStage');
  const fxCanvas = document.getElementById('heroFx') as HTMLCanvasElement | null;
  if (!wrap || !stage || !fxCanvas) return;

  const cfg: HeroConfig = JSON.parse(wrap.dataset.config || '{}');
  const fxCtx = fxCanvas.getContext('2d');
  if (!fxCtx) return;

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);
  let FXW = 700;
  let FXH = 440;

  function resizeFx() {
    const r = stage!.getBoundingClientRect();
    FXW = Math.max(1, r.width);
    FXH = Math.max(1, r.height);
    fxCanvas!.width = FXW * dpr;
    fxCanvas!.height = FXH * dpr;
    fxCtx!.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resizeFx();
  window.addEventListener('resize', resizeFx, { passive: true });

  function svgToFx(sx: number, sy: number) {
    const scale = Math.min(FXW / 700, FXH / 440);
    const ox = (FXW - 700 * scale) / 2;
    const oy = (FXH - 440 * scale) / 2;
    return { x: ox + sx * scale, y: oy + sy * scale, scale };
  }
  function clientToSvg(cx: number, cy: number) {
    const r = stage!.getBoundingClientRect();
    const scale = Math.min(FXW / 700, FXH / 440);
    const ox = (FXW - 700 * scale) / 2;
    const oy = (FXH - 440 * scale) / 2;
    return { x: (cx - r.left - ox) / scale, y: (cy - r.top - oy) / scale };
  }

  let soundOn = false;
  let audioCtx: AudioContext | null = null;
  function getAudio() {
    if (!soundOn) return null;
    if (!audioCtx) {
      const Ctx = window.AudioContext || (window as unknown as { webkitAudioContext: typeof AudioContext }).webkitAudioContext;
      if (Ctx) audioCtx = new Ctx();
    }
    if (audioCtx && audioCtx.state === 'suspended') audioCtx.resume().catch(() => {});
    return audioCtx;
  }
  function playTone(type: 'boing' | 'pop' | 'tick' | 'bling' | 'shatter') {
    const ctx = getAudio();
    if (!ctx) return;
    const now = ctx.currentTime;
    const osc = ctx.createOscillator();
    const gain = ctx.createGain();
    osc.connect(gain);
    gain.connect(ctx.destination);
    if (type === 'boing') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(240, now);
      osc.frequency.exponentialRampToValueAtTime(540, now + 0.11);
      osc.frequency.exponentialRampToValueAtTime(330, now + 0.24);
      gain.gain.setValueAtTime(0.07, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.26);
      osc.start(now);
      osc.stop(now + 0.27);
    } else if (type === 'pop') {
      osc.type = 'triangle';
      osc.frequency.setValueAtTime(520, now);
      osc.frequency.exponentialRampToValueAtTime(860, now + 0.08);
      gain.gain.setValueAtTime(0.05, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.1);
      osc.start(now);
      osc.stop(now + 0.11);
    } else if (type === 'tick') {
      osc.type = 'sine';
      osc.frequency.setValueAtTime(700 + Math.random() * 160, now);
      gain.gain.setValueAtTime(0.02, now);
      gain.gain.exponentialRampToValueAtTime(0.001, now + 0.045);
      osc.start(now);
      osc.stop(now + 0.05);
    } else if (type === 'bling') {
      [784, 1046.5, 1318.5].forEach((freq, i) => {
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        o.type = 'sine';
        o.connect(g);
        g.connect(ctx.destination);
        const t = now + i * 0.055;
        o.frequency.setValueAtTime(freq, t);
        g.gain.setValueAtTime(0.048, t);
        g.gain.exponentialRampToValueAtTime(0.001, t + 0.24);
        o.start(t);
        o.stop(t + 0.25);
      });
    } else if (type === 'shatter') {
      [620, 450, 290, 175].forEach((freq, i) => {
        const o = ctx.createOscillator();
        const g = ctx.createGain();
        o.type = 'triangle';
        o.connect(g);
        g.connect(ctx.destination);
        const t = now + i * 0.04;
        o.frequency.setValueAtTime(freq, t);
        o.frequency.exponentialRampToValueAtTime(freq * 0.52, t + 0.16);
        g.gain.setValueAtTime(0.05, t);
        g.gain.exponentialRampToValueAtTime(0.001, t + 0.18);
        o.start(t);
        o.stop(t + 0.19);
      });
    }
  }

  const soundBtn = document.getElementById('heroSoundBtn');
  soundBtn?.addEventListener('click', () => {
    soundOn = !soundOn;
    soundBtn.classList.toggle('on', soundOn);
    soundBtn.setAttribute('aria-label', soundOn ? cfg.soundOn : cfg.soundOff);
    soundBtn.setAttribute('title', soundOn ? cfg.soundOn : cfg.soundOff);
    soundBtn.querySelectorAll('.snd-mute').forEach((el) => el.setAttribute('opacity', soundOn ? '0' : '1'));
    soundBtn.querySelectorAll('.snd-wave').forEach((el) => el.setAttribute('opacity', soundOn ? '1' : '0'));
    if (soundOn) playTone('pop');
  });

  let particles: Particle[] = [];
  const FLOOR_Y = 328;

  function spawnSparkles(sx: number, sy: number, count = 8, colors = ['#FDE047', '#A7F3D0', '#FFFFFF', '#FDA4AF'], speed = 115) {
    const p = svgToFx(sx, sy);
    for (let i = 0; i < count; i++) {
      const ang = (Math.PI * 2 * i) / count + (Math.random() - 0.5) * 0.55;
      const spd = speed * (0.45 + Math.random() * 0.85);
      particles.push({
        kind: Math.random() > 0.3 ? 'star' : 'dot',
        x: p.x + (Math.random() - 0.5) * 14,
        y: p.y + (Math.random() - 0.5) * 14,
        vx: Math.cos(ang) * spd,
        vy: Math.sin(ang) * spd - 30,
        size: (4.5 + Math.random() * 6) * p.scale,
        rot: Math.random() * Math.PI,
        vrot: (Math.random() - 0.5) * 6,
        life: 0,
        maxLife: 0.55 + Math.random() * 0.4,
        color: colors[i % colors.length],
      });
    }
  }
  function spawnShards(sx: number, sy: number) {
    const p = svgToFx(sx, sy);
    const floorPx = svgToFx(0, FLOOR_Y).y;
    const cols = ['#7dd3fc', '#38bdf8', '#e0f2fe', '#fb7185', '#a7f3d0'];
    for (let i = 0; i < 16; i++) {
      particles.push({
        kind: 'shard',
        x: p.x + (Math.random() - 0.5) * 28,
        y: p.y + (Math.random() - 0.5) * 84,
        vx: (Math.random() - 0.5) * 210,
        vy: -85 - Math.random() * 135,
        size: (5.5 + Math.random() * 7) * p.scale,
        rot: Math.random() * Math.PI,
        vrot: (Math.random() - 0.5) * 14,
        floorY: floorPx,
        life: 0,
        maxLife: 1.45 + Math.random() * 0.45,
        color: cols[i % cols.length],
      });
    }
  }
  function spawnDollar(sx: number, sy: number) {
    const p = svgToFx(sx, sy);
    particles.push({
      kind: 'dollar',
      x: p.x + (Math.random() - 0.5) * 58,
      y: p.y,
      vx: (Math.random() - 0.5) * 65,
      vy: -55 - Math.random() * 48,
      size: (12 + Math.random() * 4) * p.scale,
      text: Math.random() > 0.35 ? '-$' : '💸',
      life: 0,
      maxLife: 1.0 + Math.random() * 0.3,
      color: '#fb7185',
    });
  }
  function spawnPuff(sx: number, sy: number, color = 'rgba(255,255,255,0.34)') {
    const p = svgToFx(sx, sy);
    for (let i = 0; i < 5; i++) {
      particles.push({
        kind: 'puff',
        x: p.x + (Math.random() - 0.5) * 22,
        y: p.y,
        vx: (Math.random() - 0.5) * 75,
        vy: -10 - Math.random() * 24,
        size: (4.5 + Math.random() * 5) * p.scale,
        life: 0,
        maxLife: 0.42 + Math.random() * 0.22,
        color,
      });
    }
  }
  function spawnRing(sx: number, sy: number, color = '#34d399') {
    const p = svgToFx(sx, sy);
    particles.push({ kind: 'ring', x: p.x, y: p.y, r: 9 * p.scale, maxR: 72 * p.scale, life: 0, maxLife: 0.5, color });
  }
  function drawStar(ctx: CanvasRenderingContext2D, x: number, y: number, r: number, rot: number, color: string, alpha: number) {
    ctx.save();
    ctx.translate(x, y);
    ctx.rotate(rot);
    ctx.globalAlpha = alpha;
    ctx.fillStyle = color;
    ctx.shadowColor = color;
    ctx.shadowBlur = 9;
    ctx.beginPath();
    for (let i = 0; i < 8; i++) {
      const a = (i * Math.PI) / 4;
      const rad = i % 2 === 0 ? r : r * 0.28;
      if (i === 0) ctx.moveTo(Math.cos(a) * rad, Math.sin(a) * rad);
      else ctx.lineTo(Math.cos(a) * rad, Math.sin(a) * rad);
    }
    ctx.closePath();
    ctx.fill();
    ctx.restore();
  }

  function setAtmosphere(atmo: 'warm' | 'cold' | 'boost') {
    window.dispatchEvent(new CustomEvent('ao:hero-atmo', { detail: { atmo } }));
  }

  const HOME_A = { x: 232, y: FLOOR_Y };
  const HOME_O = { x: 426, y: FLOOR_Y };

  const noiseGroup = document.getElementById('hNoiseGroup');
  let handoffActive = false;
  let handoffGazeY = 0;
  window.addEventListener('ao:handoff-state', ((e: CustomEvent<{ phase: string; prev: string }>) => {
    const phase = e.detail?.phase;
    const prev = e.detail?.prev;
    if (phase === 'windup') {
      rigO.squash.kick(-6.4);
      if (noiseGroup) noiseGroup.style.opacity = '0.16';
      return;
    }
    handoffActive = phase === 'flying' || phase === 'landed';
    handoffGazeY = phase === 'flying' ? 1 : 0;
    const vis = handoffActive ? '0' : '1';
    nodeO.setAttribute('opacity', vis);
    shO.setAttribute('opacity', vis);
    spotO.setAttribute('opacity', vis);
    tether.setAttribute('opacity', handoffActive ? '0' : '0.45');
    if (noiseGroup) noiseGroup.style.opacity = handoffActive ? '0.14' : '1';
    if (phase === 'hero' && prev === 'flying') {
      rigO.y.kick(-170);
      rigO.squash.kick(-4.6);
      spawnPuff(rigO.x.x, FLOOR_Y, 'rgba(255,166,181,0.4)');
      spawnSparkles(rigO.x.x, FLOOR_Y - 62, 6, ['#FDE047', '#FFFFFF', '#FDA4AF'], 100);
    }
  }) as EventListener);

  const rigA = {
    x: new Spring(HOME_A.x, 140, 15),
    y: new Spring(HOME_A.y, 160, 14),
    squash: new Spring(0, 210, 13),
    rot: new Spring(0, 140, 13),
    faceX: new Spring(0, 120, 14),
    faceY: new Spring(0, 120, 14),
    happyUntil: 0,
    blinkTimer: 2.2,
    blinkVal: 1,
  };
  const rigO = {
    x: new Spring(HOME_O.x, 135, 13),
    y: new Spring(HOME_O.y, 150, 12),
    squash: new Spring(0, 240, 11.5),
    rot: new Spring(0, 130, 11),
    faceX: new Spring(0, 150, 13),
    faceY: new Spring(0, 150, 13),
    ahogeRot: new Spring(0, 180, 9),
    happyUntil: 0,
    blinkTimer: 1.6,
    blinkVal: 1,
    dragging: false,
    wasInAir: false,
  };
  const mini1 = { x: new Spring(HOME_O.x, 120, 12), y: new Spring(HOME_O.y, 120, 12), scale: new Spring(0, 190, 14) };
  const mini2 = { x: new Spring(HOME_O.x, 110, 12), y: new Spring(HOME_O.y, 110, 12), scale: new Spring(0, 190, 14) };
  const capRig = { x: new Spring(HOME_O.x, 130, 13), y: new Spring(255, 130, 13), scale: new Spring(0, 220, 14) };

  const kvTiles = [0, 1, 2, 3].map((i) => ({
    el: document.getElementById(`hKv${i}`)!,
    bx: 82,
    by: 194 + i * 32,
    x: new Spring(82, 180, 16),
    y: new Spring(194 + i * 32, 180, 16),
    scale: new Spring(1, 220, 14),
  }));
  const kvBonus = {
    el: document.getElementById('hKvBonus')!,
    x: new Spring(82, 170, 14),
    y: new Spring(148, 190, 13),
    scale: new Spring(0, 240, 13),
  };

  const nfDefs = [
    { el: document.getElementById('hNf0')!, bx: 576, by: 96, rot: -5, phase: 0.2 },
    { el: document.getElementById('hNf1')!, bx: 614, by: 146, rot: 5, phase: 1.5 },
    { el: document.getElementById('hNf2')!, bx: 570, by: 202, rot: -4, phase: 2.8 },
    { el: document.getElementById('hNf3')!, bx: 612, by: 254, rot: 6, phase: 4.1 },
    { el: document.getElementById('hNf4')!, bx: 578, by: 304, rot: -4, phase: 5.0 },
  ];
  const nfState = nfDefs.map((d) => ({
    x: new Spring(d.bx, 115, 13),
    y: new Spring(d.by, 115, 13),
    s: new Spring(1, 180, 14),
    eaten: false,
  }));

  const nodeA = document.getElementById('hNodeA')!;
  const nodeO = document.getElementById('hNodeO')!;
  const aShape = document.getElementById('hAShape')!;
  const auraA = document.getElementById('hAuraA')!;
  const spotA = document.getElementById('hSpotA')!;
  const spotO = document.getElementById('hSpotO')!;
  const faceA = document.getElementById('hFaceA')!;
  const faceO = document.getElementById('hFaceO')!;
  const ahogeO = document.getElementById('hAhogeO')!;
  const shA = document.getElementById('hShA')!;
  const shO = document.getElementById('hShO')!;
  const tether = document.getElementById('hTether')!;
  const kvHead = document.getElementById('hKvHead')!;
  const kvSub = document.getElementById('hKvSub')!;
  const kvSubRect = document.getElementById('hKvSubRect');
  const kvEmpty = document.getElementById('hKvEmpty')!;
  const kvShieldArc = document.getElementById('hKvShieldArc')!;
  const kvLink = document.getElementById('hKvLink')!;
  const switchPill = document.getElementById('hSwitchPill')!;
  const zapBolt = document.getElementById('hZapBolt')!;
  const billCard = document.getElementById('hBillCard')!;
  const billNum = document.getElementById('hBillNum')!;
  const billSub = document.getElementById('hBillSub')!;
  const amnesia = document.getElementById('hAmnesia')!;
  const mini1El = document.getElementById('hMini1')!;
  const mini2El = document.getElementById('hMini2')!;
  const capEl = document.getElementById('hCapsule')!;
  const eyesANorm = document.getElementById('hEyesANorm')!;
  const eyesAHappy = document.getElementById('hEyesAHappy')!;
  const eyesAConfused = document.getElementById('hEyesAConfused')!;
  const eyesONorm = document.getElementById('hEyesONorm')!;
  const eyesOHappy = document.getElementById('hEyesOHappy')!;
  const mouthA = document.getElementById('hMouthA')!;
  const mouthO = document.getElementById('hMouthO')!;
  const kvFill = document.getElementById('heroKvFill');
  const kvVal = document.getElementById('heroKvVal');
  const receiptEl = document.getElementById('heroReceipt');
  const oAnchor = document.getElementById('hOAnchor');

  const hud = {
    kvPct: 96.5,
    kvTarget: 96.5,
    billActive: false,
    billVal: 0,
    billTarget: 4.86,
    billTok: 0,
    billTokTarget: 216,
    dollarCd: 0,
    tickCd: 0,
  };

  let mode: 'idle' | 'offload' | 'break' = 'idle';
  let timers: number[] = [];
  let tNow = 0;
  let idleHopCd = 2.6;
  let ambientCd = 0.8;
  let userInteracted = false;
  let visible = true;
  const pointer = { x: -999, y: -999 };

  window.addEventListener('pointermove', (e) => {
    pointer.x = e.clientX;
    pointer.y = e.clientY;
  }, { passive: true });

  function dismissHint() {
    userInteracted = true;
  }
  function clearTimers() {
    timers.forEach((id) => window.clearTimeout(id));
    timers = [];
  }
  function restoreFiles(show: boolean) {
    nfDefs.forEach((d, i) => {
      nfState[i].eaten = false;
      nfState[i].x.snap(d.bx);
      nfState[i].y.snap(d.by);
      nfState[i].s.snap(show ? 1 : 0.05);
      d.el.setAttribute('opacity', show ? '1' : '0');
    });
  }
  function resetRack() {
    kvBonus.scale.snap(0);
    kvBonus.el.setAttribute('opacity', '0');
    kvShieldArc.setAttribute('opacity', '0');
    kvEmpty.setAttribute('opacity', '0');
    kvLink.setAttribute('opacity', '0.52');
    kvHead.setAttribute('fill', 'var(--mint)');
    kvSub.setAttribute('fill', 'var(--mint)');
    kvSubRect?.setAttribute('fill', 'var(--kv-pill-bg)');
    kvSubRect?.setAttribute('stroke', 'var(--kv-pill-stroke)');
    kvSub.textContent = '4/4 WARM';
    kvTiles.forEach((t) => {
      t.x.snap(t.bx);
      t.y.snap(t.by);
      t.scale.x = 0.78;
      t.scale.target = 1;
      t.el.setAttribute('opacity', '1');
    });
  }

  function runMode(next: 'idle' | 'offload' | 'break', fromUser = true) {
    if (fromUser) dismissHint();
    mode = next;
    clearTimers();
    particles = [];
    wrap!.querySelectorAll<HTMLButtonElement>('[data-hero-mode]').forEach((b) => {
      b.classList.toggle('active', b.dataset.heroMode === next);
    });
    stage!.classList.remove('broken');
    switchPill.setAttribute('opacity', '0');
    zapBolt.setAttribute('opacity', '0');
    billCard.setAttribute('opacity', '0');
    amnesia.setAttribute('opacity', '0');
    hud.billActive = false;
    aShape.setAttribute('fill', 'url(#hAGrad)');
    auraA.setAttribute('fill', 'url(#hAuraWarm)');
    spotA.setAttribute('fill', 'url(#hSpotMint)');
    mouthA.setAttribute('d', 'M-12 -35.5 Q-6.5 -30 -1 -35.5');
    mouthO.setAttribute('d', 'M-6.5 -35.5 Q0 -29 6.5 -35.5');
    mini1.scale.snap(0);
    mini2.scale.snap(0);
    capRig.scale.snap(0);
    rigA.x.target = HOME_A.x;
    rigA.y.target = HOME_A.y;
    rigO.x.target = HOME_O.x;
    rigO.y.target = HOME_O.y;
    hud.kvPct = 96.5;
    hud.kvTarget = 96.5;
    resetRack();

    if (next === 'idle') {
      restoreFiles(true);
      setAtmosphere('warm');
      if (receiptEl) receiptEl.textContent = cfg.receiptIdle;
      return;
    }

    if (next === 'offload') {
      restoreFiles(true);
      setAtmosphere('warm');
      kvShieldArc.setAttribute('opacity', '0.78');
      kvSub.textContent = '4/4 LOCKED';
      if (receiptEl) receiptEl.textContent = cfg.receiptRunning;
      rigO.squash.kick(-6.0);
      emitMeshRipple({ nx: 0.72, ny: 0.55, color: 'coral', strength: 16, target: 'hero' });
      playTone('boing');

      timers.push(window.setTimeout(() => {
        rigO.x.target = 548;
        rigO.y.target = 236;
        rigO.y.kick(-410);
        rigO.squash.kick(6.0);
        spawnPuff(HOME_O.x, FLOOR_Y, 'rgba(255,166,181,0.45)');
        spawnSparkles(HOME_O.x, FLOOR_Y - 46, 8, ['#FDE047', '#FF8098', '#FFFFFF'], 135);
        mini1.x.snap(rigO.x.x);
        mini1.y.snap(rigO.y.x);
        mini2.x.snap(rigO.x.x);
        mini2.y.snap(rigO.y.x);
        mini1.scale.target = 1;
        mini1.x.target = 594;
        mini1.y.target = 166;
        mini2.scale.target = 1;
        mini2.x.target = 596;
        mini2.y.target = 304;
      }, 140));

      [
        { t: 410, idx: 0, ox: 544, oy: 158 },
        { t: 580, idx: 1, ox: 576, oy: 196 },
        { t: 750, idx: 2, ox: 542, oy: 248 },
        { t: 920, idx: 3, ox: 576, oy: 288 },
        { t: 1090, idx: 4, ox: 548, oy: 326 },
      ].forEach(({ t, idx, ox, oy }) => {
        timers.push(window.setTimeout(() => {
          rigO.x.target = ox;
          rigO.y.target = oy;
          rigO.squash.kick(4.4);
          nfState[idx].eaten = true;
          nfState[idx].x.target = ox;
          nfState[idx].y.target = oy - 30;
          nfState[idx].s.target = 0.08;
          nfDefs[idx].el.setAttribute('opacity', '0');
          spawnSparkles(nfDefs[idx].bx, nfDefs[idx].by, 6, ['#FDE047', '#6EE7B7', '#FFFFFF'], 120);
          playTone('pop');
        }, t));
      });

      timers.push(window.setTimeout(() => {
        mini1.x.target = rigO.x.x;
        mini1.y.target = rigO.y.x;
        mini1.scale.target = 0;
        mini2.x.target = rigO.x.x;
        mini2.y.target = rigO.y.x;
        mini2.scale.target = 0;
        spawnRing(rigO.x.x, rigO.y.x - 42, '#34d399');
        spawnSparkles(rigO.x.x, rigO.y.x - 42, 12, ['#34D399', '#FDE047', '#FFFFFF'], 165);
        playTone('bling');

        rigO.x.target = HOME_O.x - 18;
        rigO.y.target = FLOOR_Y;
        rigO.y.kick(-490);
        rigO.squash.kick(5.4);
        rigO.happyUntil = tNow + 2.8;
        capRig.x.snap(rigO.x.x);
        capRig.y.snap(rigO.y.x - 74);
        capRig.scale.target = 1;
        capRig.x.target = 296;
        capRig.y.target = 236;
      }, 1360));

      timers.push(window.setTimeout(() => {
        capRig.x.target = 82;
        capRig.y.target = 162;
        capRig.scale.target = 0;
        rigA.squash.kick(4.2);
        rigA.y.kick(-135);
        rigA.happyUntil = tNow + 2.8;

        kvBonus.x.snap(82);
        kvBonus.y.snap(130);
        kvBonus.scale.snap(0.2);
        kvBonus.el.setAttribute('opacity', '1');
        kvBonus.y.target = 162;
        kvBonus.scale.target = 1;
        kvBonus.y.kick(190);

        kvTiles.forEach((t, i) => timers.push(window.setTimeout(() => t.scale.kick(2.8), 80 + i * 60)));
        kvHead.setAttribute('fill', 'var(--mint)');
        kvSub.textContent = '5/5 +1 FACT!';
        kvSub.setAttribute('fill', 'var(--amber)');
        kvSubRect?.setAttribute('fill', 'var(--amber-pill-bg)');
        kvSubRect?.setAttribute('stroke', 'rgba(var(--amber-rgb),0.55)');
        hud.kvTarget = 97.8;
        setAtmosphere('boost');
        spawnSparkles(82, 162, 12, ['#FDE047', '#34D399', '#FFFFFF'], 140);
        spawnPuff(HOME_O.x - 18, FLOOR_Y, 'rgba(255,255,255,0.4)');
        emitMeshRipple({ nx: 0.56, ny: 0.5, color: 'mint', strength: 18, target: 'hero' });
        playTone('bling');
        if (receiptEl) receiptEl.textContent = cfg.receiptDone;
        rigO.x.target = HOME_O.x;
      }, 1820));
      return;
    }

    if (next === 'break') {
      restoreFiles(false);
      switchPill.setAttribute('opacity', '1');
      timers.push(window.setTimeout(() => {
        stage!.classList.add('broken');
        setAtmosphere('cold');
        zapBolt.setAttribute('opacity', '1');
        timers.push(window.setTimeout(() => zapBolt.setAttribute('opacity', '0'), 240));

        aShape.setAttribute('fill', 'url(#hAGradCold)');
        auraA.setAttribute('fill', 'url(#hAuraCold)');
        spotA.setAttribute('fill', 'url(#hSpotIce)');
        hud.kvTarget = 0;

        kvEmpty.setAttribute('opacity', '0.72');
        kvLink.setAttribute('opacity', '0.14');
        kvHead.setAttribute('fill', 'var(--kv-cold)');
        kvSub.setAttribute('fill', 'var(--kv-err)');
        kvSubRect?.setAttribute('fill', 'var(--kv-pill-bg)');
        kvSubRect?.setAttribute('stroke', 'rgba(var(--kv-err-rgb),0.58)');
        kvSub.textContent = '0/4 COLD!';
        kvTiles.forEach((t) => t.el.setAttribute('opacity', '0'));

        spawnShards(82, 240);
        spawnRing(82, 240, '#38bdf8');
        emitMeshRipple({ nx: 0.56, ny: 0.5, color: 'ice', strength: 24, target: 'hero' });
        playTone('shatter');

        mouthA.setAttribute('d', 'M-14 -32 Q-6.5 -39 1 -32');
        mouthO.setAttribute('d', 'M-8.5 -31 Q0 -38 8.5 -31');
        rigA.squash.kick(-7.0);
        rigA.y.kick(-180);
        rigO.y.kick(-240);
        rigO.squash.kick(5.0);
        amnesia.setAttribute('opacity', '1');

        billCard.setAttribute('opacity', '1');
        hud.billActive = true;
        hud.billVal = 0.08;
        hud.billTarget = 4.86;
        hud.billTok = 6;
        hud.billTokTarget = 216;
        if (receiptEl) receiptEl.textContent = cfg.receiptBroken;
      }, 180));
    }
  }

  document.querySelectorAll<HTMLButtonElement>('[data-hero-mode]').forEach((btn) => {
    btn.addEventListener('click', () => {
      const m = btn.dataset.heroMode as 'offload' | 'break';
      runMode(m, true);
    });
  });

  nodeA.addEventListener('pointerdown', (e) => {
    e.stopPropagation();
    dismissHint();
    rigA.squash.kick(-5.8);
    rigA.y.kick(-170);
    rigA.happyUntil = tNow + 1.3;
    kvTiles.forEach((t, i) => window.setTimeout(() => t.scale.kick(2.0), i * 40));
    spawnSparkles(rigA.x.x, rigA.y.x - 86, 9, ['#34D399', '#A7F3D0', '#FDE047', '#FFFFFF'], 125);
    playTone('bling');
  });

  const dragOff = { x: 0, y: 0 };
  nodeO.addEventListener('pointerdown', (e) => {
    e.stopPropagation();
    dismissHint();
    if (e.pointerType === 'touch') {
      rigO.squash.kick(-5.5);
      rigO.y.kick(-240);
      rigO.happyUntil = tNow + 1.0;
      spawnSparkles(rigO.x.x, rigO.y.x - 52, 8);
      playTone('boing');
      return;
    }
    rigO.dragging = true;
    nodeO.style.cursor = 'grabbing';
    const pt = clientToSvg(e.clientX, e.clientY);
    dragOff.x = rigO.x.x - pt.x;
    dragOff.y = rigO.y.x - pt.y;
    rigO.squash.kick(4.2);
    spawnSparkles(rigO.x.x, rigO.y.x - 50, 6, ['#FDE047', '#FFFFFF', '#FDA4AF'], 100);
    playTone('pop');
  });

  window.addEventListener('pointermove', (e) => {
    if (!rigO.dragging) return;
    const pt = clientToSvg(e.clientX, e.clientY);
    const nx = Math.max(115, Math.min(620, pt.x + dragOff.x));
    const ny = Math.max(105, Math.min(FLOOR_Y + 8, pt.y + dragOff.y));
    rigO.x.v = (nx - rigO.x.x) * 26;
    rigO.y.v = (ny - rigO.y.x) * 26;
    rigO.x.x = nx;
    rigO.y.x = ny;
  });

  const endDrag = () => {
    if (!rigO.dragging) return;
    rigO.dragging = false;
    nodeO.style.cursor = 'grab';
    rigO.x.target = HOME_O.x;
    rigO.y.target = FLOOR_Y;
    rigO.squash.kick(5.2);
    spawnSparkles(rigO.x.x, rigO.y.x - 50, 7);
    playTone('boing');
  };
  window.addEventListener('pointerup', endDrag);
  window.addEventListener('pointercancel', endDrag);

  let rafId = 0;
  function startLoop() {
    if (rafId || !visible || document.hidden) return;
    lastTs = performance.now();
    rafId = requestAnimationFrame(tick);
  }
  function stopLoop() {
    if (!rafId) return;
    cancelAnimationFrame(rafId);
    rafId = 0;
  }

  const io = new IntersectionObserver((entries) => {
    visible = entries.some((en) => en.isIntersecting);
    if (visible) startLoop();
    else stopLoop();
  }, { threshold: 0.05 });
  io.observe(stage);

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stopLoop();
    else startLoop();
  });

  // ==================== CHOREOGRAPHED 1.15s HERO OPENING ENTRANCE ====================
  if (reducedMotion) {
    restoreFiles(true);
  } else {
    // Prepare clean stage before opening sequence
    rigA.y.snap(HOME_A.y - 36);
    rigA.y.target = HOME_A.y;
    rigA.squash.snap(1.4);
    nodeA.setAttribute('opacity', '0');

    rigO.x.snap(610);
    rigO.y.snap(64);
    rigO.x.target = 610;
    rigO.y.target = 64;
    nodeO.setAttribute('opacity', '0');
    shO.setAttribute('opacity', '0');
    tether.setAttribute('opacity', '0');

    kvTiles.forEach((t) => {
      t.scale.snap(0.01);
      t.el.setAttribute('opacity', '0');
    });
    nfDefs.forEach((d, i) => {
      nfState[i].x.snap(d.bx + 90);
      nfState[i].s.snap(0.2);
      d.el.setAttribute('opacity', '0');
    });

    // Beat 1 (120ms): 小A glides gracefully onto stage
    window.setTimeout(() => {
      nodeA.setAttribute('opacity', '1');
      rigA.squash.kick(-3.2);
      spawnRing(HOME_A.x, FLOOR_Y - 56, '#34d399');
      spawnSparkles(HOME_A.x, FLOOR_Y - 64, 6, ['#A7F3D0', '#34D399', '#FFFFFF'], 90);
    }, 120);

    // Beat 2 (200ms..400ms): 4 KV glass crystals light up sequentially bottom -> top
    [3, 2, 1, 0].forEach((idx, order) => {
      window.setTimeout(() => {
        const t = kvTiles[idx];
        t.el.setAttribute('opacity', '1');
        t.scale.target = 1;
        t.scale.kick(3.4);
        spawnSparkles(t.bx, t.by, 3, ['#A7F3D0', '#FFFFFF'], 60);
      }, 200 + order * 65);
    });

    // Beat 3 (460ms): 小O swoops in from upper-right sky -> real elastic landing + mesh coral shockwave!
    window.setTimeout(() => {
      if (handoffActive) return;
      nodeO.setAttribute('opacity', '1');
      shO.setAttribute('opacity', '0.5');
      rigO.x.target = HOME_O.x;
      rigO.y.target = HOME_O.y;
      rigO.x.kick(-160);
      rigO.y.kick(220);
      rigO.squash.kick(4.6);
      rigO.happyUntil = tNow + 1.35;
      window.setTimeout(() => {
        if (handoffActive) return;
        spawnPuff(HOME_O.x, FLOOR_Y, 'rgba(255,166,181,0.44)');
        spawnSparkles(HOME_O.x, FLOOR_Y - 40, 9, ['#FDE047', '#FF758F', '#FFFFFF'], 135);
        emitMeshRipple({ nx: 0.72, ny: 0.52, color: 'coral', strength: 18, target: 'hero' });
      }, 240);
    }, 460);

    // Beat 4 (760ms): Floating code noise cards glide smoothly into right orbit + tether illuminates
    window.setTimeout(() => {
      if (!handoffActive) tether.setAttribute('opacity', '0.45');
      nfDefs.forEach((d, i) => {
        window.setTimeout(() => {
          nfState[i].x.target = d.bx;
          nfState[i].s.target = 1;
          d.el.setAttribute('opacity', '1');
        }, i * 55);
      });
    }, 760);
  }

  let lastTs = performance.now();
  function tick(ts: number) {
    rafId = 0;
    if (!visible || document.hidden) return;
    const dt = Math.min(0.032, (ts - lastTs) / 1000);
    lastTs = ts;
    tNow += dt;

    hud.kvPct += (hud.kvTarget - hud.kvPct) * Math.min(1, dt * 8);
    if (kvFill) kvFill.style.width = `${Math.max(3, hud.kvPct).toFixed(1)}%`;
    if (kvVal) {
      kvVal.textContent = hud.kvTarget === 0
        ? `${hud.kvPct.toFixed(1)}% COLD!`
        : `${hud.kvPct.toFixed(1)}% WARM`;
    }

    if (hud.billActive) {
      const prev = hud.billVal;
      hud.billVal += (hud.billTarget - hud.billVal) * Math.min(1, dt * 2.1);
      hud.billTok += (hud.billTokTarget - hud.billTok) * Math.min(1, dt * 2.1);
      billNum.textContent = `+$${hud.billVal.toFixed(2)}`;
      billSub.textContent = `${Math.round(hud.billTok)}${cfg.billSubSuffix}`;
      hud.dollarCd -= dt;
      if (hud.dollarCd <= 0 && hud.billVal < hud.billTarget - 0.08) {
        hud.dollarCd = 0.17;
        spawnDollar(560, 128);
      }
      hud.tickCd -= dt;
      if (hud.tickCd <= 0 && hud.billVal - prev > 0.015) {
        hud.tickCd = 0.12;
        playTone('tick');
      }
    }

    if (!reducedMotion) {
      if (mode !== 'break' && !rigO.dragging && !handoffActive) {
        idleHopCd -= dt;
        if (idleHopCd <= 0) {
          idleHopCd = 3.4 + Math.random() * 2.2;
          rigO.y.kick(-260 - Math.random() * 70);
          rigO.squash.kick(4.2);
          spawnPuff(rigO.x.x, FLOOR_Y, 'rgba(255,166,181,0.28)');
          spawnSparkles(rigO.x.x, rigO.y.x - 86, 3, ['#FDE047', '#FFFFFF', '#FDA4AF'], 75);
          emitMeshRipple({ nx: 0.72, ny: 0.56, color: 'coral', strength: 10, target: 'hero' });
        }
      }
      if (mode === 'break' && stage!.classList.contains('broken')) {
        rigA.x.target = HOME_A.x + Math.sin(tNow * 36) * 3.2;
        if (Math.sin(tNow * 8.5) > 0.94 && rigO.y.x > FLOOR_Y - 6) {
          rigO.y.kick(-145);
          rigO.squash.kick(2.8);
        }
      }
      ambientCd -= dt;
      if (ambientCd <= 0) {
        ambientCd = 0.85 + Math.random() * 0.8;
        if (mode === 'break') {
          spawnSparkles(rigA.x.x + (Math.random() - 0.5) * 76, rigA.y.x - 80, 1, ['#7dd3fc', '#e0f2fe'], 34);
        } else if (Math.random() > 0.45) {
          spawnSparkles(72 + (Math.random() - 0.5) * 38, 278 + (Math.random() - 0.5) * 72, 1, ['#A7F3D0', '#FDE047', '#FFFFFF'], 36);
        } else {
          spawnSparkles(rigO.x.x + (Math.random() - 0.5) * 60, rigO.y.x - 80, 1, ['#FDE047', '#FDA4AF', '#FFFFFF'], 42);
        }
      }
    }

    const breatheA = reducedMotion ? 0 : Math.sin(tNow * 2.4) * 0.017;
    const breatheO = reducedMotion ? 0 : Math.sin(tNow * 3.1 + 0.7) * 0.02;

    rigA.x.step(dt);
    rigA.y.step(dt);
    rigA.squash.step(dt);
    rigA.rot.step(dt);
    if (!rigO.dragging) {
      rigO.x.step(dt);
      rigO.y.step(dt);
    }
    rigO.squash.step(dt);
    rigO.rot.step(dt);

    const inAirO = rigO.y.x < FLOOR_Y - 12;
    if (rigO.wasInAir && !inAirO && rigO.y.v > 65) {
      const impact = Math.min(8.2, rigO.y.v * 0.015);
      rigO.squash.kick(-impact);
      spawnPuff(rigO.x.x, FLOOR_Y, 'rgba(255,255,255,0.34)');
      spawnSparkles(rigO.x.x, FLOOR_Y - 10, 4, ['#FDE047', '#FFFFFF'], 85);
      if (impact > 4.2) playTone('pop');
    }
    rigO.wasInAir = inAirO;

    const velStretchO = Math.max(-0.14, Math.min(0.18, -rigO.y.v * 0.00032));
    const sqO = Math.max(-0.22, Math.min(0.24, rigO.squash.x * 0.055 + velStretchO + breatheO));
    const sxO = 1 / Math.sqrt(1 + sqO);
    const syO = Math.sqrt(1 + sqO);

    const sqA = Math.max(-0.18, Math.min(0.2, rigA.squash.x * 0.045 + breatheA));
    const sxA = 1 / Math.sqrt(1 + sqA);
    const syA = Math.sqrt(1 + sqA);

    const tiltO = Math.max(-20, Math.min(20, rigO.rot.x + rigO.x.v * 0.026));
    const tiltA = Math.max(-10, Math.min(10, rigA.rot.x + rigA.x.v * 0.014));

    const mSvg = clientToSvg(pointer.x, pointer.y);
    const lookAx = mode === 'break' ? 0 : Math.max(-1, Math.min(1, (mSvg.x - rigA.x.x) / 260));
    const lookAy = mode === 'break' ? 0 : Math.max(-1, Math.min(1, (mSvg.y - (rigA.y.x - 56)) / 210));
    const lookOx = Math.max(-1, Math.min(1, (mSvg.x - rigO.x.x) / 240));
    const lookOy = Math.max(-1, Math.min(1, (mSvg.y - (rigO.y.x - 50)) / 200));

    rigA.faceX.target = lookAx * 6 - rigA.x.v * 0.01;
    rigA.faceY.target = handoffGazeY ? 7.5 : lookAy * 4.5 - rigA.y.v * 0.01;
    rigA.faceX.step(dt);
    rigA.faceY.step(dt);

    rigO.faceX.target = lookOx * 8.5 - rigO.x.v * 0.015;
    rigO.faceY.target = lookOy * 6.5 - rigO.y.v * 0.015;
    rigO.faceX.step(dt);
    rigO.faceY.step(dt);

    rigO.ahogeRot.target = -rigO.x.v * 0.06 + (reducedMotion ? 0 : Math.sin(tNow * 5.2) * 9);
    rigO.ahogeRot.step(dt);

    [rigA, rigO].forEach((r) => {
      r.blinkTimer -= dt;
      if (r.blinkTimer <= 0) r.blinkTimer = 2.4 + Math.random() * 2.8;
      r.blinkVal = !reducedMotion && r.blinkTimer < 0.11 ? 0.12 : 1;
    });

    nodeA.setAttribute('transform', `translate(${rigA.x.x.toFixed(1)}, ${rigA.y.x.toFixed(1)}) rotate(${tiltA.toFixed(2)}) scale(${sxA.toFixed(3)}, ${syA.toFixed(3)})`);
    auraA.setAttribute('cx', rigA.x.x.toFixed(1));
    auraA.setAttribute('cy', (rigA.y.x - 56).toFixed(1));
    spotA.setAttribute('cx', rigA.x.x.toFixed(1));
    spotO.setAttribute('cx', rigO.x.x.toFixed(1));
    faceA.setAttribute('transform', `translate(${rigA.faceX.x.toFixed(1)}, ${rigA.faceY.x.toFixed(1)})`);
    eyesANorm.setAttribute('transform', `translate(0, -52) scale(1, ${rigA.blinkVal}) translate(0, 52)`);

    nodeO.setAttribute('transform', `translate(${rigO.x.x.toFixed(1)}, ${rigO.y.x.toFixed(1)}) rotate(${tiltO.toFixed(2)}) scale(${sxO.toFixed(3)}, ${syO.toFixed(3)})`);
    oAnchor?.setAttribute('cx', rigO.x.x.toFixed(1));
    oAnchor?.setAttribute('cy', (rigO.y.x - 52).toFixed(1));
    faceO.setAttribute('transform', `translate(${rigO.faceX.x.toFixed(1)}, ${rigO.faceY.x.toFixed(1)})`);
    ahogeO.setAttribute('transform', `rotate(${rigO.ahogeRot.x.toFixed(1)}, 2, -96)`);
    eyesONorm.setAttribute('transform', `translate(0, -54) scale(1, ${rigO.blinkVal}) translate(0, 54)`);

    const aConfused = mode === 'break' && stage!.classList.contains('broken');
    const aHappy = !aConfused && tNow < rigA.happyUntil;
    eyesANorm.setAttribute('opacity', !aConfused && !aHappy ? '1' : '0');
    eyesAHappy.setAttribute('opacity', aHappy ? '1' : '0');
    eyesAConfused.setAttribute('opacity', aConfused ? '1' : '0');
    if (aConfused) amnesia.setAttribute('transform', `translate(0, ${(Math.sin(tNow * 4) * 3.5).toFixed(1)})`);

    const oHappy = tNow < rigO.happyUntil;
    eyesONorm.setAttribute('opacity', !oHappy ? '1' : '0');
    eyesOHappy.setAttribute('opacity', oHappy ? '1' : '0');

    kvTiles.forEach((t, i) => {
      t.x.step(dt);
      t.y.step(dt);
      t.scale.step(dt);
      const wave = mode === 'break' || reducedMotion ? 0 : Math.sin(tNow * 2.6 + (3 - i) * 0.65);
      const sc = Math.max(0.01, t.scale.x * (1 + 0.03 * wave));
      t.el.setAttribute('transform', `translate(${t.x.x.toFixed(1)}, ${(t.y.x + wave * 2.4).toFixed(1)}) scale(${sc.toFixed(3)})`);
    });
    kvBonus.x.step(dt);
    kvBonus.y.step(dt);
    kvBonus.scale.step(dt);
    if (kvBonus.scale.x > 0.02) {
      const bBob = reducedMotion ? 0 : Math.sin(tNow * 3.0) * 2.2;
      kvBonus.el.setAttribute('transform', `translate(${kvBonus.x.x.toFixed(1)}, ${(kvBonus.y.x + bBob).toFixed(1)}) scale(${kvBonus.scale.x.toFixed(3)})`);
    }
    kvLink.setAttribute('stroke-dashoffset', (-tNow * 22).toFixed(1));

    const altA = Math.max(0, FLOOR_Y - rigA.y.x);
    const sA = Math.max(0.45, (1 - altA / 290) * sxA);
    shA.setAttribute('cx', rigA.x.x.toFixed(1));
    shA.setAttribute('rx', (58 * sA).toFixed(1));
    shA.setAttribute('opacity', (0.55 * sA).toFixed(2));

    const altO = Math.max(0, FLOOR_Y - rigO.y.x);
    const sO = Math.max(0.35, (1 - altO / 270) * sxO);
    shO.setAttribute('cx', rigO.x.x.toFixed(1));
    shO.setAttribute('rx', (48 * sO).toFixed(1));
    if (!handoffActive) shO.setAttribute('opacity', (0.55 * sO).toFixed(2));

    const ax = rigA.x.x + 54;
    const ay = rigA.y.x - 50;
    const ox = rigO.x.x - 42;
    const oy = rigO.y.x - 50;
    const mx = (ax + ox) / 2;
    const my = (ay + oy) / 2 + Math.min(40, Math.hypot(ox - ax, oy - ay) * 0.14);
    tether.setAttribute('d', `M${ax.toFixed(1)} ${ay.toFixed(1)} Q${mx.toFixed(1)} ${my.toFixed(1)} ${ox.toFixed(1)} ${oy.toFixed(1)}`);
    tether.setAttribute('stroke-dashoffset', (-tNow * 30).toFixed(1));
    tether.setAttribute('stroke', mode === 'break' ? 'var(--kv-cold)' : 'var(--mint)');

    mini1.x.step(dt);
    mini1.y.step(dt);
    mini1.scale.step(dt);
    mini2.x.step(dt);
    mini2.y.step(dt);
    mini2.scale.step(dt);
    const m1s = Math.max(0, mini1.scale.x);
    const m2s = Math.max(0, mini2.scale.x);
    mini1El.setAttribute('opacity', m1s > 0.03 ? '1' : '0');
    mini2El.setAttribute('opacity', m2s > 0.03 ? '1' : '0');
    mini1El.setAttribute('transform', `translate(${(mini1.x.x + Math.sin(tNow * 7) * 7).toFixed(1)}, ${(mini1.y.x + Math.cos(tNow * 7) * 7).toFixed(1)}) scale(${m1s.toFixed(3)})`);
    mini2El.setAttribute('transform', `translate(${(mini2.x.x + Math.cos(tNow * 6.5) * 8).toFixed(1)}, ${(mini2.y.x + Math.sin(tNow * 6.5) * 8).toFixed(1)}) scale(${m2s.toFixed(3)})`);

    capRig.x.step(dt);
    capRig.y.step(dt);
    capRig.scale.step(dt);
    const cs = Math.max(0, capRig.scale.x);
    capEl.setAttribute('opacity', cs > 0.03 ? '1' : '0');
    capEl.setAttribute('transform', `translate(${capRig.x.x.toFixed(1)}, ${(capRig.y.x + Math.sin(tNow * 4) * 4).toFixed(1)}) scale(${cs.toFixed(3)})`);

    nfDefs.forEach((d, i) => {
      const fs = nfState[i];
      fs.x.step(dt);
      fs.y.step(dt);
      fs.s.step(dt);
      const bob = fs.eaten || reducedMotion ? 0 : Math.sin(tNow * 2.1 + d.phase) * 4.5;
      const rot = d.rot + (reducedMotion ? 0 : Math.sin(tNow * 1.4 + d.phase) * 1.6);
      d.el.setAttribute('transform', `translate(${fs.x.x.toFixed(1)}, ${(fs.y.x + bob).toFixed(1)}) rotate(${rot.toFixed(1)}) scale(${Math.max(0.05, fs.s.x).toFixed(3)})`);
    });

    fxCtx!.clearRect(0, 0, FXW, FXH);
    for (let i = particles.length - 1; i >= 0; i--) {
      const p = particles[i];
      p.life += dt;
      if (p.life >= p.maxLife) {
        particles.splice(i, 1);
        continue;
      }
      const u = p.life / p.maxLife;
      const alpha = Math.sin((1 - u) * Math.PI * 0.5);

      if (p.kind === 'ring') {
        const r = (p.r || 10) + ((p.maxR || 70) - (p.r || 10)) * (1 - Math.pow(1 - u, 3));
        fxCtx!.save();
        fxCtx!.strokeStyle = p.color;
        fxCtx!.globalAlpha = (1 - u) * 0.72;
        fxCtx!.lineWidth = 2.4 * (1 - u) + 0.5;
        fxCtx!.beginPath();
        fxCtx!.arc(p.x, p.y, r, 0, Math.PI * 2);
        fxCtx!.stroke();
        fxCtx!.restore();
      } else if (p.kind === 'puff') {
        p.x += (p.vx || 0) * dt;
        p.y += (p.vy || 0) * dt;
        p.vx = (p.vx || 0) * 0.94;
        fxCtx!.save();
        fxCtx!.fillStyle = p.color;
        fxCtx!.globalAlpha = (1 - u) * 0.62;
        fxCtx!.beginPath();
        fxCtx!.arc(p.x, p.y, (p.size || 5) * (0.7 + u * 0.9), 0, Math.PI * 2);
        fxCtx!.fill();
        fxCtx!.restore();
      } else if (p.kind === 'dollar') {
        p.x += (p.vx || 0) * dt;
        p.y += (p.vy || 0) * dt;
        p.vx = (p.vx || 0) * 0.96;
        fxCtx!.save();
        fxCtx!.globalAlpha = Math.max(0, 1 - u * u);
        fxCtx!.font = `800 ${Math.round(p.size || 13)}px monospace`;
        fxCtx!.fillStyle = p.color;
        fxCtx!.shadowColor = '#e11d48';
        fxCtx!.shadowBlur = 9;
        fxCtx!.fillText(p.text || '-$', p.x, p.y);
        fxCtx!.restore();
      } else if (p.kind === 'shard') {
        p.vy = (p.vy || 0) + 600 * dt;
        p.x += (p.vx || 0) * dt;
        p.y += p.vy * dt;
        p.rot = (p.rot || 0) + (p.vrot || 0) * dt;
        if (p.floorY && p.y > p.floorY) {
          p.y = p.floorY;
          p.vy *= -0.42;
          p.vx = (p.vx || 0) * 0.76;
        }
        const sz = p.size || 6;
        fxCtx!.save();
        fxCtx!.translate(p.x, p.y);
        fxCtx!.rotate(p.rot);
        fxCtx!.globalAlpha = Math.max(0, 1 - u * u);
        fxCtx!.fillStyle = p.color;
        fxCtx!.shadowColor = p.color;
        fxCtx!.shadowBlur = 8;
        fxCtx!.beginPath();
        fxCtx!.moveTo(0, -sz);
        fxCtx!.lineTo(sz * 0.85, sz * 0.4);
        fxCtx!.lineTo(-sz * 0.7, sz * 0.8);
        fxCtx!.closePath();
        fxCtx!.fill();
        fxCtx!.restore();
      } else if (p.kind === 'star') {
        p.x += (p.vx || 0) * dt;
        p.y += (p.vy || 0) * dt;
        p.vy = (p.vy || 0) + 140 * dt;
        p.vx = (p.vx || 0) * 0.97;
        p.rot = (p.rot || 0) + (p.vrot || 0) * dt;
        drawStar(fxCtx!, p.x, p.y, (p.size || 6) * (1 - u * 0.45), p.rot, p.color, alpha);
      } else {
        p.x += (p.vx || 0) * dt;
        p.y += (p.vy || 0) * dt;
        p.vy = (p.vy || 0) + 160 * dt;
        fxCtx!.save();
        fxCtx!.fillStyle = p.color;
        fxCtx!.globalAlpha = alpha;
        fxCtx!.shadowColor = p.color;
        fxCtx!.shadowBlur = 7;
        fxCtx!.beginPath();
        fxCtx!.arc(p.x, p.y, (p.size || 5) * 0.35 * (1 - u * 0.4), 0, Math.PI * 2);
        fxCtx!.fill();
        fxCtx!.restore();
      }
    }

    rafId = requestAnimationFrame(tick);
  }
  startLoop();
}
