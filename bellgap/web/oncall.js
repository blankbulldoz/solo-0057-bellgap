import {read, readJsonFile, write} from './client.js';
import {byId, element, empty, table} from './dom.js';

const state = {bundle: null, planId: null, result: null, context: null};

const kindNames = {initial: '首次', update: '更新', repeat: '重复', resolved: '恢复'};
const statusNames = {unique: '唯一当班', shared: '多人同时有效', uncovered: '排班空窗'};

function anchorInput() {
  return {timezone: byId('oncall-tz').value.trim(), start: byId('oncall-start').value.trim()};
}

function currentContext() {
  // 与主工作台保持同一份录制与策略
  const materials = window.__bellgapMaterials?.();
  if (!materials?.capture || !materials?.policy) {
    throw new Error('请先在上方载入录制与策略');
  }
  return {
    capture: materials.capture.id || materials.capture.document,
    policy: materials.policy.id || materials.policy.document,
  };
}

async function loadDrillSample(name) {
  const sample = await read(`sample?name=${name}`);
  const capture = await write('items', {kind: 'capture', document: sample.capture});
  const policy = await write('items', {kind: 'policy', document: sample.policy});
  const roster = await write('items', {kind: 'roster', document: sample.roster});
  byId('oncall-tz').value = sample.anchor.timezone;
  byId('oncall-start').value = sample.anchor.start;
  await window.__bellgapUseMaterials?.({
    capture, policy,
    candidate: policy,
  });
  await refreshRosterOptions(roster.id);
  await expandPlans();
}

async function refreshRosterOptions(selected) {
  const catalog = await read('items?kind=roster');
  const select = byId('oncall-roster');
  select.replaceChildren();
  if (!catalog.items.length) {
    select.append(new Option('暂无已保存值班表', ''));
    return;
  }
  for (const item of catalog.items) {
    select.append(new Option(item.name, item.id));
  }
  if (selected) select.value = selected;
}

function renderAmbiguity(bundle) {
  const box = byId('oncall-plans');
  if (!bundle.ambiguities.length) {
    const note = element('p', '值班表所有本地交接时间均对应唯一真实时点，无需选择。', 'ambiguity-note');
    box.append(note);
    return;
  }
  for (const item of bundle.ambiguities) {
    const lines = item.options.map(option =>
      `fold=${option.fold} → ${option.utc}（UTC${formatOffset(option.offset_seconds)}）`).join('　');
    const note = element('p',
      `交接点歧义：值班段 ${item.shift} 的本地 ${item.local} 对应两个真实时点：${lines}`,
      'ambiguity-note');
    box.append(note);
  }
}

function formatOffset(seconds) {
  const sign = seconds < 0 ? '-' : '+';
  const total = Math.abs(seconds) / 60;
  return `${sign}${String(Math.floor(total / 60)).padStart(2, '0')}:${String(total % 60).padStart(2, '0')}`;
}

function renderPlans(bundle) {
  const box = byId('oncall-plans');
  box.replaceChildren();
  renderAmbiguity(bundle);
  for (const plan of bundle.plans) {
    const card = element('div', undefined, 'plan-card');
    if (plan.id === state.planId) card.classList.add('selected');
    const heading = element('h3');
    heading.append(element('span', plan.label), element('span', plan.id.slice(0, 10), 'fold'));
    card.append(heading);
    const basis = element('p', plan.fold_basis
      .map(row => `${row.shift}: 起fold${row.start_fold}/止fold${row.end_fold}`).join(' · '), 'fold');
    card.append(basis);
    const button = element('button', bundle.needs_choice ? '选择并据此重放' : '据此重放', 'button light');
    button.type = 'button';
    button.addEventListener('click', () => choosePlan(plan.id));
    card.append(button);
    box.append(card);
  }
}

async function expandPlans() {
  const context = currentContext();
  state.context = context;
  const roster = byId('oncall-roster').value;
  if (!roster) throw new Error('请先导入并保存值班表');
  state.bundle = await write('oncall/plans', {...context, anchor: anchorInput(), roster});
  state.planId = state.bundle.needs_choice ? null : state.bundle.plans[0].id;
  state.result = null;
  byId('oncall-plans').replaceChildren();
  renderPlans(state.bundle);
  empty(byId('oncall-result'), state.bundle.needs_choice
    ? '存在多个可能的交接点，请明确选择一个方案后重放。'
    : '方案唯一，点击重放查看归属。');
  if (!state.bundle.needs_choice) await choosePlan(state.planId);
}

async function choosePlan(planId) {
  if (!state.bundle) return;
  state.planId = planId;
  renderPlans(state.bundle);
  const result = await write('oncall/replay', {
    ...state.context, anchor: anchorInput(), roster: byId('oncall-roster').value, plan_id: planId,
  });
  state.result = result;
  byId('oncall-seal').hidden = false;
  byId('oncall-receipt').hidden = true;
  renderResult(result);
}

async function sealDrill() {
  if (!state.planId) return;
  const saved = await write('oncall/seal', {
    ...state.context, anchor: anchorInput(),
    roster: byId('oncall-roster').value, plan_id: state.planId,
  });
  const link = byId('oncall-receipt');
  link.href = `/api/receipt/${saved.id}`;
  link.hidden = false;
  link.textContent = `下载值班演练档案 · ${saved.receipt.slice(0, 12)}`;
}

function renderResult(result) {
  const box = byId('oncall-result');
  box.replaceChildren();
  const metrics = element('div', undefined, 'oncall-metrics');
  const counts = result.summary.by_kind;
  for (const [kind, label] of Object.entries(kindNames)) {
    metrics.append(metric(counts[kind] || 0, `${label}通知`));
  }
  for (const [status, label] of Object.entries(statusNames)) {
    metrics.append(metric(result.summary.by_status[status] || 0, label));
  }
  box.append(metrics);

  const rows = result.notifications.map(notice => [
    `${notice.sent_local}`,
    `${notice.sent_utc}`,
    kindNames[notice.kind],
    notice.receiver,
    notice.oncall_names.length ? notice.oncall_names.join('、') : '—',
    statusCell(notice),
    notice.on_boundary ? element('span', '交接边界', 'pill boundary') : element('span', '段内', 'pill normal'),
  ]);
  table(box, ['本地发送', 'UTC 发送', '种类', '接收端', '当班人', '归属状态', '边界'], rows, '录制内没有产生通知。');
  const tableNode = box.querySelector('.results-table');
  if (tableNode) tableNode.classList.add('oncall-table');

  renderCoverage(box, result);
  renderHandovers(box, result);
  renderBasis(box, result);
}

function metric(count, label) {
  const node = element('div', undefined, 'metric');
  node.append(element('strong', count), element('span', label));
  return node;
}

function statusCell(notice) {
  const cell = element('td', statusNames[notice.oncall_status]);
  cell.classList.add(`status-${notice.oncall_status}`);
  cell.title = notice.attribution_note;
  return cell;
}

function renderCoverage(box, result) {
  for (const row of result.coverage) {
    for (const gap of row.gaps) {
      box.append(element('p',
        `排班空窗 · ${row.receiver} · 第 ${gap.from_tick}–${gap.to_tick} 分钟（${gap.from_local} 起）`,
        'coverage-line'));
    }
    for (const overlap of row.overlaps) {
      box.append(element('p',
        `多人同时有效 · ${row.receiver} · 第 ${overlap.from_tick}–${overlap.to_tick} 分钟 · 班次 ${overlap.shifts.join('、')}`,
        'coverage-line'));
    }
  }
}

function renderHandovers(box, result) {
  if (!result.group_handovers.length) return;
  box.append(element('h3', '同通知组跨交接序列（旧告警仍在同组）'));
  for (const handover of result.group_handovers) {
    const text = `${handover.receiver} / ${handover.route}：` +
      handover.sequence.map(step => `${step.oncall.join('、') || '空窗'}@${step.from_tick}分`).join(' → ');
    box.append(element('p', text, 'handover-line'));
  }
}

function renderBasis(box, result) {
  const anchor = result.anchor;
  const basis = element('p',
    `有效时间依据：起点 ${anchor.start}（${anchor.timezone}）= ${anchor.start_utc}；` +
    `采用方案 ${result.plan.label}，班次 fold 依据已随结果封存。`,
    'coverage-line');
  box.append(basis);
}

export async function mountOncall(getMaterials, useMaterials) {
  window.__bellgapMaterials = getMaterials;
  window.__bellgapUseMaterials = useMaterials;
  await refreshRosterOptions();
  const sampleBox = byId('oncall-sample');
  for (const [name, label] of [['handoff', '凌晨交接样例'], ['fallback', '时钟回拨样例']]) {
    const button = element('button', label, 'text-link');
    button.type = 'button';
    button.addEventListener('click', () => loadDrillSample(name).catch(error => {
      byId('error').textContent = error.message;
      byId('error').hidden = false;
    }));
    sampleBox.append(button);
  }
  byId('oncall-form').addEventListener('submit', event => {
    event.preventDefault();
    expandPlans().catch(error => {
      byId('error').textContent = error.message;
      byId('error').hidden = false;
    });
  });
  byId('oncall-roster-file').addEventListener('change', async event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    const document = await readJsonFile(file);
    const saved = await write('items', {kind: 'roster', document});
    await refreshRosterOptions(saved.id);
  });
  byId('oncall-seal').addEventListener('click', () => sealDrill().catch(error => {
    byId('error').textContent = error.message;
    byId('error').hidden = false;
  }));
}
