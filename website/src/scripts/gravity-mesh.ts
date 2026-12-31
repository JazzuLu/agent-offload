// Living 3D-Warped Bipolar Gravity Mesh Canvas
// Renders smooth curved coordinate geometry reacting to 小A (steady mint well),
// 小O (elastic coral shockwaves), cold-switch fracture waves, and pointer curvature.

export interface MeshRippleDetail {
  nx: number; // normalized x [0..1]
  ny: number; // normalized y [0..1]
  color?: 'mint' | 'coral' | 'ice' | 'gold';
  strength?: number;
  target?: 'hero' | 'closing' | 'all';
}

interface Wave {
  x: number;
  y: number;
  r: number;
  maxR: number;
  speed: number;
  amp: number;
  band: number;
  rgb: string;
  alpha: number;
}

const RGB_MAP: Record<string, string> = {
  mint: '52, 211, 153',
  coral: '255, 71, 105',
  ice: '56, 189, 248',
  gold: '253, 224, 71',
};

const LIGHT_RGB_MAP: Record<string, string> = {
  mint: '13, 148, 136',
  coral: '217, 27, 64',
  ice: '2, 132, 199',
  gold: '202, 138, 4',
};

export function emitMeshRipple(detail: MeshRippleDetail) {
  window.dispatchEvent(new CustomEvent('ao:mesh-ripple', { detail }));
}

export function initGravityMesh(canvasId: string, kind: 'hero' | 'closing') {
  const canvas = document.getElementById(canvasId) as HTMLCanvasElement | null;
  if (!canvas) return;
  const ctx = canvas.getContext('2d');
  if (!ctx) return;

  const reducedMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const dpr = Math.min(window.devicePixelRatio || 1, 2);

  let W = 0;
  let H = 0;
  let visible = true;
  let rafId = 0;
  let t = 0;
  let atmo: 'warm' | 'cold' | 'boost' = 'warm';
  let pulseCd = kind === 'hero' ? 2.6 : 3.2;

  const pointer = { x: -9999, y: -9999, active: false };
  const waves: Wave[] = [];

  function resize() {
    const host = canvas!.parentElement;
    if (!host) return;
    const r = host.getBoundingClientRect();
    W = Math.max(1, Math.round(r.width));
    H = Math.max(1, Math.round(r.height));
    canvas!.width = W * dpr;
    canvas!.height = H * dpr;
    ctx!.setTransform(dpr, 0, 0, dpr, 0, 0);
  }
  resize();
  window.addEventListener('resize', resize, { passive: true });

  window.addEventListener(
    'pointermove',
    (e) => {
      const r = canvas!.getBoundingClientRect();
      const lx = e.clientX - r.left;
      const ly = e.clientY - r.top;
      if (lx >= -100 && lx <= W + 100 && ly >= -100 && ly <= H + 100) {
        pointer.x = lx;
        pointer.y = ly;
        pointer.active = true;
      } else {
        pointer.active = false;
      }
    },
    { passive: true },
  );

  window.addEventListener('ao:hero-atmo', ((e: CustomEvent<{ atmo: 'warm' | 'cold' | 'boost' }>) => {
    if (kind !== 'hero') return;
    atmo = e.detail?.atmo || 'warm';
    const color = atmo === 'cold' ? 'ice' : atmo === 'boost' ? 'mint' : 'mint';
    spawnWave(0.68, 0.54, color, atmo === 'cold' ? 22 : 16);
  }) as EventListener);

  window.addEventListener('ao:mesh-ripple', ((e: CustomEvent<MeshRippleDetail>) => {
    const d = e.detail;
    if (!d) return;
    if (d.target && d.target !== 'all' && d.target !== kind) return;
    spawnWave(d.nx, d.ny, d.color || 'coral', d.strength ?? 15);
  }) as EventListener);

  function spawnWave(nx: number, ny: number, color: string, strength = 14) {
    const isLight = document.documentElement.dataset.theme === 'light';
    const map = isLight ? LIGHT_RGB_MAP : RGB_MAP;
    waves.push({
      x: nx * W,
      y: ny * H,
      r: 18,
      maxR: Math.hypot(W, H) * 0.82,
      speed: 240 + strength * 6,
      amp: strength,
      band: 78,
      rgb: map[color] || map.mint,
      alpha: 0.92,
    });
    if (waves.length > 6) waves.shift();
  }

  function displace(gx: number, gy: number) {
    let dx = 0;
    let dy = 0;
    let energy = 0;
    let glowRgb = '';

    // 1. Organic harmonic swell
    if (!reducedMotion) {
      dx += Math.sin(gy * 0.0085 + t * 0.62) * 7.5;
      dy += Math.cos(gx * 0.0075 - t * 0.54) * 7.5;
    }

    // 2. Primary mascot gravitational well
    const wellX = kind === 'hero' ? W * 0.67 : W * 0.5;
    const wellY = kind === 'hero' ? H * 0.52 : H * 0.44;
    const wdx = gx - wellX;
    const wdy = gy - wellY;
    const wDist = Math.hypot(wdx, wdy) || 1;
    const wellR = Math.min(W, H) * (kind === 'hero' ? 0.56 : 0.62);
    if (wDist < wellR) {
      const f = 1 - wDist / wellR;
      const breath = reducedMotion ? 1 : 1 + Math.sin(t * 1.9) * 0.14;
      const pull = f * f * 18 * breath;
      // Subtle radial lensing push-pull around characters
      const waveRing = Math.sin(wDist * 0.026 - t * 1.8) * f * 6.5;
      dx += (wdx / wDist) * (pull * 0.35 + waveRing);
      dy += (wdy / wDist) * (pull * 0.35 + waveRing);
      energy = Math.max(energy, f * 0.42);
    }

    // 3. Propagating physical shockwaves from 小O hops / landings / cold shatters
    for (let i = 0; i < waves.length; i++) {
      const w = waves[i];
      const pdx = gx - w.x;
      const pdy = gy - w.y;
      const pDist = Math.hypot(pdx, pdy) || 1;
      const delta = pDist - w.r;
      if (Math.abs(delta) < w.band * 1.6) {
        const gauss = Math.exp(-(delta * delta) / (2 * (w.band * 0.45) * (w.band * 0.45)));
        const force = gauss * w.amp * w.alpha;
        dx += (pdx / pDist) * force;
        dy += (pdy / pDist) * force;
        const e = gauss * w.alpha * 0.95;
        if (e > energy) {
          energy = e;
          glowRgb = w.rgb;
        }
      }
    }

    // 4. Pointer magnetic curvature
    if (pointer.active && !reducedMotion) {
      const mdx = gx - pointer.x;
      const mdy = gy - pointer.y;
      const mDist = Math.hypot(mdx, mdy) || 1;
      if (mDist < 200) {
        const mf = 1 - mDist / 200;
        const push = mf * mf * 16;
        dx += (mdx / mDist) * push;
        dy += (mdy / mDist) * push;
        energy = Math.max(energy, mf * 0.48);
      }
    }

    return { x: gx + dx, y: gy + dy, energy, glowRgb };
  }

  let lastTs = performance.now();

  function renderFrame(dt: number) {
    t += dt;

    // Gentle ambient sonar pulse from the mascot field
    if (!reducedMotion) {
      pulseCd -= dt;
      if (pulseCd <= 0) {
        pulseCd = kind === 'hero' ? 4.4 : 4.8;
        if (kind === 'hero') {
          spawnWave(0.68, 0.54, atmo === 'cold' ? 'ice' : 'mint', 10);
        } else {
          spawnWave(0.5, 0.42, 'mint', 11);
        }
      }
    }

    for (let i = waves.length - 1; i >= 0; i--) {
      const w = waves[i];
      w.r += w.speed * dt;
      w.alpha *= Math.pow(0.28, dt);
      if (w.alpha < 0.02 || w.r > w.maxR) waves.splice(i, 1);
    }

    ctx!.clearRect(0, 0, W, H);

    const isLight = document.documentElement.dataset.theme === 'light';
    const gap = W < 640 ? 44 : 52;
    const cols = Math.ceil(W / gap) + 3;
    const rows = Math.ceil(H / gap) + 3;
    const offX = -gap;
    const offY = -gap;

    const pts: { x: number; y: number; energy: number; glowRgb: string }[][] = [];
    for (let r = 0; r < rows; r++) {
      const row: { x: number; y: number; energy: number; glowRgb: string }[] = [];
      for (let c = 0; c < cols; c++) {
        row.push(displace(offX + c * gap, offY + r * gap));
      }
      pts.push(row);
    }

    const baseRgb = isLight
      ? atmo === 'cold'
        ? '2, 132, 199'
        : '20, 68, 74'
      : atmo === 'cold'
        ? '56, 189, 248'
        : '94, 178, 214';

    const baseLineAlpha = isLight ? 0.085 : 0.115;

    ctx!.lineWidth = 1;

    // Horizontal warped curves
    for (let r = 0; r < rows; r++) {
      ctx!.beginPath();
      let rowEnergy = 0;
      for (let c = 0; c < cols; c++) {
        const p = pts[r][c];
        if (p.energy > rowEnergy) rowEnergy = p.energy;
        if (c === 0) {
          ctx!.moveTo(p.x, p.y);
        } else {
          const prev = pts[r][c - 1];
          const mx = (prev.x + p.x) * 0.5;
          const my = (prev.y + p.y) * 0.5;
          ctx!.quadraticCurveTo(prev.x, prev.y, mx, my);
        }
      }
      ctx!.strokeStyle = `rgba(${baseRgb}, ${(baseLineAlpha + rowEnergy * 0.16).toFixed(3)})`;
      ctx!.stroke();
    }

    // Vertical warped curves
    for (let c = 0; c < cols; c++) {
      ctx!.beginPath();
      let colEnergy = 0;
      for (let r = 0; r < rows; r++) {
        const p = pts[r][c];
        if (p.energy > colEnergy) colEnergy = p.energy;
        if (r === 0) {
          ctx!.moveTo(p.x, p.y);
        } else {
          const prev = pts[r - 1][c];
          const mx = (prev.x + p.x) * 0.5;
          const my = (prev.y + p.y) * 0.5;
          ctx!.quadraticCurveTo(prev.x, prev.y, mx, my);
        }
      }
      ctx!.strokeStyle = `rgba(${baseRgb}, ${(baseLineAlpha + colEnergy * 0.16).toFixed(3)})`;
      ctx!.stroke();
    }

    // Luminous intersection starlight nodes
    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const p = pts[r][c];
        if (p.energy < 0.08) continue;
        const rgb = p.glowRgb || (isLight ? LIGHT_RGB_MAP.mint : RGB_MAP.mint);
        const rad = 1.2 + p.energy * 1.9;
        ctx!.fillStyle = `rgba(${rgb}, ${(0.18 + p.energy * 0.72).toFixed(3)})`;
        ctx!.beginPath();
        ctx!.arc(p.x, p.y, rad, 0, Math.PI * 2);
        ctx!.fill();
      }
    }

    // Soft radial vignette mask so mesh focuses cleanly around the stage and fades into bg
    const bgHex = isLight ? '245, 244, 239' : '6, 8, 13';
    const focusX = kind === 'hero' ? W * 0.68 : W * 0.5;
    const focusY = kind === 'hero' ? H * 0.52 : H * 0.45;
    const radOuter = Math.max(W, H) * 0.78;
    const vig = ctx!.createRadialGradient(focusX, focusY, radOuter * 0.18, focusX, focusY, radOuter);
    vig.addColorStop(0, `rgba(${bgHex}, 0)`);
    vig.addColorStop(0.68, `rgba(${bgHex}, ${kind === 'hero' ? 0.35 : 0.42})`);
    vig.addColorStop(1, `rgba(${bgHex}, 0.96)`);
    ctx!.fillStyle = vig;
    ctx!.fillRect(0, 0, W, H);
  }

  function tick(ts: number) {
    rafId = 0;
    if (!visible || document.hidden) return;
    const dt = Math.min(0.032, (ts - lastTs) / 1000);
    lastTs = ts;
    renderFrame(dt);
    if (!reducedMotion) {
      rafId = requestAnimationFrame(tick);
    }
  }

  function start() {
    if (rafId || !visible || document.hidden) return;
    lastTs = performance.now();
    if (reducedMotion) {
      renderFrame(0);
    } else {
      rafId = requestAnimationFrame(tick);
    }
  }

  function stop() {
    if (!rafId) return;
    cancelAnimationFrame(rafId);
    rafId = 0;
  }

  const io = new IntersectionObserver(
    (entries) => {
      visible = entries.some((en) => en.isIntersecting);
      if (visible) start();
      else stop();
    },
    { threshold: 0.02 },
  );
  io.observe(canvas);

  document.addEventListener('visibilitychange', () => {
    if (document.hidden) stop();
    else start();
  });

  // Also redraw static frame on theme toggle when reducedMotion is active
  const mo = new MutationObserver(() => {
    if (reducedMotion) renderFrame(0);
  });
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

  start();
}
