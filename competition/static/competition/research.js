(() => {
  'use strict';
  const ns = 'http://www.w3.org/2000/svg';
  const node = (tag, attrs, text) => {
    const element = document.createElementNS(ns, tag);
    Object.entries(attrs || {}).forEach(([key, value]) => element.setAttribute(key, value));
    if (text !== undefined) element.textContent = text;
    return element;
  };
  document.querySelectorAll('[data-stat-chart]').forEach(container => {
    const source = document.getElementById(container.dataset.chartData);
    if (!source) return;
    let rows;
    try { rows = JSON.parse(source.textContent); } catch { return; }
    const valid = rows.filter(row => row.value !== null && Number.isFinite(Number(row.value)));
    const svg = container.querySelector('svg');
    const readout = container.querySelector('[data-chart-readout]');
    if (!valid.length) { readout.textContent = 'This metric needs additional published statistics.'; return; }
    const title = svg.getAttribute('aria-label') || 'Player statistics';
    let drawnWidth = 0;
    const draw = () => {
      const width = Math.max(280, Math.round(container.clientWidth));
      if (width === drawnWidth) return;
      drawnWidth = width;
      const right = width - 18;
      svg.setAttribute('viewBox', `0 0 ${width} 240`);
      svg.replaceChildren(node('title', {}, title));
      let low = Math.min(...valid.map(row => Number(row.value)));
      let high = Math.max(...valid.map(row => Number(row.value)));
      if (low === high) {
        const original = low;
        const padding = Math.max(0.05, Math.abs(original) * 0.1);
        low = original < 0 ? original - padding : Math.max(0, original - padding);
        high = original + padding;
      }
      const x = index => 58 + index / Math.max(1, rows.length - 1) * (right - 58);
      const y = value => 194 - (Number(value) - low) / (high - low) * 164;
      for (let index = 0; index <= 4; index += 1) {
        const value = low + (high - low) * index / 4;
        svg.append(node('line', {x1: 58, x2: right, y1: y(value), y2: y(value), class: 'stat-grid'}));
        svg.append(node('text', {x: 48, y: y(value) + 4, 'text-anchor': 'end'}, value.toFixed(2)));
      }
      let path = '';
      let connected = false;
      rows.forEach((row, index) => {
        if (row.value === null || !Number.isFinite(Number(row.value))) { connected = false; return; }
        path += `${connected ? 'L' : 'M'}${x(index)},${y(row.value)} `;
        connected = true;
      });
      svg.append(node('path', {d: path, class: 'stat-line'}));
      rows.forEach((row, index) => {
        if (row.value === null || !Number.isFinite(Number(row.value))) return;
        const display = row.display_value ?? Number(row.value).toFixed(3);
        const label = row.date ? `${row.date}, game ${row.game_number}: ${display} (${row.games} appearances)` : `${row.label}: ${display}`;
        const href = row.game_id ? `/college-games/${Number(row.game_id)}/` : row.player_id ? `/players/${Number(row.player_id)}/` : null;
        const link = href ? node('a', {href, 'aria-label': label}) : node('g', {tabindex: '0', 'aria-label': label});
        link.append(node('circle', {cx: x(index), cy: y(row.value), r: 4, class: 'stat-point'}));
        link.append(node('title', {}, label));
        link.addEventListener('focus', () => { readout.textContent = label; });
        link.addEventListener('pointerenter', () => { readout.textContent = label; });
        svg.append(link);
      });
      const dateLabel = row => row.date ? width < 480 ? row.date.slice(5) : row.date : row.label;
      svg.append(node('text', {x: 58, y: 224}, dateLabel(rows[0])));
      svg.append(node('text', {x: right, y: 224, 'text-anchor': 'end'}, dateLabel(rows[rows.length - 1])));
    };
    draw();
    if ('ResizeObserver' in window) new ResizeObserver(draw).observe(container);
  });
  document.querySelectorAll('[data-player-comparison]').forEach(form => {
    const boxes = [...form.querySelectorAll('input[type=checkbox]')];
    const status = form.querySelector('[data-comparison-count]');
    boxes.forEach(box => box.addEventListener('change', () => {
      const checked = boxes.filter(item => item.checked).length;
      if (checked > 4) box.checked = false;
      const count = boxes.filter(item => item.checked).length;
      status.textContent = count ? `${count} selected` : 'Choose up to four players.';
    }));
  });
  document.querySelectorAll('.research-search select[name=kind]').forEach(select => {
    select.addEventListener('change', () => {
      const metric = select.form.querySelector('[name=metric]');
      if (metric) metric.remove();
      select.form.querySelectorAll('[name=columns]').forEach(input => input.remove());
      const inactive = select.value === 'pitching' ? ['min_ops', 'min_slg'] : ['max_whip', 'min_k_bb', 'max_era'];
      inactive.forEach(name => select.form.querySelectorAll(`[name=${name}]`).forEach(input => input.remove()));
      select.form.requestSubmit();
    });
  });
})();
