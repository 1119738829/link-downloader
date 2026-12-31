package com.videodl.app

import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import org.json.JSONObject

/** 解析内核（yt-dlp）：version 正在用的版本；downloaded 已下载的新版本（重启 App 后生效）；active 这次用的是在线更新的版本 */
data class CoreInfo(val version: String, val bundled: String, val downloaded: String, val active: Boolean,
                    val warning: String = "") {
    val label get() = "yt-dlp $version" + if (active) "（已在线更新）" else ""
    // 下载了新版本，或用户已要求下次启动时停用仍在运行的在线版。
    val pending get() = if (downloaded.isNotEmpty()) downloaded != version else active
}

/** save：图文勾选的存法（图片、视频和动态照片可组合），别的选项是空的 */
data class QualityOpt(val label: String, val tag: String, val kind: String, val size: Long, val res: Int, val streams: Int,
                      val save: String = "", val choice: String = "", val direct: Boolean = false, val preview: Boolean = false,
                      val original: Boolean = false, val premium: Boolean = false, val convertMp3: Boolean = false,
                      val compressed: Boolean = false) {
    /** 卡片上那一行窄，放不下全部：知道大小时不写码率（大小更要紧，展开的列表里都写着） */
    val short get() = if (size > 0) label.split(" · ").filterNot { it.endsWith("bps") }.joinToString(" · ")
        .replace(sizeSpace, "\u00a0") else label
}

// 窄屏时把大小和单位一起换到下一行。
private val sizeSpace = Regex("""(?<=[0-9]) (?=[KMGT]?B\b)""")

/**
 * 「仅音频」开着时默认选哪一个：合并视频用的那条音轨（普通音轨里音质最好的，标着「音频」）> 列出来的第一条音频。
 * 没有单独音轨的视频，列表里是「提取 M4A」（先下视频再取出声音），也算。没有音频可选的（没声音的视频、动图、图文）不动。
 */
internal fun pickAudio(opts: List<QualityOpt>, mp3: Boolean = false): Int {
    if (opts.firstOrNull()?.kind in listOf("image", "gallery")) return 0
    val all = opts.withIndex().filter { it.value.kind == "audio" }
    val audio = all.filterNot { it.value.preview || it.value.tag.startsWith("试听") }.ifEmpty { all }
    if (mp3) audio.firstOrNull { it.value.convertMp3 }?.let { return it.index }
    return (audio.firstOrNull { it.value.tag == "音频" } ?: audio.firstOrNull())?.index ?: 0
}

/** 普通解析和选集共用的画质档位，和电脑版输入框下的预设一致。 */
internal val VIDEO_RESOLUTIONS = mapOf(0 to "最高", 2160 to "2160p", 1440 to "1440p", 1080 to "1080p", 720 to "720p", 480 to "480p", 360 to "360p")
internal val QUALITY_PREFERENCES = listOf(false to "原画优先", true to "省流优先")
internal fun savedResolution(value: Int) = value.takeIf { it in VIDEO_RESOLUTIONS } ?: 0

/** 和电脑版 pick_by_preference 一致。0 表示不限，不自动选短预览。 */
internal fun pickByRes(opts: List<QualityOpt>, res: Int, saveData: Boolean = false): Int {
    if (opts.firstOrNull()?.kind != "video") return 0
    val videos = opts.indices.filter { opts[it].let { o -> o.kind == "video" && !o.preview } }
    val first = videos.firstOrNull() ?: return 0
    if (res <= 0 && opts[first].res == 0) return first
    val known = videos.filter { opts[it].res > 0 }
    val fit = known.filter { res <= 0 || opts[it].res <= res }
    if (fit.isEmpty()) {
        // 全部高于上限时沿用最低一档的最后一行。没有尺寸的直播保留网站的排序。
        return known.asReversed().minByOrNull { opts[it].res } ?: if (res > 0) videos.last() else first
    }
    // 先定分辨率，再在同档找原画或普通版。相同类型沿用编码偏好和菜单的顺序。
    val highest = fit.maxOf { opts[it].res }
    val tier = fit.filter { opts[it].res == highest }
    return tier.firstOrNull { (opts[it].original || opts[it].premium) == !saveData } ?: tier.first()
}

/** 选集自动下载按这次在面板上选的档位。普通解析先看「仅音频」，没有声音可选时仍按默认清晰度。小说看设置里默认存成哪一种。 */
internal fun pickDefaultQuality(opts: List<QualityOpt>, res: Int, audioOnly: Boolean, autoRes: Int? = null, epub: Boolean = false,
                                saveData: Boolean = false, mp3: Boolean = false): Int {
    if (opts.firstOrNull()?.kind == "text") return if (epub) opts.lastIndex else 0
    if (autoRes != null) return pickByRes(opts, autoRes, saveData)
    if (audioOnly) {
        val index = pickAudio(opts, mp3)
        if (opts.getOrNull(index)?.kind == "audio") return index
    }
    return pickByRes(opts, res, saveData)
}

/** 换了默认清晰度、「仅音频」、小说存成哪一种：已经在 [items] 里的跟着换，自己挑过的不再算。
 *  上次留下来、还没摆出来的，摆出来时照着再换一遍（[follow]），不然又变回上次自己挑的 */
internal class Repicks(private val items: List<VideoItem>) {
    private val changes = LinkedHashMap<String, (VideoItem) -> Unit>()

    private fun change(what: String, how: (VideoItem) -> Unit) {
        changes.remove(what)
        changes[what] = how
        items.forEach(how)
    }

    fun follow(item: VideoItem) = changes.values.forEach { it(item) }

    /** 只管视频：选着音频的、图文、动图不动 */
    fun resolution(res: Int, saveData: Boolean = false) = change("清晰度") {
        if (it.options.firstOrNull()?.kind == "video" && it.options.getOrNull(it.selected)?.kind == "video") it.settle(pickByRes(it.options, res, saveData))
    }

    /** 打开时选声音，关闭时选着声音的回到默认画质，手动挑过的视频不动 */
    fun audioOnly(on: Boolean, res: Int, saveData: Boolean = false, mp3: Boolean = false) = change("仅音频") {
        val index = if (on) pickAudio(it.options, mp3) else it.selected
        if (it.options.getOrNull(index)?.kind == "audio") it.settle(if (on) index else pickByRes(it.options, res, saveData))
    }

    fun novels(epub: Boolean) = change("小说") { if (it.isText) it.settle(pickDefaultQuality(it.options, 0, false, epub = epub)) }
}

/** 解析完本来要自动下载，可是要的清晰度这次没查到（[unseen]：抖音的网页要人机验证，或者一时没给）：先不下。autoRes：0 = 最高。
 *  和电脑版 core.wants_more 一致 */
internal fun holdDownload(opts: List<QualityOpt>, unseen: String, autoRes: Int) =
    unseen.isNotEmpty() && (autoRes == 0 || autoRes > bestRes(opts))

internal fun bestRes(opts: List<QualityOpt>) = opts.filter { it.kind == "video" }.maxOfOrNull { it.res } ?: 0

/** 重新解析的结果 [r] 还是没查全，给的又比原来少：最高的低了，或者一样高、原来有的 60 帧、HDR、原画那一行没了（和电脑版 core.got_less 一致），留着原来的。
 *  没成的、变成好几个视频或者列表的，里面没有清晰度，照新的来。[hdr]：设置里还列不列 HDR，关掉以后原来的 HDR 那几行不算（电脑关掉时会重新列一遍） */
internal fun gotLess(old: List<QualityOpt>, r: JSONObject, hdr: Boolean): Boolean {
    if (r.optString("unseen").isEmpty()) return false
    val new = qualityOptions(r)
    val best = bestRes(new)
    val have = new.flatMap { listOf(it.tag, it.tag.replace(Regex("(?<=p)\\d+"), "")) }
    return old.any { it.kind == "video" && (hdr || "HDR" !in it.tag) && (it.res > best || it.res == best && it.tag !in have) }
}

data class HistoryHit(val quality: String, val uri: String, val ts: Double, val id: Long = 0)
data class CollectionInfo(val kind: String, val title: String, val current: Int, val count: Int, val pos: String = "")
/** invalid：B站 收藏夹里已经失效（被删 / 下架）的视频，灰着显示、不能勾 */
/** paid：抖音的付费内容（短剧里要买、要看广告解锁的那几集），也是灰着显示、不能勾 */
/** group：B站 合集里有分P的那一集的标题（这一行是其中一个分P），no：第几集，p：第几P（见 app/collection.py） */
data class Episode(val index: Int, val url: String, val title: String, val duration: Double, val invalid: Boolean = false,
                   val group: String = "", val no: Int = 0, val p: Int = 0, val playlet: String = "",
                   val thumbnail: String = "", val date: String = "", val image: Boolean = false,
                   val privatePixiv: Boolean = false, val paid: Boolean = false, val episode: String = "",
                   val subtitle: String = "", val metadataOnly: Boolean = false, val id: String = "") {
    val seenKey get() = url.ifEmpty { id }
    val off get() = invalid || paid || metadataOnly || url.isEmpty()
}

/** 列表里哪几集是付费内容：「第 6～73 集」，挨着的连起来写。不知道是第几集的、太零散的只说有几个。没有的是空的。见 app/collection.py 的 paid_part */
internal fun paidPart(rows: List<Episode>): String {
    val paid = rows.filter { it.paid }.map { it.no }
    val spans = mutableListOf<IntRange>()
    for (no in paid.toSortedSet()) {
        if (spans.isNotEmpty() && no == spans.last().last + 1) spans[spans.lastIndex] = spans.last().first..no else spans += no..no
    }
    if (paid.isEmpty()) return ""
    if (0 in paid || spans.size > 4) return "有 ${paid.size} 个"
    return "第 " + spans.joinToString("、") { if (it.first < it.last) "${it.first}～${it.last}" else "${it.first}" } + " 集"
}

/** B站 主页 / 我的收藏夹 的一个来源（投稿视频、某个收藏夹、合集…），选集面板顶上可以切换。[secret]：只有自己看得到（稍后再看、私密收藏夹） */
data class EpisodeSource(val key: String, val label: String, val count: Int, val secret: Boolean = false, val kind: String = "")

/** 一个链接里的好几个视频（一条推文）[all]，要显示哪几个：已经在列表里的（[others]）不重复加。
 *  [mine]：重新解析的是其中一张卡片，只给它自己的那一个，不把别的又加出来；没有了的，照新的来。和电脑版一样 */
internal fun pickVideos(all: List<JSONObject>, others: Set<String>, mine: String): List<JSONObject> =
    all.filter { mine.isNotEmpty() && it.optString("video_key") == mine }.ifEmpty { all.filter { it.optString("video_key") !in others } }

data class HistoryRecord(val id: Long, val title: String, val platform: String, val quality: String, val uri: String,
                         val size: Long, val ts: Double, val url: String, val exists: Boolean,
                         val sectionId: Long = -1, val origTitle: String = "") {
    val isText get() = bookMime(quality).isNotEmpty()
}

/** 小说存成的文件是什么类型，看清晰度那一栏：单篇是「TXT」「EPUB」，整本是「TXT · 6 章」「EPUB · 6 章」。不是小说的是空的 */
internal fun bookMime(quality: String) = when {
    quality.startsWith("TXT") -> "text/plain"
    quality.startsWith("EPUB") -> "application/epub+zip"
    else -> ""
}

/** 分区（和电脑版共用 app/history.py）：icon 是图标名，如 "star"、"brand_bilibili"。
 *  kind：video 视频分区（放下载好的视频）/ pan 网盘分区（放网盘分享的解析记录） */
data class Section(val id: Long, val name: String, val icon: String, val builtin: Boolean, val count: Int, val kind: String = "video",
                   val hidden: Boolean = false)

/** 正在新建（section = null）或编辑的分区；moveIn / moveParse：新建后把这条记录移进去 */
data class SectionEdit(val section: Section?, val moveIn: HistoryRecord?, val kind: String = "video", val moveParse: ParseRecord? = null)

/** 解析记录（历史记录页、网盘分区）：解析过的视频或网盘分享，点一下重新解析。kind：video / pan */
data class ParseRecord(val id: Long, val kind: String, val title: String, val origTitle: String, val platform: String,
                       val url: String, val info: String, val ts: Double, val sectionId: Long)

/** 图文帖里的一张图：第几张（从 1 起）、小图、有没有实况视频、原图 */
data class GalleryImage(val i: Int, val thumb: String, val live: Boolean, val url: String)

/** 解析结果里的一张卡片：视频、网盘分享、Telegram 对话 */
sealed interface ResultCard {
    /** 第几批加进来的：后加的排在上面（见 MainViewModel.cards） */
    val batch: Int
    /** 在列表里的编号，不能重复（重复会闪退） */
    val cardKey: String
}

/** [sid]：存在手机上时用的编号，重开以后还是它（见 KeptResults.kt）；[id] 每次打开重新排 */
class VideoItem(val id: Long, val url: String, override val batch: Int,
                internal var sid: String = java.util.UUID.randomUUID().toString()) : ResultCard {
    override val cardKey get() = "v$id"
    var state by mutableStateOf("parsing")        // parsing / paused 先停着，还没解析 / ok / list / error
    internal var begun by mutableStateOf(false)    // parsing 时：真的开始解析了，不是还排着队
    internal var recalling by mutableStateOf(false) // 只在读本地缓存，不占排队名额
    internal val canPause get() = state == "parsing" && !recalling
    var waiting by mutableStateOf(false)           // parsing 时：还在排队，没轮到
    var note by mutableStateOf("")                 // parsing 时：为什么要多等一会儿（YouTube 拦了一下，自动再试）
    internal var stop by mutableStateOf<Stop?>(null)       // 不是用户自己点的，是网站要人机验证、说太频繁才停住的（见 ParseStops）
    internal var again by mutableStateOf(false)    // 重新解析（登录了 B站、再查一次）时点了「暂停解析」：原来的结果先用着，点「继续解析」接着查
    internal var site = ""                         // 是哪个网站的（app/pacing.py 的 site），同一个网站的一起停
    internal var asked = 0L                        // 加进来要解析、轮到了问出去，各是什么时候（ParseStops 数的）
    internal var sent = 0L
    var title by mutableStateOf(url)
    var platform by mutableStateOf("")
    var uploader by mutableStateOf("")
    var duration by mutableStateOf(0.0)
    var thumbnail by mutableStateOf("")
    var error by mutableStateOf("")
    var locked by mutableStateOf("")
    var notice by mutableStateOf("")               // 下载前要知道的：会员歌只有一段试听、抖音的原片更清楚这次没查到
    internal var ksLiveNote by mutableStateOf("")   // 仅本次自动补全的提示，不进历史或缓存
    var unseen by mutableStateOf("")               // 抖音的原片更清楚、这次没查到的原因（core.unseen）：可以再查一次
    var held by mutableStateOf(false)              // 本来要自动下载，等查到了更清楚的再下
    var options by mutableStateOf(listOf<QualityOpt>())
    var selected by mutableStateOf(0)
    internal var picked by mutableStateOf("")      // 自己挑的是哪一种
    internal fun choose(i: Int) { selected = i; picked = options[i].choice }
    /** 按设置选。[keep]：重新解析的，自己挑过的那一种还在就还选它，和电脑版一样 */
    internal fun settle(default: Int, keep: Boolean = false) {
        val mine = if (keep && picked.isNotEmpty()) options.indexOfFirst { it.choice == picked } else -1
        if (mine < 0 && !(keep && picked.isVideoOnlyChoice())) picked = ""
        selected = if (mine < 0) default else mine
    }
    var subs by mutableStateOf(listOf<String>())
    var history by mutableStateOf(listOf<HistoryHit>())
    var cached by mutableStateOf(0.0)              // 用的是以前留着的结果：是什么时候解析的。0 = 刚去网站读的
    /** 后台开始解析以后删除的下载记录。结果可能早已读出，回到界面时不能又显示「已下载」。 */
    internal var removedDuringParse: Set<Long> = emptySet()
    var collection by mutableStateOf<CollectionInfo?>(null)
    var gallery by mutableStateOf("")              // 图文帖：「17 张图片」（空 = 视频）
    var seriesUrl by mutableStateOf("")           // 单章小说所属的整本作品
    var novel by mutableStateOf("")               // 章节数和连载状态，不含正文
    val isText get() = options.getOrNull(selected)?.kind == "text"
    var images by mutableStateOf(listOf<GalleryImage>())    // 图文帖的每张图（小缩略图、选图片）
    var pick by mutableStateOf<Set<Int>?>(null)    // 图文帖：只下这几张（第几张）；null = 全部
    var danmaku by mutableStateOf(false)           // B站 视频有弹幕（可以生成弹幕版）
    var commentCount by mutableStateOf(0)          // B站显示的评论数（可以抓取评论区）
    var outdated by mutableStateOf(false)          // 解析失败，报错像是解析内核过期了
    var errorBody by mutableStateOf("")            // 解析失败：怎么办（error 是一句话说出了什么事）
    /** 解析失败时卡片上多给的按钮（app/explain.py）：login 去登录 / again 重新登录 / maybe 登录这个网站（不一定有用）/ import 怎么导入登录信息 / verify 去验证 */
    var act by mutableStateOf("")
    var loginSite = ""                             // 要登录、要做人机验证的是哪个网站（主域名）
    internal var gate = ""                         // 要人机验证的是哪个网页：点「去验证」打开的就是它，不是别的卡片碰到的那个
    var dead by mutableStateOf(false)              // 链接不对、加了密：重试也没用
    var help by mutableStateOf("")                 // 「看详细步骤」打开帮助里的哪一条（标题）
    var latestError = ""                           // 查到已经是最新内核时换上的报错（不再叫人去更新内核）
    val identity = Any()             // 卡片重解析后仍能找到自己的任务，不用让任务一直拿着卡片
    var key = ""                    // 这次解析
    var pageUrl = ""                // 作品自己的网址。贴的是短链时，看它才知道是视频还是图文
    var videoKey = ""               // 同一个视频，重新解析也不变
    @Volatile var generation = 0           // 后台请求也会核对，暂停、移除和重新解析时作废旧一轮
    internal var keepOld = false     // 「再查一次」「重新解析」：原来的结果先留着，这次没成还用它
    var fromCollection = false
    internal var privatePick = ""    // 本次私密收藏核验的临时标识，不写入历史或任务快照
    var playlet = ""
    var episode = ""             // 当次选集的集号，同一个网址在不同播放列表里的位置可以不同
    /** 列表卡片保留已读取的各来源。再开选集时沿用同一份，避免把一页图文追加到视频列表。 */
    var sheet: EpisodeSheet? = null
    var listLabel by mutableStateOf("")     // 列表的类型：UP 主主页 / 收藏夹 / 合集…
    var listInfo by mutableStateOf("")      // 投稿视频 305 个 · 共 19 个列表
    var clip: Pair<Double, Double>? = null      // 上次「只下一段」填的时间（再打开时还在）
    var autoRes by mutableStateOf<Int?>(null)      // 从选集加入且勾了「自动下载」：解析完按这个清晰度下载（0 = 最高）
    /** 重新粘贴按这一次的来源算。直接点卡片上的继续、重试则保留原来的选集。 */
    internal fun setOrigin(listed: Boolean, entry: Episode?, ticket: String, auto: Int?) {
        fromCollection = listed
        playlet = entry?.playlet.orEmpty()
        episode = entry?.episode.orEmpty()
        privatePick = ticket
        autoRes = auto
    }
    /** 用户要再试一次：没查全清晰度的、重新解析到一半停下来的、读过的列表，原来的先留着。[all]：解析好的都留 */
    internal fun keepForNow(all: Boolean = false) {
        if (state == "parsing") return
        retry = canRetry
        keepOld = sheet != null || state == "ok" && (all || again || unseen.isNotEmpty())
    }
    private var retry by mutableStateOf(false)
    internal val retrying get() = state == "parsing" && retry
    internal val canRetry get() = state == "error" && !dead || state == "ok" && !again && unseen.isNotEmpty()
    /** 选集里指定的清晰度用掉了：记成自己挑的，重开以后、重新解析还是它，不然「全部下载」又按默认的再下一份 */
    internal fun useAuto() {
        choose(selected)
        autoRes = null
    }
    /** 还没解析完、说好解析完自动下载的 */
    internal val toDownload get() = autoRes != null && (state == "parsing" || state == "paused")
    /** 没查到更高的清晰度，先没自动下载的。正在重新查的算在上面那种里 */
    internal val onHold get() = held && state == "ok"
    /** 网站拦住时只停排队的，用户手动暂停（[why] 为空）时也停在途的。 */
    internal fun pause(why: Stop? = null): Boolean {
        if (!canPause || begun && why != null) return false
        generation++                // 轮到时会再查，已经问出去的迟到回话也不再接受
        hold(why)
        return true
    }
    /** 「再查一次」的，原来的结果还在：做完验证接着查。说太频繁的就算了，只是记着：随后又要人机验证了，一起等。
     *  原来就查全了的（重开以后同一批又粘贴了一遍），不用再去问 */
    internal fun hold(why: Stop?) {
        note = ""
        waiting = false
        state = if (!keepOld) "paused" else if (sheet != null) "list" else "ok"
        again = keepOld && why == null
        stop = why.takeIf { state != "ok" || unseen.isNotEmpty() }
        keepOld = false
    }
    /** 小说下载时能看的章数和解析时不一样：卡片跟着改，不然和下载记录对不上，「全部下载」每次都再下一份。这期间重新解析过的不动。返回改了没有 */
    internal fun follow(task: DownloadTask): Boolean {
        val r = task.novel ?: return false
        if (key != task.parseKey) return false
        options = qualityOptions(r)         // 两种存法都要改，选着哪一种不变
        novel = r.getString("novel")
        notice = r.getString("notice")
        return true
    }

    // 同一篇漫画可能只保存了选页，连载小说的章数也可能增加。再次勾选或重新提交小说时重新解析。
    internal fun canReloadPixiv(fromList: Boolean) = platform == "Pixiv" && state == "ok" && (fromList || isText)

    /** 图文只选了几张时，清晰度那一行跟着写「所选 2 张图片」（原来是「全部 17 张图片」），实况也只数选中的。
     *  和电脑版 core.picked_label 一致，改这里要一起改 */
    fun pickedLabel(o: QualityOpt, text: String): String {
        val p = pick
        if (p == null || o.kind != "gallery") return text
        val lives = images.count { it.live && it.i in p }
        return text.replace(Regex("^全部 \\d+ 张图片"), "所选 ${p.size} 张图片")
            .replace(Regex("^\\d+ 段实况视频"), if (lives > 0) "$lives 段实况视频" else "所选图片没有实况视频")
            .replace(Regex(" \\+ \\d+ 段实况视频"), if (lives > 0) " + $lives 段实况视频" else "（都没有实况视频）")
            .replace(Regex(" · 其中 (\\d+) (张存成动态照片)")) { m ->
                if (lives > 0) " · 其中 ${minOf(lives, m.groupValues[1].toInt())} ${m.groupValues[2]}" else "（都没有实况视频）"
            }
    }
}

internal enum class PostReadMode { PAGE, QUICK, ALL }

/** 选集窗口的内容。key / sources：B站 主页、收藏夹这类有好几个来源的列表（换来源时 episodes 跟着换） */
class EpisodeSheet(val kind: String, val title: String, val current: Int, episodes: List<Episode>,
                   val key: String = "", sources: List<EpisodeSource> = emptyList(), source: String = "",
                   val episodeCount: Int = 0, val platform: String = "", val avatar: String = "",
                   val personal: Boolean = false, note: String = "", val localCatalog: Boolean = false) {
    var sources by mutableStateOf(sources)
        internal set
    var note by mutableStateOf(note)
    var episodes by mutableStateOf(episodes)
    var source by mutableStateOf(source)
        private set
    val hasOpus = sources.any { it.key.startsWith("opus:") }
    val isOpus get() = source.startsWith("opus:")
    val isDouyin = platform == "抖音" || kind == "抖音主页" || source.startsWith("douyin:")
    val isKuaishou = platform == "快手" || kind == "快手主页"
    val isProfile = kind == "抖音主页" || kind == "快手主页"
    val myDouyin = isDouyin && personal
    val canSelectFollowing get() = current >= 0 && (localCatalog || !(isKuaishou && kind == "短剧"))
    val activeSource get() = sources.firstOrNull { it.key == source }
    val personalTabs get() = if (myDouyin) sources.groupBy { it.kind } else emptyMap()
    val options get() = if (myDouyin) personalTabs[rowKind].orEmpty() else sources
    val rowKind get() = activeSource?.kind?.ifEmpty { null } ?: kind
    val isPixiv = source.startsWith("pixiv:") || sources.any { it.key.startsWith("pixiv:") }
    val isPrivatePixiv get() = isPixiv && source.endsWith(":private")
    internal fun canSubmitPrivate(rows: List<Episode>) = isPrivatePixiv && rows.isNotEmpty() &&
        rows.all { it.privatePixiv && !it.invalid && episodes.getOrNull(it.index) === it }
    val isPosts get() = posts != null && (isKuaishou || isDouyin || isOpus || source.startsWith("up:") || isPixiv)
    internal var loading by mutableStateOf<Any?>(null)
    val switching get() = loading != null
    internal var posts by mutableStateOf<JSONObject?>(null)
    internal val progressTotal: Int get() {
        val cursor = posts ?: return 0
        val numbered = cursor.optInt("numbered")
        return if (numbered in 1 until episodes.size) 0 else cursor.optInt("total")
    }
    /** 切换前已读的作品和页码。抖音的个人收藏只在本次打开期间保留。 */
    internal val pages = mutableMapOf<String, Pair<List<Episode>, JSONObject>>()
    internal var postMessage by mutableStateOf("")
    internal var reader by mutableStateOf<kotlinx.coroutines.Job?>(null)
    internal val isKuaishouSeries get() = isKuaishou && source.startsWith("ksseries:")
    // 快手短剧的网络间隔由解析器控制，已缓存的批次只需给界面留出响应停止按钮的时间。
    internal val postDelayMillis get() = when {
        isKuaishouSeries -> 50L
        isDouyin -> 4000L
        else -> 500L
    }

    internal fun showSeriesProgress() {
        if (!isKuaishouSeries || reader != null || postMessage.isNotEmpty()) return
        val cursor = posts ?: return
        val progress = cursor.optString("note")
        if (cursor.optInt("next") > 2 && "继续读取" !in progress)
            postMessage = listOf(progress, "上次进度已保留，可继续读取").filter { it.isNotBlank() }.joinToString("。")
    }

    // 只检查刚接收的一页。续读时旧页的暂停标记不能阻止下一次请求。
    internal fun pauseQuickSearch(mode: PostReadMode, elapsedMillis: Long): Boolean {
        if (mode != PostReadMode.QUICK || !isKuaishouSeries) return false
        val page = posts ?: return false
        if (page.optInt("next") <= 0 || (elapsedMillis < 180_000L && !page.optBoolean("quick_pause"))) return false
        postMessage = listOf(page.optString("note"), "快速查找已暂停，可再次快速查找或点「读取剩余全部」")
            .filter { it.isNotBlank() }.joinToString("。")
        return true
    }

    internal fun acceptSeriesPage(previous: Int, page: JSONObject, commit: () -> Boolean): Boolean {
        val next = page.optInt("next")
        if (next != 0 && next <= previous) {
            postMessage = "快手未返回新的一页，已保留读到的作品，请稍后重试"
            return false
        }
        if (!isProfile && !commit()) {
            postMessage = "选集进度已变化，已保留读到的作品，请重新打开选集"
            return false
        }
        return true
    }

    internal fun selectSource(key: String, rows: List<Episode>, cursor: JSONObject?) {
        if (!isPrivatePixiv) posts?.let { pages[source] = episodes to it }
        source = key
        episodes = rows
        note = if (isKuaishou) cursor?.optString("note").orEmpty() else ""
        posts = cursor
        postMessage = ""
    }
    internal fun restorePosts(key: String): Boolean {
        val (rows, cursor) = pages.remove(key) ?: return false
        selectSource(key, rows, cursor)
        showSeriesProgress()
        return true
    }
    internal fun summary(): String {
        if (isPrivatePixiv) return "私密收藏"
        if (myDouyin) return activeSource?.label ?: "我的收藏"
        if (isPixiv && source.isEmpty()) return "选择列表"
        if (isProfile) {
            val total = progressTotal
            val progress = if (isPosts) "已读 ${episodes.size}" + (if (total > 0) " / $total" else "") else " ${episodes.size}"
            return buildList {
                add("${activeSource?.label ?: "作品"}$progress 个")
                for (type in listOf("合集", "短剧", "收藏夹")) {
                    val n = sources.count { it.kind == type }
                    if (n > 0) add("$type $n")
                }
            }.joinToString(" · ")
        }
        if (!isPosts) return "${activeSource?.label.orEmpty()} ${episodes.size} 个 · 共 ${sources.size} 个列表"
        val what = when {
            isPixiv -> sources.firstOrNull { it.key == source }?.label ?: "作品"
            isDouyin -> "作品"
            isOpus -> "图文投稿"
            else -> "投稿视频"
        }
        val total = posts?.optInt("total") ?: 0
        return "${what}已读 ${episodes.size}" + (if (total > 0) " / $total" else "") + " 个"
    }
    /** 重新解析的结果 [r]：主页还有别的来源可以看，所以算读成了，可是投稿被拦着、一个也没给的，当成没读成，别拿空的盖掉原来读到的。和电脑版一样 */
    internal fun orBlocked(r: JSONObject): JSONObject {
        val now = r.optJSONObject("playlist") ?: return r
        val page = now.optJSONObject("posts") ?: return r
        if (episodes.isEmpty() || now.getJSONArray("entries").length() > 0 || page.optInt("next") == 0) return r
        return JSONObject().put("error", "这次没有读到作品").put("body", page.optString("note")).put("stop", page.optInt("stop"))
    }
    internal fun stopReading() {
        reader?.cancel()
        reader = null
    }
    internal fun dismiss() {
        stopReading()
        loading = null
        postMessage = ""
        if (myDouyin) {
            episodes = emptyList()
            sources = emptyList()
            source = ""
            note = ""
            posts = null
            pages.clear()
        } else if (isPrivatePixiv) {
            // 先前看过公开列表就回到那里。直接打开的私密链接关掉后不再自动读取私密收藏。
            val previous = pages.keys.lastOrNull()
            if (previous == null || !restorePosts(previous)) selectSource("", emptyList(), null)
        }
    }
}

/** 导入的某个网站的登录信息：ageDays 导入了几天；expires 登录什么时候过期（秒，0 看不出来） */
data class CookieSite(val site: String, val name: String, val count: Int, val ageDays: Int, val expires: Long) {
    val expired get() = expires > 0 && expires * 1000 < System.currentTimeMillis()
}

/** 一个网站的登录还有没有效（问过网站了）。state：ok 有效 / bad 失效 / saved 没法确认 */
data class LoginState(val state: String, val text: String)

data class BiliAccount(val loggedIn: Boolean, val name: String = "", val vipLabel: String = "", val expired: Boolean = false)
