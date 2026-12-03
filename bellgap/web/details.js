import {byId, element, empty, table, tagsText, textButton} from './dom.js';
import {kinds, showBatch} from './timeline.js';

const minute = tick => tick === null ? '未通知' : `${tick} 分钟`;
const asCode = value => element('span', value, 'mono');
const sideNames = {before: '现行', after: '候选'};
const relationNames = {
  delay: '同端延迟', reroute: '改道', missing: '区间内无发送',
  same: '首达一致', later: '后续批次不同', absent: '区间内无发送',
};

function lineageScope(lineage) {
  return lineage ? new Set(lineage.episodes.map(row => row.alert)) : null;
}

export function renderEffects(effects, reports, lineage, chooseAlert) {
  const names = Object.fromEntries(reports.flatMap(report => report.receivers.map(row => [row.id, row.name])));
  const scope = lineageScope(lineage);
  const visible = scope ? effects.filter(row => scope.has(row.alert)) : effects;
  table(byId('effects'), ['告警', '接收端', '现行首达', '候选首达'], visible.map(row => [
    textButton(row.alert, () => chooseAlert(row.alert)), names[row.receiver], minute(row.before), minute(row.after),
  ]), '所选录制内，告警与接收端的首次通知一致。');
}

function decisionEvidence(row) {
  const reasons = [
    ...row.mutes.map(key => `静默 ${key}`),
    ...row.inhibitors.map(item => `抑制 ${item.rule} ← ${item.root}`),
  ];
  return reasons.join(' · ') || '可发送';
}

export function renderDecisions(result, chooseAlert, report) {
  const names = new Map(report.receivers.map(row => [row.id, row.name]));
  table(byId('decisions'), ['告警', '路由', '接收端', '裁决证据'], result.decisions.map(row => [
    textButton(row.id, () => chooseAlert(row.id)), asCode(row.route), names.get(row.receiver), decisionEvidence(row),
  ]), `第 ${result.tick} 分钟没有活跃告警。`);
}

function detailList(panel, title, rows) {
  panel.append(element('h3', title));
  if (!rows.length) {
    panel.append(element('p', '无记录'));
    return;
  }
  const list = element('ul');
  for (const text of rows) list.append(element('li', text));
  panel.append(list);
}

export function renderExplanation(result, report) {
  const panel = byId('explanation');
  const list = new Map(report.receivers.map(row => [row.id, row.name]));
  panel.replaceChildren();
  detailList(panel, '活动记录', [
    ...(result.opening ? [`开场已触发 · ${tagsText(result.opening.labels)}`] : []),
    ...result.events.map(row => `${row.tick} 分钟 · ${row.kind === 'firing' ? `触发 · ${tagsText(row.labels)}` : '恢复'}`),
  ]);
  detailList(panel, '裁决变化', result.decisions.map(row => row.decision
    ? `${row.tick} 分钟 · ${list.get(row.decision.receiver)} · ${decisionEvidence(row.decision)}`
    : `${row.tick} 分钟 · 已离开活动集`));
  detailList(panel, '关联通知', result.notifications.map(row => `${row.tick} 分钟 · ${list.get(row.receiver)} · ${kinds[row.kind]} · ${row.departed.includes(result.alert) ? '退出成员' : '在场成员'}${row.relabelled.includes(result.alert) ? ' · 标签变化' : ''}`));
  detailList(panel, '录制末态', result.groups.map(row => `${list.get(row.receiver)} · ${row.group.route} · 下一有资格分钟 ${row.next}`));
}

function relationText(row) {
  if (row.relation === 'same') return row.later ? relationNames.later : relationNames.same;
  if (row.relation === 'missing') {
    return `${relationNames.missing} · ${row.missing.map(side => sideNames[side]).join('、')}侧`;
  }
  return relationNames[row.relation];
}

function firstCell(evidence) {
  if (!evidence) return '未发送';
  return `${minute(evidence.first.tick)} · ${evidence.receiver_name} · 批次 ${evidence.first.batch}`;
}

export function renderLineage(result, chooseAlert, side) {
  const panel = byId('lineage');
  const lineage = result.lineage;
  if (!lineage) {
    empty(panel, '运行对照后列出每次触发的成员批次与去向。');
    return;
  }
  const summary = lineage.summary;
  const summaryText = [
    `${summary.episodes} 次触发有通知`,
    `${summary.delay} 次同端延迟`,
    `${summary.reroute} 次改道`,
    `${summary.missing} 次区间内没有对应发送`,
    `${summary.same_later} 次首达相同但后续批次不同`,
  ].join(' · ');
  const lookup = id => ['before', 'after']
    .flatMap(key => lineage.batches[key] || [])
    .find(batch => batch.id === id) || null;
  const batchCell = evidence => {
    if (!evidence) return '无';
    const cell = element('div', undefined, 'alert-links');
    for (const item of evidence.arrivals) {
      const batch = lookup(item.batch);
      if (batch) cell.append(textButton(item.batch, () => showBatch(batch, chooseAlert, lookup)));
      else cell.append(element('span', item.batch, 'mono'));
    }
    return cell;
  };
  const evidenceCell = row => {
    const lines = [...row.sources[side], ...row.notes[side]];
    if (!lines.length) return row.explanation;
    const cell = element('div', undefined, 'detail-cell');
    const list = element('ul');
    for (const line of lines) list.append(element('li', line));
    cell.append(element('p', row.explanation), list);
    return cell;
  };
  const rows = lineage.episodes.map(row => {
    const evidence = row[side];
    return [
      textButton(row.episode, () => chooseAlert(row.alert)),
      relationText(row),
      firstCell(evidence),
      batchCell(evidence),
      evidenceCell(row),
    ];
  });
  table(panel, ['触发周期', '关系', `${lineage.sides[side]}首达`, '通知批次', '去向依据'], rows,
    '所选录制内没有可对照的触发周期。');
  panel.prepend(element('p', summaryText, 'lineage-summary'));
}

export function resetDetails() {
  empty(byId('explanation'), '选择一个告警，核对原始事件与关联通知。');
  empty(byId('lineage'), '运行对照后列出每次触发的成员批次与去向。');
}
