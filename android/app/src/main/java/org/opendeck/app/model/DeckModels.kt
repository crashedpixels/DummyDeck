package org.opendeck.app.model

import org.json.JSONArray
import org.json.JSONObject

data class DiscoveredServer(
    val name: String,
    val host: String,
    val wsPort: Int,
    val wsPath: String = "/ws",
    val requiresPin: Boolean = true
) {
    val wsUrl: String get() = "ws://$host:$wsPort$wsPath"
}

data class DeckButtonItem(
    val id: String,
    val row: Int,
    val col: Int,
    val label: String,
    val icon: String,
    val colorHex: String,
    val actionType: String
)

data class DeckProfile(
    val id: String,
    val name: String,
    val rows: Int,
    val cols: Int,
    val buttons: List<DeckButtonItem>
) {
    fun buttonAt(row: Int, col: Int): DeckButtonItem? =
        buttons.firstOrNull { it.row == row && it.col == col }
}

sealed interface ConnectionState {
    data object Disconnected : ConnectionState
    data object Connecting : ConnectionState
    data class Connected(val serverName: String) : ConnectionState
    data class Error(val message: String) : ConnectionState
}

object DeckJsonParser {
    fun parseProfiles(array: JSONArray?): List<DeckProfile> {
        if (array == null) return emptyList()
        val result = mutableListOf<DeckProfile>()
        for (i in 0 until array.length()) {
            val obj = array.optJSONObject(i) ?: continue
            val buttonsJson = obj.optJSONArray("buttons") ?: JSONArray()
            val buttons = mutableListOf<DeckButtonItem>()
            for (j in 0 until buttonsJson.length()) {
                val b = buttonsJson.optJSONObject(j) ?: continue
                val actionObj = b.optJSONObject("action") ?: JSONObject()
                buttons.add(
                    DeckButtonItem(
                        id = b.optString("id", "btn_$j"),
                        row = b.optInt("row", 0),
                        col = b.optInt("col", 0),
                        label = b.optString("label", ""),
                        icon = b.optString("icon", ""),
                        colorHex = b.optString("color", "#334155"),
                        actionType = actionObj.optString("type", "")
                    )
                )
            }
            result.add(
                DeckProfile(
                    id = obj.optString("id", "default"),
                    name = obj.optString("name", "Deck"),
                    rows = obj.optInt("rows", 3).coerceIn(1, 8),
                    cols = obj.optInt("cols", 4).coerceIn(1, 10),
                    buttons = buttons
                )
            )
        }
        return result
    }
}
