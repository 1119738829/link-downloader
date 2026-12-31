package com.videodl.app

import org.json.JSONObject
import org.junit.Assert.assertEquals
import org.junit.Assert.assertFalse
import org.junit.Assert.assertTrue
import org.junit.Test

class FanqieShelfTest {
    @Test fun booksKeepTheirCoverOrderAndWholeBookLink() {
        val shelf = shelfOf(JSONObject("""
            {"books":[
                {"title":"清晨","url":"https://fanqienovel.com/page/7346057588347259929","group":"新书","cover":"https://p3-novel-sign.byteimg.com/test"},
                {"title":"ABC","url":"https://fanqienovel.com/page/2","group":"","cover":""},
                {"title":"清晨","url":"https://fanqienovel.com/page/3","group":"经典","cover":""}
            ],"skipped":2,"account":"temporary"}
        """)) as FanqieShelf.Ready
        assertEquals("temporary", shelf.account)
        assertEquals(2, shelf.skipped)
        assertEquals("https://p3-novel-sign.byteimg.com/test", shelf.books.first().cover)
        assertEquals("https://fanqienovel.com/page/7346057588347259929", shelf.books.first().url)
        assertEquals(listOf(shelf.books.first(), shelf.books.last()), shelf.matchingBooks(" 清晨 ", null))
        assertEquals(listOf(shelf.books.last()), shelf.matchingBooks("清晨", "经典"))
        assertEquals(listOf(shelf.books.first()), shelf.matchingBooks("新书", null))
        assertEquals(listOf(shelf.books[1]), shelf.matchingBooks("abc", ""))
        assertTrue(shelf.matchingBooks("abc", "新书").isEmpty())
    }

    @Test fun loginVerificationAndEmptyShelfAreDistinct() {
        val login = shelfOf(JSONObject("""{"error":"登录","login":true}""")) as FanqieShelf.Failed
        assertTrue(login.login)
        assertFalse(login.verify)
        val verify = shelfOf(JSONObject("""{"error":"验证","verify":true}""")) as FanqieShelf.Failed
        assertTrue(verify.verify)
        assertFalse(verify.login)
        val empty = shelfOf(JSONObject("""{"books":[],"skipped":0,"account":"temporary"}""")) as FanqieShelf.Ready
        assertTrue(empty.books.isEmpty())
    }
}
