package org.dummydeck.app.ui.components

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
    icon("🎙 🎤", "M12 3H12A3 3 0 0 1 15 6V11A3 3 0 0 1 12 14H12A3 3 0 0 1 9 11V6A3 3 0 0 1 12 3zM5 11a7 7 0 0 0 14 0M12 18v3")
    icon("🔇", "M4 9v6h4l5 4V5L8 9zM17 10l4 4M21 10l-4 4")
    icon("🔉 🔈", "M4 9v6h4l5 4V5L8 9zM17 12h4")
    icon("🔊", "M4 9v6h4l5 4V5L8 9zM16.500 9a4 4 0 0 1 0 6M19 6a8 8 0 0 1 0 12")
    icon("⏯ ▶", "M4 5l9 7-9 7zM17 5v14M21 5v14")
    icon("⏹", "M7.5 6H16.5A1.5 1.5 0 0 1 18 7.5V16.5A1.5 1.5 0 0 1 16.5 18H7.5A1.5 1.5 0 0 1 6 16.5V7.5A1.5 1.5 0 0 1 7.5 6z")
    icon("⏮", "M19 5l-9 7 9 7zM5 5v14")
    icon("⏭", "M5 5l9 7-9 7zM19 5v14")
    icon("🎵 🎶", "M9 18V6l10-2v12M4 18A2.5 2.5 0 1 0 9 18A2.5 2.5 0 1 0 4 18zM14 16A2.5 2.5 0 1 0 19 16A2.5 2.5 0 1 0 14 16z")
    icon("🎧", "M4 15v-3a8 8 0 0 1 16 0v3M4.5 14H5.5A1.5 1.5 0 0 1 7 15.5V18.5A1.5 1.5 0 0 1 5.5 20H4.5A1.5 1.5 0 0 1 3 18.5V15.5A1.5 1.5 0 0 1 4.5 14zM18.5 14H19.5A1.5 1.5 0 0 1 21 15.5V18.5A1.5 1.5 0 0 1 19.5 20H18.5A1.5 1.5 0 0 1 17 18.5V15.5A1.5 1.5 0 0 1 18.5 14z")
    icon("🎮 🕹", "M7 7h10a5 5 0 0 1 5 6l-1 4a2.500 2.500 0 0 1-4.500 1L15 16H9l-1.500 2A2.500 2.500 0 0 1 3 17l-1-4a5 5 0 0 1 5-6zM8 9.500v4M6 11.500h4M16 10.500v.01M18 12.500v.01")
    icon("⏺", "M3.5 12A8.5 8.5 0 1 0 20.5 12A8.5 8.5 0 1 0 3.5 12zM8.5 12A3.5 3.5 0 1 0 15.5 12A3.5 3.5 0 1 0 8.5 12z", "M8.5 12A3.5 3.5 0 1 0 15.5 12A3.5 3.5 0 1 0 8.5 12z")
    icon("🔴 📡", "M9.5 12A2.5 2.5 0 1 0 14.5 12A2.5 2.5 0 1 0 9.5 12zM8 8a5.700 5.700 0 0 0 0 8M16 8a5.700 5.700 0 0 1 0 8M5 5a10 10 0 0 0 0 14M19 5a10 10 0 0 1 0 14", "M9.5 12A2.5 2.5 0 1 0 14.5 12A2.5 2.5 0 1 0 9.5 12z")
    icon("🎥 📹", "M5 7H14A2 2 0 0 1 16 9V15A2 2 0 0 1 14 17H5A2 2 0 0 1 3 15V9A2 2 0 0 1 5 7zM16 11l5-3v8l-5-3")
    icon("📷 📸", "M4 8h3.500L9 5.500h6L16.500 8H20v11H4zM8.5 13A3.5 3.5 0 1 0 15.5 13A3.5 3.5 0 1 0 8.5 13z")
    icon("🎬", "M4.5 9H19.5A1.5 1.5 0 0 1 21 10.5V18.5A1.5 1.5 0 0 1 19.5 20H4.5A1.5 1.5 0 0 1 3 18.5V10.5A1.5 1.5 0 0 1 4.5 9zM3 9l17-4M8 7.800l2-3M14 6.400l2-3")
    icon("📺 🖥", "M5 4H19A2 2 0 0 1 21 6V15A2 2 0 0 1 19 17H5A2 2 0 0 1 3 15V6A2 2 0 0 1 5 4zM8 21h8M12 17v4")
    icon("✂", "M3.5 6.5A2.5 2.5 0 1 0 8.5 6.5A2.5 2.5 0 1 0 3.5 6.5zM3.5 17.5A2.5 2.5 0 1 0 8.5 17.5A2.5 2.5 0 1 0 3.5 17.5zM8.200 8L20 17M8.200 16L20 7")
    icon("☕", "M5 9h12v6a5 5 0 0 1-5 5h-2a5 5 0 0 1-5-5zM17 10h1.500a2.500 2.500 0 0 1 0 5H17M9 3v3M13 3v3")
    icon("🧑‍💻 💻", "M6.5 5H17.5A1.5 1.5 0 0 1 19 6.5V13.5A1.5 1.5 0 0 1 17.5 15H6.5A1.5 1.5 0 0 1 5 13.5V6.5A1.5 1.5 0 0 1 6.5 5zM2.500 19h19M10 10l-1.500 0M15.500 10H14")
    icon("💬 🗨", "M4 5h16v11H10l-5 4v-4H4z")
    icon("🎭", "M4 5c5 2 11 2 16 0v7c0 5-4 8-8 9-4-1-8-4-8-9zM8 11h2M14 11h2M9 15c2 1.500 4 1.500 6 0")
    icon("😠 😡", "M3 12A9 9 0 1 0 21 12A9 9 0 1 0 3 12zM7.500 8.500l3 1.500M16.500 8.500l-3 1.500M9 11.500v.01M15 11.500v.01M8.500 16.500c2-2 5-2 7 0")
    icon("😱 😮", "M3 12A9 9 0 1 0 21 12A9 9 0 1 0 3 12zM9 9v1M15 9v1M10 15.5A2 2 0 1 0 14 15.5A2 2 0 1 0 10 15.5z")
    icon("😏 😀 😄 🙂 😊", "M3 12A9 9 0 1 0 21 12A9 9 0 1 0 3 12zM9 9.500v.01M15 9.500v.01M8.500 14.500c2.500 2 5 2 7-1")
    icon("👋", "M8 12V6.500a1.500 1.500 0 0 1 3 0V11V4.500a1.500 1.500 0 0 1 3 0V11V6a1.500 1.500 0 0 1 3 0v8a6.500 6.500 0 0 1-12 3.500L3.500 14a1.500 1.500 0 0 1 2.500-1.500L8 15z")
    icon("🔨", "M13 8L4 17l3 3 9-9M10.500 5.500L15 4l5 5-2.500 3z")
    icon("🧽 🧹", "M9 20l-5-5L14 5l6 6-9 9zM9 10l6 6M7 20h13")
    icon("🎯", "M5 12A7 7 0 1 0 19 12A7 7 0 1 0 5 12zM10 12A2 2 0 1 0 14 12A2 2 0 1 0 10 12zM12 2.500V7M12 17v4.500M2.500 12H7M17 12h4.500")
    icon("🍅", "M9 13A6 6 0 1 0 21 13A6 6 0 1 0 9 13zM15 7c0-2 1-3 2.500-3.500M2.500 9H7M2 13h4M3.500 17H8")
    icon("💡", "M9 18h6M10 21h4M12 3a6 6 0 0 0-3.500 11V15h7v-1A6 6 0 0 0 12 3z")
    icon("☀ 🔆", "M8 12A4 4 0 1 0 16 12A4 4 0 1 0 8 12zM12 2.500v2.500M12 19v2.500M2.500 12H5M19 12h2.500M5.300 5.300L7 7M17 17l1.700 1.700M18.700 5.300L17 7M7 17l-1.700 1.700")
    icon("🌙", "M20 14A8 8 0 0 1 10 4a8 8 0 1 0 10 10z")
    icon("🏠", "M4 11l8-7 8 7v9H4zM10 20v-5h4v5")
    icon("📁 📂", "M3 6h6l2 2h10v11H3z")
    icon("⬅", "M20 12H4M10 6l-6 6 6 6")
    icon("➡", "M4 12h16M14 6l6 6-6 6")
    icon("⏱ ⏰ ⏲", "M4.5 13.5A7.5 7.5 0 1 0 19.5 13.5A7.5 7.5 0 1 0 4.5 13.5zM12 9.500v4l2.500 1.500M9.500 2.500h5")
    icon("❤ ♥ 💓", "M12 20S4 15 4 9.500A4.300 4.300 0 0 1 12 7a4.300 4.300 0 0 1 8 2.500C20 15 12 20 12 20z")
    icon("⭐ 🌟", "M12 3.500l2.600 5.400 5.900.800-4.300 4.100 1 5.900L12 16.900l-5.200 2.800 1-5.900L3.500 9.700l5.900-.800z")
    icon("⚡", "M13 3L5 14h6l-1 7 8-11h-6z")
    icon("🚀", "M9 15c0-6 4-11 11-11 0 7-5 11-11 11zM9 15l-3-3 3-4M9 15l3 3 4-3M4 20c0-2 1-3.500 3-4M15 9v.01")
    icon("🔗 🌐", "M3 12A9 9 0 1 0 21 12A9 9 0 1 0 3 12zM3 12h18M12 3c5 5 5 13 0 18M12 3c-5 5-5 13 0 18")
    icon("🔌 ⏻", "M12 3v9M7 6.500a8 8 0 1 0 10 0")
    icon("🔒", "M7 11H17A2 2 0 0 1 19 13V18A2 2 0 0 1 17 20H7A2 2 0 0 1 5 18V13A2 2 0 0 1 7 11zM8 11V8a4 4 0 0 1 8 0v3")
    icon("🎨 🖼", "M4.5 5H19.5A1.5 1.5 0 0 1 21 6.5V17.5A1.5 1.5 0 0 1 19.5 19H4.5A1.5 1.5 0 0 1 3 17.5V6.5A1.5 1.5 0 0 1 4.5 5zM3 16l5-5 5 5 3-3 5 4M14.7 9A1.3 1.3 0 1 0 17.3 9A1.3 1.3 0 1 0 14.7 9z")
}
private val icons = HashMap<String, PadIcon>()

/** The line icon for an emoji, or null if it has none and shows as it is. */
fun padIcon(emoji: String): PadIcon? {
    val key = emoji.replace("\uFE0F", "").trim()
    val (stroke, fill) = drawings[key] ?: return null
    return icons.getOrPut(key) { PadIcon(stroke, fill) }
}
