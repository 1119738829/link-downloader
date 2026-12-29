package com.videodl.app

import android.content.ClipData
import android.content.ClipboardManager
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.combinedClickable
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.LazyRow
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.foundation.verticalScroll
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.toggleableState
import androidx.compose.ui.state.ToggleableState
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp

/** 分享参数不同或同一链接解析出好几个作品，星标都跟着同一条收藏变。 */
@Composable
internal fun FavoriteButton(card: ResultCard, model: FavoriteModel) {
    val item = card.favoriteLink() ?: return
    DisposableEffect(model, item.url) {
        model.watch(item.url)
        onDispose { model.unwatch(item.url) }
    }
    val marked = model.marked(item.url)
    RoundIcon(if (marked) LineIcons.StarFilled else LineIcons.Star, { model.toggle(item) }, size = 40.dp, iconSize = 24.dp,
        tint = if (marked) P.accent else P.text2, enabled = !model.writing,
        modifier = Modifier.semantics {
            contentDescription = if (marked) "取消收藏" else "收藏"
            toggleableState = if (marked) ToggleableState.On else ToggleableState.Off
        })
}

private sealed interface FavoriteDialog {
    /** 没指定要移动的链接时管理分类，有链接时选择目标分类。 */
    data class Folders(val urls: Set<String> = emptySet()) : FavoriteDialog
    data class Name(val folder: FavoriteFolder? = null, val link: FavoriteLink? = null, val urls: Set<String> = emptySet()) : FavoriteDialog
    data class Delete(val folder: FavoriteFolder) : FavoriteDialog
    data class Remove(val urls: Set<String>) : FavoriteDialog
    data object Clear : FavoriteDialog
}

@Composable
internal fun FavoritesScreen(vm: MainViewModel, back: () -> Unit) {
    val model = vm.favorites
    LaunchedEffect(model) { model.refresh() }
    val book = model.book
    var folder by rememberSaveable { mutableIntStateOf(-1) }
    var order by rememberSaveable { mutableStateOf(FavoriteOrder.RECENT) }
    var query by remember { mutableStateOf("") }
    var selection by remember { mutableStateOf<Set<String>?>(null) }
    var dialog by remember { mutableStateOf<FavoriteDialog?>(null) }
    val selected = selection
    val leave = { if (selected != null) selection = null else back() }
    BackHandler(enabled = selected != null, onBack = leave)
    fun open(item: FavoriteLink, renew: Boolean = false) {
        vm.openFavorite(item.url, renew)
        back()
    }
    fun choose(id: Int) {
        folder = id
        selection = null
    }
    fun edit(next: FavoriteDialog?) { dialog = next }
    Column(Modifier.fillMaxSize().statusBarsPadding().navigationBarsPadding().imePadding()) {
        TopBar(if (selected == null) "收藏夹" else "已选 ${selected.size} 条", leave) {
            if (selected != null) TextButton(onClick = leave) { Text("取消") }
            else if (book != null) TextButton(onClick = { edit(FavoriteDialog.Folders()) }) {
                Text("管理分类", autoSize = ButtonText, maxLines = 1)
            }
        }
        if (model.loadFailed) {
            TextButton(onClick = model::refresh, modifier = Modifier.align(Alignment.CenterHorizontally)) { Text("加载失败，点此重试") }
        } else if (book == null) LinearProgressIndicator(Modifier.fillMaxWidth(), color = P.accent)
        if (book == null) return@Column
        val current = folder.takeIf { it in book.byId } ?: -1
        val shown = remember(book, current, query, order) { book.filtered(current, query, order) }
        val list = rememberLazyListState()
        val chips = rememberLazyListState()
        LaunchedEffect(current, query, order) { list.scrollToItem(0) }
        if (selected == null) {
            LaunchedEffect(current, book.folders) {
                val index = book.folders.indexOfFirst { it.id == current } + 1
                val area = chips.layoutInfo
                val at = area.visibleItemsInfo.firstOrNull { it.index == index }
                if (at == null || at.offset < 0 || at.offset + at.size > area.viewportEndOffset - area.afterContentPadding)
                    chips.scrollToItem(index)
            }
            Row(Modifier.padding(start = 16.dp, end = 8.dp, top = 6.dp, bottom = 6.dp), verticalAlignment = Alignment.CenterVertically) {
                SearchField(query, { query = it }, "搜索标题、作者、平台或链接", Modifier.weight(1f))
                Box {
                    var menu by remember { mutableStateOf(false) }
                    RoundIcon(LineIcons.Sliders, { menu = true }, size = 44.dp,
                        modifier = Modifier.semantics { contentDescription = "排序，${order.label}" })
                    DropdownMenu(menu, { menu = false }, containerColor = P.surface, shape = RoundedCornerShape(14.dp)) {
                        FavoriteOrder.entries.forEach { option ->
                            DropdownMenuItem(text = { Text(option.label, color = P.text) },
                                trailingIcon = { if (option == order) LIcon(LineIcons.Check, P.accent) },
                                onClick = { order = option; menu = false })
                        }
                    }
                }
            }
            LazyRow(state = chips, contentPadding = PaddingValues(horizontal = 16.dp, vertical = 6.dp),
                horizontalArrangement = Arrangement.spacedBy(8.dp)) {
                item { FilterChipRow(LineIcons.List, "全部 ${book.items.size}", current < 0) { choose(-1) } }
                items(book.folders, key = { it.id }) { f ->
                    Box(Modifier.widthIn(max = 232.dp)) {
                        FilterChipRow(LineIcons.Folder, "${f.name} ${book.counts[f.id] ?: 0}", f.id == current) { choose(f.id) }
                    }
                }
                item { FilterChipRow(LineIcons.FolderPlus, "新建分类", false) { edit(FavoriteDialog.Name()) } }
            }
            Row(Modifier.fillMaxWidth().padding(horizontal = 12.dp), verticalAlignment = Alignment.CenterVertically,
                horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton(onClick = { edit(FavoriteDialog.Clear) }, enabled = book.bytes > 0, modifier = Modifier.weight(1f, fill = false)) {
                    LIcon(LineIcons.Trash, P.text3, 16.dp)
                    Text("  清理收藏夹缓存 · ${fmtSize(book.bytes).ifEmpty { "0 B" }}", color = P.text3, autoSize = ButtonText, maxLines = 1)
                }
                if (shown.isNotEmpty()) TextButton(onClick = { selection = emptySet() }) { Text("多选") }
            }
        } else {
            val all = selected.size == shown.size
            FlowRow(Modifier.fillMaxWidth().padding(horizontal = 12.dp), horizontalArrangement = Arrangement.SpaceBetween) {
                TextButton(onClick = { selection = if (all) emptySet() else shown.mapTo(linkedSetOf()) { it.url } }) {
                    Text(if (all) "取消全选" else "全选")
                }
                TextButton(enabled = selected.isNotEmpty(), onClick = {
                    vm.submitHistory(shown.filter { it.url in selected }.map { it.url })
                    back()
                }) { Text("解析") }
                TextButton(enabled = selected.isNotEmpty(), onClick = { edit(FavoriteDialog.Folders(selected)) }) { Text("移动") }
                TextButton(enabled = selected.isNotEmpty(), onClick = { edit(FavoriteDialog.Remove(selected)) },
                    colors = ButtonDefaults.textButtonColors(contentColor = P.err)) { Text("取消收藏") }
            }
        }
        LazyColumn(Modifier.fillMaxSize(), state = list, contentPadding = PaddingValues(bottom = 20.dp)) {
            if (shown.isEmpty()) item {
                when {
                    query.isNotBlank() -> EmptyState("没有找到收藏", "试试其他关键词或切换到「全部」")
                    current >= 0 -> EmptyState("这个分类还没有收藏", "在「全部」中点收藏旁的菜单，选择「移动到分类」")
                    else -> EmptyState("还没有收藏", "点解析结果旁的星星，就能把链接收藏在这里")
                }
            }
            items(shown, key = { it.url }) { item ->
                FavoriteRow(item, book.byId[item.folder]?.name.orEmpty(), selected?.contains(item.url), vm,
                    onOpen = { renew -> open(item, renew) }, onSelect = {
                        selection = if (selected == null) setOf(item.url)
                            else if (item.url in selected) selected - item.url else selected + item.url
                    }, edit = ::edit)
            }
        }
    }
    if (book == null) return
    val close = { dialog = null }
    val done = { dialog = null; selection = null }
    when (val d = dialog) {
        null -> Unit
        is FavoriteDialog.Folders -> FavoriteFolders(book, d.urls, model, ::edit, done) { id -> choose(id); close() }
        is FavoriteDialog.Name -> FavoriteName(book, d, model, done, close)
        is FavoriteDialog.Delete -> VdAlert("删除分类？", "「${d.folder.name}」下的收藏会移到「未分类」，链接和下载文件都会保留。",
            "删除分类", danger = true, onConfirm = { model.delete(d.folder.id) {
                if (folder == d.folder.id) choose(0)
                done()
            } }, onDismiss = close)
        is FavoriteDialog.Remove -> VdAlert("取消收藏？", "从收藏夹移除这 ${d.urls.size} 条链接。历史记录和下载文件都会保留。",
            "取消收藏", danger = true, dismiss = "保留", onConfirm = { model.remove(d.urls, done) }, onDismiss = close)
        FavoriteDialog.Clear -> VdAlert("清理收藏夹缓存？", "收藏夹缓存占用约 ${fmtSize(book.bytes).ifEmpty { "0 B" }}。清理后保留全部收藏、分类和下载文件，需要时会重新解析。",
            "清理缓存", danger = true, onConfirm = { model.clear(done) }, onDismiss = close)
    }
    model.editError?.let { message ->
        VdAlert("操作失败", message, "知道了", onConfirm = model::dismissError, onDismiss = model::dismissError)
    }
}

@Composable
private fun FavoriteRow(item: FavoriteLink, folder: String, checked: Boolean?, vm: MainViewModel, onOpen: (Boolean) -> Unit,
                        onSelect: () -> Unit, edit: (FavoriteDialog) -> Unit) {
    val ctx = LocalContext.current
    var menu by remember { mutableStateOf(false) }
    val tap = if (checked == null) Modifier.combinedClickable(role = Role.Button, onClickLabel = "解析",
        onClick = { onOpen(false) }, onLongClickLabel = "多选", onLongClick = onSelect)
    else Modifier.clickable(role = Role.Checkbox, onClick = onSelect)
        .semantics { toggleableState = if (checked) ToggleableState.On else ToggleableState.Off }
    Row(Modifier.fillMaxWidth().then(tap).padding(start = 20.dp, end = 8.dp, top = 12.dp, bottom = 12.dp),
        verticalAlignment = Alignment.CenterVertically) {
        if (checked != null) Checkbox(checked, onCheckedChange = null, modifier = Modifier.padding(end = 12.dp))
        Column(Modifier.weight(1f)) {
            Text(item.title.ifBlank { item.url }, maxLines = 2, overflow = TextOverflow.Ellipsis, fontSize = 15.sp,
                lineHeight = 20.sp, fontWeight = FontWeight.SemiBold, color = P.text)
            Spacer(Modifier.height(5.dp))
            Row(verticalAlignment = Alignment.CenterVertically) {
                PlatformTag(item.platform)
                if (item.cached) {
                    Spacer(Modifier.width(6.dp))
                    Tag("有缓存", P.tintOk, P.ok)
                }
                Text("  " + listOf(item.uploader, fmtAgo(item.at)).filter(String::isNotBlank).joinToString(" · "),
                    fontSize = 12.sp, color = P.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
            if (item.folder > 0) Row(Modifier.padding(top = 4.dp), verticalAlignment = Alignment.CenterVertically) {
                LIcon(LineIcons.Folder, P.text3, 15.dp)
                Text("  $folder", fontSize = 12.sp, color = P.text3, maxLines = 1, overflow = TextOverflow.Ellipsis)
            }
        }
        if (checked == null) Box {
            RoundIcon(LineIcons.More, { menu = true }, size = 44.dp, modifier = Modifier.semantics { contentDescription = "收藏操作" })
            DropdownMenu(menu, { menu = false }, containerColor = P.surface, shape = RoundedCornerShape(14.dp)) {
                MenuItem(LineIcons.Refresh, "重新解析") { menu = false; onOpen(true) }
                MenuItem(LineIcons.Copy, "复制链接") {
                    menu = false
                    val copied = runCatching {
                        ctx.getSystemService(ClipboardManager::class.java).setPrimaryClip(ClipData.newPlainText("link", item.url))
                    }.isSuccess
                    vm.toast(if (copied) "已复制链接" else "复制失败，请重试")
                }
                MenuItem(LineIcons.FolderMove, "移动到分类") { menu = false; edit(FavoriteDialog.Folders(setOf(item.url))) }
                MenuItem(LineIcons.Edit, "重命名") { menu = false; edit(FavoriteDialog.Name(link = item)) }
                MenuItem(LineIcons.Star, "取消收藏", P.err) { menu = false; edit(FavoriteDialog.Remove(setOf(item.url))) }
            }
        }
    }
    Box(Modifier.padding(horizontal = 20.dp).fillMaxWidth().height(1.dp).background(P.border))
}

@Composable
private fun FavoriteFolders(book: FavoriteBook, urls: Set<String>, model: FavoriteModel, edit: (FavoriteDialog?) -> Unit,
                            done: () -> Unit, choose: (Int) -> Unit) {
    val moving = urls.isNotEmpty()
    val current = remember(book, urls) { book.items.filter { it.url in urls }.map { it.folder }.distinct().singleOrNull() }
    AlertDialog(onDismissRequest = { edit(null) }, containerColor = P.surface, shape = RoundedCornerShape(22.dp),
        title = { Text(if (moving) "移动到分类" else "管理分类", color = P.text, fontSize = 18.sp) },
        text = {
            Column(Modifier.verticalScroll(rememberScrollState())) {
                Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp))
                    .clickable { edit(FavoriteDialog.Name(urls = urls)) }.heightIn(min = 48.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    LIcon(LineIcons.FolderPlus, P.accent, 21.dp)
                    Text(if (moving) "  新建分类并移入" else "  新建分类", fontSize = 15.sp, color = P.accent)
                }
                book.folders.forEach { f ->
                    Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp))
                        .clickable(enabled = !model.writing && f.id != current) {
                            if (moving) model.move(urls, f.id, done) else choose(f.id)
                        }.heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                        LIcon(LineIcons.Folder, P.text3)
                        Text("${f.name}（${book.counts[f.id] ?: 0}）", fontSize = 15.sp, color = P.text,
                            modifier = Modifier.padding(horizontal = 6.dp, vertical = 4.dp).weight(1f))
                        if (moving) {
                            if (current == f.id) Text("当前", color = P.text3, fontSize = 13.sp)
                        } else if (f.id > 0) {
                            RoundIcon(LineIcons.Edit, { edit(FavoriteDialog.Name(folder = f)) },
                                modifier = Modifier.semantics { contentDescription = "重命名分类" })
                            RoundIcon(LineIcons.Trash, { edit(FavoriteDialog.Delete(f)) }, tint = P.err,
                                modifier = Modifier.semantics { contentDescription = "删除分类" })
                        }
                    }
                }
            }
        }, confirmButton = { TextButton(onClick = { edit(null) }) { Text("关闭") } })
}

@Composable
private fun FavoriteName(book: FavoriteBook, d: FavoriteDialog.Name, model: FavoriteModel, done: () -> Unit, close: () -> Unit) {
    var value by remember(d) { mutableStateOf(d.link?.title ?: d.folder?.name.orEmpty()) }
    val error = book.nameError(value, d.folder?.id, d.link != null)
    val title = when {
        d.link != null -> "重命名收藏"
        d.folder != null -> "重命名分类"
        d.urls.isNotEmpty() -> "新建分类并移入"
        else -> "新建分类"
    }
    AlertDialog(onDismissRequest = close, containerColor = P.surface, shape = RoundedCornerShape(22.dp),
        title = { Text(title, color = P.text, fontSize = 18.sp) },
        text = {
            FitAboveKeyboard()
            Column {
                OutlinedTextField(value, { value = it }, singleLine = true, shape = RoundedCornerShape(12.dp),
                    placeholder = { Text(if (d.link != null) "收藏标题" else "分类名") },
                    isError = value.isNotBlank() && error != null)
                Text(if (value.isNotBlank() && error != null) error else if (d.link != null) "只改收藏夹里的标题" else "最多 40 个字",
                    color = if (value.isNotBlank() && error != null) P.err else P.text3, fontSize = 12.sp, modifier = Modifier.padding(top = 6.dp))
            }
        },
        confirmButton = {
            TextButton(enabled = error == null && !model.writing, onClick = {
                when {
                    d.link != null -> model.retitle(d.link.url, value, done)
                    d.folder != null -> model.rename(d.folder.id, value, done)
                    else -> model.create(value, d.urls, done)
                }
            }) { Text("保存") }
        },
        dismissButton = { TextButton(onClick = close) { Text("取消") } })
}
