import {byId, element, empty, table, tagsText, textButton} from './dom.js';
import {kinds, stamp} from './timeline.js';

const moment = tick => tick === null ? '未通知' : stamp(tick);
const asCode = value => element('span', value, 'mono');

export function renderEffects(effects, reports, chooseAlert) {
  const names = Object.fromEntries(reports.flatMap(report => report.receivers.map(row => [row.id, row.name])));
  table(byId('effects'), ['告警', '接收端', '现行首达', '候选首达'], effects.map(row => [
    textButton(row.alert, () => chooseAlert(row.alert)), names[row.receiver], moment(row.before), moment(row.after),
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
  ]), `${stamp(result.tick)} 没有活跃告警。`);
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
    ...result.events.map(row => `${stamp(row.tick)} · ${row.kind === 'firing' ? `触发 · ${tagsText(row.labels)}` : '恢复'}`),
  ]);
  detailList(panel, '裁决变化', result.decisions.map(row => row.decision
    ? `${stamp(row.tick)} · ${list.get(row.decision.receiver)} · ${decisionEvidence(row.decision)}`
    : `${stamp(row.tick)} · 已离开活动集`));
  detailList(panel, '关联通知', result.notifications.map(row => `${stamp(row.tick)} · ${list.get(row.receiver)} · ${kinds[row.kind]} · ${row.departed.includes(result.alert) ? '退出成员' : '在场成员'}${row.relabelled.includes(result.alert) ? ' · 标签变化' : ''}`));
  detailList(panel, '录制末态', result.groups.map(row => `${list.get(row.receiver)} · ${row.group.route} · 下一有资格时刻 ${stamp(row.next)}`));
}

export function resetDetails() {
  empty(byId('explanation'), '选择一个告警，核对原始事件与关联通知。');
}
