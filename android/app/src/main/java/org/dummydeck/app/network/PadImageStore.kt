package org.dummydeck.app.network

import android.graphics.BitmapFactory
import androidx.compose.ui.graphics.ImageBitmap
import androidx.compose.ui.graphics.asImageBitmap
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow
import kotlinx.coroutines.flow.update
import kotlinx.coroutines.withContext
import okhttp3.HttpUrl
import okhttp3.OkHttpClient
import okhttp3.Request
import org.dummydeck.app.model.DeckJsonParser
import java.io.File
import java.util.concurrent.ConcurrentHashMap
import java.util.concurrent.TimeUnit

/**
 * Pad images from the PC. Ids are content hashes, so a downloaded image never changes:
 * each is fetched once, kept on disk, and decoded at pad size.
 */
class PadImageStore(
    private val dir: File,
    private val client: OkHttpClient = OkHttpClient.Builder().connectTimeout(5, TimeUnit.SECONDS).build(),
    private val maxPx: Int = 512,
) {
    private val _images = MutableStateFlow<Map<String, ImageBitmap>>(emptyMap())
    val images: StateFlow<Map<String, ImageBitmap>> = _images.asStateFlow()
    private val inFlight = ConcurrentHashMap.newKeySet<String>()

    /** Loads any of [ids] not loaded yet. [server] is the PC's base URL, e.g. http://192.168.1.5:8790/. */
    suspend fun ensure(ids: Set<String>, server: HttpUrl) = withContext(Dispatchers.IO) {
        for (id in ids) {
            if (!DeckJsonParser.IMAGE_ID.matches(id) || id in _images.value || !inFlight.add(id)) continue
            try {
                val bytes = readCached(id) ?: download(id, server) ?: continue
                val bitmap = decode(bytes) ?: continue
                _images.update { it + (id to bitmap) }
            } finally {
                inFlight.remove(id)
            }
        }
    }

    /** Forgets images no pad shows any more, such as past songs' covers. They stay on disk. */
    fun keepOnly(ids: Set<String>) = _images.update { all -> if (ids.containsAll(all.keys)) all else all.filterKeys { it in ids } }

    private fun readCached(id: String): ByteArray? = File(dir, id).takeIf { it.isFile }?.readBytes()

    private fun download(id: String, server: HttpUrl): ByteArray? = runCatching {
        val url = server.newBuilder().encodedPath("/images/$id").build()
        client.newCall(Request.Builder().url(url).build()).execute().use { resp ->
            if (!resp.isSuccessful) return null
            val bytes = resp.body?.bytes() ?: return null
            dir.mkdirs()
            val tmp = File(dir, "$id.tmp")
            tmp.writeBytes(bytes)
            tmp.renameTo(File(dir, id))
            bytes
        }
    }.getOrNull()

    private fun decode(bytes: ByteArray): ImageBitmap? {
        val bounds = BitmapFactory.Options().apply { inJustDecodeBounds = true }
        BitmapFactory.decodeByteArray(bytes, 0, bytes.size, bounds)
        var sample = 1
        while (bounds.outWidth / (sample * 2) >= maxPx || bounds.outHeight / (sample * 2) >= maxPx) sample *= 2
        val opts = BitmapFactory.Options().apply { inSampleSize = sample }
        return BitmapFactory.decodeByteArray(bytes, 0, bytes.size, opts)?.asImageBitmap()
    }
}
