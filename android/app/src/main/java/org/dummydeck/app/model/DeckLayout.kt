package org.dummydeck.app.model

import kotlin.math.floor

/** How this device lays out a page's pads. Saved on the device, so a phone and a tablet can differ. */
enum class LayoutMode(val label: String, val help: String) {
    DESIGNED("As designed", "Exactly the rows and columns set for the page in Config Studio."),
    FIT("Fit to screen", "As many pads as fit at the chosen size. Bigger screens show more."),
    CUSTOM("Custom", "Your own rows × columns, separately for portrait and landscape."),
}

enum class PadSize(val label: String, val dp: Int) {
    SMALL("Small", 76),
    MEDIUM("Medium", 104),
    LARGE("Large", 140),
}

data class Grid(val rows: Int, val cols: Int) {
    val cells: Int get() = rows * cols
}

data class LayoutPrefs(
    val mode: LayoutMode = LayoutMode.DESIGNED,
    val padSize: PadSize = PadSize.MEDIUM,
    val portrait: Grid = Grid(4, 3),
    val landscape: Grid = Grid(3, 5),
) {
    fun custom(isLandscape: Boolean): Grid = if (isLandscape) landscape else portrait

    fun withCustom(isLandscape: Boolean, grid: Grid): LayoutPrefs {
        val g = DeckLayout.clamp(grid)
        return if (isLandscape) copy(landscape = g) else copy(portrait = g)
    }
}

object DeckLayout {
    const val MAX_ROWS = 10
    const val MAX_COLS = 12
    const val GAP_DP = 10f

    fun clamp(grid: Grid) = Grid(grid.rows.coerceIn(1, MAX_ROWS), grid.cols.coerceIn(1, MAX_COLS))

    /** How many pads of [padDp] fit in the given space. */
    fun fitGrid(widthDp: Float, heightDp: Float, padDp: Float, gapDp: Float = GAP_DP): Grid {
        val cols = floor((widthDp + gapDp) / (padDp + gapDp)).toInt()
        val rows = floor((heightDp + gapDp) / (padDp + gapDp)).toInt()
        return clamp(Grid(rows, cols))
    }

    /** The grid this device uses for [profile], or null for "as designed". */
    fun gridFor(prefs: LayoutPrefs, profile: DeckProfile, isLandscape: Boolean, widthDp: Float, heightDp: Float): Grid =
        when (prefs.mode) {
            LayoutMode.DESIGNED -> Grid(profile.rows, profile.cols)
            LayoutMode.FIT -> fitGrid(widthDp, heightDp, prefs.padSize.dp.toFloat())
            LayoutMode.CUSTOM -> prefs.custom(isLandscape)
        }

    /**
     * Splits a page into screens of [grid] cells (row by row; null = empty slot).
     * "As designed" keeps each pad at its own row and column on one screen.
     * Otherwise pads flow in reading order, and any that don't fit continue on the next screen.
     */
    fun screens(profile: DeckProfile, grid: Grid, mode: LayoutMode): List<List<DeckButtonItem?>> {
        if (mode == LayoutMode.DESIGNED) {
            return listOf(List(profile.rows * profile.cols) { i -> profile.buttonAt(i / profile.cols, i % profile.cols) })
        }
        val ordered = profile.buttons.sortedWith(compareBy({ it.row }, { it.col }))
        if (ordered.isEmpty()) return listOf(List(grid.cells) { null })
        return ordered.chunked(grid.cells).map { chunk -> chunk + List(grid.cells - chunk.size) { null } }
    }
}
