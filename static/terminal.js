// Game terminal: picking a zone or the team with the ball swaps the panels in place instead of
// reloading the page. Without JavaScript the links still work as plain page loads.
(function () {
  var live = document.getElementById('tm-live');
  if (!live || !window.fetch || !window.DOMParser) return;
  live.addEventListener('click', function (e) {
    var a = e.target.closest('a[data-live]');
    if (!a || e.metaKey || e.ctrlKey || e.shiftKey || e.button) return;
    e.preventDefault();
    var href = a.getAttribute('href'), hash = href.split('#')[1];
    live.classList.add('tm-live-busy');
    fetch(href.split('#')[0], { credentials: 'same-origin' })
      .then(function (r) { if (!r.ok) throw new Error(r.status); return r.text(); })
      .then(function (html) {
        var next = new DOMParser().parseFromString(html, 'text/html').getElementById('tm-live');
        if (!next) throw new Error('no panels');
        live.innerHTML = next.innerHTML;
        live.classList.remove('tm-live-busy');
        history.replaceState(null, '', href.split('#')[0] + location.hash);
        // On a phone the player tables sit below the field, so bring them into view.
        var target = hash && document.getElementById(hash);
        if (target && hash !== 't-field' && window.matchMedia('(max-width: 1100px)').matches) {
          target.scrollIntoView({ block: 'start' });
        }
      })
      .catch(function () { location.href = href; });
  });
})();
