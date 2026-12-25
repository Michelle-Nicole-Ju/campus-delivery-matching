(function(){
  'use strict';
  const config = window.riderConfig;
  if (!config) return; // Downloaded HTML remains a standalone offline replay.

  const presets = [
    [219000, '骑手03爆胎了，20分钟内无法配送'],
    [450000, '骑手02电动车没电了，需要停运20分钟'],
    [350000, '骑手01头晕，暂停配送20分钟'],
    [500000, '骑手02爆胎了，需要停运20分钟']
  ];
  const failures = {
    deadline_infeasible: '无法兼顾新旧订单时限',
    campus_or_permit: '校区或通行资格不符',
    no_legal_route_or_permit: '无可通行路线或许可已失效'
  };
  const riderName = id => '骑手 ' + num(id);
  const orders = ids => ids.map(id => '订单 ' + num(id)).join('、');
  const online = () => el('provider').value === 'astra';
  const describe = report => `${riderName(report.rider)} · ${report.reason} · 停运 ${report.minutes} 分钟${report.default_time?'（默认值）':''}`;
  const controlIds = ['strategy', 'seek', 'reset', 'play', 'next', 'end', 'rider'];
  let pending = null, loading = false, step = 0, animation = null;

  el('offlineNote').hidden = true;
  el('liveDesk').hidden = false;
  el('provider').options[0].textContent = config.qwen ? 'Qwen2.5 · 本地' : '本地规则';
  el('provider').options[1].disabled = !config.astra;
  if (!config.astra) el('provider').options[1].textContent += '（未找到 Codex）';

  function privacy() {
    el('privacy').textContent = online()
      ? '将故障描述和所选骑手编号发给 Astra，使用当前 Codex 账号的额度。请勿输入个人信息。'
      : (config.qwen ? 'Qwen 在本机识别故障，编号和时长由本地规则校验。' : '当前使用离线规则。配置 Qwen 或登录 Codex 后可使用大模型。')
        + ' 每次模拟一名骑手，未填时长按 20 分钟。';
  }
  function notice(text = '', error = false) {
    el('notice').textContent = text;
    el('notice').classList.toggle('warning', error);
  }
  function lock() {
    const busy = loading || !!pending || !!animation;
    for (const id of controlIds) {
      el(id).disabled = busy || (id === 'next' && !nextAssignment()) || (id === 'play' && t >= limit());
    }
    document.querySelectorAll('#team button,#presets button,#filters button').forEach(b => b.disabled = busy);
    for (const id of ['parse', 'provider', 'message']) el(id).disabled = busy || !!incidentCase;
    el('parse').textContent = loading ? '识别中…' : '识别故障';
    el('confirmRow').hidden = !pending;
    el('trace').hidden = !incidentCase;
    el('skip').hidden = !animation;
    el('replayFault').hidden = el('undoFault').hidden = !!animation;
    el('jumpRepair').hidden = !!animation || !incidentCase || t >= incidentCase.incident.until ||
      incidentCase.incident.until > limit();
  }

  function preset(index) {
    pause();
    incidentCase = null;
    el('strategy').value = 'improved';
    [t, el('message').value] = presets[index];
    notice();
    choose('*');
  }
  el('presets').onclick = e => {
    if (e.target.dataset.preset != null) preset(+e.target.dataset.preset);
  };
  el('provider').onchange = () => { notice(); privacy(); };
  el('message').oninput = () => { if (!loading) notice(); };
  el('faultForm').onsubmit = async e => {
    e.preventDefault();
    if (pending || animation || incidentCase || loading) return;
    pause();
    loading = true;
    lock();
    notice(online() ? '正在等待 Astra 识别故障…' : '正在本机识别故障…');
    try {
      const response = await fetch('/incident', {
        method: 'POST', headers: {'Content-Type':'application/json'},
        body: JSON.stringify({
          message: el('message').value, mode: el('strategy').value, when: t,
          selected: el('rider').value === '*' ? null : +el('rider').value,
          provider: el('provider').value
        })
      });
      const result = await response.json();
      if (!response.ok) throw new Error(result.error || '无法识别，请检查描述。');
      pending = result;
      const info = result.incident;
      const impact = info.released.length + info.held.length;
      notice(`${result.report.source}  /  ${fmt(t)}　${describe(result.report)}。` +
        (impact ? `当前涉及 ${impact} 单。` : '此时没有在手单，停运只影响后续派单。'));
    } catch (error) {
      notice(error instanceof TypeError ? '未连上仿真服务，请重新启动智能调度。' : error.message, true);
    } finally {
      loading = false;
      lock();
    }
  };
  el('cancelFault').onclick = () => { pending = null; notice(); lock(); };
  el('applyFault').onclick = () => {
    incidentCase = pending;
    pending = null;
    notice();
    replay();
  };

  // Replay the ordered decisions recorded by the engine, including events at the
  // same millisecond. Only reveal the replacement after showing its score.
  function queuedState() {
    const {incident, run: result} = incidentCase;
    const outage = result.events.find(e => e.type === 'outage');
    const released = id => incident.released.includes(id);
    return {
      events: result.events.filter(e => e.seq <= outage.seq),
      matches: original().matches.filter(m => !released(m.order)),
      orders: original().orders.map(o => released(o.id)
        ? {...o, rider:null, assigned_ms:null, picked_up_ms:null, delivered_ms:null} : o)
    };
  }
  function replay() {
    pause();
    step = 1;
    interimRun = original();
    t = incidentCase.incident.t;
    animation = setInterval(() => {
      if (++step === 4) finish();
      else {
        if (step === 2) interimRun = queuedState();
        if (step === 3) t = Math.min(limit(), Math.ceil(t / 1000) * 1000);
        draw();
      }
    }, 1550);
    choose('*');
    el('incidentPanel').scrollIntoView({block:'start',behavior:'smooth'});
  }
  function finish() {
    clearInterval(animation);
    animation = null;
    interimRun = null;
    step = 4;
    t = Math.min(limit(), Math.ceil(incidentCase.incident.t / 1000) * 1000);
    draw();
  }
  el('skip').onclick = finish;
  el('replayFault').onclick = replay;
  el('jumpRepair').onclick = () => { pause(); t = incidentCase.incident.until; draw(); };
  el('undoFault').onclick = () => {
    pause();
    t = incidentCase.incident.t;
    incidentCase = null;
    choose('*');
  };

  // Build the score comparison from the actual trace. A baseline proposal may
  // fail the final access check even when it had the best distance score.
  function comparison(id, info) {
    const finalDecision = info.decisions[id];
    const record = finalDecision && finalDecision.t > t ? finalDecision.initial : finalDecision;
    const order = run().orders.find(o => o.id === id);
    const match = run().matches.find(m => m.order === id && m.t <= t);
    const blocked = run().events.find(e => e.order === id && e.type === 'execution_blocked' && e.t <= t);
    const expired = order.expired_ms != null && order.expired_ms <= t;
    const scored = record && record.t <= t;
    const candidates = scored ? record.candidates : [];
    const improved = el('strategy').value === 'improved';
    const unit = improved ? ' 秒' : ' 米';
    const metric = improved ? '新增行程时间' : '取餐距离 + 每张在手单 500 米';
    const best = candidates[0];
    const tied = candidates.length > 1 && candidates[1][0] === best[0];
    let target = '待派队列';
    let detail = '未取餐，可交由其他骑手。';
    if (step >= 3) {
      if (expired) {
        target = '已到期';
        detail = '到期时仍未获派，停止重试。';
      } else if (!scored) {
        detail = '进入待派队列，等待下一次可行的撮合。';
      } else if (!best) {
        detail = '当前没有合适的骑手，后续事件将触发重试。';
      } else {
        detail = `按${metric}从小到大排序。` + (tied ? '最低分相同，优先选择编号较小的骑手。' : '');
      }
    }
    if (step === 4 && match) {
      target = riderName(match.rider);
      detail += ` ${fmt(match.t)} 派单，预计 ${fmt(match.predicted_delivery_ms)} 放餐，承诺 ${fmt(order.deadline_ms)}。`;
    } else if (step === 4 && blocked) {
      target = '执行受阻';
      detail = `提议${riderName(blocked.rider)}，但${failures[blocked.reason] || '执行检查未通过'}，未改派。`;
    }
    const scores = candidates.map(([score, rid]) =>
      `<span class="${step === 4 && match && rid === match.rider ? 'winner' : ''}">${riderName(rid)}　${improved ? score/1000 : +score.toFixed(1)}${unit}</span>`).join('');
    const reasons = scored ? Object.entries(record.rejected)
      .map(([key, n]) => `${n} 人${failures[key] || '未通过检查'}`).join('，') : '';
    return `<article class="decision"><b>订单 ${num(id)}　${riderName(info.rider)} → ${target}</b>
      <p>${detail}</p>${step >= 3 && scores ? `<div class="scores">${scores}</div>` : ''}
      ${step >= 3 && reasons ? `<small>${fmt(record.t)} 筛除原因　${reasons}</small>` : ''}</article>`;
  }

  function explanation(info) {
    if (t < info.t) return `<p>故障将在 ${fmt(info.t)} 发生。当前显示原始分配。</p>`;
    if (step === 1) return `<p>${riderName(info.rider)} 暂停接单，已从可接单名单移除。</p>`;
    const held = info.held.length ?
      `<p class="held">${orders(info.held)} 已取餐，${t < info.until ? '等待骑手恢复，暂不转交。' : '恢复后由原骑手继续送。'}</p>` : '';
    const released = info.released.map(id => comparison(id, info)).join('');
    let status = !held && !released ? '此时没有在手单，后续派单会跳过停运中的骑手。' : '';
    if (step === 4) {
      if (t >= info.until) status += ` ${fmt(info.until)} 已恢复接单。`;
      else status += ` 预计 ${fmt(info.until)} 恢复${info.until > limit() ? '，超出本轮回放时限' : ''}。`;
      if (t === limit()) {
        const count = list => list.filter(o => o.delivered_ms != null && o.delivered_ms <= o.deadline_ms).length;
        status += ` 同一批 40 单，原场景准时 ${count(original().orders)} 单，故障场景准时 ${count(run().orders)} 单。`;
      }
    }
    return held + released + (status ? `<p class="meta">${status}</p>` : '');
  }

  window.renderIncident = () => {
    lock();
    if (!incidentCase) return;
    const {incident, report} = incidentCase;
    el('traceTitle').textContent = `${fmt(incident.t)}　${describe(report)}`;
    el('origin').textContent = report.source;
    [...el('steps').children].forEach((item, i) => {
      item.className = t < incident.t || i >= step ? '' : i === step - 1 ? 'current' : 'past';
    });
    el('explanation').innerHTML = explanation(incident);
  };
  privacy();
  preset(0);
})();
