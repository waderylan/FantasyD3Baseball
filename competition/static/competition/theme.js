/* Resolve the shared preference before paint. */
(() => {
  const key = 'fantasy-d3-theme';
  const system = window.matchMedia('(prefers-color-scheme: dark)');
  const read = () => {
    try { const value = localStorage.getItem(key); return ['light', 'dark'].includes(value) ? value : null; }
    catch { return null; }
  };
  const apply = value => {
    document.documentElement.dataset.theme = value;
    document.querySelectorAll('[data-theme-toggle]').forEach(button => {
      button.textContent = value === 'dark' ? 'Use light mode' : 'Use dark mode';
    });
  };
  apply(read() || (system.matches ? 'dark' : 'light'));
  document.addEventListener('DOMContentLoaded', () => {
    apply(document.documentElement.dataset.theme);
    document.querySelectorAll('[data-theme-toggle]').forEach(button => {
      button.addEventListener('click', () => {
        const value = document.documentElement.dataset.theme === 'dark' ? 'light' : 'dark';
        try { localStorage.setItem(key, value); localStorage.setItem('theme', value); } catch { /* Current-page switching remains available. */ }
        apply(value);
      });
    });
  });
  system.addEventListener('change', () => { if (!read()) apply(system.matches ? 'dark' : 'light'); });
  window.addEventListener('storage', event => { if (event.key === key) apply(read() || (system.matches ? 'dark' : 'light')); });
})();
