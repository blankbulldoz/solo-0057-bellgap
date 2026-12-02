async function request(path, options) {
  const response = await fetch(`${path}`, options);
  const data = await response.json();
  if (!response.ok) throw new Error(data.error || `请求失败（${response.status}）`);
  return data;
}

export const read = path => request(`/api/${path}`);

export const write = (path, input) => request(`/api/${path}`, {
  method: 'POST',
  headers: {'Content-Type': 'application/json'},
  body: JSON.stringify(input),
});

export async function readJsonFile(file) {
  if (file.size > 24 * 1024 * 1024) throw new Error('文件超过 24 MiB');
  try {
    return JSON.parse(await file.text());
  } catch {
    throw new Error('文件无法解析为 JSON');
  }
}
