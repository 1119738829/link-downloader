package com.videodl.app

import android.content.Intent
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.vector.ImageVector
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.LiveRegionMode
import androidx.compose.ui.semantics.liveRegion
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import coil3.compose.AsyncImage
import kotlinx.coroutines.launch

// ================================================================ 视频卡片

/** 卡片上的报错：单独占一整行、全部显示（「怎么办」写在后半句，放在封面右边只显示三行的话正好看不到） */
@Composable
fun ErrorNote(text: String, body: String = "", onHelp: (() -> Unit)? = null) = Row(Modifier.padding(top = 10.dp)) {
    LIcon(LineIcons.Alert, P.err, 15.dp, Modifier.padding(top = 2.dp))
    Spacer(Modifier.width(6.dp))
    Column {
        if (body.isEmpty()) Text(text, color = P.err, fontSize = 13.sp, lineHeight = 19.sp, maxLines = 14, overflow = TextOverflow.Ellipsis)
        else {       // 出了什么事（红字）+ 怎么办
            Text(text, color = P.err, fontSize = 14.sp, lineHeight = 20.sp, fontWeight = FontWeight.SemiBold)
            Text(body, color = P.text2, fontSize = 13.sp, lineHeight = 19.sp, modifier = Modifier.padding(top = 3.dp))
        }
        if (onHelp != null) Text("看详细步骤", color = P.accent, fontSize = 13.sp,
            modifier = Modifier.clip(RoundedCornerShape(6.dp)).clickable(onClick = onHelp).padding(vertical = 6.dp))
    }
}

/** 卡片上的「登录 B站」「去登录」「去验证」 */
internal class CardDoors(val bili: () -> Unit, val login: (LoginSite) -> Unit, val verify: (site: LoginSite, url: String, page: String) -> Unit)

/** 放在列表外面，几十张卡片共用：软件在登录的时候被系统收走了，重开以后卡片换了编号，放在卡片里的就收不到结果 */
@Composable
internal fun rememberCardDoors(vm: MainViewModel): CardDoors {
    val ctx = LocalContext.current
    val bili = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == android.app.Activity.RESULT_OK) vm.onBiliLoggedIn()
    }
    val login = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == android.app.Activity.RESULT_OK) vm.onSiteLoggedIn(it.data)
    }
    return CardDoors({ bili.launch(Intent(ctx, BiliLoginActivity::class.java)) },
        { site -> login.launch(SiteLoginActivity.intent(ctx, site, vm.cookieSites.any { it.site == site.key })) }, rememberVerify(vm))
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
internal fun VideoCard(item: VideoItem, vm: MainViewModel, doors: CardDoors) {
    val ctx = LocalContext.current
    CardBox(padding = 12.dp) {
        Row {
            val profile = item.state == "list" && item.sheet?.isProfile == true
            val shape = if (profile) CircleShape else RoundedCornerShape(10.dp)
            Box(Modifier.size(width = if (profile) 70.dp else 124.dp, height = 70.dp).clip(shape).background(P.subtle)
                .border(1.dp, P.border, shape)
                .clickable(enabled = profile || item.state == "ok" && !item.isText && item.thumbnail.isNotEmpty()) {
                    if (profile) vm.openList(item)
                    else if (item.platform == "Pixiv" && item.images.isNotEmpty()) vm.galleryItem = item
                    else vm.coverItem = item
                },
                contentAlignment = Alignment.Center) {
                when {
                    item.state == "paused" -> Text("已暂停", color = P.text3, fontSize = 12.sp)
                    profile -> AuthorAvatar(item.title, item.thumbnail, 70.dp)
                    item.thumbnail.isNotEmpty() -> AsyncImage(previewImage(item.thumbnail), null, contentScale = ContentScale.Crop,
                        modifier = Modifier.fillMaxSize())
                    item.state == "parsing" -> Spark(30.dp, busy = true)
                    item.state == "error" -> Text("解析失败", color = P.text3, fontSize = 12.sp)
                    item.state == "list" -> LIcon(LineIcons.List, P.text3, 28.dp)
                    item.isText -> LIcon(LineIcons.Book, P.text3, 28.dp)
                    else -> Text(item.platform, color = P.text3, fontSize = 12.sp)
                }
            }
            Spacer(Modifier.width(12.dp))
            Column(Modifier.weight(1f)) {
                val titleAction = when (item.state) {
                    "ok" -> Modifier.clickable { vm.detailsItem = item }
                    "error" -> Modifier.originalLink(ctx, item.url, openOnTap = false)
                    else -> Modifier
                }
                val heading = remember(item.title, item.episode, item.state) {
                    if (item.state == "ok") episodeHeading(item.title, item.episode) else item.title
                }
                Text(heading, maxLines = 2, overflow = TextOverflow.Ellipsis, fontSize = 15.sp, lineHeight = 20.sp,
                    modifier = Modifier.clip(RoundedCornerShape(6.dp)).then(titleAction),
                    fontWeight = if (item.state == "ok" || item.state == "list") FontWeight.SemiBold else FontWeight.Normal,
                    color = if (item.state == "ok" || item.state == "list") P.text else P.text3)
                Spacer(Modifier.height(5.dp))
                when (item.state) {
                    "parsing" -> Text(when {
                        item.waiting -> "排队中（抖音不能解析得太快）"
                        PageFetcher.watching == item.url -> "正在后台打开网页找视频，最多半分钟…"
                        else -> item.note.ifEmpty { "正在解析…" }
                    }, color = P.text3, fontSize = 13.sp)
                    "paused" -> {
                        val note = when {
                            item.stop?.gate == true -> "先停着，等做完人机验证"
                            item.stop != null -> "网站提示解析太频繁，请稍后再继续"
                            item.autoRes != null -> "继续解析后会自动下载"
                            else -> ""
                        }
                        if (note.isNotEmpty()) Text(note, color = P.text3, fontSize = 13.sp)
                    }
                    "error" -> Unit
                    "list" -> Column {
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            if (item.platform.isNotEmpty()) { PlatformTag(item.platform); Spacer(Modifier.width(6.dp)) }
                            Tag(item.listLabel, P.tintInfo, P.info)
                        }
                        val info = listOf(item.uploader, item.listInfo).filter { it.isNotEmpty() }.joinToString(" · ")
                        if (info.isNotEmpty()) Text(info, color = P.text3, fontSize = 12.sp, maxLines = 2,
                            overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 4.dp))
                    }
                    else -> Row(verticalAlignment = Alignment.CenterVertically) {
                        PlatformTag(item.platform)
                        if (item.isText || item.gallery.isNotEmpty()) {
                            Spacer(Modifier.width(6.dp))
                            Tag(if (item.isText) "小说" else if (item.platform == "Pixiv") "图片" else "图文", P.tintInfo, P.info)
                        }
                        Text("  " + listOf(item.uploader, item.cardGallerySummary().ifEmpty { fmtDuration(item.duration) })
                                .filter { it.isNotEmpty() }.joinToString(" · "),
                            color = P.text3, fontSize = 12.sp, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                }
            }
            FavoriteButton(item, vm.favorites)
        }
        if (item.state == "error") ErrorNote(item.error, item.errorBody, if (item.help.isEmpty()) null else ({ vm.helpTitle = item.help }))
        if (item.state == "ok") {
            val completing = vm.ksService.busy(item)
            val canComments = (item.platform.startsWith("B站") || item.platform in setOf("YouTube", "抖音")) && commentSupported(item.pageUrl)
            FlowRow(Modifier.padding(top = 10.dp), horizontalArrangement = Arrangement.spacedBy(6.dp),
                verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (item.again) LinkTag(LineIcons.Play, "继续解析") { vm.lookAgain(listOf(item)) }
                else if (item.cached > 0) LinkTag(LineIcons.Refresh, "${fmtAgo(item.cached)}的缓存 · 重新解析") { vm.lookAgain(listOf(item), keep = true) }
                // 下过很多种清晰度、好几段的：只写两个，和电脑版一样
                val had = item.history.map { it.quality }.distinct()
                if (had.isNotEmpty()) Tag("✓ 已下载 " + had.take(2).joinToString("、") + if (had.size > 2) " 等 ${had.size} 个" else "", P.tintOk, P.ok)
                if (item.subs.isNotEmpty()) Tag(if (item.subs == listOf("歌词")) "歌词" else "字幕 " + item.subs.joinToString("/"), P.tintInfo, P.info)
                if (item.danmaku) Tag(if (vm.wantDanmaku) "弹幕版" else "有弹幕", P.tintAccent, P.accent) {
                    vm.toast(if (vm.wantDanmaku) "将生成弹幕版（只保存弹幕版）。不想要可以在输入框的选项里关掉"
                             else "这个视频有弹幕。在输入框的选项里打开「B站弹幕版」可以下载弹幕版")
                }
                LinkTag(LineIcons.Info, "详细信息") { vm.detailsItem = item }
                if (item.isText && item.seriesUrl.isNotEmpty()) {
                    LinkTag(LineIcons.Book, "解析整本") {
                        // 从私密收藏打开的单章，整本也要核对同一账号并跳过解析历史。
                        vm.submitUrls(listOf(item.seriesUrl), privatePick = item.privatePick)
                    }
                }
                if (canComments) LinkTag(LineIcons.Chat, "评论" + if (item.commentCount > 0) " " + fmtCount(item.commentCount) else "") {
                    vm.openComments(item.pageUrl, item.title, item.commentCount)
                }
                item.collection?.let { c ->
                    val pos = when {
                        c.pos.isNotEmpty() -> " ${c.pos}"            // 「4/32 · P4」（合集里有分P时按集算）；抖音合集还没读时也有「2/120」
                        c.count < 0 -> ""
                        c.current >= 0 -> " ${c.current + 1}/${c.count}"
                        else -> " ${c.count} 个"
                    }
                    LinkTag(LineIcons.List, "${c.kind}$pos · 选集") { vm.openCollection(item) }
                }
            }
            if (completing) KsCompletionNotice(item, vm)
            if (item.images.size > 1 || item.images.singleOrNull()?.live == true) GalleryStrip(item) { vm.galleryItem = item }
            if (!completing && item.notice.isNotEmpty()) Text(item.notice + if (item.held) "。先不自动下载，查到了再下；就要现在这个清晰度的，点「下载」" else "",
                color = P.warn, fontSize = 12.sp, lineHeight = 17.sp, modifier = Modifier.padding(top = 8.dp))
            if (!completing && item.ksLiveNote.isNotEmpty()) Text(item.ksLiveNote, color = P.warn,
                fontSize = 12.sp, lineHeight = 17.sp, modifier = Modifier.padding(top = 6.dp))
            if (item.canCompleteKsLive()) FlowRow(Modifier.padding(top = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(6.dp), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                if (item.showKuaishouWorkLink()) LinkTag(LineIcons.Globe, "打开快手作品") { openKuaishouWork(ctx, item, vm) }
                if (!completing) LinkTag(LineIcons.Film, if (item.ksLiveNote.isEmpty()) "补全实况" else "重试补全实况") {
                    vm.ksSupplement = KuaishouSupplement(item)
                }
            }
            if (item.unseen.isNotEmpty() && !item.again) {
                Spacer(Modifier.height(8.dp))
                Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                    if (item.unseen == "verify") OutlineButton("去验证", icon = LineIcons.User) { doors.verify(VERIFY_SITES.first(), item.pageUrl, item.gate) }
                    OutlineButton("再查一次", icon = LineIcons.Refresh) { vm.lookAgain(listOf(item)) }
                }
            }
            Spacer(Modifier.height(10.dp))
            if (item.novel.isNotEmpty()) Text(item.novel, color = P.text2, fontSize = 14.sp, modifier = Modifier.padding(bottom = 8.dp))
            if (!completing && item.platform == FANQIE.name && item.notice.isNotEmpty())
                OutlineButton("登录番茄小说", Modifier.padding(bottom = 8.dp), icon = LineIcons.User) { doors.login(FANQIE) }
            val galleryError = if (completing) "" else item.gallerySelectionError()
            if (!completing) QualitySelector(item, vm)
            if (galleryError.isNotEmpty()) Text(galleryError, color = P.warn, fontSize = 13.sp, lineHeight = 18.sp,
                modifier = Modifier.padding(top = 6.dp))
            // 选了 120 帧弹幕、清晰度又很高：提前说这台手机会怎么处理（查编码器能力放在后台线程）
            val hint by produceState("", item.selected, vm.wantDanmaku, vm.danmakuFps, vm.danmakuHevc, vm.danmakuPreferFps) {
                value = kotlinx.coroutines.withContext(kotlinx.coroutines.Dispatchers.Default) { vm.danmakuHint(item) }
            }
            if (hint.isNotEmpty()) Text(hint, color = P.warn, fontSize = 12.sp, lineHeight = 17.sp,
                modifier = Modifier.padding(top = 6.dp))
            if (item.locked.isNotEmpty()) Text(
                "🔒 ${item.locked}：" + if (vm.bili?.loggedIn == true) "需要大会员账号" else "点这里登录 B站 解锁",
                color = P.text3, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp)
                    .then(if (vm.bili?.loggedIn == true) Modifier else Modifier.clickable(onClick = doors.bili)))
            Spacer(Modifier.height(10.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                if (item.thumbnail.isNotEmpty() && item.gallery.isEmpty() && !item.isText)
                    RoundIcon(LineIcons.Image, { vm.coverItem = item }, size = 38.dp, iconSize = 19.dp)
                if (!completing && item.options.getOrNull(item.selected)?.kind.let { (it == "video" && item.gallery.isEmpty()) || it == "audio" })
                    RoundIcon(LineIcons.Scissors, { vm.clipItem = item }, size = 38.dp, iconSize = 19.dp)
                RoundIcon(LineIcons.X, { vm.remove(item) }, size = 38.dp, iconSize = 19.dp)
                Spacer(Modifier.weight(1f))
                PrimaryButton("下载", icon = LineIcons.Download, enabled = !completing && galleryError.isEmpty()) { vm.download(item) }
            }
        } else if (item.state == "list") {
            Row(Modifier.fillMaxWidth().padding(top = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                RoundIcon(LineIcons.X, { vm.remove(item) }, size = 38.dp, iconSize = 19.dp)
                // 屏幕窄、字体大时一行放不下：换行
                FlowRow(Modifier.weight(1f), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End), verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    OutlineButton(if (item.again) "继续解析" else "重新解析", icon = if (item.again) LineIcons.Play else LineIcons.Refresh) { vm.lookAgain(listOf(item)) }
                    PrimaryButton(if (item.sheet?.hasOpus == true || item.sheet?.isPixiv == true || item.sheet?.isProfile == true) "选择作品" else "选择视频",
                        icon = LineIcons.List) { vm.openList(item) }
                }
            }
        } else {
            // 按钮多、字体大时一行放不下：换行
            FlowRow(Modifier.fillMaxWidth().padding(top = 8.dp), horizontalArrangement = Arrangement.spacedBy(8.dp, Alignment.End),
                verticalArrangement = Arrangement.spacedBy(6.dp), itemVerticalAlignment = Alignment.CenterVertically) {
                TextButton(onClick = { vm.remove(item) }) { Text("移除", color = P.text3) }
                if (item.canPause) OutlineButton("暂停解析", icon = LineIcons.Pause) { vm.pauseParsing(item) }
                if (item.state == "paused") OutlineButton("继续解析", icon = LineIcons.Play) { vm.lookAgain(listOf(item)) }
                if (item.state == "error" && item.sheet != null) OutlineButton("用原来的列表", icon = LineIcons.List) { vm.openList(item) }
                if (item.state == "error" && !item.dead) OutlineButton("重试", icon = LineIcons.Refresh) { vm.lookAgain(listOf(item)) }
                // 要登录才能看：直接去登录这个网站，登录好以后自动重新解析
                val act = if (item.state == "error") item.act else ""
                if (act == "import") PrimaryButton("怎么导入", icon = LineIcons.User) { vm.showCookieHelp = true }       // YouTube：谷歌不让在 App 里登录
                else if (act == "verify") verifySite(item.url, item.loginSite)?.let { PrimaryButton("去验证", icon = LineIcons.User) { doors.verify(it, item.url, item.gate) } }
                else if (act.isNotEmpty() && item.loginSite == "bilibili.com")
                    PrimaryButton("登录 B站", icon = LineIcons.User, onClick = doors.bili)
                else loginSiteOfLink(item.url, item.loginSite)?.takeIf { act == "login" || act == "again" || act == "maybe" }?.let { site ->
                    val go = { doors.login(site) }
                    if (act == "maybe") OutlineButton("登录这个网站", icon = LineIcons.User, onClick = go)
                    else PrimaryButton(if (site.key == YUANBAO.key) "登录元宝" else if (act == "again") "重新登录" else "去登录", icon = LineIcons.User, onClick = go)
                }
                // 报错像是解析内核过期了，而且查到有新内核：更新 → 重启 → 自动重新解析
                if (item.state == "error" && item.outdated && vm.coreNew.isNotEmpty()) {
                    PrimaryButton(if (vm.coreBusy) "正在更新…" else "更新内核后重试", icon = LineIcons.Refresh, enabled = !vm.coreBusy) {
                        vm.updateCoreAndRetry { restartApp(ctx) }
                    }
                }
            }
        }
        // 这个视频的下载进度
        vm.tasks.filter { it.card === item.identity }.forEach { TaskLine(it, vm) }
    }
}

/** 卡片上点了会打开点什么的小标签：带图标、描边（只是说明的用 Tag） */
@Composable
private fun LinkTag(icon: ImageVector, text: String, onClick: () -> Unit) {
    Row(Modifier.clip(RoundedCornerShape(6.dp)).border(1.dp, P.borderStrong, RoundedCornerShape(6.dp)).clickable(onClick = onClick)
        .padding(horizontal = 7.dp, vertical = 2.dp), verticalAlignment = Alignment.CenterVertically) {
        LIcon(icon, P.text2, 13.dp)
        Text(" $text", fontSize = 12.sp, color = P.text2)
    }
}

@Composable
internal fun KsCompletionNotice(item: VideoItem, vm: MainViewModel) {
    val access = vm.ksService.saved
    val auto = access.auto && vm.ksSupplement?.item?.videoKey != item.videoKey
    Row(Modifier.fillMaxWidth().padding(top = 8.dp).semantics { liveRegion = LiveRegionMode.Polite }
        .clip(RoundedCornerShape(12.dp)).background(P.tintAccent).padding(12.dp),
        horizontalArrangement = Arrangement.spacedBy(12.dp), verticalAlignment = Alignment.CenterVertically) {
        CircularProgressIndicator(Modifier.size(24.dp), color = P.accent, strokeWidth = 3.dp)
        Column(Modifier.weight(1f)) {
            Text("正在补全实况…", fontWeight = FontWeight.Bold, fontSize = 16.sp, color = P.accent)
            Text(if (auto) "正在通过 ${access.provider} 查询视频，完成后可选择保存方式" else "正在检查视频，完成后可选择保存方式",
                fontSize = 13.sp, lineHeight = 18.sp, color = P.text2)
        }
    }
}

@Composable
private fun QualitySelector(item: VideoItem, vm: MainViewModel) {
    val ctx = LocalContext.current
    var open by remember { mutableStateOf(false) }
    val selected = item.options.getOrNull(item.selected)
    val live = item.images.any { it.live }
    val gallery = if (selected?.kind == "gallery") item.selected else item.options.indexOfFirst { it.kind == "gallery" }
    if (live && selected?.kind == "gallery") {
        GallerySaveControls(item, item.pick, selected.galleryParts, selected.compressed) { parts, compressed ->
            val index = galleryMode(item.options, parts, compressed)
            if (index >= 0) item.choose(index) else vm.toast("请至少勾选一种保存方式")
        }
        if (item.options.all { it.kind == "gallery" }) return
        Spacer(Modifier.height(8.dp))
    }
    // 多选在卡片上直接完成。还有配乐等独立选项时，下拉菜单只放一个图集入口。
    fun label(option: QualityOpt, short: Boolean = false) = if (live && option.kind == "gallery") "图片与实况"
        else item.pickedLabel(option, if (short) option.short else option.label)
    Box {
        Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).border(1.dp, P.borderStrong, RoundedCornerShape(12.dp))
            .clickable { open = true }.padding(horizontal = 12.dp, vertical = 10.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(selected?.let { label(it, true) } ?: "", fontSize = 14.sp, color = P.text,
                maxLines = if (selected?.kind == "audio") 3 else 2,
                overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
            LIcon(LineIcons.ChevronDown, P.text3, 18.dp)
        }
        // 选项多时（很多音轨）限制高度，其余滚动
        DropdownMenu(open, { open = false }, containerColor = P.surface, shape = RoundedCornerShape(14.dp),
            modifier = Modifier.heightIn(max = 520.dp)) {
            if (item.options.getOrNull(item.selected)?.direct == true) {
                MenuItem(LineIcons.Copy, "复制当前下载直链") {
                    open = false
                    vm.copyDirect(item) { url ->
                        ctx.getSystemService(android.content.ClipboardManager::class.java)
                            .setPrimaryClip(android.content.ClipData.newPlainText("link", url))
                    }
                }
            }
            item.options.forEachIndexed { i, o ->
                if (live && o.kind == "gallery" && i != gallery) return@forEachIndexed
                // 字体调得很大时一项会折成两行：上下留一点空，看得出哪两行是一项（一行的高度不变，菜单项最矮 48.dp）
                DropdownMenuItem(text = { Text(label(o), Modifier.padding(vertical = 7.dp), fontSize = 14.sp, color = P.text) },
                    trailingIcon = { if (i == item.selected) LIcon(LineIcons.Check, P.accent, 18.dp) },
                    onClick = { item.choose(i); open = false })
            }
        }
    }
}
