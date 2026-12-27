package com.livephoto.studio

import java.net.HttpURLConnection
import java.net.SocketTimeoutException
import java.net.URL
import java.net.UnknownHostException
import kotlinx.coroutines.runBlocking
import org.junit.Assert.assertEquals
import org.junit.Assert.assertTrue
import org.junit.Test

class UpdateCheckerTest {
    private val current = "2.2.0"
    private val page = "$REPO_URL/releases/tag/v2.2.1"
    private val base = "$REPO_URL/releases/download/v2.2.1"

    @Test fun versionsCompareNumericallyWithOrWithoutPrefix() {
        assertTrue(parseVersion("v2.2.1") > parseVersion(current))
        assertTrue(parseVersion("2.10.0") > parseVersion(current))
        assertTrue(parseVersion("3.0.0") > parseVersion("2.99.99"))
        assertEquals(parseVersion(current), parseVersion("v2.2.0"))
    }

    @Test fun prereleasesSortBeforeStableAndIgnoreBuildMetadata() {
        val ordered = listOf("2.2.0-alpha", "2.2.0-alpha.1", "2.2.0-beta",
            "2.2.0-rc.2", "2.2.0-rc.10", current)
        ordered.zipWithNext().forEach { (a, b) -> assertTrue(parseVersion(a) < parseVersion(b)) }
        assertEquals(parseVersion(current), parseVersion("v2.2.0+android.4"))
    }

    private fun release(vararg files: String): UpdateResult.Available {
        val assets = files.joinToString(",") {
            """{"name":"$it","browser_download_url":"$base/$it"}"""
        }
        return parseReleaseJson(
            """{"tag_name":"v2.2.1","body":"新版\n修复导出","html_url":"$page","assets":[$assets]}""",
            current
        ) as UpdateResult.Available
    }

    @Test fun releaseApkBeatsDesktopUnsignedDebugAndGenericAssets() {
        val result = release("setup.exe", "app-release-unsigned.apk", "app-debug.apk",
            "studio.apk", "studio-release.APK", "second-release.apk")
        assertEquals("2.2.1", result.version)
        assertEquals("新版\n修复导出", result.notes)
        assertEquals("$base/studio-release.APK", result.downloadUrl)
    }

    @Test fun ordinaryApkBeatsUnsignedAndTiesKeepFirst() {
        assertEquals("$base/first.apk",
            release("release-unsigned.apk", "first.apk", "second.apk").downloadUrl)
        assertEquals("$base/unsigned.apk", release("unsigned.apk", "other-unsigned.apk").downloadUrl)
    }

    @Test fun noApkFallsBackToReleasePage() {
        assertEquals(page, release("desktop.zip", "app.apk.sha256").downloadUrl)
        assertEquals(page, release().downloadUrl)
    }

    @Test fun ignoresMissingAndNonWebDownloads() {
        val result = parseReleaseJson(
            """{"tag_name":"v2.2.1","html_url":"$page","body":null,"assets":[
                {"name":"app.apk"},{"name":"other.apk","browser_download_url":"file:///data/test.apk"}
            ]}""", current
        )
        assertEquals(UpdateResult.Available("2.2.1", "", page), result)
    }

    @Test fun sameOrOlderReleaseIsUpToDate() {
        for (tag in listOf("v2.2.0", "2.1.9", "2.2.0-rc.1")) {
            val result = parseReleaseJson("""{"tag_name":"$tag"}""", current)
            assertEquals(UpdateResult.UpToDate("当前已是最新版本"), result)
        }
    }

    @Test fun invalidResponsesOfferRepositoryInsteadOfFalseLatestStatus() {
        for (json in listOf("not json", "{}", """{"tag_name":"latest"}""")) {
            val result = parseReleaseJson(json, current) as UpdateResult.Error
            assertEquals(REPO_URL, result.repoUrl)
            assertTrue(result.message.isNotBlank())
        }
    }

    private class Response(url: URL, val status: Int) : HttpURLConnection(url) {
        var closed = false
        override fun connect() = Unit
        override fun disconnect() { closed = true }
        override fun usingProxy() = false
        override fun getResponseCode() = status
        override fun getInputStream() = """{"tag_name":"v2.2.0"}""".byteInputStream()
    }

    @Test fun githubRequestUsesReleaseEndpointVersionAndTimeouts() = runBlocking {
        lateinit var request: Response
        val result = checkLatestRelease { url -> Response(url, 200).also { request = it } }
        assertTrue(result is UpdateResult.UpToDate)
        assertEquals("https://api.github.com/repos/zhangyifanscu-dotcom/Livephoto-Studio/releases/latest",
            request.url.toString())
        assertEquals("application/vnd.github+json", request.getRequestProperty("Accept"))
        assertEquals("LivePhotoStudio-Android/2.2.0", request.getRequestProperty("User-Agent"))
        assertEquals(6000, request.connectTimeout)
        assertEquals(6000, request.readTimeout)
        assertTrue(request.closed)
    }

    @Test fun noPublishedReleaseIsDistinctFromServiceErrors() = runBlocking {
        val result = checkLatestRelease { Response(it, 404) }
        assertEquals(UpdateResult.UpToDate("当前已是最新版本（暂未发布线上新版本）"), result)
        for (status in listOf(403, 429, 500)) {
            val failure = checkLatestRelease { Response(it, status) } as UpdateResult.Error
            assertEquals(REPO_URL, failure.repoUrl)
        }
    }

    @Test fun connectionFailuresReturnFriendlyErrors() = runBlocking {
        val timeout = checkLatestRelease { throw SocketTimeoutException() } as UpdateResult.Error
        val offline = checkLatestRelease { throw UnknownHostException() } as UpdateResult.Error
        assertTrue(timeout.message.contains("超时"))
        assertTrue(offline.message.contains("网络"))
        assertEquals(REPO_URL, offline.repoUrl)
    }
}
