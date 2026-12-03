import {byId, element, empty, textButton} from './dom.js';

export const labels = {capture: '告警录制', policy: '现行策略', candidate: '候选策略'};

export function renderMaterials(materials, onFile) {
  const panel = byId('materials');
  panel.replaceChildren();
  for (const [kind, title] of Object.entries(labels)) {
    const row = element('div', undefined, 'material-row');
    const header = element('div');
    const file = element('input', undefined, 'sr-only');
    file.id = `file-${kind}`;
    file.type = 'file';
    file.accept = '.json,application/json';
    file.addEventListener('change', () => {
      if (file.files.length) onFile(kind, file.files[0]);
      file.value = '';
    });
    const importLabel = element('label', '导入', 'text-link');
    importLabel.htmlFor = file.id;
    header.append(element('strong', title), importLabel);
    const data = materials[kind];
    row.append(header, file, element('span', data?.document.name || '未载入'));
    if (data?.id) row.append(element('small', data.id.slice(0, 12)));
    panel.append(row);
  }
}

export function renderHistory(result, kind, onUse, onRelease) {
  const container = byId('history');
  if (result.items.length === 0) {
    empty(container, '暂无已保存材料。');
    return;
  }
  container.replaceChildren();
  for (const row of result.items) {
    const item = element('div', undefined, 'history-row');
    item.append(element('span', row.name || `材料不可读 ${row.id.slice(0, 8)}`));
    if (row.state === 'ready') {
      const actions = element('span', undefined, 'history-actions');
      if (kind === 'policy') {
        actions.append(textButton('现行', () => onUse('policy', row.id)));
        actions.append(textButton('候选', () => onUse('candidate', row.id)));
        if (onRelease) actions.append(textButton('解除', () => onRelease(row.id)));
      } else {
        actions.append(textButton(kind === 'archive' ? '复算' : '使用', () => onUse(kind, row.id)));
      }
      item.append(actions);
    }
    container.append(item);
  }
}
