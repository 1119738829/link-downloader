package com.videodl.app

import kotlinx.coroutines.runBlocking
import org.json.JSONArray
import org.json.JSONObject
import org.junit.Assert.*
import org.junit.Test

class RecentDeletionTest {
    private val scope = HistoryScope("downloads", -1, "", "")
    private val uri = "content://media/external/images/media/"
    private fun page(n: Int) = SavedOutput("$uri$n", "image", "jpg", n, "stamp$n")
    private fun row(id: Int, vararg files: SavedOutput) = JSONObject().put("id", id).put("album", "241")
        .put("files", JSONArray(files.map { it.json() }))
    private fun manifest(vararg rows: JSONObject, shared: List<String> = emptyList()) =
        JSONObject().put("rows", JSONArray(rows.toList())).put("shared", JSONArray(shared))

    @Test fun deletionAcceptsTheExactDigestProducedByStorage() {
        val data = ByteArray(140000) { (it % 251).toByte() }
        val out = java.io.ByteArrayOutputStream()
        val stamp = Storage.writeAndHash(out) { it.write(data) }
        assertTrue(stamp.startsWith("sha256:"))
        var reads = 0
        val input = out.toByteArray().inputStream()
        assertTrue(matchesSavedDigest(stamp, { input }) { reads++ })
        assertTrue(reads > 1)
        data[77000] = 0
        assertFalse(matchesSavedDigest(stamp, { data.inputStream() }) {})
        assertFalse(matchesSavedDigest(stamp, { null }) {})
        for (bad in listOf("", stamp.takeLast(64), stamp.dropLast(1), "other:$stamp", "sha256:" + "z".repeat(64))) {
            assertFalse(matchesSavedDigest(bad, { error("不能读取身份不明的文件") }) {})
        }
        val result = runCatching {
            matchesSavedDigest(stamp, { out.toByteArray().inputStream() }) { throw kotlinx.coroutines.CancellationException() }
        }
        assertTrue(result.exceptionOrNull() is kotlinx.coroutines.CancellationException)
    }

    @Test fun explainResumeRiskOnlyWhenClearingRelevantHistory() {
        fun description(mode: String, kind: String, unfinished: Boolean) =
            HistoryDeletion(scope.copy(mode = mode, kind = kind), setOf(1L)).description(null, unfinished)
        for (kind in listOf("", "video")) {
            assertTrue("无法续传" in description("parses", kind, true))
            assertFalse("无法续传" in description("parses", kind, false))
        }
        assertFalse("无法续传" in description("parses", "pan", true))
        assertFalse("无法续传" in description("downloads", "", true))
    }

    @Test fun recordOnlyByDefaultAndCancelledConfirmationCannotBeReused() {
        val picker = HistoryPicker()
        picker.start()
        picker.toggle(1)
        val plan = picker.askDelete(scope, setOf(1L))
        assertFalse(plan.deleteFiles)
        plan.chooseFiles(true)
        assertTrue(plan.deleteFiles)
        picker.dismissDelete()
        val next = picker.askDelete(scope, setOf(1L))
        assertFalse(next.deleteFiles)
        assertFalse(picker.confirm(plan, scope))
        assertTrue(picker.confirm(next, scope))
        assertFalse(picker.confirm(next, scope))
        val parse = HistoryDeletion(scope.copy(mode = "parses"), setOf(1L))
        parse.chooseFiles(true)
        assertFalse(parse.deleteFiles)
        assertTrue("确认清历史时说明缓存还在", "缓存" in parse.description(null))
    }

    @Test fun aWholeBookAndASelectionDeleteEachPageOnce() = runBlocking {
        val data = manifest(row(1, page(2)), row(2, page(1), page(2), page(3)), row(9, page(9)))
        val removed = mutableListOf<Int>()
        val answer = removeSavedOutputs(setOf(1L, 2L), data) { file, book ->
            assertEquals("241", book)
            removed.add(file.number)
            LocalRemoval.DELETED
        }
        assertEquals(listOf(1, 2, 3), removed.sorted())
        assertEquals(setOf(1L, 2L), answer.records)
        assertEquals(3, answer.deleted)
        assertEquals(0, answer.shared)
    }

    @Test fun sharedPagesStayAndMissingFilesAreNotReportedAsDeleted() = runBlocking {
        val data = manifest(row(1, page(1), page(2)), row(2, page(3)), shared = listOf(page(2).uri))
        val seen = mutableListOf<Int>()
        val answer = removeSavedOutputs(setOf(1L, 2L), data) { file, _ ->
            seen.add(file.number)
            if (file.number == 3) LocalRemoval.MISSING else LocalRemoval.DELETED
        }
        assertEquals(listOf(1, 3), seen)
        assertEquals(setOf(1L, 2L), answer.records)
        assertEquals(1, answer.deleted)
        assertEquals(1, answer.shared)
    }

    @Test fun unreadableChangedOrFailedKeepsTheRecordAndContinues() = runBlocking {
        val data = manifest(row(1), row(2, page(2).copy(identity = "")), row(3, page(3)), row(4, page(4)),
            row(5, page(5)), row(6, page(6).copy(uri = "content://cloud.example/document/6")))
        val seen = mutableListOf<Int>()
        val answer = removeSavedOutputs((1L..6L).toSet(), data) { file, _ ->
            seen.add(file.number)
            when (file.number) {
                3 -> LocalRemoval.KEEP
                4 -> throw SecurityException("文件夹授权失效")
                else -> LocalRemoval.DELETED
            }
        }
        assertEquals(listOf(3, 4, 5), seen)
        assertEquals(setOf(5L), answer.records)
        assertEquals(1, answer.deleted)
    }

    @Test fun validateOnlyAnIndividualLocalFile() {
        listOf("${uri}1", "content://media/external/downloads/240", "content://media/external_primary/video/media/37",
            "content://com.android.externalstorage.documents/tree/primary%3APictures/document/primary%3APictures%2Fb.jpg")
            .forEach { assertTrue(it, isLocalOutput(it)) }
        listOf(uri, "${uri}0", "${uri}1#other", "${uri}1?all=1", "content://media/other/images/media/3", "file:///path",
            "content://com.android.externalstorage.documents/tree/primary%3APictures",
            "content://com.android.externalstorage.documents/tree/primary%3APictures/document/primary%3APictures",
            "content://com.android.externalstorage.documents/tree/primary%3APictures/document/primary%3APictures%2F..%2Fa")
            .forEach { assertFalse(it, isLocalOutput(it)) }
    }
}
