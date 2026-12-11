'use strict';

// Пулт на програмата - the program owner's panel. Everything it shows comes
// from /api/operator/*, which gives counts, dates and AI spend, never what is
// inside a company. Every text from the server goes in as text, never as
// markup: a company names itself.
(() => {
  const $ = (id) => document.getElementById(id);

  const money = new Intl.NumberFormat('bg-BG', { style: 'currency', currency: 'EUR', minimumFractionDigits: 2, maximumFractionDigits: 2 });
  const count = new Intl.NumberFormat('bg-BG');
  const percent = new Intl.NumberFormat('bg-BG', { style: 'percent', maximumFractionDigits: 0 });
  const rate = new Intl.NumberFormat('bg-BG', { maximumFractionDigits: 4 });

  const FEATURE_NAMES = {
    ocr_scan: 'Сканиране на фактури',
    z_report_scan: 'Сканиране на Z-отчети',
    ask_my_numbers: 'Асистент „Попитай числата си“',
    day_line: 'Линия на деня',
    roi_advice: 'Съвет за инвестициите',
    payroll_import: 'Внос на ведомост',
    item_merge: 'Групиране на артикули',
  };

  // What is switched off on the server, worth knowing at a glance.
  const OFF_FLAGS = [
    ['storage', 'Хранилище за снимки и копия: не е настроено'],
    ['email', 'Имейли: изключени'],
    ['payments', 'Плащания: не са включени'],
    ['ai', 'AI: изключено'],
    ['push', 'Известия: не са настроени'],
  ];

  const state = {
    me: null,
    ai: null,
    companies: null,
    actions: null,
    pilot: null,
    editing: null,
    tab: 'money',
    sort: { key: 'last_activity', dir: 'desc' },
    filter: '',
    challenge: null,
  };

  // ---------- small helpers ----------

  function el(tag, props = {}, ...children) {
    const node = document.createElement(tag);
    for (const [key, value] of Object.entries(props)) {
      if (value === undefined || value === null || value === false) continue;
      if (key === 'class') node.className = value;
      else if (key === 'text') node.textContent = value;
      else if (key.startsWith('on')) node.addEventListener(key.slice(2), value);
      else node.setAttribute(key, value === true ? '' : String(value));
    }
    append(node, children);
    return node;
  }

  function svg(tag, attrs = {}, ...children) {
    const node = document.createElementNS('http://www.w3.org/2000/svg', tag);
    for (const [key, value] of Object.entries(attrs)) node.setAttribute(key, String(value));
    append(node, children);
    return node;
  }

  function append(node, children) {
    for (const child of children.flat()) {
      if (child === null || child === undefined || child === false) continue;
      node.append(child instanceof Node ? child : document.createTextNode(String(child)));
    }
  }

  function readCookie(name) {
    const prefix = `${name}=`;
    const found = document.cookie.split('; ').find((part) => part.startsWith(prefix));
    return found ? decodeURIComponent(found.slice(prefix.length)) : null;
  }

  function fmtMoney(value) {
    const number = Number(value) || 0;
    if (number > 0 && number < 0.01) return '< 0,01 €';
    return money.format(number);
  }

  function fmtDay(iso) {
    const [, month, day] = String(iso).split('-');
    return `${day}.${month}`;
  }

  function fmtDate(iso) {
    if (!iso) return '—';
    const moment = new Date(iso);
    const two = (n) => String(n).padStart(2, '0');
    return `${two(moment.getDate())}.${two(moment.getMonth() + 1)}.${moment.getFullYear()}`;
  }

  function startOfDay(date) {
    return new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  }

  function fmtAgo(iso) {
    if (!iso) return 'никога';
    const moment = new Date(iso);
    const days = Math.round((startOfDay(new Date()) - startOfDay(moment)) / 86400000);
    if (days <= 0) return `днес, ${moment.toLocaleTimeString('bg-BG', { hour: '2-digit', minute: '2-digit' })}`;
    if (days === 1) return 'вчера';
    if (days < 30) return `преди ${days} дни`;
    return fmtDate(iso);
  }

  function messageOf(data) {
    const detail = data && data.detail;
    if (!detail) return null;
    if (typeof detail === 'string') return detail;
    if (Array.isArray(detail)) return 'Проверете въведеното.';
    return detail.message || null;
  }

  function codeOf(data) {
    const detail = data && data.detail;
    return detail && typeof detail === 'object' && !Array.isArray(detail) ? detail.code || null : null;
  }

  async function api(path, { method = 'GET', body } = {}) {
    const headers = { Accept: 'application/json' };
    if (body !== undefined) headers['Content-Type'] = 'application/json';
    // The server's double-submit check on anything that changes state.
    if (method !== 'GET') headers['x-csrf-token'] = readCookie('csrf_token') || 'pult';
    let response;
    try {
      response = await fetch(path, {
        method,
        headers,
        body: body === undefined ? undefined : JSON.stringify(body),
        credentials: 'same-origin',
      });
    } catch {
      const error = new Error('Няма връзка със сървъра. Опитайте отново.');
      error.status = 0;
      throw error;
    }
    let data = null;
    try {
      data = await response.json();
    } catch {
      data = null;
    }
    if (!response.ok) {
      const error = new Error(messageOf(data) || 'Нещо се обърка. Опитайте отново.');
      error.status = response.status;
      error.code = codeOf(data);
      throw error;
    }
    return data;
  }

  // ---------- screens ----------

  function show(screen) {
    for (const id of ['loading', 'login', 'refused', 'panel']) $(id).hidden = id !== screen;
    $('who').hidden = screen !== 'panel';
  }

  function showLogin() {
    state.me = null;
    state.ai = null;
    state.companies = null;
    state.pilot = null;
    state.actions = null;
    state.challenge = null;
    $('login-form').hidden = false;
    $('code-form').hidden = true;
    $('login-error').hidden = true;
    show('login');
    $('email').focus();
  }

  function showRefused(error) {
    const own = {
      not_operator: 'Този профил няма достъп до пулта на програмата.',
    };
    $('refused-text').textContent = own[error.code] || error.message;
    show('refused');
  }

  function loginError(text) {
    $('login-error').textContent = text;
    $('login-error').hidden = false;
  }

  function busy(form, on) {
    for (const button of form.querySelectorAll('button')) button.disabled = on;
  }

  async function boot() {
    show('loading');
    try {
      state.me = await api('/api/operator/me');
    } catch (error) {
      if (error.status === 401) return showLogin();
      if (error.status === 403) return showRefused(error);
      $('loading').textContent = error.message;
      return undefined;
    }
    $('who-name').textContent = state.me.name || state.me.email || '';
    renderFlags();
    show('panel');
    return openTab(state.tab, true);
  }

  function renderFlags() {
    const features = (state.me && state.me.features) || {};
    // The pilot's AI pause, on every tab while it holds.
    const pause = (state.pilot && state.pilot.ai_pause) || (state.me && state.me.ai_pause);
    const paused = pause && pause.in_effect
      ? el('span', {
        class: 'flag alert',
        text: pause.paused ? 'AI е на пауза за пилотните фирми' : 'AI е на пауза за пилотните фирми · автоматично, близо до бюджета',
      })
      : null;
    $('flags').replaceChildren(
      ...[paused].filter(Boolean),
      ...OFF_FLAGS.filter(([key]) => features[key] === false).map(([, text]) => el('span', { class: 'flag', text })),
    );
  }

  function stamp() {
    const at = new Date().toLocaleTimeString('bg-BG', { hour: '2-digit', minute: '2-digit' });
    const version = state.me && state.me.version ? ` · версия ${state.me.version}` : '';
    $('foot').textContent = `Обновено в ${at}${version}. Пултът показва как се ползва програмата, не съдържанието на фирмите.`;
  }

  async function openTab(tab, force = false) {
    state.tab = tab;
    for (const button of document.querySelectorAll('.tabs [role="tab"]')) {
      button.setAttribute('aria-selected', String(button.dataset.tab === tab));
    }
    for (const name of ['money', 'companies', 'credits', 'pilot']) $(`tab-${name}`).hidden = tab !== name;
    const container = $(`tab-${tab}`);
    try {
      if (tab === 'money' && (force || !state.ai)) {
        container.replaceChildren(el('p', { class: 'muted', text: 'Зареждане…' }));
        state.ai = await api('/api/operator/ai?days=30');
      }
      if ((tab === 'companies' || tab === 'credits') && (force || !state.companies)) {
        container.replaceChildren(el('p', { class: 'muted', text: 'Зареждане…' }));
        state.companies = await api('/api/operator/companies');
      }
      if (tab === 'credits' && (force || !state.actions)) {
        state.actions = (await api('/api/operator/credit-actions?limit=50')).actions;
      }
      if (tab === 'pilot' && (force || !state.pilot)) {
        container.replaceChildren(el('p', { class: 'muted', text: 'Зареждане…' }));
        state.pilot = await api('/api/operator/pilot');
      }
    } catch (error) {
      if (error.status === 401) return showLogin();
      if (error.status === 403) return showRefused(error);
      container.replaceChildren(el('p', { class: 'error', text: error.message }));
      return undefined;
    }
    if (tab === 'money') renderMoney();
    else if (tab === 'companies') renderCompanies();
    else if (tab === 'pilot') renderPilot();
    else renderCredits();
    stamp();
    return undefined;
  }

  // ---------- building blocks ----------

  function tile(label, value, sub, level) {
    return el('div', { class: 'card tile' },
      el('div', { class: 'label', text: label }),
      el('div', { class: `value${level ? ` ${level}` : ''}`, text: value }),
      sub ? el('div', { class: 'sub', text: sub }) : null);
  }

  function card(title, body, action) {
    return el('section', { class: 'card section' },
      el('div', { class: 'section-head' }, el('h2', { text: title }), action || null),
      body);
  }

  function table(head, rows, emptyText) {
    if (!rows.length) return el('p', { class: 'empty', text: emptyText || 'Още няма данни.' });
    return el('div', { class: 'table-wrap' },
      el('table', {},
        el('thead', {}, el('tr', {}, head.map((h) => el('th', { class: h.num ? 'num' : null, scope: 'col', text: h.label })))),
        el('tbody', {}, rows.map((cells) => el('tr', {}, cells.map((c, i) => el('td', {
          class: head[i].num ? 'num' : (head[i].cls || null), text: c instanceof Node ? null : c,
        }, c instanceof Node ? c : null)))))));
  }

  function csvCell(value) {
    let text = value === null || value === undefined ? '' : String(value);
    // A cell Excel would take for a formula is kept as plain text.
    if (/^[=+\-@\t\r]/.test(text)) text = `'${text}`;
    return /[";\r\n]/.test(text) ? `"${text.replace(/"/g, '""')}"` : text;
  }

  function csvNumber(value) {
    return (Number(value) || 0).toFixed(2).replace('.', ',');
  }

  function download(name, head, rows) {
    const text = `﻿${[head, ...rows].map((row) => row.map(csvCell).join(';')).join('\r\n')}`;
    const url = URL.createObjectURL(new Blob([text], { type: 'text/csv;charset=utf-8' }));
    const link = el('a', { href: url, download: name });
    document.body.append(link);
    link.click();
    link.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1000);
  }

  function exportButton(onclick) {
    return el('button', { type: 'button', class: 'ghost', text: 'Изтегли в Excel', onclick });
  }

  function today() {
    return new Date().toISOString().slice(0, 10);
  }

  // ---------- Пари и AI ----------

  function dayChart(days, dailyLimit, width) {
    const W = width;
    const H = 230;
    const left = 64;
    const right = 12;
    const top = 18;
    const bottom = 30;
    const plotW = W - left - right;
    const plotH = H - top - bottom;
    const highest = Math.max(0, ...days.map((d) => d.cost_eur));
    // A limit far above the spend would press every bar to the floor:
    // then it is said in words, and the bars keep their height.
    const farBelow = highest > 0 && dailyLimit > highest * 2;
    const ceiling = (farBelow ? highest : Math.max(highest, dailyLimit || 0, 0.01)) * 1.15;
    const y = (value) => top + plotH - (value / ceiling) * plotH;
    const slot = plotW / days.length;
    const barW = Math.max(2, slot * 0.68);

    const root = svg('svg', {
      viewBox: `0 0 ${W} ${H}`,
      class: 'chart',
      role: 'img',
      'aria-label': `AI разход по дни за последните ${days.length} дни, най-много ${fmtMoney(highest)} за ден`,
    });
    root.append(svg('line', { class: 'axis', x1: left, x2: W - right, y1: top + plotH, y2: top + plotH }));
    root.append(svg('text', { x: left - 8, y: top + plotH, 'text-anchor': 'end', 'dominant-baseline': 'middle' }, fmtMoney(0)));
    if (highest > 0) {
      root.append(svg('line', { class: 'axis', x1: left, x2: W - right, y1: y(highest), y2: y(highest) }));
      root.append(svg('text', { x: left - 8, y: y(highest), 'text-anchor': 'end', 'dominant-baseline': 'middle' }, fmtMoney(highest)));
    }
    days.forEach((day, i) => {
      const x = left + i * slot + (slot - barW) / 2;
      const height = day.cost_eur > 0 ? Math.max(1, (day.cost_eur / ceiling) * plotH) : 0;
      root.append(svg('rect', {
        class: `bar-day${i === days.length - 1 ? ' today' : ''}`,
        x, y: top + plotH - height, width: barW, height, rx: 2,
      }, svg('title', {}, `${fmtDay(day.day)}: ${fmtMoney(day.cost_eur)} · ${count.format(day.calls)} извиквания`)));
      if (i % 5 === 0 || i === days.length - 1) {
        root.append(svg('text', { x: x + barW / 2, y: H - 10, 'text-anchor': 'middle' }, fmtDay(day.day)));
      }
    });
    if (farBelow) {
      root.append(svg('text', { x: W - right, y: 8, 'text-anchor': 'end', 'dominant-baseline': 'middle' },
        `дневен лимит ${fmtMoney(dailyLimit)}: далеч над разхода`));
    } else if (dailyLimit > 0) {
      root.append(svg('line', { class: 'limit', x1: left, x2: W - right, y1: y(dailyLimit), y2: y(dailyLimit) }));
      root.append(svg('text', { x: W - right, y: y(dailyLimit) - 6, 'text-anchor': 'end' }, `дневен лимит ${fmtMoney(dailyLimit)}`));
    }
    return root;
  }

  function chartWidth() {
    // One unit of the drawing is one pixel on the screen: its words stay readable on a phone.
    return Math.round(Math.min(720, Math.max(280, $('tab-money').clientWidth - 40)));
  }

  function renderMoney() {
    const ai = state.ai;
    const month = ai.month;
    const budget = ai.budget;
    const level = budget.level === 'ok' ? null : budget.level;
    const over = budget.forecast_share > 1;

    const meter = el('div', { class: `meter${level ? ` ${level}` : ''}` }, el('span'));
    meter.firstChild.style.width = `${Math.min(100, Math.round(budget.used_share * 100))}%`;
    const budgetTile = tile('Лимит за месеца', percent.format(budget.used_share),
      `${fmtMoney(month.cost_eur)} от ${fmtMoney(budget.eur)}`, level);
    budgetTile.append(meter);

    const tiles = el('div', { class: 'tiles' },
      tile('Днес', fmtMoney(ai.today.cost_eur), `${count.format(ai.today.calls)} извиквания`),
      tile('Този месец', fmtMoney(month.cost_eur),
        `${count.format(month.calls)} извиквания · ден ${month.days_elapsed} от ${month.days_in_month}`),
      tile('Прогноза до края на месеца', fmtMoney(month.forecast_eur),
        over ? 'над лимита при това темпо' : 'при сегашното темпо', over ? 'alert' : null),
      budgetTile);

    const exportDays = exportButton(() => download(`pult-ai-${today()}.csv`,
      ['Ден', 'Извиквания', 'Разход (EUR)'],
      ai.by_day.map((d) => [d.day, d.calls, csvNumber(d.cost_eur)])));

    const featureHead = [{ label: 'Функция', cls: 'name' }, { label: 'Извиквания', num: true }, { label: 'Разход', num: true }, { label: 'Дял', num: true }];
    const features = card('По функции (този месец)', table(featureHead, ai.by_feature.map((f) => [
      FEATURE_NAMES[f.feature] || f.feature, count.format(f.calls), fmtMoney(f.cost_eur), percent.format(f.share),
    ]), 'Този месец още няма AI разход.'));

    const companyHead = [{ label: 'Фирма', cls: 'name' }, { label: 'Извиквания', num: true }, { label: 'Разход', num: true }, { label: 'Дял', num: true }];
    const companies = card('По фирми (този месец)', table(companyHead, ai.by_company.map((c) => [
      c.company_id ? (c.name || 'Без име') : 'Без фирма', count.format(c.calls), fmtMoney(c.cost_eur), percent.format(c.share),
    ]), 'Този месец още няма AI разход.'));

    const modelHead = [{ label: 'Модел' }, { label: 'Извиквания', num: true }, { label: 'Разход', num: true }, { label: 'Дял', num: true }];
    const models = card('По модел (този месец)', table(modelHead, ai.by_model.map((m) => [
      m.model, count.format(m.calls), fmtMoney(m.cost_eur), percent.format(m.share),
    ]), 'Този месец още няма AI разход.'));

    const note = el('p', {
      class: 'note muted',
      text: `Оценка по публикуваните цени на Anthropic, в евро по курс 1 $ = ${rate.format(ai.eur_per_usd)} €. `
        + 'Точната сметка е в конзолата на Anthropic.',
    });

    $('tab-money').replaceChildren(
      tiles,
      card('По дни (последните 30)', dayChart(ai.by_day, budget.daily_eur, chartWidth()), exportDays),
      el('div', { class: 'grid-2' }, features, companies),
      models,
      note);
  }

  // ---------- Фирми ----------

  const COLUMNS = [
    {
      key: 'name', label: 'Фирма', cls: 'name',
      cell: (r) => r.name || 'Без име',
      // A company that came through the pilot: from which channel, until when.
      node: (r) => (r.pilot
        ? el('div', {}, el('div', { text: r.name || 'Без име' }),
          el('div', { class: 'muted small', text: `Пилот · ${r.pilot.channel || '—'} · до ${fmtDate(r.pilot.until)}` }))
        : (r.name || 'Без име')),
      sort: (r) => (r.name || '').toLocaleLowerCase('bg'),
    },
    { key: 'created_at', label: 'Регистрирана', cell: (r) => fmtDate(r.created_at), sort: (r) => r.created_at || '' },
    {
      key: 'owner', label: 'Собственик', cls: 'person',
      cell: (r) => [r.owner_name, r.owner_email].filter(Boolean).join(' · ') || '—',
      node: (r) => (r.owner_name || r.owner_email
        ? el('div', {}, el('div', { text: r.owner_name || '—' }), r.owner_email ? el('div', { class: 'muted small', text: r.owner_email }) : null)
        : '—'),
      sort: (r) => (r.owner_email || '').toLowerCase(),
    },
    { key: 'members', label: 'Хора', num: true, cell: (r) => count.format(r.members), sort: (r) => r.members },
    { key: 'last_activity', label: 'Последна активност', cell: (r) => fmtAgo(r.last_activity), sort: (r) => r.last_activity || '' },
    {
      key: 'documents_month', label: 'Документи: месец / общо', num: true,
      cell: (r) => `${count.format(r.documents_month)} / ${count.format(r.documents_total)}`,
      sort: (r) => r.documents_month,
    },
    {
      key: 'credits_used_month', label: 'AI кредити (месец)', num: true,
      cell: (r) => count.format(r.credits_used_month), sort: (r) => r.credits_used_month,
    },
    { key: 'ai_cost_month_eur', label: 'AI (месец)', num: true, cell: (r) => fmtMoney(r.ai_cost_month_eur), sort: (r) => r.ai_cost_month_eur },
    {
      key: 'credits', label: 'Кредити: остават / месечни + доп.', num: true,
      cell: (r) => `${count.format(r.credits_free)}/${count.format(r.credits_monthly)} + ${count.format(r.credits_purchased)}`,
      sort: (r) => r.credits_free + r.credits_purchased,
    },
  ];

  function visibleCompanies() {
    const needle = state.filter.trim().toLocaleLowerCase('bg');
    const rows = state.companies.companies.filter((r) => !needle
      || [r.name, r.owner_name, r.owner_email].some((v) => (v || '').toLocaleLowerCase('bg').includes(needle)));
    const column = COLUMNS.find((c) => c.key === state.sort.key) || COLUMNS[4];
    const direction = state.sort.dir === 'asc' ? 1 : -1;
    return rows.slice().sort((a, b) => {
      const x = column.sort(a);
      const y = column.sort(b);
      if (x < y) return -direction;
      if (x > y) return direction;
      return 0;
    });
  }

  function companiesTable() {
    const rows = visibleCompanies();
    const head = el('tr', {}, COLUMNS.map((column) => {
      const sorted = state.sort.key === column.key;
      return el('th', {
        scope: 'col',
        class: column.num ? 'num' : null,
        'aria-sort': sorted ? (state.sort.dir === 'asc' ? 'ascending' : 'descending') : null,
      }, el('button', {
        type: 'button',
        text: column.label,
        onclick: () => {
          state.sort = { key: column.key, dir: sorted && state.sort.dir === 'desc' ? 'asc' : 'desc' };
          $('companies-table').replaceChildren(companiesTable());
        },
      }));
    }));
    if (!rows.length) {
      return el('p', { class: 'empty', text: state.filter ? 'Няма фирма с това име или имейл.' : 'Още няма фирми.' });
    }
    return el('div', { class: 'table-wrap' },
      el('table', {},
        el('thead', {}, head),
        el('tbody', {}, rows.map((r) => el('tr', {}, COLUMNS.map((c) => el('td', {
          class: c.num ? 'num' : (c.cls || null),
          text: c.node ? null : c.cell(r),
        }, c.node ? c.node(r) : null)))))));
  }

  function renderCompanies() {
    const data = state.companies;
    const summary = data.summary;
    const tiles = el('div', { class: 'tiles three' },
      tile('Фирми', count.format(summary.companies)),
      tile('Нови този месец', count.format(summary.new_this_month)),
      tile('Активни за 7 дни', count.format(summary.active_7_days),
        summary.companies ? `${percent.format(summary.active_7_days / summary.companies)} от всички` : null));

    const search = el('input', {
      type: 'search',
      class: 'search',
      placeholder: 'Търси по фирма, име или имейл',
      'aria-label': 'Търси по фирма, име или имейл',
      value: state.filter,
      oninput: (event) => {
        state.filter = event.target.value;
        $('companies-table').replaceChildren(companiesTable());
      },
    });

    const exportAll = exportButton(() => download(`pult-firmi-${today()}.csv`,
      ['Фирма', 'Регистрирана', 'Собственик', 'Имейл', 'Хора', 'Последна активност',
        'Документи (месец)', 'Документи (общо)', 'AI кредити (месец)', 'AI (месец, EUR)',
        'Месечни кредити', 'Остават този месец', 'Допълнителни кредити', 'Пилот: канал', 'Пилот: до'],
      visibleCompanies().map((r) => [
        r.name, r.created_at ? r.created_at.slice(0, 10) : '', r.owner_name || '', r.owner_email || '', r.members,
        r.last_activity ? r.last_activity.slice(0, 16).replace('T', ' ') : '', r.documents_month, r.documents_total,
        r.credits_used_month, csvNumber(r.ai_cost_month_eur), r.credits_monthly, r.credits_free, r.credits_purchased,
        r.pilot ? r.pilot.channel : '', r.pilot && r.pilot.until ? r.pilot.until.slice(0, 10) : '',
      ])));

    const list = el('section', { class: 'card section' },
      el('div', { class: 'section-head' }, search, exportAll),
      el('div', { id: 'companies-table' }, companiesTable()),
      el('p', {
        class: 'note muted',
        text: 'Документи са въведените фактури, обороти и разходи. Последна активност е последният вход или запис във фирмата.',
      }));

    $('tab-companies').replaceChildren(tiles, list);
  }

  // ---------- Кредити ----------

  function fmtMoment(iso) {
    if (!iso) return '—';
    const moment = new Date(iso);
    return `${fmtDate(iso)} ${moment.toLocaleTimeString('bg-BG', { hour: '2-digit', minute: '2-digit' })}`;
  }

  function changeText(action) {
    const parts = [];
    if (action.monthly) parts.push(`месечни ${action.monthly.from} → ${action.monthly.to}`);
    if (action.added) parts.push(`${action.added > 0 ? '+' : ''}${count.format(action.added)} допълнителни`);
    return parts.join(' · ') || '—';
  }

  function renderCredits() {
    const rows = state.companies.companies.slice()
      .sort((a, b) => (a.name || '').localeCompare(b.name || '', 'bg'));
    const head = ['Фирма', 'Месечни', 'Остават този месец', 'Допълнителни', 'Изхарчени този месец', ''];
    const numeric = [false, true, true, true, true, false];
    const listTable = rows.length
      ? el('div', { class: 'table-wrap' },
        el('table', {},
          el('thead', {}, el('tr', {}, head.map((label, i) => el('th', {
            scope: 'col', class: numeric[i] ? 'num' : (i === head.length - 1 ? 'col-action' : null), text: label,
          })))),
          // The name opens the change too: on a phone the last column is
          // hidden, and the name is what stays in sight.
          el('tbody', {}, rows.map((r) => el('tr', {},
            el('td', { class: 'name' }, el('button', {
              type: 'button', class: 'name-link', text: r.name || 'Без име', onclick: () => openCreditDialog(r),
            })),
            el('td', { class: 'num', text: count.format(r.credits_monthly) }),
            el('td', { class: 'num', text: count.format(r.credits_free) }),
            el('td', { class: 'num', text: count.format(r.credits_purchased) }),
            el('td', { class: 'num', text: count.format(r.credits_used_month) }),
            el('td', { class: 'col-action' }, el('button', {
              type: 'button', class: 'ghost small', text: 'Промени', onclick: () => openCreditDialog(r),
            })))))))
      : el('p', { class: 'empty', text: 'Още няма фирми.' });

    const logHead = [{ label: 'Кога' }, { label: 'Фирма', cls: 'name' }, { label: 'Промяна' }, { label: 'Причина', cls: 'name' }, { label: 'От' }];
    const log = table(logHead, state.actions.map((a) => [
      fmtMoment(a.at), a.company_name || '—', changeText(a), a.reason || '—', a.operator_email || '—',
    ]), 'Още няма промени.');

    $('tab-credits').replaceChildren(
      el('p', {
        class: 'note muted',
        text: '1 кредит е 1 AI действие, което човек пуска сам: сканиране на фактура или Z-отчет, въпрос към '
          + 'асистента, внос на ведомост, съвет. Линията на деня и групирането на артикулите са безплатни.',
      }),
      card('Кредити по фирми', listTable),
      card('Последни промени', log));
  }

  function creditError(text) {
    $('credit-error').textContent = text;
    $('credit-error').hidden = false;
  }

  function openCreditDialog(row) {
    state.editing = row;
    $('credit-company').textContent = `${row.name || 'Без име'} · сега: ${row.credits_free} от ${row.credits_monthly} `
      + `за месеца + ${row.credits_purchased} допълнителни`;
    $('credit-monthly').value = String(row.credits_monthly);
    $('credit-add').value = '0';
    $('credit-reason').value = '';
    $('credit-error').hidden = true;
    $('credit-dialog').showModal();
    $('credit-reason').focus();
  }

  async function saveCredits(event) {
    event.preventDefault();
    const row = state.editing;
    if (!row) return undefined;
    $('credit-error').hidden = true;
    const monthly = Number.parseInt($('credit-monthly').value, 10);
    const add = Number.parseInt($('credit-add').value || '0', 10);
    const reason = $('credit-reason').value.trim();
    const body = { reason };
    if (Number.isFinite(monthly) && monthly !== row.credits_monthly) body.monthly = monthly;
    if (Number.isFinite(add) && add !== 0) body.add = add;
    if (body.monthly === undefined && body.add === undefined) return creditError('Няма какво да се промени.');
    if (reason.length < 3) return creditError('Напишете причина за промяната.');
    busy($('credit-form'), true);
    try {
      await api(`/api/operator/companies/${encodeURIComponent(row.id)}/credits`, { method: 'PUT', body });
    } catch (error) {
      if (error.status === 401) {
        $('credit-dialog').close();
        return showLogin();
      }
      return creditError(error.message);
    } finally {
      busy($('credit-form'), false);
    }
    $('credit-dialog').close();
    state.editing = null;
    state.ai = null;
    return openTab('credits', true);
  }

  // ---------- Пилот ----------

  // What each threshold counts on - "from how many", in words.
  const THRESHOLDS = {
    activation: {
      name: 'Активиране', target: '60% въвеждат 10+ документа в първите 2 седмици',
      basis: (n) => (n ? `от ${n} ${n === 1 ? 'фирма, минала' : 'фирми, минали'} 2-рата седмица` : 'Още няма фирма, минала 2-рата седмица.'),
    },
    retention: {
      name: 'Задържане', target: '50% работят всяка седмица в третия месец',
      basis: (n) => (n ? `от ${n} ${n === 1 ? 'фирма' : 'фирми'} в третия месец` : 'Още няма фирма в третия месец.'),
    },
    ai_cost: {
      name: 'AI разход', target: 'до 1,50 € на месец за всяка работеща фирма',
      basis: (n, t) => (n ? `на фирма · ${n} ${n === 1 ? 'фирма работила' : 'фирми работили'} за 30 дни; общо ${fmtMoney(t.cost_eur)}`
        : 'Още няма работила фирма.'),
    },
    early_yes: {
      name: 'Ранен сигнал', target: '40% казват „да“ за 5,90 € в 6-ата седмица',
      basis: (n) => (n ? `от ${n} ${n === 1 ? 'попитана фирма' : 'попитани фирми'}` : 'Още никой не е питан.'),
    },
    founders: {
      name: 'Основатели', target: '30% от фирмите след пилота стават основатели',
      basis: (n, t) => {
        const base = n ? `от ${n} ${n === 1 ? 'фирма, свършила' : 'фирми, свършили'} пилота` : 'Още няма фирма, свършила пилота.';
        return t.status === 'later' ? `${base} Плащанията още не са включени.` : base;
      },
    },
  };
  const ANSWER_TEXT = { yes: 'Да', maybe: 'Може би', no: 'Не' };

  function statusChip(key, status) {
    let text;
    if (status === 'later') text = 'След плащанията';
    else if (status === 'early') text = 'Още е рано';
    else if (key === 'ai_cost') text = { green: 'В целта', yellow: 'Над целта', red: 'Над лимита' }[status];
    else if (key === 'pause') text = status === 'red' ? 'AI на пауза' : 'AI работи';
    else text = { green: 'В целта', yellow: 'Под целта', red: 'Далеч под целта' }[status];
    return el('span', { class: `status ${status === 'later' ? 'early' : status}`, text });
  }

  function thresholdValue(t) {
    if (t.value === null || t.value === undefined) return '—';
    if (t.key === 'ai_cost') return fmtMoney(t.value);
    return percent.format(t.value);
  }

  function thresholdBasis(t) {
    const about = THRESHOLDS[t.key];
    return about ? about.basis(t.basis, t) : '';
  }

  // One card for each threshold: what it is, where it stands, and on what -
  // the whole of it in sight on a phone too.
  function thresholdCard(t) {
    const about = THRESHOLDS[t.key] || { name: t.key, target: '' };
    return el('div', { class: `threshold ${t.status === 'later' ? 'early' : t.status}` },
      el('div', { class: 'threshold-head' }, el('span', { class: 'threshold-name', text: about.name }), statusChip(t.key, t.status)),
      el('div', { class: 'threshold-value', text: thresholdValue(t) }),
      el('div', { class: 'muted small', text: thresholdBasis(t) }),
      el('div', { class: 'threshold-target small', text: `Праг: ${about.target}` }));
  }

  function ofRegistered(part, whole) {
    return whole ? `${count.format(part)} (${percent.format(part / whole)})` : count.format(part);
  }

  function pilotTile(label, value, sub, button) {
    return el('div', { class: 'card tile' },
      el('div', { class: 'label', text: label }),
      el('div', { class: 'value', text: value }),
      sub ? el('div', { class: 'sub', text: sub }) : null,
      button || null);
  }

  function planText(r) {
    if (r.paid_until) return `основател до ${fmtDate(r.paid_until)}`;
    if (r.ended) return 'без план';
    return '—';
  }

  function answerText(r) {
    if (r.answer) return ANSWER_TEXT[r.answer] || r.answer;
    if (r.asked) return 'Без отговор';
    const from = new Date(new Date(r.joined_at).getTime() + 35 * 86400000).toISOString();
    return `пита се от ${fmtDate(from)}`;
  }

  async function copyLink(button, link) {
    try {
      await navigator.clipboard.writeText(link);
      button.textContent = 'Копирано';
    } catch {
      button.textContent = 'Маркирайте връзката';
    }
    setTimeout(() => { button.textContent = 'Копирай връзката'; }, 2000);
  }

  // The emergency stop for the pilot's AI: by hand with a reason, or by
  // itself near the month's budget.
  function pauseCard(pause) {
    let text;
    if (pause.paused) {
      text = `AI е на пауза за пилотните фирми от ${fmtMoment(pause.at)}. Причина: ${pause.reason || '—'}`;
    } else if (pause.auto_tripped) {
      text = `AI е на пауза автоматично: разходът за месеца е ${fmtMoney(pause.month_cost_eur)} от `
        + `${fmtMoney(pause.budget_eur)} - над ${fmtMoney(pause.auto_at_eur)}. Спира до края на месеца или докато `
        + 'не изключите автоматичната пауза.';
    } else {
      text = `AI работи за всички. Разход за месеца: ${fmtMoney(pause.month_cost_eur)} от ${fmtMoney(pause.budget_eur)}.`;
    }
    const main = pause.paused
      ? el('button', { type: 'button', class: 'primary small', text: 'Пусни AI отново', onclick: resumeAi })
      : el('button', { type: 'button', class: 'danger small', text: 'Пауза на AI за пилотните фирми', onclick: openPauseDialog });
    const auto = el('button', {
      type: 'button', class: 'ghost small', text: pause.auto ? 'Изключи автоматичната пауза' : 'Включи автоматичната пауза',
      onclick: () => setAutoPause(!pause.auto),
    });
    return el('section', { class: `card section emergency${pause.in_effect ? ' on' : ''}` },
      el('div', { class: 'section-head' }, el('h2', { text: 'Аварийно' }), statusChip('pause', pause.in_effect ? 'red' : 'green')),
      el('p', { text }),
      el('p', {
        class: 'muted small',
        text: `Автоматична пауза при ${fmtMoney(pause.auto_at_eur)} (90% от бюджета): ${pause.auto ? 'включена' : 'изключена'}. `
          + 'Паузата спира AI само за пилотните фирми - сканиране, асистент, ведомост, съвет, линията на деня и '
          + 'групирането на артикулите. Вашата фирма и фирмите извън пилота продължават, а всичко останало работи с '
          + 'ръчно въвеждане.',
      }),
      el('div', { class: 'row-actions start' }, main, auto));
  }

  // Read-only after the pilot: the owner of the program's switch, off until
  // the payments and the lawyer are ready.
  function plansCard(plans) {
    const on = plans.read_only_after_pilot;
    return el('section', { class: 'card section' },
      el('div', { class: 'section-head' }, el('h2', { text: 'След пилота' }),
        el('span', { class: `status ${on ? 'yellow' : 'early'}`, text: on ? 'Само за четене: включено' : 'Само за четене: изключено' })),
      el('p', {
        text: `Свършили пилота: ${count.format(plans.ended)} · основатели: ${count.format(plans.founders)} · `
          + `без платен месец: ${count.format(plans.lapsed)}.`,
      }),
      el('p', {
        class: 'muted small',
        text: on
          ? 'Фирма от пилота без платен месец след края му вижда и изтегля всичко, но не въвежда нови данни и няма AI. '
            + 'С план продължава оттам, където е спряла. Фирмите извън пилота не се засягат.'
          : 'Фирмите след пилота продължават както в пилота. Включете „само за четене“, когато плащанията и юристът са готови.',
      }),
      el('div', { class: 'row-actions start' }, el('button', {
        type: 'button', class: on ? 'ghost small' : 'primary small',
        text: on ? 'Изключи „само за четене“' : 'Включи „само за четене“', onclick: () => setReadOnly(!on),
      })));
  }

  const EVENT_KIND = { refund: 'Връщане', dispute: 'Спор' };
  const DISPUTE_END = { won: 'спечелен', lost: 'загубен', warning_closed: 'затворен' };

  // The founders' payments, and the refunds and disputes Stripe tells of -
  // to settle by hand: nothing is taken back by itself.
  function paymentsCard(payments) {
    const bought = table(
      [{ label: 'Фирма', cls: 'name' }, { label: 'Месеци', num: true }, { label: 'Сума', num: true }, { label: 'Дата' }],
      payments.purchases.map((p) => [p.name || 'Без име', count.format(p.months), fmtMoney(p.price_eur), fmtDate(p.at)]),
      'Още няма платени планове.');
    const events = table(
      [{ label: 'Фирма', cls: 'name' }, { label: 'Вид' }, { label: 'Сума', num: true }, { label: 'За', cls: 'name' },
        { label: 'Дата' }, { label: 'Уредено' }],
      payments.events.map((e) => [
        e.name || '—',
        `${EVENT_KIND[e.kind] || e.kind}${e.outcome ? ` · ${DISPUTE_END[e.outcome] || e.outcome}` : ''}`,
        fmtMoney(e.amount_eur), e.description || '—', fmtDate(e.at),
        e.settled
          ? el('button', { type: 'button', class: 'ghost small', text: 'Уредено ✓', onclick: () => settleEvent(e, false) })
          : el('button', { type: 'button', class: 'primary small', text: 'Отбележи уредено', onclick: () => settleEvent(e, true) }),
      ]),
      'Няма връщания и спорове.');
    return card('Плащания', el('div', {},
      el('h3', { class: 'subhead', text: 'Платени планове „Основател“' }), bought,
      el('h3', { class: 'subhead', text: 'Връщания и спорове' }), events,
      el('p', {
        class: 'note muted',
        text: 'При връщане или спор кредитите и платените месеци остават. Ако трябва, коригирайте кредитите от '
          + '„Кредити“ и отбележете реда като уреден. Връщането на първия платен месец се прави от Stripe.',
      })));
  }

  function renderPilot() {
    const data = state.pilot;
    const s = data.settings;
    const terms = data.terms;
    renderFlags();

    const tiles = el('div', { class: 'tiles three' },
      pilotTile('Места в пилота', `${count.format(s.joined)} от ${count.format(s.places)}`,
        `свободни: ${count.format(s.free)}`,
        el('button', { type: 'button', class: 'ghost small tile-action', text: 'Промени', onclick: openPlacesDialog })),
      pilotTile('Регистрация', s.invite_only ? 'Само с покана' : 'Отворена',
        s.invite_only ? 'Без код никой не може да се регистрира.' : 'Всеки може да се регистрира; с код влиза в пилота.',
        el('button', {
          type: 'button', class: 'ghost small tile-action',
          text: s.invite_only ? 'Отвори за всички' : 'Само с покана', onclick: toggleSignUp,
        })),
      pilotTile('Условията', `${terms.months} месеца · ${terms.credits} кредита`,
        `после „Основател“: ${fmtMoney(terms.price_eur)} на месец за ${terms.founder_months} месеца`));

    const thresholds = el('div', { class: 'thresholds' }, data.thresholds.map(thresholdCard));
    const costRule = data.thresholds.find((t) => t.key === 'ai_cost');
    const thresholdsCard = card('Праговете от събранието', el('div', {},
      thresholds,
      el('p', {
        class: 'note muted',
        text: `Жълто е до половината от прага. AI разходът е червен, ако при всички места заети ще мине месечния лимит `
          + `(над ${fmtMoney(costRule ? costRule.red_above : 0)} на фирма). Решение през 4-ия месец: 30% и повече плащат - `
          + 'втора вълна от 50 фирми; 15-30% - същите фирми още 2 месеца; под 15% - спираме.',
      })));

    const total = data.funnel.total;
    const funnelRows = data.funnel.channels.map((row) => [
      row.channel || '—', count.format(row.codes), count.format(row.registered),
      ofRegistered(row.activated, row.registered), ofRegistered(row.active_week, row.registered),
      ofRegistered(row.retained, row.registered), ofRegistered(row.yes, row.registered),
      ofRegistered(row.founders, row.registered),
    ]);
    if (data.funnel.channels.length > 1) {
      funnelRows.push(['Общо', count.format(total.codes), count.format(total.registered),
        ofRegistered(total.activated, total.registered), ofRegistered(total.active_week, total.registered),
        ofRegistered(total.retained, total.registered), ofRegistered(total.yes, total.registered),
        ofRegistered(total.founders, total.registered)]);
    }
    const funnel = card('Фуния по канали', el('div', {},
      table([
        { label: 'Канал', cls: 'name' }, { label: 'Кодове', num: true }, { label: 'Регистрирани', num: true },
        { label: 'Започнали работа', num: true }, { label: 'Активни тази седмица', num: true },
        { label: 'Всяка седмица в 3-ия месец', num: true }, { label: '„Да“ за 5,90 €', num: true },
        { label: 'Основатели', num: true },
      ], funnelRows, 'Още няма кодове и фирми в пилота.'),
      el('p', {
        class: 'note muted',
        text: `„Започнали работа“ е 10+ документа в първите 2 седмици; още в първите 2 седмици са `
          + `${count.format(total.first_weeks)}. Отговори от 6-ата седмица: „да“ ${count.format(total.yes)}, `
          + `„може би“ ${count.format(total.maybe)}, „не“ ${count.format(total.no)}.`,
      })));

    // Each code with its link and what can be done with it, in one block
    // that wraps on a phone instead of running off the screen.
    const codeList = data.codes.length
      ? el('div', { class: 'code-list' }, data.codes.map((code) => {
        const copy = el('button', { type: 'button', class: 'ghost small', text: 'Копирай връзката' });
        copy.addEventListener('click', () => copyLink(copy, code.link));
        const state_ = code.active ? (code.uses_left > 0 ? 'Работи' : 'Изчерпан') : 'Спрян';
        return el('div', { class: 'code-item' },
          el('div', { class: 'code-main' },
            el('span', { class: 'mono', text: code.code }),
            el('span', { class: `status ${code.active && code.uses_left > 0 ? 'green' : 'early'}`, text: state_ }),
            el('span', { class: 'muted small', text: `${count.format(code.uses)} от ${count.format(code.max_uses)} използвани` })),
          el('div', { text: code.channel }),
          el('div', { class: 'muted small link', text: code.link }),
          el('div', { class: 'row-actions' }, copy, el('button', {
            type: 'button', class: 'ghost small', text: code.active ? 'Спри' : 'Пусни',
            onclick: () => setCodeActive(code, !code.active),
          }), el('span', { class: 'muted small', text: `създаден ${fmtDate(code.created_at)}` })));
      }))
      : el('p', { class: 'empty', text: 'Още няма кодове. Създайте по един за всеки канал.' });
    const codes = card('Кодове за покана', codeList,
      el('button', { type: 'button', class: 'primary small', text: 'Нов код', onclick: openCodeDialog }));

    const companies = card('Фирми в пилота', table(
      [{ label: 'Фирма', cls: 'name' }, { label: 'Канал', cls: 'name' }, { label: 'От' }, { label: 'До' },
        { label: 'Документи в първите 2 седм.', num: true }, { label: 'Тази седмица' }, { label: 'Отговор' },
        { label: 'Бележка', cls: 'name' }, { label: 'План' }],
      data.companies.map((r) => [
        r.name || 'Без име', r.channel || '—', fmtDate(r.joined_at), fmtDate(r.until),
        `${count.format(r.documents_first_weeks)}${r.activated ? ' ✓' : (r.activation_known ? '' : ' · тече')}`,
        r.active_week ? 'работи' : '—', answerText(r), r.answer_note || '', planText(r),
      ]), 'Още няма фирми в пилота.'),
    data.companies.length ? exportButton(() => download(`pult-pilot-${today()}.csv`,
      ['Фирма', 'Канал', 'От', 'До', 'Документи в първите 2 седмици', 'Започнала работа', 'Работи тази седмица',
        'Всяка седмица в 3-ия месец', 'Отговор', 'Бележка', 'Основател', 'Платено до'],
      data.companies.map((r) => [
        r.name, r.channel, r.joined_at ? r.joined_at.slice(0, 10) : '', r.until ? r.until.slice(0, 10) : '',
        r.documents_first_weeks, r.activated ? 'да' : 'не', r.active_week ? 'да' : 'не',
        r.month3_weeks_done ? (r.retained ? 'да' : 'не') : '', r.answer ? ANSWER_TEXT[r.answer] : '', r.answer_note || '',
        r.founder ? 'да' : 'не', r.paid_until ? r.paid_until.slice(0, 10) : '',
      ]))) : null);

    $('tab-pilot').replaceChildren(pauseCard(data.ai_pause), tiles, thresholdsCard, plansCard(data.plans), funnel,
      paymentsCard(data.payments), codes, companies);
  }

  async function reloadPilot() {
    state.pilot = null;
    state.companies = null;
    return openTab('pilot', true);
  }

  async function changePilot(path, method, body) {
    try {
      await api(path, { method, body });
    } catch (error) {
      if (error.status === 401) return showLogin();
      window.alert(error.message);
      return false;
    }
    return true;
  }

  async function toggleSignUp() {
    const closing = !state.pilot.settings.invite_only;
    const question = closing
      ? 'Регистрацията ще бъде само с покана: без код никой няма да може да се регистрира. Продължаваме?'
      : 'Регистрацията ще бъде отворена за всички. Продължаваме?';
    if (!window.confirm(question)) return;
    if (await changePilot('/api/operator/pilot/settings', 'PUT', { invite_only: closing })) await reloadPilot();
  }

  async function setReadOnly(on) {
    const question = on
      ? `Фирмите от пилота без платен месец след края му (сега ${count.format(state.pilot.plans.lapsed)}) ще бъдат само `
        + 'за четене: виждат и изтеглят всичко, но не въвеждат нови данни и нямат AI. Продължаваме?'
      : 'Фирмите след пилота ще продължат да работят както в пилота. Продължаваме?';
    if (!window.confirm(question)) return;
    if (await changePilot('/api/operator/pilot/plans', 'PUT', { read_only_after_pilot: on })) await reloadPilot();
  }

  async function settleEvent(event, settled) {
    if (await changePilot(`/api/operator/pilot/billing-events/${encodeURIComponent(event.id)}`, 'PUT', { settled })) {
      await reloadPilot();
    }
  }

  async function setCodeActive(code, active) {
    if (!active || window.confirm(`Кодът ${code.code} ще работи отново. Продължаваме?`)) {
      if (await changePilot(`/api/operator/pilot/codes/${encodeURIComponent(code.id)}`, 'PUT', { active })) await reloadPilot();
    }
  }

  function openPauseDialog() {
    $('pause-reason').value = '';
    $('pause-error').hidden = true;
    $('pause-dialog').showModal();
    $('pause-reason').focus();
  }

  async function savePause(event) {
    event.preventDefault();
    $('pause-error').hidden = true;
    const reason = $('pause-reason').value.trim().replace(/\s+/g, ' ');
    if (reason.length < 3) return formError('pause-error', 'Напишете защо спирате AI.');
    busy($('pause-form'), true);
    try {
      await api('/api/operator/pilot/ai-pause', { method: 'PUT', body: { paused: true, reason } });
    } catch (error) {
      if (error.status === 401) {
        $('pause-dialog').close();
        return showLogin();
      }
      return formError('pause-error', error.message);
    } finally {
      busy($('pause-form'), false);
    }
    $('pause-dialog').close();
    return reloadPilot();
  }

  async function resumeAi() {
    if (!window.confirm('AI ще работи отново за пилотните фирми. Продължаваме?')) return;
    if (await changePilot('/api/operator/pilot/ai-pause', 'PUT', { paused: false })) await reloadPilot();
  }

  async function setAutoPause(on) {
    const question = on
      ? 'AI ще спира сам за пилотните фирми при 90% от месечния бюджет. Продължаваме?'
      : 'AI няма да спира сам за пилотните фирми близо до бюджета - само лимитът в конзолата на Anthropic ще го спре, '
        + 'и то за всички, вашата фирма също. Продължаваме?';
    if (!window.confirm(question)) return;
    if (await changePilot('/api/operator/pilot/ai-pause', 'PUT', { auto: on })) await reloadPilot();
  }

  function formError(id, text) {
    $(id).textContent = text;
    $(id).hidden = false;
  }

  function openCodeDialog() {
    $('pcode-channel').value = '';
    $('pcode-uses').value = '10';
    $('pcode-error').hidden = true;
    $('pcode-dialog').showModal();
    $('pcode-channel').focus();
  }

  async function saveCode(event) {
    event.preventDefault();
    $('pcode-error').hidden = true;
    const channel = $('pcode-channel').value.trim().replace(/\s+/g, ' ');
    const uses = Number.parseInt($('pcode-uses').value, 10);
    if (channel.length < 2) return formError('pcode-error', 'Напишете откъде идват фирмите с този код.');
    if (!Number.isFinite(uses) || uses < 1 || uses > 500) return formError('pcode-error', 'Броят е от 1 до 500.');
    busy($('pcode-form'), true);
    try {
      await api('/api/operator/pilot/codes', { method: 'POST', body: { channel, uses } });
    } catch (error) {
      if (error.status === 401) {
        $('pcode-dialog').close();
        return showLogin();
      }
      return formError('pcode-error', error.message);
    } finally {
      busy($('pcode-form'), false);
    }
    $('pcode-dialog').close();
    return reloadPilot();
  }

  function openPlacesDialog() {
    const s = state.pilot.settings;
    $('places-now').textContent = `Сега: ${s.joined} ${s.joined === 1 ? 'фирма' : 'фирми'} в пилота, ${s.places} места.`;
    $('places-count').value = String(s.places);
    $('places-error').hidden = true;
    $('places-dialog').showModal();
    $('places-count').focus();
  }

  async function savePlaces(event) {
    event.preventDefault();
    $('places-error').hidden = true;
    const places = Number.parseInt($('places-count').value, 10);
    if (!Number.isFinite(places) || places < 1 || places > 1000) return formError('places-error', 'Местата са от 1 до 1000.');
    if (places === state.pilot.settings.places) return formError('places-error', 'Няма какво да се промени.');
    busy($('places-form'), true);
    try {
      await api('/api/operator/pilot/settings', { method: 'PUT', body: { places } });
    } catch (error) {
      if (error.status === 401) {
        $('places-dialog').close();
        return showLogin();
      }
      return formError('places-error', error.message);
    } finally {
      busy($('places-form'), false);
    }
    $('places-dialog').close();
    return reloadPilot();
  }

  // ---------- wiring ----------

  function wire() {
    $('login-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      $('login-error').hidden = true;
      const email = $('email').value.trim();
      const password = $('password').value;
      if (!email || !password) return loginError('Въведете имейл и парола.');
      busy($('login-form'), true);
      try {
        const reply = await api('/api/auth/login', { method: 'POST', body: { email, password } });
        $('password').value = '';
        if (reply && reply.two_factor_required) {
          state.challenge = reply.challenge_token;
          $('code-hint').textContent = reply.method === 'email'
            ? (reply.code_sent === false
              ? 'Кодът не можа да бъде изпратен по имейл. Въведете един от резервните си кодове.'
              : 'Изпратихме код на имейла ви. Въведете го тук.')
            : 'Въведете кода от приложението за удостоверяване или един от резервните си кодове.';
          $('login-form').hidden = true;
          $('code-form').hidden = false;
          $('code').value = '';
          $('code').focus();
          return undefined;
        }
        return boot();
      } catch (error) {
        return loginError(error.message);
      } finally {
        busy($('login-form'), false);
      }
    });

    $('code-form').addEventListener('submit', async (event) => {
      event.preventDefault();
      $('login-error').hidden = true;
      const code = $('code').value.replace(/\s+/g, '');
      if (!code) return loginError('Въведете кода.');
      busy($('code-form'), true);
      try {
        await api('/api/auth/login/2fa', { method: 'POST', body: { challenge_token: state.challenge, code } });
        return boot();
      } catch (error) {
        return loginError(error.message);
      } finally {
        busy($('code-form'), false);
      }
    });

    $('code-back').addEventListener('click', showLogin);

    $('credit-form').addEventListener('submit', saveCredits);
    $('credit-cancel').addEventListener('click', () => $('credit-dialog').close());
    for (const chip of document.querySelectorAll('#credit-dialog .chip')) {
      chip.addEventListener('click', () => {
        $('credit-monthly').value = chip.dataset.monthly;
      });
    }
    // An old complaint goes away as soon as something is changed.
    for (const id of ['credit-monthly', 'credit-add', 'credit-reason']) {
      $(id).addEventListener('input', () => { $('credit-error').hidden = true; });
    }

    $('pcode-form').addEventListener('submit', saveCode);
    $('pcode-cancel').addEventListener('click', () => $('pcode-dialog').close());
    for (const chip of document.querySelectorAll('#pcode-dialog .chip')) {
      chip.addEventListener('click', () => {
        $('pcode-channel').value = chip.dataset.channel;
        $('pcode-channel').focus();
      });
    }
    $('pause-form').addEventListener('submit', savePause);
    $('pause-cancel').addEventListener('click', () => $('pause-dialog').close());
    for (const chip of document.querySelectorAll('#pause-dialog .chip')) {
      chip.addEventListener('click', () => {
        $('pause-reason').value = chip.dataset.reason;
        $('pause-reason').focus();
      });
    }
    $('places-form').addEventListener('submit', savePlaces);
    $('places-cancel').addEventListener('click', () => $('places-dialog').close());
    for (const chip of document.querySelectorAll('#places-dialog .chip')) {
      chip.addEventListener('click', () => { $('places-count').value = chip.dataset.places; });
    }
    for (const [form, error] of [['pcode-form', 'pcode-error'], ['places-form', 'places-error'], ['pause-form', 'pause-error']]) {
      $(form).addEventListener('input', () => { $(error).hidden = true; });
    }

    const signOut = async () => {
      try {
        await api('/api/auth/logout', { method: 'POST' });
      } catch {
        // Signed out here either way.
      }
      showLogin();
    };
    $('logout').addEventListener('click', signOut);
    $('refused-logout').addEventListener('click', signOut);

    $('refresh').addEventListener('click', async () => {
      // Everything read afresh, the pause's flag with it.
      state.pilot = null;
      state.actions = null;
      try {
        state.me = await api('/api/operator/me');
        renderFlags();
      } catch {
        // openTab below says what went wrong.
      }
      state.ai = null;
      state.companies = null;
      openTab(state.tab, true);
    });

    for (const button of document.querySelectorAll('.tabs [role="tab"]')) {
      button.addEventListener('click', () => openTab(button.dataset.tab));
    }
  }

  let resizing = null;
  window.addEventListener('resize', () => {
    clearTimeout(resizing);
    resizing = setTimeout(() => {
      if (state.tab === 'money' && state.ai && !$('panel').hidden) renderMoney();
    }, 200);
  });

  wire();
  boot();
})();
