package com.videodl.app

import android.app.Activity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.horizontalScroll
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.lazy.rememberLazyListState
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.selection.toggleable
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material3.Checkbox
import androidx.compose.material3.CircularProgressIndicator
import androidx.compose.material3.Text
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.compose.ui.window.Dialog
import androidx.compose.ui.window.DialogProperties
import coil3.compose.AsyncImage
import coil3.request.CachePolicy
import coil3.request.ImageRequest
import kotlinx.coroutines.launch

@Composable
internal fun FanqieShelfDialog(shelf: FanqieShelf, vm: MainViewModel) {
    val close = { vm.fanqieShelf = null }
    val refresh = { vm.openFanqieShelf(refresh = true) }
    Dialog(onDismissRequest = close, properties = DialogProperties(usePlatformDefaultWidth = false)) {
        Column(Modifier.fillMaxSize().background(P.bg).systemBarsPadding().imePadding().padding(horizontal = 14.dp)) {
            TopBar("我的番茄书架", close) {
                if (shelf !is FanqieShelf.Loading) RoundIcon(LineIcons.Refresh, refresh,
                    modifier = Modifier.semantics { contentDescription = "刷新书架" })
            }
            when (shelf) {
                is FanqieShelf.Loading -> Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center,
                    horizontalAlignment = Alignment.CenterHorizontally) {
                    CircularProgressIndicator(Modifier.size(28.dp), color = P.accent)
                    Text("正在读取书架…", color = P.text2, modifier = Modifier.padding(14.dp))
                }
                is FanqieShelf.Failed -> ShelfError(shelf, vm, refresh)
                is FanqieShelf.Ready -> ShelfList(shelf, vm)
            }
        }
    }
}

@Composable
private fun ShelfError(error: FanqieShelf.Failed, vm: MainViewModel, refresh: () -> Unit) {
    val ctx = LocalContext.current
    val login = rememberLauncherForActivityResult(ActivityResultContracts.StartActivityForResult()) {
        if (it.resultCode == Activity.RESULT_OK) {
            vm.onSiteLoggedIn(it.data)
            refresh()
        }
    }
    val verify = rememberVerify(vm, refresh)
    Column(Modifier.fillMaxSize(), verticalArrangement = Arrangement.Center, horizontalAlignment = Alignment.CenterHorizontally) {
        LIcon(LineIcons.Book, P.text3, 36.dp)
        Text(error.message, color = P.text2, fontSize = 14.sp, modifier = Modifier.padding(16.dp))
        Row(horizontalArrangement = Arrangement.spacedBy(8.dp)) {
            OutlineButton("重试", onClick = refresh)
            if (error.login) PrimaryButton("登录番茄小说") {
                login.launch(SiteLoginActivity.intent(ctx, FANQIE, vm.cookieSites.any { it.site == FANQIE.key }))
            } else if (error.verify) PrimaryButton("去验证") {
                val page = "https://fanqienovel.com/bookshelf"
                verify(FANQIE, page, page)
            }
        }
    }
}

@Composable
private fun ColumnScope.ShelfList(shelf: FanqieShelf.Ready, vm: MainViewModel) {
    var query by remember(shelf) { mutableStateOf("") }
    var group by remember(shelf) { mutableStateOf<String?>(null) }
    val groups = remember(shelf) { shelf.books.map { it.group }.distinct() }
    val books = remember(shelf, query, group) { shelf.matchingBooks(query, group) }
    val picked = remember(shelf) { mutableStateMapOf<String, Unit>() }
    val scope = rememberCoroutineScope()
    var sending by remember(shelf) { mutableStateOf(false) }
    val state = rememberLazyListState()
    LaunchedEffect(query, group) { state.scrollToItem(0) }
    fun send(download: Boolean) {
        if (sending || picked.isEmpty()) return
        sending = true
        val selection = picked.keys.toSet()
        scope.launch { vm.submitShelf(shelf, selection, download) }
    }
    SearchField(query, { query = it }, "搜索书名或分组", Modifier.fillMaxWidth().padding(vertical = 6.dp))
    if (groups.any { it.isNotBlank() }) Row(Modifier.horizontalScroll(rememberScrollState()).padding(vertical = 4.dp),
        horizontalArrangement = Arrangement.spacedBy(6.dp)) {
        FilterChipRow(LineIcons.Book, "全部", group == null) { group = null }
        groups.sortedBy { it.isEmpty() }.forEach { name ->
            FilterChipRow(LineIcons.Folder, name.ifEmpty { "未分组" }, group == name) { group = name }
        }
    }
    Row(Modifier.fillMaxWidth().heightIn(min = 38.dp), verticalAlignment = Alignment.CenterVertically) {
        val count = if (books.size == shelf.books.size) "共 ${books.size} 本" else "显示 ${books.size} / ${shelf.books.size} 本"
        val note = if (shelf.skipped > 0) " · 已跳过 ${shelf.skipped} 条" else ""
        Text(count + note, color = P.text3, fontSize = 13.sp, modifier = Modifier.weight(1f))
        if (picked.isNotEmpty()) OutlineButton("清空已选") { picked.clear() }
    }
    LazyColumn(Modifier.weight(1f).fillMaxWidth(), state = state, verticalArrangement = Arrangement.spacedBy(6.dp),
        contentPadding = PaddingValues(vertical = 5.dp)) {
        if (books.isEmpty()) item {
            Text(if (shelf.books.isEmpty()) "书架里暂时没有网页版可读的书" else "没有匹配的书",
                color = P.text3, fontSize = 14.sp, modifier = Modifier.padding(12.dp))
        }
        items(books, key = { it.url }) { book ->
            val checked = book.url in picked
            Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp)).background(if (checked) P.tintAccent else P.surface)
                .toggleable(value = checked, enabled = !sending, role = Role.Checkbox) { on ->
                    if (on) picked[book.url] = Unit else picked.remove(book.url)
                }.padding(10.dp), verticalAlignment = Alignment.CenterVertically) {
                ShelfCover(book.cover)
                Column(Modifier.weight(1f).padding(horizontal = 12.dp)) {
                    Text(book.title, color = P.text, fontSize = 15.sp, lineHeight = 21.sp, fontWeight = FontWeight.Medium,
                        maxLines = 2, overflow = TextOverflow.Ellipsis)
                    if (book.group.isNotEmpty()) Text(book.group, color = P.text3, fontSize = 12.sp, maxLines = 1,
                        overflow = TextOverflow.Ellipsis, modifier = Modifier.padding(top = 5.dp))
                }
                Checkbox(checked, onCheckedChange = null, modifier = Modifier.padding(end = 5.dp))
            }
        }
    }
    val format = if (vm.novelEpub) "EPUB" else "TXT"
    Row(Modifier.fillMaxWidth().padding(vertical = 10.dp), horizontalArrangement = Arrangement.spacedBy(8.dp),
        verticalAlignment = Alignment.CenterVertically) {
        Text("已选 ${picked.size} 本", color = P.text2, fontSize = 13.sp)
        OutlineButton("加入解析", Modifier.weight(1f), color = if (picked.isEmpty()) P.text4 else P.text) { send(false) }
        PrimaryButton(if (sending) "核对账号…" else "下载 $format", Modifier.weight(1.2f), enabled = !sending && picked.isNotEmpty()) {
            send(true)
        }
    }
}

@Composable
private fun ShelfCover(url: String) {
    Box(Modifier.size(60.dp, 80.dp).clip(RoundedCornerShape(6.dp)).background(P.subtle), contentAlignment = Alignment.Center) {
        LIcon(LineIcons.Book, P.text3, 24.dp)
        if (url.isNotEmpty()) {
            val ctx = LocalContext.current
            val cover = remember(ctx, url) {
                ImageRequest.Builder(ctx).data(url).diskCachePolicy(CachePolicy.DISABLED).build()
            }
            AsyncImage(cover, "书籍封面", Modifier.fillMaxSize(), contentScale = ContentScale.Crop)
        }
    }
}
