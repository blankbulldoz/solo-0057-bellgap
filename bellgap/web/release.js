import {read, write} from './client.js';
import {byId, element, table, tagsText, textButton} from './dom.js';
import {kinds} from './timeline.js';

const VERDICT_TEXT = {
  released: '解除即放行 · 已通知',
  'released-waiting': '解除即放行 · 组等待中',
  'deferred-mute': '仍被另一条静默覆盖',
  'deferred-inhibition': '仍被活跃根抑制',
  'deferred-blocked': '静默与抑制共同阻挡',
  'still-blocked': '录制结束仍受阻',
  'waiting-group': '裁决可发送 · 组等待',
  'resolved-before': '解除前已恢复',
  unaffected: '本动作不改变结果',
};

const KIND_TEXT = kinds;

let context = {
  getCaptureSource: () => undefined,
  getCaptureName: () => '',
  chooseAlert: () => {},
  presentPreview: () => {},
  onRegistered: async () => {},
  refreshHistory: async () => {},
};

let baseDocs = new Map();
let scenarioHead = null;
let lastRequest = null;
let previewSignature = null;
let busy = false;

function signature(request) {
  return JSON.stringify([request.capture, request.policy, request.mute, request.at]);
}

function errorBox(message) {
  const box = byId('release-error');
  box.textContent = message;
  box.hidden = false;
}

function clearError() {
  byId('release-error').hidden = true;
  byId('release-error').textContent = '';
}

async function guard(work) {
  if (busy) return;
  busy = true;
  const buttons = [byId('release-preview-btn'), byId('release-commit-btn'),
    byId('release-load-scenario'), byId('release-simulate-head')];
  for (const button of buttons) if (button) button.disabled = true;
  clearError();
  try {
    await work();
  } catch (error) {
    errorBox(error.message || '请求失败');
  } finally {
    busy = false;
    for (const button of buttons) if (button) button.disabled = false;
    syncCommitButton();
  }
}

function selectedBaseId() {
  return byId('release-base').value;
}

function selectedMuteId() {
  return byId('release-mute').value;
}

function fillBaseSelect(items, selectId) {
  const select = byId('release-base');
  const current = select.value;
  select.replaceChildren(new Option('选择已保存策略', ''));
  for (const item of items) {
    if (item.state !== 'ready') continue;
    select.add(new Option(`${item.name} · ${item.id.slice(0, 8)}`, item.id));
  }
  if (selectId && [...select.options].some(option => option.value === selectId)) {
    select.value = selectId;
  } else if (current && [...select.options].some(option => option.value === current)) {
    select.value = current;
  }
}

async function loadPolicies(selectId) {
  const result = await read('items?kind=policy');
  fillBaseSelect(result.items, selectId);
  return result;
}

async function loadBaseDocument(baseId) {
  if (!baseId) return null;
  if (!baseDocs.has(baseId)) {
    baseDocs.set(baseId, await read(`items/policy/${baseId}`));
  }
  return baseDocs.get(baseId);
}

function fillMuteSelect(policy, preferred) {
  const select = byId('release-mute');
  const at = byId('release-at');
  select.replaceChildren(new Option('选择要提前解除的静默', ''));
  if (!policy) {
    select.disabled = true;
    at.disabled = true;
    return;
  }
  for (const mute of policy.mutes) {
    const label = `${mute.id}｜[${mute.start}, ${mute.end})｜${mute.reason}`;
    select.add(new Option(label, mute.id));
  }
  if (preferred && [...select.options].some(option => option.value === preferred)) {
    select.value = preferred;
  }
  syncAtBounds();
}

function syncAtBounds() {
  const policy = baseDocs.get(selectedBaseId());
  const muteId = selectedMuteId();
  const mute = policy?.mutes.find(row => row.id === muteId);
  const at = byId('release-at');
  if (!mute) {
    byId('release-mute').disabled = true;
    at.disabled = true;
    return;
  }
  byId('release-mute').disabled = false;
  at.disabled = false;
  at.min = String(mute.start + 1);
  at.max = String(mute.end - 1);
  at.placeholder = `${mute.start + 1}–${mute.end - 1}`;
  if (!at.value) at.value = String(Math.min(mute.end - 1, mute.start + 3));
}

function currentRequest() {
  const at = byId('release-at').valueAsNumber;
  return {
    capture: context.getCaptureSource(),
    policy: selectedBaseId(),
    mute: selectedMuteId(),
    at: Number.isInteger(at) ? at : null,
  };
}

function noticeSig(notice) {
  return notice ? `${notice.tick}分 ${KIND_TEXT[notice.kind] || notice.kind} → ${notice.receiver}` : '录制内无通知';
}

function badge(code) {
  return element('span', VERDICT_TEXT[code] || code, `verdict-badge verdict-${code}`);
}

function blockerText(entry) {
  const parts = [
    ...entry.blockers_at_release.mutes.map(mute => `静默 ${mute.id}（[${mute.start},${mute.end})）`),
    ...entry.blockers_at_release.inhibitors.map(item => `抑制 ${item.rule} ← 根 ${item.root}`),
  ];
  return parts.join('；') || '无剩余阻断';
}

function renderVerdictTable(analysis, chooseAlert) {
  const rows = analysis.alerts
    .filter(entry => entry.in_scope)
    .map(entry => [
      textButton(entry.id, () => chooseAlert(entry.id)),
      badge(entry.verdict),
      blockerText(entry),
      entry.cleared_tick === null ? '—' : `${entry.cleared_tick} 分`,
      noticeSig(entry.post_release_notice),
    ]);
  const container = byId('release-verdicts');
  if (!rows.length) {
    table(container, ['告警', '解除后结论', '解除分钟证据', '放行分钟', '解除后首批通知'], [], '所选静默在本录制中没有覆盖任何活跃告警。');
    return;
  }
  table(container, ['告警', '解除后结论', '解除分钟的剩余阻断证据', '裁决放行', '解除后首批通知'], rows);
}

function batchLines(batches) {
  if (!batches.length) return [element('span', '无批次', 'muted-line')];
  return batches.map(batch => {
    const line = element('div', undefined, 'batch-line');
    const head = element('strong', `${batch.tick} 分 · ${KIND_TEXT[batch.kind] || batch.kind}`, 'mono');
    line.append(head, document.createTextNode(` 在场 [${batch.members.join(', ')}]`));
    if (batch.departed.length) line.append(element('span', ` 退出 [${batch.departed.join(', ')}]`, 'batch-depart'));
    if (batch.relabelled.length) line.append(element('span', ` 改标签 [${batch.relabelled.join(', ')}]`, 'batch-relabel'));
    return line;
  });
}

function renderGroupCompare(analysis, receiverNames) {
  const container = byId('release-groups');
  const groups = analysis.groups.filter(group => group.affected);
  container.replaceChildren();
  if (!groups.length) {
    container.append(element('p', '没有通知组因本次解除改变批次。', 'empty'));
    return;
  }
  for (const group of groups) {
    const card = element('div', undefined, 'group-compare');
    const title = element('h4', `${group.group.route} · ${tagsText(group.group.tags)}`, 'mono');
    const receiver = element('span', `接收端：${receiverNames[group.receiver] || group.receiver}`, 'group-receiver');
    card.append(title, receiver);
    const grid = element('div', undefined, 'group-batch-grid');
    const baseCol = element('div', undefined, 'batch-col');
    baseCol.append(element('h5', '基线（按原静默窗口）'));
    baseCol.append(...batchLines(group.base_batches));
    const releasedCol = element('div', undefined, 'batch-col batch-released');
    releasedCol.append(element('h5', `解除后（第 ${analysis.action.at} 分钟）`));
    releasedCol.append(...batchLines(group.released_batches));
    grid.append(baseCol, releasedCol);
    card.append(grid);
    const end = group.released_end;
    if (end) {
      card.append(element('p',
        `组末态：${end.phase === 'waiting' ? '待首发' : end.phase === 'closing' ? '待恢复' : '已发组'} · 下一有资格分钟 ${end.next} · 在场 [${end.visible.join(', ')}]`,
        'group-end'));
    }
    container.append(card);
  }
}

function renderImpactList(impact) {
  const list = element('ul', undefined, 'impact-list');
  for (const item of impact) list.append(element('li', item.message));
  return list;
}

function driftBanner(drift) {
  const banner = element('div', undefined, 'drift-banner');
  if (drift.status === 'current' || drift.status === 'no-head') {
    banner.classList.add('is-current');
    banner.append(element('strong', '头版一致：'));
    banner.append(document.createTextNode(
      drift.status === 'no-head'
        ? '本机还没有登记过头版策略，登记将直接保存这份解除修订。'
        : `当前头版就是所选基线（${drift.head_id.slice(0, 12)}），登记不会遇到并发变更。`,
    ));
  } else if (drift.status === 'head-missing') {
    banner.classList.add('is-conflict');
    banner.append(element('strong', '头版不可读：'));
    banner.append(document.createTextNode(`登记指向的策略 ${drift.head_id?.slice(0, 12)} 已不存在，请从历史重新选择基线。`));
  } else {
    const mergeStatus = drift.merge?.status;
    banner.classList.add(mergeStatus === 'conflict' ? 'is-conflict' : 'is-warn');
    banner.append(element('strong', `另一班已登记新头版 ${drift.head_id.slice(0, 12)}（${drift.head_name}）：`));
    if (mergeStatus === 'conflict') {
      banner.append(document.createTextNode('他们的改动与同一解除动作冲突，不能直接合并，见下方冲突与复算。'));
    } else {
      banner.append(document.createTextNode(
        `识别到 ${drift.impact.length} 项可能影响结果的变更，其中 ${drift.outcome_changes.length} 项改变了放行时刻或通知批次；登记时可核对合并复算。`,
      ));
    }
    banner.append(renderImpactList(drift.impact));
    if (drift.outcome_changes.length) {
      const changes = element('div', undefined, 'outcome-changes');
      changes.append(element('strong', '同一解除动作在新头版下的复算差异：'));
      const ul = element('ul');
      for (const change of drift.outcome_changes) {
        const before = change.base.first_notice ? `${change.base.first_notice.tick}分` : '无通知';
        const after = change.head.first_notice ? `${change.head.first_notice.tick}分` : '无通知';
        ul.append(element('li', `${change.alert}：${VERDICT_TEXT[change.base.verdict] || change.base.verdict}（首达 ${before}） → ${VERDICT_TEXT[change.head.verdict] || change.head.verdict}（首达 ${after}）`));
      }
      changes.append(ul);
      banner.append(changes);
    }
  }
  return banner;
}

function renderMergeConfirm(assessment) {
  const panel = byId('release-register-area');
  panel.replaceChildren();
  const box = element('div', undefined, 'merge-confirm');
  box.append(element('h3', '合并结果与可核对复算'));
  box.append(element('p', '解除编辑只缩短所选静默；头版的其他静默、路由改动已按字段合并。下方复算基于合并后的完整策略，请核对后再确认登记。'));
  box.append(driftBanner(assessment));
  const recompute = assessment.recompute?.analysis;
  if (recompute) {
    const mini = element('div', undefined, 'release-mini-table');
    const rows = recompute.alerts.filter(a => a.in_scope).map(a => [
      textButton(a.id, () => context.chooseAlert(a.id)), badge(a.verdict),
      a.cleared_tick === null ? '—' : `${a.cleared_tick} 分`,
      noticeSig(a.post_release_notice),
    ]);
    const holder = element('div');
    table(holder, ['告警', '合并后结论', '放行分钟', '解除后首批通知'], rows);
    mini.append(holder);
    box.append(mini);
  }
  const confirm = element('button', '确认按合并结果登记新策略', 'button dark');
  confirm.type = 'button';
  confirm.addEventListener('click', () => guard(() => commitRelease(true)));
  box.append(confirm);
  panel.append(box);
}

function renderConflict(assessment) {
  const panel = byId('release-register-area');
  panel.replaceChildren();
  const box = element('div', undefined, 'conflict-panel');
  box.append(element('h3', '登记冲突 · 需要重新选定基线'));
  for (const conflict of assessment.merge?.conflicts || []) {
    box.append(element('p', `[${conflict.code}] ${conflict.message}`, 'conflict-reason'));
  }
  if (assessment.recompute?.analysis) {
    box.append(element('p', '以下是仍按你填写的解除分钟在当前头版上的强制复算，供核对：'));
    const holder = element('div');
    const rows = assessment.recompute.analysis.alerts.filter(a => a.in_scope).map(a => [
      textButton(a.id, () => context.chooseAlert(a.id)), badge(a.verdict),
      a.cleared_tick === null ? '—' : `${a.cleared_tick} 分`,
      noticeSig(a.post_release_notice),
    ]);
    table(holder, ['告警', '复算结论', '放行分钟', '解除后首批通知'], rows);
    box.append(holder);
  }
  const adopt = element('button', '以当前头版为基线重新选择', 'button light');
  adopt.type = 'button';
  adopt.addEventListener('click', () => guard(adoptHead));
  box.append(adopt);
  panel.append(box);
}

function renderSuccess(result) {
  const panel = byId('release-register-area');
  panel.replaceChildren();
  const box = element('div', undefined, 'success-panel');
  const statusText = {
    registered: '已登记解除修订策略（直接基于所选基线）',
    merged: '已登记三方合并策略（包含接班班的有影响变更）',
    duplicate: '该解除确认已登记过，复用同一修订，未产生等价新版本',
    'already-released': '当前头版已包含同一解除结果，未重复登记',
  }[result.status] || '登记完成';
  box.append(element('h3', statusText));
  if (result.id) {
    const line = element('p');
    line.append(document.createTextNode('新策略标识 '));
    line.append(element('code', result.id, 'mono'));
    box.append(line);
    const continueBtn = element('button', '以新策略为基线继续安排解除', 'button light');
    continueBtn.type = 'button';
    continueBtn.addEventListener('click', () => guard(async () => {
      await loadPolicies(result.id);
      byId('release-base').value = result.id;
      await onBaseChange();
      byId('release-result').scrollIntoView({block: 'nearest', behavior: 'smooth'});
    }));
    box.append(continueBtn);
  }
  panel.append(box);
  byId('release-commit-btn').hidden = true;
}

function renderReleaseResult(data) {
  const receiverNames = Object.fromEntries(data.compare.after.receivers.map(row => [row.id, row.name]));
  const container = byId('release-result');
  container.replaceChildren();

  const summary = element('div', undefined, 'release-summary');
  const counts = data.analysis.summary.verdicts;
  for (const code of ['released', 'deferred-mute', 'deferred-inhibition', 'deferred-blocked',
    'released-waiting', 'waiting-group', 'still-blocked', 'resolved-before', 'unaffected']) {
    if (!counts[code]) continue;
    const chip = element('span', undefined, `summary-chip verdict-${code}`);
    chip.append(element('strong', String(counts[code])), document.createTextNode(VERDICT_TEXT[code] || code));
    summary.append(chip);
  }
  container.append(summary);

  const driftHolder = element('div');
  driftHolder.append(driftBanner(data.drift));
  container.append(driftHolder);

  const verdictCard = element('section', undefined, 'release-section');
  verdictCard.append(element('h3', '哪些告警真的放行 / 继续受阻或等待'));
  const verdictHolder = element('div', undefined, 'table-scroll');
  verdictHolder.id = 'release-verdicts';
  verdictCard.append(verdictHolder);
  container.append(verdictCard);
  renderVerdictTable(data.analysis, context.chooseAlert);

  const groupCard = element('section', undefined, 'release-section');
  groupCard.append(element('h3', '已有通知组的批次更新'));
  const groupHolder = element('div');
  groupHolder.id = 'release-groups';
  groupCard.append(groupHolder);
  container.append(groupCard);
  renderGroupCompare(data.analysis, receiverNames);

  const registerArea = element('div');
  registerArea.id = 'release-register-area';
  container.append(registerArea);

  const commitBtn = byId('release-commit-btn');
  commitBtn.hidden = false;
  commitBtn.disabled = false;
}

function syncCommitButton() {
  const button = byId('release-commit-btn');
  if (!button) return;
  const ready = Boolean(selectedBaseId() && selectedMuteId() && Number.isInteger(byId('release-at').valueAsNumber));
  button.disabled = !ready || busy;
}

async function doPreview() {
  const request = currentRequest();
  if (!request.policy || !request.mute || request.at === null) {
    errorBox('请选择已保存策略、要解除的静默并填写合法解除分钟。');
    return;
  }
  if (!request.capture) {
    errorBox('当前工作台没有可用于预演的录制，请先载入或导入河岸录制。');
    return;
  }
  const data = await write('release/preview', request);
  lastRequest = request;
  previewSignature = signature(request);
  renderReleaseResult(data);
  await context.presentPreview(data);
  byId('release-capture-hint').textContent =
    `预演录制：${context.getCaptureName() || '当前工作台录制'} · 解除分钟 ${request.at}`;
}

async function commitRelease(acceptMerge) {
  const request = currentRequest();
  if (!request.policy || !request.mute || request.at === null) {
    errorBox('请选择已保存策略、要解除的静默并填写合法解除分钟。');
    return;
  }
  if (signature(request) !== previewSignature) {
    errorBox('表单中的策略、静默或解除分钟在预演后已改动，请重新点击“预演解除”核对后再登记。');
    return;
  }
  const payload = {...request};
  if (acceptMerge) payload.accept_merge = true;
  const result = await write('release/commit', payload);
  if (result.status === 'needs-confirmation') {
    renderMergeConfirm(result.assessment);
    return;
  }
  if (result.status === 'conflict') {
    renderConflict(result.assessment);
    return;
  }
  renderSuccess(result);
  await context.onRegistered(result);
  await context.refreshHistory();
  // 刷新下拉但保留当前所选基线；是否以新修订为基线继续由成功面板的按钮显式完成。
  await loadPolicies();
}

async function adoptHead() {
  const head = await read('head');
  if (!head.head) {
    errorBox('当前没有登记过头版策略。');
    return;
  }
  await loadPolicies(head.head);
  byId('release-base').value = head.head;
  await onBaseChange();
  const wanted = lastRequest?.mute;
  if (wanted) fillMuteSelect(baseDocs.get(head.head), wanted);
  if (lastRequest?.at !== undefined) byId('release-at').value = String(lastRequest.at);
  syncAtBounds();
  await doPreview();
}

async function onBaseChange() {
  const baseId = selectedBaseId();
  const policy = await loadBaseDocument(baseId);
  fillMuteSelect(policy);
  byId('release-result').replaceChildren();
  byId('release-register-area')?.remove();
  syncCommitButton();
}

async function loadScenario() {
  const sample = await read('sample?name=riverside-release');
  const captureSaved = await write('items', {kind: 'capture', document: sample.capture});
  const baseSaved = await write('items', {kind: 'policy', document: sample.policy});
  scenarioHead = sample.candidate;
  await context.onScenarioLoaded({
    capture: captureSaved,
    policy: baseSaved,
    candidate: {document: sample.candidate},
  });
  await loadPolicies(baseSaved.id);
  byId('release-base').value = baseSaved.id;
  await onBaseChange();
  fillMuteSelect(baseDocs.get(baseSaved.id), 'maint-gateway-wide');
  byId('release-at').value = '11';
  syncAtBounds();
  byId('release-simulate-head').hidden = false;
  await doPreview();
}

async function simulateHead() {
  if (!scenarioHead) {
    const sample = await read('sample?name=riverside-release');
    scenarioHead = sample.candidate;
  }
  const saved = await write('items', {kind: 'policy', document: scenarioHead});
  await loadPolicies(saved.id);
  await context.refreshHistory();
  await doPreview();
}

export function setupRelease(api) {
  context = {...context, ...api};
  byId('release-form').addEventListener('submit', event => {
    event.preventDefault();
    guard(doPreview);
  });
  byId('release-commit-btn').addEventListener('click', () => guard(() => commitRelease(false)));
  byId('release-refresh-bases').addEventListener('click', () => guard(() => loadPolicies()));
  byId('release-base').addEventListener('change', () => {
    previewSignature = null;
    guard(onBaseChange);
  });
  byId('release-mute').addEventListener('change', () => {
    previewSignature = null;
    syncAtBounds();
  });
  byId('release-at').addEventListener('input', () => {
    previewSignature = null;
    syncCommitButton();
  });
  byId('release-load-scenario').addEventListener('click', () => guard(loadScenario));
  byId('release-simulate-head').addEventListener('click', () => guard(simulateHead));
  byId('release-error').hidden = true;
  guard(() => loadPolicies());
  return {
    async selectBase(id) {
      await loadPolicies(id);
      byId('release-base').value = id;
      previewSignature = null;
      await onBaseChange();
      byId('release-panel').scrollIntoView({block: 'start', behavior: 'smooth'});
    },
  };
}
