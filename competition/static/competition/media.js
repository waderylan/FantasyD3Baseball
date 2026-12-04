/* Capture image errors, including cached failures that predate this deferred script. */
(() => {
  const revealInitials = image => {
    if (image.matches('.identity__media img')) image.remove();
  };
  document.addEventListener('error', event => {
    if (event.target instanceof HTMLImageElement) revealInitials(event.target);
  }, true);
  document.addEventListener('load', event => {
    if (event.target instanceof HTMLImageElement && event.target.matches('.identity__media img')) event.target.classList.add('is-loaded');
  }, true);
  document.querySelectorAll('.identity__media img').forEach(image => {
    if (image.complete && image.naturalWidth === 0) revealInitials(image);
    else if (image.complete) image.classList.add('is-loaded');
  });
})();
