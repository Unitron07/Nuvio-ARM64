package com.nuvio.app.core.auth

import io.github.jan.supabase.auth.SessionManager

internal expect object AuthStorage {
    fun loadAnonymousUserId(): String?
    fun saveAnonymousUserId(userId: String)
    fun clearAnonymousUserId()
    fun loadFlag(key: String): Boolean
    fun saveFlag(key: String, value: Boolean)
    fun createSessionManager(): SessionManager?
}
