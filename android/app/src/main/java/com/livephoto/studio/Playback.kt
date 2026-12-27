package com.livephoto.studio

import android.content.Context
import android.view.LayoutInflater
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.PlayArrow
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.semantics.contentDescription
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.unit.dp
import androidx.compose.ui.viewinterop.AndroidView
import androidx.lifecycle.Lifecycle
import androidx.lifecycle.LifecycleEventObserver
import androidx.lifecycle.compose.LocalLifecycleOwner
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.util.UnstableApi
import androidx.media3.exoplayer.ExoPlayer
import androidx.media3.ui.PlayerView
import kotlinx.coroutines.delay

internal class Playback(context: Context, project: Project, private val failure: () -> Unit) {
    val player = ExoPlayer.Builder(context.applicationContext).build()
    private var window: Clip? = null
    var position by mutableLongStateOf(0L)
        private set
    var playing by mutableStateOf(false)
        private set

    init {
        player.addListener(object : Player.Listener {
            override fun onPlayerError(error: PlaybackException) { playing = false; failure() }
            override fun onEvents(player: Player, events: Player.Events) {
                playing = player.playWhenReady && player.playbackState != Player.STATE_ENDED
            }
        })
        player.setMediaItem(project.mediaItem(false), project.clip.startMs)
        player.prepare()
    }

    fun time() = (window?.startMs ?: 0) + player.currentPosition.coerceAtLeast(0)
    fun tick() { position = time() }

    // Edit against the full source. During loop playback ExoPlayer enforces both sample
    // boundaries itself, independent of UI polling, even for a 500 ms selection.
    fun seek(project: Project, at: Long) {
        player.pause()
        val target = at.coerceIn(0, project.video.duration - 1)
        if (window != null) {
            window = null
            player.repeatMode = Player.REPEAT_MODE_OFF
            player.setMediaItem(project.mediaItem(false), target)
            player.prepare()
        } else player.seekTo(target)
        position = target
    }

    fun play(project: Project, loop: Boolean) {
        val clip = project.clip
        val now = time()
        if (loop) {
            val at = if (now >= clip.startMs && now < clip.endMs - 1) now else clip.startMs
            window = clip
            player.repeatMode = Player.REPEAT_MODE_ONE
            player.setMediaItem(project.mediaItem(true), at - clip.startMs)
        } else {
            window = null
            player.repeatMode = Player.REPEAT_MODE_OFF
            player.setMediaItem(project.mediaItem(false), if (now >= project.video.duration - 1) 0 else now)
        }
        player.prepare()
        player.play()
    }

    fun pause() { player.pause(); tick() }
}

@Composable
internal fun rememberPlayback(project: Project, failure: () -> Unit): Playback {
    val context = LocalContext.current
    val owner = LocalLifecycleOwner.current
    val playback = remember(project.video, owner) { Playback(context, project, failure) }
    DisposableEffect(playback) {
        val observer = LifecycleEventObserver { _, event ->
            when (event) {
                Lifecycle.Event.ON_STOP -> { playback.pause(); playback.player.stop() }
                Lifecycle.Event.ON_START -> if (playback.player.playbackState == Player.STATE_IDLE) playback.player.prepare()
                else -> Unit
            }
        }
        owner.lifecycle.addObserver(observer)
        onDispose {
            owner.lifecycle.removeObserver(observer)
            playback.player.release()
        }
    }
    LaunchedEffect(playback, project.mute) { playback.player.volume = if (project.mute) 0f else 1f }
    LaunchedEffect(playback, playback.playing) {
        while (playback.playing) {
            playback.tick()
            delay(50)
        }
        playback.tick()
    }
    return playback
}

@androidx.annotation.OptIn(UnstableApi::class)
@Composable
internal fun PlayerPanel(project: Project, playback: Playback, loop: Boolean, setLoop: (Boolean) -> Unit) {
    Box(Modifier.fillMaxWidth().height(244.dp).clip(RoundedCornerShape(20.dp))
        .background(Color(0xFF17142B)), contentAlignment = Alignment.Center) {
        AndroidView(
            factory = { LayoutInflater.from(it).inflate(R.layout.player, null) as PlayerView },
            modifier = Modifier.aspectRatio(project.innerSize.ratio),
            onRelease = { it.player = null },
            update = { if (it.player !== playback.player) it.player = playback.player }
        )
    }
    Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
        FilledIconButton(onClick = {
            if (playback.playing) playback.pause() else playback.play(project, loop)
        }) {
            if (playback.playing) {
                Row(Modifier.semantics { contentDescription = "暂停" },
                    horizontalArrangement = Arrangement.spacedBy(4.dp)) {
                    repeat(2) { Box(Modifier.size(4.dp, 16.dp).background(Color.White)) }
                }
            } else Icon(Icons.Default.PlayArrow, "播放")
        }
        Text(seconds(playback.position), style = MaterialTheme.typography.labelLarge)
        Spacer(Modifier.weight(1f))
        Text("循环预览片段", style = MaterialTheme.typography.labelMedium)
        Spacer(Modifier.width(8.dp))
        Switch(loop, onCheckedChange = {
            setLoop(it)
            if (playback.playing) playback.play(project, it)
            else playback.seek(project, if (it) project.clip.startMs else playback.time())
        })
    }
}
