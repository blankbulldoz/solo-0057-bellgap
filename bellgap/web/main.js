import {read, readJsonFile, write} from './client.js';
import {renderDecisions, renderEffects, renderExplanation, resetDetails} from './details.js';
import {byId, element} from './dom.js';
import {renderHistory, renderMaterials} from './materials.js';
import {setupRelease} from './release.js';
import {renderTimeline} from './timeline.js';

const state = {materials: {}, result: null, sample: 'riverside', side: 'before', after: null};
let jobs = Promise.resolve();
let releaseApi = null;

function action(work) {
  return (...args) => {
    jobs = jobs.then(async () => {
      byId('error').hidden = true;
      await work(...args);
    }).catch(error => {
      byId('error').textContent = error.message;
      byId('error').hidden = false;
    });
  };
}

const source = (kind, materials = state.materials) => materials[kind]?.id || materials[kind]?.document;
const runInputs = () => ({capture: source('capture'), policy: source(state.side === 'before' ? 'policy' : 'candidate')});
const report = () => state.result[state.side];

async function chooseAlert(alert, scroll = true) {
  byId('alert').value = alert;
  if (!byId('alert').value) return;
  const result = await write('explain', {...runInputs(), alert});
  renderExplanation(result, report());
  if (scroll) byId('explain-panel').scrollIntoView({block: 'nearest', behavior: 'smooth'});
}

async function inspect() {
  const tick = byId('tick').valueAsNumber;
  const result = await write('inspect', {...runInputs(), tick});
  renderDecisions(result, action(chooseAlert), report());
}

async function showSide() {
  if (!state.result) return;
  const current = report();
  byId('time-label').textContent = `从开场到第 ${current.duration} 分钟 · 右端为录制结束`;
  const summary = [
    [current.notifications.length, '条模拟通知'],
    [new Set(current.notifications.map(row => row.receiver)).size, '个已通知接收端'],
    [current.groups.length, '个未结束通知组'],
  ];
  byId('stats').replaceChildren(...summary.map(([count, label]) => {
    const item = element('div', undefined, 'metric');
    item.append(element('strong', count), element('span', label));
    return item;
  }));
  renderTimeline(current, action(chooseAlert));
  const alert = byId('alert').value;
  if (alert) await chooseAlert(alert, false);
  await inspect();
}

async function run(materials = state.materials, sample = state.sample) {
  const button = byId('replay');
  button.disabled = true;
  try {
    const result = await write('compare', {
      capture: source('capture', materials),
      policy: source('policy', materials),
      candidate: source('candidate', materials),
    });
    if (materials !== state.materials) {
      state.materials = materials;
      state.sample = sample;
      hideReceipt();
      redrawMaterials();
    }
    state.result = result;
    const capture = materials.capture.document;
    const ids = new Set([...capture.initial, ...capture.events].map(row => row.id));
    const choices = byId('alert');
    const old = choices.value;
    choices.replaceChildren(new Option('选择告警', ''), ...[...ids].sort().map(id => new Option(id, id)));
    choices.value = ids.has(old) ? old : '';
    if (!choices.value) resetDetails();
    byId('material-title').textContent = capture.name;
    const tick = byId('tick');
    tick.max = capture.duration - 1;
    tick.value = Math.min(Math.max(0, tick.valueAsNumber || 0), Number(tick.max));
    renderEffects(state.result.effects, [state.result.before, state.result.after], action(chooseAlert));
    await showSide();
  } finally {
    button.disabled = false;
  }
}

function hideReceipt() {
  byId('receipt').hidden = true;
  byId('archive-status').textContent = '';
}

async function loadSample(next) {
  const sample = await read(`sample?name=${next}`);
  const materials = Object.fromEntries(Object.entries(sample).map(([key, document]) => [key, {document}]));
  await run(materials, next);
}

async function loadFile(kind, file) {
  const document = await readJsonFile(file);
  const saved = await write('items', {kind: kind === 'candidate' ? 'policy' : kind, document});
  await run({...state.materials, [kind]: saved});
  await history();
}

function redrawMaterials() {
  renderMaterials(state.materials, action(loadFile));
}

function sealedLink(id, message) {
  const link = byId('receipt');
  link.href = `/api/receipt/${id}`;
  link.hidden = false;
  byId('archive-status').textContent = message;
}

async function verify(archive) {
  const result = await write('verify', {archive});
  const text = `复算一致 · ${result.id.slice(0, 12)}`;
  if (typeof archive === 'string') sealedLink(archive, text);
  else byId('archive-status').textContent = text;
}

async function useHistory(kind, id) {
  if (kind === 'archive') {
    await verify(id);
    return;
  }
  const document = await read(`items/${kind === 'candidate' ? 'policy' : kind}/${id}`);
  await run({...state.materials, [kind]: {id, document}});
}

async function history(after = null) {
  const kind = byId('history-kind').value;
  const result = await read(`items?kind=${kind}${after ? `&after=${after}` : ''}`);
  state.after = result.after;
  byId('history-next').hidden = !state.after;
  renderHistory(result, kind, action(useHistory), action(useReleaseBase));
}

async function useReleaseBase(id) {
  if (releaseApi) await releaseApi.selectBase(id);
}

function syncSideRadio(side) {
  state.side = side;
  const radio = document.querySelector(`input[name="side"][value="${side}"]`);
  if (radio) radio.checked = true;
}

// 解除预演返回的对照载荷直接成为时间线的“候选”侧；未登记的修订只带文档，
// 因此 explain/inspect 仍按同一解除策略复算。
async function presentRelease(data) {
  state.result = data.compare;
  state.materials.candidate = {document: data.revision.document};
  syncSideRadio('after');
  renderEffects(data.compare.effects, [data.compare.before, data.compare.after], action(chooseAlert));
  await showSide();
}

// 登记成功后新策略已在内容库中，按 ID 作为候选重新运行完整对照并刷新历史。
async function adoptRegisteredRevision(result) {
  state.materials.candidate = {id: result.id, document: result.policy};
  syncSideRadio('after');
  await run(state.materials, state.sample);
  await history();
}

async function adoptScenarioMaterials(materials) {
  state.materials = materials;
  state.sample = 'riverside-release';
  hideReceipt();
  redrawMaterials();
  await run(materials, 'riverside-release');
  await history();
}

byId('load-sample').addEventListener('click', action(() => loadSample(state.sample === 'riverside' ? 'overnight' : 'riverside')));
byId('replay').addEventListener('click', action(() => run()));
for (const control of document.querySelectorAll('input[name="side"]')) {
  control.addEventListener('change', action(async () => {
    state.side = document.querySelector('input[name="side"]:checked').value;
    hideReceipt();
    await showSide();
  }));
}

function submit(id, work) {
  const execute = action(work);
  byId(id).addEventListener('submit', event => {
    event.preventDefault();
    execute();
  });
}

submit('inspect-form', inspect);
submit('explain-form', () => chooseAlert(byId('alert').value, false));
byId('seal').addEventListener('click', action(async () => {
  const saved = await write('seal', runInputs());
  sealedLink(saved.id, `已封存 · ${saved.receipt.slice(0, 12)}`);
  await history();
}));
byId('verify').addEventListener('change', event => {
  const file = event.target.files[0];
  if (file) action(async () => verify(await readJsonFile(file)))();
  event.target.value = '';
});
for (const id of ['history-kind', 'history-reload']) {
  byId(id).addEventListener(id === 'history-kind' ? 'change' : 'click', action(() => history()));
}
byId('history-next').addEventListener('click', action(() => history(state.after)));

releaseApi = setupRelease({
  getCaptureSource: () => source('capture'),
  getCaptureName: () => state.materials.capture?.document?.name || state.materials.capture?.name || '',
  chooseAlert: action(chooseAlert),
  presentPreview: presentRelease,
  onRegistered: adoptRegisteredRevision,
  refreshHistory: history,
  onScenarioLoaded: adoptScenarioMaterials,
});

action(async () => {
  await loadSample(state.sample);
  await history();
})();
