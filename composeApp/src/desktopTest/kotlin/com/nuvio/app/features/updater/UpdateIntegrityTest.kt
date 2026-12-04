package com.nuvio.app.features.updater

import java.io.File
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotEquals

class UpdateIntegrityTest {
    @Test fun sha256HexMatchesKnownVector() {
        val file = File.createTempFile("nuvio-update", ".msi")
        try {
            file.writeText("abc")
            assertEquals("ba7816bf8f01cfea414140de5dae2223b00361a396177a9cb410ff61f20015ad", sha256Hex(file))
        } finally {
            file.delete()
        }
    }

    @Test fun sha256HexChangesWhenOneByteChanges() {
        val file = File.createTempFile("nuvio-update", ".msi")
        try {
            file.writeBytes(ByteArray(200_000) { 7 })
            val before = sha256Hex(file)
            file.writeBytes(ByteArray(200_000) { 7 }.also { it[199_999] = 8 })
            assertNotEquals(before, sha256Hex(file))
        } finally {
            file.delete()
        }
    }

    @Test fun windowsMsiRunsThroughMsiexec() {
        val file = File("Nuvio-ARM64-Windows-arm64-0.1.41-alpha+arm64.3.msi")
        assertEquals(listOf("msiexec", "/i", file.absolutePath), windowsInstallerCommand(file))
    }
}
