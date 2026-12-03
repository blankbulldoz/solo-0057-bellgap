import {byId, element, table, tagsText, textButton} from './dom.js';
import {write} from './client.js';

const STATUS = {
  reachable: {label: '可成立', className: 'badge reachable'},
  unreachable: {label: '已证不可达', className: 'badge unreachable'},
  unknown: {label: '分析未完成', className: 'badge unknown'},
};

const badge = status => element('span', STATUS[status].label, STATUS[status].className);

function conditionList(conditions) {
  return conditions.map(cond => {
    if (cond.op === 'eq') return `${cond.key}=${cond.value === '' ? '空字符串' : cond.value}`;
    if (cond.op === 'neq') return `${cond.key}≠${cond.value === '' ? '空字符串' : cond.value}`;
    if (cond.op === 'present') return `${cond.key} 存在`;
    return `${cond.key} 缺失`;
  }).join('，');
}

function basisLine(row) {
  const basis = row.basis;
  if (basis.kind === 'witness') return '已构造可在第 0 分钟复算的标签见证';
  if (basis.kind === 'budget') return `节点预算 ${basis.node_budget} 耗尽，已展开 ${basis.explored_nodes} 个节点`;
  if (basis.kind === 'contradiction') {
    return basis.conflicts.map(item => `${item.key}：${item.reason}`).join('；');
  }
  return `联合覆盖：${basis.covering_rules.join('、')}（共 ${basis.leaf_total} 个标签单元，展示 ${basis.leaf_samples_shown} 条证据）`;
}

function witnessBlock(witness, kind) {
  const box = element('div', undefined, 'witness-box');
  if (kind === 'route') {
    const tags = witness.capture.initial[0].labels;
    box.append(
      element('p', `见证标签：${tagsText(tags)}`, 'mono'),
      element('p', `复算路由 ${witness.verification.route} · 接收端 ${witness.verification.receiver}`, 'mono'),
    );
  } else {
    const [root, target] = witness.capture.initial;
    box.append(
      element('p', `根 ${witness.root}：${tagsText(root.labels)}`, 'mono'),
      element('p', `目标 ${witness.target}：${tagsText(target.labels)}`, 'mono'),
      element('p', `同值关联标签：${tagsText(witness.equal)}`, 'mono'),
      element('p', `目标命中路由 ${witness.verification.target.route}，抑制证据 ${witness.verification.target.inhibitors.map(x => x.rule).join('、')}`, 'mono'),
      element('p', `根命中路由 ${witness.verification.root.route}，根静默 ${witness.verification.root.mutes.join('、') || '无'}`, 'mono'),
    );
  }
  return box;
}

function coverEvidence(basis) {
  if (basis.kind !== 'covered' || !basis.evidence.length) return null;
  const box = element('div', undefined, 'evidence-box');
  box.append(element('h4', '覆盖证据抽样（可逐条核对首匹配）'));
  for (const item of basis.evidence) {
    box.append(element('p', `${tagsText(item.tags)} → 首匹配 ${item.first_match}`, 'mono'));
  }
  return box;
}

function contradictionEvidence(basis) {
  if (basis.kind !== 'contradiction') return null;
  const box = element('div', undefined, 'evidence-box');
  for (const item of basis.conflicts) {
    box.append(element('h4', `${item.key} · ${item.reason}`));
    box.append(element('p', conditionList(item.conditions), 'mono'));
  }
  return box;
}

function routeRows(report, onInspect) {
  return report.routes.map(row => {
    const cell = element('div', undefined, 'finding');
    const head = element('div', undefined, 'finding-head');
    const title = element('div');
    title.append(element('strong', row.id), element('span', `优先级 ${row.priority} · ${row.receiver}`, 'finding-meta'));
    head.append(title, badge(row.status));
    cell.append(head, element('p', basisLine(row), 'finding-basis'));
    if (row.witness) {
      cell.append(witnessBlock(row.witness, 'route'));
      cell.append(textButton('把见证送入瞬时检查', () => onInspect(row.witness.capture)));
    }
    const cover = coverEvidence(row.basis);
    if (cover) cell.append(cover);
    const contradiction = contradictionEvidence(row.basis);
    if (contradiction) cell.append(contradiction);
    return cell;
  });
}

function inhibitionRows(report, onInspect) {
  return report.inhibitions.map(row => {
    const cell = element('div', undefined, 'finding');
    const head = element('div', undefined, 'finding-head');
    head.append(element('strong', row.id), badge(row.status));
    cell.append(head, element('p', basisLine(row), 'finding-basis'));
    if (row.witness) {
      cell.append(witnessBlock(row.witness, 'inhibition'));
      cell.append(textButton('把见证送入瞬时检查', () => onInspect(row.witness.capture)));
    }
    const contradiction = contradictionEvidence(row.basis);
    if (contradiction) cell.append(contradiction);
    return cell;
  });
}

function summaryCounts(summary) {
  return element('p', `可成立 ${summary.reachable} · 已证不可达 ${summary.unreachable} · 分析未完成 ${summary.unknown}`, 'reach-summary');
}

export async function renderReachability(inputs, onInspect) {
  const panel = byId('reachability');
  panel.replaceChildren(element('p', '正在按标签维度展开可达性分析…', 'empty'));
  let report;
  try {
    report = await write('reachability', inputs);
  } catch (error) {
    panel.replaceChildren(element('p', error.message, 'empty'));
    return;
  }
  panel.replaceChildren();
  const limits = report.limits;
  panel.append(element('p',
    `分析边界：路由 ${limits.routes} 条、抑制 ${limits.inhibitions} 条、标签键 ${limits.label_keys} 维、单匹配条件 ${limits.conditions_per_match} 项；节点预算 ${limits.node_budget}。预算耗尽只标记“分析未完成”，不与“已证不可达”混淆。`,
    'reach-limits'));

  const routes = element('section', undefined, 'reach-section');
  routes.append(element('h3', `路由可达性（${report.routes.length}）`), summaryCounts(report.summary.routes));
  routes.append(...routeRows(report, onInspect));
  panel.append(routes);

  if (report.inhibitions.length) {
    const inhibitions = element('section', undefined, 'reach-section');
    inhibitions.append(element('h3', `抑制规则可达性（${report.inhibitions.length}）`), summaryCounts(report.summary.inhibitions));
    inhibitions.append(...inhibitionRows(report, onInspect));
    panel.append(inhibitions);
  }
}
