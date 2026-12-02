package com.nuvio.app.core.auth

import com.nuvio.app.core.build.AppVersionConfig
import com.nuvio.app.core.storage.DesktopStorage
import io.github.jan.supabase.auth.SessionManager
import io.github.jan.supabase.auth.CodeVerifierCache

internal actual object AuthStorage {
    private val store = DesktopStorage.store("nuvio_auth")

    actual fun loadAnonymousUserId(): String? =
        store.getString("anonymous_user_id")

    actual fun saveAnonymousUserId(userId: String) {
        store.putString("anonymous_user_id", userId)
    }

    actual fun clearAnonymousUserId() {
        store.remove("anonymous_user_id")
    }

    actual fun loadFlag(key: String): Boolean =
        store.getBoolean(key) == true

    actual fun saveFlag(key: String, value: Boolean) {
        store.putBoolean(key, value)
    }

    actual fun createSessionManager(): SessionManager? =
        if (AppVersionConfig.DESKTOP_FORK_WINDOWS_ARM64) DpapiSessionManager() else null

    actual fun createCodeVerifierCache(): CodeVerifierCache? =
        if (AppVersionConfig.DESKTOP_FORK_WINDOWS_ARM64) DpapiCodeVerifierCache() else null
}
