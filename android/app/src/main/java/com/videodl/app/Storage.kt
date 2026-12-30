package com.videodl.app

import android.content.ContentResolver
import android.content.ContentValues
import android.content.Context
import android.content.Intent
import android.net.Uri
import android.os.Environment
import android.provider.DocumentsContract
import android.provider.DocumentsContract.Document
import android.provider.MediaStore
import android.provider.OpenableColumns
import android.system.Os
import android.system.OsConstants
import android.webkit.MimeTypeMap
import java.io.File

/**
 * 保存到手机的「下载/链接解析下载器」文件夹（Android 10+ 不需要存储权限）。网盘文件在里面的「网盘」文件夹。
 *
 * 保存位置（设置 → 下载 →「保存位置」，存在 settings 的 save_location / save_tree / save_hide）：
 *  - download（默认）：「下载/链接解析下载器」，声音和小说各进自己的子目录，图文在相册「图片/链接解析下载器」；
 *  - movies：视频存「影片/链接解析下载器」（个别手机的相册不显示「下载」里的视频），其余同默认；
 *  - tree：用户自己选的文件夹（系统文件夹授权，可以选「.」开头的隐藏文件夹），视频、字幕、图文、封面都放这里；
 *    save_hide 开着时文件夹里放 .nomedia，相册不显示。
 * 网盘、磁力、Telegram 是 Go 引擎直接写文件，还在「下载/链接解析下载器」里（帮助里写明了）。
 */
object Storage {
    const val FOLDER = "链接解析下载器"
    const val DANMAKU_FOLDER = "弹幕数据"
    const val SUBS_FOLDER = "字幕"          // 主文件夹里只放视频（用户要求）

    /** 存好的文件真正叫什么：重名的时候系统会加「 (1)」。问不到是 null */
    fun nameOf(ctx: Context, uri: Uri): String? = runCatching {
        ctx.contentResolver.query(uri, arrayOf(OpenableColumns.DISPLAY_NAME), null, null, null)?.use { if (it.moveToFirst()) it.getString(0) else null }
    }.getOrNull()

    /** 字幕文件的 (名字, 类型)：「标题.zh-CN.srt」。歌词和歌曲同名，播放器才认。有的网站只给 VTT，类型要跟着扩展名走（见 mimeOf） */
    internal fun subtitleFile(base: String, lang: String, ext: String) =
        (if (ext == "lrc") "$base.lrc" else "$base.${safeName(lang, 20, 20, "sub")}.$ext") to mimeOf(ext)

    private fun prefs(ctx: Context) = ctx.getSharedPreferences("settings", Context.MODE_PRIVATE)
    fun location(ctx: Context): String = prefs(ctx).getString("save_location", "download") ?: "download"

    /** 自己选的文件夹（选了「自选文件夹」、而且还有写权限时）；否则 null（存到默认位置） */
    fun tree(ctx: Context): Uri? {
        if (location(ctx) != "tree") return null
        val s = prefs(ctx).getString("save_tree", "").orEmpty()
        if (s.isEmpty()) return null
        val u = Uri.parse(s)
        return u.takeIf { ctx.contentResolver.persistedUriPermissions.any { p -> p.uri == u && p.isWritePermission } }
    }

    /** 选好文件夹后：记住授权（重启手机也有效），放掉以前选的那个 */
    fun chooseTree(ctx: Context, uri: Uri) {
        val r = ctx.contentResolver
        val flags = Intent.FLAG_GRANT_READ_URI_PERMISSION or Intent.FLAG_GRANT_WRITE_URI_PERMISSION
        r.takePersistableUriPermission(uri, flags)
        r.persistedUriPermissions.filter { it.uri != uri }.forEach { runCatching { r.releasePersistableUriPermission(it.uri, flags) } }
        prefs(ctx).edit().putString("save_tree", uri.toString()).putString("save_location", "tree").apply()
        applyHide(ctx)
    }

    /** 给用户看的文件夹名：「内部存储/Movies/.私密」「SD 卡/视频」 */
    fun treeLabel(tree: Uri): String {
        val id = runCatching { DocumentsContract.getTreeDocumentId(tree) }.getOrDefault("")
        val vol = id.substringBefore(':')
        val path = id.substringAfter(':', "")
        val root = when {
            vol == "primary" -> "内部存储"
            vol.isEmpty() || tree.authority != "com.android.externalstorage.documents" -> ""
            else -> "SD 卡"
        }
        return listOf(root, path).filter { it.isNotEmpty() }.joinToString("/").ifEmpty { "选的文件夹" }
    }

    /** 设置页只展示视频的根目录。具体每个任务的提示直接使用保存时的 MediaTarget。 */
    fun describe(ctx: Context): String = mediaTarget(location(ctx), "video", "mp4", "").describe(tree(ctx))

    /** 字幕、弹幕数据存在哪（给用户看，见 saveExtra） */
    fun describeExtra(ctx: Context, subfolder: String): String = (tree(ctx)?.let { treeLabel(it) } ?: "下载/$FOLDER") + "/$subfolder"

    internal fun subpath(root: String, folder: String) = when {
        root.isEmpty() -> folder
        folder.isEmpty() -> root
        else -> "$root/$folder"
    }

    internal fun describePictures(tree: Uri?, folder: String): String = if (tree != null)
        "「${subpath(treeLabel(tree), folder)}」" else "相册「${subpath(FOLDER, folder)}」"

    /** 同一份目标同时用于写入和完成提示。自选目录授权失效时，回到系统默认目录。 */
    internal data class MediaTarget(val mime: String, val folder: String, val movies: Boolean, val pictures: Boolean) {
        // 系统用扩展名和 MIME 的对应关系决定重名编号的位置。Android 15 上给 .webm 传 audio/webm
        // 会存成「歌.webm (1)」，给 .mp4 传 audio/mp4 会存成「歌.mp4.m4a」。只在建文件时用系统映射。
        fun creationMime(name: String): String = when {
            mime == "audio/webm" && name.endsWith(".webm", true) -> systemMime("webm") ?: "video/webm"
            mime == "audio/mp4" && name.endsWith(".mp4", true) -> systemMime("mp4") ?: "video/mp4"
            else -> mime
        }

        fun describe(tree: Uri?): String {
            if (pictures) return describePictures(tree, folder)
            val root = tree?.let(::treeLabel) ?: if (movies) "影片/$FOLDER" else "下载/$FOLDER"
            return "「${subpath(root, folder)}」"
        }
    }

    internal fun mediaTarget(location: String, kind: String, ext: String, folders: String): MediaTarget {
        // WebM 既能装视频也能只装声音。选「影片」不能把只有音频的 WebM 送进视频库。
        val mime = when {
            kind == "audio" && ext.equals("webm", true) -> "audio/webm"
            kind == "audio" && ext.equals("mp4", true) -> "audio/mp4"
            else -> mimeOf(ext)
        }
        val audio = kind == "audio" || mime.startsWith("audio/")
        val text = kind == "text" || ext.lowercase() in listOf("txt", "epub")
        val folder = when {
            audio -> subpath("音频", folders)
            text -> subpath("小说", folders)
            else -> folders
        }
        return MediaTarget(mime, folder, location == "movies" && !audio && !text && mime.startsWith("video/"),
            !audio && !text && mime.startsWith("image/"))
    }

    // 同一个文档地址可以换成另一份文件。只认本软件创建且没有变过的空文件。
    private fun markerIdentity(r: ContentResolver, uri: Uri): String? =
        r.openFileDescriptor(uri, "r")?.use {
            val s = Os.fstat(it.fileDescriptor)
            if (!OsConstants.S_ISREG(s.st_mode) || s.st_ino == 0L || s.st_size != 0L) null
            else "$uri/${s.st_dev}/${s.st_ino}/${s.st_ctim.tv_sec}/${s.st_ctim.tv_nsec}"
        }

    internal fun syncMarker(hide: Boolean, mine: String?, exists: Boolean, create: () -> String?,
                            current: () -> String?, remove: () -> Boolean): String? {
        if (!exists) return if (hide) create() else null
        if (mine == null || current() != mine) return null
        return if (!hide && remove()) null else mine
    }

    /** 「不让相册显示」只管理本软件在这个文件夹新建的 .nomedia。 */
    @Synchronized
    fun applyHide(ctx: Context) {
        val tree = tree(ctx) ?: return
        val p = prefs(ctx)
        val key = "created_nomedia:$tree"
        runCatching {
            val r = ctx.contentResolver
            val root = DocumentsContract.getTreeDocumentId(tree)
            fun find() = findChild(r, tree, root, ".nomedia")?.let {
                DocumentsContract.buildDocumentUriUsingTree(tree, it.first)
            }
            val existing = find()
            val mine = syncMarker(p.getBoolean("save_hide", false), p.getString(key, null), existing != null,
                create = {
                    val created = DocumentsContract.createDocument(r, DocumentsContract.buildDocumentUriUsingTree(tree, root),
                        "application/octet-stream", ".nomedia")
                    created?.takeIf { it == find() }?.let { markerIdentity(r, it) }
                },
                current = { markerIdentity(r, checkNotNull(existing)) },
                remove = { DocumentsContract.deleteDocument(r, checkNotNull(existing)) })
            p.edit().putString(key, mine).apply()
        }.onFailure { android.util.Log.w("videodl", "设置 .nomedia 失败", it) }
    }

    /** 自选文件夹可能来自远程网盘。写出时顺便计算摘要，不为备份再下载一遍。 */
    data class Written(val uri: Uri, val digest: String = "")

    internal fun writeAndHash(out: java.io.OutputStream, write: (java.io.OutputStream) -> Unit): String {
        val hash = java.security.MessageDigest.getInstance("SHA-256")
        java.security.DigestOutputStream(out, hash).use(write)
        return sha256(hash)
    }

    private fun sha256(hash: java.security.MessageDigest) =
        "sha256:" + hash.digest().joinToString("") { "%02x".format(it) }

    /** 下载好的视频、音频（主文件）：按保存位置存；GIF 是图片，存到相册（「图片/链接解析下载器」） */
    internal fun saveMedia(ctx: Context, src: File, displayName: String, target: MediaTarget,
                           tree: Uri?, isCancelled: () -> Boolean): Written {
        val mime = target.creationMime(displayName)
        val folder = target.folder
        if (target.pictures) return saveToPictures(ctx, src, folder, displayName, mime, tree, isCancelled)
        tree?.let { return writeToTree(ctx, it, folder, displayName, mime) { out -> copy(src, out, isCancelled) } }
        if (target.movies) {
            val dir = subpath("${Environment.DIRECTORY_MOVIES}/$FOLDER", folder)
            return Written(save(ctx, MediaStore.Video.Media.EXTERNAL_CONTENT_URI, dir, displayName, mime) { out ->
                copy(src, out, isCancelled)
            })
        }
        return Written(saveToDownloads(ctx, src, displayName, mime, folder, isCancelled))
    }

    // 写入前才判断实际目标。未获授权而回落到本机的文件不需要访问云端。
    private fun extraTree(ctx: Context, allowWrite: (Boolean) -> Boolean): Uri? {
        val target = tree(ctx)
        if (!allowWrite(target != null)) throw java.util.concurrent.CancellationException("已跳过附件")
        return target
    }

    /** 字幕、弹幕数据这些附属文件：自选文件夹时放在它里面的子文件夹，否则在「下载/链接解析下载器/<子文件夹>」 */
    fun saveExtra(ctx: Context, src: File, displayName: String, mime: String, subfolder: String,
                  isCancelled: () -> Boolean, allowWrite: (Boolean) -> Boolean): Written {
        extraTree(ctx, allowWrite)?.let { return writeToTree(ctx, it, subfolder, displayName, mime) { out -> copy(src, out, isCancelled) } }
        return Written(saveToDownloads(ctx, src, displayName, mime, subfolder, isCancelled))
    }

    internal fun copy(src: File, out: java.io.OutputStream, isCancelled: () -> Boolean) {
        src.inputStream().use { input ->
            val buf = ByteArray(1 shl 20)
            while (true) {
                if (isCancelled()) throw java.util.concurrent.CancellationException("已取消")
                val n = input.read(buf)
                if (n < 0) break
                out.write(buf, 0, n)
            }
        }
    }

    private const val MOTION_SUFFIX = ".MP.jpg"
    private val motionNameLock = Any()
    private val pendingMedia = mutableSetOf<Pair<String, String>>()

    private fun fileSuffix(name: String) = if (name.endsWith(MOTION_SUFFIX)) MOTION_SUFFIX else
        name.substringAfterLast('.', "").let { if (it.isEmpty()) it else ".$it" }

    /** MediaStore 在同一秒创建同名的临时行可能返回相同 URI。写入期间预留该目录下的名字，失败也释放。 */
    internal fun <T> withMediaName(dir: String, name: String, taken: (String) -> Boolean, write: (String) -> T): T {
        val folder = dir.lowercase()
        fun pending(candidate: String) = folder to candidate.lowercase() in pendingMedia
        val reserved = synchronized(pendingMedia) {
            // 普通文件只在另一个任务正在写同名文件时提前编号；其余沿用系统的编号规则。
            val chosen = if (pending(name) || name.endsWith(MOTION_SUFFIX))
                tryNames(name, fileSuffix(name), 1, { pending(it) || taken(it) }) { it }
            else name
            pendingMedia.add(folder to chosen.lowercase())
            chosen
        }
        return try {
            write(reserved)
        } finally {
            synchronized(pendingMedia) { pendingMedia.remove(folder to reserved.lowercase()) }
        }
    }

    /** 按 [name] 新建文件。重名的系统会自己加「 (1)」，但是只肯加到 31，第 33 个起报错，下好的存不进去：接着从 32 起编号。
     *  [taken]：这个名字用过了。别的 App 的、卸载重装以前的看不见，碰上了再换下一个号 */
    internal fun <T> numbered(name: String, taken: (String) -> Boolean, create: (String) -> T): T {
        // 系统只认最后的 .jpg，会把动态照片改成「图.MP (1).jpg」。查重到新建（或发布）串行，写文件内容不持锁。
        if (name.endsWith(MOTION_SUFFIX)) return synchronized(motionNameLock) {
            tryNames(name, MOTION_SUFFIX, 1, taken, create)
        }
        return tryNames(name, fileSuffix(name), 32, taken, create)
    }

    private fun <T> tryNames(name: String, ext: String, start: Int, taken: (String) -> Boolean, create: (String) -> T): T {
        val first = if (start == 1 && taken(name)) emptySequence() else sequenceOf(name)
        val more = generateSequence(start) { it + 1 }.map { "${name.removeSuffix(ext)} ($it)$ext" }.filterNot(taken).take(10)
        var full: Exception? = null
        for (one in first + more) {
            try {
                return create(one)
            } catch (e: Exception) {
                if (e.message?.contains("unique file") != true) throw e        // Failed to build（自选文件夹是 create）unique file
                full = e
            }
        }
        throw checkNotNull(full)
    }

    private val treeDirLock = Any()

    /** 两个任务可能同时第一次保存同一位作者的文件。只串行建目录，避免系统又建一个同名的「 (1)」。 */
    private fun treeDir(r: ContentResolver, tree: Uri, subPath: String): String = synchronized(treeDirLock) {
        var dirId = DocumentsContract.getTreeDocumentId(tree)
        for (part in subPath.split('/').filter { it.isNotEmpty() }) {
            require(part != "." && part != "..")
            val existing = findChild(r, tree, dirId, part)
            check(existing == null || existing.second == Document.MIME_TYPE_DIR) { "保存位置已有同名文件，不能创建文件夹「$part」" }
            dirId = existing?.first ?: DocumentsContract.createDocument(
                r, DocumentsContract.buildDocumentUriUsingTree(tree, dirId), Document.MIME_TYPE_DIR, part
            )?.let { DocumentsContract.getDocumentId(it) } ?: error("没法在保存位置建文件夹「$part」")
        }
        dirId
    }

    /** 在自选文件夹（下面的 subPath 子文件夹，没有就建）里新建文件并写入 */
    private fun writeToTree(ctx: Context, tree: Uri, subPath: String, displayName: String, mime: String,
                            write: (java.io.OutputStream) -> Unit): Written {
        val r = ctx.contentResolver
        val dirId = treeDir(r, tree, subPath)
        val uri = numbered(displayName, { findChild(r, tree, dirId, it) != null }) {
            DocumentsContract.createDocument(r, DocumentsContract.buildDocumentUriUsingTree(tree, dirId), mime, it)
                ?: error("没法在保存位置「${treeLabel(tree)}」新建文件")
        }
        try {
            return Written(uri, writeAndHash(checkNotNull(r.openOutputStream(uri, "w")), write))
        } catch (e: Exception) {
            runCatching { DocumentsContract.deleteDocument(r, uri) }
            throw e
        }
    }

    /** 文件夹里叫 name 的文件：(documentId, mime)；没有返回 null */
    private fun findChild(r: ContentResolver, tree: Uri, parentId: String, name: String): Pair<String, String>? {
        val children = DocumentsContract.buildChildDocumentsUriUsingTree(tree, parentId)
        r.query(children, arrayOf(Document.COLUMN_DOCUMENT_ID, Document.COLUMN_DISPLAY_NAME, Document.COLUMN_MIME_TYPE),
            null, null, null)?.use { c ->
            while (c.moveToNext()) if (c.getString(1) == name) return c.getString(0) to (c.getString(2) ?: "")
        }
        return null
    }

    /** 自选文件夹里的文件读不到真实路径（云盘上传要路径）：复制一份到缓存，传完删掉 */
    suspend fun cacheCopy(ctx: Context, uri: Uri, name: String, beforeRead: suspend () -> Unit): String? = runCatching {
        beforeRead()
        ctx.contentResolver.openInputStream(uri)!!.use { input ->
            copyUpload(ctx.cacheDir, input, name) { beforeRead() }.path
        }
    }.getOrNull()

    internal inline fun copyUpload(cache: File, input: java.io.InputStream, name: String,
                                  beforeRead: () -> Unit = {}): File {
        // 单独目录保留原文件名。创建不成功就停，不能复用同名的旧文件。
        val dir = File(File(cache, "cloud_upload"), java.util.UUID.randomUUID().toString())
        check(dir.mkdirs())
        // 云盘直接使用这份副本的名字。组合命名可能超过 120 个字符，另给扩展名留出字节。
        val ext = name.substringAfterLast('.', "").takeIf { it.length in 1..16 && it.all(Char::isLetterOrDigit) }
            ?.let { ".$it" }.orEmpty()
        val f = File(dir, safeName(name.removeSuffix(ext), 255, 255 - ext.toByteArray().size) + ext)
        check(f.createNewFile())
        try {
            f.outputStream().use { out ->
                val buf = ByteArray(1 shl 20)
                while (true) {
                    beforeRead()
                    val n = input.read(buf)
                    if (n < 0) break
                    out.write(buf, 0, n)
                }
            }
            return f
        } catch (e: Exception) {
            f.delete()
            dir.delete()
            throw e
        }
    }

    internal inline fun digest(input: java.io.InputStream, beforeRead: () -> Unit = {}): String {
        val hasher = java.security.MessageDigest.getInstance("SHA-256")
        val bytes = ByteArray(65536)
        while (true) {
            beforeRead()
            val n = input.read(bytes)
            if (n < 0) break
            hasher.update(bytes, 0, n)
        }
        return sha256(hasher)
    }

    internal fun dropUpload(cache: File, file: File): Boolean {
        val dir = file.parentFile ?: return false
        if (dir.parentFile != File(cache, "cloud_upload") || dir.canonicalFile != dir.absoluteFile ||
            runCatching { java.util.UUID.fromString(dir.name) }.isFailure) return false
        if (!file.delete()) return false
        dir.delete()              // 仅空目录
        return true
    }

    /** [bytes]：文件名一共只能有 255 个字节，一个汉字占 3 个。标题最多用 150，别的留给清晰度、「弹幕版」、片段的时间、语言，
     *  重名时系统加的「 (1)」，还有写的时候系统临时加在前面的「.pending-10 位数字-」：放不下的话，到最后存文件那一步才报错，前面白下 */
    fun safeName(name: String, limit: Int = 80, bytes: Int = 150, fallback: String = "video"): String {
        fun cut(text: String, limit: Int, bytes: Int): String {
            var s = text.take(limit)
            while (s.toByteArray().size > bytes) s = s.dropLast(1)
            if (s.lastOrNull()?.isHighSurrogate() == true) s = s.dropLast(1)          // 表情别切成半个
            return s.trimEnd(' ', '.')
        }
        val s = name.replace('|', '｜').replace(':', '：').replace('?', '？')      // 和电脑版一致：换成全角
            .replace(Regex("[\\\\/*\"<>\\r\\n\\t]+"), " ").replace(Regex("\\s{2,}"), " ")
            .replace(Regex("\\p{Cc}+"), " ").trim { it.isWhitespace() || it == '.' }
        val all = cut(s, limit, bytes)
        // B站 分P 的标题是「主标题 p12 分P名」：号会被截掉的话，改成缩主标题。不然一套课全叫一个名字，系统最多还只许 32 个重名
        val (title, part) = PART.matchEntire(s)?.destructured ?: return all.ifBlank { fallback }
        if (title.length + 1 + part.substringBefore(' ').length <= all.length) return all
        val tail = " " + cut(part, limit / 4, bytes / 4)
        return cut(title, limit - tail.length, bytes - tail.toByteArray().size) + tail
    }
    private val PART = Regex("(.+) (p\\d{2,}(?: .*)?)")

    /** 作品编号独立于截短后的标题，单图作品也有自己的目录。 */
    internal fun pixivFolder(title: String, id: String): String {
        require(id.matches(Regex("[1-9][0-9]{0,19}")))
        return "${safeName(title.filterNot(Char::isISOControl))} [Pixiv $id]"
    }

    internal fun pixivPage(number: Int, count: Int, ext: String): String {
        require(number in 1..count && ext in setOf("jpg", "jpeg", "png", "webp", "gif", "avif"))
        return number.toString().padStart(maxOf(3, count.toString().length), '0') + ".$ext"
    }

    /** 补整部时只复用同位置的本机选页。自选远程目录不为查重重新下载。 */
    internal fun pixivPageFile(tree: Uri?, folder: String, name: String): File? {
        val root = Environment.getExternalStorageDirectory()
        val parent = if (tree == null) File(root, "${Environment.DIRECTORY_PICTURES}/$FOLDER") else {
            if (tree.authority != "com.android.externalstorage.documents") return null
            val id = runCatching { DocumentsContract.getTreeDocumentId(tree) }.getOrNull() ?: return null
            if (!id.startsWith("primary:")) return null
            File(root, id.removePrefix("primary:"))
        }
        return File(File(parent, folder), name)
    }

    internal fun samePixivPage(previous: File, target: File, source: File, stop: () -> Boolean): Boolean {
        if (previous != target) return false
        fun checkStop() {
            if (stop()) throw java.util.concurrent.CancellationException("已取消")
        }
        return try {
            if (!previous.isFile || previous.length() == 0L || previous.length() != source.length()) return false
            val old = previous.inputStream().use { digest(it, ::checkStop) }
            old == source.inputStream().use { digest(it, ::checkStop) }
        } catch (_: java.io.IOException) {
            false
        } catch (_: SecurityException) {
            false
        }
    }

    /** content:// 地址对应的真实文件路径（App 自己保存的文件可以按路径读，上传谷歌云盘用）；找不到返回 null */
    fun pathOf(ctx: Context, uri: Uri): String? = runCatching {
        if (uri.scheme == "file") return uri.path
        if (uri.authority == "com.android.externalstorage.documents") {      // 自选文件夹里的文件
            val id = DocumentsContract.getDocumentId(uri)
            return if (id.startsWith("primary:")) "${Environment.getExternalStorageDirectory().path}/${id.removePrefix("primary:")}"
                .takeIf { File(it).canRead() } else null
        }
        ctx.contentResolver.query(uri, arrayOf(MediaStore.MediaColumns.DATA), null, null, null)?.use {
            if (it.moveToFirst()) it.getString(0) else null
        }
    }.getOrNull()?.takeIf { java.io.File(it).isFile }

    /** [subfolder]：在「下载/链接解析下载器」下再建一层（如「弹幕数据」）。
     *  [isCancelled]：大文件复制中途点了「取消」就停下，写了一半的文件删掉（抛 CancellationException） */
    fun saveToDownloads(ctx: Context, src: File, displayName: String, mime: String, subfolder: String = "",
                        isCancelled: () -> Boolean = { false }): Uri {
        val dir = "${Environment.DIRECTORY_DOWNLOADS}/$FOLDER" + if (subfolder.isNotEmpty()) "/$subfolder" else ""
        return save(ctx, MediaStore.Downloads.EXTERNAL_CONTENT_URI, dir, displayName, mime) { out -> copy(src, out, isCancelled) }
    }

    /** 图文帖的图片（和实况视频）存到相册：「图片/链接解析下载器/<标题>/」。视频走视频库（同一个文件夹，相册里一起显示）。 */
    fun saveToPictures(ctx: Context, src: File, folder: String, displayName: String, mime: String,
                       tree: Uri?, isCancelled: () -> Boolean): Written {
        tree?.let { return writeToTree(ctx, it, folder, displayName, mime) { out -> copy(src, out, isCancelled) } }
        val dir = "${Environment.DIRECTORY_PICTURES}/$FOLDER" + if (folder.isNotEmpty()) "/$folder" else ""
        val collection = if (mime.startsWith("video/")) MediaStore.Video.Media.EXTERNAL_CONTENT_URI
                         else MediaStore.Images.Media.EXTERNAL_CONTENT_URI
        return Written(save(ctx, collection, dir, displayName, mime) { out -> copy(src, out, isCancelled) })
    }

    internal data class Cover(val file: Written, val format: String, val where: String)

    /** 桥接层已按文件头确认格式。保留原图、动图和透明度，旧手机解不开的图也不冒充 JPG。 */
    internal fun saveCover(ctx: Context, src: File, displayName: String, folders: String, allowWrite: (Boolean) -> Boolean,
                           isCancelled: () -> Boolean): Cover {
        if (isCancelled()) throw java.util.concurrent.CancellationException("已跳过封面")
        val mime = mimeOf(src.extension)
        require(mime.startsWith("image/"))
        val tree = extraTree(ctx, allowWrite)
        val file = saveToPictures(ctx, src, folders, "$displayName.${src.extension}", mime, tree, isCancelled)
        return Cover(file, src.extension, describePictures(tree, folders))
    }

    private fun save(ctx: Context, collection: Uri, relativePath: String, displayName: String, mime: String,
                     write: (java.io.OutputStream) -> Unit): Uri {
        val resolver = ctx.contentResolver
        val values = ContentValues().apply {
            put(MediaStore.MediaColumns.MIME_TYPE, mime)
            put(MediaStore.MediaColumns.RELATIVE_PATH, relativePath)
            put(MediaStore.MediaColumns.IS_PENDING, 1)
        }
        val motion = displayName.endsWith(MOTION_SUFFIX)
        // 动态照片在发布时再查一次。忽略尚未发布的临时行（包括自己），并发的另一张会在锁内看到先发布的成品。
        val published = if (motion) " AND ${MediaStore.MediaColumns.IS_PENDING}=0" else ""
        val taken = { name: String ->
            resolver.query(collection, arrayOf(MediaStore.MediaColumns._ID),
                "${MediaStore.MediaColumns.RELATIVE_PATH}=? AND ${MediaStore.MediaColumns.DISPLAY_NAME}=?$published", arrayOf("$relativePath/", name), null)
                ?.use { it.moveToFirst() } == true
        }
        return withMediaName(relativePath, displayName, taken) { reserved ->
            // 安卓 10 在新建时报重名。11 起用临时名字，发布时才报：两处都要接着编号。
            var used = reserved
            val uri = numbered(reserved, taken) { name ->
                used = name
                values.put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                resolver.insert(collection, values) ?: error("无法在「$relativePath」创建文件")
            }
            publishPending(
                write = { resolver.openOutputStream(uri)!!.use(write) },
                publish = {
                    numbered(used, taken) { name ->
                        values.clear()
                        if (motion || name != used) values.put(MediaStore.MediaColumns.DISPLAY_NAME, name)
                        values.put(MediaStore.MediaColumns.IS_PENDING, 0)
                        resolver.update(uri, values, null, null)
                    }
                },
                discard = { resolver.delete(uri, "${MediaStore.MediaColumns.IS_PENDING} = 1", null) })
            uri
        }
    }

    internal fun publishPending(write: () -> Unit, publish: () -> Int, discard: () -> Unit) {
        try {
            write()
            check(publish() == 1) { "未能完成文件保存" }
        } catch (e: Exception) {
            // 只清本次新建、且尚未发布的那一行。清理失败也要把原来的错误报给用户。
            runCatching(discard)
            throw e
        }
    }

    /**
     * 扩展名 → 类型。要和系统认的一样，对不上的话系统会改文件名：重名时把「 (1)」加在扩展名后面（「歌名.lrc (1)」，播放器就不认了），
     * 或者再补一个扩展名（「标题.ts.m2ts」「标题.vtt.srt」）。2026-12-22 在真机上逐个试过
     */
    fun mimeOf(ext: String): String = when (ext.lowercase()) {
        "mp4", "m4v" -> "video/mp4"
        "webm" -> "video/webm"
        "ts" -> systemMime(ext) ?: "video/mp2t"
        "m4a" -> "audio/mp4"
        "mp3" -> "audio/mpeg"
        "jpg", "jpeg" -> "image/jpeg"
        "webp" -> "image/webp"
        "png" -> "image/png"
        "gif" -> "image/gif"
        "heic" -> "image/heic"
        "avif" -> "image/avif"
        "mov" -> "video/quicktime"
        "xml" -> "text/xml"
        "txt" -> "text/plain"
        "epub" -> "application/epub+zip"
        "srt" -> "application/x-subrip"
        else -> systemMime(ext) ?: "application/octet-stream"
    }

    private fun systemMime(ext: String): String? = MimeTypeMap.getSingleton()?.getMimeTypeFromExtension(ext.lowercase())
}
