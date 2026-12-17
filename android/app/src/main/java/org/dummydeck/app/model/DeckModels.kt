package org.dummydeck.app.model

import org.json.JSONArray
import org.json.JSONObject

data class DiscoveredServer(
    val name: String,
    val host: String,
    val wsPort: Int,
    val wsPath: String = "/ws",
    val requiresPin: Boolean = true
) {
    val displayAddress: String get() = "$host:$wsPort"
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

    /** The link dropped after a successful session; the deck stays visible while we retry. */
    data class Reconnecting(
        val serverName: String,
        val attempt: Int,
        val retryInMs: Long,
        val lastError: String
    ) : ConnectionState

    data class Error(val message: String) : ConnectionState
}

object DeckJsonParser {
    /** {"p/b": true, "p/c": null} -> map; JSON null means the state is no longer known. */
    fun parseStates(obj: JSONObject?): Map<String, Boolean?> {
        if (obj == null) return emptyMap()
        val out = mutableMapOf<String, Boolean?>()
        for (key in obj.keys()) {
            out[key] = if (obj.isNull(key)) null else obj.optBoolean(key)
        }
        return out
    }

    fun parseProfiles(array: JSONArray?): List<DeckProfile> {
        if (array == null) return emptyList()
        val result = mutableListOf<DeckProfile>()
        for (i in 0 until array.length()) {
            val obj = array.optJSONObject(i) ?: continue
            val rows = obj.optInt("rows", 3).coerceIn(1, 8)
            val cols = obj.optInt("cols", 4).coerceIn(1, 10)
            val buttonsJson = obj.optJSONArray("buttons") ?: JSONArray()
            val buttons = mutableListOf<DeckButtonItem>()
            for (j in 0 until buttonsJson.length()) {
                val b = buttonsJson.optJSONObject(j) ?: continue
                val actionObj = b.optJSONObject("action") ?: JSONObject()
                val row = b.optInt("row", 0)
                val col = b.optInt("col", 0)
                if (row !in 0 until rows || col !in 0 until cols) continue
                buttons.add(
                    DeckButtonItem(
                        id = b.optString("id", "btn_$j"),
                        row = row,
                        col = col,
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
                    rows = rows,
                    cols = cols,
                    buttons = buttons
                )
            )
        }
        return result
    }
}
