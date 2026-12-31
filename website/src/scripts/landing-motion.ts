import gsap from 'gsap';
import { ScrollTrigger } from 'gsap/ScrollTrigger';
import { initGravityMesh, emitMeshRipple } from './gravity-mesh';
import { initHeroPhysics } from './hero-physics';
import { initScenesDirector } from './scenes-director';
import { initSingleEntityHandoff, init3DOrbit } from './story-handoff';

gsap.registerPlugin(ScrollTrigger);

interface MatrixNode {
  code: string;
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

function initHeroAtmoBridge() {
  window.addEventListener('ao:hero-atmo', ((e: CustomEvent<{ atmo: string }>) => {
    const atmo = e.detail?.atmo || 'warm';
    const heroEl = document.getElementById('heroSection');
    if (heroEl) heroEl.dataset.atmo = atmo;
  }) as EventListener);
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
  const beamA = document.getElementById('archBeamA');
  const beamO = document.getElementById('archBeamO');

  let currentKey = 'l1';

  const coords: Record<string, [number, number]> = {
    l3: [196, 118],
    l0: [196, 296],
    l1: [410, 276],
    l2: [496, 316],
    gray: [468, 118],
  };

  function updateBeams(key: string, score: number) {
    const pt = coords[key] || coords.l1;
    const trusted = score >= 80;

    // Brain sanctuary anchor (74, 96) -> target
    const dA = `M74 96 Q${Math.round((74 + pt[0]) * 0.5)} ${Math.round((96 + pt[1]) * 0.5 - 26)} ${pt[0]} ${pt[1]}`;
    // Worker launchpad anchor (572, 254) -> target (clean arcs that NEVER cross another node!)
    const ctrlY = key === 'l1' ? 248 : key === 'l2' ? 302 : 178;
    const dO = `M572 254 Q${Math.round((572 + pt[0]) * 0.5 + 14)} ${ctrlY} ${pt[0]} ${pt[1]}`;

    beamA?.setAttribute('d', dA);
    beamO?.setAttribute('d', dO);

    const showA = key === 'l3' || key === 'l0' || (key === 'gray' && !trusted);
    const showO = key === 'l1' || key === 'l2' || key === 'gray';

    beamA?.setAttribute('stroke', key === 'gray' ? '#FBBF24' : 'var(--mint)');
    beamO?.setAttribute('stroke', key === 'gray' ? (trusted ? 'var(--mint)' : '#FBBF24') : 'var(--coral)');
    beamA?.setAttribute('opacity', showA ? '0.88' : '0');
    beamO?.setAttribute('opacity', showO ? '0.88' : '0');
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
    updateBeams(key, score);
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
    const color = trusted ? '#34D399' : '#FBBF24';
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
  initHeroAtmoBridge();
  initGravityMesh('aoHeroMesh', 'hero');
  initGravityMesh('aoClosingMesh', 'closing');
  initHeroPhysics();
  initScenesDirector();
  initSingleEntityHandoff();
  initMatrix();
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
