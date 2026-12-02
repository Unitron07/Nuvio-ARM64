package com.nuvio.app.core.auth

import com.nuvio.app.core.storage.DesktopStorage
import io.github.jan.supabase.auth.CodeVerifierCache
import io.github.jan.supabase.auth.SessionManager
import io.github.jan.supabase.auth.SettingsCodeVerifierCache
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
        store.putSecretString(SESSION_KEY, json.encodeToString(session))
    }

    override suspend fun loadSession(): UserSession? {
        store.getSecretString(SESSION_KEY)?.let { encoded ->
            return runCatching { json.decodeFromString<UserSession>(encoded) }
                .getOrElse { throw IllegalStateException("The protected Nuvio sign-in session could not be read.", it) }
        }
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

internal class DpapiCodeVerifierCache : CodeVerifierCache {
    private val store = DesktopStorage.store("nuvio_supabase_auth")
    private val legacy = SettingsCodeVerifierCache()

    override suspend fun saveCodeVerifier(codeVerifier: String) {
        store.putSecretString(CODE_VERIFIER_KEY, codeVerifier)
    }

    override suspend fun loadCodeVerifier(): String? {
        store.getSecretString(CODE_VERIFIER_KEY)?.let { return it }
        val previous = legacy.loadCodeVerifier() ?: return null
        saveCodeVerifier(previous)
        legacy.deleteCodeVerifier()
        return previous
    }

    override suspend fun deleteCodeVerifier() {
        store.remove(CODE_VERIFIER_KEY)
        legacy.deleteCodeVerifier()
    }

    private companion object {
        const val CODE_VERIFIER_KEY = "code_verifier"
    }
}
