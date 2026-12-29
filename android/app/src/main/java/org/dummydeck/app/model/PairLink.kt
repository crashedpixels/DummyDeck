package org.dummydeck.app.model

/** What a pairing QR code says. It only fills in the form: a link from anywhere mustn't connect by itself. */
data class PairLink(val host: String, val port: Int, val pin: String) {
    companion object {
        private val HOST = Regex("""[A-Za-z0-9.\-]{1,253}""")
        private val PIN = Regex("""\d{6}""")

        fun of(host: String?, port: String?, pin: String?): PairLink? {
            val number = port?.toIntOrNull() ?: return null
            if (host == null || !HOST.matches(host) || number !in 1..65535 || pin == null || !PIN.matches(pin)) return null
            return PairLink(host, number, pin)
        }
    }
}
