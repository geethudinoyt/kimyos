/* Kimyos — app logic (runs in Android WebView, also testable in a desktop browser) */
(function () {
  'use strict';

  // Small polyfill for older Android System WebView versions
  if (window.Promise && !Promise.prototype['finally']) {
    Promise.prototype['finally'] = function (cb) {
      var P = this.constructor;
      return this.then(
        function (v) { return P.resolve(cb()).then(function () { return v; }); },
        function (e) { return P.resolve(cb()).then(function () { throw e; }); }
      );
    };
  }
  function makeAbort() {
    if (typeof AbortController !== 'undefined') {
      var c = new AbortController();
      return { signal: c.signal, abort: function () { try { c.abort(); } catch (e) { } } };
    }
    return { signal: undefined, abort: function () { } };
  }

  var $ = function (id) { return document.getElementById(id); };
  var bridge = window.AndroidBridge || null;

  var QUALITY = {
    fast:     { w: 960,  q: 45, fps: 6.0 },
    balanced: { w: 1240, q: 56, fps: 4.5 },
    sharp:    { w: 1600, q: 66, fps: 4.0 }
  };

  var APPS = [
    { id: 'browser',  label: 'Browser',   icon: 'i-globe',   cls: 'g-browser' },
    { id: 'youtube',  label: 'YouTube',   icon: 'i-play',    cls: 'g-youtube' },
    { id: 'explorer', label: 'Explorer',  icon: 'i-folder',  cls: 'g-files' },
    { id: 'notepad',  label: 'Notepad',   icon: 'i-note',    cls: 'g-notes' },
    { id: 'calculator', label: 'Calculator', icon: 'i-calc', cls: 'g-calc' },
    { id: 'terminal', label: 'Terminal',  icon: 'i-term',    cls: 'g-term' },
    { id: 'settings', label: 'Settings',  icon: 'i-gear',    cls: 'g-settings' },
    { id: 'taskmgr',  label: 'Task Mgr',  icon: 'i-task',    cls: 'g-task' }
  ];

  var COMBOS = [
    { l: 'Ctrl+C', key: 'c', mods: ['ctrl'] },
    { l: 'Ctrl+V', key: 'v', mods: ['ctrl'] },
    { l: 'Ctrl+X', key: 'x', mods: ['ctrl'] },
    { l: 'Ctrl+A', key: 'a', mods: ['ctrl'] },
    { l: 'Ctrl+Z', key: 'z', mods: ['ctrl'] },
    { l: 'Ctrl+Shift+Esc', key: 'esc', mods: ['ctrl', 'shift'] },
    { l: 'Alt+Tab', key: 'tab', mods: ['alt'] },
    { l: 'Alt+F4', key: 'f4', mods: ['alt'] },
    { l: 'Win+D', key: 'd', mods: ['win'] },
    { l: 'Win+E', key: 'e', mods: ['win'] }
  ];

  var KEYS = [
    { k: 'esc', l: 'Esc' }, { k: 'tab', l: 'Tab' }, { k: 'backspace', l: '⌫' }, { k: 'delete', l: 'Del' }, { k: 'enter', l: 'Enter' },
    { k: 'home', l: 'Home' }, { k: 'arrowup', l: '↑' }, { k: 'end', l: 'End' }, { k: 'pageup', l: 'PgUp' }, { k: 'f5', l: 'F5' },
    { k: 'arrowleft', l: '←' }, { k: 'arrowdown', l: '↓' }, { k: 'arrowright', l: '→' }, { k: 'pagedown', l: 'PgDn' }, { k: 'f11', l: 'F11' },
    { k: 'printscreen', l: 'PrtSc' }, { k: 'capslock', l: 'Caps' }, { k: 'insert', l: 'Ins' }, { k: 'space', l: 'Space', wide: true }
  ];

  var PAD_SPEEDS = { slow: 1.25, normal: 2.4, fast: 4.2 };

  var state = {
    host: '', port: 47800, pin: '', connected: false, connecting: false,
    pcName: 'PC', info: null,
    quality: 'balanced', activeTab: 'screen', padSpeed: 'normal',
    paused: false, appPaused: false, viewerAsleep: false,
    lastFrameAt: 0, latency: 0, frameFails: 0, stateFails: 0,
    keepAwake: true, screenW: 1920, screenH: 1200, brightness: null,
    shares: [], shareKey: '', downloads: {}, fullViewer: false,
    inbox: [], inboxTotal: 0, inboxSupported: true,
    locked: false, monitor: 0, monitors: [], sleepTimer: null, sleepFireAt: 0, sleepPending: false, pcSleeping: false, wakingPc: false
  };

  var inputQueue = [];
  var inputBusy = false;
  var stickyMods = [];
  var frameTimer = null;
  var frameInFlight = false;
  var frameAbort = null;
  var currentObjectUrl = null;
  var statsTimer = null;
  var sharesTimer = null;
  var frameTimes = [];
  var toastTimer = null;
  var modalAction = null;
  var padDragLocked = false;
  var zoom = { scale: 1, tx: 0, ty: 0 };
  var screenshotBusy = false;
  var shotNames = {};
  var clipHistory = [];
  var macros = [];
  var macroEditId = null;
  var pendingPairLinkAfterUnlock = null;
  var appLockCfg = { enabled: false, hash: '' };
  var monitorKey = '';
  var sleepTickTimer = null;
  var wakeBusy = false;
  var btFabLastTap = 0;

  // ------------------------------------------------------------------ storage
  function loadLast() {
    try {
      var raw = localStorage.getItem('bedcontrol_last');
      return raw ? JSON.parse(raw) : null;
    } catch (e) { return null; }
  }
  function saveLast(obj) {
    try { localStorage.setItem('bedcontrol_last', JSON.stringify(obj)); } catch (e) { }
  }
  function clearLast() {
    try { localStorage.removeItem('bedcontrol_last'); } catch (e) { }
  }
  function loadSaved() {
    var arr = [];
    try {
      var raw = localStorage.getItem('bedcontrol_saved');
      if (raw) arr = JSON.parse(raw);
      if (!Array.isArray(arr)) arr = [];
    } catch (e) { arr = []; }
    // migrate the old single "last PC" into the saved list
    var last = loadLast();
    if (last && last.host && last.pin) {
      var lp = Number(last.port || 47800);
      var found = arr.some(function (p) { return p.host === last.host && Number(p.port || 47800) === lp; });
      if (!found) {
        arr.push({ host: last.host, port: lp, pin: last.pin, name: last.name || '', macs: last.macs || [], lastSeen: last.lastSeen || 0 });
        try { localStorage.setItem('bedcontrol_saved', JSON.stringify(arr)); } catch (e) { }
      }
    }
    return arr;
  }
  function writeSaved(arr) {
    try { localStorage.setItem('bedcontrol_saved', JSON.stringify(arr)); } catch (e) { }
  }
  function savePc(entry) {
    var arr = loadSaved();
    var port = Number(entry.port || 47800);
    var full = {
      host: entry.host, port: port, pin: String(entry.pin || ''),
      name: entry.name || '', macs: entry.macs || [], lastSeen: Date.now()
    };
    var idx = -1;
    for (var i = 0; i < arr.length; i++) {
      if (arr[i].host === full.host && Number(arr[i].port || 47800) === port) { idx = i; break; }
    }
    // Same PC seen at a new address (for example after switching from home Wi-Fi to the phone's hotspot):
    // update its entry instead of piling up stale copies.
    if (idx < 0 && full.name) {
      for (var j = 0; j < arr.length; j++) {
        if (arr[j].name === full.name && Number(arr[j].port || 47800) === port) { idx = j; break; }
      }
    }
    if (idx >= 0) arr[idx] = full; else arr.push(full);
    writeSaved(arr);
    saveLast(full);
  }
  function removeSaved(host, port) {
    var portNum = Number(port || 47800);
    var arr = loadSaved().filter(function (p) { return !(p.host === host && Number(p.port || 47800) === portNum); });
    writeSaved(arr);
    var last = loadLast();
    if (last && last.host === host && Number(last.port || 47800) === portNum) {
      if (arr.length) saveLast(arr[arr.length - 1]); else clearLast();
    }
  }
  function saveQuality() {
    try { localStorage.setItem('bedcontrol_quality', state.quality); } catch (e) { }
  }

  // ------------------------------------------------------------------ helpers
  function clamp01(v) { return Math.max(0, Math.min(1, v)); }
  function baseUrl() { return 'http://' + state.host + ':' + state.port; }
  function haptic(ms) {
    if (bridge && bridge.vibrate) { try { bridge.vibrate(ms || 8); } catch (e) { } }
  }
  function toast(msg, ms) {
    var t = $('toast');
    t.textContent = msg;
    t.classList.add('show');
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(function () { t.classList.remove('show'); }, ms || 2000);
  }
  function escapeHtml(s) {
    return String(s == null ? '' : s).replace(/[&<>"']/g, function (c) {
      return ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' })[c];
    });
  }
  function formatUptime(sec) {
    sec = Math.max(0, Math.floor(sec || 0));
    var d = Math.floor(sec / 86400), h = Math.floor((sec % 86400) / 3600), m = Math.floor((sec % 3600) / 60);
    if (d > 0) return d + 'd ' + h + 'h';
    if (h > 0) return h + 'h ' + m + 'm';
    return m + 'm';
  }

  function rawFetch(url, options, timeoutMs) {
    var ctrl = makeAbort();
    var timer = null;
    var opts = Object.assign({}, options || {}, { cache: 'no-store' });
    if (ctrl.signal) opts.signal = ctrl.signal;
    if (typeof AbortController !== 'undefined') {
      timer = setTimeout(function () { ctrl.abort(); }, timeoutMs || 3500);
    }
    return fetch(url, opts).then(function (res) {
      if (timer) clearTimeout(timer);
      return res;
    }, function (err) {
      if (timer) clearTimeout(timer);
      throw err;
    });
  }

  function api(path, options, timeoutMs) {
    var opts = Object.assign({}, options || {});
    opts.headers = Object.assign({}, opts.headers || {});
    if (state.pin) opts.headers['X-Pin'] = state.pin;
    return rawFetch(baseUrl() + path, opts, timeoutMs || 5000).then(function (res) {
      var ct = res.headers.get('content-type') || '';
      if (ct.indexOf('application/json') !== -1) {
        return res.json().catch(function () { return null; }).then(function (data) {
          if (!res.ok) {
            var err = new Error((data && data.error) || ('HTTP ' + res.status));
            err.status = res.status;
            throw err;
          }
          return data;
        });
      }
      if (!res.ok) {
        var e2 = new Error('HTTP ' + res.status);
        e2.status = res.status;
        throw e2;
      }
      return res;
    });
  }

  function postJson(path, payload, timeoutMs) {
    return api(path, {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify(payload)
    }, timeoutMs || 4000);
  }

  // ------------------------------------------------------------------ discovery
  var foundPcs = [];
  var scanning = false;
  var scanFallbackTimer = null;

  function renderPcList() {
    var list = $('pcList');
    list.innerHTML = '';
    var note = $('nearbyNote');
    var hasBridge = !!(bridge && bridge.discover);
    var saved = loadSaved();
    var rendered = 0;

    function hostPortKey(host, port) { return String(host) + ':' + Number(port || 47800); }
    var savedKeys = {};
    saved.forEach(function (sp) { savedKeys[hostPortKey(sp.host, sp.port)] = true; });

    // Saved PCs (tap = connect instantly with the stored pairing code)
    saved.forEach(function (sp) {
      var match = null;
      for (var i = 0; i < foundPcs.length; i++) {
        if (foundPcs[i].ip === sp.host && Number(foundPcs[i].port || 47800) === Number(sp.port || 47800)) { match = foundPcs[i]; break; }
      }
      var displayName = sp.name || (match && match.name) || sp.host;
      var row = document.createElement('div');
      row.className = 'pc-row';
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pc-item saved';
      btn.innerHTML =
        '<span class="pc-ico"><svg class="icon"><use href="#i-monitor"/></svg></span>' +
        '<span class="pc-meta"><b>' + escapeHtml(displayName) + '</b><small class="mono">Saved · tap to connect · ' + escapeHtml(sp.host) + '</small></span>' +
        '<span class="pc-go"><svg class="icon"><use href="#i-chevR"/></svg></span>';
      btn.addEventListener('click', function () {
        $('hostInput').value = sp.host;
        $('portInput').value = String(sp.port || 47800);
        $('pinInput').value = sp.pin || '';
        showConnectError('');
        updateWakeUI();
        haptic(8);
        connectTo(sp.host, sp.port, sp.pin, false);
      });
      var rm = document.createElement('button');
      rm.type = 'button';
      rm.className = 'pc-remove';
      rm.setAttribute('aria-label', 'Remove ' + displayName);
      rm.innerHTML = '<svg class="icon"><use href="#i-x"/></svg>';
      rm.addEventListener('click', function (e) {
        e.stopPropagation();
        removeSaved(sp.host, sp.port);
        haptic(10);
        renderPcList();
        updateWakeUI();
        toast('Removed ' + displayName, 1400);
      });
      row.appendChild(btn);
      row.appendChild(rm);
      list.appendChild(row);
      rendered++;
    });

    // Nearby discovered PCs that are not saved yet
    foundPcs.forEach(function (pc) {
      if (savedKeys[hostPortKey(pc.ip, pc.port || 47800)]) return;
      var btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'pc-item' + (pc.ip === state.host ? ' selected' : '');
      btn.innerHTML =
        '<span class="pc-ico"><svg class="icon"><use href="#i-monitor"/></svg></span>' +
        '<span class="pc-meta"><b>' + escapeHtml(pc.name || 'Windows PC') + '</b><small class="mono">' + escapeHtml(pc.ip) + ' · Kimyos PC</small></span>' +
        '<span class="pc-go"><svg class="icon"><use href="#i-chevR"/></svg></span>';
      btn.addEventListener('click', function () {
        $('hostInput').value = pc.ip;
        $('portInput').value = String(pc.port || 47800);
        renderPcList();
        updateWakeUI();
        $('pinInput').focus();
        haptic(8);
      });
      list.appendChild(btn);
      rendered++;
    });

    if (rendered === 0) {
      if (scanning) {
        list.innerHTML = '<div class="pc-empty"><div class="spinner"></div><span>Looking for Kimyos PCs on this Wi-Fi…</span></div>';
        note.textContent = 'Make sure Kimyos PC is open on the laptop.';
      } else if (hasBridge) {
        list.innerHTML = '<div class="pc-empty"><svg class="icon" style="width:18px;height:18px;color:#9a9ca2"><use href="#i-wifi"/></svg><span>No PC yet. Check Kimyos PC is open on the laptop, then tap Rescan — or type the address below.</span></div>';
        note.textContent = 'Auto-scan looks for Kimyos PCs on this Wi-Fi. Saved PCs appear here after the first connection.';
      } else {
        note.textContent = 'Auto-scan runs inside the Android app. Type the PC address shown in Kimyos PC below.';
      }
      return;
    }

    if (scanning) {
      var more = document.createElement('div');
      more.className = 'pc-empty';
      more.innerHTML = '<div class="spinner"></div><span>Looking for more PCs on this Wi-Fi…</span>';
      list.appendChild(more);
    }
    note.textContent = scanning ? 'Tap a saved PC to connect instantly.' : 'Tap a saved PC to connect instantly; tap a new PC, then enter its 6-digit code.';
  }

  function startScan() {
    if (!bridge || !bridge.discover) { renderPcList(); return; }
    if (scanning) return;
    scanning = true;
    foundPcs = [];
    renderPcList();
    var btn = $('scanBtn');
    btn.classList.add('scanning');
    try { bridge.discover(); } catch (e) { }
    if (scanFallbackTimer) clearTimeout(scanFallbackTimer);
    scanFallbackTimer = setTimeout(function () {
      if (scanning) { scanning = false; btn.classList.remove('scanning'); renderPcList(); }
    }, 4600);
  }

  window.onPcDiscovered = function (json) {
    try {
      var pc = JSON.parse(json);
      if (!pc || !pc.ip) return;
      var dup = foundPcs.some(function (p) { return p.name === pc.name && p.ip === pc.ip; });
      if (!dup) foundPcs.push(pc);
      renderPcList();
    } catch (e) { }
  };
  window.onDiscoverDone = function () {
    scanning = false;
    $('scanBtn').classList.remove('scanning');
    if (scanFallbackTimer) { clearTimeout(scanFallbackTimer); scanFallbackTimer = null; }
    renderPcList();
  };

  // ------------------------------------------------------------------ connect
  function showConnectError(msg) {
    $('connectError').textContent = msg || '';
  }
  function setConnecting(on) {
    state.connecting = !!on;
    var b = $('connectBtn');
    b.classList.toggle('loading', !!on);
    b.disabled = !!on;
    b.querySelector('.btn-label').textContent = on ? 'Connecting…' : 'Connect to PC';
  }

  function parseHost(raw, portRaw) {
    var h = String(raw || '').trim();
    var port = parseInt(portRaw, 10) || 47800;
    h = h.replace(/^https?:\/\//i, '').replace(/\/.*$/, '');
    var m = h.match(/^([^:\s]+):(\d+)$/);
    if (m) { h = m[1]; port = parseInt(m[2], 10) || port; }
    return { host: h, port: port };
  }

  // ------------------------------------------------------------------ wake-on-LAN helpers
  function currentFieldsTarget() {
    return parseHost($('hostInput').value, $('portInput').value);
  }
  function savedEntryFor(host, port) {
    if (!host) return null;
    var arr = loadSaved();
    var pnum = Number(port || 47800);
    for (var i = 0; i < arr.length; i++) {
      if (arr[i].host === host && Number(arr[i].port || 47800) === pnum) return arr[i];
    }
    return null;
  }
  function wakeTarget() {
    var t = currentFieldsTarget();
    var entry = savedEntryFor(t.host, t.port);
    if (entry && entry.macs && entry.macs.length) {
      return { host: entry.host, port: entry.port, pin: entry.pin || '', name: entry.name || entry.host, macs: entry.macs };
    }
    if (!t.host) {
      var last = loadLast();
      if (last && last.macs && last.macs.length) {
        return { host: last.host, port: last.port || 47800, pin: last.pin || '', name: last.name || last.host, macs: last.macs };
      }
    }
    return null;
  }
  function storedMacs() {
    var t = wakeTarget();
    return (t && t.macs) || [];
  }
  function btInfo() {
    try {
      if (bridge && typeof bridge.btWakeInfo === 'function') return JSON.parse(bridge.btWakeInfo() || '{}') || {};
    } catch (e) { }
    return {};
  }
  function updateWakeUI() {
    var t = wakeTarget();
    var canWake = !!(bridge && (bridge.wakeLan || bridge.btWakeSend));
    var show = canWake && !!t;
    $('wakeWrap').classList.toggle('hidden', !show);
    if (show) {
      var info = btInfo();
      var btTxt;
      if (info.enabled && info.hostAddr) btTxt = 'Wake also sends the Spacebar twice over Bluetooth' + (info.connected ? ' (connected)' : '') + ' and Wake-on-LAN packets.';
      else btTxt = 'Wake sends Wake-on-LAN packets. Pair the Bluetooth keyboard in the Power tab once for reliable wake from Sleep.';
      $('wakeHint').textContent = 'Wakes ' + (t.name || t.host) + ' (' + t.host + '), then connects automatically. ' + btTxt;
    }
  }
  var btUi = { info: {}, devices: [], visibleUntil: 0, timer: null };
  function btBridge() { return !!(bridge && typeof bridge.btWakeStart === 'function'); }
  function renderBtDevices() {
    var box = $('btDevicesBox');
    if (!box) return;
    box.innerHTML = '';
    var list = btUi.devices || [];
    if (!list.length) { box.classList.add('hidden'); return; }
    var head = document.createElement('div');
    head.className = 'bt-devices-head';
    head.textContent = 'Tap your PC to pair:';
    box.appendChild(head);
    for (var i = 0; i < list.length; i++) {
      (function (dev) {
        var b = document.createElement('button');
        b.type = 'button';
        b.className = 'bt-device-btn';
        b.innerHTML = '<span>' + escapeHtml(dev.name || dev.addr) + '</span><small>' + escapeHtml(dev.addr || '') + (dev.computer ? ' - computer' : '') + '</small>';
        b.addEventListener('click', function () {
          haptic(10);
          if (bridge && bridge.btWakePair) { try { bridge.btWakePair(dev.addr); } catch (e) { } }
          $('btWakePowerStatus').textContent = 'Pairing with ' + (dev.name || dev.addr) + '... confirm the request on the phone and the PC.';
        });
        box.appendChild(b);
      })(list[i]);
    }
    box.classList.remove('hidden');
  }
  function refreshBtWakeCard() {
    var el = $('btWakePowerStatus');
    if (!el) return;
    if (!btBridge()) {
      el.textContent = 'Bluetooth keyboard wake works in the Kimyos Android app.';
      return;
    }
    var info = btInfo();
    btUi.info = info;
    renderBtWakeCard(info);
  }
  function renderBtWakeCard(info) {
    var el = $('btWakePowerStatus');
    if (!el) return;
    var btn = $('btWakeConnectBtn');
    var testBtn = $('btWakeTestBtn');
    var visBtn = $('btWakeVisibleBtn');
    var remBtn = $('btWakeRemoveBtn');
    if (info.supported === false) {
      el.textContent = 'This phone cannot act as a Bluetooth keyboard (Android 9+ needed). Use "Keep PC awake (rest mode)" instead.';
      if (btn) btn.classList.add('hidden');
      if (testBtn) testBtn.classList.add('hidden');
      if (visBtn) visBtn.classList.add('hidden');
      if (remBtn) remBtn.classList.add('hidden');
      renderBtDevices();
      return;
    }
    var paired = !!(info.enabled && info.hostAddr);
    var connected = !!(info.enabled && info.connected);
    var visSec = 0;
    if (info.visibleSec && info.visibleSec > 0) {
      if (!btUi.visibleUntil) btUi.visibleUntil = Date.now() + info.visibleSec * 1000;
      visSec = Math.max(0, Math.ceil((btUi.visibleUntil - Date.now()) / 1000));
      if (visSec <= 0) btUi.visibleUntil = 0;
    } else {
      btUi.visibleUntil = 0;
    }
    var text;
    if (connected) {
      text = 'Connected to ' + (info.host || 'your PC') + ' - Wake presses the Spacebar twice over Bluetooth (plus Wake-on-LAN) and reconnects automatically.';
    } else if (paired) {
      if (!info.bluetoothOn) text = 'Paired with ' + (info.host || 'your PC') + ', but Bluetooth is off. Turn Bluetooth on, then tap Reconnect.';
      else text = 'Paired with ' + (info.host || 'your PC') + '. It reconnects automatically when you tap Wake or reopen Kimyos.';
    } else if (visSec > 0) {
      text = 'Visible as "' + (info.adapterName || 'this phone') + '" for ' + visSec + ' s. On the PC: Settings > Bluetooth & devices > Add device > Bluetooth > tap it.';
    } else if (info.pairing) {
      text = 'Pairing... confirm the request on the phone and on the PC.';
    } else if (info.scanning) {
      text = 'Searching for nearby PCs... tap your laptop below when it appears.';
    } else {
      text = 'Pair this phone once as a Bluetooth keyboard for your PC. Then Wake presses the Spacebar twice over Bluetooth to wake it from Sleep.';
    }
    if (!connected && info.error) text += ' (' + info.error + ')';
    el.textContent = text;
    if (btn) {
      btn.classList.remove('hidden');
      btn.textContent = paired ? 'Reconnect Bluetooth keyboard' : 'Connect as Bluetooth keyboard';
      btn.disabled = !!info.scanning;
    }
    if (testBtn) testBtn.classList.toggle('hidden', !paired);
    if (visBtn) visBtn.classList.toggle('hidden', connected || paired);
    if (remBtn) remBtn.classList.toggle('hidden', !(info.enabled || info.hostAddr));
    renderBtDevices();
    if (visSec > 0 && !btUi.timer) {
      btUi.timer = setInterval(function () {
        var s = Math.max(0, Math.ceil((btUi.visibleUntil - Date.now()) / 1000));
        if (s <= 0) {
          clearInterval(btUi.timer); btUi.timer = null; btUi.visibleUntil = 0;
          if (bridge && bridge.btWakeRefresh) { try { bridge.btWakeRefresh(); } catch (e) { } }
        } else {
          renderBtWakeCard(btUi.info || {});
        }
      }, 1000);
    } else if (visSec <= 0 && btUi.timer) {
      clearInterval(btUi.timer); btUi.timer = null;
    }
  }
  window.onBtStatus = function (s) {
    try {
      var info = (typeof s === 'string') ? JSON.parse(s || '{}') : (s || {});
      btUi.info = info;
      if (!(info.visibleSec > 0)) btUi.visibleUntil = 0;
      renderBtWakeCard(info);
    } catch (e) { }
  };
  window.onBtDevices = function (s) {
    try {
      var arr = (typeof s === 'string') ? JSON.parse(s || '[]') : (s || []);
      btUi.devices = Array.isArray(arr) ? arr : [];
      renderBtDevices();
    } catch (e) { }
  };
  function btStartPairing() {
    if (!btBridge()) { toast('Bluetooth keyboard wake works in the Kimyos Android app'); return; }
    haptic(10);
    $('btWakePowerStatus').textContent = 'Asking the PC to become discoverable, then searching for nearby PCs...';
    postJson('/api/input', { t: 'bt_discover', seconds: 120 }).catch(function () { }).then(function () {
      try { bridge.btWakeStart(); } catch (e) { toast('Could not start Bluetooth pairing'); }
    });
  }
  function btStartVisible() {
    if (!btBridge()) return;
    haptic(10);
    postJson('/api/input', { t: 'bt_discover', seconds: 120 }).catch(function () { }).then(function () {
      try { bridge.btWakeVisible(); } catch (e) { toast('Could not start Bluetooth pairing'); }
    });
  }
  function wakeSavedPc() {
    var t = wakeTarget();
    if (!t) { toast('Connect to your PC once first'); return; }
    if (!(bridge && (bridge.wakeLan || bridge.btWakeSend))) { toast('Wake works in the Android app'); return; }
    var pin = t.pin || String($('pinInput').value || '').trim();
    if (!/^\d{6}$/.test(pin)) { toast('Enter the 6-digit pairing code first'); return; }
    if (wakeBusy) { toast('Already trying to wake the PC...', 1500); return; }
    wakeBusy = true;
    if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(true); } catch (e) { } }
    var btn = $('wakeBtn'); if (btn) btn.disabled = true;
    var btSent = false;
    if (bridge && typeof bridge.btWakeSend === 'function') { try { btSent = !!bridge.btWakeSend(); } catch (e) { } }
    function sendWol() {
      if (bridge && bridge.wakeLan) {
        for (var i = 0; i < t.macs.length; i++) {
          try { bridge.wakeLan(t.macs[i].mac); } catch (e) { }
        }
      }
    }
    sendWol();
    haptic(25);
    toast(btSent ? 'Waking PC (Bluetooth key + Wake-on-LAN)...' : 'Waking PC...', 1800);
    var started = Date.now();
    var lastBurst = started;
    function stopWake() { wakeBusy = false; if (btn) btn.disabled = false; }
    function pollWake() {
      if (!wakeBusy) return;
      var now = Date.now();
      var elapsed = Math.max(0, Math.round((now - started) / 1000));
      if (now - lastBurst >= 6000) {
        lastBurst = now;
        sendWol();
        if (btSent && typeof bridge.btWakeSend === 'function') { try { bridge.btWakeSend(); } catch (e) { } }
      }
      $('wakeHint').textContent = 'Waking ' + (t.name || t.host) + '... waiting for the PC to answer (' + elapsed + ' s). Keep this screen open. ' + (btSent ? 'Bluetooth key + Wake-on-LAN are being retried.' : 'If it does not wake, set up Bluetooth wake below or use rest mode.') + ' If nothing works, the hardware cannot wake from Sleep over Wi-Fi or Bluetooth from this phone - press a key on the PC and use "Keep PC awake (rest mode)".';
      rawFetch('http://' + t.host + ':' + t.port + '/api/ping', {}, 1600).then(function (res) {
        if (!res.ok) throw new Error('bad_status');
        return res.json();
      }).then(function (info) {
        if (!info || info.app !== 'BedControl') throw new Error('not_kimyos');
        stopWake();
        haptic(15);
        $('wakeHint').textContent = 'PC is awake - connecting...';
        $('hostInput').value = t.host;
        $('portInput').value = String(t.port || 47800);
        $('pinInput').value = pin;
        connectTo(t.host, t.port || 47800, pin, false);
      }).catch(function () {
        if (!wakeBusy) return;
        if (Date.now() - started > 55000) {
          stopWake();
          if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(false); } catch (e) { } }
          $('wakeHint').textContent = 'No answer after 55 s. If Bluetooth wake is set up, check Bluetooth is on and Kimyos is in front. For Wake-on-LAN, wired Ethernet is most reliable. On this laptop, "Keep PC awake (rest mode)" + Screen on is the guaranteed option.';
          toast('PC did not answer yet', 2600);
          updateWakeUI();
          return;
        }
        setTimeout(pollWake, 1500);
      });
    }
    pollWake();
  }

  function connectTo(rawHost, rawPort, rawPin, silent) {
    if (state.connecting) return;
    var p = parseHost(rawHost, rawPort);
    var pin = String(rawPin || '').trim();
    if (!silent) showConnectError('');
    if (!p.host) {
      if (!silent) showConnectError('Enter the PC address shown in the desktop app.');
      return;
    }
    if (!/^\d{6}$/.test(pin)) {
      if (!silent) showConnectError('Enter the 6-digit pairing code shown in Kimyos PC.');
      return;
    }
    setConnecting(true);

    rawFetch('http://' + p.host + ':' + p.port + '/api/ping', {}, 2600).then(function (res) {
      if (!res.ok) throw new Error('bad_status');
      return res.json();
    }).then(function (info) {
      if (!info || info.app !== 'BedControl') {
        var err = new Error('not_bedcontrol'); err.userMessage = 'That device is not running Kimyos PC.'; throw err;
      }
      state.host = p.host; state.port = p.port; state.pin = pin;
      return api('/api/state', {}, 4000).then(function (st) {
        state.info = info;
        savePc({
          host: p.host, port: p.port, pin: pin,
          name: (st && st.name) || info.name || '',
          macs: (st && st.macs) || []
        });
        updateWakeUI();
        renderPcList();
        setConnecting(false);
        enterControl(st);
      });
    }).catch(function (err) {
      setConnecting(false);
      state.connected = false;
      updateWakeUI();
      if (silent) { startScan(); return; }
      var msg = 'Can\'t reach the PC. Check you are on the same Wi-Fi and Kimyos PC is running.';
      if (err && err.status === 401) msg = 'Wrong pairing code. Check the 6-digit code on the PC.';
      else if (err && err.status === 429) msg = 'Too many wrong codes. Wait a minute, then try again.';
      else if (err && err.userMessage) msg = err.userMessage;
      else if (err && err.status) msg = 'The PC replied with an error (HTTP ' + err.status + ').';
      else if (storedMacs().length) msg = 'Can\'t reach the PC. If it is asleep, tap "Wake sleeping PC" below: it wakes the PC and connects automatically.';
      showConnectError(msg);
    });
  }

  // ------------------------------------------------------------------ guide / help
  var guideFirstRun = false;
  function guideSeen() {
    try { return localStorage.getItem('bedcontrol_guide_seen') === '1'; } catch (e) { return false; }
  }
  function openGuide(firstRun) {
    guideFirstRun = !!firstRun;
    $('guideKicker').textContent = firstRun ? 'QUICK TIPS' : 'HOW TO USE';
    $('guide').classList.remove('hidden');
  }
  function closeGuide() {
    $('guide').classList.add('hidden');
    if (guideFirstRun) {
      guideFirstRun = false;
      try { localStorage.setItem('bedcontrol_guide_seen', '1'); } catch (e) { }
    }
  }
  function hideGuide() {
    guideFirstRun = false;
    $('guide').classList.add('hidden');
  }

  // ------------------------------------------------------------------ screens & control entry
  function showScreen(name) {
    $('connectScreen').classList.toggle('active', name === 'connect');
    $('controlScreen').classList.toggle('active', name === 'control');
  }

  function enterControl(st) {
    if (state.fullViewer) exitFullViewer(true);
    state.connected = true;
    state.shares = []; state.shareKey = ''; state.downloads = {};
    padDragLocked = false;
    updatePadDragButton();
    sendInput({ t: 'up', button: 'left' });
    state.frameFails = 0; state.stateFails = 0; state.viewerAsleep = false;
    state.lastFrameAt = 0; state.latency = 0;
    state.pcName = (st && st.name) || (state.info && state.info.name) || 'PC';
    $('pcName').textContent = state.pcName;
    showConnectError('');
    showScreen('control');
    $('screenImg').classList.remove('ready');
    $('viewerWrap').classList.remove('ready');
    $('viewerWrap').classList.remove('asleep');
    hideReconnect();
    applyState(st);
    switchTab(state.activeTab || 'screen');
    refreshBtWakeCard();
    updateQualityUI();
    if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(true); } catch (e) { } }
    startFrames();
    refreshInbox();
    scheduleShares(500);
    scheduleState(100);
    syncNativeWatch();
    updateWakeFab();
    if (!guideSeen()) openGuide(true);
  }

  function showSleepOverlay(title, text) {
    var ov = $('sleepOverlay');
    if (!ov) return;
    if (title) $('sleepOverlayTitle').textContent = title;
    if (text) $('sleepOverlayText').textContent = text;
    ov.classList.remove('hidden');
  }
  function hideSleepOverlay() {
    var ov = $('sleepOverlay');
    if (ov) ov.classList.add('hidden');
  }
  function enterPcSleeping(kind) {
    if (!state.connected) return;
    state.pcSleeping = true;
    state.sleepPending = false;
    state.wakingPc = false;
    stopFrames();
    if (statsTimer) { clearTimeout(statsTimer); statsTimer = null; }
    if (sharesTimer) { clearTimeout(sharesTimer); sharesTimer = null; }
    hideReconnect();
    if (kind === 'lost') {
      showSleepOverlay('PC is not responding', 'It may be asleep or the connection dropped. Tap Wake PC to wake it with the Bluetooth Spacebar key and Wake-on-LAN, or Disconnect.');
    } else {
      showSleepOverlay('PC is sleeping', 'Tap Wake PC: Kimyos presses the Spacebar twice over Bluetooth (if paired) and sends Wake-on-LAN packets, then reconnects automatically.');
    }
    var sb = $('sleepWakeBtn'); if (sb) sb.disabled = false;
    if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(true); } catch (e) { } }
  }
  function sleepBtSend() {
    if (bridge && typeof bridge.btWakeSend === 'function') { try { return !!bridge.btWakeSend(); } catch (e) { } }
    return false;
  }
  function sleepWolSend(macs) {
    if (bridge && bridge.wakeLan) {
      for (var i = 0; i < macs.length; i++) { try { bridge.wakeLan(macs[i].mac); } catch (e) { } }
    }
  }
  function wakePcFromOverlay() {
    if (state.wakingPc || !state.pcSleeping) return;
    var host = state.host;
    var port = state.port || 47800;
    var entry = savedEntryFor(host, port);
    var macs = (entry && entry.macs) || [];
    state.wakingPc = true;
    haptic(20);
    var btSent = sleepBtSend();
    sleepWolSend(macs);
    var started = Date.now();
    var lastBurst = started;
    var btn = $('sleepWakeBtn'); if (btn) btn.disabled = true;
    function setTxt(x) { var e = $('sleepOverlayText'); if (e) e.textContent = x; }
    function finish() { state.wakingPc = false; if (btn) btn.disabled = false; }
    function poll() {
      if (!state.pcSleeping || !state.wakingPc) return;
      var now = Date.now();
      var elapsed = Math.max(0, Math.round((now - started) / 1000));
      if (now - lastBurst >= 6000) {
        lastBurst = now;
        sleepWolSend(macs);
        if (btSent) sleepBtSend();
      }
      setTxt('Waking ' + state.pcName + '... waiting for it to answer (' + elapsed + ' s). ' + (btSent ? 'Bluetooth Spacebar key + Wake-on-LAN are being retried.' : 'Wake-on-LAN packets are being sent. Pair the Bluetooth keyboard in Power for the most reliable wake.'));
      rawFetch('http://' + host + ':' + port + '/api/ping', {}, 1600).then(function (res) {
        if (!res.ok) throw new Error('bad');
        return res.json();
      }).then(function (info) {
        if (!info || info.app !== 'BedControl') throw new Error('bad');
        finish();
        resumeAfterSleep();
      }).catch(function () {
        if (!state.pcSleeping || !state.wakingPc) return;
        if (Date.now() - started > 55000) {
          finish();
          setTxt('Still no answer after 55 s. If the PC did not wake, press a key on the laptop once. Next time keep "Keep PC awake (rest mode)" ON so it never sleeps.');
          toast('PC did not answer yet', 2600);
          return;
        }
        setTimeout(poll, 1500);
      });
    }
    setTxt('Waking ' + state.pcName + '...');
    poll();
  }
  function resumeAfterSleep() {
    state.pcSleeping = false;
    state.wakingPc = false;
    hideSleepOverlay();
    haptic(15);
    toast('PC is awake - connected', 1800);
    if (!state.connected) return;
    state.frameFails = 0; state.stateFails = 0; state.lastFrameAt = 0;
    updateReconnect();
    refreshState();
    if (!state.viewerAsleep && !state.paused && !state.appPaused && document.visibilityState !== 'hidden') startFrames();
    scheduleShares(200);
    if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(true); } catch (e) { } }
  }
  function checkSleepingPing() {
    if (!state.connected || !state.pcSleeping) return;
    rawFetch('http://' + state.host + ':' + (state.port || 47800) + '/api/ping', {}, 1500).then(function (r) {
      return r.ok ? r.json() : null;
    }).then(function (info) {
      if (info && info.app === 'BedControl' && state.pcSleeping && !state.wakingPc) resumeAfterSleep();
    }).catch(function () { });
  }
  function disconnectLocal(message) {
    if (state.fullViewer) exitFullViewer(true);
    releasePadDragLock(true);
    state.connected = false;
    state.sleepPending = false;
    state.pcSleeping = false;
    state.wakingPc = false;
    hideSleepOverlay();
    if (sharesTimer) { clearTimeout(sharesTimer); sharesTimer = null; }
    state.shares = []; state.shareKey = ''; state.downloads = {};
    renderShares(); updateFilesBadge();
    syncNativeWatch();
    stopFrames();
    if (statsTimer) { clearTimeout(statsTimer); statsTimer = null; }
    clearPendingTap();
    inputQueue.length = 0; inputBusy = false;
    clearPendingInput();
    if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(false); } catch (e) { } }
    if (currentObjectUrl) { try { URL.revokeObjectURL(currentObjectUrl); } catch (e) { } currentObjectUrl = null; }
    var img = $('screenImg'); img.onload = null; img.removeAttribute('src'); img.classList.remove('ready');
    $('viewerWrap').classList.remove('ready', 'asleep');
    hideModal();
    hideGuide();
    var last = loadLast();
    if (last) {
      $('hostInput').value = last.host || '';
      $('portInput').value = String(last.port || 47800);
      if (last.pin) $('pinInput').value = last.pin;
    }
    showScreen('connect');
    renderPcList();
    updateWakeUI();
    updateWakeFab();
    if (message) toast(message, 2600);
  }

  function handleAuthLost() {
    var last = loadLast();
    if (last) { delete last.pin; saveLast(last); }
    $('pinInput').value = '';
    disconnectLocal('Pairing code changed — reconnect with the new code.');
    $('connectError').textContent = 'Pairing code changed. Enter the new 6-digit code shown in Kimyos PC.';
    $('pinInput').focus();
  }

  function scheduleState(delay) {
    if (statsTimer) clearTimeout(statsTimer);
    statsTimer = setTimeout(refreshState, delay == null ? 3500 : delay);
  }

  function refreshState() {
    statsTimer = null;
    if (!state.connected || state.pcSleeping) return;
    api('/api/state', {}, 3500).then(function (st) {
      state.stateFails = 0;
      applyState(st);
      updateReconnect();
      updateConnLine();
    }).catch(function (err) {
      if (err && err.status === 401) { handleAuthLost(); return; }
      if (state.connected && !state.pcSleeping) {
        state.stateFails++;
        updateReconnect();
        updateConnLine();
        if (state.stateFails >= 3) { enterPcSleeping('lost'); return; }
      }
    }).finally(function () {
      if (state.connected && !state.pcSleeping) scheduleState(3500);
    });
  }

  function applyState(st) {
    if (!st) return;
    if (st.name) { state.pcName = st.name; $('pcName').textContent = st.name; }
    var scr = st.screen || {};
    if (scr.w && scr.h) {
      if (scr.w !== state.screenW || scr.h !== state.screenH) {
        state.screenW = scr.w; state.screenH = scr.h;
        if (!state.fullViewer) $('viewerWrap').style.aspectRatio = scr.w + ' / ' + scr.h;
      }
      if (state.fullViewer) layoutFullViewer();
    }
    if (Array.isArray(st.monitors)) { state.monitors = st.monitors; }
    if (typeof st.monitor === 'number') state.monitor = st.monitor;
    updateMonitorUI();
    if (st.sleep_timer && st.sleep_timer.active) {
      state.sleepTimer = st.sleep_timer;
      state.sleepFireAt = Date.now() + (Number(st.sleep_timer.remaining_sec) || 0) * 1000;
    } else {
      state.sleepTimer = null;
      state.sleepFireAt = 0;
    }
    updateSleepTimerUI();
    applyShares(st.shares || []);
    state.keepAwake = !!st.keep_awake;
    $('keepAwakeToggle').checked = state.keepAwake;

    var bat = st.battery;
    var chip = $('battChip');
    if (bat && typeof bat.percent === 'number') {
      $('battChipText').textContent = bat.percent + '%';
      chip.classList.toggle('good', !!bat.plugged);
      $('stBatt').textContent = bat.percent + '%';
      $('stPower').textContent = bat.plugged ? 'Plugged in' : 'On battery';
    } else {
      $('battChipText').textContent = 'AC';
      chip.classList.add('good');
      $('stBatt').textContent = '—';
      $('stPower').textContent = 'AC power';
    }
    $('stCpu').textContent = (st.cpu_percent != null ? Math.round(st.cpu_percent) : '—') + '%';
    $('stMem').textContent = (st.mem_percent != null ? Math.round(st.mem_percent) : '—') + '%';
    $('stIp').textContent = (st.ip || state.host || '—') + (st.port ? ':' + st.port : '');
    $('stUptime').textContent = formatUptime(st.uptime_sec);
    if (typeof st.brightness === 'number') {
      state.brightness = st.brightness;
      $('brightVal').textContent = st.brightness + '%';
    } else {
      state.brightness = null;
      $('brightVal').textContent = '—';
    }
  }

  function scheduleShares(delay) {
    if (sharesTimer) { clearTimeout(sharesTimer); sharesTimer = null; }
    if (!state.connected) return;
    sharesTimer = setTimeout(refreshShares, delay == null ? 1500 : delay);
  }

  function refreshShares() {
    sharesTimer = null;
    if (!state.connected || state.pcSleeping) return;
    if (state.locked) { scheduleShares(1800); return; }
    if (state.appPaused || state.paused || document.visibilityState === 'hidden') { scheduleShares(1800); return; }
    api('/api/shares', {}, 2500).then(function (r) {
      if (!state.connected || state.pcSleeping) return;
      applyShares((r && r.shares) || []);
      scheduleShares(1500);
    }).catch(function (err) {
      if (err && err.status === 401) { handleAuthLost(); return; }
      if (state.connected && !state.pcSleeping) scheduleShares(2600);
    });
  }

  // ------------------------------------------------------------------ frames
  function canStream() {
    return state.connected && !state.locked && !state.paused && !state.appPaused && !state.viewerAsleep && !state.sleepPending && !state.pcSleeping && document.visibilityState !== 'hidden';
  }
  function stopFrames() {
    frameTimes = [];
    if (frameTimer) { clearTimeout(frameTimer); frameTimer = null; }
    if (frameAbort) { try { frameAbort.abort(); } catch (e) { } frameAbort = null; }
    frameInFlight = false;
  }
  function startFrames() {
    stopFrames();
    scheduleFrame(0);
  }
  function scheduleFrame(ms) {
    if (frameTimer) clearTimeout(frameTimer);
    frameTimer = setTimeout(pullFrame, Math.max(0, ms || 0));
  }

  function pullFrame() {
    frameTimer = null;
    if (state.pcSleeping) return;
    if (!canStream()) { scheduleFrame(350); return; }
    if (frameInFlight) return;
    frameInFlight = true;

    var q = QUALITY[state.quality] || QUALITY.balanced;
    var ctrl = makeAbort();
    frameAbort = ctrl;
    var timedOut = false;
    var to = setTimeout(function () { timedOut = true; ctrl.abort(); }, 4500);
    var t0 = performance.now();

    var frameOpts = { headers: { 'X-Pin': state.pin }, cache: 'no-store' };
    if (ctrl.signal) frameOpts.signal = ctrl.signal;
    fetch(baseUrl() + '/api/screen?w=' + q.w + '&q=' + q.q, frameOpts).then(function (res) {
      clearTimeout(to);
      if (res.status === 401) { var e = new Error('auth'); e.status = 401; throw e; }
      if (!res.ok) throw new Error('HTTP ' + res.status);
      return res.blob();
    }).then(function (blob) {
      if (!blob || blob.size < 250) throw new Error('empty frame');
      var url = URL.createObjectURL(blob);
      var img = $('screenImg');
      img.onload = function () {
        var old = currentObjectUrl;
        currentObjectUrl = url;
        img.classList.add('ready');
        $('viewerWrap').classList.add('ready');
        if (old && old !== url) { try { URL.revokeObjectURL(old); } catch (e) { } }
        state.lastFrameAt = Date.now();
        state.latency = Math.round(performance.now() - t0);
        state.frameFails = 0;
        updateReconnect();
        updateConnLine();
        var el = Math.max(1, performance.now() - t0);
        frameTimes.push(performance.now());
        if (frameTimes.length > 16) frameTimes.shift();
        var fpsShow;
        if (frameTimes.length >= 2) {
          var fspan = (frameTimes[frameTimes.length - 1] - frameTimes[0]) / 1000;
          fpsShow = fspan > 0 ? (frameTimes.length - 1) / fspan : 0;
        } else {
          fpsShow = 1000 / el;
        }
        $('frameInfo').textContent = fpsShow.toFixed(1) + ' fps · ' + state.latency + ' ms';
      };
      img.onerror = function () { try { URL.revokeObjectURL(url); } catch (e) { } };
      img.src = url;
    }).catch(function (err) {
      clearTimeout(to);
      if (err && err.status === 401) { handleAuthLost(); return; }
      if (!timedOut && err && err.name === 'AbortError') { return; }
      if (state.connected && !state.viewerAsleep && !state.pcSleeping) {
        state.frameFails++;
        updateReconnect();
        updateConnLine();
      }
    }).finally(function () {
      clearTimeout(to);
      frameInFlight = false;
      if (frameAbort === ctrl) frameAbort = null;
      if (state.connected && !state.viewerAsleep && !state.pcSleeping) {
        var qq = QUALITY[state.quality] || QUALITY.balanced;
        var elapsed = performance.now() - t0;
        scheduleFrame(Math.max(15, (1000 / qq.fps) - elapsed));
      }
    });
  }

  function wakeDisplay() {
    if (!state.connected) return;
    haptic(9);
    state.viewerAsleep = false;
    $('viewerWrap').classList.remove('asleep');
    if (state.pcSleeping) { wakePcFromOverlay(); return; }
    var btn = document.querySelector('[data-power="wake"]');
    if (btn) { btn.disabled = true; btn.classList.add('busy'); }
    function done() { if (btn) { btn.disabled = false; btn.classList.remove('busy'); } }
    postJson('/api/input', { t: 'wake_display' }, 2600).then(function () {
      done();
      toast('Screen on sent', 1400);
      if (!state.pcSleeping) { stopFrames(); startFrames(); refreshState(); }
    }).catch(function (err) {
      done();
      if (err && err.status === 401) { handleAuthLost(); return; }
      if (state.connected && !state.pcSleeping) { enterPcSleeping('lost'); wakePcFromOverlay(); }
    });
    if (!state.pcSleeping) { stopFrames(); startFrames(); refreshState(); }
  }
  function updateWakeFab() {
    var f = $('btWakeFab');
    if (!f) return;
    var show = !!(state.connected && !state.locked && !state.fullViewer);
    f.classList.toggle('hidden', !show);
  }
  function triggerBluetoothWake() {
    if (!state.connected) { toast('Connect to your PC first'); return; }
    haptic(30);
    if (state.pcSleeping) { wakePcFromOverlay(); return; }
    var btSent = sleepBtSend();
    var entry = savedEntryFor(state.host, state.port || 47800);
    var macs = (entry && entry.macs) || [];
    sleepWolSend(macs);
    toast(btSent ? 'Bluetooth wake sent - Spacebar twice' : 'Wake sent. Pair the Bluetooth keyboard in Power for Spacebar x2.', 1900);
    var f = $('btWakeFab');
    if (f) { f.classList.add('sent'); setTimeout(function () { f.classList.remove('sent'); }, 380); }
    postJson('/api/input', { t: 'wake_display' }, 2200).then(function () {
      if (!state.pcSleeping) { state.viewerAsleep = false; startFrames(); refreshState(); }
    }).catch(function (err) {
      if (err && err.status === 401) { handleAuthLost(); return; }
      if (state.connected && !state.pcSleeping) { enterPcSleeping('lost'); wakePcFromOverlay(); }
    });
  }
  function onBtFabClick() {
    var now = Date.now();
    if (now - btFabLastTap < 450) {
      btFabLastTap = 0;
      triggerBluetoothWake();
      return;
    }
    btFabLastTap = now;
    haptic(8);
    toast('Double-tap for Bluetooth wake (Spacebar twice)', 1600);
  }
  function wakeViewer() {
    wakeDisplay();
  }

  function updateReconnect() {
    var bad = state.connected && !state.pcSleeping && (state.frameFails >= 2 || state.stateFails >= 2);
    $('reconnectBanner').classList.toggle('hidden', !bad);
  }
  function hideReconnect() {
    $('reconnectBanner').classList.add('hidden');
  }
  function updateConnLine() {
    if (!state.connected) return;
    var fresh = state.lastFrameAt && (Date.now() - state.lastFrameAt < 7000);
    var ok = fresh && state.frameFails < 2 && state.stateFails < 2;
    var dot = $('connDot');
    dot.className = 'conn-dot' + (ok ? '' : ' bad');
    $('connText').textContent = ok
      ? ('Connected' + (state.latency ? ' · ' + state.latency + ' ms' : ''))
      : 'Reconnecting…';
  }
  setInterval(function () { if (state.connected) updateConnLine(); }, 1500);

  // ------------------------------------------------------------------ input queue
  function sendInput(payload, coalesceKey) {
    if (!state.connected) return;
    // Relative mouse moves and wheel notches must ACCUMULATE when queued events are merged,
    // otherwise fast finger movement loses most of its distance.
    if (coalesceKey === 'rel' || coalesceKey === 'wheel') {
      for (var k = inputQueue.length - 1; k >= 0; k--) {
        if (inputQueue[k].key === coalesceKey) {
          if (coalesceKey === 'rel') {
            inputQueue[k].payload.dx += (Number(payload.dx) || 0);
            inputQueue[k].payload.dy += (Number(payload.dy) || 0);
          } else {
            inputQueue[k].payload.delta += (Number(payload.delta) || 0);
          }
          pumpInput();
          return;
        }
      }
    } else if (coalesceKey) {
      for (var i = inputQueue.length - 1; i >= 0; i--) {
        if (inputQueue[i].key === coalesceKey) inputQueue.splice(i, 1);
      }
    }
    inputQueue.push({ payload: payload, key: coalesceKey || null });
    if (inputQueue.length > 80) inputQueue.splice(0, inputQueue.length - 80);
    pumpInput();
  }
  function pumpInput() {
    if (inputBusy) return;
    var item = inputQueue.shift();
    if (!item) return;
    inputBusy = true;
    postJson('/api/input', item.payload, 3000).catch(function (err) {
      if (err && err.status === 401) handleAuthLost();
    }).finally(function () {
      inputBusy = false;
      if (inputQueue.length) pumpInput();
    });
  }

  // ------------------------------------------------------------------ screen gestures
  var overlay = $('overlay');
  var wrap = $('viewerWrap');
  var active = new Map();
  var longTimer = null;
  var pendingTap = null;
  var tapTimer = null;
  var scrollState = null;

  function localPoint(e) {
    var r = overlay.getBoundingClientRect();
    return {
      x: clamp01((e.clientX - r.left) / r.width),
      y: clamp01((e.clientY - r.top) / r.height),
      cx: e.clientX - r.left,
      cy: e.clientY - r.top
    };
  }
  function applyZoom() {
    var tr = 'translate(' + zoom.tx + 'px,' + zoom.ty + 'px) scale(' + zoom.scale + ')';
    var img = $('screenImg'), ov = $('overlay');
    if (img) img.style.transform = tr;
    if (ov) ov.style.transform = tr;
    var badge = $('zoomBadge');
    if (badge) {
      var show = state.fullViewer && zoom.scale > 1.02;
      badge.classList.toggle('hidden', !show);
      badge.textContent = zoom.scale.toFixed(1) + '×';
    }
  }
  function clampZoomPan() {
    if (zoom.scale <= 1.01) { zoom.scale = 1; zoom.tx = 0; zoom.ty = 0; return; }
    var W = wrap.clientWidth || 1, H = wrap.clientHeight || 1;
    zoom.tx = Math.min(0, Math.max(W * (1 - zoom.scale), zoom.tx));
    zoom.ty = Math.min(0, Math.max(H * (1 - zoom.scale), zoom.ty));
  }
  function resetZoom() {
    zoom = { scale: 1, tx: 0, ty: 0 };
    applyZoom();
  }
  function showDot(pt, cls) {
    var d = $('touchDot');
    d.style.left = (pt.cx + zoom.tx) + 'px';
    d.style.top = (pt.cy + zoom.ty) + 'px';
    d.className = 'touch-dot show' + (cls ? ' ' + cls : '');
  }
  function moveDot(pt) {
    var d = $('touchDot');
    d.style.left = (pt.cx + zoom.tx) + 'px';
    d.style.top = (pt.cy + zoom.ty) + 'px';
  }
  function hideDot() { $('touchDot').className = 'touch-dot'; }
  function clearLong() { if (longTimer) { clearTimeout(longTimer); longTimer = null; } }
  function clearPendingTap() {
    if (tapTimer) { clearTimeout(tapTimer); tapTimer = null; }
    pendingTap = null;
  }
  function clearPendingInput() {
    // placeholder for symmetry; pending tap timer is cleared separately
  }
  function flushPendingTap() {
    if (!pendingTap) return;
    var p = pendingTap; pendingTap = null;
    if (tapTimer) { clearTimeout(tapTimer); tapTimer = null; }
    sendInput({ t: 'click', x: p.x, y: p.y, button: 'left' });
  }
  function queueTap(pt) {
    var now = performance.now();
    if (pendingTap && (now - pendingTap.t) < 340 && Math.abs(pt.x - pendingTap.x) < 0.045 && Math.abs(pt.y - pendingTap.y) < 0.045) {
      clearPendingTap();
      sendInput({ t: 'click', x: pt.x, y: pt.y, button: 'left', double: true });
      haptic(12);
      return;
    }
    flushPendingTap();
    pendingTap = { x: pt.x, y: pt.y, t: now };
    tapTimer = setTimeout(function () {
      tapTimer = null;
      if (!pendingTap) return;
      var p = pendingTap; pendingTap = null;
      sendInput({ t: 'click', x: p.x, y: p.y, button: 'left' });
      haptic(6);
    }, 195);
  }

  overlay.addEventListener('pointerdown', function (e) {
    e.preventDefault();
    if (!state.connected) return;
    if (state.viewerAsleep) { wakeViewer(); return; }
    try { overlay.setPointerCapture(e.pointerId); } catch (err) { }
    var lp = localPoint(e);
    var p = {
      id: e.pointerId, x: lp.x, y: lp.y, cx: lp.cx, cy: lp.cy, vx: e.clientX, vy: e.clientY,
      startX: lp.x, startY: lp.y, startCx: lp.cx, startCy: lp.cy,
      startT: performance.now(), moved: false, dragging: false, longFired: false
    };
    active.set(e.pointerId, p);

    if (active.size === 1) {
      showDot(lp, '');
      haptic(4);
      clearLong();
      var pid = e.pointerId;
      longTimer = setTimeout(function () {
        longTimer = null;
        if (active.size !== 1) return;
        var cur = active.get(pid);
        if (!cur || cur.moved || cur.dragging) return;
        cur.longFired = true; cur.moved = true;
        sendInput({ t: 'click', x: cur.startX, y: cur.startY, button: 'right' });
        haptic(18);
        showDot({ cx: cur.startCx, cy: cur.startCy }, 'right');
      }, 520);
    } else if (active.size === 2) {
      clearLong();
      active.forEach(function (q) {
        if (q.dragging) {
          q.dragging = false; q.longFired = true; q.moved = true;
          sendInput({ t: 'up', button: 'left' });
        }
      });
      var xs = [], ys = [];
      active.forEach(function (q) { xs.push(q.vx); ys.push(q.vy); });
      var mx = (xs[0] + xs[1]) / 2, my = (ys[0] + ys[1]) / 2;
      scrollState = {
        prevX: mx, prevY: my, acc: 0,
        startDist: Math.max(1, Math.sqrt(Math.pow(xs[1] - xs[0], 2) + Math.pow(ys[1] - ys[0], 2))),
        startMidX: mx, startMidY: my, startScale: zoom.scale, startTx: zoom.tx, startTy: zoom.ty, pinching: false
      };
      showDot(lp, 'scroll');
    }
  }, { passive: false });

  overlay.addEventListener('pointermove', function (e) {
    e.preventDefault();
    var p = active.get(e.pointerId);
    if (!p) return;
    var lp = localPoint(e);
    p.x = lp.x; p.y = lp.y; p.cx = lp.cx; p.cy = lp.cy; p.vx = e.clientX; p.vy = e.clientY;

    if (active.size >= 2 && scrollState) {
      var xs = [], ys = [];
      active.forEach(function (q) { xs.push(q.vx); ys.push(q.vy); });
      var midX = (xs[0] + xs[1]) / 2, avg = (ys[0] + ys[1]) / 2;
      var spread = Math.sqrt(Math.pow(xs[1] - xs[0], 2) + Math.pow(ys[1] - ys[0], 2));
      var wr = wrap.getBoundingClientRect();
      if (state.fullViewer) {
        if (!scrollState.pinching && Math.abs(spread - scrollState.startDist) > 14) scrollState.pinching = true;
        if (scrollState.pinching) {
          var newScale = Math.min(3, Math.max(1, scrollState.startScale * spread / Math.max(1, scrollState.startDist)));
          var contentX = (scrollState.startMidX - wr.left - scrollState.startTx) / scrollState.startScale;
          var contentY = (scrollState.startMidY - wr.top - scrollState.startTy) / scrollState.startScale;
          zoom.scale = newScale;
          zoom.tx = (midX - wr.left) - contentX * newScale;
          zoom.ty = (avg - wr.top) - contentY * newScale;
          clampZoomPan();
          applyZoom();
          showDot({ cx: midX - wr.left - zoom.tx, cy: avg - wr.top - zoom.ty }, 'scroll');
          return;
        }
        if (zoom.scale > 1.01) {
          var dxp = midX - scrollState.prevX, dyp = avg - scrollState.prevY;
          scrollState.prevX = midX; scrollState.prevY = avg;
          zoom.tx += dxp; zoom.ty += dyp;
          clampZoomPan();
          applyZoom();
          showDot({ cx: midX - wr.left - zoom.tx, cy: avg - wr.top - zoom.ty }, 'scroll');
          return;
        }
      }
      var dy = avg - scrollState.prevY;
      scrollState.prevX = midX; scrollState.prevY = avg;
      scrollState.acc += dy;
      while (Math.abs(scrollState.acc) >= 26) {
        var dir = scrollState.acc > 0 ? 1 : -1;
        scrollState.acc -= dir * 26;
        sendInput({ t: 'wheel', delta: dir }, 'wheel');
      }
      showDot({ cx: midX - wr.left - zoom.tx, cy: avg - wr.top - zoom.ty }, 'scroll');
      return;
    }

    if (active.size === 1) {
      var dx = lp.cx - p.startCx, dy2 = lp.cy - p.startCy;
      var dist = Math.sqrt(dx * dx + dy2 * dy2);
      if (!p.moved && dist > 7) {
        p.moved = true;
        clearLong();
        if (!p.longFired) {
          p.dragging = true;
          sendInput({ t: 'down', x: p.startX, y: p.startY, button: 'left' });
        }
      }
      if (p.dragging) {
        sendInput({ t: 'move', x: p.x, y: p.y }, 'move');
        moveDot(lp);
      }
    }
  }, { passive: false });

  function endPointer(e) {
    var p = active.get(e.pointerId);
    if (!p) return;
    active.delete(e.pointerId);
    if (active.size < 2) scrollState = null;

    if (active.size === 0) {
      clearLong();
      if (p.dragging) {
        p.dragging = false;
        sendInput({ t: 'up', button: 'left' });
        haptic(6);
      } else if (!p.longFired) {
        var dur = performance.now() - p.startT;
        if (dur < 700) queueTap(p);
      }
      hideDot();
    } else {
      active.forEach(function (q) { q.longFired = true; q.moved = true; });
      hideDot();
    }
  }
  overlay.addEventListener('pointerup', function (e) { e.preventDefault(); endPointer(e); }, { passive: false });
  overlay.addEventListener('pointercancel', function (e) {
    var p = active.get(e.pointerId);
    if (p && p.dragging) sendInput({ t: 'up', button: 'left' });
    active.delete(e.pointerId);
    if (active.size < 2) scrollState = null;
    if (active.size === 0) { clearLong(); hideDot(); }
  });
  overlay.addEventListener('contextmenu', function (e) { e.preventDefault(); });
  $('viewerAsleep').addEventListener('pointerdown', function (e) { e.preventDefault(); wakeViewer(); }, { passive: false });
  $('viewerLoading').addEventListener('pointerdown', function (e) { e.preventDefault(); }, { passive: false });

  // ------------------------------------------------------------------ trackpad tab
  function updatePadSpeedUI() {
    document.querySelectorAll('#padSpeedSeg button').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-speed') === state.padSpeed);
    });
  }

  function updatePadDragButton() {
    var b = $('padDragLock');
    if (!b) return;
    b.classList.toggle('dragging', padDragLocked);
    b.textContent = padDragLocked ? 'Drop (drag lock)' : 'Drag lock';
    b.setAttribute('aria-pressed', padDragLocked ? 'true' : 'false');
  }
  function setPadDragLock(on, silent) {
    on = !!on;
    if (on === padDragLocked) return;
    padDragLocked = on;
    updatePadDragButton();
    if (state.connected) {
      sendInput({ t: on ? 'down' : 'up', button: 'left' });
      haptic(on ? 14 : 9);
    }
    if (!silent) toast(on ? 'Drag lock ON — move the pointer, then tap Drop' : 'Mouse button released', 1600);
  }
  function releasePadDragLock(silent) {
    if (!padDragLocked) return;
    padDragLocked = false;
    updatePadDragButton();
    if (state.connected && state.pin) {
      try {
        postJson('/api/input', { t: 'up', button: 'left' }, 1500).catch(function () { });
        haptic(8);
      } catch (e) { }
    }
    if (!silent) toast('Mouse button released', 1400);
  }

  function initTrackpad() {
    var padEl = $('padSurface');
    var padPointers = new Map();
    var padScroll = null;
    var padMoved = false;
    var padMulti = false;
    var padStartT = 0;

    function padLocal(e) {
      var r = padEl.getBoundingClientRect();
      return { x: e.clientX - r.left, y: e.clientY - r.top };
    }
    function dotShow(pt, cls) {
      var d = $('padDot');
      d.style.left = pt.x + 'px';
      d.style.top = pt.y + 'px';
      d.className = 'pad-dot show' + (cls ? ' ' + cls : '');
    }
    function dotHide() { $('padDot').className = 'pad-dot'; }

    padEl.addEventListener('pointerdown', function (e) {
      e.preventDefault();
      if (!state.connected) return;
      try { padEl.setPointerCapture(e.pointerId); } catch (err) { }
      var pt = padLocal(e);
      padPointers.set(e.pointerId, {
        x: pt.x, y: pt.y, lastX: e.clientX, lastY: e.clientY,
        startX: e.clientX, startY: e.clientY, skip: false
      });
      haptic(4);
      if (padPointers.size === 1) {
        padMoved = false; padMulti = false; padScroll = null; padStartT = performance.now();
      } else if (padPointers.size === 2) {
        if (!padMoved && !padMulti) padStartT = performance.now();
        padMulti = true;
        var ys = [];
        padPointers.forEach(function (q) { ys.push(q.lastY); });
        padScroll = { prevY: (ys[0] + ys[1]) / 2, acc: 0, total: 0 };
      } else {
        padMoved = true;
      }
      dotShow(pt, '');
    }, { passive: false });

    padEl.addEventListener('pointermove', function (e) {
      e.preventDefault();
      var p = padPointers.get(e.pointerId);
      if (!p) return;
      var pt = padLocal(e);
      if (padPointers.size >= 2 && padScroll) {
        p.lastX = e.clientX; p.lastY = e.clientY; p.x = pt.x; p.y = pt.y;
        var xs = [], ys = [];
        padPointers.forEach(function (q) { xs.push(q.lastX); ys.push(q.lastY); });
        var avg = (ys[0] + ys[1]) / 2;
        var dy = avg - padScroll.prevY;
        padScroll.prevY = avg;
        padScroll.acc += dy;
        padScroll.total += Math.abs(dy);
        if (padScroll.total > 5) padMoved = true;
        while (Math.abs(padScroll.acc) >= 24) {
          var dir = padScroll.acc > 0 ? 1 : -1;
          padScroll.acc -= dir * 24;
          sendInput({ t: 'wheel', delta: dir }, 'wheel');
        }
        var r = padEl.getBoundingClientRect();
        dotShow({ x: ((xs[0] + xs[1]) / 2) - r.left, y: avg - r.top }, 'scroll');
        return;
      }
      var dx = e.clientX - p.lastX, dy2 = e.clientY - p.lastY;
      p.lastX = e.clientX; p.lastY = e.clientY; p.x = pt.x; p.y = pt.y;
      if (p.skip) return;
      if (padPointers.size === 1) {
        var tx = e.clientX - p.startX, ty = e.clientY - p.startY;
        if (!padMoved && Math.sqrt(tx * tx + ty * ty) > 5) padMoved = true;
        if (padMoved && (dx || dy2)) {
          var sp = PAD_SPEEDS[state.padSpeed] || PAD_SPEEDS.normal;
          sendInput({ t: 'move_rel', dx: dx * sp, dy: dy2 * sp }, 'rel');
        }
        dotShow(pt, '');
      }
    }, { passive: false });

    function padEnd(e, cancelled) {
      var p = padPointers.get(e.pointerId);
      if (!p) return;
      padPointers.delete(e.pointerId);
      if (padPointers.size === 0) {
        var dur = performance.now() - padStartT;
        var pt = padLocal(e);
        if (!cancelled && !padMoved) {
          if (padMulti) {
            if (dur < 600) {
              sendInput({ t: 'click', button: 'right' });
              haptic(14);
              dotShow(pt, 'right');
              setTimeout(dotHide, 200);
            } else {
              dotHide();
            }
          } else {
            sendInput({ t: 'click', button: 'left' });
            haptic(6);
            dotShow(pt, '');
            setTimeout(dotHide, 140);
          }
        } else {
          dotHide();
        }
        padScroll = null;
        padMulti = false;
      } else {
        if (padMulti) padPointers.forEach(function (q) { q.skip = true; });
        padScroll = null;
      }
    }
    padEl.addEventListener('pointerup', function (e) { e.preventDefault(); padEnd(e, false); }, { passive: false });
    padEl.addEventListener('pointercancel', function (e) { padEnd(e, true); });
    padEl.addEventListener('contextmenu', function (e) { e.preventDefault(); });

    document.querySelectorAll('#padSpeedSeg button').forEach(function (b) {
      b.addEventListener('click', function () {
        state.padSpeed = b.getAttribute('data-speed') || 'normal';
        try { localStorage.setItem('bedcontrol_pad_speed', state.padSpeed); } catch (err) { }
        updatePadSpeedUI();
        haptic(6);
      });
    });
    $('padLeft').addEventListener('click', function () { sendInput({ t: 'click', button: 'left' }); haptic(7); });
    $('padRight').addEventListener('click', function () { sendInput({ t: 'click', button: 'right' }); haptic(7); });
    $('padDouble').addEventListener('click', function () { sendInput({ t: 'click', button: 'left', double: true }); haptic(9); });
    $('padDragLock').addEventListener('click', function () { setPadDragLock(!padDragLocked, false); });
    updatePadDragButton();
  }


  // ------------------------------------------------------------------ files inbox
  function formatBytes(n) {
    n = Number(n) || 0;
    if (n < 1024) return Math.round(n) + ' B';
    if (n < 1048576) return (n / 1024).toFixed(n < 10240 ? 1 : 0) + ' KB';
    if (n < 1073741824) return (n / 1048576).toFixed(n < 10485760 ? 1 : 0) + ' MB';
    return (n / 1073741824).toFixed(2) + ' GB';
  }
  function formatFileTime(ms) {
    var d = new Date(Number(ms) || 0);
    if (isNaN(d.getTime())) return '';
    var h = d.getHours(), m = d.getMinutes();
    return d.getDate() + '/' + (d.getMonth() + 1) + ' ' + (h < 10 ? '0' : '') + h + ':' + (m < 10 ? '0' : '') + m;
  }
  function fileIconId(name) { return /\.apk$/i.test(String(name || '')) ? 'i-package' : 'i-file'; }

  function applyShares(list) {
    list = Array.isArray(list) ? list : [];
    var key = list.map(function (s) { return s.id; }).join(',');
    if (key === state.shareKey) return;
    var prev = {};
    state.shares.forEach(function (s) { prev[s.id] = true; });
    var fresh = list.filter(function (s) { return !prev[s.id]; });
    state.shares = list;
    state.shareKey = key;
    var liveIds = {};
    list.forEach(function (s) { liveIds[s.id] = true; });
    Object.keys(state.downloads).forEach(function (id) { if (!liveIds[id]) delete state.downloads[id]; });
    renderShares();
    updateFilesBadge();
    if (fresh.length && state.connected) {
      toast(fresh.length === 1 ? ('"' + fresh[0].name + '" ready — open Files') : (fresh.length + ' files ready — open Files'), 2400);
    }
  }

  function updateFilesBadge() {
    var b = $('filesBadge');
    if (!b) return;
    var n = state.shares.length;
    b.textContent = n > 9 ? '9+' : String(n);
    b.classList.toggle('hidden', n === 0);
  }

  function renderShares() {
    var host = $('shareList');
    if (!host) return;
    var actions = $('shareActions');
    if (!state.shares.length) {
      host.innerHTML = '<div class="empty-card"><svg class="icon"><use href="#i-download"/></svg><div><b>Nothing waiting from the PC</b>Press Ctrl+C on files in Windows Explorer, or use Send files to phone in Kimyos PC. They will show up here.</div></div>';
      if (actions) actions.classList.add('hidden');
      return;
    }
    var html = '';
    state.shares.forEach(function (s) {
      var dl = state.downloads[s.id];
      var busy = dl && dl.status === 'downloading';
      var err = dl && dl.status === 'error';
      var btnClass = err ? 'file-copy-btn ghost' : 'file-copy-btn';
      var label = busy ? 'Copying' : (err ? 'Retry' : 'Copy');
      var pct = busy && dl.total > 0 ? Math.min(100, Math.round(dl.loaded * 100 / dl.total)) : 0;
      var dlLine = '';
      if (busy) {
        dlLine = '<div class="dl-line"><div class="dl-track"><i class="dl-fill" style="width:' + pct + '%"></i></div><span class="dl-text">' + (dl.total > 0 ? pct + '%' : formatBytes(dl.loaded)) + '</span></div>';
      } else if (err) {
        dlLine = '<div class="dl-line"><span class="dl-text" style="color:#ff9b9e">' + escapeHtml(dl.error || 'Copy failed') + '</span></div>';
      }
      html += '<div class="file-card share' + (err ? ' error' : '') + '" data-share-id="' + escapeHtml(s.id) + '">' +
        '<span class="file-ico' + (s.is_apk ? ' apk' : '') + '"><svg class="icon"><use href="#' + fileIconId(s.name) + '"/></svg></span>' +
        '<div class="file-info"><div class="file-name">' + escapeHtml(s.name) + '</div>' +
        '<div class="file-meta">' + formatBytes(s.size) + (s.is_apk ? '<span class="apk-tag">APK</span>' : '') + '</div>' + dlLine + '</div>' +
        '<div class="file-side"><button type="button" class="' + btnClass + '" data-copy-id="' + escapeHtml(s.id) + '"' + (busy ? ' disabled' : '') + '>' +
        '<svg class="icon"><use href="#i-download"/></svg><span>' + label + '</span></button>' +
        '<button type="button" class="file-icon-btn" data-dismiss-id="' + escapeHtml(s.id) + '" aria-label="Remove from list"><svg class="icon"><use href="#i-x"/></svg></button></div></div>';
    });
    host.innerHTML = html;
    host.querySelectorAll('[data-copy-id]').forEach(function (b) {
      b.addEventListener('click', function () { copyShare(b.getAttribute('data-copy-id')); });
    });
    host.querySelectorAll('[data-dismiss-id]').forEach(function (b) {
      b.addEventListener('click', function () { dismissShare(b.getAttribute('data-dismiss-id')); });
    });
    if (actions) actions.classList.toggle('hidden', state.shares.length < 2);
  }

  function dismissShare(id) {
    if (!state.connected) return;
    state.shares = state.shares.filter(function (x) { return x.id !== id; });
    delete state.downloads[id];
    state.shareKey = state.shares.map(function (x) { return x.id; }).join(',');
    renderShares();
    updateFilesBadge();
    haptic(6);
    postJson('/api/shares/done', { id: id }, 3000).catch(function () { });
  }

  function copyShare(id) {
    if (!state.connected) return;
    var s = null;
    state.shares.forEach(function (x) { if (x.id === id) s = x; });
    if (!s) return;
    if (state.downloads[id] && state.downloads[id].status === 'downloading') return;
    if (!bridge || typeof bridge.downloadFile !== 'function') {
      toast('Copy works inside the Kimyos Android app');
      return;
    }
    state.downloads[id] = { status: 'downloading', name: s.name, loaded: 0, total: Number(s.size) || 0 };
    renderShares();
    haptic(8);
    try {
      bridge.downloadFile(baseUrl() + '/api/share/' + encodeURIComponent(id), state.pin, id, s.name);
    } catch (e) {
      state.downloads[id] = { status: 'error', name: s.name, error: 'Could not start copy' };
      renderShares();
    }
  }

  function copyAllShares() {
    if (!state.connected || !state.shares.length) return;
    var ids = state.shares.map(function (s) { return s.id; });
    ids.forEach(function (id) {
      var dl = state.downloads[id];
      if (!dl || dl.status !== 'downloading') copyShare(id);
    });
    haptic(10);
  }

  window.__onDownloadProgress = function (id, loaded, total) {
    var dl = state.downloads[id];
    if (!dl || dl.status !== 'downloading') return;
    dl.loaded = Number(loaded) || 0;
    if (total && Number(total) > 0) dl.total = Number(total);
    var card = document.querySelector('[data-share-id="' + id + '"]');
    if (!card) return;
    var fill = card.querySelector('.dl-fill');
    var txt = card.querySelector('.dl-text');
    var pct = dl.total > 0 ? Math.min(100, Math.round(dl.loaded * 100 / dl.total)) : 0;
    if (fill && dl.total > 0) fill.style.width = pct + '%';
    if (txt) txt.textContent = dl.total > 0 ? pct + '%' : formatBytes(dl.loaded);
  };

  window.__onDownloadDone = function (id, name, ok, message) {
    if (String(id).indexOf('screenshot-') === 0) {
      delete shotNames[id];
      screenshotBusy = false;
      if (ok) {
        haptic(12);
        toast('Screenshot saved to Files', 2300);
        refreshInbox();
      } else {
        haptic(18);
        toast('Screenshot failed: ' + (message || 'error'), 2600);
      }
      return;
    }
    if (ok) {
      delete state.downloads[id];
      state.shares = state.shares.filter(function (x) { return x.id !== id; });
      state.shareKey = state.shares.map(function (x) { return x.id; }).join(',');
      renderShares();
      updateFilesBadge();
      haptic(12);
      toast('Saved to Files · ' + name, 2300);
      postJson('/api/shares/done', { id: id }, 3000).catch(function () { });
      refreshInbox();
    } else {
      var old = state.downloads[id] || {};
      state.downloads[id] = { status: 'error', name: name || old.name || 'file', loaded: 0, total: old.total || 0, error: message || 'Copy failed' };
      renderShares();
      haptic(18);
      toast(message || 'Copy failed', 2800);
    }
  };

  function refreshInbox() {
    if (!bridge || typeof bridge.listInbox !== 'function') {
      state.inboxSupported = false;
      state.inbox = [];
      renderInbox();
      return;
    }
    state.inboxSupported = true;
    try {
      var parsed = JSON.parse(String(bridge.listInbox() || '{}'));
      state.inbox = Array.isArray(parsed.files) ? parsed.files : [];
      state.inboxTotal = Number(parsed.totalBytes) || 0;
    } catch (e) {
      state.inbox = [];
      state.inboxTotal = 0;
    }
    renderInbox();
  }

  function renderInbox() {
    var host = $('inboxList');
    if (!host) return;
    var foot = $('inboxFoot');
    var meta = $('inboxMeta');
    if (!state.inboxSupported) {
      host.innerHTML = '<div class="empty-card"><svg class="icon"><use href="#i-folder"/></svg><div><b>Inbox is ready in the Android app</b>Copied files are kept here, with one-tap APK install.</div></div>';
      if (meta) meta.textContent = '';
      if (foot) foot.classList.add('hidden');
      return;
    }
    var files = state.inbox || [];
    if (!files.length) {
      host.innerHTML = '<div class="empty-card"><svg class="icon"><use href="#i-folder"/></svg><div><b>Your phone inbox is empty</b>Files you copy from the PC stay in this list until you delete them — no need to search the phone\'s file manager.</div></div>';
      if (meta) meta.textContent = '0 files';
      if (foot) foot.classList.add('hidden');
      return;
    }
    var html = '';
    var total = 0;
    files.forEach(function (f) {
      total += Number(f.size) || 0;
      var isApk = !!f.isApk;
      var danger = isApk ? ' install' : ' open';
      html += '<div class="file-card" data-inbox-name="' + escapeHtml(f.name) + '">' +
        '<span class="file-ico' + (isApk ? ' apk' : '') + '"><svg class="icon"><use href="#' + fileIconId(f.name) + '"/></svg></span>' +
        '<div class="file-info"><div class="file-name">' + escapeHtml(f.name) + '</div>' +
        '<div class="file-meta">' + formatBytes(f.size) + ' · ' + formatFileTime(f.mtime) + (isApk ? '<span class="apk-tag">APK</span>' : '') + '</div></div>' +
        '<div class="file-side">' +
        '<button type="button" class="file-copy-btn' + (isApk ? '' : ' ghost') + '" data-' + danger.trim() + '-name="' + escapeHtml(f.name) + '" data-mime="' + escapeHtml(f.mime || '') + '">' +
        '<svg class="icon"><use href="#' + (isApk ? 'i-package' : 'i-file') + '"/></svg><span>' + (isApk ? 'Install' : 'Open') + '</span></button>' +
        '<button type="button" class="file-icon-btn danger" data-del-name="' + escapeHtml(f.name) + '" aria-label="Delete ' + escapeHtml(f.name) + '"><svg class="icon"><use href="#i-trash"/></svg></button>' +
        '</div></div>';
    });
    host.innerHTML = html;
    host.querySelectorAll('[data-install-name]').forEach(function (b) {
      b.addEventListener('click', function () { installFromInbox(b.getAttribute('data-install-name')); });
    });
    host.querySelectorAll('[data-open-name]').forEach(function (b) {
      b.addEventListener('click', function () { openFromInbox(b.getAttribute('data-open-name'), b.getAttribute('data-mime')); });
    });
    host.querySelectorAll('[data-del-name]').forEach(function (b) {
      b.addEventListener('click', function () {
        var name = b.getAttribute('data-del-name');
        var ok = false;
        try { ok = bridge.deleteInboxFile(name); } catch (e) { ok = false; }
        haptic(8);
        refreshInbox();
        toast(ok ? ('Deleted ' + name) : 'Could not delete file', 1500);
      });
    });
    if (meta) meta.textContent = files.length + (files.length === 1 ? ' file · ' : ' files · ') + formatBytes(state.inboxTotal || total);
    if (foot) foot.classList.remove('hidden');
  }

  function installFromInbox(name) {
    if (!bridge || typeof bridge.installInboxFile !== 'function') return;
    var res = '';
    try { res = String(bridge.installInboxFile(name) || ''); } catch (e) { res = 'error:Installer unavailable'; }
    if (res === 'need_permission') {
      toast('Allow "Install unknown apps" for Kimyos, then tap Install again', 3800);
      haptic(10);
    } else if (res.indexOf('error') === 0) {
      toast(res.replace(/^error:\s*/i, ''), 2600);
    } else {
      haptic(10);
    }
  }

  function openFromInbox(name, mime) {
    if (!bridge || typeof bridge.openInboxFile !== 'function') return;
    var res = '';
    try { res = String(bridge.openInboxFile(name, mime || '') || ''); } catch (e) { res = 'error:Could not open'; }
    if (res.indexOf('error') === 0) toast(res.replace(/^error:\s*/i, ''), 2400);
    haptic(8);
  }

  // ------------------------------------------------------------------ full-screen screen view
  function layoutFullViewer() {
    if (!state.fullViewer) return;
    var vw = window.innerWidth || document.documentElement.clientWidth;
    var vh = window.innerHeight || document.documentElement.clientHeight;
    var ar = (state.screenW && state.screenH) ? (state.screenW / state.screenH) : 1.6;
    var w = Math.min(vw, vh * ar), h = w / ar;
    var wr = $('viewerWrap');
    if (!wr) return;
    wr.style.width = Math.max(1, Math.floor(w)) + 'px';
    wr.style.height = Math.max(1, Math.floor(h)) + 'px';
    wr.style.aspectRatio = 'auto';
    clampZoomPan();
    applyZoom();
  }

  function enterFullViewer() {
    if (!state.connected || state.fullViewer) return;
    state.fullViewer = true;
    $('controlScreen').classList.add('viewer-full');
    document.body.classList.add('viewer-full');
    updateWakeFab();
    var ex = $('fullViewExit'); if (ex) ex.classList.remove('hidden');
    resetZoom();
    if (bridge && bridge.setOrientation) { try { bridge.setOrientation(true); } catch (e) { } }
    haptic(8);
    layoutFullViewer();
    setTimeout(layoutFullViewer, 140);
    setTimeout(layoutFullViewer, 480);
    toast('Pinch with two fingers to zoom · drag two fingers to pan when zoomed', 2200);
  }

  function exitFullViewer(silent) {
    if (!state.fullViewer) return;
    if (!silent) haptic(6);
    state.fullViewer = false;
    $('controlScreen').classList.remove('viewer-full');
    document.body.classList.remove('viewer-full');
    updateWakeFab();
    var ex = $('fullViewExit'); if (ex) ex.classList.add('hidden');
    resetZoom();
    var wr = $('viewerWrap');
    if (wr) {
      wr.style.width = ''; wr.style.height = '';
      wr.style.aspectRatio = state.screenW + ' / ' + state.screenH;
    }
    if (bridge && bridge.setOrientation) { try { bridge.setOrientation(false); } catch (e) { } }
  }
  window.addEventListener('resize', function () { if (state.fullViewer) layoutFullViewer(); });
  window.addEventListener('orientationchange', function () {
    if (state.fullViewer) { setTimeout(layoutFullViewer, 120); setTimeout(layoutFullViewer, 420); }
  });

  // ------------------------------------------------------------------ tabs
  function switchTab(name) {
    state.activeTab = name;
    var tabs = document.querySelectorAll('.tabbar .tab');
    tabs.forEach(function (b) { b.classList.toggle('active', b.getAttribute('data-tab') === name); });
    var panes = document.querySelectorAll('.tabpane');
    panes.forEach(function (p) { p.classList.toggle('active', p.id === 'tab-' + name); });
    $('panel').scrollTop = 0;
    if (name !== 'keys') { try { $('typeInput').blur(); } catch (e) { } }
    if (name === 'power') { refreshState(); refreshBtWakeCard(); }
    if (name === 'files') { refreshInbox(); refreshState(); renderShares(); }
  }
  document.querySelectorAll('.tabbar .tab').forEach(function (btn) {
    btn.addEventListener('click', function () {
      switchTab(btn.getAttribute('data-tab'));
      haptic(6);
    });
  });

  // ------------------------------------------------------------------ quality
  function updateQualityUI() {
    document.querySelectorAll('#qualitySeg button').forEach(function (b) {
      b.classList.toggle('active', b.getAttribute('data-quality') === state.quality);
    });
  }
  document.querySelectorAll('#qualitySeg button').forEach(function (b) {
    b.addEventListener('click', function () {
      state.quality = b.getAttribute('data-quality');
      saveQuality();
      updateQualityUI();
      haptic(6);
      if (state.connected && !state.viewerAsleep) { stopFrames(); startFrames(); }
    });
  });

  // ------------------------------------------------------------------ static UI generation
  function buildStaticUi() {
    // combos
    var comboRow = $('comboRow');
    COMBOS.forEach(function (c) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'combo-chip'; b.textContent = c.l;
      b.addEventListener('click', function () {
        sendInput({ t: 'key', key: c.key, mods: c.mods });
        haptic(8);
      });
      comboRow.appendChild(b);
    });

    // keys grid
    var grid = $('keysGrid');
    KEYS.forEach(function (k) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'key-btn' + (k.wide ? ' wide' : '');
      b.textContent = k.l;
      b.addEventListener('click', function () {
        var mods = stickyMods.slice();
        sendInput({ t: 'key', key: k.k, mods: mods });
        if (mods.length) { stickyMods = []; renderSticky(); }
        haptic(7);
      });
      grid.appendChild(b);
    });

    // function keys F1-F12
    var fnGrid = $('fnGrid');
    for (var fi = 1; fi <= 12; fi++) {
      (function (n) {
        var fb = document.createElement('button');
        fb.type = 'button'; fb.className = 'key-btn'; fb.textContent = 'F' + n;
        fb.addEventListener('click', function () {
          var mods = stickyMods.slice();
          sendInput({ t: 'key', key: 'f' + n, mods: mods });
          if (mods.length) { stickyMods = []; renderSticky(); }
          haptic(7);
        });
        fnGrid.appendChild(fb);
      })(fi);
    }

    // sticky mods
    document.querySelectorAll('#modChips .mod-chip').forEach(function (chip) {
      chip.addEventListener('click', function () {
        var m = chip.getAttribute('data-mod');
        var i = stickyMods.indexOf(m);
        if (i >= 0) stickyMods.splice(i, 1); else stickyMods.push(m);
        renderSticky();
        haptic(6);
      });
    });

    // apps grid
    var appGrid = $('appGrid');
    APPS.forEach(function (a) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'app-btn';
      b.innerHTML = '<span class="app-ico ' + a.cls + '"><svg class="icon"><use href="#' + a.icon + '"/></svg></span><span>' + escapeHtml(a.label) + '</span>';
      b.addEventListener('click', function () {
        sendInput({ t: 'open', target: a.id });
        haptic(8);
        toast('Opening ' + a.label + ' on PC…', 1400);
      });
      appGrid.appendChild(b);
    });

    // quick action buttons with data-key + data-mods
    document.querySelectorAll('[data-key][data-mods]').forEach(function (b) {
      b.addEventListener('click', function () {
        var mods = (b.getAttribute('data-mods') || '').split(',').filter(Boolean);
        sendInput({ t: 'key', key: b.getAttribute('data-key'), mods: mods });
        haptic(8);
      });
    });
  }

  function renderSticky() {
    document.querySelectorAll('#modChips .mod-chip').forEach(function (chip) {
      chip.classList.toggle('active', stickyMods.indexOf(chip.getAttribute('data-mod')) >= 0);
    });
  }

  // ------------------------------------------------------------------ buttons / controls
  function initControls() {
    // mouse buttons
    document.querySelectorAll('[data-mouse]').forEach(function (b) {
      b.addEventListener('click', function () {
        sendInput({ t: 'click', button: b.getAttribute('data-mouse') });
        haptic(7);
      });
    });
    document.querySelectorAll('[data-wheel]').forEach(function (b) {
      b.addEventListener('click', function () {
        sendInput({ t: 'wheel', delta: parseInt(b.getAttribute('data-wheel'), 10) || 0 });
        haptic(5);
      });
    });

    // typing
    $('typeSend').addEventListener('click', function () { sendTyped(false); });
    $('typeEnter').addEventListener('click', function () { sendTyped(true); });
    $('typeInput').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); sendTyped(true); }
    });

    // media
    document.querySelectorAll('[data-media]').forEach(function (b) {
      b.addEventListener('click', function () {
        sendInput({ t: 'media', key: b.getAttribute('data-media') });
        haptic(8);
      });
    });
    document.querySelectorAll('[data-brightness]').forEach(function (b) {
      b.addEventListener('click', function () {
        sendInput({ t: 'brightness', delta: parseInt(b.getAttribute('data-brightness'), 10) || 0 });
        haptic(6);
        setTimeout(refreshState, 900);
      });
    });

    // URL open
    $('urlOpen').addEventListener('click', openCustomUrl);
    $('urlInput').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); openCustomUrl(); }
    });

    // keep awake
    $('keepAwakeToggle').addEventListener('change', function () {
      var enabled = $('keepAwakeToggle').checked;
      state.keepAwake = enabled;
      sendInput({ t: 'keepawake', enabled: enabled });
      haptic(8);
      toast(enabled ? 'PC will stay awake while Kimyos runs' : 'PC can sleep normally', 1800);
      setTimeout(refreshState, 800);
    });

    // clipboard
    $('clipSend').addEventListener('click', function () {
      var text = $('clipInput').value;
      if (!text) { toast('Type or fetch some text first'); return; }
      postJson('/api/clipboard', { text: text }).then(function () {
        addClipHistory(text);
        toast('Copied to the PC clipboard'); haptic(8);
      }).catch(function (err) {
        if (err && err.status === 401) handleAuthLost(); else toast('Could not reach the PC');
      });
    });
    $('clipGet').addEventListener('click', function () {
      api('/api/clipboard', {}, 3500).then(function (r) {
        var text = (r && r.text) || '';
        $('clipInput').value = text;
        if (text) addClipHistory(text);
        toast(text ? 'Fetched the PC clipboard' : 'PC clipboard is empty');
        haptic(6);
      }).catch(function (err) {
        if (err && err.status === 401) handleAuthLost(); else toast('Could not fetch the PC clipboard');
      });
    });
    $('clipHistoryClear').addEventListener('click', function () {
      clipHistory = [];
      saveClipHistory();
      renderClipHistory();
      haptic(6);
      toast('Clipboard history cleared', 1400);
    });

    // power buttons
    document.querySelectorAll('[data-power]').forEach(function (b) {
      b.addEventListener('click', function () { handlePower(b.getAttribute('data-power')); });
    });
    $('forgetBtn').addEventListener('click', function () {
      showConfirm('Forget this PC?', 'Kimyos will remove this PC and its pairing code from the saved list on this phone. The PC app keeps running.',
        'Forget', true, function () {
          removeSaved(state.host, state.port);
          $('hostInput').value = ''; $('pinInput').value = ''; $('portInput').value = '47800';
          showConnectError('');
          disconnectLocal('PC removed from saved list');
        });
    });

    // top back
    $('backBtn').addEventListener('click', function () {
      haptic(6);
      disconnectLocal('Disconnected — Kimyos PC keeps running');
    });
    $('disconnectBtn').addEventListener('click', function () {
      haptic(6);
      disconnectLocal('Disconnected — Kimyos PC keeps running');
    });

    // QR scanner + connect
    $('qrScanBtn').addEventListener('click', function () {
      haptic(8);
      if (bridge && typeof bridge.scanQr === 'function') {
        try { bridge.scanQr(); } catch (e) { toast('Could not open the camera'); }
      } else {
        toast('QR scanning works in the Kimyos Android app');
      }
    });
    $('scanBtn').addEventListener('click', function () { haptic(6); startScan(); });
    $('connectForm').addEventListener('submit', function (e) {
      e.preventDefault();
      try { $('pinInput').blur(); } catch (err) { }
      connectTo($('hostInput').value, $('portInput').value, $('pinInput').value, false);
    });

    // modal
    $('modalCancel').addEventListener('click', hideModal);
    $('modalConfirm').addEventListener('click', function () {
      var fn = modalAction; hideModal(); if (fn) fn();
    });
    $('modal').addEventListener('click', function (e) { if (e.target === $('modal')) hideModal(); });

    // help guide
    $('helpBtn').addEventListener('click', function () { haptic(6); openGuide(false); });
    $('guideClose').addEventListener('click', function () { haptic(6); closeGuide(); });
    $('guide').addEventListener('click', function (e) { if (e.target === $('guide')) closeGuide(); });

    // wake (Bluetooth Space x2 + Wake-on-LAN), Bluetooth keyboard card, sleeping overlay, trackpad
    $('wakeBtn').addEventListener('click', wakeSavedPc);
    $('btWakeConnectBtn').addEventListener('click', function () {
      var info = btUi.info || {};
      if (info.enabled && info.hostAddr) {
        haptic(8);
        if (bridge && bridge.btWakeSend) { try { bridge.btWakeSend(); } catch (e) { } }
        toast('Wake key sent (Spacebar twice)', 1500);
        return;
      }
      btStartPairing();
    });
    $('btWakeTestBtn').addEventListener('click', function () {
      haptic(8);
      if (bridge && bridge.btWakeSend) { try { bridge.btWakeSend(); } catch (e) { } }
      toast('Wake key sent (Spacebar twice)', 1500);
    });
    $('btWakeVisibleBtn').addEventListener('click', btStartVisible);
    $('btWakeRemoveBtn').addEventListener('click', function () {
      showConfirm('Remove Bluetooth keyboard?', 'Kimyos will stop acting as a Bluetooth keyboard on this phone. Also remove the phone / "Kimyos Wake Key" from Windows Settings > Bluetooth & devices if you want it fully gone.', 'Remove', true, function () {
        if (bridge && bridge.btWakeForget) { try { bridge.btWakeForget(); } catch (e) { } }
        btUi.devices = []; btUi.visibleUntil = 0;
        if (btUi.timer) { clearInterval(btUi.timer); btUi.timer = null; }
        toast('Bluetooth keyboard removed', 1800);
        setTimeout(function () { if (bridge && bridge.btWakeRefresh) { try { bridge.btWakeRefresh(); } catch (e) { } } }, 400);
      }, 'i-bluetooth');
    });
    $('btWakeFab').addEventListener('click', onBtFabClick);
    $('sleepWakeBtn').addEventListener('click', wakePcFromOverlay);
    $('sleepDisconnectBtn').addEventListener('click', function () {
      hideSleepOverlay();
      state.pcSleeping = false; state.wakingPc = false;
      disconnectLocal('Disconnected');
    });
    $('hostInput').addEventListener('input', updateWakeUI);
    $('portInput').addEventListener('input', updateWakeUI);

    // files inbox + full-screen viewer
    $('filesRefresh').addEventListener('click', function () {
      haptic(6);
      refreshInbox();
      refreshState();
    });
    $('copyAllBtn').addEventListener('click', copyAllShares);
    $('clearInboxBtn').addEventListener('click', function () {
      if (!bridge || typeof bridge.clearInbox !== 'function') return;
      showConfirm('Clear all files?', 'Removes every copied file from the Kimyos inbox on this phone. The originals on the PC are not touched.',
        'Clear all', true, function () {
          try { bridge.clearInbox(); } catch (e) { }
          refreshInbox();
          haptic(10);
          toast('Inbox cleared');
        }, 'i-trash');
    });
    $('fullViewBtn').addEventListener('click', enterFullViewer);
    $('fullViewExit').addEventListener('click', function () { exitFullViewer(false); });
    $('shotBtn').addEventListener('click', saveScreenshot);

    // sleep timer chips
    document.querySelectorAll('#sleepTimerChips [data-sleep-timer]').forEach(function (b) {
      b.addEventListener('click', function () {
        var mins = parseInt(b.getAttribute('data-sleep-timer'), 10) || 0;
        haptic(7);
        if (!mins) {
          postJson('/api/input', { t: 'sleep_timer', minutes: 0 }).then(function () {
            toast('Sleep timer off', 1500);
            refreshState();
          }).catch(function (err) {
            if (err && err.status === 401) handleAuthLost(); else toast('Could not change sleep timer');
          });
          return;
        }
        var btT = btInfo();
        var wakeReadyT = !!(btT.enabled && btT.hostAddr);
        var timerMsg = 'Kimyos will put the PC to sleep in ' + mins + ' minutes. Keep the charger connected. ' + (wakeReadyT ? 'After it sleeps, open Kimyos and tap "Wake sleeping PC": it sends a Bluetooth wake key to ' + (btT.host || 'your PC') + ' plus Wake-on-LAN packets.' : 'Bluetooth wake is not paired yet, so waking it from the phone may fail (Wi-Fi Wake-on-LAN is probably not supported on this laptop). Pair Bluetooth wake or use Keep PC awake (rest mode) instead.') + ' You can cancel anytime in the Power tab.';
        showConfirm('Set sleep timer?', timerMsg,
          'Set timer', false, function () {
            postJson('/api/input', { t: 'sleep_timer', minutes: mins }).then(function (r) {
              if (r && r.ok) { toast('Sleep timer set: ' + mins + ' min', 1800); setTimeout(refreshState, 250); }
              else toast((r && r.error) || 'Could not set timer', 2000);
            }).catch(function (err) {
              if (err && err.status === 401) handleAuthLost(); else toast('Could not set sleep timer');
            });
          }, 'i-timer');
      });
    });

    // app lock
    $('appLockToggle').addEventListener('change', function () {
      var on = $('appLockToggle').checked;
      haptic(6);
      if (!on) {
        if (appLockCfg.enabled) {
          appLockCfg = { enabled: false, hash: '' };
          saveAppLock();
          toast('App lock off', 1600);
        }
        $('appLockSetRow').classList.add('hidden');
        updateAppLockUi();
        return;
      }
      if (appLockCfg.enabled) return;
      $('appLockSetRow').classList.remove('hidden');
      $('appLockPinInput').value = '';
      $('appLockHint').textContent = 'Choose a 4-6 digit PIN and tap Save PIN.';
      setTimeout(function () { try { $('appLockPinInput').focus(); } catch (e) { } }, 80);
    });
    $('appLockSavePin').addEventListener('click', function () {
      var pin = String($('appLockPinInput').value || '').trim();
      if (!/^\d{4,6}$/.test(pin)) {
        $('appLockHint').textContent = 'PIN must be 4 to 6 digits.';
        haptic(16);
        return;
      }
      appLockCfg = { enabled: true, hash: appLockHash(pin) };
      saveAppLock();
      updateAppLockUi();
      haptic(10);
      toast('App lock on - keep your PIN safe', 2200);
    });
    $('appLockPinInput').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); $('appLockSavePin').click(); }
    });
    $('appLockUnlockBtn').addEventListener('click', tryUnlockPin);
    $('appLockUnlockInput').addEventListener('keydown', function (e) {
      if (e.key === 'Enter') { e.preventDefault(); tryUnlockPin(); }
    });
    $('appLockBioBtn').addEventListener('click', function () {
      if (bridge && typeof bridge.authenticateBiometric === 'function') {
        haptic(8);
        try { bridge.authenticateBiometric(); } catch (e) { lockFail('Fingerprint is not available right now.'); }
      }
    });

    // custom buttons
    $('macroAddBtn').addEventListener('click', function () { haptic(7); openMacroModal(); });
    $('macroCancel').addEventListener('click', closeMacroModal);
    $('macroSave').addEventListener('click', saveMacro);
    $('macroType').addEventListener('change', updateMacroModalFields);
    $('macroModal').addEventListener('click', function (e) { if (e.target === $('macroModal')) closeMacroModal(); });
    $('macroLabel').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); $('macroValue').focus(); } });
    $('macroValue').addEventListener('keydown', function (e) { if (e.key === 'Enter') { e.preventDefault(); saveMacro(); } });

    initTrackpad();
  }

  function sendTyped(withEnter) {
    var inp = $('typeInput');
    var text = inp.value;
    if (!text && !withEnter) return;
    if (text) sendInput({ t: 'type', text: text });
    if (withEnter) sendInput({ t: 'key', key: 'enter' });
    inp.value = '';
    haptic(8);
    toast(text ? (withEnter ? 'Typed + Enter sent' : 'Typed on PC') : 'Enter sent', 1300);
  }

  function openCustomUrl() {
    var v = $('urlInput').value.trim();
    if (!v) return;
    if (!/^[a-z][a-z0-9+.-]*:/i.test(v)) v = 'https://' + v;
    if (!/^https?:\/\//i.test(v)) { toast('Only http(s) links are supported'); return; }
    sendInput({ t: 'url', url: v });
    $('urlInput').value = '';
    try { $('urlInput').blur(); } catch (e) { }
    haptic(8);
    toast('Opening link on PC…', 1500);
  }

  // ------------------------------------------------------------------ modal & power
  function showConfirm(title, body, confirmText, danger, onConfirm, iconId) {
    $('modalTitle').textContent = title;
    $('modalBody').textContent = body;
    var cb = $('modalConfirm');
    cb.textContent = confirmText || 'Confirm';
    cb.classList.toggle('danger', !!danger);
    $('modalIcon').classList.toggle('danger', !!danger);
    $('modalIcon').innerHTML = '<svg class="icon"><use href="#' + (iconId || 'i-power') + '"/></svg>';
    modalAction = onConfirm;
    $('modal').classList.remove('hidden');
  }
  function hideModal() {
    $('modal').classList.add('hidden');
    modalAction = null;
  }

  function handlePower(action) {
    haptic(8);
    if (action === 'wake') {
      wakeDisplay();
      return;
    }
    if (action === 'lock') {
      showConfirm('Lock the PC?', 'Windows\' lock screen cannot be controlled from Kimyos. You will need to unlock it on the PC. Continue?',
        'Lock PC', false, function () {
          sendInput({ t: 'power', action: 'lock' });
          toast('PC locked');
        }, 'i-lock');
      return;
    }
    if (action === 'sleep') {
      var btS = btInfo();
      var wakeReady = !!(btS.enabled && btS.hostAddr);
      var sleepMsg = wakeReady
        ? 'The PC will enter sleep and this screen stays open on a "PC is sleeping" panel. Tap Wake PC there: Kimyos sends the Spacebar twice over Bluetooth to ' + (btS.host || 'your PC') + ' plus Wake-on-LAN packets, and reconnects automatically.'
        : 'The PC will enter sleep and this screen stays open on a "PC is sleeping" panel. Bluetooth keyboard is not paired yet, so waking from the phone may fail if this laptop cannot wake on Wake-on-LAN - pair the Bluetooth keyboard in Power, or use "Keep PC awake (rest mode)" to avoid sleeping at all.';
      showConfirm('Put PC to sleep?', sleepMsg,
        'Sleep', true, function () {
          state.sleepPending = true;
          stopFrames();
          if (statsTimer) { clearTimeout(statsTimer); statsTimer = null; }
          if (sharesTimer) { clearTimeout(sharesTimer); sharesTimer = null; }
          sendInput({ t: 'power', action: 'sleep' });
          toast('PC is going to sleep...', 1800);
          setTimeout(function () { enterPcSleeping('sleep'); }, 1650);
        }, 'i-moon');
      return;
    }
    if (action === 'restart') {
      showConfirm('Restart the PC?', 'The remote session will end now. Reconnect once Kimyos PC is running again.',
        'Restart', true, function () {
          sendInput({ t: 'power', action: 'restart' });
          toast('PC is restarting…');
          setTimeout(function () { disconnectLocal('PC is restarting. Reconnect when Kimyos PC is back.'); }, 2500);
        }, 'i-refresh');
      return;
    }
    if (action === 'shutdown') {
      showConfirm('Shut down the PC?', 'The remote session will end. Start Kimyos PC on the PC before reconnecting.',
        'Shut down', true, function () {
          sendInput({ t: 'power', action: 'shutdown' });
          toast('PC is shutting down…');
          setTimeout(function () { disconnectLocal('PC shut down. Start Kimyos PC on the PC to reconnect.'); }, 2500);
        }, 'i-power');
      return;
    }
  }

  // ------------------------------------------------------------------ lifecycle hooks
  window.handleBack = function () {
    if (state.locked) return 'handled';
    if (state.pcSleeping) return 'handled';
    if ($('macroModal') && !$('macroModal').classList.contains('hidden')) { closeMacroModal(); return 'handled'; }
    if (!$('guide').classList.contains('hidden')) { closeGuide(); return 'handled'; }
    if (!$('modal').classList.contains('hidden')) { hideModal(); return 'handled'; }
    if (state.fullViewer) { exitFullViewer(false); return 'handled'; }
    return 'exit';
  };
  window.onAppPause = function () {
    state.appPaused = true;
    if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(false); } catch (e) { } }
    if (appLockCfg.enabled && appLockCfg.hash) {
      state.locked = true;
      stopFrames();
      showLockOverlay();
    }
  };
  window.onAppResume = function () {
    state.appPaused = false;
    updateWakeFab();
    if (appLockCfg.enabled && appLockCfg.hash && state.locked) {
      showLockOverlay();
      return;
    }
    if (state.connected) {
      if (bridge && bridge.setKeepScreenOn) { try { bridge.setKeepScreenOn(true); } catch (e) { } }
      refreshBtWakeCard();
      if (state.pcSleeping) { checkSleepingPing(); return; }
      if (!state.viewerAsleep) scheduleFrame(0);
      refreshState();
      refreshInbox();
      scheduleShares(200);
    } else {
      updateWakeUI();
    }
  };
  document.addEventListener('visibilitychange', function () {
    state.paused = document.hidden;
    if (!document.hidden && state.connected && !state.locked) {
      if (state.pcSleeping) {
        checkSleepingPing();
      } else {
        if (!state.viewerAsleep) scheduleFrame(0);
        scheduleShares(150);
      }
    }
  });
  window.addEventListener('online', function () { if (state.connected) refreshState(); });

  // ------------------------------------------------------------------ new tools (monitor, sleep timer, app lock, macros, screenshot, history)
  function updateMonitorUI() {
    var row = $('monitorRow'), seg = $('monitorSeg');
    if (!row || !seg) return;
    var ms = state.monitors || [];
    if (ms.length <= 1) { row.style.display = 'none'; monitorKey = ''; return; }
    row.style.display = 'flex';
    var key = ms.map(function (m) { return m.index + ':' + m.w + 'x' + m.h; }).join('|') + '@' + state.monitor;
    if (key === monitorKey) return;
    monitorKey = key;
    var html = '';
    ms.forEach(function (m) {
      html += '<button type="button" data-monitor="' + m.index + '" class="' + (m.index === state.monitor ? 'active' : '') + '">' + (m.index + 1) + (m.primary ? ' · Main' : '') + '</button>';
    });
    seg.innerHTML = html;
    seg.querySelectorAll('button').forEach(function (b) {
      b.addEventListener('click', function () {
        var idx = parseInt(b.getAttribute('data-monitor'), 10) || 0;
        haptic(7);
        sendInput({ t: 'monitor', index: idx });
        state.monitor = idx;
        monitorKey = '';
        updateMonitorUI();
        setTimeout(refreshState, 450);
      });
    });
  }

  function updateSleepTimerUI() {
    var chips = document.querySelectorAll('#sleepTimerChips [data-sleep-timer]');
    var st = state.sleepTimer;
    var active = !!(st && st.active && state.sleepFireAt);
    var rem = active ? Math.max(0, Math.round((state.sleepFireAt - Date.now()) / 1000)) : 0;
    if (active && rem <= 0) active = false;
    var mins = active ? Math.round(Number(st.minutes) || 0) : 0;
    chips.forEach(function (b) {
      var v = parseInt(b.getAttribute('data-sleep-timer'), 10) || 0;
      b.classList.toggle('active', active ? (v === mins) : (v === 0));
    });
    var el = $('sleepTimerStatus');
    if (!el) return;
    if (active) {
      var eta = new Date(Date.now() + rem * 1000);
      var hh = eta.getHours(), mm = eta.getMinutes();
      var left = rem >= 60 ? (Math.floor(rem / 60) + ' min ' + (rem % 60) + ' s') : (rem + ' s');
      el.textContent = 'PC will go to sleep in ' + left + ' (at ' + (hh < 10 ? '0' : '') + hh + ':' + (mm < 10 ? '0' : '') + mm + ').';
      el.classList.add('active');
    } else {
      el.textContent = 'No timer. The PC stays reachable until you choose a timer.';
      el.classList.remove('active');
    }
  }

  function loadClipHistory() {
    try {
      var raw = localStorage.getItem('kimyos_clip_history');
      var arr = raw ? JSON.parse(raw) : [];
      clipHistory = Array.isArray(arr) ? arr.filter(function (x) { return typeof x === 'string' && x.trim(); }).slice(0, 10) : [];
    } catch (e) { clipHistory = []; }
  }
  function saveClipHistory() {
    try { localStorage.setItem('kimyos_clip_history', JSON.stringify(clipHistory.slice(0, 10))); } catch (e) { }
  }
  function addClipHistory(text) {
    text = String(text == null ? '' : text);
    if (!text.trim()) return;
    clipHistory = clipHistory.filter(function (x) { return x !== text; });
    clipHistory.unshift(text);
    if (clipHistory.length > 10) clipHistory.length = 10;
    saveClipHistory();
    renderClipHistory();
  }
  function renderClipHistory() {
    var wrap = $('clipHistoryWrap'), host = $('clipHistoryList');
    if (!wrap || !host) return;
    host.innerHTML = '';
    if (!clipHistory.length) { wrap.classList.add('hidden'); return; }
    wrap.classList.remove('hidden');
    clipHistory.forEach(function (text) {
      var b = document.createElement('button');
      b.type = 'button'; b.className = 'clip-history-item';
      var one = String(text).replace(/\s+/g, ' ').trim();
      b.textContent = one.length > 90 ? one.slice(0, 89) + '...' : one;
      b.addEventListener('click', function () {
        var inp = $('clipInput'); inp.value = text; try { inp.focus(); } catch (e) { }
        haptic(6); toast('Loaded into clipboard box', 1300);
      });
      host.appendChild(b);
    });
  }

  function imul32(a, b) {
    if (Math.imul) return Math.imul(a, b);
    var ah = (a >>> 16) & 0xffff, al = a & 0xffff, bh = (b >>> 16) & 0xffff, bl = b & 0xffff;
    return (al * bl + ((((ah * bl + al * bh) << 16) >>> 0))) | 0;
  }
  function appLockHash(pin) {
    var s = 'kimyos-app-lock-v1:' + String(pin);
    var h1 = 0x811c9dc5, h2 = 0x1b873593;
    for (var i = 0; i < s.length; i++) {
      var c = s.charCodeAt(i);
      h1 = (imul32(h1 ^ c, 0x01000193) >>> 0);
      h2 = (imul32(h2 ^ c, 0x85ebca6b) >>> 0);
    }
    var hex = function (n) { n = (n >>> 0).toString(16); while (n.length < 8) n = '0' + n; return n; };
    return hex(h1) + hex(h2);
  }
  function loadAppLock() {
    try {
      var raw = localStorage.getItem('kimyos_applock');
      if (raw) {
        var o = JSON.parse(raw);
        if (o && o.enabled && o.hash) appLockCfg = { enabled: true, hash: String(o.hash) };
      }
    } catch (e) { appLockCfg = { enabled: false, hash: '' }; }
  }
  function saveAppLock() {
    try { localStorage.setItem('kimyos_applock', JSON.stringify(appLockCfg)); } catch (e) { }
  }
  function biometricReady() {
    if (!bridge || typeof bridge.biometricAvailable !== 'function') return false;
    try { return !!bridge.biometricAvailable(); } catch (e) { return false; }
  }
  function updateAppLockUi() {
    var on = !!appLockCfg.enabled;
    var cb = $('appLockToggle'); if (cb) cb.checked = on;
    if (on) { var row = $('appLockSetRow'); if (row) row.classList.add('hidden'); }
    var hint = $('appLockHint');
    if (!hint) return;
    var bio = biometricReady();
    if (on) hint.textContent = bio ? 'App lock is ON. Unlock with fingerprint or your app PIN.' : 'App lock is ON. Unlock with your 4-6 digit app PIN.';
    else hint.textContent = bio ? 'App lock is off. Fingerprint is available on this phone.' : 'App lock is off.';
  }
  function lockFail(msg) {
    var m = $('appLockMsg'); if (m) m.textContent = msg;
    var inp = $('appLockUnlockInput'); if (inp) inp.value = '';
    var card = document.querySelector('.applock-card');
    if (card && card.classList.remove) {
      card.classList.remove('shake');
      void card.offsetWidth;
      card.classList.add('shake');
    }
    haptic(18);
  }
  function showLockOverlay() {
    var ov = $('appLock'); if (!ov) return;
    state.locked = true;
    updateWakeFab();
    stopFrames();
    ov.classList.remove('hidden');
    var inp = $('appLockUnlockInput'); if (inp) inp.value = '';
    var msg = $('appLockMsg'); if (msg) msg.textContent = 'Enter your app PIN to unlock.';
    var bioBtn = $('appLockBioBtn'); if (bioBtn) bioBtn.classList.toggle('hidden', !biometricReady());
    setTimeout(function () { try { inp.focus(); } catch (e) { } }, 120);
  }
  function lockIfNeeded() {
    if (appLockCfg.enabled && appLockCfg.hash) showLockOverlay();
  }
  function unlockApp() {
    if (!state.locked) return;
    state.locked = false;
    var ov = $('appLock'); if (ov) ov.classList.add('hidden');
    updateWakeFab();
    var inp = $('appLockUnlockInput'); if (inp) inp.value = '';
    haptic(8);
    if (state.connected) {
      if (!state.viewerAsleep) { stopFrames(); startFrames(); }
      refreshState();
      refreshInbox();
      scheduleShares(150);
    }
    if (pendingPairLinkAfterUnlock) {
      var pl = pendingPairLinkAfterUnlock;
      pendingPairLinkAfterUnlock = null;
      setTimeout(function () { if (window.onPairingLink) window.onPairingLink(pl); }, 90);
    }
  }
  function tryUnlockPin() {
    var val = String($('appLockUnlockInput').value || '').trim();
    if (!/^\d{4,6}$/.test(val)) { lockFail('Enter your 4-6 digit app PIN.'); return; }
    if (appLockHash(val) === appLockCfg.hash) unlockApp(); else lockFail('Wrong PIN. Try again.');
  }
  window.onBiometricResult = function (ok) {
    if (ok) unlockApp();
    else if (state.locked) lockFail('Fingerprint not recognised. Use your app PIN.');
  };

  function loadMacros() {
    try {
      var raw = localStorage.getItem('kimyos_macros');
      var arr = raw ? JSON.parse(raw) : [];
      macros = Array.isArray(arr) ? arr.filter(function (m) { return m && m.label && m.type; }) : [];
    } catch (e) { macros = []; }
  }
  function saveMacros() {
    try { localStorage.setItem('kimyos_macros', JSON.stringify(macros)); } catch (e) { }
  }
  function buildMacroComboOptions() {
    var sel = $('macroCombo'); if (!sel) return;
    sel.innerHTML = '';
    COMBOS.forEach(function (c, i) {
      var o = document.createElement('option'); o.value = String(i); o.textContent = c.l; sel.appendChild(o);
    });
  }
  function macroSubtitle(m) {
    if (m.type === 'url') return 'Website';
    if (m.type === 'text') return 'Text';
    if (m.type === 'combo' && COMBOS[m.combo]) return COMBOS[m.combo].l;
    return 'Shortcut';
  }
  function renderMacros() {
    var host = $('macroList'); if (!host) return;
    host.innerHTML = '';
    macros.forEach(function (m) {
      var wrap = document.createElement('div'); wrap.className = 'macro-item';
      var b = document.createElement('button'); b.type = 'button'; b.className = 'macro-btn';
      b.appendChild(document.createTextNode(m.label));
      var sm = document.createElement('small'); sm.textContent = macroSubtitle(m); b.appendChild(sm);
      b.addEventListener('click', function () { runMacro(m); });
      var del = document.createElement('button'); del.type = 'button'; del.className = 'macro-del';
      del.setAttribute('aria-label', 'Remove ' + m.label);
      del.innerHTML = '<svg class="icon"><use href="#i-x"/></svg>';
      del.addEventListener('click', function (e) { e.stopPropagation(); removeMacro(m.id); });
      wrap.appendChild(b); wrap.appendChild(del); host.appendChild(wrap);
    });
  }
  function runMacro(m) {
    if (!m) return;
    haptic(8);
    if (m.type === 'url') {
      sendInput({ t: 'url', url: m.value });
      toast('Opening on PC...', 1300);
    } else if (m.type === 'text') {
      sendInput({ t: 'type', text: m.value });
      toast('Text sent to PC', 1300);
    } else if (m.type === 'combo') {
      var c = COMBOS[m.combo];
      if (c) { sendInput({ t: 'key', key: c.key, mods: c.mods }); toast(c.l + ' sent', 1200); }
    }
  }
  function removeMacro(id) {
    var m = null;
    macros.forEach(function (x) { if (x.id === id) m = x; });
    if (!m) return;
    showConfirm('Remove button?', 'Remove "' + m.label + '" from My buttons?', 'Remove', true, function () {
      macros = macros.filter(function (x) { return x.id !== id; });
      saveMacros(); renderMacros(); haptic(8); toast('Button removed', 1400);
    }, 'i-trash');
  }
  function updateMacroModalFields() {
    var type = $('macroType').value;
    $('macroValueWrap').classList.toggle('hidden', type === 'combo');
    $('macroComboWrap').classList.toggle('hidden', type !== 'combo');
    if (type === 'url') {
      $('macroValueLabel').textContent = 'Website address';
      $('macroValue').placeholder = 'https://example.com';
      $('macroValue').setAttribute('inputmode', 'url');
    } else if (type === 'text') {
      $('macroValueLabel').textContent = 'Text to type on the PC';
      $('macroValue').placeholder = 'Any text to type...';
      $('macroValue').setAttribute('inputmode', 'text');
    }
    $('macroError').textContent = '';
  }
  function openMacroModal() {
    macroEditId = null;
    $('macroLabel').value = '';
    $('macroType').value = 'url';
    $('macroValue').value = '';
    try { $('macroCombo').selectedIndex = 0; } catch (e) { }
    updateMacroModalFields();
    $('macroModal').classList.remove('hidden');
    setTimeout(function () { try { $('macroLabel').focus(); } catch (e) { } }, 80);
  }
  function closeMacroModal() {
    var m = $('macroModal'); if (m) m.classList.add('hidden');
    macroEditId = null;
  }
  function saveMacro() {
    var label = String($('macroLabel').value || '').trim();
    var type = $('macroType').value;
    var err = $('macroError');
    err.textContent = '';
    if (!label) { err.textContent = 'Enter a label for the button.'; return; }
    if (label.length > 18) { err.textContent = 'Label is too long (max 18 characters).'; return; }
    var value = '';
    var combo = 0;
    if (type === 'url') {
      value = String($('macroValue').value || '').trim();
      if (!value) { err.textContent = 'Enter a website address.'; return; }
      if (!/^[a-z][a-z0-9+.-]*:/i.test(value)) value = 'https://' + value;
      if (!/^https?:\/\//i.test(value)) { err.textContent = 'Only http(s) websites are supported.'; return; }
    } else if (type === 'text') {
      value = String($('macroValue').value || '');
      if (!value.trim()) { err.textContent = 'Enter some text to type.'; return; }
    } else {
      combo = parseInt($('macroCombo').value, 10) || 0;
    }
    var m = { id: 'm' + Date.now() + Math.floor(Math.random() * 1000), label: label, type: type, value: value, combo: combo };
    macros.push(m);
    if (macros.length > 12) macros = macros.slice(macros.length - 12);
    saveMacros(); renderMacros(); closeMacroModal(); haptic(10);
    toast('Button "' + label + '" added', 1500);
  }

  function pad2(n) { return (n < 10 ? '0' : '') + n; }
  function saveScreenshot() {
    if (!state.connected) return;
    if (!bridge || typeof bridge.downloadFile !== 'function') { toast('Screenshots work in the Kimyos Android app'); return; }
    if (screenshotBusy) { toast('Screenshot already saving...', 1200); return; }
    var d = new Date();
    var name = 'Kimyos-' + d.getFullYear() + pad2(d.getMonth() + 1) + pad2(d.getDate()) + '-' + pad2(d.getHours()) + pad2(d.getMinutes()) + pad2(d.getSeconds()) + '.jpg';
    var id = 'screenshot-' + Date.now();
    shotNames[id] = name;
    screenshotBusy = true;
    haptic(6);
    toast('Saving screenshot to Files...', 1600);
    try {
      bridge.downloadFile(baseUrl() + '/api/screen?w=2560&q=88', state.pin, id, name);
    } catch (e) {
      screenshotBusy = false;
      delete shotNames[id];
      toast('Could not start screenshot', 1800);
    }
  }

  function syncNativeWatch() {
    if (!bridge) return;
    try {
      if (typeof bridge.setWatch === 'function') {
        bridge.setWatch(state.connected ? state.host : '', state.port || 47800, state.connected ? state.pin : '', !!state.connected);
      }
      if (state.connected && typeof bridge.requestNotificationPermission === 'function') {
        bridge.requestNotificationPermission();
      }
    } catch (e) { }
  }

  window.onPairingLink = function (link) {
    try {
      var s = String(link || '');
      var mh = s.match(/[?&]host=([^&#]+)/), mp = s.match(/[?&]port=([^&#]+)/), mk = s.match(/[?&]pin=([^&#]+)/);
      var host = mh ? decodeURIComponent(mh[1]) : '';
      var port = mp ? parseInt(decodeURIComponent(mp[1]), 10) : 47800;
      var pin = mk ? decodeURIComponent(mk[1]) : '';
      if (!host || !/^\d{6}$/.test(pin)) { toast('Invalid pairing link', 2200); return; }
      if (state.locked) { pendingPairLinkAfterUnlock = s; toast('Unlock Kimyos to finish pairing', 2000); return; }
      hideGuide();
      var md = $('modal'); if (md) md.classList.add('hidden');
      var mm = $('macroModal'); if (mm) mm.classList.add('hidden');
      if (state.connected) disconnectLocal();
      $('hostInput').value = host;
      $('portInput').value = String(port || 47800);
      $('pinInput').value = pin;
      showConnectError('');
      updateWakeUI();
      renderPcList();
      connectTo(host, port || 47800, pin, false);
    } catch (e) { toast('Could not read that pairing link', 2200); }
  };

  window.onQrScanResult = function (text) {
    var s = String(text || '').trim();
    if (!s) return;
    if (/^kimyos:\/\/connect/i.test(s)) { window.onPairingLink(s); return; }
    var u = s.match(/^https?:\/\/([^\/:?#]+)(?::(\d+))?(\/[^#]*)?/i);
    if (u) {
      var pathq = u[3] || '';
      if (/^\/pair(?:\/|\?|$)/i.test(pathq)) {
        var pm = pathq.match(/[?&]pin=(\d{6})/);
        if (pm) {
          var deep = 'kimyos://connect?host=' + encodeURIComponent(u[1]) + '&port=' + (u[2] || '47800') + '&pin=' + pm[1];
          window.onPairingLink(deep);
          return;
        }
      }
    }
    toast('That QR code is not a Kimyos pairing code', 2400);
  };

  window.onOpenFiles = function () {
    if (!state.connected || state.locked) return;
    switchTab('files');
    refreshState();
    refreshInbox();
    haptic(6);
  };

  // ------------------------------------------------------------------ init
  function init() {
    loadClipHistory();
    loadMacros();
    loadAppLock();
    buildStaticUi();
    buildMacroComboOptions();
    renderMacros();
    renderClipHistory();
    updateAppLockUi();
    initControls();
    renderPcList();

    try {
      var q = localStorage.getItem('bedcontrol_quality');
      if (q && QUALITY[q]) state.quality = q;
      var ps = localStorage.getItem('bedcontrol_pad_speed');
      if (ps && PAD_SPEEDS[ps]) state.padSpeed = ps;
    } catch (e) { }
    updateQualityUI();
    updatePadSpeedUI();

    var last = loadLast();
    var saved = loadSaved();
    if (!last && saved.length) last = saved[saved.length - 1];
    if (last) {
      $('hostInput').value = last.host || '';
      $('portInput').value = String(last.port || 47800);
      $('pinInput').value = last.pin || '';
    }
    renderPcList();
    updateWakeUI();

    if (last && last.host && last.pin) {
      connectTo(last.host, last.port, last.pin, true);
    } else {
      startScan();
    }
    updateSleepTimerUI();
    if (!sleepTickTimer) {
      sleepTickTimer = setInterval(function () { if (state.sleepFireAt) updateSleepTimerUI(); }, 1000);
    }
    lockIfNeeded();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', init);
  } else {
    init();
  }
})();
