(() => {
  const root = document.querySelector('.simulator[data-poll="true"]');
  if (!root) return;
  const poll = () => {
    if (document.hidden || document.activeElement?.matches('input,select,textarea') || document.querySelector('details.sim-reports[open],details[data-menu][open]')) {
      window.setTimeout(poll, 3000);
      return;
    }
    window.location.reload();
  };
  window.setTimeout(poll, 3000);
})();
