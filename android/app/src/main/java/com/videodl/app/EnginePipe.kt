package com.videodl.app

import java.io.OutputStream
import java.util.concurrent.Executors
import java.util.concurrent.RejectedExecutionException

/** 只有上一个版本缺编号时才识别原文。新编号即使不认识，也不能猜。 */
class EngineError(val message: String, code: String = "") {
    val code = code.ifEmpty {
        when {
            message == "已取消" -> "cancelled"
            "请先登录" in message -> "login_required"
            "登录已" in message -> "login_expired"
            "API ID" in message -> "api_required"
            "过期" in message -> "session_expired"
            else -> ""
        }
    }
    val expired get() = code == "session_expired"
    val login get() = taskLogin(code, false) || code == "api_required"
    val cancelled get() = code == "cancelled"
    fun isEmpty() = message.isEmpty()
    fun isNotEmpty() = message.isNotEmpty()
    override fun toString() = message

    companion object {
        fun taskLogin(code: String, old: Boolean) =
            if (code.isEmpty()) old else code == "login_required" || code == "login_expired"
    }
}

/** 任务的登记不能随着窗口消失。界面更新单独保存，窗口离开时立即放手。 */
internal class EngineReply(private val save: ((Any?, String) -> Unit)?, private var ui: ((Any?, EngineError) -> Unit)?) {
    fun detach() { ui = null }
    fun withoutScreen() = EngineReply(save, null)

    fun deliver(result: Any?, error: String, code: String = "") {
        try {
            save?.invoke(result, error)
        } finally {
            // 已登记的任务启动前台服务失败，也要让还在的页面结束等待。
            ui?.invoke(result, EngineError(error, code))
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
