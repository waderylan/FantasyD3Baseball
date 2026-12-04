/* Capture image errors, including cached failures that predate this deferred script. */
(() => {
  const revealInitials = image => {
    if (image.matches('.identity__media img')) image.remove();
  };
  document.addEventListener('error', event => {
    if (event.target instanceof HTMLImageElement) revealInitials(event.target);
  }, true);
  document.querySelectorAll('.identity__media img').forEach(image => {
    if (image.complete && image.naturalWidth === 0) revealInitials(image);
  });
})();
