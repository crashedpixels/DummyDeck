package org.dummydeck.app

import org.dummydeck.app.model.PairLink
import org.junit.Assert.assertEquals
import org.junit.Assert.assertNull
import org.junit.Test

class PairLinkTest {
    @Test
    fun `a scanned code fills in the form`() {
        assertEquals(PairLink("192.168.1.42", 8790, "123456"), PairLink.of("192.168.1.42", "8790", "123456"))
        assertEquals(PairLink("desk.local", 80, "000000"), PairLink.of("desk.local", "80", "000000"))
    }

    @Test
    fun `odd links are ignored`() {
        assertNull(PairLink.of(null, "8790", "123456"))
        assertNull(PairLink.of("evil.example/path?", "8790", "123456"))
        assertNull(PairLink.of("192.168.1.42", "99999", "123456"))
        assertNull(PairLink.of("192.168.1.42", "x", "123456"))
        assertNull(PairLink.of("192.168.1.42", "8790", "12345"))
        assertNull(PairLink.of("192.168.1.42", "8790", null))
    }
}
