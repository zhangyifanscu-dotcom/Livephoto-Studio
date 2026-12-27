package com.livephoto.studio

import java.io.IOException
import java.net.HttpURLConnection
import java.net.SocketTimeoutException
import java.net.URI
import java.net.URL
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.withContext
import org.json.JSONException
import org.json.JSONObject

internal const val REPO_URL = "https://github.com/zhangyifanscu-dotcom/Livephoto-Studio"
private const val LATEST_API =
    "https://api.github.com/repos/zhangyifanscu-dotcom/Livephoto-Studio/releases/latest"

sealed interface UpdateResult {
    data class UpToDate(val message: String) : UpdateResult
    data class Available(val version: String, val notes: String, val downloadUrl: String) : UpdateResult
    data class Error(val message: String, val repoUrl: String = REPO_URL) : UpdateResult
}

internal data class Version(
    val major: Int, val minor: Int, val patch: Int, val prerelease: List<String>
) : Comparable<Version> {
    override fun compareTo(other: Version): Int {
        val core = compareValuesBy(this, other, Version::major, Version::minor, Version::patch)
        if (core != 0) return core
        if (prerelease.isEmpty() || other.prerelease.isEmpty()) {
            return prerelease.isEmpty().compareTo(other.prerelease.isEmpty())
        }
        for ((a, b) in prerelease.zip(other.prerelease)) {
            if (a == b) continue
            val numericA = a.all(Char::isDigit)
            val numericB = b.all(Char::isDigit)
            return when {
                numericA != numericB -> if (numericA) -1 else 1
                numericA && a.length != b.length -> a.length.compareTo(b.length)
                else -> a.compareTo(b)
            }
        }
        return prerelease.size.compareTo(other.prerelease.size)
    }
}

private val versionPattern = Regex(
    """[vV]?(0|[1-9]\d*)\.(0|[1-9]\d*)\.(0|[1-9]\d*)""" +
        """(?:-([0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*))?(?:\+[0-9A-Za-z-]+(?:\.[0-9A-Za-z-]+)*)?"""
)

internal fun parseVersion(text: String): Version {
    val match = requireNotNull(versionPattern.matchEntire(text.trim()))
    val (major, minor, patch, suffix) = match.destructured
    val ids = if (suffix.isEmpty()) emptyList() else suffix.split('.')
    require(ids.none { it.length > 1 && it.startsWith('0') && it.all(Char::isDigit) })
    return Version(major.toInt(), minor.toInt(), patch.toInt(), ids)
}

private fun JSONObject.text(key: String) = (opt(key) as? String)?.trim().orEmpty()

private fun JSONObject.webLink(key: String): String? = text(key).takeIf {
    val uri = runCatching { URI(it) }.getOrNull()
    uri?.scheme == "https" && !uri.host.isNullOrBlank() && uri.userInfo == null
}

private fun JSONObject.preferredApk(): String? {
    val assets = optJSONArray("assets") ?: return null
    var best: String? = null
    var bestRank = -1
    for (i in 0 until assets.length()) {
        val asset = assets.optJSONObject(i) ?: continue
        val url = asset.webLink("browser_download_url") ?: continue
        val name = asset.text("name").ifBlank { URI(url).path.substringAfterLast('/') }.lowercase()
        if (!name.endsWith(".apk")) continue
        val rank = when {
            "unsigned" in name -> 0
            "debug" in name -> 1
            "release" in name -> 3
            else -> 2
        }
        if (rank > bestRank) {
            bestRank = rank
            best = url
        }
    }
    return best
}

internal fun parseReleaseJson(json: String, currentVersion: String): UpdateResult {
    val invalid = UpdateResult.Error("无法读取版本信息，请前往 GitHub 查看。")
    return try {
        val release = JSONObject(json)
        val tag = release.text("tag_name")
        if (parseVersion(tag) <= parseVersion(currentVersion)) {
            UpdateResult.UpToDate("当前已是最新版本")
        } else {
            val link = release.preferredApk() ?: release.webLink("html_url") ?: REPO_URL
            UpdateResult.Available(tag.removePrefix("v").removePrefix("V"), release.text("body"), link)
        }
    } catch (_: JSONException) {
        invalid
    } catch (_: IllegalArgumentException) {
        invalid
    }
}

internal suspend fun checkLatestRelease(
    currentVersion: String = BuildConfig.VERSION_NAME,
    openConnection: (URL) -> HttpURLConnection = { it.openConnection() as HttpURLConnection }
): UpdateResult = withContext(Dispatchers.IO) {
    var connection: HttpURLConnection? = null
    try {
        connection = openConnection(URL(LATEST_API))
        connection.connectTimeout = 6000
        connection.readTimeout = 6000
        connection.setRequestProperty("Accept", "application/vnd.github+json")
        connection.setRequestProperty("User-Agent", "LivePhotoStudio-Android/$currentVersion")
        when (connection.responseCode) {
            HttpURLConnection.HTTP_OK -> {
                val json = connection.inputStream.bufferedReader(Charsets.UTF_8).use { it.readText() }
                parseReleaseJson(json, currentVersion)
            }
            HttpURLConnection.HTTP_NOT_FOUND ->
                UpdateResult.UpToDate("当前已是最新版本（暂未发布线上新版本）")
            403, 429 -> UpdateResult.Error("GitHub 暂时限制了访问，请稍后重试。")
            else -> UpdateResult.Error("暂时无法获取新版本，请稍后重试。")
        }
    } catch (_: SocketTimeoutException) {
        UpdateResult.Error("连接 GitHub 超时，请稍后重试。")
    } catch (_: IOException) {
        UpdateResult.Error("无法连接 GitHub，请检查网络后重试。")
    } catch (_: SecurityException) {
        UpdateResult.Error("网络访问受限，请检查应用的联网权限。")
    } finally {
        connection?.disconnect()
    }
}
