package com.nuvio.app.core.auth

import com.nuvio.app.core.storage.DesktopStorage
import io.github.jan.supabase.auth.SessionManager
import io.github.jan.supabase.auth.SettingsSessionManager
import io.github.jan.supabase.auth.user.UserSession
import kotlinx.serialization.encodeToString
import kotlinx.serialization.json.Json

/** Persists Windows ARM64 auth sessions in the DPAPI-protected desktop settings store. */
internal class DpapiSessionManager : SessionManager {
    private val store = DesktopStorage.store("nuvio_supabase_auth")
    private val json = Json { encodeDefaults = true; ignoreUnknownKeys = true }
    private val legacy = SettingsSessionManager()

    override suspend fun saveSession(session: UserSession) {
        store.putString(SESSION_KEY, json.encodeToString(session))
    }

    override suspend fun loadSession(): UserSession? {
        store.getString(SESSION_KEY)?.let { encoded ->
            return runCatching { json.decodeFromString<UserSession>(encoded) }
                .getOrElse { throw IllegalStateException("The protected Nuvio sign-in session could not be read.", it) }
        }

        // Migrate the SDK's previous unprotected Preferences session only after the DPAPI write succeeds.
        val previous = legacy.loadSession() ?: return null
        saveSession(previous)
        legacy.deleteSession()
        return previous
    }

    override suspend fun deleteSession() {
        store.remove(SESSION_KEY)
        legacy.deleteSession()
    }

    private companion object {
        const val SESSION_KEY = "session"
    }
}
