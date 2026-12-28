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
  var menu = document.querySelector('[data-menu]');
  if (menu) {
    var ayarla = function (acik) { kok.classList.toggle('menu-acik', acik); menu.setAttribute('aria-expanded', acik ? 'true' : 'false'); };
    menu.addEventListener('click', function () { ayarla(true); var ilk = document.querySelector('#yan-menu a'); if (ilk) ilk.focus(); });
    document.querySelector('[data-menu-kapat]').addEventListener('click', function () { ayarla(false); });
    document.addEventListener('keydown', function (e) { if (e.key === 'Escape' && kok.classList.contains('menu-acik')) { ayarla(false); menu.focus(); } });
  }
  document.querySelectorAll('input[type=password]').forEach(function (g) {
    var kutu = document.createElement('span'), d = document.createElement('button');
    kutu.className = 'sifre-kutu'; g.parentNode.insertBefore(kutu, g); kutu.appendChild(g); kutu.appendChild(d);
    d.type = 'button'; d.className = 'sifre-goster'; d.textContent = 'Göster'; d.setAttribute('aria-label', 'Şifreyi göster');
    d.addEventListener('click', function (e) {
      e.preventDefault(); var ac = g.type === 'password'; g.type = ac ? 'text' : 'password';
      d.textContent = ac ? 'Gizle' : 'Göster'; d.setAttribute('aria-label', ac ? 'Şifreyi gizle' : 'Şifreyi göster'); g.focus();
    });
    if (g.form) g.form.addEventListener('submit', function () { g.type = 'password'; });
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
