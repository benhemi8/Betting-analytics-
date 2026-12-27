// In-page tabs. Markup:
//   <nav class="ptabs" data-tabs data-alias='{"old": "new"}'><a href="#x" data-tab="x">X</a>...</nav>
//   <section id="tab-x" class="tab-panel">...</section>
// The open tab is kept in the address (#x), so links and the back button land on the right tab.
(function () {
  document.querySelectorAll('[data-tabs]').forEach(function (bar) {
    var links = Array.prototype.slice.call(bar.querySelectorAll('a[data-tab]'));
    var names = links.map(function (a) { return a.dataset.tab; });
    var alias = JSON.parse(bar.dataset.alias || '{}');
    function show(name) {
      if (names.indexOf(name) < 0) name = names[0];
      links.forEach(function (a) {
        var on = a.dataset.tab === name;
        a.classList.toggle('on', on);
        a.setAttribute('aria-selected', on ? 'true' : 'false');
      });
      names.forEach(function (n) {
        var p = document.getElementById('tab-' + n);
        if (p) p.hidden = n !== name;
      });
      // Charts drawn while their tab was hidden need a nudge to fill the space.
      window.dispatchEvent(new Event('resize'));
    }
    function fromHash() {
      var h = decodeURIComponent(location.hash.slice(1));
      show(alias[h] || h);
    }
    links.forEach(function (a) {
      a.addEventListener('click', function (e) {
        e.preventDefault();
        history.replaceState(null, '', '#' + a.dataset.tab);
        show(a.dataset.tab);
      });
    });
    window.addEventListener('hashchange', fromHash);
    fromHash();
  });
})();
