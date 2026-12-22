(function () {
  var kok = document.documentElement;
  function kaydet(t) { try { localStorage.setItem('tema', t); } catch (e) {} }
  document.querySelectorAll('[data-tema-degistir]').forEach(function (d) {
    function guncelle() {
      var koyu = kok.getAttribute('data-tema') !== 'acik';
      d.setAttribute('aria-label', koyu ? 'Açık temaya geç' : 'Koyu temaya geç');
      d.setAttribute('aria-pressed', koyu ? 'true' : 'false');
    }
    guncelle();
    d.addEventListener('click', function () {
      var yeni = kok.getAttribute('data-tema') === 'acik' ? 'koyu' : 'acik';
      kok.setAttribute('data-tema', yeni); kaydet(yeni); guncelle();
      var m = document.querySelector('meta[name="theme-color"]'); if (m) m.setAttribute('content', yeni === 'acik' ? '#FFFFFF' : '#141414');
    });
  });
  document.querySelectorAll('.v-ray').forEach(function (ray) {
    var sirt = ray.querySelector('.v-ray-sirt');
    ray.querySelectorAll('[data-yon]').forEach(function (b) {
      b.addEventListener('click', function () {
        sirt.scrollBy({ left: Number(b.dataset.yon) * Math.max(280, sirt.clientWidth * 0.85), behavior: 'smooth' });
      });
    });
  });
})();
