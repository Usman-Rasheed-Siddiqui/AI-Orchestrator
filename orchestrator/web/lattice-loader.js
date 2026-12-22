/*
 * Plain JavaScript port of LatticeLoader from React Bits (reactbits.dev),
 * 3x3 "orbit" pattern only.
 * Copyright (c) 2026 David Haz. MIT + Commons Clause License Condition v1.0.
 * Full terms: https://github.com/DavidHDev/react-bits/blob/main/LICENSE.md
 * Used as part of this application; do not sell or redistribute it on its own.
 */
function createLatticeLoader(label) {
  const ORBIT = [0, 1, 2, 7, null, 3, 6, 5, 4];
  const MARKS = { done: [2, 3, 5, 7], error: [0, 2, 4, 6, 8] };
  const STEP = 90 * 1.2;
  const CYCLE = 8 * STEP;

  const el = document.createElement('span');
  el.className = 'll';
  el.setAttribute('role', 'status');
  el.dataset.status = 'working';
  el.innerHTML =
    '<span class="ll-stack" aria-hidden="true"><span class="ll-grid ll-run"></span><span class="ll-grid ll-mark"></span></span>' +
    '<span class="ll-text"></span><span class="ll-time" aria-hidden="true">0.0s</span>';
  el.style.setProperty('--cycle', `${CYCLE}ms`);

  const [run, mark] = el.querySelectorAll('.ll-grid');
  const text = el.querySelector('.ll-text');
  const time = el.querySelector('.ll-time');
  ORBIT.forEach((unit) => {
    const cell = document.createElement('i');
    if (unit === null) cell.className = 'hole';
    else cell.style.animationDelay = `${unit * STEP - CYCLE * 2}ms`;
    run.append(cell);
    mark.append(document.createElement('i'));
  });
  text.textContent = label;

  let tenths = 0;
  const timer = setInterval(() => {
    if (el.dataset.status !== 'working') return; // paused time is not counted
    tenths += 1;
    time.textContent = `${(tenths / 10).toFixed(1)}s`;
  }, 100);

  function finish(status, finalLabel) {
    clearInterval(timer);
    el.dataset.status = status;
    text.textContent = finalLabel;
    el.style.setProperty('--mark', status === 'done' ? '#22c55e' : '#ef4444');
    [...mark.children].forEach((cell, i) => cell.classList.toggle('on', MARKS[status].includes(i)));
  }

  return {
    el,
    done: () => finish('done', 'Done in'),
    error: () => finish('error', 'Stopped after'),
    pause: (paused) => { el.dataset.status = paused ? 'paused' : 'working'; },
  };
}
