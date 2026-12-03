import {read, write, readJsonFile} from './client.js';
import {byId, element, tagsText} from './dom.js';
import {kinds} from './timeline.js';

const PHASE_NAMES = {
  initial: '首次', update: '更新', repeat: '重复', resolved: '恢复', any: '任意阶段',
};
const STRATEGY_LABELS = {
  fcfs: '先到先发', priority: '时限优先', search: '搜索排程', eager: '无约束对照',
};

const state = {
  scenario: 'budget',
  capture: null,
  policy: null,
  plan: null,
  report: null,
  strategy: 'fcfs',
  selectedIndex: null,
};

function showError(message) {
  const box = byId('budget-error');
  box.textContent = message;
  box.hidden = false;
}

function hideError() {
  byId('budget-error').hidden = true;
}

function alertIds() {
  if (!state.capture) return [];
  return [...new Set([
    ...state.capture.initial.map(row => row.id),
    ...state.capture.events.map(row => row.id),
  ])].sort();
}

function receiverName(id) {
  return state.report?.receivers.find(row => row.id === id)?.name || id;
}

// ---------------------------------------------------------------------------
// 输入表单
// ---------------------------------------------------------------------------

function deadlineRow(data = {}) {
  const tr = element('tr');
  const ids = alertIds();

  const tdAlert = element('td');
  const alertSel = element('select');
  alertSel.className = 'dl-alert';
  alertSel.setAttribute('aria-label', '告警');
  alertSel.append(new Option('选择告警', ''));
  for (const id of ids) alertSel.append(new Option(id, id));
  alertSel.value = data.alert || '';
  tdAlert.append(alertSel);

  const tdPhase = element('td');
  const phaseSel = element('select');
  phaseSel.className = 'dl-phase';
  phaseSel.setAttribute('aria-label', '通知阶段');
  for (const [value, name] of Object.entries(PHASE_NAMES)) {
    phaseSel.append(new Option(name, value));
  }
  phaseSel.value = data.phase || 'initial';
  tdPhase.append(phaseSel);

  const tdBy = element('td');
  const byInput = element('input');
  byInput.type = 'number';
  byInput.className = 'dl-by';
  byInput.min = '0';
  byInput.max = String(state.capture?.duration ?? 1440);
  byInput.value = data.by ?? 3;
  byInput.setAttribute('aria-label', '最晚到达分钟');
  tdBy.append(byInput);

  const tdPriority = element('td');
  const priorityInput = element('input');
  priorityInput.type = 'number';
  priorityInput.className = 'dl-priority';
  priorityInput.min = '1';
  priorityInput.max = '99';
  priorityInput.placeholder = '自动';
  priorityInput.value = data.priority ?? '';
  priorityInput.setAttribute('aria-label', '优先数字');
  tdPriority.append(priorityInput);

  const tdDelete = element('td');
  const del = element('button', '删除', 'button light dl-del');
  del.type = 'button';
  del.setAttribute('aria-label', '删除该时限');
  del.addEventListener('click', () => tr.remove());
  tdDelete.append(del);

  tr.append(tdAlert, tdPhase, tdBy, tdPriority, tdDelete);
  return tr;
}

function renderInputs() {
  const capacity = byId('budget-capacity');
  capacity.replaceChildren();
  const savedCapacity = state.plan?.capacity || {};
  for (const receiver of state.policy.receivers) {
    const row = element('div', undefined, 'capacity-row');
    row.dataset.receiver = receiver.id;
    const label = element('label');
    const name = element('div', receiver.name, 'cap-name');
    const id = element('div', receiver.id, 'cap-id');
    label.append(name, id);
    const input = element('input');
    input.type = 'number';
    input.min = '0';
    input.max = '100';
    input.placeholder = '不限';
    input.value = savedCapacity[receiver.id] ?? '';
    input.setAttribute('aria-label', `${receiver.name} 每分钟容量`);
    label.htmlFor = `cap-${receiver.id}`;
    input.id = `cap-${receiver.id}`;
    row.append(label, input);
    capacity.append(row);
  }

  const tbody = byId('budget-deadline-rows');
  tbody.replaceChildren();
  const deadlines = state.plan?.deadlines || [];
  if (deadlines.length === 0) tbody.append(deadlineRow());
  else for (const deadline of deadlines) tbody.append(deadlineRow(deadline));

  byId('budget-material-names').replaceChildren(
    element('span', `录制：${state.capture?.name || '未载入'}`),
    element('span', `策略：${state.policy?.name || '未载入'}`),
  );
}

function collectPlan() {
  const capacity = {};
  for (const row of document.querySelectorAll('#budget-capacity .capacity-row')) {
    const raw = row.querySelector('input').value.trim();
    if (raw === '') continue;
    const value = Number(raw);
    if (!Number.isInteger(value) || value < 0 || value > 100) {
      throw new Error(`接收端 ${row.dataset.receiver} 的分钟容量须是 0 至 100 的整数`);
    }
    capacity[row.dataset.receiver] = value;
  }
  const deadlines = [];
  for (const tr of document.querySelectorAll('#budget-deadline-rows tr')) {
    const alert = tr.querySelector('.dl-alert').value;
    if (!alert) continue;
    const by = Number(tr.querySelector('.dl-by').value);
    if (!Number.isInteger(by) || by < 0) throw new Error(`告警 ${alert} 的最晚分钟须是非负整数`);
    const item = {alert, phase: tr.querySelector('.dl-phase').value, by};
    const priority = tr.querySelector('.dl-priority').value.trim();
    if (priority !== '') {
      const value = Number(priority);
      if (!Number.isInteger(value) || value < 1 || value > 99) {
        throw new Error(`告警 ${alert} 的优先数字须是 1 至 99 的整数`);
      }
      item.priority = value;
    }
    deadlines.push(item);
  }
  return {name: '值班员限额演练', capacity, deadlines};
}

// ---------------------------------------------------------------------------
// 运行与总览
// ---------------------------------------------------------------------------

async function run() {
  if (!state.capture || !state.policy) {
    showError('请先选择内置场景或导入录制与策略');
    return;
  }
  const button = byId('budget-run');
  button.disabled = true;
  hideError();
  try {
    const plan = collectPlan();
    state.plan = plan;
    state.report = await write('schedule', {
      capture: state.capture, policy: state.policy, plan,
    });
    state.selectedIndex = null;
    renderVerdict(state.report);
    renderCompare(state.report);
    renderSchedule();
  } catch (error) {
    showError(error.message);
  } finally {
    button.disabled = false;
  }
}

function renderVerdict(report) {
  const box = byId('budget-verdict');
  box.replaceChildren();
  const verdict = report.verdict;
  const banner = element('div', undefined, `verdict-banner ${verdict.status}`);
  const title = element('h2');
  title.append(document.createTextNode(
    verdict.status === 'feasible' ? '找到满足硬时限的排程'
      : verdict.status === 'infeasible' ? '容量约束下确实无解'
        : '搜索未能判定可行性'));
  banner.append(title, element('p', verdict.message));
  const search = verdict.search || {};
  if (search.nodes != null) {
    banner.append(element('div', `穷举搜索节点 ${search.nodes} / 上限 ${search.limit} · 状态 ${search.status}`, 'cert'));
  }
  for (const cert of verdict.certificate || []) {
    banner.append(element('div', cert.rule || JSON.stringify(cert), 'cert'));
  }
  const story = element('ul', undefined, 'verdict-story');
  for (const line of report.story || []) story.append(element('li', line));
  banner.append(story);
  box.append(banner);
}

function renderCompare(report) {
  const container = byId('budget-compare');
  const headers = ['排程', '硬时限', '关键最小余量', '总排队延迟(分)', '最大单组等待(分)', '最大组饥饿(分)', '通知数'];
  const grid = element('table', undefined, 'results-table compare-table');
  const head = grid.createTHead().insertRow();
  for (const title of headers) {
    const cell = element('th', title);
    cell.scope = 'col';
    head.append(cell);
  }
  const body = grid.createTBody();
  for (const row of report.comparison) {
    const tr = body.insertRow();
    const nameCell = tr.insertCell();
    if (row.available) {
      const button = element('button', row.label, 'text-link');
      button.type = 'button';
      button.addEventListener('click', () => selectStrategy(row.strategy));
      nameCell.append(button);
    } else {
      nameCell.textContent = row.label;
    }
    if (!row.available) {
      for (const text of ['—', '—', '—', '—', '—', '—']) tr.insertCell().textContent = text;
      continue;
    }
    const deadlineCell = tr.insertCell();
    deadlineCell.append(element('span',
      `${row.deadlines_met}/${row.deadlines_total}`,
      row.feasible ? 'tag-ok' : 'tag-bad'));
    tr.insertCell().textContent = row.critical_min_slack == null ? '—' : String(row.critical_min_slack);
    tr.insertCell().textContent = String(row.total_queue_wait);
    tr.insertCell().textContent = String(row.max_queue_wait);
    tr.insertCell().textContent = String(row.max_group_starvation);
    tr.insertCell().textContent = String(row.notifications);
  }
  container.replaceChildren(grid);
}

function selectStrategy(name) {
  state.strategy = name;
  const radio = document.querySelector(`input[name="bsched"][value="${name}"]`);
  if (radio) radio.checked = true;
  renderSchedule();
  byId('budget-timeline').scrollIntoView({block: 'nearest', behavior: 'smooth'});
}

// ---------------------------------------------------------------------------
// 单个排程：时限 chips、泳道、通知列表、追查
// ---------------------------------------------------------------------------

function timeMarks(duration) {
  const step = Math.max(1, Math.ceil(duration / 6));
  const marks = [];
  for (let t = 0; t < duration; t += step) marks.push(t);
  if (duration - marks.at(-1) < step / 2 && marks.length > 1) marks.pop();
  return [...marks, duration];
}

function place(node, tick, duration) {
  node.style.left = `${100 * tick / duration}%`;
  return node;
}

function renderSchedule() {
  const report = state.report;
  if (!report) return;
  const sc = report.schedules[state.strategy];
  const label = byId('budget-schedule-label');
  const chips = byId('budget-deadline-chips');
  const plot = byId('budget-timeline');
  const list = byId('budget-notices');
  const tracePanel = byId('budget-trace');
  tracePanel.hidden = true;
  state.selectedIndex = null;

  if (!sc) {
    label.textContent = `${STRATEGY_LABELS[state.strategy]}不可用`;
    chips.replaceChildren();
    plot.replaceChildren(element('p', '该排程没有可用结果。', 'empty'));
    list.replaceChildren();
    return;
  }

  label.textContent = `${STRATEGY_LABELS[state.strategy]} · ${sc.notifications.length} 条通知 · `
    + `排队延迟合计 ${sc.metrics.total_queue_wait} 分钟，最大单组等待 ${sc.metrics.max_queue_wait} 分钟`;

  chips.replaceChildren();
  for (const metric of [
    [`总延迟 ${sc.metrics.total_queue_wait}′`, sc.metrics.total_queue_wait === 0],
    [`最大组饥饿 ${sc.metrics.max_group_starvation}′`, sc.metrics.max_group_starvation <= 1],
  ]) {
    chips.append(element('span', metric[0], `dl-chip ${metric[1] ? 'met' : 'missed'}`));
  }
  if (sc.deadlines.length === 0) {
    chips.append(element('span', '未设置硬时限（容量仍生效）', 'dl-chip'));
  }
  for (const d of sc.deadlines) {
    const chip = element('span', undefined, `dl-chip ${d.met ? 'met' : 'missed'}`);
    chip.append(document.createTextNode(`${d.alert} · ${PHASE_NAMES[d.phase]} · 最晚 ${d.by}′ · 到达 `));
    chip.append(element('span', d.arrival == null ? '未送达' : `${d.arrival}′`, 'slack'));
    chip.append(document.createTextNode(` · 余量 `));
    chip.append(element('span', d.slack == null ? '—' : `${d.slack}′`, 'slack'));
    chips.append(chip);
  }

  renderTimeline(report, sc);
  renderNoticeList(sc);
}

function renderTimeline(report, sc) {
  const plot = byId('budget-timeline');
  const duration = report.duration;
  const markers = timeMarks(duration);
  plot.replaceChildren();

  const axisLine = element('div', undefined, 'chart-line chart-axis');
  const axisTrack = element('div', undefined, 'axis-track');
  axisLine.append(element('span', '分钟', 'line-label'), axisTrack);
  for (const tick of markers) {
    axisTrack.append(place(element('span', String(tick), 'tick-label'), tick, duration));
  }
  plot.append(axisLine);

  const byReceiver = new Map(report.receivers.map(r => [r.id, []]));
  sc.notifications.forEach((notice, index) => {
    byReceiver.get(notice.receiver)?.push({notice, index});
  });
  const lateIndexes = new Set(
    sc.deadlines.filter(d => d.notice_index != null && !d.met).map(d => d.notice_index));

  for (const receiver of report.receivers) {
    const line = element('div', undefined, 'chart-line');
    const track = element('div', undefined, 'track');
    line.append(element('span', receiver.name, 'line-label'), track);
    for (const tick of markers) track.append(place(element('i', undefined, 'gridline'), tick, duration));
    const rowEnds = [];
    const step = Math.max(1, Math.ceil(duration / 65));
    for (const {notice, index} of byReceiver.get(receiver.id) || []) {
      const row = rowEnds.findIndex(last => notice.tick - last >= step);
      const rowIndex = row < 0 ? rowEnds.length : row;
      rowEnds[rowIndex] = notice.tick;
      const marker = place(element('button', undefined, 'marker'), notice.tick, duration);
      marker.type = 'button';
      marker.style.top = `${20 + rowIndex * 21}px`;
      marker.setAttribute('aria-label',
        `第 ${notice.tick} 分钟 ${receiver.name} ${kinds[notice.kind]}，${notice.members.length} 个成员`);
      marker.title = `第 ${notice.tick} 分钟 · ${kinds[notice.kind]} · ${notice.group.route} ${tagsText(notice.group.tags)}`;
      marker.setAttribute('aria-pressed', 'false');
      if (lateIndexes.has(index)) marker.classList.add('late-deadline');
      marker.append(element('span', undefined, `dot kind-${notice.kind}`));
      marker.addEventListener('click', () => selectNotice(index));
      track.append(marker);
    }
    track.style.minHeight = `${Math.max(42, 19 + 21 * rowEnds.length)}px`;
    plot.append(line);
  }
}

function renderNoticeList(sc) {
  const list = byId('budget-notices');
  list.replaceChildren();
  if (sc.notifications.length === 0) {
    list.append(element('p', '该排程没有可发送的通知（搜索证明无解时搜索排程为空，请看裁决与其他策略）。', 'empty'));
    return;
  }
  sc.notifications.forEach((notice, index) => {
    const row = element('div', undefined, 'budget-notice-row');
    row.dataset.index = String(index);
    const tick = element('span', `${notice.tick}′`, 'n-tick');
    const kind = element('span', kinds[notice.kind], 'n-kind');
    const group = element('span', undefined, 'n-group');
    group.append(element('span', `${notice.group.route} · ${tagsText(notice.group.tags)}`, 'mono'));
    group.append(element('span', `　在场 ${notice.members.length}：${notice.members.join(', ') || '—'}`));
    const button = element('button', '追查原因', 'text-link trace-btn');
    button.type = 'button';
    button.addEventListener('click', () => selectNotice(index));
    row.append(tick, kind, group, button);
    row.addEventListener('click', event => {
      if (event.target.closest('button')) return;
      selectNotice(index);
    });
    list.append(row);
  });
}

function selectNotice(index) {
  state.selectedIndex = index;
  const sc = state.report?.schedules[state.strategy];
  if (!sc || !sc.notifications[index]) return;
  document.querySelectorAll('#budget-notices .budget-notice-row').forEach(row => {
    row.classList.toggle('selected', Number(row.dataset.index) === index);
  });
  document.querySelectorAll('#budget-timeline .marker').forEach(marker => {
    marker.setAttribute('aria-pressed', 'false');
  });
  const panel = byId('budget-trace');
  panel.replaceChildren();
  panel.hidden = false;
  renderTrace(panel, sc, index);
  panel.scrollIntoView({block: 'nearest', behavior: 'smooth'});
}

function traceSection(panel, title, nodes) {
  const section = element('div', undefined, 'trace-section');
  section.append(element('h4', title));
  if (nodes.length === 0) section.append(element('p', '无记录', 'trace-empty'));
  else for (const node of nodes) section.append(node);
  panel.append(section);
}

function renderTrace(panel, sc, index) {
  const notice = sc.notifications[index];
  const trace = sc.traces[index];
  const receiver = receiverName(notice.receiver);

  const head = element('h3', `第 ${notice.tick} 分钟 · ${receiver} · ${kinds[notice.kind]}（#${index + 1}）`);
  panel.append(head);
  panel.append(element('p', `${notice.group.route}　${tagsText(notice.group.tags)}`, 'mono'));

  const batch = element('div', undefined, 'alert-links');
  for (const id of notice.members) batch.append(element('code', id));
  for (const id of notice.departed) batch.append(element('code', `${id} 退出`));
  for (const id of notice.relabelled) batch.append(element('code', `${id} 标签变化`));
  panel.append(batch);

  traceSection(panel, '时钟与延期', [
    element('p', `组时钟合格分钟（按现行成员与发送锚点）：${trace.earliest_tick}′；连续合格起点：${trace.eligible_since}′；实际发送：${trace.tick}′；排队等待：${trace.queue_wait} 分钟。`),
    ...(trace.deferrals.length
      ? trace.deferrals.map(d => {
          const li = element('p');
          li.textContent = `第 ${d.tick} 分钟 ${d.receiver} 容量 ${d.capacity == null ? '不限' : d.capacity}：${d.contenders} 个合格组共享额度，本组排序第 ${d.position} 未获槽位；该分钟发出：${
            d.sent.map(ref => `${ref.route}(${tagsText(ref.tags)})`).join('；') || '无'}`;
          return li;
        })
      : [element('p', '没有容量顺延：该通知在达到组时钟合格分钟的当分钟即获得发送槽位。')]),
  ]);

  const changeNodes = [];
  for (const change of trace.member_changes) {
    const box = element('div', undefined, `trace-mut${change.during_queue ? ' queue' : ''}`);
    const line = element('div');
    line.append(document.createTextNode(`第 ${change.tick} 分钟成员变化`));
    if (change.during_queue) line.append(element('span', ' · 排队等待期间', 'tag-bad'));
    const parts = [];
    if (change.joined.length) parts.push(`并入 ${change.joined.join(', ')}`);
    if (change.departed.length) parts.push(`退出 ${change.departed.join(', ')}`);
    if (change.relabelled.length) parts.push(`标签变化 ${change.relabelled.join(', ')}`);
    line.append(document.createTextNode(`：${parts.join('；') || '标签核对'}`));
    box.append(line);
    const causeEvents = change.causes?.events || [];
    if (causeEvents.length) {
      box.append(element('div', `录制事件：${causeEvents.map(e => `${e.id} ${e.kind === 'firing' ? '触发' : '恢复'}`).join('、')}`));
    }
    const decisions = change.causes?.decisions || [];
    for (const d of decisions) {
      const evidence = [
        d.visible ? '可见可发送' : '受阻',
        d.route ? `路由 ${d.route}→${d.receiver}` : '已离开活跃集',
        ...(d.mutes || []).map(m => `静默 ${m}`),
        ...(d.inhibitors || []).map(i => `抑制 ${i.rule}←${i.root}`),
      ].join(' · ');
      box.append(element('div', `裁决：${d.alert} — ${evidence}`));
    }
    changeNodes.push(box);
  }
  traceSection(panel, '成员变化原因（截至实际发送分钟）', changeNodes);
}

// ---------------------------------------------------------------------------
// 视图切换与初始化
// ---------------------------------------------------------------------------

export function switchView(view) {
  const budget = view === 'budget';
  byId('view-budget').hidden = !budget;
  byId('view-replay').hidden = budget;
  byId('tab-budget').classList.toggle('active', budget);
  byId('tab-replay').classList.toggle('active', !budget);
  byId('tab-budget').setAttribute('aria-pressed', String(budget));
  byId('tab-replay').setAttribute('aria-pressed', String(!budget));
  if (budget && !state.report && state.capture) run();
}

async function loadScenario(name) {
  state.scenario = name;
  if (name === 'custom') return;
  hideError();
  try {
    const sample = await read(`sample?name=${encodeURIComponent(name)}`);
    state.capture = sample.capture;
    state.policy = sample.policy;
    state.plan = sample.plan;
    byId('budget-material-title').textContent = `${sample.capture.name} · ${sample.plan.name || '限额演练'}`;
    renderInputs();
    await run();
  } catch (error) {
    showError(error.message);
  }
}

function bindFileInput(inputId, kind) {
  byId(inputId).addEventListener('change', async event => {
    const file = event.target.files[0];
    event.target.value = '';
    if (!file) return;
    try {
      const doc = await readJsonFile(file);
      if (kind === 'capture') state.capture = doc;
      else state.policy = doc;
      byId('budget-scenario').value = 'custom';
      if (!state.plan) state.plan = {capacity: {}, deadlines: []};
      byId('budget-material-title').textContent = `${doc.name || '导入材料'} · 自定义限额`;
      renderInputs();
      await run();
    } catch (error) {
      showError(error.message);
    }
  });
}

export function initBudget() {
  byId('tab-budget').addEventListener('click', () => switchView('budget'));
  byId('tab-replay').addEventListener('click', () => switchView('replay'));
  byId('budget-run').addEventListener('click', () => run());
  byId('budget-add-deadline').addEventListener('click', () => {
    byId('budget-deadline-rows').append(deadlineRow());
  });
  byId('budget-scenario').addEventListener('change', event => loadScenario(event.target.value));
  document.querySelectorAll('input[name="bsched"]').forEach(radio => {
    radio.addEventListener('change', () => {
      state.strategy = document.querySelector('input[name="bsched"]:checked').value;
      state.selectedIndex = null;
      renderSchedule();
    });
  });
  bindFileInput('budget-capture-file', 'capture');
  bindFileInput('budget-policy-file', 'policy');
  loadScenario('budget');
}
