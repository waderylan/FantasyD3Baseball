const menus = [...document.querySelectorAll('details[data-menu]')];
document.querySelectorAll('[data-sport-mode] input[data-sport-url]').forEach(input => {
  input.addEventListener('change', () => {
    if (input.checked) window.location.assign(input.dataset.sportUrl);
  });
});
const searchErrors = document.querySelector('[data-error-summary]');
if (searchErrors) searchErrors.focus();
menus.forEach(menu => {
  menu.addEventListener('toggle', () => {
    if (menu.open) menus.forEach(other => { if (other !== menu) other.open = false; });
  });
});
document.addEventListener('keydown', event => {
  if (event.key !== 'Escape') return;
  const menu = menus.find(item => item.open && item.contains(document.activeElement));
  if (menu) { menu.open = false; menu.querySelector('summary').focus(); event.preventDefault(); }
});
document.addEventListener('click', event => {
  menus.forEach(menu => { if (menu.open && !menu.contains(event.target)) menu.open = false; });
});
document.addEventListener('focusin', event => {
  menus.forEach(menu => { if (menu.open && !menu.contains(event.target)) menu.open = false; });
});

const tableRegions = [...document.querySelectorAll('.table-wrap,.coverage-table-wrap,.sim-table')];
tableRegions.forEach((region, index) => {
  const table = region.querySelector('table');
  if (!table) return;
  table.querySelectorAll('thead th:not([scope])').forEach(cell => cell.scope = 'col');
  const caption = table.querySelector('caption');
  const update = () => {
    const overflowing = region.scrollWidth > region.clientWidth + 1;
    region.classList.toggle('is-overflowing', overflowing);
    if (overflowing) {
      region.tabIndex = 0;
      region.setAttribute('role', 'region');
      if (caption) {
        if (!caption.id) caption.id = `table-caption-${index}`;
        region.setAttribute('aria-labelledby', caption.id);
      } else region.setAttribute('aria-label', 'Scrollable data table');
    } else {
      region.removeAttribute('tabindex'); region.removeAttribute('role');
      region.removeAttribute('aria-labelledby'); region.removeAttribute('aria-label');
    }
  };
  update();
  if ('ResizeObserver' in window) new ResizeObserver(update).observe(region);
});
document.querySelectorAll('form[data-confirm]').forEach(form => {
  form.addEventListener('submit', event => { if (!window.confirm(form.dataset.confirm)) event.preventDefault(); });
});
document.querySelectorAll('[data-copy]').forEach(button => {
  button.addEventListener('click', async () => {
    try { await navigator.clipboard.writeText(button.dataset.copy); button.textContent = 'Copied'; }
    catch { button.textContent = 'Select and copy the link'; }
  });
});
