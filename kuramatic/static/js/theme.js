// Runs before the page paints: apply the saved (or system) colour theme.
(function () {
  var t = 'dark';
  try {
    t = localStorage.getItem('kuramatic-theme') ||
      (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark');
  } catch (e) { /* storage may be blocked */ }
  document.documentElement.setAttribute('data-theme', t);
  // the browser's own bars in the same colour as the page (the stylesheet is already loaded here)
  try {
    var bg = getComputedStyle(document.documentElement).getPropertyValue('--bg').trim();
    var meta = document.querySelector('meta[name="theme-color"]');
    if (bg && meta) meta.setAttribute('content', bg);
  } catch (e) { /* keep the default */ }
})();
