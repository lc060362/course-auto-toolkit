// ==UserScript==
// @name         超星学习通 mooc2 · 自动刷课（1-8倍速 / 自动切任务点 / PPT自动滑完）
// @namespace    https://github.com/yg/cx-auto-study
// @version      2.1.0
// @description  视频 1~8 倍速，播到 90% 自动切下一个任务点（视频→PPT），PPT/PDF 自动滚到底，完成后自动跳下一小节。适配 mooc2 新版（#prev_tab + .posCatalog）
// @author       YG
// @match        *://*.chaoxing.com/*
// @match        *://*.chaoxing.cn/*
// @grant        none
// @downloadURL  https://raw.githubusercontent.com/zhaoruizhe81/cx-auto-study/main/cx-auto-study.user.js
// @updateURL    https://raw.githubusercontent.com/zhaoruizhe81/cx-auto-study/main/cx-auto-study.user.js
// @supportURL   https://github.com/zhaoruizhe81/cx-auto-study/issues
// @run-at       document-idle
// ==/UserScript==

(function () {
  'use strict';

  /* ============================================================
   * 0. 环境
   * ============================================================ */
  const IS_TOP = (() => { try { return window.self === window.top; } catch (e) { return false; } })();

  // 跨域 iframe 里顶层不可达，此时自己当一个独立控制器
  const IS_CONTROLLER = (function () {
    if (IS_TOP) return true;
    try { return !window.top.document; } catch (e) { return true; }
  })();

  const CFG_KEY = '__cx_auto_study_cfg_v2__';

  const DEF = {
    rate: 2,            // 播放倍数 1 ~ 8
    autoNext: true,     // 自动切下一个任务点 / 下一小节
    pptFast: true,      // PPT/PDF 自动滚到底
    pptStep: 0.85,      // 每次滚动距离（占可视高度比例）
    pptInterval: 220,   // 滚动间隔 ms
    pptHold: 2600,      // 滚到底后停留时间 ms
    doneRatio: 0.9,     // 视频完成比例（超星要求 ≥90%）
    doneHold: 1500,     // 达标后停留 ms，等进度上报
    mute: true,         // 静音（保证能自动播放）
    autoQuiz: false,    // opt-in only; the upstream handler selects the first visible option
    skipOther: false,   // 非视频任务点（测验/作业）20s 后自动跳过
    quiet: false,       // 静默模式（不刷 console）
  };

  const CFG = (function () {
    try {
      const raw = localStorage.getItem(CFG_KEY);
      if (raw) return Object.assign({}, DEF, JSON.parse(raw));
    } catch (e) {}
    return Object.assign({}, DEF);
  })();

  /* ============================================================
   * 1. 工具
   * ============================================================ */
  function clamp(n, a, b) { return Math.min(b, Math.max(a, n)); }

  function esc(s) {
    return String(s).replace(/[&<>"']/g, function (c) {
      return { '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#39;' }[c];
    });
  }

  function fmtTime(t) {
    if (!isFinite(t) || t < 0) return '--:--';
    const m = Math.floor(t / 60);
    const s = Math.floor(t % 60);
    return m + ':' + (s < 10 ? '0' + s : s);
  }

  function isVisible(el) {
    if (!el || !el.isConnected) return false;
    let r;
    try { r = el.getBoundingClientRect(); } catch (e) { return false; }
    if (r.width <= 0 || r.height <= 0) return false;
    try {
      const w = el.ownerDocument.defaultView || window;
      const st = w.getComputedStyle(el);
      if (st.display === 'none' || st.visibility === 'hidden') return false;
      if (Number(st.opacity) < 0.02) return false;
    } catch (e) {}
    return true;
  }

  function clickIt(el) {
    if (!el) return false;
    try { el.scrollIntoView({ block: 'center', inline: 'nearest' }); } catch (e) {}
    try { el.click(); return true; } catch (e) {}
    try {
      const w = (el.ownerDocument && el.ownerDocument.defaultView) || window;
      const opt = { bubbles: true, cancelable: true, view: w };
      el.dispatchEvent(new w.MouseEvent('mousedown', opt));
      el.dispatchEvent(new w.MouseEvent('mouseup', opt));
      el.dispatchEvent(new w.MouseEvent('click', opt));
      return true;
    } catch (e) { return false; }
  }

  // 遍历当前 window 子树里所有同源 document
  function eachDoc(fn) {
    const seen = new Set();
    const q = [window];
    while (q.length) {
      const w = q.shift();
      if (!w || seen.has(w)) continue;
      seen.add(w);
      let d;
      try { d = w.document; } catch (e) { continue; }
      if (!d) continue;
      try { if (d.body) fn(d, w); } catch (e) {}
      let frames = [];
      try { frames = d.querySelectorAll('iframe, frame'); } catch (e) {}
      for (let i = 0; i < frames.length; i++) {
        let cw = null;
        try { cw = frames[i].contentWindow; } catch (e) {}
        if (cw) q.push(cw);
      }
    }
  }

  /* ============================================================
   * 2. 状态
   * ============================================================ */
  const S = {
    key: '',
    phase: 'idle',      // idle | video | reading
    stat: '待机',
    lastNext: 0,
    nextTries: 0,
    pptBottomAt: 0,
    pptLastScroll: 0,
    videoStall: 0,
    videoDoneAt: 0,
    rateRejects: 0,
    rateWarned: false,
    rateRetryAt: 0,
    playClickAt: 0,
    quizAt: 0,
    arrivedAt: 0,
    idleSince: 0,
    logs: [],
    lastLog: '',
  };

  function log() {
    const parts = [];
    for (let i = 0; i < arguments.length; i++) {
      const a = arguments[i];
      parts.push(typeof a === 'string' ? a : (function () { try { return JSON.stringify(a); } catch (e) { return String(a); } })());
    }
    const line = parts.join(' ');
    if (line === S.lastLog) return;
    S.lastLog = line;
    S.logs.push(line);
    if (S.logs.length > 40) S.logs.shift();
    if (!CFG.quiet) { try { console.log('%c[CX]', 'color:#22c55e;font-weight:600', line); } catch (e) {} }
    if (IS_TOP) renderStatus();
  }

  function setStatus(t) {
    S.stat = t;
    if (IS_TOP) renderStatus();
  }

  /* ============================================================
   * 3. 页面结构探测（基于 mooc2 真实 DOM）
   *    #mainid > #prev_tab > .prev_ul > li#dctN     任务点 tab
   *    .posCatalog .posCatalog_select[.posCatalog_active]   目录小节
   *    #iframe → mooc-ans/knowledge/cards → 视频/PDF 模块
   * ============================================================ */

  function val(sel) {
    const el = document.querySelector(sel);
    return el ? el.value : '';
  }

  // 当前章节 + 当前任务点，用于检测状态跳变
  function stateKey() {
    const cid = val('#curChapterId') || val('#chapterIdid') || (function () {
      const m = location.search.match(/chapterId=(\d+)/);
      return m ? m[1] : '';
    })();
    const tab = (document.querySelector('#prev_tab .prev_ul li.active') || {}).id || '';
    const ifr = document.querySelector('#iframe');
    const num = ifr ? ((ifr.src || '').match(/[?&]num=(\d+)/) || [])[1] || '' : '';
    return cid + '|' + tab + '|' + num;
  }

  /* ---------- 视频 ---------- */
  function findVideos() {
    const out = [];
    eachDoc(function (d) {
      let vs = [];
      try { vs = d.querySelectorAll('video'); } catch (e) {}
      for (let i = 0; i < vs.length; i++) {
        const v = vs[i];
        try {
          if (!v.isConnected) continue;
          const r = v.getBoundingClientRect();
          if (r.width < 60 || r.height < 40) continue;
          out.push({ v: v, area: r.width * r.height });
        } catch (e) {}
      }
    });
    out.sort(function (a, b) { return b.area - a.area; });
    return out.map(function (o) { return o.v; });
  }

  function clickBigPlay(v) {
    const now = Date.now();
    if (now - S.playClickAt < 2200) return false;
    let doc;
    try { doc = v.ownerDocument; } catch (e) { return false; }
    const btn = doc.querySelector('.vjs-big-play-button, .vjs-play-control.vjs-paused, button.vjs-big-play-button');
    if (btn && isVisible(btn)) {
      S.playClickAt = now;
      clickIt(btn);
      log('点击播放按钮');
      return true;
    }
    return false;
  }

  /* ---------- 任务点是否已完成 ----------
   * 超星用 .ans-attach-ct.ans-job-finished 标记已完成的任务点
   */
  function currentCardFinished() {
    let hit = false;
    eachDoc(function (d) {
      if (hit) return;
      try {
        if (d.querySelector('.ans-attach-ct.ans-job-finished')) hit = true;
      } catch (e) {}
    });
    return hit;
  }

  /* ---------- 任务点 tab ---------- */
  function taskTabs() {
    try {
      return Array.prototype.slice.call(document.querySelectorAll('#prev_tab .prev_ul li'));
    } catch (e) { return []; }
  }

  function nextTaskTab() {
    const lis = taskTabs();
    if (!lis.length) return null;
    let idx = -1;
    for (let i = 0; i < lis.length; i++) {
      if (lis[i].classList.contains('active')) { idx = i; break; }
    }
    if (idx < 0) return lis[0];
    return lis[idx + 1] || null;
  }

  function gotoNextTask() {
    const next = nextTaskTab();
    if (!next) return false;
    clickIt(next);
    log('切到任务点 ' + (next.textContent || '').replace(/\s+/g, ''));
    return true;
  }

  /* ---------- 目录小节 ---------- */
  function catalogItems() {
    try {
      // .firstLayer 是「篇」标题、没有 .posCatalog_name，都不是可跳转的小节
      return Array.prototype.slice.call(document.querySelectorAll('.posCatalog_select:not(.firstLayer)'))
        .filter(function (el) { return !!el.querySelector('.posCatalog_name'); });
    } catch (e) { return []; }
  }

  function nextChapterItem() {
    const all = catalogItems();
    if (!all.length) return null;
    let idx = -1;
    for (let i = 0; i < all.length; i++) {
      if (all[i].classList.contains('posCatalog_active')) { idx = i; break; }
    }
    if (idx < 0) return null;
    return all[idx + 1] || null;
  }

  function gotoNextChapter() {
    const item = nextChapterItem();
    if (!item) return false;
    const nameEl = item.querySelector('.posCatalog_name') || item;
    const label = (item.textContent || '').replace(/\s+/g, '').slice(0, 24);
    clickIt(nameEl);
    log('跳到下一小节 ' + label);
    return true;
  }

  /* ---------- 老版页面兜底 ---------- */
  const LEGACY_NEXT = ['.nextChapter', '#prevNextFocusNext', '.orientationright', '.prev_next .next'];

  function legacyNext() {
    for (let i = 0; i < LEGACY_NEXT.length; i++) {
      let el = null;
      try { el = document.querySelector(LEGACY_NEXT[i]); } catch (e) {}
      if (el && isVisible(el)) { clickIt(el); log('点击老版下一节'); return true; }
    }
    // 文本兜底
    let cands = [];
    try { cands = Array.prototype.slice.call(document.querySelectorAll('a,button,span,div')); } catch (e) {}
    for (let i = 0; i < cands.length; i++) {
      const el = cands[i];
      if (el.children.length > 1) continue;
      const t = (el.textContent || '').replace(/\s+/g, '');
      if (t !== '下一节' && t !== '下一章') continue;
      if (!isVisible(el)) continue;
      try { if (el.closest('.chapter_list, .posCatalog, .catalog, .tab')) continue; } catch (e) {}
      clickIt(el);
      log('点击「' + t + '」');
      return true;
    }
    return false;
  }

  /* ---------- PPT / PDF ---------- */
  function readingHints() {
    const h = { hit: false, pages: 0, scrollables: 0 };
    eachDoc(function (d, w) {
      try {
        if (d.querySelector('#panView, .pptPlayer, #pptPlayer, .ppt-wrap, .swiper-container, .ans-ppt')) h.hit = true;
        if (d.querySelector('iframe.insertdoc-online-ppt, iframe[class*="insertdoc"], .ans-attach-ct iframe[class*="ppt"]')) h.hit = true;
        const n = d.querySelectorAll('.pageNum').length;
        if (n > h.pages) { h.pages = n; if (n > 1) h.hit = true; }
      } catch (e) {}
    });
    return h;
  }

  function findScrollables() {
    const out = [];
    eachDoc(function (d, w) {
      let se = null;
      try { se = d.scrollingElement || d.documentElement; } catch (e) {}
      if (se && se.scrollHeight > se.clientHeight + 60) out.push(se);
      let els = [];
      try { els = d.querySelectorAll('div, section, main, article'); } catch (e) {}
      for (let i = 0; i < els.length; i++) {
        const el = els[i];
        let sh = 0, ch = 0;
        try { sh = el.scrollHeight; ch = el.clientHeight; } catch (e) { continue; }
        if (sh <= ch + 60) continue;
        let st;
        try { st = w.getComputedStyle(el); } catch (e) { continue; }
        if (!/(auto|scroll)/.test(st.overflowY)) continue;
        out.push(el);
      }
    });
    return out;
  }

  function stepReading() {
    const now = Date.now();
    if (now - S.pptLastScroll < CFG.pptInterval) return;
    S.pptLastScroll = now;

    const list = findScrollables();
    let moved = false;
    let maxRatio = 0;

    // 每轮滚动 pptBurst 次，兼顾速度和大文档懒加载
    for (let burst = 0; burst < 2; burst++) {
      let passMoved = false;
      for (let i = 0; i < list.length; i++) {
        const el = list[i];
        let max = 0, top = 0, ch = 0;
        try { max = el.scrollHeight - el.clientHeight; top = el.scrollTop; ch = el.clientHeight; } catch (e) { continue; }
        if (max <= 0) continue;
        const ratio = top / max;
        if (ratio > maxRatio) maxRatio = ratio;
        if (top < max - 6) {
          const stepLen = Math.max(140, ch * CFG.pptStep);
          try { el.scrollTop = Math.min(max, top + stepLen); } catch (e) {}
          passMoved = true;
        }
      }
      if (!passMoved) break;
      moved = true;
    }

    if (moved) {
      S.pptBottomAt = 0;
      setStatus('PPT 滚动中 ' + Math.round(maxRatio * 100) + '%');
      return;
    }

    // 全部到底
    if (!S.pptBottomAt) {
      S.pptBottomAt = now;
      log('PPT 已滚到底，停留 ' + CFG.pptHold + 'ms');
      setStatus('PPT 到底，等待完成判定');
      return;
    }
    if (now - S.pptBottomAt >= CFG.pptHold) {
      onTaskDone('PPT/PDF 浏览完毕');
    }
  }

  /* ---------- 视频弹题 ---------- */
  const QUIZ_SEL = ['.ans-videoquiz', '.videoquiz', '#videoquiz', '.ans-videoquiz-box', '.tkTopic', '.questionBox'];

  function handleQuiz() {
    let box = null;
    eachDoc(function (d) {
      if (box) return;
      for (let i = 0; i < QUIZ_SEL.length; i++) {
        let el = null;
        try { el = d.querySelector(QUIZ_SEL[i]); } catch (e) {}
        if (el && isVisible(el)) { box = el; return; }
      }
    });
    if (!box) return false;

    const now = Date.now();
    if (now - S.quizAt < 1600) return true;
    S.quizAt = now;

    let opts = [];
    try {
      opts = Array.prototype.slice.call(box.querySelectorAll(
        '.ans-videoquiz-opt li, .ans-videoquiz-opt .opt, .option, input[type=radio], input[type=checkbox]'
      ));
    } catch (e) {}
    const vis = opts.filter(isVisible);
    if (vis.length) {
      const first = vis[0];
      try {
        if (first.tagName === 'INPUT') { if (!first.checked) first.click(); }
        else first.click();
      } catch (e) {}
    }

    let sub = null;
    try { sub = box.querySelector('.ans-videoquiz-submit, .submit, .btn-submit, button'); } catch (e) {}
    if (!sub) {
      let cands = [];
      try { cands = Array.prototype.slice.call(box.querySelectorAll('a,button,div,span')); } catch (e) {}
      for (let i = 0; i < cands.length; i++) {
        const t = (cands[i].textContent || '').replace(/\s+/g, '');
        if (t === '提交' || t === '确定' || t === '继续') { sub = cands[i]; break; }
      }
    }
    if (sub && isVisible(sub)) {
      try { sub.click(); } catch (e) {}
      log('自动答视频弹题');
    }
    return true;
  }

  /* ============================================================
   * 4. 任务完成 → 下一个
   * ============================================================ */
  function onTaskDone(reason) {
    if (!CFG.autoNext) { setStatus('已完成（自动跳转已关闭）'); return; }
    const now = Date.now();
    if (now - S.lastNext < 3000) return;
    if (S.nextTries >= 6) {
      setStatus('已重试 ' + S.nextTries + ' 次仍无跳转，停止（可能本节未开放）');
      return;
    }
    S.lastNext = now;
    S.nextTries++;

    // 1) 本章节的下一个任务点（视频 → PPT）
    if (gotoNextTask()) return;
    // 2) 下一个任务点没有 → 下一小节
    if (gotoNextChapter()) return;
    // 3) 老版按钮
    if (legacyNext()) return;
    // 4) 子 frame 交给顶层
    if (!IS_TOP) {
      try { window.top.postMessage({ __cxAuto: 'next', reason: reason }, '*'); } catch (e) {}
      return;
    }
    setStatus('找不到下一个任务点/小节');
    log('跳转失败', reason || '');
  }

  /* ============================================================
   * 5. 视频处理
   * ============================================================ */
  /* 超星播放器白名单是 [0.5,0.75,1,1.25,1.5,2]，超过就 ratechange 里 pause + 重置为 1。
   * 在 document 捕获阶段掐断 ratechange，守卫收不到事件就不会 pause，倍速才能真正生效。
   */
  const guardedDocs = new WeakSet();

  function blockRateGuard(doc) {
    if (!doc || guardedDocs.has(doc)) return;
    guardedDocs.add(doc);
    try {
      doc.addEventListener('ratechange', function (e) {
        const t = e.target;
        if (t && t.tagName === 'VIDEO') e.stopImmediatePropagation();
      }, true);
    } catch (e) {}
  }

  // 保险：设倍速后 300ms 内忽略程序性 pause（守卫如果绕过事件直接 pause 也能挡住）
  let pausePatched = false;
  function patchPause() {
    if (pausePatched) return;
    pausePatched = true;
    try {
      const orig = HTMLMediaElement.prototype.pause;
      HTMLMediaElement.prototype.pause = function () {
        if (this.__cxKeepPlayingUntil && Date.now() < this.__cxKeepPlayingUntil) return;
        return orig.apply(this, arguments);
      };
    } catch (e) {}
  }

  function stepVideo(v) {
    const rate = clamp(Number(CFG.rate) || 1, 1, 8);

    let vdoc = null;
    try { vdoc = v.ownerDocument; } catch (e) {}
    blockRateGuard(vdoc);
    patchPause();

    try {
      if (CFG.mute && !v.muted) v.muted = true;
      if (Math.abs((v.playbackRate || 1) - rate) > 0.02) {
        // 被播放器打回时指数退避，绝不高频硬刚（高频 play/pause 会被超星风控成 9010 验证码）
        const wait = Math.min(8000, 400 * Math.pow(2, S.rateRejects));
        const now = Date.now();
        if (now - S.rateRetryAt >= wait) {
          S.rateRetryAt = now;
          S.rateRejects++;
          if (S.rateRejects < 3) {
            v.__cxKeepPlayingUntil = now + 300;
            v.playbackRate = rate;
          } else if (!S.rateWarned) {
            S.rateWarned = true;
            log('倍速反复被播放器打回，回退 2x 以免触发风控');
            CFG.rate = 2;
            persist();
            setStatus('倍速被拦截，已回退 2x');
            try { v.playbackRate = 2; } catch (e) {}
          }
        }
      }
    } catch (e) {}

    // 未播放 → 尝试拉起（已播完的不再拉，否则会自动从头循环）
    let paused = true, ended = false;
    try { paused = v.paused; ended = v.ended; } catch (e) {}
    if (paused && !ended) {
      S.videoStall++;
      let played = false;
      try {
        const p = v.play();
        if (p && p.catch) p.catch(function () {});
        played = true;
      } catch (e) {}
      if (!played || S.videoStall >= 3) clickBigPlay(v);
    } else {
      S.videoStall = 0;
    }

    // 完成判定：超星要求观看 ≥ 90%
    let ratio = 0, done = false, ct = 0, dur = 0;
    try {
      ct = v.currentTime || 0;
      dur = v.duration;
      if (isFinite(dur) && dur > 0) {
        ratio = ct / dur;
        if (ratio >= CFG.doneRatio) done = true;
      }
      if (v.ended) done = true;
    } catch (e) {}

    if (done) {
      // 达标后再停留一小会儿，等超星把最后一次进度上报打完
      if (!S.videoDoneAt) {
        S.videoDoneAt = Date.now();
        log('视频达到 ' + Math.round(ratio * 100) + '%，等待上报');
      }
      if (Date.now() - S.videoDoneAt >= CFG.doneHold) {
        setStatus('视频完成 → 切换任务点');
        onTaskDone('视频播放到 ' + Math.round(ratio * 100) + '%');
      } else {
        setStatus('视频已达标，等待进度上报…');
      }
    } else if (isFinite(dur) && dur > 0) {
      let actual = rate;
      try { actual = v.playbackRate; } catch (e) {}
      setStatus('视频 ' + Math.round(ratio * 100) + '%  ' + fmtTime(ct) + '/' + fmtTime(dur) + '  @' + actual + 'x' +
        (Math.abs(actual - rate) > 0.02 ? '（被限速）' : ''));
    } else {
      setStatus('视频加载中 @' + rate + 'x');
    }
  }

  /* ============================================================
   * 6. 主循环
   * ============================================================ */
  function tick() {
    if (!IS_CONTROLLER) return;
    const d = document;
    if (!d || !d.body) return;

    // 状态跳变 → 重置计数
    const key = stateKey();
    if (key !== S.key) {
      S.key = key;
      S.nextTries = 0;
      S.pptBottomAt = 0;
      S.videoStall = 0;
      S.videoDoneAt = 0;
      S.rateRejects = 0;
      S.rateRetryAt = 0;
      S.phase = 'idle';
      S.arrivedAt = Date.now();
      S.idleSince = 0;
    }

    // 0) 当前任务点服务端已标记完成 → 直接下一个
    let finished = false;
    try { finished = currentCardFinished(); } catch (e) {}
    if (finished && Date.now() - S.arrivedAt > 2500) {
      setStatus('任务点已完成 → 下一个');
      onTaskDone('任务点已完成');
      return;
    }

    let quiz = false;
    if (CFG.autoQuiz) { try { quiz = handleQuiz(); } catch (e) {} }

    // 1) 视频优先
    const vids = findVideos();
    if (vids.length) {
      S.phase = 'video';
      S.idleSince = 0;
      stepVideo(vids[0]);
      return;
    }

    // 2) PPT / PDF 阅读
    if (CFG.pptFast) {
      let hints = { hit: false };
      try { hints = readingHints(); } catch (e) {}
      if (hints.hit) {
        S.phase = 'reading';
        S.idleSince = 0;
        stepReading();
        return;
      }
    }

    // 3) 空转（测验/作业/讨论等非视频任务点）
    S.phase = 'idle';
    setStatus('待机 · 当前页面无视频/PPT');
    if (!S.idleSince) S.idleSince = Date.now();
    if (CFG.skipOther && Date.now() - S.idleSince > 20000 && Date.now() - S.arrivedAt > 8000) {
      S.idleSince = 0;
      log('非视频任务点，自动跳过');
      onTaskDone('非视频任务点跳过');
    }
  }

  function loop() {
    try { tick(); } catch (e) {
      if (!CFG.quiet) { try { console.warn('[CX] tick', e); } catch (_) {} }
    }
    setTimeout(loop, 500);
  }

  /* ============================================================
   * 7. 跨 frame 通信
   * ============================================================ */
  window.addEventListener('message', function (e) {
    const d = e.data;
    if (!d || typeof d !== 'object') return;

    if (d.__cxAuto === 'cfg' && d.cfg) {
      Object.keys(d.cfg).forEach(function (k) { CFG[k] = d.cfg[k]; });
      return;
    }
    if (d.__cxAuto === 'hello' && IS_TOP) { pushCfg(); return; }
    if (d.__cxAuto === 'next' && IS_CONTROLLER) {
      const now = Date.now();
      if (now - S.lastNext < 2500) return;
      S.lastNext = now;
      if (!gotoNextTask() && !gotoNextChapter()) legacyNext();
    }
  });

  function pushCfg() {
    if (!IS_TOP) return;
    eachDoc(function (d, w) {
      if (w === window) return;
      try { w.postMessage({ __cxAuto: 'cfg', cfg: CFG }, '*'); } catch (e) {}
    });
  }

  function persist() {
    try { localStorage.setItem(CFG_KEY, JSON.stringify(CFG)); } catch (e) {}
    pushCfg();
  }

  /* ============================================================
   * 8. UI（仅顶层）
   * ============================================================ */
  let ui = null;

  function renderStatus() {
    if (!ui) return;
    if (ui.stat) ui.stat.textContent = S.stat || '待机';
    if (ui.logs) {
      ui.logs.innerHTML = S.logs.slice(-6).map(function (l) { return '<div>' + esc(l) + '</div>'; }).join('');
      ui.logs.scrollTop = 1e6;
    }
    if (ui.rateNow) ui.rateNow.textContent = Number(CFG.rate).toFixed(1) + 'x';
  }

  function buildUI() {
    if (!IS_TOP) return;
    if (document.getElementById('cx-auto-host')) return;

    const RATES = [1, 1.5, 2, 3, 4, 6, 8];

    const host = document.createElement('div');
    host.id = 'cx-auto-host';
    document.body.appendChild(host);

    const sh = host.attachShadow({ mode: 'open' });
    sh.innerHTML = [
      '<style>',
      ':host{all:initial}',
      '.wrap{position:fixed;top:12px;right:12px;width:274px;font:12px/1.55 -apple-system,BlinkMacSystemFont,"PingFang SC","Microsoft YaHei",sans-serif;',
      'background:rgba(20,23,27,.95);color:#e6e9ee;border-radius:11px;box-shadow:0 10px 34px rgba(0,0,0,.45);',
      'border:1px solid rgba(255,255,255,.09);z-index:2147483000;user-select:none;overflow:hidden}',
      '.hd{display:flex;align-items:center;justify-content:space-between;padding:8px 11px;cursor:move;',
      'background:linear-gradient(90deg,#1f6feb,#3b82f6);font-weight:600}',
      '.hd .mini{cursor:pointer;padding:0 3px;opacity:.85;font-size:14px;line-height:1}',
      '.bd{padding:10px 11px 11px;display:grid;gap:9px}',
      '.bd.hide{display:none}',
      '.row{display:flex;align-items:center;justify-content:space-between;gap:8px}',
      '.row label{opacity:.8}',
      '.rate{display:flex;gap:4px}',
      '.rate button{flex:1;background:#242a31;color:#c8d1da;border:1px solid #333b44;border-radius:6px;',
      'padding:4px 0;font-size:11px;cursor:pointer;font-family:inherit}',
      '.rate button.on{background:#1f6feb;border-color:#1f6feb;color:#fff}',
      '.sw{position:relative;width:34px;height:18px;border-radius:9px;background:#3a4149;cursor:pointer;transition:.15s;flex:none}',
      '.sw.on{background:#1f6feb}',
      '.sw i{position:absolute;top:2px;left:2px;width:14px;height:14px;border-radius:50%;background:#fff;transition:.15s}',
      '.sw.on i{left:18px}',
      '.stat{font-size:11px;color:#9db0c2;background:#181c21;border-radius:6px;padding:6px 8px;min-height:18px;word-break:break-all}',
      '.logs{font-size:10px;color:#78848f;max-height:68px;overflow:auto;line-height:1.55}',
      '.tip{font-size:10px;color:#65717d}',
      '</style>',
      '<div class="wrap" id="wrap">',
      '  <div class="hd" id="hd"><b>CX 自动刷课 v2</b><span class="mini" id="mini">—</span></div>',
      '  <div class="bd" id="bd">',
      '    <div class="row"><label>倍速</label><span id="rateNow" style="color:#4da3ff;font-weight:600">2.0x</span></div>',
      '    <div class="rate" id="rateBox"></div>',
      '    <div class="row"><label>自动跳任务点</label><div class="sw" data-k="autoNext"><i></i></div></div>',
      '    <div class="row"><label>PPT 自动滑完</label><div class="sw" data-k="pptFast"><i></i></div></div>',
      '    <div class="row"><label>静音播放</label><div class="sw" data-k="mute"><i></i></div></div>',
      '    <div class="row"><label>自动答弹题</label><div class="sw" data-k="autoQuiz"><i></i></div></div>',
      '    <div class="row"><label>跳过测验/作业</label><div class="sw" data-k="skipOther"><i></i></div></div>',
      '    <div class="stat" id="stat">待机</div>',
      '    <div class="logs" id="logs"></div>',
      '    <div class="tip">8x 易被判异常，建议 2~4x</div>',
      '  </div>',
      '</div>',
    ].join('\n');

    const $ = function (id) { return sh.getElementById(id); };
    const wrap = $('wrap'), hd = $('hd'), bd = $('bd'), mini = $('mini'), rateBox = $('rateBox');

    RATES.forEach(function (r) {
      const b = document.createElement('button');
      b.textContent = r + 'x';
      b.dataset.r = String(r);
      if (Number(CFG.rate) === r) b.classList.add('on');
      rateBox.appendChild(b);
    });

    Array.prototype.slice.call(sh.querySelectorAll('.sw')).forEach(function (sw) {
      sw.classList.toggle('on', !!CFG[sw.dataset.k]);
    });

    mini.addEventListener('click', function () {
      bd.classList.toggle('hide');
      mini.textContent = bd.classList.contains('hide') ? '+' : '—';
    });

    sh.addEventListener('click', function (e) {
      const t = e.target;
      const sw = t.closest && t.closest('.sw');
      if (sw) {
        const k = sw.dataset.k;
        CFG[k] = !CFG[k];
        sw.classList.toggle('on', !!CFG[k]);
        persist();
        log('设置 ' + k + ' = ' + CFG[k]);
        return;
      }
      const rb = t.closest && t.closest('.rate button');
      if (rb) {
        CFG.rate = Number(rb.dataset.r);
        Array.prototype.slice.call(rateBox.querySelectorAll('button')).forEach(function (b) {
          b.classList.toggle('on', Number(b.dataset.r) === CFG.rate);
        });
        $('rateNow').textContent = Number(CFG.rate).toFixed(1) + 'x';
        persist();
        log('倍速 → ' + CFG.rate + 'x');
      }
    });

    let dragging = false, offX = 0, offY = 0;
    hd.addEventListener('mousedown', function (e) {
      dragging = true;
      const r = wrap.getBoundingClientRect();
      offX = e.clientX - r.left;
      offY = e.clientY - r.top;
      wrap.style.right = 'auto';
      e.preventDefault();
    });
    window.addEventListener('mousemove', function (e) {
      if (!dragging) return;
      wrap.style.left = Math.max(0, e.clientX - offX) + 'px';
      wrap.style.top = Math.max(0, e.clientY - offY) + 'px';
    });
    window.addEventListener('mouseup', function () { dragging = false; });

    ui = { stat: $('stat'), logs: $('logs'), rateNow: $('rateNow') };
    renderStatus();
  }

  function whenBody(fn) {
    if (document.body) return fn();
    const t = setInterval(function () {
      if (document.body) { clearInterval(t); fn(); }
    }, 200);
  }

  /* ============================================================
   * 9. 启动
   * ============================================================ */
  function boot() {
    log('启动 ' + (IS_TOP ? '顶层' : 'iframe') + ' @' + location.host);
    if (IS_TOP) {
      whenBody(function () { buildUI(); pushCfg(); });
    } else {
      try { window.top.postMessage({ __cxAuto: 'hello' }, '*'); } catch (e) {}
    }
    if (!IS_CONTROLLER) return;
    loop();
  }

  if (document.readyState === 'loading') {
    document.addEventListener('DOMContentLoaded', boot, { once: true });
  } else {
    boot();
  }
})();
