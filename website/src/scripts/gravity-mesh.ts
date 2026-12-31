// Living 3D-Warped Bipolar Gravity Mesh Canvas (Competition-Grade Volumetric Edition)
// Renders luminous curved coordinate spacetime reacting to 小A (steady mint well),
// 小O (elastic coral shockwaves), volumetric studio bloom, cold-switch fractures, and cursor lensing.

export interface MeshRippleDetail {
  nx: number;
  ny: number;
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
  mint: '74, 216, 168',
  coral: '255, 79, 115',
  ice: '86, 194, 255',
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
  let pulseCd = kind === 'hero' ? 3.8 : 4.2;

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
    spawnWave(0.68, 0.5, atmo === 'cold' ? 'ice' : 'mint', atmo === 'cold' ? 24 : 16);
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
      maxR: Math.hypot(W, H) * 0.85,
      speed: 255 + strength * 6,
      amp: strength,
      band: 82,
      rgb: map[color] || map.mint,
      alpha: 0.96,
    });
    if (waves.length > 6) waves.shift();
  }

  function displace(gx: number, gy: number) {
    let dx = 0;
    let dy = 0;
    let energy = 0;
    let glowRgb = '';

    if (!reducedMotion) {
      dx += Math.sin(gy * 0.0085 + t * 0.65) * 8;
      dy += Math.cos(gx * 0.0075 - t * 0.55) * 8;
    }

    // Primary mascot gravitational well (vertically centered at 50% H for Hero!)
    const wellX = kind === 'hero' ? W * 0.67 : W * 0.5;
    const wellY = kind === 'hero' ? H * 0.5 : H * 0.44;
    const wdx = gx - wellX;
    const wdy = gy - wellY;
    const wDist = Math.hypot(wdx, wdy) || 1;
    const wellR = Math.min(W, H) * (kind === 'hero' ? 0.62 : 0.64);
    if (wDist < wellR) {
      const f = 1 - wDist / wellR;
      const breath = reducedMotion ? 1 : 1 + Math.sin(t * 1.85) * 0.14;
      const pull = f * f * 20 * breath;
      const waveRing = Math.sin(wDist * 0.025 - t * 1.75) * f * 7.2;
      dx += (wdx / wDist) * (pull * 0.36 + waveRing);
      dy += (wdy / wDist) * (pull * 0.36 + waveRing);
      energy = Math.max(energy, f * 0.54);
    }

    for (let i = 0; i < waves.length; i++) {
      const w = waves[i];
      const pdx = gx - w.x;
      const pdy = gy - w.y;
      const pDist = Math.hypot(pdx, pdy) || 1;
      const delta = pDist - w.r;
      if (Math.abs(delta) < w.band * 1.65) {
        const gauss = Math.exp(-(delta * delta) / (2 * (w.band * 0.45) * (w.band * 0.45)));
        const force = gauss * w.amp * w.alpha;
        dx += (pdx / pDist) * force;
        dy += (pdy / pDist) * force;
        const e = gauss * w.alpha;
        if (e > energy) {
          energy = e;
          glowRgb = w.rgb;
        }
      }
    }

    if (pointer.active && !reducedMotion) {
      const mdx = gx - pointer.x;
      const mdy = gy - pointer.y;
      const mDist = Math.hypot(mdx, mdy) || 1;
      if (mDist < 210) {
        const mf = 1 - mDist / 210;
        const push = mf * mf * 17;
        dx += (mdx / mDist) * push;
        dy += (mdy / mDist) * push;
        energy = Math.max(energy, mf * 0.52);
      }
    }

    return { x: gx + dx, y: gy + dy, energy, glowRgb };
  }

  let lastTs = performance.now();

  function renderFrame(dt: number) {
    t += dt;

    if (!reducedMotion) {
      pulseCd -= dt;
      if (pulseCd <= 0) {
        pulseCd = kind === 'hero' ? 4.6 : 4.8;
        spawnWave(kind === 'hero' ? 0.67 : 0.5, kind === 'hero' ? 0.5 : 0.42, atmo === 'cold' ? 'ice' : 'mint', 11);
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

    // Volumetric Bipolar Studio Bloom behind the stage (gives rich Kalino-level atmosphere!)
    const focusX = kind === 'hero' ? W * 0.67 : W * 0.5;
    const focusY = kind === 'hero' ? H * 0.5 : H * 0.44;
    if (!isLight) {
      const b1 = ctx!.createRadialGradient(focusX - W * 0.04, focusY, 10, focusX - W * 0.04, focusY, Math.min(W, H) * 0.55);
      if (atmo === 'cold') {
        b1.addColorStop(0, 'rgba(56, 189, 248, 0.22)');
        b1.addColorStop(0.55, 'rgba(30, 64, 175, 0.08)');
      } else {
        b1.addColorStop(0, 'rgba(52, 211, 153, 0.16)');
        b1.addColorStop(0.45, 'rgba(56, 189, 248, 0.09)');
      }
      b1.addColorStop(1, 'rgba(6, 8, 13, 0)');
      ctx!.fillStyle = b1;
      ctx!.fillRect(0, 0, W, H);

      if (kind === 'hero') {
        const b2 = ctx!.createRadialGradient(focusX + W * 0.1, focusY + 24, 10, focusX + W * 0.1, focusY + 24, Math.min(W, H) * 0.36);
        b2.addColorStop(0, 'rgba(255, 79, 115, 0.13)');
        b2.addColorStop(1, 'rgba(6, 8, 13, 0)');
        ctx!.fillStyle = b2;
        ctx!.fillRect(0, 0, W, H);
      }
    }

    const gap = W < 640 ? 44 : 50;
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
        : '20, 78, 84'
      : atmo === 'cold'
        ? '86, 194, 255'
        : '104, 192, 232';

    const baseLineAlpha = isLight ? 0.08 : 0.125;
    ctx!.lineWidth = 1;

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
      ctx!.strokeStyle = `rgba(${baseRgb}, ${(baseLineAlpha + rowEnergy * 0.22).toFixed(3)})`;
      ctx!.stroke();
    }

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
      ctx!.strokeStyle = `rgba(${baseRgb}, ${(baseLineAlpha + colEnergy * 0.22).toFixed(3)})`;
      ctx!.stroke();
    }

    for (let r = 0; r < rows; r++) {
      for (let c = 0; c < cols; c++) {
        const p = pts[r][c];
        if (p.energy < 0.08) continue;
        const rgb = p.glowRgb || (isLight ? LIGHT_RGB_MAP.mint : RGB_MAP.mint);
        const rad = 1.25 + p.energy * 2.1;
        ctx!.fillStyle = `rgba(${rgb}, ${(0.22 + p.energy * 0.72).toFixed(3)})`;
        ctx!.beginPath();
        ctx!.arc(p.x, p.y, rad, 0, Math.PI * 2);
        ctx!.fill();
      }
    }

    // Smooth radial vignette so left headline stays crisp while right duo gleams
    const bgHex = isLight ? '245, 244, 239' : '6, 8, 13';
    const radOuter = Math.max(W, H) * 0.76;
    const vig = ctx!.createRadialGradient(focusX, focusY, radOuter * 0.22, focusX, focusY, radOuter);
    vig.addColorStop(0, `rgba(${bgHex}, 0)`);
    vig.addColorStop(0.66, `rgba(${bgHex}, ${kind === 'hero' ? 0.42 : 0.46})`);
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
    if (!reducedMotion) rafId = requestAnimationFrame(tick);
  }

  function start() {
    if (rafId || !visible || document.hidden) return;
    lastTs = performance.now();
    if (reducedMotion) renderFrame(0);
    else rafId = requestAnimationFrame(tick);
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

  const mo = new MutationObserver(() => {
    if (reducedMotion) renderFrame(0);
  });
  mo.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme'] });

  // Trigger dramatic opening pulse on Hero boot
  if (kind === 'hero' && !reducedMotion) {
    window.setTimeout(() => spawnWave(0.67, 0.5, 'mint', 18), 60);
  }

  start();
}
