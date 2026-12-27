package com.livephoto.studio

import android.content.ContentValues
import android.content.Context
import android.media.MediaScannerConnection
import android.net.Uri
import android.os.Build
import android.os.Environment
import android.provider.MediaStore
import java.io.File
import java.io.OutputStream
import java.time.LocalDateTime
import java.time.format.DateTimeFormatter
import java.util.Locale
import kotlin.random.Random
import kotlinx.coroutines.CompletableDeferred
import kotlinx.coroutines.withTimeoutOrNull

data class SavedPhoto(val uri: Uri?, val name: String, val bytes: Long, val audioFallback: Boolean = false) {
    val path get() = "$album/$name"
}

private val album = "${Environment.DIRECTORY_DCIM}/Camera"
private const val JPEG = "image/jpeg"

@Suppress("DEPRECATION")
suspend fun Context.publish(
    project: Project, jpeg: ByteArray, movie: File, now: LocalDateTime
): SavedPhoto {
    val stamp = now.format(DateTimeFormatter.ofPattern("yyyyMMdd_HHmmss", Locale.US))
    val suffix = Random.nextInt(10000).toString().padStart(4, '0')
    val name = "${project.mode.prefix}_${stamp}_$suffix.jpg"
    fun write(stream: OutputStream) = stream.buffered().use { out ->
        movie.inputStream().use { input ->
            MotionPhotoPackager.write(jpeg, input, movie.length(), project.clip, project.mode, out,
                project.effectiveDurationMs, project.motionEffect == MotionEffect.REVERSE)
        }
    }
    if (Build.VERSION.SDK_INT >= Build.VERSION_CODES.Q) {
        val values = ContentValues().apply {
            put(MediaStore.Images.Media.DISPLAY_NAME, name)
            put(MediaStore.Images.Media.MIME_TYPE, JPEG)
            put(MediaStore.Images.Media.RELATIVE_PATH, album)
            put(MediaStore.Images.Media.IS_PENDING, 1)
        }
        val resolver = contentResolver
        val uri = checkNotNull(resolver.insert(MediaStore.Images.Media.EXTERNAL_CONTENT_URI, values))
        try {
            val length = write(checkNotNull(resolver.openOutputStream(uri)))
            values.clear()
            values.put(MediaStore.Images.Media.IS_PENDING, 0)
            check(resolver.update(uri, values, null, null) == 1)
            return SavedPhoto(uri, name, length)
        } catch (error: Throwable) {
            runCatching { resolver.delete(uri, null, null) }
            throw error
        }
    }
    val folder = File(Environment.getExternalStoragePublicDirectory(Environment.DIRECTORY_DCIM), "Camera")
    check(folder.isDirectory || folder.mkdirs())
    val file = File(folder, name)
    check(file.createNewFile())
    val bytes = try {
        write(file.outputStream())
    } catch (error: Throwable) {
        file.delete()
        throw error
    }
    val scanned = CompletableDeferred<Uri?>()
    MediaScannerConnection.scanFile(this, arrayOf(file.path), arrayOf(JPEG)) { _, uri ->
        scanned.complete(uri)
    }
    val uri = withTimeoutOrNull(20_000) { scanned.await() } ?: runCatching {
        val collection = MediaStore.Images.Media.EXTERNAL_CONTENT_URI
        contentResolver.query(collection, arrayOf(MediaStore.Images.Media._ID),
            "${MediaStore.Images.Media.DATA}=?", arrayOf(file.path), null)?.use {
            if (it.moveToFirst()) android.content.ContentUris.withAppendedId(collection, it.getLong(0)) else null
        }
    }.getOrNull()
    return SavedPhoto(uri, name, bytes)
}
