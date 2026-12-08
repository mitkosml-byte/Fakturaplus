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
    $('flags').replaceChildren(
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
    for (const name of ['money', 'companies', 'credits']) $(`tab-${name}`).hidden = tab !== name;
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
    } catch (error) {
      if (error.status === 401) return showLogin();
      if (error.status === 403) return showRefused(error);
      container.replaceChildren(el('p', { class: 'error', text: error.message }));
      return undefined;
    }
    if (tab === 'money') renderMoney();
    else if (tab === 'companies') renderCompanies();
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
        el('tbody', {}, rows.map((cells) => el('tr', {}, cells.map((c, i) => el('td', { class: head[i].num ? 'num' : (head[i].cls || null), text: c })))))));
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
    { key: 'name', label: 'Фирма', cls: 'name', cell: (r) => r.name || 'Без име', sort: (r) => (r.name || '').toLocaleLowerCase('bg') },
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
        'Месечни кредити', 'Остават този месец', 'Допълнителни кредити'],
      visibleCompanies().map((r) => [
        r.name, r.created_at ? r.created_at.slice(0, 10) : '', r.owner_name || '', r.owner_email || '', r.members,
        r.last_activity ? r.last_activity.slice(0, 16).replace('T', ' ') : '', r.documents_month, r.documents_total,
        r.credits_used_month, csvNumber(r.ai_cost_month_eur), r.credits_monthly, r.credits_free, r.credits_purchased,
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
