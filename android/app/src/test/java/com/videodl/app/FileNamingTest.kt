package com.videodl.app

import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class FileNamingTest {
    @Test fun showOriginalEpisodeInPicker() {
        val row = Episode(1, "https://example.invalid/5", "第5集 收尾", 0.0, episode = "第05集")
        for (kind in listOf("合集", "系列", "播放列表")) {
            assertEquals("第05集 收尾", row.rowTitle(kind))
            assertEquals("第05集 课程", row.copy(title = "课程").rowTitle(kind))
        }
        assertEquals("第5集 收尾", row.copy(group = "分组").rowTitle("合集"))
        assertEquals("第5集 收尾", row.rowTitle("短剧"))
        assertEquals("P5 课程", row.copy(title = "P5 课程", episode = "P05").rowTitle("分P"))
        assertEquals("2. 课程", row.copy(title = "课程", episode = "").rowTitle("收藏夹"))
        assertEquals(0, row.no)
    }

    private val item = JSONObject().put("title", "今天过得好舒服").put("author", "阿文")
        .put("workId", "BV123").put("published", "20260820").put("tag", "1080P")

    @Test fun oldDefaultUntilEditedAndOnlyTitleForNewInstall() {
        assertEquals("今天过得好舒服", FileNaming.read(null, fresh = true).base(item, "video"))
        val old = FileNaming.read(null)
        assertEquals("今天过得好舒服 [1080P]", old.base(item, "video"))
        assertEquals("今天过得好舒服 [1080P]", FileNaming.read(old.copy(group = 2).encoded).base(item, "video"))
        assertEquals("今天过得好舒服_1080P_阿文", old.toggle("author").base(item, "video"))
        assertEquals("今天过得好舒服", old.base(item, "gallery"))
        assertEquals(FileNaming(), FileNaming.read("corrupt"))
    }

    @Test fun orderingExamplesAndMissingParts() {
        val rule = FileNaming().toggle("author").move(1, 0).toggle("id").toggle("saved").toggle("published").toggle("quality")
        assertEquals("阿文_今天过得好舒服_BV123_20261229_20260820_1080P", rule.base(item, "video", today = "20261229"))
        assertEquals(rule, FileNaming.read(rule.encoded))
        assertEquals(FileNaming(), FileNaming().toggle("title"))
        val onlyQuality = FileNaming().toggle("quality").toggle("title")
        for (kind in listOf("audio", "gallery", "text", "image", "cover"))
            assertEquals("今天过得好舒服", onlyQuality.base(item, kind))
        for (tag in listOf("默认", "动图"))
            assertEquals("今天过得好舒服", onlyQuality.base(JSONObject(item.toString()).put("tag", tag), "video"))
        item.remove("published")
        item.remove("workId")
        item.remove("author")
        assertEquals("今天过得好舒服_20261229", rule.base(item, "audio", today = "20261229"))
        assertEquals("今天过得好舒服_20261229_1080P", rule.base(item, "video", today = "20261229"))
    }

    @Test fun episodeIsAnIndependentFieldAndMissingNumbersAreSkipped() {
        val rule = FileNaming().toggle("episode").move(1, 0)
        assertEquals("第03集_今天过得好舒服.mp4", rule.sample())
        assertEquals(rule, FileNaming.read(rule.encoded))
        assertEquals("今天过得好舒服", rule.base(item, "video"))
        assertEquals("今天过得好舒服", rule.toggle("title").base(item, "video"))
        assertEquals("第07集", rule.toggle("title").base(item, "video", episode = "第07集"))
        assertEquals("今天过得好舒服", rule.base(item, "video", episode = "../非法"))
        assertEquals("第07集_旅行", rule.base(item.put("title", "第7集 旅行"), "video", episode = "第07集"))
        assertEquals("第7集 旅行", FileNaming().base(item, "video", episode = "第07集"))
        assertEquals("第07集", rule.base(item.put("title", "第07集"), "gallery", episode = "第07集"))
        assertEquals("第07集 P02_春游 上", rule.base(item.put("title", "春游 p2 上"), "audio", episode = "第07集 P02"))
        assertEquals("第07集_-旅行-", rule.base(item.put("title", "-旅行-"), "video", episode = "第07集"))
        assertEquals("第07集 P002_春游", rule.base(item.put("title", "第7集 春游 p2"), "cover", episode = "第07集 P002"))
        assertEquals("P002_春游", rule.base(item.put("title", "春游 p2"), "video", episode = "P002"))
    }

    @Test fun aNarrowCardStartsWithThePartAndKeepsTheSizeTogether() {
        assertEquals("P02 微积分 1.2 函数", episodeHeading("微积分 p02 1.2 函数", "P02"))
        assertEquals("第03集 旅行", episodeHeading("第03集 旅行", "第03集"))
        assertEquals("第03集", episodeHeading("第3集", "第03集"))
        assertEquals("标题", episodeHeading("标题", ""))
        val option = QualityOpt("720p · 1.2 Mbps · 118.8 MB", "720p", "video", 100, 720, 1)
        assertEquals("720p · 118.8\u00a0MB", option.short)
    }

    @Test fun originalEpisodeSurvivesSelectionAndQueueRestore() {
        val sheet = sheetOf(JSONObject("""{"kind":"合集","entries":[
            {"url":"a","title":"开头","episode":"第01集"},
            {"url":"b","title":"结尾","episode":"第07集 P02"}]}"""))
        val picked = entriesJson(listOf(sheet.episodes.last())).getJSONObject(0)
        assertEquals("第07集 P02", picked.optString("episode"))
        val row = VideoJob().json().put("naming", "episode,title:2").put("episode", picked.optString("episode"))
        val task = VideoJob.parse(row).pausedTask(7)
        assertEquals("第07集 P02", task.newJob().json().optString("episode"))
        assertEquals("第07集 P02_今天过得好舒服", task.nameRules.base(item, "gallery", episode = task.episode))
        assertEquals("episode,title:2", task.nameRules.encoded)
    }

    @Test fun savedJobKeepsOriginalChoiceAndOldRowsStillLoad() {
        val naming = FileNaming(listOf("saved", "title", "id"), group = 2)
        val row = VideoJob(nameRules = naming)
        val json = row.json()
        val task = VideoJob.parse(json).pausedTask(1)
        assertEquals(naming, task.nameRules)
        assertEquals(naming, task.newJob().nameRules)
        assertEquals("视频平台/阿文", task.nameRules.folders("视频平台", "阿文"))
        assertEquals(FileNaming.read(null), VideoJob.parse(json.apply { remove("naming") }).nameRules)
        assertFalse(row.copy(history = 1).json().has("naming"))
    }

    @Test fun noPathTraversalMissingAuthorAndFilenameBudget() {
        val rules = FileNaming(FILE_FIELDS.keys.toList(), group = 2)
        assertEquals("其它/未知作者", rules.folders("", ""))
        assertEquals("其它/未知作者", rules.folders("../..", "\u0000/./..\\.."))
        val folders = rules.folders("../a/b", "\\..\\..\\c\u0000")
        assertEquals(2, folders.split('/').size)
        assertTrue(folders.split('/').none { it.isBlank() || it.startsWith('.') || '\\' in it || '\u0000' in it })
        assertEquals("测试", rules.copy(group = 1).folders("测试", "作者"))
        assertEquals("", rules.copy(group = 0).folders("测试", "作者"))
        assertEquals("作品", Storage.subpath("", "作品"))
        assertEquals("字幕", Storage.subpath("字幕", ""))
        assertEquals("字幕/平台/作者", Storage.subpath("字幕", "平台/作者"))
        item.put("title", "字".repeat(80) + " p128 课程 / 简介")
            .put("author", "作".repeat(80)).put("workId", "😅".repeat(60))
            .put("tag", "杜比视界4K60帧] [片段 10h00m00s-12h34m56s")
        val name = rules.base(item, "video", section = 36000.0 to 45296.0, burn = true)
        assertTrue(name, " p128" in name)
        assertTrue(name, name.endsWith("_杜比视界4K60帧 [片段 10h00m00s-12h34m56s] [弹幕版]"))
        assertFalse('/' in name)
        for (suffix in listOf(" (99) [封面] (99).jpg", " (99).zh-Hans-orig (99).srt", " (99) (99).xml"))
            assertTrue(name, (".pending-1799999999-" + name + suffix).toByteArray().size <= 255)
        assertEquals("今天 [片段 0m10s-1m30s]", FileNaming().base(item.put("title", "今天"), "audio", 10.0 to 90.0))
    }

    @Test fun audioContainersKeepTheExtensionAndAudioRouteWhenCreatingFiles() {
        for (ext in listOf("webm", "mp4")) {
            val target = Storage.mediaTarget("movies", "audio", ext, "网页")
            assertEquals("video/$ext", target.creationMime("音轨 (1).${ext.uppercase()}"))
            assertEquals("audio/$ext", target.mime)
            assertEquals("音频/网页", target.folder)
            assertFalse(target.movies || target.pictures)
        }
        for ((ext, type) in listOf("m4a" to "audio/mp4", "mp3" to "audio/mpeg")) {
            val target = Storage.mediaTarget("tree", "audio", ext, "")
            assertEquals(type, target.creationMime("带.mp4.的歌名.$ext"))
        }
    }

    @Test fun sameRouteForSavingAndShowing() {
        val folders = "视频平台/作者"
        for (location in listOf("tree", "movies", "download")) {
            val audio = Storage.mediaTarget(location, "audio", "webm", folders)
            assertEquals("audio/webm", audio.mime)
            assertFalse(audio.movies || audio.pictures)
            assertEquals("音频/$folders", audio.folder)
            assertEquals("「下载/链接解析下载器/音频/$folders」", audio.describe(null))
            for (ext in listOf("txt", "epub"))
                assertEquals("小说/$folders", Storage.mediaTarget(location, "text", ext, folders).folder)
            val video = Storage.mediaTarget(location, "video", "webm", folders)
            assertEquals("video/webm", video.mime)
            assertEquals(location == "movies", video.movies)
            assertEquals(folders, video.folder)
            assertTrue(Storage.mediaTarget(location, "image", "gif", folders).pictures)
            assertEquals("audio/mpeg", Storage.mediaTarget(location, "audio", "mp3", "").mime)
        }
    }
}
