package com.videodl.app

import android.app.Application
import android.net.Uri
import android.provider.OpenableColumns
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.viewModelScope
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import java.io.File
import java.io.IOException
import java.io.InputStream
import java.nio.file.Files
import java.nio.file.StandardOpenOption.CREATE_NEW

private const val PHOTO_LIMIT = 512 shl 20
internal class MotionProblem(val reason: String) : IOException(reason)

// 有些提供方忽略 EXTRA_LOCAL_ONLY。只读系统文件选择器返回的本机文档和本机媒体项。
private val localPhoto = Regex("""content://(?:com\.android\.(?:externalstorage|providers\.(?:media|downloads))\.documents/document/[^/?#]+|media/external(?:_primary)?/(?:images/media|downloads|file)/[1-9][0-9]*)""")
internal fun isLocalMotionPhoto(uri: String) = localPhoto.matches(uri)

internal fun motionVideoName(name: String, ext: String): String {
    require(ext == "mov" || ext == "mp4")
    val stem = if (name.endsWith(".MP.jpg", true) || name.endsWith(".MP.jpeg", true))
        name.substringBeforeLast('.').dropLast(3) else name.substringBeforeLast('.')
    return Storage.safeName(stem, fallback = "实况视频") + ".$ext"
}

/** 顺序处理，一次只缓存一份输入和一段视频。文件名不参与临时路径，格式以文件内容为准。 */
internal fun motionImportFile(cache: File, knownSize: Long?, open: () -> InputStream, extract: (File, File) -> String,
                              save: (File, String) -> Unit, stopped: () -> Boolean, limit: Int = PHOTO_LIMIT) {
    fun checkActive() { if (stopped()) throw CancellationException() }
    fun tooLarge(): Nothing = throw MotionProblem("单张实况照片不能超过 512 MB")
    if (knownSize != null && knownSize > limit) tooLarge()
    checkActive()
    val work = Files.createTempDirectory(cache.toPath(), "motion-").toFile()
    val photo = File(work, "photo")
    val movie = File(work, "video")
    try {
        open().use { input ->
            Files.newOutputStream(photo.toPath(), CREATE_NEW).use { output ->
                val buf = ByteArray(256 * 1024)
                var left = limit
                while (true) {
                    checkActive()
                    val n = input.read(buf, 0, minOf(buf.size, left + 1))
                    if (n < 0) break
                    if (n == 0) throw IOException()
                    if (n > left) tooLarge()
                    output.write(buf, 0, n)
                    left -= n
                }
                if (left == limit) throw MotionProblem("文件是空的，请选择原始实况照片")
            }
        }
        checkActive()
        val ext = extract(photo, movie)
        checkActive()
        if (ext !in setOf("mov", "mp4") || movie.length() <= 0L) throw MotionProblem("没有找到可用的实况视频")
        save(movie, ext)
    } finally {
        photo.delete()
        movie.delete()
        work.delete()
    }
}

internal fun motionSummary(total: Int, saved: Int, where: String, failures: List<String>) = buildString {
    if (saved > 0) append("已提取 $saved 段视频，保存到$where。")
    val left = total - saved - failures.size
    if (left > 0) append("已停止，剩余 $left 项未处理。")
    if (failures.isNotEmpty()) {
        if (isNotEmpty()) append("\n\n")
        append("${failures.size} 项未提取成功")
        failures.forEach { append("\n$it") }
    }
}

/** 不创建下载任务或历史记录，也不把本机文件交给云盘。 */
internal class MotionImport(private val vm: MainViewModel) {
    var message by mutableStateOf("")
        private set
    var busy by mutableStateOf(false)
        private set
    @Volatile private var stopping = false

    fun close() {
        if (busy) {
            stopping = true
            message = "正在停止，已经保存的视频会保留"
        } else message = ""
    }

    fun start(uris: List<Uri>) {
        if (busy || uris.isEmpty()) return
        val selected = uris.distinct()
        busy = true
        stopping = false
        message = "正在准备提取，原照片会保留"
        vm.viewModelScope.launch {
            try {
                if (vm.awaitReady()) process(selected) else message = AppInit.ERROR
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                message = "无法准备提取，请检查本机保存位置和权限"
            } finally {
                busy = false
            }
        }
    }

    private suspend fun process(selected: List<Uri>) {
        val app = vm.getApplication<Application>()
        val (location, tree) = withContext(Dispatchers.IO) { Storage.location(app) to Storage.tree(app) }
        if (location == "tree" && tree?.authority != "com.android.externalstorage.documents") {
            message = "提取的实况视频只保存到本机。请在设置里选择本机文件夹，或重新授权本机保存位置。"
            return
        }
        val where = Storage.mediaTarget(location, "video", "mp4", "").describe(tree)
        var saved = 0
        val failures = mutableListOf<String>()
        for ((index, uri) in selected.withIndex()) {
            if (stopping) break
            message = "正在提取第 ${index + 1} 项，共 ${selected.size} 项。\n已保存 $saved 段视频，原照片会保留。"
            var name = "第 ${index + 1} 项"
            try {
                withContext(Dispatchers.IO) {
                    if (!isLocalMotionPhoto(uri.toString())) throw MotionProblem("请从本机存储选择原始照片")
                    val resolver = app.contentResolver
                    val columns = arrayOf(OpenableColumns.DISPLAY_NAME, OpenableColumns.SIZE)
                    val size = resolver.query(uri, columns, null, null, null)?.use { cursor ->
                        if (!cursor.moveToFirst()) return@use null
                        val n = cursor.getColumnIndex(OpenableColumns.DISPLAY_NAME)
                        if (n >= 0 && !cursor.isNull(n)) name = Storage.safeName(cursor.getString(n), fallback = name)
                        val s = cursor.getColumnIndex(OpenableColumns.SIZE)
                        if (s >= 0 && !cursor.isNull(s)) cursor.getLong(s) else null
                    }
                    val stopped = { stopping || !isActive }
                    motionImportFile(app.cacheDir, size, { resolver.openInputStream(uri) ?: throw IOException() },
                        { photo, movie ->
                            val result = PyBridge.extractMotionVideo(photo.path, movie.path)
                            if (result.has("error")) throw MotionProblem(result.getString("error"))
                            result.getString("ext")
                        }, { movie, ext ->
                            val target = Storage.mediaTarget(location, "video", ext, "")
                            Storage.saveMedia(app, movie, motionVideoName(name, ext), target, tree, stopped)
                        }, stopped)
                }
                saved++
            } catch (e: CancellationException) {
                kotlin.coroutines.coroutineContext.ensureActive()
                break
            } catch (e: Exception) {
                val why = (e as? MotionProblem)?.reason ?: storageFull(e) ?: "无法读取或保存，请检查文件和保存位置"
                failures += "$name  $why"
            }
        }
        message = motionSummary(selected.size, saved, where, failures)
    }
}
