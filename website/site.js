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
  const applyLang = (lang) => {
    root.lang = lang === 'en' ? 'en' : 'zh-CN';
    document.querySelectorAll('[data-en]').forEach((el) => {
      if (el.dataset.zh === undefined) el.dataset.zh = el.innerHTML;
      el.innerHTML = lang === 'en' ? el.dataset.en : el.dataset.zh;
    });
    document.querySelectorAll('[data-en-label]').forEach((el) => {
      if (el.dataset.zhLabel === undefined) el.dataset.zhLabel = el.getAttribute('aria-label') || '';
      el.setAttribute('aria-label', lang === 'en' ? el.dataset.enLabel : el.dataset.zhLabel);
    });
    document.querySelectorAll('[data-en-title]').forEach((el) => {
      if (el.dataset.zhTitle === undefined) el.dataset.zhTitle = el.getAttribute('title') || '';
      el.setAttribute('title', lang === 'en' ? el.dataset.enTitle : el.dataset.zhTitle);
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

  /* ---------- published performance requirements & capability matrix ---------- */
  const requirementsApp = document.getElementById('requirements-app');
  if (requirementsApp) {
    const escapeHtml = (value) => String(value == null ? '' : value)
      .replace(/&/g, '&amp;')
      .replace(/</g, '&lt;')
      .replace(/>/g, '&gt;')
      .replace(/"/g, '&quot;')
      .replace(/'/g, '&#39;');
    const attr = escapeHtml;
    const stateMeta = {
      pass: { cls: 'pass', icon: '✓', zh: '过线', en: 'Over target' },
      fail: { cls: 'fail', icon: '✕', zh: '未达', en: 'Unmet' },
      partial: { cls: 'partial', icon: '◐', zh: '部分', en: 'Partial' },
    };
    const formatNumber = (value) => {
      const number = Number(value);
      return Number.isFinite(number) ? String(number) : escapeHtml(value);
    };
    const TARGET_PCT = 65;
    const renderRequirements = (data) => {
      const requirements = Array.isArray(data.requirements) ? data.requirements : [];
      const toolchains = Array.isArray(data.toolchains) ? data.toolchains : [];
      const byName = new Map(toolchains.map((item) => [item.name, item]));
      const anlang = byName.get('AnLang / clang');
      const cClang = byName.get('C / clang');
      const cppClang = byName.get('C++ / clang++');
      const rust = byName.get('Rust / rustc');

      const reqCards = requirements.map((req) => {
        const state = stateMeta[req.state] || stateMeta.partial;
        const current = Number(req.current) || 0;
        const target = Number(req.target) || 0;
        const isLowerBetter = req.direction === 'lower';
        const achievement = isLowerBetter
          ? target / Math.max(current, 1e-9)
          : current / Math.max(target, 1e-9);
        const pct = Math.max(0, Math.min(100,
          Math.min(achievement, 1) * TARGET_PCT
          + (achievement > 1 ? Math.min(35, (achievement - 1) * 20) : 0)));
        const targetPct = TARGET_PCT;
        return `
          <article class="req-card req-card--${state.cls} reveal" data-req-id="${attr(req.id)}">
            <div class="req-head">
              <div>
                <span class="req-id">${escapeHtml(req.id)}</span>
                <h3 data-en="${attr(req.label_en)}">${escapeHtml(req.label_zh)}</h3>
              </div>
              <span class="req-badge req-badge--${state.cls}">
                <span class="req-badge-icon" aria-hidden="true">${state.icon}</span>
                <span data-en="${attr(state.en)}">${escapeHtml(state.zh)}</span>
              </span>
            </div>
            <div class="req-metrics">
              <div class="req-metric">
                <small data-en="Current">当前实测</small>
                <strong>${escapeHtml(formatNumber(current))}</strong>
                <em>${escapeHtml(req.unit || '')}</em>
              </div>
              <div class="req-metric">
                <small data-en="Target">目标线</small>
                <strong>${escapeHtml(formatNumber(target))}</strong>
                <em>${escapeHtml(req.unit || '')}</em>
              </div>
            </div>
            <div class="req-bar-wrap">
              <div class="req-bar-track" role="img" aria-label="${attr(req.label_zh)}: ${attr(formatNumber(current))} ${attr(req.unit || '')}" data-en-label="${attr(req.label_en)}: ${attr(formatNumber(current))} ${attr(req.unit || '')}">
                <i class="req-bar-fill" style="--pct:${pct.toFixed(1)}%"></i>
                <span class="req-target-line" style="--target-pct:${targetPct.toFixed(1)}%"></span>
              </div>
              <span class="req-bar-caption">
                <span class="req-target-swatch" aria-hidden="true"></span>
                <span data-en="Target line">目标线</span>
              </span>
            </div>
            <p class="req-display" data-en="${attr(req.display_en)}">${escapeHtml(req.display_zh)}</p>
            <p class="req-note" data-en="${attr(req.note_en)}">${escapeHtml(req.note_zh)}</p>
          </article>`;
      }).join('');

      const snapshotItems = anlang ? [
        {
          zh: '综合计算', en: 'Compute',
          value: `${formatNumber(anlang.compute_ms)} ms`,
          ref: cClang && cppClang ? `C ${formatNumber(cClang.compute_ms)} ms · C++ ${formatNumber(cppClang.compute_ms)} ms` : '',
        },
        {
          zh: '编译耗时', en: 'Compile',
          value: `${formatNumber(anlang.compile_ms)} ms`,
          ref: cppClang && rust ? `C++ ${formatNumber(cppClang.compile_ms)} ms · Rust ${formatNumber(rust.compile_ms)} ms` : '',
        },
        {
          zh: '原生二进制', en: 'Binary',
          value: `${formatNumber(anlang.artifact_kb)} KB`,
          ref: cClang && cppClang ? `C ${formatNumber(cClang.artifact_kb)} KB · C++ ${formatNumber(cppClang.artifact_kb)} KB` : '',
        },
        {
          zh: '启动时间', en: 'Startup',
          value: `${formatNumber(anlang.startup_ms)} ms`,
          ref: cClang ? `C ${formatNumber(cClang.startup_ms)} ms` : '',
        },
      ].map((item) => `
        <div class="tool-snap">
          <span data-en="${attr(item.en)}">${escapeHtml(item.zh)}</span>
          <strong>${escapeHtml(item.value)}</strong>
          <small>${escapeHtml(item.ref)}</small>
        </div>`).join('') : '';
      const snapshotHtml = snapshotItems ? `<div class="tool-snapshot reveal">${snapshotItems}</div>` : '';

      const matrix = data.feature_matrix || {};
      const languages = Array.isArray(matrix.languages) ? matrix.languages : [];
      const rows = Array.isArray(matrix.rows) ? matrix.rows : [];
      const matrixHead = `<tr><th data-en="Capability">能力</th>${languages.map((lang) => `<th>${escapeHtml(lang.label)}</th>`).join('')}</tr>`;
      const matrixBody = rows.map((row) => {
        const cells = row.cells || {};
        const tds = languages.map((lang) => {
          const cell = cells[lang.id] || {};
          const value = cell.value || 'no';
          const titleZh = cell.note_zh || '';
          const titleEn = cell.note_en || '';
          return `<td title="${attr(titleZh)}" data-en-title="${attr(titleEn)}" data-zh-title="${attr(titleZh)}"><span class="cap-pill cap-pill--${attr(value)}"><span data-en="${attr(cell.value_en || '')}">${escapeHtml(cell.value_zh || '')}</span></span></td>`;
        }).join('');
        return `<tr><th data-en="${attr(row.label_en)}">${escapeHtml(row.label_zh)}</th>${tds}</tr>`;
      }).join('');
      const matrixCards = rows.map((row) => {
        const cells = row.cells || {};
        const languageRows = languages.map((lang) => {
          const cell = cells[lang.id] || {};
          const value = cell.value || 'no';
          const noteZh = cell.note_zh || '';
          const noteEn = cell.note_en || '';
          const note = (noteZh || noteEn)
            ? `<p class="cap-card-note" data-en="${attr(noteEn)}">${escapeHtml(noteZh)}</p>`
            : '';
          return `<li class="cap-card-lang">
            <span class="cap-card-lang-name">${escapeHtml(lang.label)}</span>
            <span class="cap-pill cap-pill--${attr(value)}"><span data-en="${attr(cell.value_en || '')}">${escapeHtml(cell.value_zh || '')}</span></span>
            ${note}
          </li>`;
        }).join('');
        return `<article class="cap-card reveal" data-cap-id="${attr(row.id || '')}">
          <h4 data-en="${attr(row.label_en)}">${escapeHtml(row.label_zh)}</h4>
          <ul class="cap-card-langs">${languageRows}</ul>
        </article>`;
      }).join('');
      const legendValues = [
        ['yes', '是', 'Yes'], ['partial', '部分', 'Partial'], ['third_party', '第三方', 'Third-party'],
        ['no', '否', 'No'], ['mature', '成熟', 'Mature'], ['limited', '有限', 'Limited'],
      ];
      const legendHtml = legendValues.map(([value, zh, en]) => `
        <span class="cap-pill cap-pill--${value}"><span data-en="${attr(en)}">${escapeHtml(zh)}</span></span>`).join('');
      const comparison = data.language_comparison_note || {};
      const matrixHtml = rows.length ? `
        <div class="matrix-block">
          <div class="matrix-head reveal">
            <h3 data-en="${attr(matrix.title_en || 'Capability matrix')}">${escapeHtml(matrix.title_zh || '能力对比矩阵')}</h3>
            <p data-en="${attr(matrix.subtitle_en || '6 languages × 9 capabilities · hover a cell for notes')}">${escapeHtml(matrix.subtitle_zh || '6 种语言 × 9 项能力 · 悬停单元格查看说明')}</p>
          </div>
          <p class="matrix-mobile-hint reveal" data-en="Each card below lists all 6 language badges with per-language notes.">每张卡片列出 6 种语言徽标与各语言说明。</p>
          <div class="matrix-scroll reveal" role="region" aria-label="能力对比矩阵" data-en-label="Capability comparison matrix" tabindex="0">
            <table class="cap-matrix">
              <thead>${matrixHead}</thead>
              <tbody>${matrixBody}</tbody>
            </table>
          </div>
          <div class="matrix-cards" aria-label="能力对比矩阵卡片" data-en-label="Capability comparison cards">${matrixCards}</div>
          <div class="matrix-legend reveal">${legendHtml}</div>
          <p class="matrix-note reveal" data-en="${attr(comparison.en || '')}">${escapeHtml(comparison.zh || '')}</p>
        </div>` : '';

      const limitations = Array.isArray(data.limitations) ? data.limitations : [];
      const limitationsHtml = limitations.length ? `
        <div class="limitations-block reveal">
          <h3 data-en="Known AnLang gaps (honest view)">AnLang 已知缺口（诚实视角）</h3>
          <ul class="limitation-list">
            ${limitations.map((item) => `<li data-en="${attr(item.en)}">${escapeHtml(item.zh)}</li>`).join('')}
          </ul>
        </div>` : '';

      const source = data.source_note || {};
      const metaHtml = `
        <p class="req-meta reveal">
          <span data-en="${attr(source.en || '')}">${escapeHtml(source.zh || '')}</span>
          · <a href="https://github.com/Antruly/AnLangCode/blob/main/docs/COMPILER_BENCHMARK_DATA.md" target="_blank" rel="noopener"><span data-en="Data schema &amp; update workflow">数据说明与更新流程</span></a>
          · <a href="https://github.com/Antruly/AnLangCode/blob/main/docs/BENCHMARKS.md" target="_blank" rel="noopener">docs/BENCHMARKS.md</a>
        </p>`;

      requirementsApp.innerHTML = `
        ${snapshotHtml}
        <div class="req-grid">${reqCards}</div>
        ${matrixHtml}
        ${limitationsHtml}
        ${metaHtml}`;
      applyLang(root.lang);
      observeReveals();
    };

    const sourceUrl = requirementsApp.dataset.src || 'data/compiler-benchmarks.json';
    fetch(sourceUrl, { cache: 'no-store' })
      .then((response) => {
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        return response.json();
      })
      .then((data) => renderRequirements(data))
      .catch((error) => {
        const detail = escapeHtml(error && error.message ? error.message : 'network error');
        requirementsApp.innerHTML = `
          <div class="req-error">
            <span data-en="Could not load website/data/compiler-benchmarks.json (${attr(error && error.message ? error.message : 'network error')}). Serve the site over HTTP and see ">无法加载 website/data/compiler-benchmarks.json（${detail}）。请通过本地 HTTP 服务器访问，并查看 </span>
            <a href="https://github.com/Antruly/AnLangCode/blob/main/docs/BENCHMARKS.md" target="_blank" rel="noopener">docs/BENCHMARKS.md</a>。
          </div>`;
        applyLang(root.lang);
      });
  }

})();
