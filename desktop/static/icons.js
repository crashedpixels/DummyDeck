// Line icons for pads. A pad keeps its emoji (the phone app and older versions understand it too);
// the ones below are drawn as line icons in the pad's colour, any other emoji or text shows as it is.
(() => {
const SPK = '<path d="M4 9v6h4l5 4V5L8 9z"/>', FACE = '<circle cx="12" cy="12" r="9"/>';
const ICONS = [
  // [name, emoji (the first one is used by the picker), drawing on 24 x 24]
  ["Microphone", "🎙️🎤", '<rect x="9" y="3" width="6" height="11" rx="3"/><path d="M5 11a7 7 0 0 0 14 0M12 18v3"/>'],
  ["Mute sound", "🔇", SPK + '<path d="M17 10l4 4M21 10l-4 4"/>'],
  ["Volume down", "🔉🔈", SPK + '<path d="M17 12h4"/>'],
  ["Volume up", "🔊", SPK + '<path d="M16.500 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12"/>'],
  ["Play or pause", "⏯️▶️", '<path d="M4 5l9 7-9 7zM17 5v14M21 5v14"/>'],
  ["Stop", "⏹️", '<rect x="6" y="6" width="12" height="12" rx="1.500"/>'],
  ["Previous", "⏮️", '<path d="M19 5l-9 7 9 7zM5 5v14"/>'],
  ["Next", "⏭️", '<path d="M5 5l9 7-9 7zM19 5v14"/>'],
  ["Music", "🎵🎶", '<path d="M9 18V6l10-2v12"/><circle cx="6.500" cy="18" r="2.500"/><circle cx="16.500" cy="16" r="2.500"/>'],
  ["Headphones", "🎧", '<path d="M4 15v-3a8 8 0 0 1 16 0v3"/><rect x="3" y="14" width="4" height="6" rx="1.500"/><rect x="17" y="14" width="4" height="6" rx="1.500"/>'],
  ["Controller", "🎮🕹️", '<path d="M7 7h10a5 5 0 0 1 5 6l-1 4a2.500 2.500 0 0 1-4.500 1L15 16H9l-1.500 2A2.500 2.500 0 0 1 3 17l-1-4a5 5 0 0 1 5-6zM8 9.500v4M6 11.500h4M16 10.500v.01M18 12.500v.01"/>'],
  ["Record", "⏺️", '<circle cx="12" cy="12" r="8.500"/><circle cx="12" cy="12" r="3.500" fill="currentColor"/>'],
  ["Go live", "🔴📡", '<circle cx="12" cy="12" r="2.500" fill="currentColor"/><path d="M8 8a5.700 5.700 0 0 0 0 8M16 8a5.700 5.700 0 0 1 0 8M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14"/>'],
  ["Video camera", "🎥📹", '<rect x="3" y="7" width="13" height="10" rx="2"/><path d="M16 11l5-3v8l-5-3"/>'],
  ["Photo camera", "📷📸", '<path d="M4 8h3.500L9 5.500h6L16.500 8H20v11H4z"/><circle cx="12" cy="13" r="3.500"/>'],
  ["Scene", "🎬", '<rect x="3" y="9" width="18" height="11" rx="1.500"/><path d="M3 9l17-4M8 7.800l2-3M14 6.400l2-3"/>'],
  ["Screen", "📺🖥️", '<rect x="3" y="4" width="18" height="13" rx="2"/><path d="M8 21h8M12 17v4"/>'],
  ["Clip", "✂️", '<circle cx="6" cy="6.500" r="2.500"/><circle cx="6" cy="17.500" r="2.500"/><path d="M8.200 8L20 17M8.200 16L20 7"/>'],
  ["Break", "☕", '<path d="M5 9h12v6a5 5 0 0 1-5 5h-2a5 5 0 0 1-5-5zM17 10h1.500a2.500 2.500 0 0 1 0 5H17M9 3v3M13 3v3"/>'],
  ["At the desk", "🧑‍💻💻", '<rect x="5" y="5" width="14" height="10" rx="1.500"/><path d="M2.500 19h19M10 10l-1.500 0M15.500 10H14"/>'],
  ["Chat", "💬🗨️", '<path d="M4 5h16v11H10l-5 4v-4H4z"/>'],
  ["Avatar", "🎭", '<path d="M4 5c5 2 11 2 16 0v7c0 5-4 8-8 9-4-1-8-4-8-9zM8 11h2M14 11h2M9 15c2 1.500 4 1.500 6 0"/>'],
  ["Angry", "😠😡", FACE + '<path d="M7.500 8.500l3 1.500M16.500 8.500l-3 1.500M9 11.500v.01M15 11.500v.01M8.500 16.500c2-2 5-2 7 0"/>'],
  ["Shocked", "😱😮", FACE + '<path d="M9 9v1M15 9v1"/><circle cx="12" cy="15.500" r="2"/>'],
  ["Smirk", "😏😀😄🙂😊", FACE + '<path d="M9 9.500v.01M15 9.500v.01M8.500 14.500c2.500 2 5 2 7-1"/>'],
  ["Wave", "👋", '<path d="M8 12V6.500a1.500 1.500 0 0 1 3 0V11V4.500a1.500 1.500 0 0 1 3 0V11V6a1.500 1.500 0 0 1 3 0v8a6.500 6.500 0 0 1-12 3.500L3.500 14a1.500 1.500 0 0 1 2.500-1.500L8 15z"/>'],
  ["Nod", "👍", '<path d="M8 11l4-8a2.500 2.500 0 0 1 2.500 2.500V9H19a2 2 0 0 1 2 2.300l-1 7A2 2 0 0 1 18 20H8zM8 11H4v9h4"/>'],
  ["Shake head", "🙅", FACE + '<path d="M5.700 5.700l12.600 12.600"/>'],
  ["Laugh", "😂🤣", FACE + '<path d="M7.500 10c.500-1.500 2-1.500 2.500 0M14 10c.500-1.500 2-1.500 2.500 0M7.500 14h9a4.500 4 0 0 1-9 0z"/>'],
  ["Dizzy", "🌀😵", '<path d="M12 12a1.500 1.500 0 0 1 3 0a3.500 3.500 0 0 1-7 0a5.500 5.500 0 0 1 11 0a7.500 7.500 0 0 1-15 0a9 9 0 0 1 4-7.500"/>'],
  ["Sparkle", "✨", '<path d="M10 4l1.800 5.200L17 11l-5.200 1.800L10 18l-1.800-5.200L3 11l5.200-1.800zM18.500 3v4M16.500 5h4M18.500 16v4M16.500 18h4"/>'],
  ["Hit", "🔨", '<path d="M13 8L4 17l3 3 9-9M10.500 5.500L15 4l5 5-2.500 3z"/>'],
  ["Clear", "🧽🧹", '<path d="M9 20l-5-5L14 5l6 6-9 9zM9 10l6 6M7 20h13"/>'],
  ["Center", "🎯", '<circle cx="12" cy="12" r="7"/><circle cx="12" cy="12" r="2"/><path d="M12 2.500V7M12 17v4.500M2.500 12H7M17 12h4.500"/>'],
  ["Throw", "🍅", '<circle cx="15" cy="13" r="6"/><path d="M15 7c0-2 1-3 2.500-3.500M2.500 9H7M2 13h4M3.500 17H8"/>'],
  ["Light", "💡", '<path d="M9 18h6M10 21h4M12 3a6 6 0 0 0-3.500 11V15h7v-1A6 6 0 0 0 12 3z"/>'],
  ["Sun", "☀️🔆", '<circle cx="12" cy="12" r="4"/><path d="M12 2.500v2.500M12 19v2.500M2.500 12H5M19 12h2.500M5.300 5.300L7 7M17 17l1.700 1.700M18.700 5.300L17 7M7 17l-1.700 1.700"/>'],
  ["Moon", "🌙", '<path d="M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10z"/>'],
  ["Home", "🏠", '<path d="M4 11l8-7 8 7v9H4zM10 20v-5h4v5"/>'],
  ["Folder", "📁📂", '<path d="M3 6h6l2 2h10v11H3z"/>'],
  ["Back", "⬅️", '<path d="M20 12H4M10 6l-6 6 6 6"/>'],
  ["Forward", "➡️", '<path d="M4 12h16M14 6l6 6-6 6"/>'],
  ["Timer", "⏱️⏰⏲️", '<circle cx="12" cy="13.500" r="7.500"/><path d="M12 9.500v4l2.500 1.500M9.500 2.500h5"/>'],
  ["Heart", "❤️♥️💓", '<path d="M12 20S4 15 4 9.500A4.300 4.300 0 0 1 12 7a4.300 4.300 0 0 1 8 2.500C20 15 12 20 12 20z"/>'],
  ["Star", "⭐🌟", '<path d="M12 3.500l2.600 5.400 5.900.800-4.300 4.100 1 5.900L12 16.900l-5.200 2.800 1-5.900L3.500 9.700l5.900-.800z"/>'],
  ["Bolt", "⚡", '<path d="M13 3L5 14h6l-1 7 8-11h-6z"/>'],
  ["Launch", "🚀", '<path d="M9 15c0-6 4-11 11-11 0 7-5 11-11 11zM9 15l-3-3 3-4M9 15l3 3 4-3M4 20c0-2 1-3.500 3-4M15 9v.01"/>'],
  ["Link", "🔗🌐", '<circle cx="12" cy="12" r="9"/><path d="M3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18"/>'],
  ["Power", "🔌⏻", '<path d="M12 3v9M7 6.500a8 8 0 1 0 10 0"/>'],
  ["Lock", "🔒", '<rect x="5" y="11" width="14" height="9" rx="2"/><path d="M8 11V8a4 4 0 0 1 8 0v3"/>'],
  ["Background", "🎨🖼️", '<rect x="3" y="5" width="18" height="14" rx="1.500"/><path d="M3 16l5-5 5 5 3-3 5 4"/><circle cx="16" cy="9" r="1.300"/>'],
];
const plain = (s) => String(s || "").replace(/\uFE0F/g, "").trim();
const split = typeof Intl !== "undefined" && Intl.Segmenter ? (s) => [...new Intl.Segmenter().segment(s)].map((x) => x.segment) : (s) => [...s];
const byEmoji = {};
const list = ICONS.map(([name, emoji, draw]) => {
  const all = split(emoji); for (const e of all) byEmoji[plain(e)] = draw;
  return { name, emoji: all[0] };
});
window.PadIcons = {
  list,
  all: () => ICONS.map(([, emoji, draw]) => ({ emoji: split(emoji).map(plain).join(" "), draw })),      // for tools/build_android_icons.js
  has: (icon) => plain(icon) in byEmoji,
  html: (icon) => { const d = byEmoji[plain(icon)]; return d ? `<svg class="line" viewBox="0 0 24 24" aria-hidden="true">${d}</svg>` : ""; },
};
})();
