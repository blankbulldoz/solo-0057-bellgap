import {byId, element, tagsText, textButton} from './dom.js';

export const kinds = {initial: '首次', update: '更新', repeat: '重复', resolved: '恢复'};

function dot(kind) {
  return element('span', undefined, `dot kind-${kind}`);
}

function place(node, tick, duration) {
  node.style.left = `${100 * tick / duration}%`;
  return node;
}

export function stamp(tick) {
  const seconds = `${tick} 秒`;
  if (tick === 0) return `${seconds}（开场）`;
  const minutes = Math.floor(tick / 60);
  const rest = tick % 60;
  return rest === 0 ? `${seconds}（第 ${minutes} 分钟整）` : `${seconds}（第 ${minutes} 分钟 + ${rest} 秒）`;
}

function marks(duration) {
  const step = Math.max(1, Math.ceil(duration / 5));
  const values = [];
  for (let second = 0; second < duration; second += step) values.push(second);
  return [...values, duration];
}

function lane(name, axis = false) {
  const line = element('div', undefined, axis ? 'chart-line chart-axis' : 'chart-line');
  const track = element('div', undefined, axis ? 'axis-track' : 'track');
  line.append(element('span', name, 'line-label'), track);
  return {line, track};
}

function choose(notice, receiver, button, selectAlert) {
  const panel = byId('selected-notice');
  document.querySelector('.marker[aria-pressed="true"]')?.setAttribute('aria-pressed', 'false');
  button.setAttribute('aria-pressed', 'true');
  const title = element('h3', `${stamp(notice.tick)} · ${receiver} · ${kinds[notice.kind]}`);
  const route = element('p', `${notice.group.route}　${tagsText(notice.group.tags)}`, 'mono');
  const detail = element('p', `在场 ${notice.members.length} 项 · 退出 ${notice.departed.length} 项 · 录制以秒为刻度`, 'mono');
  const members = element('div', undefined, 'alert-links');
  for (const [ids, label] of [[notice.members, '在场'], [notice.departed, '退出']]) {
    for (const id of ids) members.append(textButton(`${id} · ${label}`, () => selectAlert(id)));
  }
  panel.replaceChildren(title, route, detail, members);
  panel.hidden = false;
}

export function renderTimeline(report, selectAlert) {
  const plot = byId('timeline');
  const ticks = marks(report.duration);
  plot.replaceChildren();
  byId('selected-notice').hidden = true;
  const axis = lane('录制秒', true);
  const secondStep = ticks.length > 1 ? ticks[1] - ticks[0] : report.duration;
  for (const tick of ticks) {
    const caption = tick === report.duration ? `${tick} 秒 · 右端` : `${tick} 秒`;
    axis.track.append(place(element('span', caption, 'tick-label'), tick, report.duration));
  }
  plot.append(axis.line);
  const candidates = new Map(report.receivers.map(receiver => [receiver.id, []]));
  for (const notice of report.notifications) candidates.get(notice.receiver).push(notice);
  for (const receiver of report.receivers) {
    const {line, track} = lane(receiver.name);
    for (const tick of ticks) track.append(place(element('i', undefined, 'gridline'), tick, report.duration));
    const rowEnds = [];
    for (const notice of candidates.get(receiver.id)) {
      const step = Math.max(1, Math.ceil(report.duration / 65));
      const row = rowEnds.findIndex(last => notice.tick - last >= step);
      const index = row < 0 ? rowEnds.length : row;
      rowEnds[index] = notice.tick;
      const marker = place(element('button', undefined, 'marker'), notice.tick, report.duration);
      marker.type = 'button';
      marker.style.top = `${20 + index * 21}px`;
      const description = `${stamp(notice.tick)} ${receiver.name} ${kinds[notice.kind]}，告警 ${notice.members.length} 项`;
      marker.setAttribute('aria-label', `${description}，${notice.group.route} ${tagsText(notice.group.tags)}`);
      marker.setAttribute('aria-pressed', 'false');
      marker.title = description;
      marker.append(dot(notice.kind));
      marker.addEventListener('click', () => choose(notice, receiver.name, marker, selectAlert));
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
  const unit = element('span', `秒级刻度 · 每格约 ${secondStep} 秒 · 末格为录制右端 `, 'mono');
  legend.append(unit);
}
