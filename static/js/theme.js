// Theme loader. Runs in <head> BEFORE the page draws, so there is no flash of the wrong theme.
// One system for every page: data-theme="dark" | "light", remembered per device under "portal-theme".
// Older versions saved "subdivision_theme" (light / nature / dark); those choices carry over once.
(function () {
  var theme = null;
  try {
    theme = localStorage.getItem('portal-theme');
    if (theme !== 'light' && theme !== 'dark') {
      var legacy = localStorage.getItem('subdivision_theme');
      theme = legacy === 'light' ? 'light' : (legacy ? 'dark' : null);
      if (theme) { localStorage.setItem('portal-theme', theme); }
      localStorage.removeItem('subdivision_theme');
    }
  } catch (e) { theme = null; }
  if (!theme) {   // first visit: follow the computer's light/dark setting
    theme = (window.matchMedia && window.matchMedia('(prefers-color-scheme: light)').matches) ? 'light' : 'dark';
  }
  document.documentElement.setAttribute('data-theme', theme);
})();
