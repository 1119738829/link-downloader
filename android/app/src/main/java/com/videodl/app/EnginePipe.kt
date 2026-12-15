package com.videodl.app

import java.io.OutputStream
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException

/** 任务的登记不能随着窗口消失。界面更新单独保存，窗口离开时立即放手。 */
internal class EngineReply(private val save: ((Any?, String) -> Unit)?, private var ui: ((Any?, String) -> Unit)?) {
    fun detach() { ui = null }
    fun withoutScreen() = EngineReply(save, null)

    fun deliver(result: Any?, error: String) {
        try {
            save?.invoke(result, error)
        } finally {
            // 已登记的任务启动前台服务失败，也要让还在的页面结束等待。
            ui?.invoke(result, error)
        }
    }
}

/** 每个进程一条写队列。管道写满时不占界面线程，进程换了也不会把旧请求发给新进程。 */
internal class EnginePipe(private val stream: OutputStream, private val now: () -> Long) {
    private val writer = Executors.newSingleThreadExecutor { task ->
        Thread(task, "pan-in").apply { isDaemon = true }
    }

    fun send(line: String, timeout: Long, wanted: () -> Boolean, failed: () -> Unit) {
        val deadline = now() + timeout
        try {
            writer.execute {
                if (!wanted()) return@execute
                if (now() >= deadline) {
                    failed()
                    return@execute
                }
                try {
                    stream.write(line.toByteArray(Charsets.UTF_8))
                    stream.flush()
                } catch (_: Exception) {
                    failed()
                }
            }
        } catch (_: RejectedExecutionException) {
            failed()
        }
    }

    fun finish() {
        runCatching { writer.execute { runCatching { stream.close() } } }
        writer.shutdown()
    }

    fun close() {
        writer.shutdownNow()
    }
}

internal fun engineTimeout(method: String): Long = when (method) {
    "detect", "tgDetect" -> 3L
    "ping" -> 5L
    "listTasks", "getSettings" -> 15L
    "pollQR" -> 60L
    "openShare", "listDir", "tgOpen" -> 180L
    "tgLoginQR" -> 300L
    "listTree" -> 600L
    "addShareTasks", "tgDownload" -> 900L
    "tgScan" -> 3600L
    else -> 90L
} * 1000L
