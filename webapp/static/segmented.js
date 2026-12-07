"use strict";

// The sliding pill of every .segmented control, moving like an iOS switch: it
// springs to the chosen segment, stretches while it travels, and can be dragged.
//
// It only watches the page, so any control built from radio labels or from
// buttons marked "on" gets it. Some controls are rebuilt on every change, so
// the pill's position is remembered by the control's id or radio name.
(function () {
  const STIFFNESS = 420;
  const DAMPING = 28; // a little under critical, so it overshoots slightly
  const still = window.matchMedia("(prefers-reduced-motion: reduce)");
  const pills = new Map(); // key -> pill
  const watched = new WeakSet();
  let drag = null;
  let frame = 0;
  let before = 0;

  // Segments that are hidden take no part.
  const itemsOf = (control) => Array.from(control.querySelectorAll(":scope > label > span, :scope > button"))
    .filter((item) => item.offsetWidth);
  const selectedOf = (control) => control.querySelector(":scope > input:checked + span, :scope > label > input:checked + span, :scope > button.on");

  function keyOf(control) {
    const radio = control.querySelector("input[type=radio]");
    return control.id || (radio && "radio:" + radio.name) || control;
  }

  // Where an item sits, measured from the inside edge of the control.
  function place(control, item) {
    const outer = control.getBoundingClientRect();
    const inner = item.getBoundingClientRect();
    return { x: inner.left - outer.left, w: inner.width };
  }

  function draw(pill) {
    const speed = still.matches ? 0 : pill.vx;
    const stretch = Math.min(Math.abs(speed) * 0.028, pill.w * 0.32);
    // The trailing edge lags behind, and neither edge leaves the track.
    let left = pill.x - (speed > 0 ? stretch : 0);
    let right = pill.x + pill.w + (speed < 0 ? stretch : 0);
    left = Math.max(left, 1);
    right = Math.min(right, pill.control.clientWidth - 1);
    pill.thumb.style.transform = "translateX(" + left + "px) scaleY(" + (1 - Math.min(stretch / 220, 0.1)) + ")";
    pill.thumb.style.width = Math.max(0, right - left) + "px";
  }

  function tick(now) {
    const step = Math.min((now - before) / 1000, 1 / 30);
    before = now;
    let moving = false;
    pills.forEach((pill) => {
      if (!pill.moving) return;
      // Small slices keep the spring steady when a frame arrives late.
      for (let part = 0; part < 4; part++) {
        pill.vx += (STIFFNESS * (pill.to.x - pill.x) - DAMPING * pill.vx) * step / 4;
        pill.vw += (STIFFNESS * (pill.to.w - pill.w) - DAMPING * pill.vw) * step / 4;
        pill.x += pill.vx * step / 4;
        pill.w += pill.vw * step / 4;
      }
      if (Math.abs(pill.to.x - pill.x) + Math.abs(pill.to.w - pill.w) < 0.3 &&
          Math.abs(pill.vx) + Math.abs(pill.vw) < 6) {
        Object.assign(pill, { x: pill.to.x, w: pill.to.w, vx: 0, vw: 0, moving: false });
      }
      moving = moving || pill.moving;
      draw(pill);
    });
    frame = moving ? requestAnimationFrame(tick) : 0;
  }

  function moveTo(pill, to) {
    pill.to = to;
    if (still.matches) Object.assign(pill, { x: to.x, w: to.w, vx: 0, vw: 0, moving: false });
    else pill.moving = true;
    draw(pill);
    if (pill.moving && !frame) {
      before = performance.now();
      frame = requestAnimationFrame(tick);
    }
  }

  function update(control) {
    const key = keyOf(control);
    let pill = pills.get(key);
    const item = selectedOf(control);
    if (!control.offsetWidth || !item) {
      if (pill) pill.shown = false;
      return;
    }
    const to = place(control, item);
    if (!pill) {
      pill = { thumb: document.createElement("i"), shown: false, vx: 0, vw: 0 };
      pill.thumb.className = "thumb";
      pill.thumb.setAttribute("aria-hidden", "true");
      pills.set(key, pill);
    }
    pill.control = control;
    if (pill.thumb.parentNode !== control) {
      control.prepend(pill.thumb);
      control.classList.add("has-thumb");
      if (pill.shown) draw(pill);
    }
    if (drag && drag.pill === pill) return;
    if (!pill.shown) {
      // Appearing for the first time, or again after being hidden: no travel.
      Object.assign(pill, { x: to.x, w: to.w, vx: 0, vw: 0, to, moving: false, shown: true });
      draw(pill);
    } else if (Math.abs(to.x - pill.to.x) > 0.5 || Math.abs(to.w - pill.to.w) > 0.5) {
      moveTo(pill, to);
    }
  }

  const sizes = new ResizeObserver((entries) => entries.forEach((entry) => {
    if (entry.target.isConnected) update(entry.target);
  }));

  function updateAll() {
    document.querySelectorAll(".segmented").forEach((control) => {
      if (!watched.has(control)) {
        watched.add(control);
        sizes.observe(control);
      }
      update(control);
    });
  }

  new MutationObserver(updateAll).observe(document.body, {
    subtree: true, childList: true, attributes: true, attributeFilter: ["class", "hidden"],
  });
  document.addEventListener("change", updateAll);

  /* --- press and drag --------------------------------------------- */
  // The pill is marked while held, so it can lift until it lands.
  function release(control) {
    setTimeout(() => {
      const pill = pills.get(keyOf(control));
      if (pill) pill.thumb.classList.remove("held");
      itemsOf(control).forEach((item) => item.classList.remove("under"));
    }, 170);
  }

  document.addEventListener("pointerdown", (event) => {
    const control = event.target.closest(".segmented");
    if (!control || event.button !== 0) return;
    const pill = pills.get(keyOf(control));
    if (!pill) return;
    pill.thumb.classList.add("held");
    const chosen = selectedOf(control);
    const onPill = chosen && (chosen === event.target.closest("span, button") ||
      chosen.parentNode === event.target.closest("label"));
    drag = { control, pill, from: event.clientX, x: pill.x, onPill, moved: false };
  });

  function nearest(control, centre) {
    const distance = (item) => {
      const at = place(control, item);
      return Math.abs(at.x + at.w / 2 - centre);
    };
    return itemsOf(control).sort((a, b) => distance(a) - distance(b))[0];
  }

  window.addEventListener("pointermove", (event) => {
    if (!drag || !drag.onPill) return;
    const by = event.clientX - drag.from;
    if (!drag.moved && Math.abs(by) < 4) return;
    drag.moved = true;
    const spots = itemsOf(drag.control).map((item) => place(drag.control, item));
    const low = spots[0].x;
    const high = spots[spots.length - 1].x + spots[spots.length - 1].w;
    const x = Math.min(Math.max(drag.x + by, low), high - drag.pill.w);
    const target = nearest(drag.control, x + drag.pill.w / 2);
    // The label under the pill is the one to read against its colour.
    drag.control.classList.add("dragging");
    itemsOf(drag.control).forEach((item) => item.classList.toggle("under", item === target));
    moveTo(drag.pill, { x, w: place(drag.control, target).w });
  });

  function drop(cancelled) {
    if (!drag) return;
    const { control, pill, moved } = drag;
    drag = null;
    control.classList.remove("dragging");
    release(control);
    if (!moved) return;
    const item = nearest(control, pill.x + pill.w / 2);
    if (!cancelled && item !== selectedOf(control)) (item.closest("label") || item).click();
    updateAll(); // settles the pill on whatever is now selected
  }
  window.addEventListener("pointerup", () => drop(false));
  window.addEventListener("pointercancel", () => drop(true));

  updateAll();
})();
