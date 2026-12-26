(function () {
  if (window.__CXA && window.__CXA.timer) return;
  try { if (window.__T) clearInterval(window.__T); } catch (e) {}
  try { if (window.__T2) clearInterval(window.__T2); } catch (e) {}

  var A = window.__CXA = { done: new WeakSet(), lastAdv: '', lastAdvAt: 0, completeAt: 0, emptyAt: 0, tick: 0, chapter: '', sawVideos: false, afterNext: 0 };
  var RATE = 2;

  function chapterId() {
    var m = location.search.match(/chapterId=(\d+)/);
    return m ? m[1] : '';
  }

  function scan(d, out) {
    var fs;
    try { fs = d.querySelectorAll('iframe'); } catch (e) { return; }
    for (var i = 0; i < fs.length; i++) {
      var f = fs[i], dd = null;
      try { dd = f.contentDocument; } catch (e) {}
      if (!dd) continue;
      var vs;
      try { vs = dd.querySelectorAll('video'); } catch (e) { vs = []; }
      for (var j = 0; j < vs.length; j++) out.push(vs[j]);
      scan(dd, out);
    }
  }

  function guard(v) {
    var d = v.ownerDocument, w = d && d.defaultView;
    if (!w || !w.HTMLMediaElement) return;
    if (!w.__cxGuard) {
      w.__cxGuard = 1;
      w.__cxForce = RATE;
      try {
        d.addEventListener('ratechange', function (e) {
          if (e.target && e.target.tagName === 'VIDEO') e.stopImmediatePropagation();
        }, true);
      } catch (e) {}
      try {
        var P = w.HTMLMediaElement.prototype;
        var od = Object.getOwnPropertyDescriptor(P, 'playbackRate');
        if (od && od.set) {
          Object.defineProperty(P, 'playbackRate', {
            get: od.get,
            set: function (x) { if (w.__cxForce && x < w.__cxForce) x = w.__cxForce; od.set.call(this, x); },
            configurable: true
          });
        }
        var op = P.pause;
        P.pause = function () {
          if (this.__cxKeep && Date.now() < this.__cxKeep) return;
          return op.apply(this, arguments);
        };
      } catch (e) {}
    }
    w.__cxForce = RATE;
  }

  function nextChapter() {
    var ch = chapterId(), now = Date.now();
    if (A.lastAdv === ch && now - A.lastAdvAt < 5000) return false;
    var b = document.querySelector('#prevNextFocusNext');
    if (b) { A.lastAdv = ch; A.lastAdvAt = now; A.afterNext = now; b.click(); return true; }
    // fallback: next entry from the sidebar catalog
    var all;
    try { all = Array.prototype.slice.call(document.querySelectorAll('.posCatalog_select:not(.firstLayer)')); } catch (e) { all = []; }
    for (var i = 0; i < all.length; i++) {
      if (all[i].classList.contains('posCatalog_active') && i + 1 < all.length) {
        var n = all[i + 1].querySelector('.posCatalog_name') || all[i + 1];
        A.lastAdv = ch; A.lastAdvAt = now; A.afterNext = now; n.click(); return true;
      }
    }
    return false;
  }

  function tick() {
    A.tick++;
    var now = Date.now();
    if (A.afterNext && now - A.afterNext < 1500) { document.title = 'AUTO_WAIT ' + chapterId(); return; }

    // 若上一节提前切走导致“当前章节还有任务点未完成”确认框，自动点“去学习”继续处理，而不是跳过。
    var stay = null;
    try {
      var bs = document.querySelectorAll('button,a,span,div');
      for (var bi = 0; bi < bs.length; bi++) {
        if ((bs[bi].innerText || '').trim() === '去学习' && bs[bi].offsetParent !== null) { stay = bs[bi]; break; }
      }
    } catch (e) {}
    if (stay) {
      A.completeAt = 0;
      stay.click();
      document.title = 'AUTO_STAY ' + chapterId();
      return;
    }

    var vs = [];
    scan(document, vs);
    var ch = chapterId();
    if (A.chapter !== ch) { A.chapter = ch; A.sawVideos = false; A.completeAt = 0; A.emptyAt = 0; }

    if (!vs.length) {
      // 已经看到过视频后又突然为空：这是异常（通常是被风控清空），停止，不要误跳下一节。
      if (A.sawVideos) { document.title = 'AUTO_STOP_EMPTY ' + ch; return; }
      if (!A.emptyAt) A.emptyAt = now;
      if (now - A.emptyAt > 2500) {
        A.emptyAt = 0;
        if (!nextChapter()) { document.title = 'AUTO_END ' + chapterId(); return; }
      }
      document.title = 'AUTO_EMPTY ' + chapterId();
      return;
    }
    A.sawVideos = true;
    A.emptyAt = 0;

    var pending = [], doneN = 0;
    for (var i = 0; i < vs.length; i++) {
      var v = vs[i];
      guard(v);
      var dur = 0, ended = false, ct = 0;
      try { dur = v.duration; ended = v.ended; ct = v.currentTime; } catch (e) {}
      // 必须真正播放到 ended（部分任务要求100%观看）。
      if (ended) {
        A.done.add(v); doneN++;
      } else {
        pending.push(v);
      }
    }

    // 一次只播放一个视频，避免同页多视频并发被超星风控。
    var target = pending[0];
    if (target) {
      try { target.muted = true; } catch (e) {}
      if (target.paused && !target.ended) {
        target.__cxKeep = now + 500;
        try { target.playbackRate = RATE; } catch (e) {}
        try { var pr = target.play(); if (pr && pr.catch) pr.catch(function () {}); } catch (e) {}
      }
    }

    if (!pending.length) {
      if (!A.completeAt) A.completeAt = now;
      if (now - A.completeAt > 5000) {
        if (nextChapter()) { A.completeAt = 0; A.lastAdvAt = now; document.title = 'AUTO_NEXT ' + chapterId(); return; }
        document.title = 'AUTO_END ' + chapterId(); return;
      }
    } else {
      A.completeAt = 0;
    }

    document.title = 'AUTO ' + doneN + '/' + vs.length + ' ' + pending.slice(0, 6).map(function (v) {
      return Math.round(v.currentTime || 0) + '/' + Math.round(v.duration || 0) + '@' + (v.playbackRate || 0);
    }).join(' ');
  }

  A.timer = setInterval(tick, 800);
  tick();
})();
