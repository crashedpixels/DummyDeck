package org.dummydeck.app

import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test
import org.dummydeck.app.model.DeckButtonItem
import org.dummydeck.app.model.DeckLayout
import org.dummydeck.app.model.DeckProfile
import org.dummydeck.app.model.Grid
import org.dummydeck.app.model.LayoutMode
import org.dummydeck.app.model.LayoutPrefs
import org.dummydeck.app.model.PadSize

class DeckLayoutTest {
    private fun btn(id: String, row: Int, col: Int) = DeckButtonItem(id, row, col, id, "", "#000000", "hotkey")

    // A 3×4 page with gaps, listed out of order.
    private val page = DeckProfile(
        "p", "P", 3, 4,
        listOf(btn("c", 2, 3), btn("a", 0, 0), btn("b", 0, 2), btn("d", 1, 1))
    )

    @Test
    fun designedKeepsPositions() {
        val screens = DeckLayout.screens(page, Grid(3, 4), LayoutMode.DESIGNED)
        assertEquals(1, screens.size)
        assertEquals(12, screens[0].size)
        assertEquals("a", screens[0][0]?.id)
        assertNull(screens[0][1])
        assertEquals("b", screens[0][2]?.id)
        assertEquals("d", screens[0][5]?.id)
        assertEquals("c", screens[0][11]?.id)
    }

    @Test
    fun flowFillsInReadingOrderAndOverflowsToNextScreen() {
        val screens = DeckLayout.screens(page, Grid(1, 3), LayoutMode.CUSTOM)
        assertEquals(listOf(listOf("a", "b", "d"), listOf("c", null, null)), screens.map { s -> s.map { it?.id } })
    }

    @Test
    fun emptyPageStillHasOneScreen() {
        val empty = DeckProfile("e", "E", 2, 2, emptyList())
        assertEquals(listOf(List(6) { null }), DeckLayout.screens(empty, Grid(2, 3), LayoutMode.FIT))
    }

    @Test
    fun fitGridCountsWhatFits() {
        // 104dp pads with 10dp gaps: 3 fit in 342dp (3*104 + 2*10 = 332), 4 need 446dp.
        assertEquals(Grid(rows = 6, cols = 3), DeckLayout.fitGrid(widthDp = 342f, heightDp = 680f, padDp = 104f))
        // A 10" tablet in landscape with large pads.
        assertEquals(Grid(rows = 4, cols = 8), DeckLayout.fitGrid(1252f, 640f, PadSize.LARGE.dp.toFloat()))
        // Never less than one pad, never more than the maximum.
        assertEquals(Grid(1, 1), DeckLayout.fitGrid(10f, 10f, 104f))
        assertEquals(Grid(DeckLayout.MAX_ROWS, DeckLayout.MAX_COLS), DeckLayout.fitGrid(9000f, 9000f, 76f))
    }

    @Test
    fun customGridIsPerOrientationAndClamped() {
        val prefs = LayoutPrefs(mode = LayoutMode.CUSTOM).withCustom(true, Grid(2, 99)).withCustom(false, Grid(0, 3))
        assertEquals(Grid(2, DeckLayout.MAX_COLS), prefs.landscape)
        assertEquals(Grid(1, 3), prefs.portrait)
        assertEquals(Grid(2, DeckLayout.MAX_COLS), DeckLayout.gridFor(prefs, page, true, 0f, 0f))
        assertEquals(Grid(3, 4), DeckLayout.gridFor(prefs.copy(mode = LayoutMode.DESIGNED), page, true, 0f, 0f))
    }
}
