package com.videodl.app

import android.content.Context
import android.net.Uri
import android.provider.DocumentsContract
import android.provider.MediaStore
import java.io.File
import java.io.InputStream
import java.net.URLDecoder
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.currentCoroutineContext
import kotlinx.coroutines.ensureActive
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import org.json.JSONObject

/** 补漫画可能要复用选页的文件。从查旧清单到登记新记录，不能和删除交错。 */
internal val galleryReuse = Mutex()

private val mediaFile = Regex("""content://media/external(?:_primary)?/(?:downloads|images/media|audio/media|video/media)/[1-9][0-9]*""")
private val treeFile = Regex("""content://com\.android\.externalstorage\.documents/tree/([^/?#]+)/document/([^/?#]+)""")

/** 只接受本机媒体库里的一项或系统本地文件夹授权下的文件。远程文档提供方一律不碰。 */
internal fun isLocalOutput(uri: String): Boolean {
    if (mediaFile.matches(uri)) return true
    val match = treeFile.matchEntire(uri) ?: return false
    fun decode(n: Int) = URLDecoder.decode(match.groupValues[n].replace("+", "%2B"), "UTF-8")
    return try {
        val tree = decode(1).trimEnd('/')
        val file = decode(2)
        val volume = tree.substringBefore(':')
        (volume == "primary" || volume.matches(Regex("[0-9a-fA-F]{4}-[0-9a-fA-F]{4}"))) &&
            ':' in tree && file.startsWith("$tree/") && file.none { it.isISOControl() || it == '\\' } &&
            file.split('/').none { it.isEmpty() || it == "." || it == ".." }
    } catch (_: IllegalArgumentException) { false }
}

internal enum class LocalRemoval { DELETED, MISSING, KEEP }

// Storage.writeAndHash 和 Storage.digest 写下的都是完整的 sha256: 前缀和 64 位十六进制数。
private val storedDigest = Regex("sha256:[0-9a-f]{64}")

internal fun matchesSavedDigest(identity: String, open: () -> InputStream?, checkActive: () -> Unit): Boolean {
    if (!storedDigest.matches(identity)) return false
    checkActive()
    return open()?.use { Storage.digest(it, checkActive) } == identity
}

internal data class RemovalSummary(val records: Set<Long>, val deleted: Int, val shared: Int, val foldersLeft: Int = 0) {
    fun message(requested: Int): String = buildList {
        add("已删 ${records.size} 条记录、$deleted 个文件")
        if (shared > 0) add("保留 $shared 个共用文件")
        if (foldersLeft > 0) add("$foldersLeft 个文件夹已保留")
        if (requested > records.size) add("${requested - records.size} 条未删，请检查文件或权限")
    }.joinToString("，")
}

/** 返回确实可以删掉的记录。按 URI 只处理一次，某一条失败不能把它的记录也冲掉。 */
internal suspend fun removeSavedOutputs(ids: Set<Long>, data: JSONObject,
                                       remove: suspend (SavedOutput, String) -> LocalRemoval): RemovalSummary {
    val shared = data.getJSONArray("shared").let { a -> List(a.length()) { a.getString(it) }.toSet() }
    val rows = data.getJSONArray("rows")
    val done = HashMap<String, LocalRemoval>()
    val records = mutableSetOf<Long>()
    val preserved = mutableSetOf<String>()
    for (i in 0 until rows.length()) {
        currentCoroutineContext().ensureActive()
        val row = rows.getJSONObject(i)
        val id = row.getLong("id")
        if (id !in ids) continue
        val files = runCatching {
            val a = row.getJSONArray("files")
            List(a.length()) { SavedOutput.from(a.getJSONObject(it)) }
        }.getOrNull() ?: continue
        if (files.isEmpty() || files.any { it.identity.isBlank() || !isLocalOutput(it.uri) }) continue
        var complete = true
        for (file in files) {
            if (file.uri in shared) {
                preserved += file.uri
                continue
            }
            val result = done.getOrPut(file.uri) {
                try {
                    remove(file, row.optString("album"))
                } catch (e: CancellationException) {
                    throw e
                } catch (_: Exception) { LocalRemoval.KEEP }
            }
            if (result == LocalRemoval.KEEP) complete = false
        }
        if (complete) records += id
    }
    return RemovalSummary(records, done.values.count { it == LocalRemoval.DELETED }, preserved.size)
}

/** 单个文件在保存时就登记过身份。禁止按文件名、标题、目录前缀或一批媒体的地址删除。 */
private suspend fun removeLocal(ctx: Context, file: SavedOutput, album: String,
                                albums: MutableMap<File, String>): LocalRemoval {
    val uri = Uri.parse(file.uri)
    val resolver = ctx.contentResolver
    val media = uri.authority == "media"
    val type = if (media) MediaStore.MediaColumns.MIME_TYPE else DocumentsContract.Document.COLUMN_MIME_TYPE
    resolver.query(uri, arrayOf(type), null, null, null)?.use {
        if (!it.moveToFirst()) return LocalRemoval.MISSING
        if (it.getString(0).isNullOrBlank() || it.getString(0) == DocumentsContract.Document.MIME_TYPE_DIR || it.count != 1)
            return LocalRemoval.KEEP
    } ?: return LocalRemoval.KEEP
    val path = Storage.pathOf(ctx, uri)
    val scope = currentCoroutineContext()
    val same = if (file.identity.startsWith("[")) {
        path != null && PyBridge.outputIdentity(path) == file.identity
    } else matchesSavedDigest(file.identity, { resolver.openInputStream(uri) }) { scope.ensureActive() }
    if (!same) return LocalRemoval.KEEP
    scope.ensureActive()
    val removed = if (media) resolver.delete(uri, null, null) == 1 else DocumentsContract.deleteDocument(resolver, uri)
    if (!removed) return LocalRemoval.KEEP
    if (file.role == "image" && album.isNotEmpty() && path != null) {
        File(path).parentFile?.takeIf { it.name.endsWith(" [Pixiv $album]") }?.let { albums[it] = album }
    }
    return LocalRemoval.DELETED
}

/** 在后台核对，只有此次选择中的输出文件会交给系统。清文件夹只用 rmdir，不递归。 */
internal suspend fun deleteDownloadedFiles(ctx: Context, plan: HistoryDeletion): RemovalSummary = galleryReuse.withLock {
    val albums = mutableMapOf<File, String>()
    val summary = removeSavedOutputs(plan.ids, PyBridge.historyFilePlan(plan)) { file, album ->
        removeLocal(ctx, file, album, albums)
    }
    val left = albums.count { (dir, work) -> !PyBridge.removeEmptyAlbum(dir.path, work) && dir.exists() }
    val removed = PyBridge.historyDeleteSelected(plan, summary.records)
    summary.copy(records = removed, foldersLeft = left)
}
