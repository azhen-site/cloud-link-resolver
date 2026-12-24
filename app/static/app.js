(() => {
  const $ = (id) => document.getElementById(id);
  let status = null;
  let lastResult = null;
  let currentView = 'home';

  const esc = (s) => String(s ?? '').replace(/[&<>"']/g, c => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
  const toast = (t) => { const e = $('toast'); e.textContent = t; e.classList.add('show'); clearTimeout(e._t); e._t = setTimeout(() => e.classList.remove('show'), 2200); };
  const msg = (t, ok = false) => { const e = $('msg'); e.textContent = t || ''; e.className = 'msg' + (ok ? ' ok' : '') + (t ? '' : ' hidden'); };
  async function api(path, body, method = 'POST') {
    const r = await fetch(path, {
      method, headers: {'Content-Type': 'application/json'},
      body: method === 'POST' ? JSON.stringify(body || {}) : undefined,
    });
    const d = await r.json().catch(() => ({}));
    if (r.status === 401) { $('lock').classList.remove('hidden'); throw new Error(d.error || '需要访问口令'); }
    return d;
  }
  async function copy(text) {
    try { await navigator.clipboard.writeText(text); toast('已复制'); }
    catch {
      const ta = document.createElement('textarea'); ta.value = text; ta.style.position = 'fixed'; ta.style.opacity = '0';
      document.body.appendChild(ta); ta.select(); document.execCommand('copy'); ta.remove(); toast('已复制');
    }
  }
  function curlCmd(f) {
    const parts = ['curl -L'];
    for (const [k, v] of Object.entries(f.headers || {})) parts.push(`-H ${JSON.stringify(k + ': ' + v)}`);
    parts.push(`-o ${JSON.stringify(f.name || 'download')} ${JSON.stringify(f.url)}`);
    return parts.join(' ');
  }
  function aria2Cmd(f) {
    const parts = ['aria2c'];
    for (const [k, v] of Object.entries(f.headers || {})) parts.push(`--header=${JSON.stringify(k + ': ' + v)}`);
    parts.push(`-o ${JSON.stringify(f.name || 'download')} ${JSON.stringify(f.url)}`);
    return parts.join(' ');
  }

  function showView(name) {
    currentView = name;
    for (const v of ['home', 'cred', 'settings']) $('view-' + v).classList.toggle('hidden', v !== name);
    document.querySelectorAll('.nav-item').forEach(b => b.classList.toggle('active', b.dataset.view === name));
    if (name === 'cred') renderCred();
  }

  async function loadStatus() {
    status = await api('/api/status', {}, 'GET');
    if (status.auth_required && !status.ok) { $('lock').classList.remove('hidden'); return; }
    $('server-info').textContent = `本机服务已就绪 · ${status.auth_required ? '已开启访问口令' : '仅本机访问（未设口令）'}`;
    const chips = Object.entries(status.platforms || {}).map(([p, info]) =>
      `<div class="plat" data-p="${p}"><div class="pname">${esc(info.name.replace('网盘','').replace('云盘',''))}</div>
       <div class="pstate"><i class="dot ${info.online ? 'on' : ''}"></i>${info.online ? '在线' : '未登录'}</div></div>`
    ).join('');
    $('platforms').innerHTML = chips;
    document.querySelectorAll('.plat').forEach(el => el.onclick = () => {
      const p = el.dataset.p;
      $('url-input').dataset.hint = p;
      showView('cred');
      $('sms-box').open = true;
      pickSMS(p);
      $('sms-btns').scrollIntoView({behavior:'smooth', block:'center'});
    });
    renderCred();
  }

  // 手机验证码登录
  function smsMsg(t, ok = false) {
    const e = $('sms-msg');
    e.textContent = t || '';
    e.className = ok ? 'badge ok' : 'err';
    e.style.display = t ? 'block' : 'none';
  }
  let smsPlatform = 'xunlei';
  const WEB_CLIENT = {quark: '532', uc: '381'};
  function pickSMS(p) {
    smsPlatform = p;
    document.querySelectorAll('[data-sms]').forEach(b => {
      const on = b.dataset.sms === p;
      b.classList.toggle('primary', on);
      b.classList.toggle('soft', !on);
    });
    const web = !!WEB_CLIENT[p];
    $('sms-direct').classList.toggle('hidden', web);
    $('sms-web').classList.toggle('hidden', !web);
    $('sms-pname').textContent = p === 'baidu' ? '百度' : '迅雷';
    smsMsg('');
  }
  function openWebLogin(p) {
    $('wl-title').textContent = (p === 'quark' ? '夸克' : 'UC') + '官方登录页 · 选短信验证码';
    $('wl-frame').src = `/wl/${p}/custom/login?custom_login_type=mobile&client_id=${WEB_CLIENT[p]}&display=pc`;
    $('wl-modal').classList.remove('hidden');
    smsMsg('在弹窗里选「短信验证码」→ 获取验证码 → 完成滑块 → 登录');
  }
  function closeWebLogin() {
    $('wl-modal').classList.add('hidden');
    $('wl-frame').src = 'about:blank';
  }
  window.addEventListener('message', async e => {
    if (e.source !== $('wl-frame').contentWindow) return;
    const d = e.data || {};
    if (d.type !== 'lr_login_done') return;
    closeWebLogin();
    if (d.ok) {
      smsMsg('登录成功，凭证已保存', true);
      toast('登录成功');
      await loadStatus();
    } else smsMsg(d.error || '登录失败，请重试');
  });

  function renderCred() {
    if (!status) return;
    $('cred-list').innerHTML = Object.entries(status.platforms).map(([p, info]) => {
      const fields = Object.entries(info.fields).map(([key, f]) => `
        <div class="field"><label>${esc(f.label)} ${f.saved ? '<span class="badge ok">已保存</span>' : ''}</label>
        <input data-cred="${p}:${key}" data-mask="${esc(f.masked || '')}" type="text" value="${esc(f.masked || '')}" placeholder="${f.saved ? '留空则不修改，输入新值覆盖' : '粘贴内容到这里'}">
        <div class="hint">${esc(f.hint)}</div></div>`).join('');
      return `<div class="cred-ac" id="cred-${p}">
        <div class="cred-head" data-toggle="${p}"><span>${esc(info.name)} <i class="dot ${info.online ? 'on' : ''}"></i></span><span class="muted small">${info.online ? '已配置' : '未配置凭证'}</span></div>
        <div class="cred-body hidden">
          ${fields}
          <div class="actions">
            <button class="btn primary sm" data-save="${p}">保存凭证</button>
            <button class="btn danger sm" data-del="${p}">清除</button>
          </div>
        </div></div>`;
    }).join('');
    document.querySelectorAll('[data-toggle]').forEach(el => el.onclick = () => el.parentElement.querySelector('.cred-body').classList.toggle('hidden'));
    document.querySelectorAll('[data-save]').forEach(el => el.onclick = async () => {
      const p = el.dataset.save, body = {};
      document.querySelectorAll(`[data-cred^="${p}:"]`).forEach(inp => {
        const key = inp.dataset.cred.split(':')[1];
        const v = inp.value.trim();
        body[key] = (!v || v === inp.dataset.mask) ? '__keep__' : v;
      });
      const r = await api('/api/credentials/' + p, body);
      if (r.ok) { toast('已保存 ' + status.platforms[p].name + ' 凭证'); await loadStatus(); }
      else toast(r.error || '保存失败');
    });
    document.querySelectorAll('[data-del]').forEach(el => el.onclick = async () => {
      const p = el.dataset.del;
      await api('/api/credentials/' + p, {}, 'DELETE');
      toast('已清除'); await loadStatus();
    });
  }

  function renderResult(r) {
    lastResult = r;
    if (!r || !r.ok) { $('result').classList.add('hidden'); return; }
    const hid = r.history_id || (lastResult && lastResult.history_id);
    const files = (r.files || []).map((f, i) => `
      <div class="file">
        <div class="file-head"><div class="file-name">${esc(f.name)}</div><div class="file-size">${esc(f.size_text || '')}</div></div>
        ${f.note ? `<div class="file-note">${esc(f.note)}</div>` : ''}
        <div class="url-box">${esc(f.url)}</div>
        <div class="actions">
          ${hid ? `<a class="btn primary sm" href="/dl/${hid}/${i}">下载</a>` : ''}
          <button class="btn soft sm" data-copy="${i}">复制直链</button>
          <button class="btn sm" data-curl="${i}">cURL</button>
          <button class="btn sm" data-aria2="${i}">aria2</button>
          <a class="btn sm" href="${esc(f.url)}" target="_blank" rel="noopener">打开</a>
        </div>
      </div>`).join('');
    const errs = (r.errors || []).map(e => `<div class="msg">${esc(e.name)}：${esc(e.error)}</div>`).join('');
    const dirs = (r.dirs || []).length ? `<div class="muted small">文件夹未展开：${esc(r.dirs.join('、'))}（把文件夹里单个文件的链接粘进来即可）</div>` : '';
    $('result').innerHTML = `
      <div class="section-head"><h3>${esc(r.platform_name || '')} · 解析结果</h3><span class="badge ok">${(r.files || []).length} 个直链</span></div>
      ${files || '<div class="card muted">没有可下载的文件</div>'}
      ${errs}${dirs}`;
    $('result').classList.remove('hidden');
    const all = r.files || [];
    $('result').querySelectorAll('[data-copy]').forEach(b => b.onclick = () => copy(all[+b.dataset.copy].url));
    $('result').querySelectorAll('[data-curl]').forEach(b => b.onclick = () => copy(curlCmd(all[+b.dataset.curl])));
    $('result').querySelectorAll('[data-aria2]').forEach(b => b.onclick = () => copy(aria2Cmd(all[+b.dataset.aria2])));
  }

  async function doParse() {
    const url = $('url-input').value.trim();
    if (!url) return msg('请先粘贴分享链接');
    msg('正在解析，请稍候…');
    $('btn-parse').disabled = true;
    try {
      const body = { url };
      const pwd = $('pwd-input').value.trim();
      if (pwd) body.pwd = pwd;
      const r = await api('/api/parse', body);
      if (!r.ok) return msg(r.error || '解析失败');
      msg('', true);
      renderResult(r);
      await loadHistory();
      $('result').scrollIntoView({behavior:'smooth', block:'start'});
    } catch (e) { msg(e.message || '解析失败'); }
    finally { $('btn-parse').disabled = false; }
  }

  async function loadHistory() {
    const d = await api('/api/history', {}, 'GET');
    const items = d.items || [];
    if (!items.length) { $('history').innerHTML = '<div class="card muted small">还没有解析记录</div>'; return; }
    $('history').innerHTML = items.map(h => `
      <div class="hitem" data-hid="${h.id}">
        <div><div class="ht">${esc(h.title)}</div>
        <div class="hm">${esc(h.platform_name)} · ${h.count} 个文件 · ${esc(h.size_text)} · ${esc((h.created_at || '').replace('T',' ').slice(5,16))}</div></div>
        <button class="del" data-rm="${h.id}" title="删除">✕</button>
      </div>`).join('');
    $('history').querySelectorAll('.hitem').forEach(el => el.onclick = async (e) => {
      if (e.target.dataset.rm) {
        e.stopPropagation();
        await api('/api/history/' + el.dataset.hid, {}, 'DELETE');
        toast('已删除'); await loadHistory(); return;
      }
      const r = await api('/api/history/' + el.dataset.hid, {}, 'GET');
      if (r.ok) { renderResult(r); $('url-input').value = r.share_url || ''; $('result').scrollIntoView({behavior:'smooth', block:'start'}); }
    });
  }

  let detectTimer = null;
  $('url-input').addEventListener('input', () => {
    clearTimeout(detectTimer);
    detectTimer = setTimeout(async () => {
      const url = $('url-input').value.trim();
      if (!url) { $('detect-badge').textContent = '自动识别'; return; }
      const d = await api('/api/detect', {url}).catch(() => null);
      if (d && d.ok) {
        $('detect-badge').textContent = d.platform_name + (d.pwd ? ' · 提取码 ' + d.pwd : ' · 无提取码');
        $('pwd-input').value = d.pwd || '';
      } else $('detect-badge').textContent = '未识别';
    }, 250);
  });
  $('btn-parse').onclick = doParse;
  $('btn-clipboard').onclick = async () => {
    try {
      const text = await navigator.clipboard.readText();
      if (!text) return toast('剪贴板为空');
      $('url-input').value = text.trim();
      $('url-input').dispatchEvent(new Event('input'));
      toast('已粘贴');
    } catch { toast('浏览器未授权读剪贴板，请长按输入框粘贴'); $('url-input').focus(); }
  };
  $('btn-clear-history').onclick = async () => {
    if (!confirm('清空全部解析记录？')) return;
    await api('/api/history', {}, 'DELETE'); await loadHistory(); toast('已清空');
  };
  $('btn-settings').onclick = () => showView(currentView === 'settings' ? 'home' : 'settings');
  document.querySelectorAll('.nav-item').forEach(b => b.onclick = () => showView(b.dataset.view));
  document.querySelectorAll('[data-sms]').forEach(b => b.onclick = () => pickSMS(b.dataset.sms));
  $('sms-web-open').onclick = () => openWebLogin(smsPlatform);
  $('wl-close').onclick = closeWebLogin;
  pickSMS('xunlei');
  $('sms-send').onclick = async () => {
    const phone = $('sms-phone').value.trim();
    if (!phone) return smsMsg('请先填写手机号');
    $('sms-send').disabled = true;
    smsMsg('正在发送短信…');
    try {
      const r = await api('/api/sms/send', {platform: smsPlatform, phone});
      smsMsg(r.ok ? '验证码已发送，请查收短信（5 分钟内有效）' : (r.error || '发送失败'), r.ok);
    } catch (e) { smsMsg(e.message); }
    finally { $('sms-send').disabled = false; }
  };
  $('sms-login').onclick = async () => {
    const phone = $('sms-phone').value.trim(), code = $('sms-code').value.trim();
    if (!phone || !code) return smsMsg('请填手机号和 6 位验证码');
    $('sms-login').disabled = true;
    try {
      const r = await api('/api/sms/login', {platform: smsPlatform, phone, code});
      if (!r.ok) return smsMsg(r.error || '登录失败');
      const name = smsPlatform === 'baidu' ? '百度' : '迅雷';
      smsMsg(name + '登录成功', true);
      toast(name + '登录成功');
      await loadStatus();
    } catch (e) { smsMsg(e.message); }
    finally { $('sms-login').disabled = false; }
  };
  $('lock-btn').onclick = async () => {
    const r = await api('/api/login', {password: $('lock-pwd').value});
    if (r.ok) { $('lock').classList.add('hidden'); await loadStatus(); await loadHistory(); }
    else $('lock-err').textContent = r.error || '口令不正确';
  };

  // PWA
  if ('serviceWorker' in navigator && location.protocol.startsWith('http')) {
    navigator.serviceWorker.register('/sw.js').catch(() => {});
  }
  (async () => {
    await loadStatus();
    if ($('lock').classList.contains('hidden')) await loadHistory();
    const sp = new URLSearchParams(location.search);
    const q = sp.get('text') || sp.get('url') || '';
    if (q) { $('url-input').value = q; $('url-input').dispatchEvent(new Event('input')); }
  })();
})();
