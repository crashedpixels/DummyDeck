// Writes the phone app's PadIcons.kt from desktop/static/icons.js, so both draw the same icons.
//   node tools/build_android_icons.js
const fs = require("fs"), path = require("path");
global.window = {};
require("../desktop/static/icons.js");
const num = (x) => +(+x).toFixed(3);
const attrs = (tag) => Object.fromEntries([...tag.matchAll(/([a-z]+)="([^"]*)"/g)].map((m) => [m[1], m[2]]));
function toPath(tag) {
  const a = attrs(tag), name = tag.match(/^<(\w+)/)[1];
  if (name === "path") return a.d;
  if (name === "circle") { const [x, y, r] = [+a.cx, +a.cy, +a.r]; return `M${num(x - r)} ${y}A${r} ${r} 0 1 0 ${num(x + r)} ${y}A${r} ${r} 0 1 0 ${num(x - r)} ${y}z`; }
  const [x, y, w, h, r] = [+a.x, +a.y, +a.width, +a.height, +a.rx], c = `A${r} ${r} 0 0 1`;
  return `M${num(x + r)} ${y}H${num(x + w - r)}${c} ${num(x + w)} ${num(y + r)}V${num(y + h - r)}${c} ${num(x + w - r)} ${num(y + h)}H${num(x + r)}${c} ${x} ${num(y + h - r)}V${num(y + r)}${c} ${num(x + r)} ${y}z`;
}
const lines = window.PadIcons.all().map(({ emoji, draw }) => {
  const tags = draw.match(/<[^>]+>/g);
  const q = (l) => `"${l.map(toPath).join("")}"`;
  const filled = tags.filter((t) => t.includes("fill="));
  return `    icon(${JSON.stringify(emoji)}, ${q(tags)}${filled.length ? ", " + q(filled) : ""})`;
});
fs.writeFileSync(path.join(__dirname, "../android/app/src/main/java/org/dummydeck/app/ui/components/PadIcons.kt"), `package org.dummydeck.app.ui.components

import androidx.compose.ui.graphics.Path
import androidx.compose.ui.graphics.vector.PathParser

// Written by tools/build_android_icons.js from desktop/static/icons.js.

/** A line icon on a 24 x 24 grid. [filled] is the part that is filled in as well. */
class PadIcon(stroke: String, fill: String?) {
    val stroke: Path = PathParser().parsePathString(stroke).toPath()
    val filled: Path? = fill?.let { PathParser().parsePathString(it).toPath() }
}

private val drawings: Map<String, Pair<String, String?>> = buildMap {
    fun icon(emoji: String, stroke: String, fill: String? = null) = emoji.split(" ").forEach { put(it, stroke to fill) }
${lines.join("\n")}
}
private val icons = HashMap<String, PadIcon>()

/** The line icon for an emoji, or null if it has none and shows as it is. */
fun padIcon(emoji: String): PadIcon? {
    val key = emoji.replace("\\uFE0F", "").trim()
    val (stroke, fill) = drawings[key] ?: return null
    return icons.getOrPut(key) { PadIcon(stroke, fill) }
}
`);
