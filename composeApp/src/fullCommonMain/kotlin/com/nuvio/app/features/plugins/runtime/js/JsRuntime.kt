package com.nuvio.app.features.plugins.runtime.js

import com.dokar.quickjs.QuickJs
import com.nuvio.app.features.plugins.runtime.configurePluginRuntime
import com.nuvio.app.features.plugins.runtime.pluginDispatcher
import kotlinx.coroutines.CoroutineDispatcher
import kotlinx.coroutines.NonCancellable
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.coroutines.withContext
import kotlin.concurrent.Volatile
import kotlin.coroutines.ContinuationInterceptor
import kotlin.coroutines.coroutineContext

internal class JsRuntime {
    suspend fun <T> use(block: suspend QuickJs.() -> T): T {
        val dispatcher = (coroutineContext[ContinuationInterceptor] as? CoroutineDispatcher)
            ?: pluginDispatcher
        val runtime = lifecycleLock.withLock { QuickJs.create(dispatcher) }
        try {
            runtime.configurePluginRuntime()
            return runtime.block()
        } finally {
            withContext(NonCancellable) {
                lifecycleLock.withLock { runtime.close() }
            }
        }
    }

    companion object {
        // quickjs-kt's JNI bridge keeps a process-wide instance count and JVM
        // pointer without locking; creating or closing runtimes on several
        // threads at once can drop the count to zero while runtimes are still
        // live, after which JS-to-Kotlin callbacks silently fail. Only create
        // and close are serialized; plugins still run concurrently.
        // https://github.com/dokar3/quickjs-kt/issues/273
        private val lifecycleLock = Mutex()

        @Volatile
        private var cachedPolyfillBytecode: ByteArray? = null

        @Volatile
        private var cachedCallBytecode: ByteArray? = null

        @Volatile
        private var cachedSettingsCallBytecode: ByteArray? = null

        fun polyfillBytecode(runtime: QuickJs): ByteArray =
            cachedPolyfillBytecode ?: runtime.compile(JsBindings.staticPolyfillCode, "polyfill.js", false).also {
                cachedPolyfillBytecode = it
            }

        fun callBytecode(runtime: QuickJs): ByteArray =
            cachedCallBytecode ?: runtime.compile(JsBindings.staticCallCode, "call.js", false).also {
                cachedCallBytecode = it
            }

        fun settingsCallBytecode(runtime: QuickJs): ByteArray =
            cachedSettingsCallBytecode
                ?: runtime.compile(JsBindings.staticSettingsCallCode, "settings-call.js", false).also {
                    cachedSettingsCallBytecode = it
                }
    }
}
