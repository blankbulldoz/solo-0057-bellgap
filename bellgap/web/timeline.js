import {byId, element, tagsText, textButton} from './dom.js';

export const kinds = {initial: '首次', update: '更新', repeat: '重复', resolved: '恢复'};

function dot(kind) {
  return element('span', undefined, `dot kind-${kind}`);
}

function place(node, tick, duration) {
  node.style.left = `${100 * tick / duration}%`;
  return node;
}

function timeMarks(duration) {
  const step = Math.max(1, Math.ceil(duration / 5));
  const marks = [];
  for (let time = 0; time < duration; time += step) marks.push(time);
  if (duration - marks.at(-1) < step / 2 && marks.length > 1) marks.pop();
  return [...marks, duration];
}

function lane(name, axis = false) {
  const line = element('div', undefined, axis ? 'chart-line chart-axis' : 'chart-line');
  const track = element('div', undefined, axis ? 'axis-track' : 'track');
  line.append(element('span', name, 'line-label'), track);
  return {line, track};
}

function choose(notice, receiver, button, selectAlert, batch, lookup) {
  const panel = byId('selected-notice');
  document.querySelector('.marker[aria-pressed="true"]')?.setAttribute('aria-pressed', 'false');
  button.setAttribute('aria-pressed', 'true');
  const title = element('h3', `第 ${notice.tick} 分钟 · ${receiver} · ${kinds[notice.kind]}${batch ? ` · 批次 ${batch.id}` : ''}`);
  const route = element('p', `${notice.group.route}　${tagsText(notice.group.tags)}`, 'mono');
  const members = element('div', undefined, 'alert-links');
  for (const [ids, label] of [[notice.members, '在场'], [notice.departed, '退出']]) {
    for (const id of ids) members.append(textButton(`${id} · ${label}`, () => selectAlert(id)));
  }
  panel.replaceChildren(title, route, members);
  panel.hidden = false;
  showBatch(batch, selectAlert, lookup);
}

export function showBatch(batch, selectAlert, lookup = () => null) {
  const panel = byId('batch-notice');
  if (!batch) {
    panel.hidden = true;
    return;
  }
  const route = value => `${value.route} ${tagsText(value.tags)}`;
  panel.replaceChildren(element('h3', `批次 ${batch.id} 的成员去向`));
  panel.append(element('p', `${route(batch.group)} · 在场 ${batch.members.length} 项 · 退出 ${batch.departed.length} 项 · 标签变化 ${batch.relabelled.length} 项`, 'mono'));
  const links = element('div', undefined, 'alert-links');
  for (const item of batch.items) {
    links.append(textButton(`${item.alert} · ${item.role} · ${item.episode || '未匹配'}`, () => selectAlert(item.alert)));
  }
  panel.append(links);
  panel.append(element('p', batch.destinations.explanation || '没有可对照的成员。'));
  if (batch.itinerary.length) panel.append(element('p', `同侧相关批次：${batch.itinerary.join('、')}`, 'mono'));
  const evidence = batch.items.filter(item => item.basis !== 'members');
  for (const item of evidence) {
    const basis = item.basis === 'departed' ? '同组上一条发送记录' : '标签变化记录';
    const source = item.source_batch ? ` · 取自批次 ${item.source_batch}` : '';
    const next = item.next ? ` · 新触发周期 ${item.next}` : '';
    panel.append(element('p', `${item.alert} · ${item.role === 'departed' ? '退出' : '旧标签'} · 周期 ${item.episode || '未匹配'} · 依据${basis}${source}${next}`, 'mono'));
  }
  if (batch.destinations.targets.length) {
    const list = element('ul');
    for (const row of batch.destinations.targets) {
      const target = lookup(row.batch);
      const line = element('li');
      line.append(element('span', `${row.batch} · ${row.side === 'before' ? '现行' : '候选'}第 ${row.tick} 分钟 · ${kinds[row.kind]} · ${route(row.group)} · ${row.episodes.join('、')}`, 'mono'));
      if (target) line.append(textButton('查看批次', () => showBatch(target, selectAlert, lookup)));
      list.append(line);
    }
    panel.append(element('h3', '对侧落点'), list);
  }
  panel.hidden = false;
}

export function renderTimeline(report, selectAlert, side, lineage) {
  const plot = byId('timeline');
  const markers = timeMarks(report.duration);
  plot.replaceChildren();
  byId('selected-notice').hidden = true;
  byId('batch-notice').hidden = true;
  const batches = new Map((lineage?.batches?.[side] || []).map(batch => [batch.position, batch]));
  const lookup = id => ['before', 'after']
    .flatMap(key => lineage?.batches?.[key] || [])
    .find(batch => batch.id === id) || null;
  const axis = lane('录制分钟', true);
  for (const tick of markers) axis.track.append(place(element('span', `${tick}`, 'tick-label'), tick, report.duration));
  plot.append(axis.line);
  const candidates = new Map(report.receivers.map(receiver => [receiver.id, []]));
  report.notifications.forEach((notice, position) => candidates.get(notice.receiver).push({notice, position}));
  for (const receiver of report.receivers) {
    const {line, track} = lane(receiver.name);
    for (const tick of markers) track.append(place(element('i', undefined, 'gridline'), tick, report.duration));
    const rowEnds = [];
    for (const {notice, position} of candidates.get(receiver.id)) {
      const step = Math.max(1, Math.ceil(report.duration / 65));
      const row = rowEnds.findIndex(last => notice.tick - last >= step);
      const index = row < 0 ? rowEnds.length : row;
      rowEnds[index] = notice.tick;
      const marker = place(element('button', undefined, 'marker'), notice.tick, report.duration);
      marker.type = 'button';
      marker.style.top = `${20 + index * 21}px`;
      const batch = batches.get(position);
      const description = `第 ${notice.tick} 分钟 ${receiver.name} ${kinds[notice.kind]}，告警 ${notice.members.length} 项`;
      marker.setAttribute('aria-label', `${description}，${notice.group.route} ${tagsText(notice.group.tags)}`);
      marker.setAttribute('aria-pressed', 'false');
      marker.title = description;
      marker.append(dot(notice.kind));
      marker.addEventListener('click', () => choose(notice, receiver.name, marker, selectAlert, batch, lookup));
      track.append(marker);
    }
    track.style.minHeight = `${Math.max(42, 19 + 21 * rowEnds.length)}px`;
    plot.append(line);
  }
  const legend = byId('legend');
  legend.replaceChildren();
  for (const [kind, name] of Object.entries(kinds)) {
    const item = element('span');
    item.append(dot(kind), document.createTextNode(name));
    legend.append(item);
  }
}
