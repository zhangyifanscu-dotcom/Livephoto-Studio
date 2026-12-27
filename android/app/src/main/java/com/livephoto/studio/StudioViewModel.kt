package com.livephoto.studio

import android.app.Application
import android.graphics.Bitmap
import android.net.Uri
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.setValue
import androidx.lifecycle.AndroidViewModel
import androidx.lifecycle.viewModelScope
import java.io.File
import java.nio.file.Files
import java.time.LocalDateTime
import kotlinx.coroutines.*
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock

enum class QueueStatus(val title: String) {
    PENDING("待转换"), RUNNING("转换中"), DONE("已完成"), FAILED("失败")
}

data class QueueItem(
    val id: Long,
    val video: Video,
    val clip: Clip = ClipRangeMath.initial(video.duration),
    val customCover: Uri? = null,
    val status: QueueStatus = QueueStatus.PENDING,
    val savedPhoto: SavedPhoto? = null,
    val error: String? = null
) {
    val pending get() = status == QueueStatus.PENDING || status == QueueStatus.FAILED
    fun withSettings(settings: Project) = settings.copy(video = video, clip = clip, custom = customCover)
}

data class BatchProgress(val completed: Int, val total: Int, val fraction: Float, val failed: Int)

class StudioViewModel(private val app: Application) : AndroidViewModel(app) {
    var splashCompleted by mutableStateOf(false)
        private set
    var checkingUpdate by mutableStateOf(false)
        private set
    var updateResult by mutableStateOf<UpdateResult?>(null)
        private set

    init {
        checkForUpdates(silent = true)
    }

    fun finishSplash() {
        splashCompleted = true
    }

    fun checkForUpdates(silent: Boolean = false) {
        if (checkingUpdate) return
        checkingUpdate = true
        viewModelScope.launch {
            try {
                val result = checkLatestRelease()
                if (!silent || result !is UpdateResult.Error) updateResult = result
            } finally {
                checkingUpdate = false
            }
        }
    }

    var queue by mutableStateOf<List<QueueItem>>(emptyList())
        private set
    var activeId by mutableStateOf<Long?>(null)
        private set
    var project by mutableStateOf<Project?>(null)
        private set
    var preview by mutableStateOf<Bitmap?>(null)
        private set
    var previewError by mutableStateOf(false)
        private set
    val saved get() = queue.firstOrNull { it.id == activeId }?.savedPhoto
    var error by mutableStateOf<String?>(null)
    var busy by mutableStateOf<String?>(null)
        private set
    var batch by mutableStateOf<BatchProgress?>(null)
        private set
    var canCancel by mutableStateOf(false)
        private set
    var singleSaveCount by mutableStateOf(0)
        private set
    private var nextId = 0L
    private var coverJob: Job? = null
    private var exportJob: Job? = null
    private val decoder = Mutex()
    private var cachedSource: Pair<CoverKey, Bitmap>? = null

    fun open(uris: List<Uri>, replace: Boolean) {
        if (busy != null || uris.isEmpty()) return
        busy = "正在读取视频"
        viewModelScope.launch {
            try {
                val added = mutableListOf<QueueItem>()
                var invalid = 0
                var tooShort = 0
                for ((index, uri) in uris.withIndex()) {
                    busy = "正在读取视频  ${index + 1} / ${uris.size}"
                    try {
                        val video = withContext(Dispatchers.IO) { app.inspectVideo(uri) }
                        if (video.duration < ClipRangeMath.MIN) tooShort++
                        else added.add(QueueItem(++nextId, video))
                    } catch (e: CancellationException) {
                        throw e
                    } catch (_: Exception) {
                        invalid++
                    }
                }
                if (added.isNotEmpty()) {
                    val index = queue.indexOfFirst { it.id == activeId }
                    queue = if (replace && index >= 0) queue.take(index) + added + queue.drop(index + 1)
                        else queue + added
                    batch = null
                    activate(added.first())
                }
                if (invalid + tooShort > 0) error = listOfNotNull(
                    if (tooShort > 0) "已跳过 $tooShort 个不足 0.5 秒的视频。" else null,
                    if (invalid > 0) "无法读取 $invalid 个视频，请选择本机可播放的视频。" else null
                ).joinToString("\n")
            } finally {
                busy = null
            }
        }
    }

    private fun activate(item: QueueItem) {
        val next = item.withSettings(project ?: Project(item.video))
        activeId = item.id
        project = next
        preview = null
        loadCover(next)
    }

    fun select(item: QueueItem) {
        if (busy == null && item.id != activeId) activate(item)
    }

    fun remove(item: QueueItem) {
        if (busy != null || queue.size <= 1) return
        val index = queue.indexOfFirst { it.id == item.id }
        if (index < 0) return
        queue = queue.filterNot { it.id == item.id }
        batch = null
        if (activeId == item.id) activate(queue[index.coerceAtMost(queue.lastIndex)])
    }

    private fun update(item: QueueItem) {
        queue = queue.map { if (it.id == item.id) item else it }
    }

    fun edit(next: Project) {
        if (busy != null) return
        val old = project ?: return
        if (old == next || old.video != next.video) return
        project = next
        val active = queue.first { it.id == activeId }
        // A completed file stays in the gallery. Only edits to this row requeue it.
        if (active.clip != next.clip || active.customCover != next.custom || queue.size == 1) {
            update(QueueItem(active.id, next.video, next.clip, next.custom))
            batch = null
        }
        if (old.previewKey != next.previewKey || old.coverFilter != next.coverFilter ||
            old.coverFrame != next.coverFrame || old.frameCaption != next.frameCaption ||
            (next.coverFrame == CoverFrame.MINIMAL && old.effectiveDurationMs != next.effectiveDurationMs)) {
            loadCover(next, old.previewKey != next.previewKey)
        }
    }

    private fun loadCover(next: Project, debounce: Boolean = false) {
        coverJob?.cancel()
        previewError = false
        coverJob = viewModelScope.launch {
            if (debounce) delay(75)
            try {
                preview = withContext(Dispatchers.IO) {
                    decoder.withLock {
                        val key = next.previewKey
                        val source = cachedSource?.takeIf { it.first == key }?.second ?: run {
                            val decoded = app.coverSource(next, preview = true)
                            cachedSource?.second?.recycle()
                            cachedSource = key to decoded
                            decoded
                        }
                        currentCoroutineContext().ensureActive()
                        next.renderCover(source)
                    }
                }
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                preview = null
                previewError = true
            }
        }
    }

    fun cancel() {
        if (canCancel) exportJob?.cancel()
    }

    fun export(all: Boolean) {
        val settings = project ?: return
        if (busy != null) return
        val items = queue.filter { if (all) it.pending else it.id == activeId }
        if (items.isEmpty()) return
        busy = "正在准备导出"
        canCancel = true
        batch = if (all) BatchProgress(0, items.size, 0f, 0) else null
        exportJob = viewModelScope.launch {
            var failed = 0
            try {
                // Release the player before allocating another decoder.
                delay(100)
                for ((index, item) in items.withIndex()) {
                    ensureActive()
                    update(item.copy(status = QueueStatus.RUNNING, error = null))
                    canCancel = true
                    try {
                        val result = convert(item.withSettings(settings)) { percent ->
                            busy = "正在转码视频  $percent%"
                            if (all) batch = BatchProgress(index, items.size,
                                (index + percent * .0095f) / items.size, failed)
                        }
                        update(item.copy(status = QueueStatus.DONE, savedPhoto = result, error = null))
                        if (!all) singleSaveCount++
                    } catch (e: Exception) {
                        if (e is CancellationException && e !is TimeoutCancellationException) {
                            update(item)
                            throw e
                        }
                        val message = when {
                            e is TimeoutCancellationException -> "视频转码超时，请尝试兼容优先。"
                            !canCancel -> "保存失败，请检查存储空间和相册写入权限。"
                            busy == "正在生成封面" -> "无法生成封面，请更换封面后重试。"
                            else -> "导出失败，请检查可用空间，尝试兼容优先或更换视频。"
                        }
                        failed++
                        update(item.copy(status = QueueStatus.FAILED, error = message, savedPhoto = null))
                        if (!all) error = message
                    }
                    if (all) batch = BatchProgress(index + 1, items.size, (index + 1f) / items.size, failed)
                }
            } finally {
                if (!isActive) batch = null
                busy = null
                canCancel = false
            }
        }
    }

    private suspend fun convert(settings: Project, progress: (Int) -> Unit): SavedPhoto {
        busy = "正在准备导出"
        val now = LocalDateTime.now()
        val label = frameLabel(settings.coverFrame, settings.frameCaption, now.toLocalDate())
        var directory: File? = null
        try {
            val p = withContext(Dispatchers.IO) {
                directory = Files.createTempDirectory(app.cacheDir.toPath(), "live-").toFile()
                settings.copy(frameCaption = label).forEncoder()
            }
            val dir = checkNotNull(directory)
            val movie = File(dir, "clip.mp4")
            busy = "正在生成封面"
            // Freeze the MONO contrast pivot and date for both halves of this motion photo.
            val cover = withContext(Dispatchers.IO) {
                decoder.withLock { app.encodeCover(p, File(dir, "cover.jpg"), now) }
            }
            busy = "正在转码视频"
            val silent = coroutineScope {
                app.transcode(p, movie, cover.meanLuma) { percent ->
                    launch(Dispatchers.Main.immediate) { progress(percent) }
                }
            }
            currentCoroutineContext().ensureActive()
            canCancel = false
            busy = "正在保存到相册"
            return withContext(Dispatchers.IO + NonCancellable) {
                app.publish(p, cover.jpeg, movie, now).copy(audioFallback = silent)
            }
        } finally {
            withContext(Dispatchers.IO + NonCancellable) { directory?.deleteRecursively() }
        }
    }
}
