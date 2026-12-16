/*
 * Image viewer for attachment previews: zoom (buttons, wheel, pinch,
 * double-click), drag to pan, rotate, fit / actual size, fullscreen and
 * swipe/keyboard navigation hooks.
 *
 * Usage:
 *   const viewer = createImageViewer(rootElement, {
 *     onPrev: () => ..., onNext: () => ...,   // optional gallery navigation
 *   });
 *   viewer.load(url, altText);  viewer.clear();
 */
(function () {
  'use strict';

  const MAX_SCALE = 8;      // 800% of the image's natural size
  const ZOOM_STEP = 1.25;
  const SWIPE_MIN_PX = 60;

  function createImageViewer(root, opts) {
    opts = opts || {};
    const stage = root.querySelector('.image-viewer__stage');
    const img = root.querySelector('.image-viewer__img');
    const status = root.querySelector('.image-viewer__status');
    const zoomLabel = root.querySelector('[data-iv-zoom-label]');

    let scale = 1, rot = 0, tx = 0, ty = 0;
    let loaded = false;
    const pointers = new Map();
    let gesture = null;          // {type:'pan'|'pinch', ...}
    let lastTap = 0;
    let fitted = true;           // keep re-fitting on resize until the user zooms/pans

    // ---- geometry ---------------------------------------------------------
    function natural() {
      const w = img.naturalWidth || 1, h = img.naturalHeight || 1;
      return rot % 180 === 0 ? { w: w, h: h } : { w: h, h: w };
    }

    function fitScale() {
      const n = natural();
      const cw = stage.clientWidth, ch = stage.clientHeight;
      if (!cw || !ch) return 1;  // not laid out yet (e.g. dialog still opening)
      return Math.min(cw / n.w, ch / n.h, 1);
    }

    function minScale() { return Math.min(fitScale(), 1) * 0.5; }

    function clampPan() {
      const n = natural();
      const maxX = Math.max(0, (n.w * scale - stage.clientWidth) / 2);
      const maxY = Math.max(0, (n.h * scale - stage.clientHeight) / 2);
      tx = Math.max(-maxX, Math.min(maxX, tx));
      ty = Math.max(-maxY, Math.min(maxY, ty));
    }

    function isZoomed() { return scale > fitScale() + 0.001; }

    function apply() {
      clampPan();
      img.style.transform =
        'translate(-50%, -50%) translate(' + tx + 'px, ' + ty + 'px) rotate(' + rot + 'deg) scale(' + scale + ')';
      if (zoomLabel) zoomLabel.textContent = Math.round(scale * 100) + '%';
      root.classList.toggle('image-viewer--zoomed', isZoomed());
    }

    // ---- actions ----------------------------------------------------------
    function fit() { scale = fitScale(); tx = ty = 0; fitted = true; apply(); }
    function actualSize() { scale = 1; tx = ty = 0; fitted = false; apply(); }

    // Zoom keeping the point (px, py), relative to the stage centre, still.
    function zoomTo(newScale, px, py) {
      if (!loaded) return;
      newScale = Math.max(minScale(), Math.min(MAX_SCALE, newScale));
      px = px || 0; py = py || 0;
      const k = newScale / scale;
      tx = px - k * (px - tx);
      ty = py - k * (py - ty);
      scale = newScale;
      fitted = false;
      apply();
    }

    function zoomBy(factor, px, py) { zoomTo(scale * factor, px, py); }

    function rotate(deg) {
      if (!loaded) return;
      rot = (rot + deg + 360) % 360;
      fit();
    }

    function toggleFullscreen() {
      if (document.fullscreenElement) {
        document.exitFullscreen();
      } else if (root.requestFullscreen) {
        root.requestFullscreen().catch(function () {});
      }
    }

    function stagePoint(clientX, clientY) {
      const r = stage.getBoundingClientRect();
      return { x: clientX - r.left - r.width / 2, y: clientY - r.top - r.height / 2 };
    }

    // ---- loading ----------------------------------------------------------
    function setStatus(html) {
      status.innerHTML = html || '';
      status.classList.toggle('d-none', !html);
    }

    function load(url, alt) {
      loaded = false;
      rot = 0; tx = ty = 0; scale = 1;
      img.classList.add('d-none');
      img.alt = alt || 'Preview';
      setStatus('<div class="spinner-border text-light" role="status"><span class="visually-hidden">Loading…</span></div>');
      img.onload = function () {
        loaded = true;
        setStatus('');
        img.classList.remove('d-none');
        // Wait a frame so the stage has its final size inside the modal.
        requestAnimationFrame(fit);
      };
      img.onerror = function () {
        setStatus(
          '<div class="text-center text-light"><i class="bi bi-exclamation-triangle fs-1 d-block mb-2"></i>' +
          'This image could not be loaded.<br><a class="btn btn-sm btn-light mt-2" href="' +
          encodeURI(url) + '" download>Download instead</a></div>'
        );
      };
      img.src = url;
    }

    function clear() {
      loaded = false;
      img.onload = img.onerror = null;
      img.removeAttribute('src');
      setStatus('');
      if (document.fullscreenElement === root) document.exitFullscreen();
    }

    // ---- toolbar ----------------------------------------------------------
    root.addEventListener('click', function (e) {
      const btn = e.target.closest('[data-iv]');
      if (!btn) return;
      const action = btn.getAttribute('data-iv');
      if (action === 'zoom-in') zoomBy(ZOOM_STEP);
      else if (action === 'zoom-out') zoomBy(1 / ZOOM_STEP);
      else if (action === 'fit') fit();
      else if (action === 'actual') actualSize();
      else if (action === 'rotate-left') rotate(-90);
      else if (action === 'rotate-right') rotate(90);
      else if (action === 'fullscreen') toggleFullscreen();
      else if (action === 'prev' && opts.onPrev) opts.onPrev();
      else if (action === 'next' && opts.onNext) opts.onNext();
    });

    // ---- mouse wheel ------------------------------------------------------
    stage.addEventListener('wheel', function (e) {
      if (!loaded) return;
      e.preventDefault();
      const p = stagePoint(e.clientX, e.clientY);
      zoomBy(e.deltaY < 0 ? 1.15 : 1 / 1.15, p.x, p.y);
    }, { passive: false });

    // ---- double click / tap ----------------------------------------------
    function toggleZoomAt(clientX, clientY) {
      const p = stagePoint(clientX, clientY);
      if (isZoomed()) fit();
      else zoomTo(Math.max(fitScale() * 2.5, 1), p.x, p.y);
    }
    stage.addEventListener('dblclick', function (e) { toggleZoomAt(e.clientX, e.clientY); });

    // ---- pointer gestures: drag, pinch, swipe ------------------------------
    stage.addEventListener('pointerdown', function (e) {
      if (!loaded) return;
      stage.setPointerCapture(e.pointerId);
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      root.classList.add('image-viewer--dragging');
      if (pointers.size === 1) {
        gesture = { type: 'pan', startX: e.clientX, startY: e.clientY, tx: tx, ty: ty, moved: false };
      } else if (pointers.size === 2) {
        const pts = Array.from(pointers.values());
        const mid = stagePoint((pts[0].x + pts[1].x) / 2, (pts[0].y + pts[1].y) / 2);
        gesture = {
          type: 'pinch',
          dist: Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1,
          scale: scale, tx: tx, ty: ty, mid: mid,
        };
      }
    });

    stage.addEventListener('pointermove', function (e) {
      if (!pointers.has(e.pointerId) || !gesture) return;
      pointers.set(e.pointerId, { x: e.clientX, y: e.clientY });
      if (gesture.type === 'pan') {
        const dx = e.clientX - gesture.startX, dy = e.clientY - gesture.startY;
        if (Math.abs(dx) > 3 || Math.abs(dy) > 3) gesture.moved = true;
        if (isZoomed()) {
          tx = gesture.tx + dx;
          ty = gesture.ty + dy;
          fitted = false;
          apply();
        }
      } else if (gesture.type === 'pinch' && pointers.size >= 2) {
        const pts = Array.from(pointers.values());
        const dist = Math.hypot(pts[0].x - pts[1].x, pts[0].y - pts[1].y) || 1;
        // Zoom around the pinch start point, from the scale at pinch start
        scale = gesture.scale; tx = gesture.tx; ty = gesture.ty;
        zoomTo(gesture.scale * dist / gesture.dist, gesture.mid.x, gesture.mid.y);
      }
    });

    function endPointer(e) {
      if (!pointers.has(e.pointerId)) return;
      const g = gesture;
      pointers.delete(e.pointerId);
      if (pointers.size === 0) {
        root.classList.remove('image-viewer--dragging');
        gesture = null;
        if (g && g.type === 'pan') {
          const dx = e.clientX - g.startX, dy = e.clientY - g.startY;
          // Swipe to change image when not zoomed in
          if (!isZoomed() && Math.abs(dx) > SWIPE_MIN_PX && Math.abs(dx) > Math.abs(dy) * 1.5) {
            if (dx < 0 && opts.onNext) opts.onNext();
            else if (dx > 0 && opts.onPrev) opts.onPrev();
          } else if (!g.moved && e.pointerType === 'touch') {
            // Double tap
            const now = Date.now();
            if (now - lastTap < 300) { toggleZoomAt(e.clientX, e.clientY); lastTap = 0; }
            else lastTap = now;
          }
        }
      } else if (pointers.size === 1) {
        // Pinch ended with one finger still down: continue as a pan
        const p = Array.from(pointers.values())[0];
        gesture = { type: 'pan', startX: p.x, startY: p.y, tx: tx, ty: ty, moved: true };
      }
    }
    stage.addEventListener('pointerup', endPointer);
    stage.addEventListener('pointercancel', endPointer);

    // Refit whenever the viewer's size changes: the dialog finishing opening,
    // window resizes, rotating a phone, entering/leaving full screen.
    function onResize() {
      if (!loaded) return;
      if (fitted) fit(); else apply();
    }
    if (window.ResizeObserver) {
      new ResizeObserver(onResize).observe(stage);
    } else {
      window.addEventListener('resize', onResize);
    }
    document.addEventListener('fullscreenchange', function () {
      root.classList.toggle('image-viewer--fullscreen', document.fullscreenElement === root);
      requestAnimationFrame(onResize);
    });

    // ---- keyboard -----------------------------------------------------------
    function handleKey(e) {
      if (!loaded && !['ArrowLeft', 'ArrowRight'].includes(e.key)) return false;
      const tag = (e.target && e.target.tagName) || '';
      if (['INPUT', 'TEXTAREA', 'SELECT'].includes(tag) || e.ctrlKey || e.metaKey || e.altKey) return false;
      switch (e.key) {
        case '+': case '=': zoomBy(ZOOM_STEP); break;
        case '-': case '_': zoomBy(1 / ZOOM_STEP); break;
        case '0': fit(); break;
        case '1': actualSize(); break;
        case 'r': rotate(90); break;
        case 'R': rotate(-90); break;
        case 'f': case 'F': toggleFullscreen(); break;
        case 'ArrowLeft':
          if (isZoomed()) { tx += 60; apply(); } else if (opts.onPrev) opts.onPrev();
          break;
        case 'ArrowRight':
          if (isZoomed()) { tx -= 60; apply(); } else if (opts.onNext) opts.onNext();
          break;
        case 'ArrowUp': if (isZoomed()) { ty += 60; apply(); } else return false; break;
        case 'ArrowDown': if (isZoomed()) { ty -= 60; apply(); } else return false; break;
        default: return false;
      }
      e.preventDefault();
      return true;
    }

    if (!document.fullscreenEnabled) root.classList.add('image-viewer--no-fullscreen');

    return { load: load, clear: clear, fit: fit, handleKey: handleKey };
  }

  window.createImageViewer = createImageViewer;
})();
