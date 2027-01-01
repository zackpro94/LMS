/*
 * Print a letter PDF straight from the page.
 *
 *   <button data-print-pdf="/letters/5/letter-pdf/">Print</button>
 *       prints the letter's PDF (GET).
 *   <button data-print-form="form-id" data-print-action="/letters/letter-pdf/preview/">Print</button>
 *       posts the form and prints the PDF it returns (the letter as written now).
 *
 * On a computer the PDF loads in a hidden frame and the print window opens.
 * Phones and tablets cannot print a hidden frame, so the PDF opens in a new
 * tab, where the browser's Share/Print menu prints it.
 */
(function () {
  'use strict';

  var frame = null;
  var frameUrl = null;

  function isTouchDevice() {
    return /Android|iPhone|iPad|iPod|Mobile/i.test(navigator.userAgent || '') ||
      (navigator.maxTouchPoints > 1 && /Macintosh/.test(navigator.userAgent || ''));
  }

  function setBusy(button, busy) {
    if (!button) return;
    if (busy) {
      button.dataset.printLabel = button.innerHTML;
      button.disabled = true;
      button.innerHTML = '<span class="spinner-border spinner-border-sm me-1" aria-hidden="true"></span>Preparing…';
    } else if (button.dataset.printLabel) {
      button.disabled = false;
      button.innerHTML = button.dataset.printLabel;
    }
  }

  function printInFrame(url) {
    if (frame) { frame.remove(); frame = null; }
    if (frameUrl) { URL.revokeObjectURL(frameUrl); }
    frameUrl = url;
    frame = document.createElement('iframe');
    frame.setAttribute('aria-hidden', 'true');
    frame.title = 'Letter for printing';
    frame.style.cssText = 'position:fixed;right:0;bottom:0;width:1px;height:1px;border:0;opacity:0;pointer-events:none;';
    frame.onload = function () {
      setTimeout(function () {
        try {
          frame.contentWindow.focus();
          frame.contentWindow.print();
        } catch (e) {
          window.open(url, '_blank', 'noopener');
        }
      }, 250);
    };
    frame.src = url;
    document.body.appendChild(frame);
  }

  function fail(win, message) {
    if (win) win.close();
    window.alert(message || 'The letter could not be prepared for printing. Please try again.');
  }

  function run(button, request) {
    // A new tab must be opened during the click, or the browser blocks it.
    var win = isTouchDevice() ? window.open('', '_blank') : null;
    setBusy(button, true);
    request()
      .then(function (response) {
        var type = response.headers.get('Content-Type') || '';
        if (!response.ok || type.indexOf('application/pdf') !== 0) {
          return response.text().then(function (text) {
            throw new Error(type.indexOf('text/plain') === 0 ? text : '');
          });
        }
        return response.blob();
      })
      .then(function (blob) {
        var url = URL.createObjectURL(blob);
        if (win) { win.location.href = url; } else { printInFrame(url); }
      })
      .catch(function (err) { fail(win, err && err.message); })
      .then(function () { setBusy(button, false); });
  }

  function printUrl(button, url) {
    run(button, function () {
      return fetch(url, { credentials: 'same-origin', headers: { 'Accept': 'application/pdf' } });
    });
  }

  function printForm(button, form, action) {
    if (window.lmsLetterEditor) {
      var source = document.getElementById('id_body_html');
      if (source) source.value = window.lmsLetterEditor.getData();
    }
    run(button, function () {
      return fetch(action, { method: 'POST', body: new FormData(form), credentials: 'same-origin' });
    });
  }

  document.addEventListener('click', function (e) {
    var button = e.target.closest ? e.target.closest('[data-print-pdf], [data-print-form]') : null;
    if (!button || button.disabled) return;
    e.preventDefault();
    if (button.dataset.printPdf) {
      printUrl(button, button.dataset.printPdf);
    } else {
      var form = document.getElementById(button.dataset.printForm);
      if (form) printForm(button, form, button.dataset.printAction);
    }
  });

  window.lmsPrintLetter = { url: printUrl, form: printForm };
})();
