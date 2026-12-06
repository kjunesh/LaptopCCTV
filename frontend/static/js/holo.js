/* Holographic HUD interaction layer.
 *
 * Adds pointer parallax to the ambient backdrop and a soft 3D tilt to the
 * display surfaces.  Everything is progressive enhancement: with reduced
 * motion, a coarse pointer or no JavaScript the interface stays fully usable.
 */
(function () {
  "use strict";

  var reduceMotion = window.matchMedia("(prefers-reduced-motion: reduce)");
  var finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
  var root = document.documentElement;

  var tiltSelector =
    ".stat-card, .metric-card, .event-card, .auth-card, .error-card";
  var MAX_TILT = 3.4;
  var active = null;
  var lastEvent = null;
  var frame = 0;
  var parallaxFrame = 0;
  var pointerX = 0;
  var pointerY = 0;

  function clamp(value, min, max) {
    return Math.max(min, Math.min(max, value));
  }

  function resetTilt(element) {
    if (!element) return;
    element.classList.remove("is-tilting");
    element.style.setProperty("--tilt-x", "0deg");
    element.style.setProperty("--tilt-y", "0deg");
  }

  function applyParallax() {
    parallaxFrame = 0;
    root.style.setProperty("--pointer-x", pointerX.toFixed(3));
    root.style.setProperty("--pointer-y", pointerY.toFixed(3));
  }

  function updateTilt() {
    frame = 0;
    if (!active || !lastEvent) return;
    if (active.matches(":focus-within")) {
      resetTilt(active);
      return;
    }
    var rect = active.getBoundingClientRect();
    if (!rect.width || !rect.height) return;
    var relativeX = (lastEvent.clientX - rect.left) / rect.width - 0.5;
    var relativeY = (lastEvent.clientY - rect.top) / rect.height - 0.5;
    var tiltY = clamp(relativeX, -1, 1) * MAX_TILT;
    var tiltX = clamp(relativeY, -1, 1) * -MAX_TILT;
    active.style.setProperty("--tilt-x", tiltX.toFixed(2) + "deg");
    active.style.setProperty("--tilt-y", tiltY.toFixed(2) + "deg");
    active.classList.add("is-tilting");
  }

  function onPointerMove(event) {
    var target = event.target;
    if (!(target instanceof Element)) return;

    pointerX = (event.clientX / window.innerWidth - 0.5) * 2;
    pointerY = (event.clientY / window.innerHeight - 0.5) * 2;
    if (!parallaxFrame) {
      parallaxFrame = window.requestAnimationFrame(applyParallax);
    }

    if (!finePointer.matches || reduceMotion.matches) return;

    var surface = target.closest(tiltSelector);
    if (surface !== active) {
      resetTilt(active);
      active = surface;
    }
    if (!active) return;

    lastEvent = event;
    if (!frame) {
      frame = window.requestAnimationFrame(updateTilt);
    }
  }

  function clearActive() {
    resetTilt(active);
    active = null;
    lastEvent = null;
  }

  function syncPreference() {
    if (reduceMotion.matches || !finePointer.matches) clearActive();
  }

  window.addEventListener("pointermove", onPointerMove, { passive: true });
  window.addEventListener("pointerleave", clearActive, { passive: true });
  window.addEventListener("blur", clearActive);
  document.addEventListener("focusin", function (event) {
    if (active && active.contains(event.target)) resetTilt(active);
  });

  if (typeof reduceMotion.addEventListener === "function") {
    reduceMotion.addEventListener("change", syncPreference);
    finePointer.addEventListener("change", syncPreference);
  }
})();
