(() => {
  const reduceMotion = window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const root = document.documentElement;
  const repo = document.body.dataset.repo || 'Antruly/AnLangCode';

  /* ---------- header & mobile nav ---------- */
  const header = document.querySelector('.site-header');
  const menuButton = document.querySelector('#menu-toggle');
  const nav = document.querySelector('#site-nav');
  const setHeader = () => header && header.classList.toggle('is-scrolled', window.scrollY > 12);
  setHeader();
  window.addEventListener('scroll', setHeader, { passive: true });
  if (menuButton && nav) {
    menuButton.addEventListener('click', () => {
      const open = nav.classList.toggle('is-open');
      menuButton.setAttribute('aria-expanded', String(open));
    });
    nav.addEventListener('click', (e) => {
      if (e.target.closest('a')) {
        nav.classList.remove('is-open');
        menuButton.setAttribute('aria-expanded', 'false');
      }
    });
  }

  /* ---------- bilingual toggle (zh-CN default, data-en holds English HTML) ---------- */
  const langButton = document.querySelector('#lang-toggle');
  const i18nNodes = Array.from(document.querySelectorAll('[data-en]'));
  i18nNodes.forEach((el) => { el.dataset.zh = el.innerHTML; });
  const applyLang = (lang) => {
    root.lang = lang === 'en' ? 'en' : 'zh-CN';
    document.querySelectorAll('[data-en]').forEach((el) => {
      el.innerHTML = lang === 'en' ? el.dataset.en : el.dataset.zh;
    });
    document.querySelectorAll('[data-en-label]').forEach((el) => {
      const zh = el.dataset.zhLabel || (el.dataset.zhLabel = el.getAttribute('aria-label') || '');
      el.setAttribute('aria-label', lang === 'en' ? el.dataset.enLabel : zh);
    });
    if (langButton) {
      langButton.textContent = lang === 'en' ? '中文' : 'EN';
      langButton.setAttribute('aria-label', lang === 'en' ? '切换到中文' : 'Switch to English');
    }
    try { localStorage.setItem('anlang-site-lang', lang); } catch (_) {}
  };
  let savedLang = 'zh';
  try { savedLang = localStorage.getItem('anlang-site-lang') || 'zh'; } catch (_) {}
  applyLang(savedLang);
  if (langButton) {
    langButton.addEventListener('click', () => {
      applyLang(root.lang === 'en' ? 'zh' : 'en');
      requestAnimationFrame(observeReveals);
    });
  }

  /* ---------- reveal on scroll ---------- */
  let revealObserver = null;
  function observeReveals() {
    const items = document.querySelectorAll('.reveal:not(.is-visible)');
    if (!('IntersectionObserver' in window) || reduceMotion) {
      items.forEach((item) => item.classList.add('is-visible'));
      return;
    }
    if (!revealObserver) {
      revealObserver = new IntersectionObserver((entries) => {
        entries.forEach((entry) => {
          if (entry.isIntersecting) {
            entry.target.classList.add('is-visible');
            revealObserver.unobserve(entry.target);
          }
        });
      }, { threshold: 0.12, rootMargin: '0px 0px -40px' });
    }
    items.forEach((item) => revealObserver.observe(item));
  }
  observeReveals();

  /* ---------- animated counters ---------- */
  const animateNumber = (el) => {
    if (el.dataset.animated === 'true') return;
    el.dataset.animated = 'true';
    const target = Number(el.dataset.count || 0);
    const suffix = el.dataset.suffix || '';
    const decimals = String(el.dataset.count || '').includes('.') ? 1 : 0;
    const duration = reduceMotion ? 0 : 1100;
    const start = performance.now();
    const tick = (now) => {
      const p = duration === 0 ? 1 : Math.min((now - start) / duration, 1);
      const eased = 1 - Math.pow(1 - p, 3);
      el.textContent = `${(target * eased).toFixed(decimals)}${suffix}`;
      if (p < 1) requestAnimationFrame(tick);
    };
    requestAnimationFrame(tick);
  };
  const counters = document.querySelectorAll('[data-count]');
  if ('IntersectionObserver' in window && !reduceMotion) {
    const co = new IntersectionObserver((entries) => {
      entries.forEach((entry) => {
        if (entry.isIntersecting) { animateNumber(entry.target); co.unobserve(entry.target); }
      });
    }, { threshold: 0.5 });
    counters.forEach((c) => co.observe(c));
  } else {
    counters.forEach(animateNumber);
  }

  /* ---------- GitHub stars (never fabricated) ---------- */
  const stars = document.querySelectorAll('[data-star-count]');
  if (stars.length) {
    fetch(`https://api.github.com/repos/${repo}`, { headers: { Accept: 'application/vnd.github+json' } })
      .then((r) => { if (!r.ok) throw new Error(`GitHub API ${r.status}`); return r.json(); })
      .then((data) => {
        if (typeof data.stargazers_count !== 'number') return;
        const v = data.stargazers_count >= 1000 ? `${(data.stargazers_count / 1000).toFixed(1)}k` : String(data.stargazers_count);
        stars.forEach((s) => { s.textContent = v; });
      })
      .catch(() => {});
  }

  /* ---------- 3D code ring carousel ---------- */
  const stage = document.getElementById('code-stage');
  if (stage) {
    const ring = stage.querySelector('.code-ring');
    const slides = Array.from(stage.querySelectorAll('.code-slide'));
    const tabs = Array.from(document.querySelectorAll('.sample-tab[data-slide]'));
    const step = 360 / slides.length;
    let current = Math.max(0, slides.findIndex((s) => s.classList.contains('is-active')));
    let timer = null;
    let playing = !reduceMotion;

    slides.forEach((slide, i) => {
      slide.style.setProperty('--i', String(i));
      slide.style.setProperty('--step', `${step}deg`);
    });

    const show = (index) => {
      const n = slides.length;
      current = ((index % n) + n) % n;
      ring.style.setProperty('--ring-rot', `${-current * step}deg`);
      slides.forEach((slide, i) => {
        const active = i === current;
        const adjacent = (i === current + 1) % n || (i === current - 1 + n) % n;
        slide.classList.toggle('is-active', active);
        slide.classList.toggle('is-adjacent', !active && adjacent);
        slide.setAttribute('aria-hidden', active ? 'false' : 'true');
      });
      tabs.forEach((tab) => {
        const active = Number(tab.dataset.slide) === current;
        tab.classList.toggle('is-active', active);
        tab.setAttribute('aria-selected', String(active));
      });
    };

    const startTimer = () => {
      stopTimer();
      if (!playing || reduceMotion) return;
      timer = setInterval(() => show(current + 1), 5200);
    };
    const stopTimer = () => { if (timer) { clearInterval(timer); timer = null; } };

    tabs.forEach((tab) => tab.addEventListener('click', () => { show(Number(tab.dataset.slide)); startTimer(); }));
    const prev = document.getElementById('prev-page');
    const next = document.getElementById('next-page');
    if (prev) prev.addEventListener('click', () => { show(current - 1); startTimer(); });
    if (next) next.addEventListener('click', () => { show(current + 1); startTimer(); });
    stage.addEventListener('keydown', (e) => {
      if (e.key === 'ArrowLeft') { show(current - 1); startTimer(); }
      if (e.key === 'ArrowRight') { show(current + 1); startTimer(); }
    });
    stage.addEventListener('pointerenter', stopTimer);
    stage.addEventListener('pointerleave', startTimer);
    stage.addEventListener('focusin', stopTimer);
    stage.addEventListener('focusout', startTimer);

    const cycle = document.getElementById('toggle-cycle');
    if (cycle) {
      const icon = cycle.querySelector('use');
      const sync = () => {
        cycle.setAttribute('aria-pressed', String(playing));
        if (icon) icon.setAttribute('href', playing ? '#i-pause' : '#i-play');
      };
      sync();
      cycle.addEventListener('click', () => {
        playing = !playing;
        sync();
        if (playing) startTimer(); else stopTimer();
      });
    }

    const copyBtn = document.getElementById('copy-code');
    if (copyBtn) {
      copyBtn.addEventListener('click', async () => {
        const active = slides[current];
        const code = active ? active.querySelector('pre.code') : null;
        if (!code) return;
        try {
          await navigator.clipboard.writeText(code.innerText.replace(/^\s*\d+\s?/gm, ''));
          const label = copyBtn.querySelector('span');
          if (label) {
            const old = label.textContent;
            label.textContent = root.lang === 'en' ? 'Copied' : '已复制';
            copyBtn.classList.add('copy-ok');
            setTimeout(() => { label.textContent = old; copyBtn.classList.remove('copy-ok'); }, 1600);
          }
        } catch (_) {}
      });
    }

    show(current);
    startTimer();
  }

  /* ---------- generic copy buttons ---------- */
  document.querySelectorAll('[data-copy]').forEach((btn) => {
    btn.addEventListener('click', async () => {
      const target = document.querySelector(btn.dataset.copy);
      if (!target) return;
      try {
        await navigator.clipboard.writeText(target.innerText);
        const old = btn.textContent;
        btn.textContent = root.lang === 'en' ? 'Copied' : '已复制';
        setTimeout(() => { btn.textContent = old; }, 1500);
      } catch (_) {}
    });
  });

  /* ---------- pointer parallax on hero visuals ---------- */
  if (!reduceMotion && window.matchMedia('(pointer: fine)').matches) {
    document.querySelectorAll('[data-tilt]').forEach((visual) => {
      visual.addEventListener('pointermove', (event) => {
        const rect = visual.getBoundingClientRect();
        const x = (event.clientX - rect.left) / rect.width - 0.5;
        const y = (event.clientY - rect.top) / rect.height - 0.5;
        visual.style.transform = `translate3d(${x * 8}px, ${y * 8}px, 0) rotateX(${-y * 4}deg) rotateY(${x * 4}deg)`;
      });
      visual.addEventListener('pointerleave', () => { visual.style.transform = ''; });
    });
  }

  document.querySelectorAll('[data-year]').forEach((el) => { el.textContent = String(new Date().getFullYear()); });

  /* ---------- AI-led 3D neural field (canvas, dependency-free) ---------- */
  const aiCanvas = document.getElementById('ai-field');
  if (aiCanvas && aiCanvas.getContext) {
    const ctx = aiCanvas.getContext('2d');
    const palette = ['#5b8dff', '#22d3ee', '#3ddc97', '#8f9dff'];
    const nodes = [];
    for (let i = 0; i < 54; i++) {
      const theta = Math.random() * Math.PI * 2;
      const phi = Math.acos(2 * Math.random() - 1);
      const radius = 150 + Math.random() * 190;
      nodes.push({
        theta, phi, radius,
        x: Math.sin(phi) * Math.cos(theta) * radius,
        y: Math.sin(phi) * Math.sin(theta) * radius * 0.62,
        z: Math.cos(phi) * radius,
        speed: 0.0006 + Math.random() * 0.0012,
        phase: Math.random(),
        size: 1.2 + Math.random() * 2.1,
        color: palette[i % palette.length],
      });
    }
    let width = 0, height = 0, dpr = 1;
    const resize = () => {
      const rect = aiCanvas.getBoundingClientRect();
      dpr = Math.min(window.devicePixelRatio || 1, 2);
      width = Math.max(1, rect.width);
      height = Math.max(1, rect.height);
      aiCanvas.width = Math.round(width * dpr);
      aiCanvas.height = Math.round(height * dpr);
      ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    };
    resize();
    window.addEventListener('resize', resize, { passive: true });

    const draw = (time) => {
      const t = time || 0;
      ctx.clearRect(0, 0, width, height);
      const wide = width > 900;
      const cx = wide ? width * 0.73 : width * 0.5;
      const cy = wide ? height * 0.5 : height * 0.46;
      const scale = Math.min(1.25, Math.max(0.62, width / 1250));
      const pulse = 0.5 + 0.5 * Math.sin(t / 900);
      const coreR = (58 + pulse * 14) * scale;

      // orbital arcs around the AI core (3D-ish ellipses)
      const rings = [
        { rx: 210, ry: 74, rot: -0.42, color: 'rgba(91,141,255,0.30)' },
        { rx: 280, ry: 96, rot: 0.34, color: 'rgba(34,211,238,0.22)' },
        { rx: 345, ry: 118, rot: -0.12, color: 'rgba(61,220,151,0.16)' },
      ];
      rings.forEach((ring, idx) => {
        ctx.save();
        ctx.translate(cx, cy);
        ctx.rotate(ring.rot + Math.sin(t / 5200 + idx) * 0.06);
        ctx.beginPath();
        ctx.ellipse(0, 0, ring.rx * scale, ring.ry * scale, 0, 0, Math.PI * 2);
        ctx.strokeStyle = ring.color;
        ctx.lineWidth = 1.2;
        ctx.setLineDash(idx === 1 ? [6, 10] : []);
        ctx.lineDashOffset = -t / (28 + idx * 12);
        ctx.stroke();
        ctx.restore();
      });

      // neural nodes orbiting the core, with command links directed inward
      const projected = [];
      for (const n of nodes) {
        const a = n.theta + t * n.speed;
        const x = Math.cos(a) * Math.sin(n.phi) * n.radius;
        const z = Math.sin(a) * Math.sin(n.phi) * n.radius;
        const y = Math.cos(n.phi) * n.radius * 0.62;
        const persp = 620 / (620 + z + n.radius * 0.45);
        const px = cx + x * persp * scale;
        const py = cy + y * persp * scale;
        const depth = Math.max(0.15, Math.min(1, (persp - 0.55) / 0.45));
        projected.push({ px, py, depth, node: n, z });
        ctx.globalAlpha = depth * 0.75;
        ctx.beginPath();
        ctx.arc(px, py, n.size * depth * scale, 0, Math.PI * 2);
        ctx.fillStyle = n.color;
        ctx.fill();
      }
      projected.sort((a, b) => b.z - a.z);
      for (const item of projected) {
        const { px, py, depth, node } = item;
        ctx.globalAlpha = depth * 0.22;
        ctx.beginPath();
        ctx.moveTo(px, py);
        ctx.lineTo(cx, cy);
        ctx.strokeStyle = node.color;
        ctx.lineWidth = 0.8;
        ctx.stroke();
        // pulse traveling from the periphery into the core (AI takes the lead)
        const phase = ((t / 3200) + node.phase) % 1;
        const ex = px + (cx - px) * phase;
        const ey = py + (cy - py) * phase;
        ctx.globalAlpha = depth * (1 - phase) * 0.9;
        ctx.beginPath();
        ctx.arc(ex, ey, 1.7, 0, Math.PI * 2);
        ctx.fillStyle = node.color;
        ctx.fill();
      }

      // glowing core
      ctx.globalAlpha = 1;
      const grad = ctx.createRadialGradient(cx, cy, 0, cx, cy, coreR * 2.6);
      grad.addColorStop(0, 'rgba(190, 240, 255, 0.92)');
      grad.addColorStop(0.16, 'rgba(91, 141, 255, 0.75)');
      grad.addColorStop(0.42, 'rgba(34, 211, 238, 0.24)');
      grad.addColorStop(1, 'rgba(5, 9, 20, 0)');
      ctx.fillStyle = grad;
      ctx.beginPath();
      ctx.arc(cx, cy, coreR * 2.6, 0, Math.PI * 2);
      ctx.fill();

      // rotating inner diamond (command sigil)
      ctx.save();
      ctx.translate(cx, cy);
      ctx.rotate(t / 4200);
      const d = coreR * 0.52;
      ctx.beginPath();
      ctx.moveTo(0, -d); ctx.lineTo(d, 0); ctx.lineTo(0, d); ctx.lineTo(-d, 0); ctx.closePath();
      ctx.strokeStyle = 'rgba(230, 248, 255, 0.85)';
      ctx.lineWidth = 1.6;
      ctx.stroke();
      ctx.rotate(-t / 2200);
      ctx.beginPath();
      ctx.arc(0, 0, d * 0.58, 0, Math.PI * 2);
      ctx.strokeStyle = 'rgba(34, 211, 238, 0.85)';
      ctx.lineWidth = 1.4;
      ctx.stroke();
      ctx.restore();
    };

    if (reduceMotion) {
      draw(0);
    } else {
      let visible = true;
      if ('IntersectionObserver' in window) {
        new IntersectionObserver((entries) => {
          visible = entries[0].isIntersecting;
        }, { threshold: 0.02 }).observe(aiCanvas);
      }
      const loop = (time) => {
        if (visible) draw(time);
        requestAnimationFrame(loop);
      };
      requestAnimationFrame(loop);
    }
  }

})();
