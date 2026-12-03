import {byId, element, empty, table, textButton} from './dom.js';
import {read, write} from './client.js';

const STEMS = ['甲', '乙', '丙', '丁', '戊', '己', '庚', '辛'];

const state = {sample: null, brief: null, lastBrief: null, result: null};
let hooks = {};

function conditionRowText(row) {
  const op = row.op;
  if (op === 'eq') return `${row.key}=${row.value === '' ? '空字符串' : row.value}`;
  if (op === 'neq') return `${row.key}≠${row.value === '' ? '空字符串' : row.value}`;
  if (op === 'present') return `${row.key} 存在`;
  return `${row.key} 缺失`;
}

function conditionText(cond) {
  return (cond || []).map(conditionRowText).join(' 且 ');
}

function rangeText(range) {
  return `[${range.start}, ${range.end}) 分钟`;
}

function receiverName(result, id) {
  return result.receiver_names?.[id] || result.receivers?.find(row => row.id === id)?.name || id;
}

function setStatus(kind, text) {
  const box = byId('maint-status');
  box.hidden = false;
  box.className = `maint-status status-${kind}`;
  box.replaceChildren();
  box.append(element('strong', {
    running: '正在搜索', deliverable: '可交付', infeasible: '无可交付方案',
    indeterminate: '搜索范围不足', error: '拟定失败', info: '提示',
  }[kind] || '提示'));
  box.append(document.createTextNode(`　${text}`));
}

function clearStatus() {
  byId('maint-status').hidden = true;
}

function renderScope() {
  const brief = state.brief;
  const panel = byId('maint-scope');
  panel.replaceChildren();
  const captureName = state.sample?.capture?.name || '';
  const rows = [
    ['录制', captureName],
    ['允许静默对象', brief.maintenance.objects.map(obj =>
      `${obj.id ? obj.id + '：' : ''}${conditionText(obj.match)}`).join('　｜　')],
    ['允许时间范围', brief.maintenance.ranges.map(rangeText).join('　、　')],
    ['保护清单', brief.protection.map(row =>
      `${row.alert} → ${state.sample.policy.receivers.find(r => r.id === row.receiver)?.name || row.receiver} · 最晚第 ${row.deadline} 分钟首达`).join('　｜　')],
  ];
  for (const [label, value] of rows) {
    const row = element('div', undefined, 'scope-row');
    row.append(element('span', label, 'scope-label'), element('span', value, 'scope-value'));
    panel.append(row);
  }
}

function renderKeyChecks(checkedKeys) {
  const box = byId('maint-key-checks');
  box.replaceChildren();
  const shared = new Set(state.brief.shared_keys || []);
  for (const key of state.brief.allowed_keys) {
    const label = element('label', undefined, 'key-check');
    const input = document.createElement('input');
    input.type = 'checkbox';
    input.value = key;
    input.checked = checkedKeys ? checkedKeys.includes(key) : true;
    label.append(input, document.createTextNode(key));
    if (shared.has(key)) label.append(element('em', '共享标签', 'shared-tag'));
    box.append(label);
  }
}

function checkedKeys() {
  return [...document.querySelectorAll('#maint-key-checks input:checked')].map(input => input.value);
}

function syncKeyChecks(keys) {
  for (const input of document.querySelectorAll('#maint-key-checks input')) {
    input.checked = keys.includes(input.value);
  }
}

function buildBrief(overrides) {
  const formKeys = checkedKeys();
  const brief = JSON.parse(JSON.stringify(state.brief));
  brief.allowed_keys = formKeys.length ? formKeys : brief.allowed_keys;
  const maxWindows = byId('maint-max-windows').valueAsNumber;
  const budget = byId('maint-budget').valueAsNumber;
  if (Number.isInteger(maxWindows)) brief.max_windows = maxWindows;
  if (Number.isInteger(budget)) brief.search = {...brief.search, max_combos: budget};
  return Object.assign(brief, overrides || {});
}

async function loadExample() {
  try {
    const sample = await read('sample?name=riverside-maint');
    state.sample = sample;
    state.brief = sample.brief;
    renderScope();
    renderKeyChecks();
    byId('maint-max-windows').value = state.brief.max_windows;
    byId('maint-budget').value = state.brief.search.max_combos;
    await runPlan();
  } catch (error) {
    setStatus('error', error.message);
  }
}

async function runPlan(overrides) {
  if (!state.sample) return;
  const brief = buildBrief(overrides);
  if (overrides && overrides.allowed_keys) syncKeyChecks(overrides.allowed_keys);
  state.lastBrief = brief;
  const submit = byId('maint-submit');
  submit.disabled = true;
  setStatus('running', '正在用现行策略逐窗预演并枚举候选，录制越复杂耗时越长…');
  byId('maint-results').replaceChildren();
  try {
    const result = await write('maintenance/plan', {
      capture: state.sample.capture, policy: state.sample.policy, brief,
    });
    state.result = result;
    renderPlan(result);
  } catch (error) {
    setStatus('error', error.message);
  } finally {
    submit.disabled = false;
  }
}

function searchEvidenceText(result) {
  const s = result.search;
  const strategy = s.strategy === 'exhaustive' ? '完整枚举' : '单窗穷尽 + 多样池组合';
  const scope = s.complete
    ? `已穷尽候选目录（检查 ${s.examined} 个草案）`
    : `已检查 ${s.examined} 个草案；候选目录共 ${s.grammar_windows} 个窗口、${s.grammar_combos} 种窗口集合，本次为预算内搜索（${strategy}，预算 ${s.budget}）`;
  return `${scope}；条件合取 ${s.catalog_selectors} 种、区间端点 ${s.catalog_intervals} 组（${s.interval_granularity === 'minute' ? '逐分钟' : '边界对齐'}），拆窗候选 ${s.fragment_splits} 个`;
}

function renderStatusBanner(result) {
  const box = element('div', undefined, `plan-banner banner-${result.status}`);
  const titles = {
    deliverable: `找到 ${result.candidates.length} 个可交付草案`,
    infeasible: '没有可交付方案（搜索范围已穷尽）',
    indeterminate: '搜索范围不足以确认是否存在可交付方案',
  };
  box.append(element('h3', titles[result.status] || '拟定完成'));
  box.append(element('p', searchEvidenceText(result), 'banner-evidence'));
  if (result.status === 'infeasible') {
    box.append(element('p', '所有获准窗口组合都至少违反一条保护时限；下方“最近反例”给出实际首达与根抑制证据，可据此放宽时限、增加授权键或调整维护范围。', 'banner-note'));
  }
  if (result.status === 'indeterminate') {
    box.append(element('p', '预算在枚举完成前耗尽，已检查的草案中没有可行解，但不能排除未检查组合；请提高组合预算或收窄授权范围后重跑。', 'banner-note'));
  }
  return box;
}

function protectionTable(container, rows, names) {
  table(container, ['保护告警', '接收端', '时限', '现行首达', '草案首达', '判定'], rows.map(row => [
    row.alert, names[row.receiver] || row.receiver, `≤ ${row.deadline} 分钟`,
    row.baseline_first === null || row.baseline_first === undefined ? '录制内未达' : `${row.baseline_first} 分钟`,
    row.first === null || row.first === undefined ? '录制内未达' : `${row.first} 分钟`,
    element('span', row.ok ? '✓ 兑现' : '✗ 超时', `guard-badge ${row.ok ? 'ok' : 'bad'}`),
  ]), '该草案没有保护清单。');
}

function windowsBlock(windows) {
  const wrap = element('div', undefined, 'window-list');
  for (const win of windows) {
    const chip = element('div', undefined, 'window-chip');
    chip.append(element('span', `[${win.start}, ${win.end})`, 'mono window-time'));
    chip.append(element('span', conditionText(win.match), 'mono window-match'));
    if (win.reason) chip.append(element('span', win.reason, 'window-reason'));
    wrap.append(chip);
  }
  return wrap;
}

function metricChips(metrics) {
  const items = [
    [`维护成员通知 ${metrics.maint_members_before} → ${metrics.maint_members_after}`, metrics.maint_reduced > 0 ? `压掉 ${metrics.maint_reduced} 条` : '未净减少'],
    ['成员分钟增减', `减少 ${metrics.removed_members} / 新增 ${metrics.added_members}`],
    ['条件可命中的范围外身份', String(metrics.scope_out_count)],
    ['窗口条数', String(metrics.windows)],
  ];
  const wrap = element('div', undefined, 'metric-chips');
  for (const [label, value] of items) {
    const chip = element('div', undefined, 'metric-chip');
    chip.append(element('span', label), element('strong', value));
    wrap.append(chip);
  }
  return wrap;
}

function groupByReceiver(records) {
  const byReceiver = new Map();
  for (const record of records) {
    if (!byReceiver.has(record.receiver)) byReceiver.set(record.receiver, new Map());
    const byTick = byReceiver.get(record.receiver);
    if (!byTick.has(record.tick)) byTick.set(record.tick, []);
    byTick.get(record.tick).push(record);
  }
  return [...byReceiver.entries()].map(([receiver, ticks]) => ({
    receiver, ticks: [...ticks.entries()].sort((a, b) => a[0] - b[0]),
  }));
}

function diffBlock(candidate, direction) {
  const records = direction === 'removed' ? candidate.diff.removed : candidate.diff.added;
  const block = element('div', undefined, `diff-block diff-${direction}`);
  block.append(element('h5', direction === 'removed' ? '实际减少的分钟与通知成员' : '新增或移位的分钟与成员'));
  if (!records.length) {
    block.append(element('p', direction === 'removed' ? '没有成员通知被减少。' : '没有新增成员通知。', 'empty-inline'));
    return block;
  }
  for (const group of groupByReceiver(records)) {
    const lane = element('div', undefined, 'diff-lane');
    lane.append(element('span', receiverName(candidate, group.receiver), 'diff-receiver'));
    const minutes = element('div', undefined, 'diff-minutes');
    for (const [tick, rows] of group.ticks) {
      const minute = element('span', undefined, 'diff-minute');
      minute.append(element('em', `第 ${tick} 分钟`));
      for (const row of rows) {
        const button = textButton(row.alert, () => hooks.onAlert?.({
          candidate, alert: row.alert,
          capture: state.sample.capture, policy: state.sample.policy,
        }));
        button.title = `${row.kind} 通知 · ${row.route}${Object.keys(row.tags || {}).length ? ' · ' + Object.entries(row.tags).map(([k, v]) => `${k}=${v}`).join(' ') : ''}`;
        minute.append(button);
      }
      minutes.append(minute);
    }
    lane.append(minutes);
    block.append(lane);
  }
  if ((direction === 'removed' && candidate.diff.removed_truncated)
      || (direction === 'added' && candidate.diff.added_truncated)) {
    block.append(element('p', '记录过多，仅展示前 300 条；完整对照可用“预演”后在时间线核对。', 'empty-inline'));
  }
  return block;
}

function evidenceBlock(candidate) {
  const details = element('details', undefined, 'evidence-details');
  const summary = element('summary', '根抑制与静默证据');
  details.append(summary);
  const list = element('div', undefined, 'evidence-list');
  for (const row of candidate.evidence || []) {
    const item = element('div', undefined, 'evidence-row');
    item.append(element('strong', `${row.alert} → ${receiverName(candidate, row.receiver)}`));
    item.append(document.createTextNode(`　最早可裁决可见：${row.earliest_visible_tick === null ? '录制内不可见' : `第 ${row.earliest_visible_tick} 分钟`}；草案首达：${row.first === null ? '未达' : `第 ${row.first} 分钟`}（时限 ≤ ${row.deadline}）`));
    if (!row.roots.length) {
      item.append(element('p', '录制内没有同域根抑制证据。', 'empty-inline'));
    }
    for (const root of row.roots) {
      const rootLine = element('p', undefined, 'root-evidence');
      rootLine.append(document.createTextNode(`抑制规则 ${root.rule} ← 根 ${root.root}：抑制分钟区间 ${JSON.stringify(root.inhibited_ranges)}`));
      if (root.root_silenced_ranges.length) {
        rootLine.append(document.createTextNode(`；根在 ${JSON.stringify(root.root_silenced_ranges)} 被静默（${root.mute_ids.join('、')}）仍持续抑制 —— ${root.note}`));
      } else {
        rootLine.append(document.createTextNode(`；${root.note}`));
      }
      item.append(rootLine);
    }
    list.append(item);
  }
  details.append(list);
  return details;
}

function effectsTable(candidate) {
  if (!candidate.first_effects?.length) return null;
  const wrap = element('details', undefined, 'effects-details');
  wrap.append(element('summary', `首达变化（${candidate.first_effects.length} 条告警-接收端）`));
  const container = element('div', undefined, 'table-scroll');
  table(container, ['告警', '接收端', '现行首达', '草案首达'], candidate.first_effects.map(row => [
    textButton(row.alert, () => hooks.onAlert?.({
      candidate, alert: row.alert,
      capture: state.sample.capture, policy: state.sample.policy,
    })),
    receiverName(candidate, row.receiver),
    row.before === null || row.before === undefined ? '未通知' : `${row.before} 分钟`,
    row.after === null || row.after === undefined ? '未通知' : `${row.after} 分钟`,
  ]));
  wrap.append(container);
  return wrap;
}

function candidateCard(candidate, options = {}) {
  const card = element('article', undefined, `maint-candidate ${options.counter ? 'is-counter' : 'is-feasible'}`);
  const header = element('header', undefined, 'candidate-head');
  const titleWrap = element('div');
  titleWrap.append(element('h4', candidate.title));
  const badge = element('span', options.counter ? '✗ 未过保护' : '✓ 保护兑现',
    `guard-badge ${options.counter ? 'bad' : 'ok'}`);
  titleWrap.append(badge);
  header.append(titleWrap);
  const actions = element('div', undefined, 'candidate-actions');
  const rehearse = element('button', '预演此草案', 'button light');
  rehearse.type = 'button';
  rehearse.addEventListener('click', () => hooks.onRehearse?.({
    candidate, capture: state.sample.capture, policy: state.sample.policy,
  }));
  actions.append(rehearse);
  if (!options.counter) {
    const register = element('button', '登记草案', 'button dark');
    register.type = 'button';
    register.addEventListener('click', () => registerCandidate(candidate, register, card));
    actions.append(register);
  }
  header.append(actions);
  card.append(header);
  card.append(windowsBlock(candidate.windows));
  card.append(metricChips(candidate.metrics));

  const guardWrap = element('div', undefined, 'table-scroll');
  protectionTable(guardWrap, candidate.protection, candidate.receiver_names);
  card.append(guardWrap);

  const effects = effectsTable(candidate);
  if (effects) card.append(effects);

  const diffs = element('div', undefined, 'diff-grid');
  diffs.append(diffBlock(candidate, 'removed'), diffBlock(candidate, 'added'));
  card.append(diffs);
  if (candidate.evidence) card.append(evidenceBlock(candidate));

  const registerLine = element('p', undefined, 'register-line');
  card.append(registerLine);
  return card;
}

async function registerCandidate(candidate, button, card) {
  button.disabled = true;
  const original = button.textContent;
  button.textContent = '登记中…';
  try {
    const brief = state.lastBrief || state.brief;
    const reg = await write('maintenance/register', {
      capture: state.sample.capture, policy: state.sample.policy, brief,
      windows: candidate.windows.map(win => ({
        start: win.start, end: win.end, match: win.match, reason: win.reason,
      })),
      note: '维护静默拟定入口登记',
    });
    hooks.onRegistered?.(reg, candidate);
    const line = card.querySelector('.register-line');
    line.className = 'register-line ok';
    line.textContent = `已登记草案 ${reg.id.slice(0, 12)}；对应策略 ${reg.policy_id.slice(0, 12)}，已写入本机材料库，可在右侧“材料历史 → 维护草案”取回复算。`;
    button.textContent = '已登记 ✓';
  } catch (error) {
    button.disabled = false;
    button.textContent = original;
    const line = card.querySelector('.register-line');
    line.className = 'register-line bad';
    line.textContent = `登记被拒绝：${error.message}`;
  }
}

function comparisonTable(result) {
  const rows = [];
  for (const candidate of result.candidates) {
    const guardText = candidate.protection.map(p =>
      `${p.alert.replace(/-north$/, '')}:${p.first === null ? '未达' : p.first}/${p.deadline}${p.ok ? '✓' : '✗'}`).join('　');
    rows.push([
      textButton(candidate.title, () => {
        document.getElementById(`card-${candidate.id}`)?.scrollIntoView({behavior: 'smooth', block: 'start'});
      }),
      `${candidate.metrics.windows} 窗`,
      `${candidate.metrics.maint_members_before}→${candidate.metrics.maint_members_after}（压 ${candidate.metrics.maint_reduced}）`,
      `−${candidate.metrics.removed_members} / +${candidate.metrics.added_members}`,
      String(candidate.metrics.scope_out_count),
      element('span', guardText, 'guard-summary'),
    ]);
  }
  const wrap = element('div', undefined, 'table-scroll comparison');
  table(wrap, ['候选方案', '窗口', '维护成员通知', '成员分钟增减', '外溢身份', '首达/时限（✓兑现）'], rows);
  return wrap;
}

function renderPlan(result) {
  clearStatus();
  const box = byId('maint-results');
  box.replaceChildren(renderStatusBanner(result));

  if (result.candidates.length) {
    const compareCard = element('section', undefined, 'maint-section');
    compareCard.append(element('h3', '候选方案取舍对照'));
    compareCard.append(comparisonTable(result));
    box.append(compareCard);

    const cards = element('section', undefined, 'maint-cards');
    result.candidates.forEach((candidate, index) => {
      const card = candidateCard(candidate);
      card.id = `card-${candidate.id}`;
      cards.append(card);
    });
    box.append(cards);
  }

  if (result.status === 'deliverable') {
    const witnesses = [result.aggressive, ...(result.counterexamples || [])].filter(Boolean);
    if (witnesses.length) {
      const section = element('section', undefined, 'maint-section counter-section');
      section.append(element('h3', '未通过保护的反例（点击预演可核对时序）'));
      for (const view of witnesses) {
        section.append(candidateCard(view, {counter: true}));
      }
      box.append(section);
    }
  } else if (result.nearest) {
    const section = element('section', undefined, 'maint-section counter-section');
    section.append(element('h3', '最接近交付的证据（已检查候选中的最优反例）'));
    section.append(candidateCard(result.nearest, {counter: true, nearest: true}));
    box.append(section);
  }

  if (!result.candidates.length && result.status !== 'deliverable') {
    // 状态横幅与最近反例已给出完整证据；这里补一句下一步建议。
    const advice = element('p', undefined, 'maint-advice');
    advice.textContent = result.status === 'infeasible'
      ? '结论：在值班员给定的标签键、窗口条数、时间范围与保护时限内，搜索空间已全部检查仍无交付草案；现行策略未被改动，可调整授权或时限后重新拟定。'
      : '结论：本次搜索受组合预算限制未覆盖全部候选，不能判定无解；请提高“搜索组合预算”、放宽窗口上限或收窄标签键后重跑，并用同一入口对比。';
    box.append(advice);
  }
}

export function initMaintenance(callbacks) {
  hooks = callbacks || {};
  byId('maint-load-sample').addEventListener('click', () => loadExample());
  byId('maint-form').addEventListener('submit', event => {
    event.preventDefault();
    runPlan();
  });
  byId('maint-tight-windows').addEventListener('click', () => runPlan({max_windows: 1}));
  byId('maint-tight-keys').addEventListener('click', () => {
    const keys = state.brief?.shared_keys?.length ? state.brief.shared_keys : ['cluster', 'service'];
    syncKeyChecks(keys);
    runPlan({allowed_keys: keys});
  });
  byId('goto-maint')?.addEventListener('click', () => {
    byId('maintenance-panel').scrollIntoView({behavior: 'smooth', block: 'start'});
  });
  loadExample();
}
