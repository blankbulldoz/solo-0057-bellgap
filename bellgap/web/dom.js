export const byId = id => document.getElementById(id);

export function element(tag, value, className) {
  const node = document.createElement(tag);
  if (value !== undefined) node.textContent = value;
  if (className) node.className = className;
  return node;
}

export function empty(container, message) {
  container.replaceChildren(element('p', message, 'empty'));
}

export function textButton(text, onClick) {
  const button = element('button', text, 'text-link');
  button.type = 'button';
  button.addEventListener('click', onClick);
  return button;
}

export function table(container, headers, rows, fallback) {
  if (rows.length === 0) {
    empty(container, fallback);
    return;
  }
  const grid = element('table', undefined, 'results-table');
  const heading = grid.createTHead().insertRow();
  for (const title of headers) {
    const cell = element('th', title);
    cell.scope = 'col';
    heading.append(cell);
  }
  const body = grid.createTBody();
  for (const values of rows) {
    const row = body.insertRow();
    for (const value of values) {
      const cell = row.insertCell();
      if (value instanceof Node) cell.append(value);
      else cell.textContent = value;
    }
  }
  container.replaceChildren(grid);
}

export function tagsText(tags) {
  return Object.entries(tags).map(([key, value]) => `${key}=${value === null ? '缺失' : value === '' ? '空字符串' : value}`).join(' · ');
}
