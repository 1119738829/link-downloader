package com.videodl.app

import org.json.JSONArray
import org.json.JSONObject
import java.io.File
import java.io.FileOutputStream
import java.nio.file.Files
import java.nio.file.LinkOption
import java.nio.file.StandardCopyOption
import java.nio.file.attribute.BasicFileAttributes
import java.security.MessageDigest
import java.util.UUID

internal fun DownloadTask.duplicates(other: DownloadTask): Boolean =
    (active || status == TaskStatus.PAUSED && !unsupported) &&
        (source.isNotEmpty() && source == other.source || card === other.card && option.choice == other.option.choice) &&
        section == other.section && pick == other.pick && burn == other.burn

internal fun DownloadTask.newJob() = VideoJob(source = source, title = title, platform = platform, kind = option.kind,
    tag = option.tag, duration = duration, section = section, picked = pick, imageCount = imageCount,
    burn = burn, cover = saveCover, total = total)

internal fun VideoJob.pausedTask(nextId: Long): DownloadTask {
    val item = VideoItem(nextId, "", 0).also {
        it.platform = platform
        it.title = title.ifBlank { "待恢复的下载" }
        it.duration = duration
        it.options = listOf(QualityOpt(tag, tag, kind, total, 0, 0))
    }
    return DownloadTask(nextId, item, 0, burn, cover, section).also {
        it.job = this
        it.source = source
        it.status = TaskStatus.PAUSED
        it.pick = picked
        it.imageCount = imageCount
        it.done = done
        it.total = total
        it.progress = if (total > 0) (done.toFloat() / total).coerceIn(0f, 1f) else 0f
        it.unsupported = token.isEmpty()
        it.needsRestart = state == TaskStatus.SAVING || state == TaskStatus.FINISHING || state == VideoJob.REVIEW
        it.note = when {
            it.unsupported -> "无法核实原链接，请重新解析后下载。"
            state == VideoJob.REVIEW -> "原来的缓存无法安全续用，请确认是否从头下载。"
            it.needsRestart -> "上次正在保存，可能已有文件。请先检查，再决定是否重新下载。"
            state == TaskStatus.FAILED -> "上次下载失败，继续时会联网核对来源和已下载内容，可能额外消耗流量。"
            else -> "继续时会联网核对来源、清晰度和已下载内容，可能额外消耗流量。"
        }
    }
}

/** 快照不保存解析结果、临时链接、登录信息、云盘账号或文件路径。完成项只引用原下载历史。 */
internal data class VideoJob(
    val id: String = UUID.randomUUID().toString(),
    val created: Long = System.currentTimeMillis(),
    val token: String = "",
    val source: String = "",
    val title: String = "",
    val platform: String = "",
    val kind: String = "video",
    val tag: String = "",
    val duration: Double = 0.0,
    val section: Pair<Double, Double>? = null,
    val picked: List<Int>? = null,
    val imageCount: Int = 0,
    val burn: Boolean = false,
    val cover: Boolean = false,
    val done: Long = 0,
    val total: Long = 0,
    val state: String = TaskStatus.PAUSED,
    val work: String = "",
    val identity: String = "",
    val history: Long = 0,
    val mime: String = "",
) {
    fun json(): JSONObject {
        val row = JSONObject().put("v", 1).put("id", id).put("created", created)
        if (history > 0) return row.put("history", history).put("mime", mime)
        return row.put("token", safeToken(token)).put("source", source)
            .put("title", display(title)).put("platform", display(platform)).put("kind", kind).put("tag", display(tag))
            .put("duration", duration).put("from", section?.first).put("to", section?.second)
            .put("picked", picked?.let { JSONArray(it) }).put("images", imageCount)
            .put("burn", burn).put("cover", cover).put("done", done).put("total", total)
            .put("state", state).put("work", work).put("identity", identity)
    }

    companion object {
        const val REVIEW = "review"
        private val privateText = Regex("""(?i)(://|www\.|cookie\s*[:=]|authorization\s*[:=]|(?:token|secret|signature|password)=)""")
        private fun display(s: String) = if (privateText.containsMatchIn(s)) "" else s.take(512)
        // 只允许解析记录行号与两个摘要。Python 将来若换格式，旧客户端也不能落盘网址和请求头。
        private val resumeFormat = Regex("""\[\s*1,\s*[1-9][0-9]{0,18},\s*"[a-f0-9]{64}",\s*"[a-f0-9]{64}"\s*]""")
        private fun safeToken(s: String) = s.takeIf { it.length <= 4096 && resumeFormat.matches(it) }.orEmpty()

        fun source(videoKey: String, choice: String): String {
            if (videoKey.isEmpty() || choice.isEmpty()) return ""
            val bytes = MessageDigest.getInstance("SHA-256").digest("$videoKey\u0000$choice".toByteArray())
            return bytes.joinToString("") { (it.toInt() and 255).toString(16).padStart(2, '0') }
        }

        fun parse(row: JSONObject): VideoJob {
            require(row.getInt("v") == 1)
            val id = row.getString("id")
            val created = row.getLong("created")
            val history = row.optLong("history")
            if (history > 0) return VideoJob(id, created, history = history, mime = row.getString("mime"))
            val picks = row.optJSONArray("picked")?.let { list ->
                List(list.length()) { list.getInt(it).also { n -> require(n > 0) } }
            }
            val section = if (row.has("from")) row.getDouble("from") to row.getDouble("to") else null
            if (section != null) require(section.first >= 0 && section.second > section.first)
            return VideoJob(id, created, safeToken(row.optString("token")), row.optString("source"),
                row.optString("title"), row.optString("platform"), row.getString("kind"), row.optString("tag"),
                row.optDouble("duration", 0.0), section, picks, row.optInt("images"), row.optBoolean("burn"),
                row.optBoolean("cover"), row.getLong("done").coerceAtLeast(0), row.getLong("total").coerceAtLeast(0),
                row.getString("state"), row.optString("work"), row.optString("identity"))
        }
    }
}

/** 只有本任务新建并仍能核对目录身份的工作区才允许续写或清理。所有操作在同一后台队列串行执行。 */
internal class VideoJobs(base: File) {
    private val root = File(base, "video-jobs")
    // 只在当前进程有效。目录标记只能认出目录，不能证明重启前留下的各个文件仍属于它。
    private val verified = mutableMapOf<String, String>()

    private fun uuid(value: String) = runCatching { UUID.fromString(value).toString() == value }.getOrDefault(false)
    private fun folder(dir: File) = Files.isDirectory(dir.toPath(), LinkOption.NOFOLLOW_LINKS)

    private fun file(id: String): File {
        require(uuid(id))
        check((folder(root) || root.mkdir()) && folder(root))
        return File(root, "$id.json")
    }

    private fun read(f: File): VideoJob? {
        if (f.extension != "json" || !uuid(f.nameWithoutExtension) ||
            !Files.isRegularFile(f.toPath(), LinkOption.NOFOLLOW_LINKS) || f.length() !in 1..MAX_ROW) return null
        return runCatching { VideoJob.parse(JSONObject(f.readText())) }.getOrNull()?.takeIf { it.id == f.nameWithoutExtension }
    }

    fun load(): List<VideoJob> {
        if (!folder(root)) return emptyList()
        return root.listFiles().orEmpty().mapNotNull(::read).sortedByDescending { it.created }
    }

    private fun checkedFile(job: VideoJob): File {
        val dest = file(job.id)
        if (Files.exists(dest.toPath(), LinkOption.NOFOLLOW_LINKS))
            check(read(dest)?.created == job.created) { "任务文件已被更换，已保留原件" }
        return dest
    }

    fun write(job: VideoJob) {
        val dest = checkedFile(job)
        val bytes = job.json().toString().toByteArray()
        require(bytes.size <= MAX_ROW)
        val tmp = File.createTempFile("job-", ".tmp", root)
        try {
            FileOutputStream(tmp).use { it.write(bytes); it.fd.sync() }
            Files.move(tmp.toPath(), dest.toPath(), StandardCopyOption.ATOMIC_MOVE, StandardCopyOption.REPLACE_EXISTING)
        } finally {
            tmp.delete()
        }
    }

    private fun identity(f: File): String {
        val attrs = Files.readAttributes(f.toPath(), BasicFileAttributes::class.java, LinkOption.NOFOLLOW_LINKS)
        check(attrs.isDirectory)
        val marker = File(f, OWNER)
        check(Files.isRegularFile(marker.toPath(), LinkOption.NOFOLLOW_LINKS) && marker.length() == 36L)
        val stamp = marker.readText()
        check(uuid(stamp))
        return "${attrs.fileKey() ?: ""}/$stamp"
    }

    fun fresh(job: VideoJob): VideoJob {
        val dir = File(checkedFile(job).parentFile, job.id)
        check((folder(dir) || dir.mkdir()) && folder(dir))
        val work = UUID.randomUUID().toString()
        val target = File(dir, "work-$work")
        check(target.mkdir())
        File(target, OWNER).writeText(UUID.randomUUID().toString())
        return job.copy(work = work, identity = identity(target), done = 0, state = TaskStatus.PAUSED)
            .also { verified[it.id] = it.identity }
    }

    fun owned(job: VideoJob): File? {
        if (!uuid(job.work) || !uuid(job.id) || !folder(root)) return null
        val dir = File(root, job.id)
        if (!folder(dir)) return null
        val target = File(dir, "work-${job.work}")
        return target.takeIf { runCatching { identity(it) == job.identity }.getOrDefault(false) }
    }

    fun verifiedAfterResume(job: VideoJob, work: File) {
        check(owned(job) == work)
        verified[job.id] = job.identity
    }

    /** 下载器又校验了实际内容，发现旧进度不能信。立即断开旧目录，后续取消、重试都不碰它。 */
    fun rejectWork(job: VideoJob): VideoJob {
        if (verified[job.id] == job.identity) verified.remove(job.id)
        return job.copy(work = "", identity = "", state = VideoJob.REVIEW)
    }

    fun clearWork(job: VideoJob) {
        val work = owned(job) ?: return
        if (verified[job.id] != job.identity && hasData(work)) return
        verified.remove(job.id)
        // 不跟随目录内的链接，目录身份丢失也不沿旧路径清理。
        Files.walk(work.toPath()).use { paths ->
            paths.sorted(Comparator.reverseOrder()).forEach { Files.deleteIfExists(it) }
        }
        work.parentFile?.delete() // 仅空目录，换工作区时留下的旧内容不动
    }

    fun forget(job: VideoJob) {
        verified.remove(job.id)
        Files.deleteIfExists(checkedFile(job).toPath())
    }

    fun hasData(work: File) = work.list()?.any { it != OWNER } != false

    private companion object {
        const val MAX_ROW = 65536L
        const val OWNER = ".job-owner"
    }
}
