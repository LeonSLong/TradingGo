/* 图标：全部是内联 SVG（不联网、不依赖图标库）。
   HTML 里写 <i data-icon="star"></i>，页面加载时自动填进去。
   想加图标：在 ICONS 里加一条 name: '路径内容' 就行。 */

const ICON_PATHS = {
  palette:  '<circle cx="12" cy="12" r="9"/><circle cx="9" cy="9.5" r="1.2" fill="currentColor" stroke="none"/><circle cx="14.6" cy="8.6" r="1.2" fill="currentColor" stroke="none"/><circle cx="8.2" cy="14.4" r="1.2" fill="currentColor" stroke="none"/>',
  gear:     '<circle cx="12" cy="12" r="3"/><path d="M19.4 15a1.6 1.6 0 0 0 .3 1.8l.1.1a2 2 0 1 1-2.8 2.8l-.1-.1a1.6 1.6 0 0 0-1.8-.3 1.6 1.6 0 0 0-1 1.5V21a2 2 0 1 1-4 0v-.1a1.6 1.6 0 0 0-1-1.5 1.6 1.6 0 0 0-1.8.3l-.1.1a2 2 0 1 1-2.8-2.8l.1-.1a1.6 1.6 0 0 0 .3-1.8 1.6 1.6 0 0 0-1.5-1H3a2 2 0 1 1 0-4h.1a1.6 1.6 0 0 0 1.5-1 1.6 1.6 0 0 0-.3-1.8l-.1-.1a2 2 0 1 1 2.8-2.8l.1.1a1.6 1.6 0 0 0 1.8.3H9a1.6 1.6 0 0 0 1-1.5V3a2 2 0 1 1 4 0v.1a1.6 1.6 0 0 0 1 1.5 1.6 1.6 0 0 0 1.8-.3l.1-.1a2 2 0 1 1 2.8 2.8l-.1.1a1.6 1.6 0 0 0-.3 1.8V9a1.6 1.6 0 0 0 1.5 1H21a2 2 0 1 1 0 4h-.1a1.6 1.6 0 0 0-1.5 1z"/>',
  bell:     '<path d="M18 8a6 6 0 1 0-12 0c0 6-2 7-2 7h16s-2-1-2-7"/><path d="M10.4 20a2 2 0 0 0 3.2 0"/>',
  'chevron-down': '<path d="M6 9l6 6 6-6"/>',
  'chevron-right': '<path d="M9 6l6 6-6 6"/>',
  'chevron-left': '<path d="M15 6l-6 6 6 6"/>',
  star:     '<path d="M12 3.6l2.6 5.3 5.9.9-4.3 4.1 1 5.8-5.2-2.7-5.2 2.7 1-5.8L3.5 9.8l5.9-.9z"/>',
  compare:  '<path d="M4 8h13"/><path d="M14 5l3 3-3 3"/><path d="M20 16H7"/><path d="M10 13l-3 3 3 3"/>',
  refresh:  '<path d="M20 11a8 8 0 1 0-.7 4"/><path d="M20 5v6h-6"/>',
  undo:     '<path d="M9 7L4.5 11.5 9 16"/><path d="M4.5 11.5H14a5.5 5.5 0 0 1 0 11h-3"/>',
  replay:   '<path d="M3.5 12a8.5 8.5 0 1 0 2.6-6.1"/><path d="M3 4.5V10h5.5"/><path d="M12 8v4l3 2"/>',
  indicator:'<path d="M4 19V5"/><path d="M4 19h16"/><path d="M7 15l3.5-4 3.5 2.5L20 7"/>',
  strategy: '<circle cx="12" cy="12" r="8.5"/><path d="M10 8.6l6 3.4-6 3.4z"/>',
  advanced: '<path d="M12 3.5l8 4.2-8 4.2-8-4.2 8-4.2z"/><path d="M4 12.2l8 4.2 8-4.2"/><path d="M4 16.6l8 4.2 8-4.2"/>',
  arena:    '<rect x="4" y="4" width="7" height="7" rx="1"/><rect x="13" y="4" width="7" height="7" rx="1"/><rect x="4" y="13" width="7" height="7" rx="1"/><rect x="13" y="13" width="7" height="7" rx="1"/>',
  layout:   '<rect x="3.5" y="4.5" width="17" height="15" rx="2"/><path d="M10.5 4.5v15"/>',
  sliders:  '<path d="M4 7h9"/><path d="M17 7h3"/><path d="M4 12h4"/><path d="M12 12h8"/><path d="M4 17h11"/><path d="M19 17h1"/><circle cx="15" cy="7" r="2"/><circle cx="10" cy="12" r="2"/><circle cx="17" cy="17" r="2"/>',
  fullscreen:'<path d="M4 9V5.5A1.5 1.5 0 0 1 5.5 4H9"/><path d="M20 9V5.5A1.5 1.5 0 0 0 18.5 4H15"/><path d="M4 15v3.5A1.5 1.5 0 0 0 5.5 20H9"/><path d="M20 15v3.5a1.5 1.5 0 0 1-1.5 1.5H15"/>',
  cursor:   '<path d="M6 3.8l11.5 7.4-5.2.7 3 5.4-2 1.1-3-5.4-3.6 3.4z"/>',
  trend:    '<path d="M4.5 18.5L19.5 5.5"/><circle cx="4.5" cy="18.5" r="1.6"/><circle cx="19.5" cy="5.5" r="1.6"/>',
  channel:  '<path d="M4 16.5L18.5 4"/><path d="M8.5 20L21 9.5"/>',
  fib:      '<path d="M4 6h16"/><path d="M4 10.5h16"/><path d="M4 15h16"/><path d="M4 19.5h16"/>',
  shape:    '<rect x="4.5" y="6.5" width="15" height="11" rx="1.5"/>',
  brush:    '<path d="M4.5 19.5l3.2-.6 10-10a2 2 0 0 0-2.8-2.8l-10 10z"/><path d="M4.5 19.5l1.6-3.2"/>',
  text:     '<path d="M5 6.5V5h14v1.5"/><path d="M12 5v14"/><path d="M9 19h6"/>',
  measure:  '<rect x="3" y="8" width="18" height="8" rx="1.5"/><path d="M7 8v3"/><path d="M11 8v4"/><path d="M15 8v3"/><path d="M19 8v4"/>',
  pattern:  '<path d="M3.5 18l4-6 3 3 3.5-7 3 4 3.5-2"/><circle cx="7.5" cy="12" r="1.2"/><circle cx="14" cy="8" r="1.2"/>',
  search:   '<circle cx="11" cy="11" r="6.5"/><path d="M20 20l-4.2-4.2"/>',
  magnet:   '<path d="M6 4v7a6 6 0 0 0 12 0V4"/><path d="M6 9h3"/><path d="M15 9h3"/><path d="M6 4h3v5"/><path d="M15 4h3v5"/>',
  eye:      '<path d="M2.5 12S6 5.5 12 5.5 21.5 12 21.5 12 18 18.5 12 18.5 2.5 12 2.5 12z"/><circle cx="12" cy="12" r="2.8"/>',
  layers:   '<path d="M12 3.5l8.5 4.4-8.5 4.4-8.5-4.4z"/><path d="M3.5 12.4l8.5 4.4 8.5-4.4"/>',
  collapse: '<path d="M15 5l-7 7 7 7"/><path d="M18.5 4v16"/>',
  monitor:  '<rect x="3" y="4.5" width="18" height="12" rx="2"/><path d="M9 20h6"/><path d="M12 16.5V20"/>',
  list:     '<path d="M8 6.5h12"/><path d="M8 12h12"/><path d="M8 17.5h12"/><circle cx="4.5" cy="6.5" r="1" fill="currentColor" stroke="none"/><circle cx="4.5" cy="12" r="1" fill="currentColor" stroke="none"/><circle cx="4.5" cy="17.5" r="1" fill="currentColor" stroke="none"/>',
  quote:    '<path d="M4 19V9"/><path d="M9.3 19V4.5"/><path d="M14.7 19v-7"/><path d="M20 19v-4"/>',
  research: '<path d="M4 5.5A1.5 1.5 0 0 1 5.5 4H10a2 2 0 0 1 2 2v13a2 2 0 0 0-2-2H5.5A1.5 1.5 0 0 1 4 15.5z"/><path d="M20 5.5A1.5 1.5 0 0 0 18.5 4H14a2 2 0 0 0-2 2v13a2 2 0 0 1 2-2h4.5a1.5 1.5 0 0 0 1.5-1.5z"/>',
  news:     '<rect x="4" y="4.5" width="13" height="15" rx="2"/><path d="M7 8h7"/><path d="M7 11.5h7"/><path d="M7 15h4"/><path d="M17 8h2.5a.5.5 0 0 1 .5.5v9a2 2 0 0 1-2 2H7"/>',
  rank:     '<path d="M8 4h8v4a4 4 0 0 1-8 0z"/><path d="M8 5H5.5v1.5A3.5 3.5 0 0 0 9 10"/><path d="M16 5h2.5v1.5A3.5 3.5 0 0 1 15 10"/><path d="M12 12v4"/><path d="M8.5 20h7"/><path d="M10 16.5h4l.8 3.5H9.2z"/>',
  ai:       '<path d="M12 3.5l1.7 4.3 4.3 1.7-4.3 1.7L12 15.5l-1.7-4.3L6 9.5l4.3-1.7z"/><path d="M18.5 14.5l.8 2 2 .8-2 .8-.8 2-.8-2-2-.8 2-.8z"/>',
  flow:     '<rect x="3.5" y="4" width="6" height="5" rx="1"/><rect x="14.5" y="15" width="6" height="5" rx="1"/><path d="M9.5 6.5h5a3 3 0 0 1 3 3v5.5"/><path d="M6.5 9v4a3 3 0 0 0 3 3h5"/>',
  review:   '<rect x="5" y="4.5" width="14" height="16" rx="2"/><path d="M9 4.5V3h6v1.5"/><path d="M8.5 12.5l2.2 2.2 4.3-4.4"/>',
  alert:    '<path d="M12 4.5l8.5 15h-17z"/><path d="M12 10v4"/><circle cx="12" cy="16.8" r=".8" fill="currentColor" stroke="none"/>',
  help:     '<circle cx="12" cy="12" r="8.5"/><path d="M9.6 9.5a2.5 2.5 0 1 1 3.4 2.4c-.7.3-1 .9-1 1.6v.5"/><circle cx="12" cy="17" r=".8" fill="currentColor" stroke="none"/>',
  close:    '<path d="M6 6l12 12"/><path d="M18 6L6 18"/>',
  minus:    '<path d="M5 12h14"/>',
  plus:     '<path d="M12 5v14"/><path d="M5 12h14"/>',
};

function iconSvg(name){
  const inner = ICON_PATHS[name];
  if (!inner) return '';
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" '
       + 'stroke-linecap="round" stroke-linejoin="round">' + inner + '</svg>';
}

function paintIcons(root){
  (root || document).querySelectorAll('[data-icon]').forEach(function(el){
    if (el.dataset.painted === '1') return;
    el.innerHTML = iconSvg(el.dataset.icon);
    el.dataset.painted = '1';
  });
}