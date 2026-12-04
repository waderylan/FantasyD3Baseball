(() => {
  const clock = document.querySelector('[data-draft-deadline]');
  if (!clock) return;
  const deadline = Date.parse(clock.dataset.draftDeadline);
  if (!Number.isFinite(deadline)) return;
  const update = () => {
    const seconds = Math.max(0, Math.ceil((deadline - Date.now()) / 1000));
    clock.textContent = seconds ? `${Math.floor(seconds / 60)}:${String(seconds % 60).padStart(2, '0')} remaining` : 'Timer expired. Awaiting draft processor.';
  };
  update();
  setInterval(update, 1000);
})();
