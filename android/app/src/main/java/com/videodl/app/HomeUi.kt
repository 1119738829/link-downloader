package com.videodl.app

import android.content.ClipboardManager
import android.content.Context
import android.content.Intent
import android.net.Uri
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.BorderStroke
import androidx.compose.foundation.ExperimentalFoundationApi
import androidx.compose.foundation.background
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.border
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.text.BasicTextField
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.focus.FocusRequester
import androidx.compose.ui.focus.focusRequester
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.SolidColor
import androidx.compose.ui.input.nestedscroll.NestedScrollConnection
import androidx.compose.ui.input.nestedscroll.NestedScrollSource
import androidx.compose.ui.input.nestedscroll.nestedScroll
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalFocusManager
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.TextStyle
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.Density
import androidx.compose.ui.unit.Velocity
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.edit
import kotlinx.coroutines.delay
import kotlinx.coroutines.launch

private fun clipboardText(ctx: Context): String {
    val cm = ctx.getSystemService(Context.CLIPBOARD_SERVICE) as ClipboardManager
    return cm.primaryClip?.getItemAt(0)?.coerceToText(ctx)?.toString().orEmpty()
}

// ================================================================ 侧边栏（像 Claude 手机版：打开时占满整个屏幕）

/** 只折叠侧边栏，和隐藏单个分区、历史页的筛选互不影响。 */
internal class DrawerGroups(initial: Set<String>, private val save: (Set<String>) -> Unit) {
    private var folded by mutableStateOf(initial)
    fun expanded(kind: String) = kind !in folded
    fun toggle(kind: String) {
        folded = if (expanded(kind)) folded + kind else folded - kind
        save(folded)
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
internal fun Drawer(vm: MainViewModel, page: String, onNavigate: (String) -> Unit, onNew: () -> Unit,
                   onSection: (Long) -> Unit, goHome: () -> Unit) {
    val groups = remember(vm) {
        val key = "drawer_folded"
        DrawerGroups(vm.prefs.getStringSet(key, null).orEmpty()) { folded -> vm.prefs.edit { putStringSet(key, folded) } }
    }
    Surface(color = P.bg, modifier = Modifier.fillMaxSize()) {
        Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().padding(horizontal = 14.dp)) {
            Row(Modifier.fillMaxWidth().height(72.dp).padding(start = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                Spark(26.dp)
                Spacer(Modifier.width(10.dp))
                Text("链接解析下载器", fontFamily = Serif, fontSize = 26.sp, color = P.text, maxLines = 1, modifier = Modifier.weight(1f))
                RoundIcon(LineIcons.Search, { onNavigate("search") }, size = 46.dp, iconSize = 24.dp, tint = P.text)
            }
            LazyColumn(Modifier.weight(1f)) {
                item {
                    val active = vm.tasks.count { it.active } + PanEngine.activeCount
                    DrawerItem(LineIcons.Download, "下载", page == "tasks", if (active > 0) "$active" else "") { onNavigate("tasks") }
                    DrawerItem(LineIcons.Star, "收藏夹", page == "favorites") { onNavigate("favorites") }
                    DrawerItem(LineIcons.Clock, "历史记录", page == "history" && vm.historySection < 0 && vm.historyMode == "parses") {
                        vm.showSection(-1); onNavigate("history")
                    }
                    DrawerItem(LineIcons.Settings, "设置", page == "settings") { onNavigate("settings") }
                    DrawerItem(LineIcons.Help, "新手帮助", page == "help") { onNavigate("help") }
                    Box(Modifier.padding(vertical = 12.dp).fillMaxWidth().height(1.dp).background(P.border))
                }
                // 视频分区：下载好的视频；网盘分区：网盘分享的解析记录（点开后点一下就再解析）
                for ((kind, title) in listOf("video" to "视频分区", "pan" to "网盘分区")) {
                    val expanded = groups.expanded(kind)
                    item(key = "head-$kind") {
                        Row(Modifier.padding(top = if (kind == "pan") 8.dp else 0.dp), verticalAlignment = Alignment.CenterVertically) {
                            Row(Modifier.weight(1f).clip(RoundedCornerShape(12.dp))
                                .clickable(role = Role.Button, onClickLabel = if (expanded) "收起" else "展开") { groups.toggle(kind) }
                                .semantics { stateDescription = if (expanded) "已展开" else "已收起" }
                                .heightIn(min = 48.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                                LIcon(if (expanded) LineIcons.ChevronDown else LineIcons.ChevronRight, P.text3, 19.dp)
                                Spacer(Modifier.width(8.dp))
                                Text(title, fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = P.text3)
                            }
                            RoundIcon(LineIcons.Plus, {
                                if (!groups.expanded(kind)) groups.toggle(kind)
                                vm.sectionEditor = SectionEdit(null, null, kind)
                            }, size = 48.dp, iconSize = 19.dp, modifier = Modifier.semantics { contentDescription = "新建$title" })
                        }
                    }
                    if (expanded) items(vm.sections.filter { it.kind == kind && !it.hidden }, key = { "s${it.id}" }) { s ->
                        DrawerItem(LineIcons.named(s.icon), s.name, page == "history" && vm.historySection == s.id,
                            trailing = if (s.count > 0) "${s.count}" else "",
                            onLongClick = { vm.sectionEditor = SectionEdit(s, null, s.kind) }) {
                            onSection(s.id)
                        }
                    }
                }
                item {
                    fun recent(pick: Boolean) {
                        vm.historyModel.showRecent(pick)
                        onNavigate("history")
                    }
                    Row(Modifier.padding(top = 8.dp).fillMaxWidth().clip(RoundedCornerShape(12.dp))
                        .combinedClickable(role = Role.Button, onClickLabel = "查看全部下载记录", onLongClickLabel = "多选下载记录",
                            onClick = { recent(false) }, onLongClick = { recent(true) })
                        .heightIn(min = 48.dp).padding(horizontal = 10.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text("最近下载", fontSize = 14.sp, fontWeight = FontWeight.SemiBold, color = P.text3,
                            modifier = Modifier.weight(1f))
                        LIcon(LineIcons.ChevronRight, P.text3, 19.dp)
                    }
                    if (vm.recent.isEmpty() && LocalShowTips.current) Text("下载好的视频会出现在这里", fontSize = 14.sp, color = P.text4,
                        modifier = Modifier.padding(10.dp))
                }
                items(vm.recent, key = { "r${it.id}" }) { h -> RecentRow(h, vm, goHome) }
            }
            Row(Modifier.fillMaxWidth().padding(vertical = 12.dp), verticalAlignment = Alignment.CenterVertically) {
                val b = vm.bili
                Box(Modifier.clip(CircleShape).clickable { onNavigate("settings") }) {
                    Avatar(if (b?.loggedIn == true) b.name else vm.nickname, 44.dp, image = vm.avatar)
                }
                Spacer(Modifier.weight(1f))
                PrimaryButton("解析新链接", icon = LineIcons.Plus, onClick = onNew)
            }
        }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun DrawerItem(icon: androidx.compose.ui.graphics.vector.ImageVector, text: String, selected: Boolean,
                       badge: String = "", trailing: String = "", onLongClick: (() -> Unit)? = null, onClick: () -> Unit) {
    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp)).background(if (selected) P.selected else Color.Transparent)
        .combinedClickable(onClick = onClick, onLongClick = onLongClick).padding(horizontal = 10.dp, vertical = 13.dp),
        verticalAlignment = Alignment.CenterVertically) {
        LIcon(icon, P.text, 22.dp)
        Spacer(Modifier.width(16.dp))
        Text(text, fontSize = 17.sp, color = P.text, maxLines = 1, overflow = TextOverflow.Ellipsis, modifier = Modifier.weight(1f))
        if (badge.isNotEmpty()) Text(badge, color = Color.White, fontSize = 12.sp, fontWeight = FontWeight.SemiBold,
            modifier = Modifier.clip(CircleShape).background(P.brand).padding(horizontal = 8.dp, vertical = 1.dp))
        else if (trailing.isNotEmpty()) Text(trailing, color = P.text4, fontSize = 14.sp)
    }
}

/** 侧边栏「最近下载」的一行：点一下打开，长按出菜单（重命名、移至分区……） */
@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun RecentRow(h: HistoryRecord, vm: MainViewModel, goHome: () -> Unit) {
    val ctx = LocalContext.current
    var menu by remember { mutableStateOf(false) }
    Box {
        Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(10.dp))
                .combinedClickable(onClick = { openRecord(ctx, h, vm) }, onLongClick = { menu = true })
                .padding(horizontal = 10.dp, vertical = 11.dp), verticalAlignment = Alignment.CenterVertically) {
            Text(h.title, fontSize = 15.sp, color = if (h.exists) P.text else P.text3, maxLines = 1, overflow = TextOverflow.Ellipsis,
                modifier = Modifier.weight(1f))
            vm.cloud.status("rec:${h.id}")?.takeIf { it.first != "已传到云盘" }?.let { (t, col) ->
                Text("  " + t.removePrefix("云盘 "), fontSize = 12.sp, color = col, maxLines = 1)
            }
        }
        RecordMenu(h, vm, menu, { menu = false }, goHome)
    }
}

internal fun openRecord(ctx: Context, h: HistoryRecord, vm: MainViewModel) {
    if (h.exists) openSaved(ctx, h.uri, vm, h.quality)
    else vm.toast("文件已被删除，可以长按选「重新解析」再下载一次")
}

/** 打开以前下载的文件：记录里没存类型，问系统（视频、音频、图文的图片、GIF 都有）。小说看清晰度那一栏就知道 */
internal fun openSaved(ctx: Context, uri: String, vm: MainViewModel, quality: String) {
    val u = Uri.parse(uri)
    openUri(ctx, u, bookMime(quality).ifEmpty { runCatching { ctx.contentResolver.getType(u) }.getOrNull() ?: "video/*" }, vm)
}

/** 一条下载记录的菜单（侧边栏、历史记录、搜索通用） */
@Composable
internal fun RecordMenu(h: HistoryRecord, vm: MainViewModel, expanded: Boolean, onDismiss: () -> Unit, goHome: () -> Unit) {
    val ctx = LocalContext.current
    DropdownMenu(expanded, onDismiss, containerColor = P.surface, shape = RoundedCornerShape(14.dp)) {
        if (h.exists) MenuItem(if (h.isText) LineIcons.Book else LineIcons.PlayCircle, "打开") {
            onDismiss(); openRecord(ctx, h, vm)
        }
        MenuItem(LineIcons.Info, "详细信息") { onDismiss(); vm.detailsOf = h }
        MenuItem(LineIcons.Edit, "重命名") { onDismiss(); vm.renaming = h }
        MenuItem(LineIcons.FolderMove, "移至分区") { onDismiss(); vm.moving = h }
        if (h.url.isNotEmpty()) MenuItem(LineIcons.Refresh, "重新解析") { onDismiss(); vm.submitUrls(listOf(h.url), renew = true); goHome() }
        if (commentSupported(h.url)) MenuItem(LineIcons.Chat, "抓取评论") { onDismiss(); vm.openComments(h.url, h.title) }
        if (expanded && vm.cloud.loggedIn) {
            val fileId = remember(h.id) { vm.cloud.uploadedId(h.uri) }
            if (fileId.isNotEmpty()) MenuItem(LineIcons.CloudUp, "在谷歌云盘中查看") {
                onDismiss(); openWeb(ctx, "https://drive.google.com/file/d/$fileId/view")
            } else if (h.exists) MenuItem(LineIcons.CloudUp, "上传到谷歌云盘") { onDismiss(); vm.cloud.uploadRecord(h) }
            if (vm.cloud.groups["rec:${h.id}"]?.state == TaskStatus.FAILED) MenuItem(LineIcons.Refresh, "重试上传到云盘") {
                onDismiss(); vm.cloud.retry("rec:${h.id}")
            }
        }
        MenuItem(LineIcons.Trash, "删除记录", P.err) { onDismiss(); vm.deleteHistory(h) }
    }
}

// ================================================================ 首页：问候语 / 解析结果 + 底部输入框

@Composable
internal fun HomeScreen(vm: MainViewModel, focus: FocusRequester, openDrawer: () -> Unit, goTasks: () -> Unit) {
    val empty = (vm.items.isEmpty() && vm.pan.shares.isEmpty() && vm.tg.shares.isEmpty()) || vm.fresh
    val results = rememberLazyListState()
    val awayFromTop by remember(results) { derivedStateOf { results.firstVisibleItemIndex > 0 } }
    val scope = rememberCoroutineScope()
    Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
        Row(Modifier.fillMaxWidth().height(56.dp).padding(horizontal = 6.dp), verticalAlignment = Alignment.CenterVertically) {
            RoundIcon(LineIcons.Menu, openDrawer, size = 46.dp, iconSize = 26.dp, tint = P.text)
            Spacer(Modifier.weight(1f))
            if (!empty && awayFromTop) {
                OutlineButton("回到顶部", icon = LineIcons.ArrowUp, color = P.text2) {
                    scope.launch { results.scrollToItem(0) }
                }
                Spacer(Modifier.weight(1f))
            }
            val active = vm.tasks.count { it.active } + PanEngine.activeCount
            Box {
                RoundIcon(LineIcons.Download, goTasks, size = 46.dp, iconSize = 24.dp, tint = P.text)
                // 行高不写就是正文的 24，角标会被拉成竖着的椭圆。最小宽度跟着行高走，字调大了也还是圆的
                if (active > 0) Text("$active", color = Color.White, fontSize = 10.sp, lineHeight = 16.sp, fontWeight = FontWeight.Bold,
                    textAlign = TextAlign.Center,
                    modifier = Modifier.align(Alignment.TopEnd).padding(top = 6.dp, end = 4.dp).clip(CircleShape)
                        .background(P.brand).widthIn(min = with(LocalDensity.current) { 16.sp.toDp() }).padding(horizontal = 4.dp))
            }
        }
        // 有新版本：不弹窗打断，只在这里放一条小提示，点开才显示更新窗口
        vm.appBanner?.let { rel ->
            Row(Modifier.padding(horizontal = 14.dp, vertical = 2.dp).fillMaxWidth().clip(RoundedCornerShape(14.dp))
                .background(P.tintAccent).clickable { vm.showAppUpdate = true }.padding(start = 14.dp, end = 4.dp),
                verticalAlignment = Alignment.CenterVertically) {
                Spark(16.dp)
                Spacer(Modifier.width(8.dp))
                Text(updateBanner(rel), fontSize = 14.sp, color = P.accent, modifier = Modifier.weight(1f))
                if (AppUpdate.phaseOf(rel) != AppUpdate.Phase.DOWNLOADING && AppUpdate.phaseOf(rel) != AppUpdate.Phase.HELD)
                    RoundIcon(LineIcons.X, { vm.appBannerHidden = true }, size = 38.dp, iconSize = 16.dp, tint = P.accent)
                else Spacer(Modifier.height(38.dp))
            }
        }
        Box(Modifier.weight(1f).fillMaxWidth()) {
            if (empty) EmptyHome(vm) else ResultList(vm, results)
        }
        Composer(vm, focus)
    }
}

/** 星芒和问候语是第一项。冷启动异步读完上次的记录时，仅在下方加按钮，不重新居中整组。 */
internal val HomeGreetingArrangement = object : Arrangement.Vertical {
    override fun Density.arrange(totalSize: Int, sizes: IntArray, outPositions: IntArray) {
        if (sizes.isEmpty()) return
        // 让出一行按钮及间距。使用问候语实测高度，昵称换行和系统大字都能保持原位。
        val room = 38.dp.roundToPx() + 24.sp.roundToPx()
        var y = ((totalSize - sizes.first()) / 2 - room).coerceIn(0, (totalSize - sizes.sum()).coerceAtLeast(0))
        sizes.forEachIndexed { i, h ->
            outPositions[i] = y
            y += h
        }
    }
}

@Composable
private fun EmptyHome(vm: MainViewModel) {
    BoxWithConstraints(Modifier.fillMaxSize().padding(horizontal = 28.dp)) {
        Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()).heightIn(min = maxHeight),
            verticalArrangement = HomeGreetingArrangement, horizontalAlignment = Alignment.CenterHorizontally) {
            Column(horizontalAlignment = Alignment.CenterHorizontally) {
                Spark(46.dp, busy = !vm.ready)
                Spacer(Modifier.height(18.dp))
                Text(vm.greeting, fontFamily = Serif, fontSize = 30.sp, lineHeight = 40.sp, color = P.text,
                    textAlign = TextAlign.Center)
            }
            val n = vm.items.size + vm.pan.shares.size + vm.tg.shares.size
            val last = vm.kept.count
            val action = Modifier.padding(top = 22.dp)
            if (vm.fresh && n > 0) {
                OutlineButton("回到刚才的 $n 个解析结果", action, icon = LineIcons.List) { vm.backToResults() }
            } else if (last > 0) {
                OutlineButton("回到上次的 $last 个解析结果", action, icon = LineIcons.List) { vm.openKept() }
            }
        }
    }
}

/** 单卡可以单独暂停。批量超过半秒才显示总开关，免得闪一下。 */
@Composable
private fun PauseRow(vm: MainViewModel) {
    val queued = vm.queuedCount
    val active = vm.pausableCount
    val paused = vm.pausedCount
    val pause = queued > 0 || paused == 0 && active > 1
    val verify = rememberVerify(vm)
    var shown by remember { mutableStateOf(false) }
    LaunchedEffect(active > 1, paused > 0) {
        if (active > 1 && paused == 0) delay(500)
        shown = active > 1 || paused > 0
    }
    vm.stopped?.let { stop ->       // 网站要人机验证、说太频繁，自己停住的
        val held = if (stop.gate) vm.items.count { it.waitsFor(stop.site) } else vm.items.toGoOn(stop.site).size
        Row(Modifier.fillMaxWidth().padding(start = 4.dp, top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
            val hint = if (stop.gate) "，$held 个先停着" else "，过几分钟再继续"
            Text(stop.head + hint, fontSize = 13.sp, color = P.text2, modifier = Modifier.weight(1f))
            if (stop.gate) verifySite(stop.url, stop.site)?.let { PrimaryButton("去验证", icon = LineIcons.User) { verify(it, stop.url, stop.page) } }
            // 下面那个是「暂停解析」，或者会把用户自己停的也一起继续：这里只管因为它停住的
            else if (queued > 0 || held < paused) OutlineButton("继续解析", icon = LineIcons.Play) { vm.resumeParsing(stop.site) }
        }
    }
    if (!shown || active < 2 && paused == 0) return
    Row(Modifier.fillMaxWidth().padding(start = 4.dp, top = 8.dp), verticalAlignment = Alignment.CenterVertically) {
        val status = when {
            queued > 0 -> "排队中 $queued 个" + if (paused > 0) " · 已暂停 $paused 个" else ""
            pause -> "可暂停 $active 个"
            else -> "已暂停 $paused 个"
        }
        Text(status, fontSize = 13.sp, color = P.text2, modifier = Modifier.weight(1f))
        if (pause) OutlineButton("暂停解析", icon = LineIcons.Pause) { vm.pauseParsing() }
        else OutlineButton("继续解析", icon = LineIcons.Play) { vm.resumeParsing() }
    }
}

@Composable
private fun BatchQualityDialog(vm: MainViewModel, close: () -> Unit) {
    var cap by rememberSaveable { mutableIntStateOf(vm.defaultRes) }
    var save by rememberSaveable { mutableStateOf(vm.saveData) }
    var open by remember { mutableStateOf(false) }
    val plan = qualityBatch(vm.items, cap, save)
    AlertDialog(onDismissRequest = close, containerColor = P.surface, shape = RoundedCornerShape(22.dp),
        title = { Text("批量画质", color = P.text, fontSize = 20.sp, fontWeight = FontWeight.SemiBold) },
        text = {
            Column(Modifier.fillMaxWidth().verticalScroll(rememberScrollState()), verticalArrangement = Arrangement.spacedBy(12.dp)) {
                Row(Modifier.fillMaxWidth().clickable { open = true }, verticalAlignment = Alignment.CenterVertically) {
                    Text("分辨率上限", Modifier.weight(1f), fontSize = 15.sp, color = P.text)
                    DropChoice(VIDEO_RESOLUTIONS + (0 to "不限"), cap, open, { open = false }) { cap = it }
                }
                Choice(QUALITY_PREFERENCES, save) { save = it }
                Text(if (save) "上限内选最高档。同档优先普通版，只有原画也不降档。"
                     else "上限内选最高档。同档优先原画或高码率版。",
                     fontSize = 13.sp, lineHeight = 19.sp, color = P.text2)
                Column(Modifier.fillMaxWidth().background(P.subtle, RoundedCornerShape(14.dp)).padding(14.dp),
                    verticalArrangement = Arrangement.spacedBy(6.dp)) {
                    val size = when {
                        plan.bytes == 0L -> ""
                        plan.unknown > 0 -> "已知约 " + fmtSize(plan.bytes)
                        else -> "共约 " + fmtSize(plan.bytes)
                    }
                    val action = if (plan.adjustments > 0) "将调整 ${plan.adjustments} 个" else "与当前选择相同"
                    Text("${plan.picks.size} 个视频 · $action", fontSize = 15.sp, color = P.text, fontWeight = FontWeight.SemiBold)
                    if (size.isNotEmpty()) {
                        val change = plan.byteChange ?: 0
                        val diff = when {
                            change < 0 -> " · 预计少下 " + fmtSize(-change)
                            change > 0 -> " · 预计多下 " + fmtSize(change)
                            else -> ""
                        }
                        Text(size + diff, fontSize = 13.sp, color = P.text2)
                    }
                    plan.breakdown.forEach { Text(it, fontSize = 13.sp, lineHeight = 19.sp, color = P.text2) }
                    if (plan.unknown > 0) Text("${plan.unknown} 个大小未知", fontSize = 13.sp, color = P.text2)
                    if (plan.above > 0) Text("${plan.above} 个超过上限，已选最低档", fontSize = 13.sp, color = P.accent)
                }
                Text("只改这批视频，不改默认设置。之后仍可逐个调整。", fontSize = 13.sp, lineHeight = 19.sp, color = P.text2)
            }
        },
        dismissButton = { TextButton(onClick = close) { Text("取消", color = P.text2) } },
        confirmButton = {
            PrimaryButton("应用", enabled = plan.picks.isNotEmpty()) {
                if (plan.applyTo(vm.items)) {
                    close()
                    vm.toast("已为 ${plan.picks.size} 个视频选择画质")
                } else vm.toast("视频列表有变化，请重新确认")
            }
        })
}

@Composable
private fun ResultList(vm: MainViewModel, list: LazyListState) {
    val cards = vm.cards
    var choosingQuality by rememberSaveable { mutableStateOf(false) }
    if (choosingQuality) BatchQualityDialog(vm) { choosingQuality = false }
    val doors = rememberCardDoors(vm)
    // 加了链接就滚过去：页面停在下面时（一张 Telegram 卡片就可能有几十屏高），新卡片加在屏幕外面，看着像没反应
    LaunchedEffect(vm.reveal) {
        val card = vm.reveal ?: return@LaunchedEffect
        try {
            val at = cards.indexOf(card)        // 第 0 项是「解析结果」那一行
            if (at >= 0) list.scrollToItem(if (at == 0) 0 else at + 1)
        } finally {
            if (vm.reveal === card) vm.reveal = null
        }
    }
    LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(start = 14.dp, end = 14.dp, top = 2.dp, bottom = 12.dp),
        verticalArrangement = Arrangement.spacedBy(12.dp)) {
        item {
            val batch = vm.items.size > 1 && vm.items.any { it.canSetQuality }
            val completing = vm.ksService.pending(vm.items)
            Column { Row(verticalAlignment = Alignment.CenterVertically, modifier = Modifier.padding(start = 4.dp)) {
                val ok = vm.items.count { it.state == "ok" }
                val shares = vm.pan.shares
                val channels = vm.tg.shares
                val busy = vm.items.count { it.state == "parsing" && (it.begun || !it.canPause) } + shares.count { it.state == "opening" } +
                    channels.count { it.state == "opening" }
                val failed = vm.failedCount
                val unseen = vm.unseenCount
                val retrying = vm.retryCount
                Column(Modifier.weight(1f)) {
                    Text("解析结果", fontSize = 16.sp, fontWeight = FontWeight.SemiBold, color = P.text)
                    val lists = vm.items.count { it.state == "list" }
                    val total = vm.items.size - lists
                    val galleries = vm.items.count { it.state == "ok" && it.gallery.isNotEmpty() }
                    val unit = when {
                        vm.items.any { it.platform == FANQIE.name || it.loginSite == FANQIE.key } -> "个作品"
                        vm.items.any { it.platform == "Pixiv" || it.loginSite == PIXIV.key } -> "个作品"
                        galleries == 0 -> "个视频"
                        galleries == total -> "篇图文"
                        else -> "个作品"
                    }
                    Text(listOfNotNull(if (total > 0) "$ok / $total $unit" else null,
                        if (lists > 0) "$lists 个列表" else null,
                        shares.count { it.originalProvider != "torrent" }.let { n -> if (n > 0) "$n 个网盘分享" else null },
                        shares.count { it.originalProvider == "torrent" }.let { n -> if (n > 0) "$n 个种子" else null },
                        if (channels.isNotEmpty()) "${channels.size} 个 Telegram 对话" else null).joinToString(" · ") +
                        (if (retrying > 0) " · 重试中 $retrying 个" else if (busy > 0) " · 正在解析 $busy 个" else "") + (if (failed > 0 && cards.size > 1) " · $failed 个没成功" else "") +
                        if (unseen > 0 && cards.size > 1) " · $unseen 个没查全画质" else "",
                        fontSize = 12.sp, color = P.text3)
                }
                if (failed + unseen + retrying > 0) RoundIcon(LineIcons.Refresh, { vm.retryFailed() }, size = 38.dp, iconSize = 19.dp,
                    enabled = retrying == 0, modifier = Modifier.semantics {
                        contentDescription = if (retrying > 0) "重试中 $retrying 个" else "重试失败和没查全画质的 ${failed + unseen} 个"
                    })
                RoundIcon(LineIcons.Trash, { vm.clearItems() }, size = 38.dp, iconSize = 19.dp)
                if (!batch) {
                    Spacer(Modifier.width(4.dp))
                    PrimaryButton("全部下载", icon = LineIcons.Download, enabled = completing == 0 &&
                        (ok > 0 || shares.any { it.readyForBatch } || channels.any { it.readyForBatch })) { vm.downloadAll() }
                }
            }
            if (batch) Row(Modifier.fillMaxWidth().padding(top = 8.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.spacedBy(10.dp, Alignment.End)) {
                OutlineButton("批量画质", icon = LineIcons.Film) { choosingQuality = true }
                PrimaryButton("全部下载", icon = LineIcons.Download, enabled = completing == 0) { vm.downloadAll() }
            }
            if (completing > 0) Text("正在为 $completing 个作品补全实况，完成后可全部下载",
                color = P.text2, fontSize = 13.sp, modifier = Modifier.padding(top = 6.dp))
            PauseRow(vm) }
        }
        items(cards, key = { it.cardKey }, contentType = { it::class }) {
            when (it) {
                is TgShare -> TgShareCard(it, vm)
                is PanShare -> PanShareCard(it, vm)
                is VideoItem -> VideoCard(it, vm, doors)
            }
        }
        // 重开以后没点「回到上次的」，先解析了别的：上次的在最下面等着
        val last = vm.kept.count
        if (last > 0) item(key = "kept") {
            Box(Modifier.fillMaxWidth(), contentAlignment = Alignment.Center) {
                OutlineButton("还有上次的 $last 个解析结果", icon = LineIcons.List) { vm.openKept() }
            }
        }
    }
}

/** Claude 式输入框：圆角大框，左下「+」和选项胶囊，右下操作按钮（空着时一键粘贴解析，有字时变成橙色发送箭头）。 */
@OptIn(ExperimentalMaterial3Api::class, ExperimentalLayoutApi::class)
@Composable
private fun Composer(vm: MainViewModel, focus: FocusRequester) {
    val ctx = LocalContext.current
    val focusManager = LocalFocusManager.current
    // 键盘收起后输入框要放开焦点：不然之后每关掉一个弹窗，键盘都会自己弹出来
    val keyboardShown = WindowInsets.isImeVisible
    LaunchedEffect(keyboardShown) { if (!keyboardShown) focusManager.clearFocus() }
    var text by rememberSaveable { mutableStateOf("") }
    var showKsSettings by remember { mutableStateOf(false) }
    if (showKsSettings) KsSettingsDialog(vm) { showKsSettings = false }
    var plusMenu by remember { mutableStateOf(false) }
    var sheet by remember { mutableStateOf(false) }
    val pickTorrent = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri?.let { vm.openTorrentFile(it) }
    }
    val pickKsCatalog = rememberLauncherForActivityResult(ActivityResultContracts.OpenDocument()) { uri ->
        uri?.let { vm.importKsCatalog(it) }
    }
    val photos = remember { ActivityResultContracts.OpenMultipleDocuments() }
    val pickMotion = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) { result ->
        vm.motionImport.start(photos.parseResult(result.resultCode, result.data))
    }
    fun pasteAndParse() {
        val clip = clipboardText(ctx)
        if (clip.isBlank()) vm.toast("剪贴板里没有文字，先去 App 里复制链接") else vm.submitHome(clip)
    }
    Surface(shape = RoundedCornerShape(26.dp), color = P.surface, border = BorderStroke(1.dp, P.border), shadowElevation = 3.dp,
        modifier = Modifier.fillMaxWidth().padding(start = 10.dp, end = 10.dp, top = 6.dp, bottom = 8.dp)) {
        Column(Modifier.padding(start = 16.dp, end = 10.dp, top = 14.dp, bottom = 10.dp)) {
            BasicTextField(value = text, onValueChange = { text = it }, maxLines = 5,
                textStyle = TextStyle(fontFamily = Sans, fontSize = 16.sp, color = P.text, lineHeight = 22.sp), cursorBrush = SolidColor(P.accent),
                modifier = Modifier.fillMaxWidth().focusRequester(focus),
                decorationBox = { inner ->
                    Box {
                        if (text.isEmpty()) Text("粘贴链接或分享文字…", fontSize = 16.sp, color = P.text4, maxLines = 1,
                            overflow = TextOverflow.Ellipsis)
                        inner()
                    }
                })
            val access = vm.ksService.saved
            if (remember(text, access) { access.showAutoHint(text) }) {
                Text("快手图片缺少实况时，第三方服务（${access.provider}）会收到公开链接和 IP，不发送登录凭据。点此关闭或修改",
                    Modifier.fillMaxWidth().clickable(role = Role.Button) {
                        if (vm.ready) showKsSettings = true else vm.toast("正在读取设置，请稍后再试")
                    }.padding(top = 6.dp), color = P.accent, fontSize = 12.sp, lineHeight = 18.sp)
            }
            Spacer(Modifier.height(12.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                Box {
                    RoundIcon(LineIcons.Plus, { plusMenu = true }, style = "outline", size = 38.dp, iconSize = 20.dp)
                    DropdownMenu(plusMenu, { plusMenu = false }, containerColor = P.surface, shape = RoundedCornerShape(14.dp)) {
                        MenuItem(LineIcons.Clipboard, "粘贴剪贴板里的链接") { plusMenu = false; pasteAndParse() }
                        MenuItem(LineIcons.Qr, "扫二维码 / 识别图片") { plusMenu = false; vm.showQrScanner = true }
                        MenuItem(LineIcons.Film, "提取实况视频") {
                            plusMenu = false
                            // LIVP 可能被标成压缩包或未知文件，选完只看本机原文件的实际格式。
                            val intent = photos.createIntent(ctx, arrayOf("*/*")).putExtra(Intent.EXTRA_LOCAL_ONLY, true)
                            runCatching { pickMotion.launch(intent) }.onFailure { vm.toast("无法打开系统文件选择器") }
                        }
                        MenuItem(LineIcons.Settings, "下载选项") { plusMenu = false; sheet = true }
                        MenuItem(LineIcons.Globe, "网站登录信息") { plusMenu = false; vm.showCookieManager = true }
                        MenuItem(LineIcons.BrandTelegram, "我的 Telegram 对话") { plusMenu = false; vm.tg.openPicker() }
                        MenuItem(LineIcons.BrandDouyin, "我的抖音收藏夹") { plusMenu = false; vm.openFavorites(douyin = true) }
                        MenuItem(LineIcons.Book, "我的番茄书架") { plusMenu = false; vm.openFanqieShelf() }
                        MenuItem(LineIcons.BrandKuaishou, "导入快手选集清单") {
                            plusMenu = false
                            runCatching { pickKsCatalog.launch(arrayOf("text/plain")) }
                                .onFailure { vm.toast("无法打开系统文件选择器") }
                        }
                        if (vm.bili?.loggedIn == true)
                            MenuItem(LineIcons.BrandBilibili, "我的 B站 收藏夹") { plusMenu = false; vm.openFavorites(douyin = false) }
                        MenuItem(LineIcons.Magnet, "打开种子文件（.torrent）") {
                            plusMenu = false
                            pickTorrent.launch(arrayOf("application/x-bittorrent", "application/octet-stream", "*/*"))
                        }
                    }
                }
                Spacer(Modifier.width(8.dp))
                // 仅音频时不生成弹幕版（弹幕是画在画面上的），胶囊上也不写
                val quality = when {
                    vm.wantAudioOnly -> if (vm.preferMp3) "仅音频 · MP3" else "仅音频"
                    vm.defaultRes > 0 -> VIDEO_RESOLUTIONS[vm.defaultRes]
                    else -> null
                }
                val summary = listOfNotNull(quality, if (vm.wantSubs) "字幕" else null,
                    if (vm.wantCover) "封面" else null, if (vm.wantDanmaku && !vm.wantAudioOnly) "弹幕版" else null)
                    .joinToString(" · ").ifEmpty { "仅视频" }
                Box(Modifier.weight(1f).padding(end = 8.dp)) {
                    Row(Modifier.clip(CircleShape).background(P.chip).clickable { sheet = true }
                        .padding(start = 14.dp, end = 10.dp, top = 8.dp, bottom = 8.dp), verticalAlignment = Alignment.CenterVertically) {
                        Text(summary, fontSize = 14.sp, color = P.text2, maxLines = 1, overflow = TextOverflow.Ellipsis,
                            modifier = Modifier.weight(1f, fill = false))
                        Spacer(Modifier.width(4.dp))
                        LIcon(LineIcons.ChevronDown, P.text3, 16.dp)
                    }
                }
                if (text.isBlank()) RoundIcon(LineIcons.Clipboard, { pasteAndParse() }, style = "primary", size = 40.dp, iconSize = 20.dp)
                else RoundIcon(LineIcons.ArrowUp, { vm.submitHome(text); text = ""; focusManager.clearFocus() }, style = "accent",
                    size = 40.dp, iconSize = 21.dp)
            }
        }
    }
    // 有用户反馈：选项比屏幕稍高时，滑到底继续往上拖面板会来回抖（面板的展开位置、高度和里面的滚动互相影响）。
    // 所以：一打开就全展开（不停在半屏），高度固定为可用高度的 90%（顶部不碰状态栏），
    // 里面滚到底以后剩下的上拖距离自己吃掉、不交给面板；往下拖照样能把面板拖下去关掉
    if (sheet) ModalBottomSheet(onDismissRequest = { sheet = false }, containerColor = P.bg,
        sheetState = rememberModalBottomSheetState(skipPartiallyExpanded = true)) {
        Column(Modifier.fillMaxHeight(0.9f).nestedScroll(KeepUpwardScroll)
            .padding(start = 16.dp, end = 16.dp, bottom = 28.dp).verticalScroll(rememberScrollState()),
            verticalArrangement = Arrangement.spacedBy(16.dp)) {
            Text("下载选项", fontSize = 18.sp, fontWeight = FontWeight.SemiBold, color = P.text,
                modifier = Modifier.padding(start = 6.dp))
            DownloadOptions(vm)
            SettingsGroup("后台与流量") { BackgroundRows(vm) }
        }
    }
}

/** 底部面板里的滚动内容：滚到底后剩下的「往上拖 / 往上甩」自己吃掉，不交给外层面板（往下的照常交给面板，好拖下去关掉） */
val KeepUpwardScroll = object : NestedScrollConnection {
    override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset =
        if (available.y < 0f) Offset(0f, available.y) else Offset.Zero

    override suspend fun onPostFling(consumed: Velocity, available: Velocity): Velocity =
        if (available.y < 0f) Velocity(0f, available.y) else Velocity.Zero
}

@Composable
internal fun MenuItem(icon: androidx.compose.ui.graphics.vector.ImageVector, text: String, color: Color = P.text, onClick: () -> Unit) {
    DropdownMenuItem(text = { Text(text, color = color, fontSize = 15.sp) }, onClick = onClick,
        leadingIcon = { LIcon(icon, if (color == P.text) P.text2 else color, 19.dp) })
}
