package com.livephoto.studio

import android.Manifest
import android.content.ActivityNotFoundException
import android.content.ClipData
import android.content.ClipboardManager
import android.content.Intent
import android.content.pm.PackageManager
import android.net.Uri
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.rememberLauncherForActivityResult
import androidx.activity.compose.setContent
import androidx.activity.enableEdgeToEdge
import androidx.activity.result.PickVisualMediaRequest
import androidx.activity.result.contract.ActivityResultContracts.GetMultipleContents
import androidx.activity.result.contract.ActivityResultContracts.PickMultipleVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.PickVisualMedia
import androidx.activity.result.contract.ActivityResultContracts.RequestPermission
import androidx.compose.foundation.*
import androidx.compose.animation.core.animateFloatAsState
import androidx.compose.foundation.lazy.LazyColumn
import androidx.compose.foundation.lazy.items
import androidx.compose.foundation.layout.*
import androidx.compose.foundation.relocation.BringIntoViewRequester
import androidx.compose.foundation.relocation.bringIntoViewRequester
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.foundation.shape.RoundedCornerShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material.icons.filled.Delete
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.runtime.saveable.rememberSaveable
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.drawBehind
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.graphics.PathEffect
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.asImageBitmap
import androidx.compose.ui.layout.ContentScale
import androidx.compose.ui.platform.LocalContext
import androidx.compose.ui.platform.LocalConfiguration
import androidx.compose.ui.res.painterResource
import androidx.compose.ui.semantics.Role
import androidx.compose.ui.semantics.semantics
import androidx.compose.ui.semantics.stateDescription
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.text.style.TextOverflow
import androidx.compose.ui.text.style.TextAlign
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.lifecycle.viewmodel.compose.viewModel
import java.util.Locale
import kotlin.math.roundToLong
import kotlinx.coroutines.launch

private val violet = Color(0xFF6042CF)
private val ink = Color(0xFF211C3B)
private val muted = Color(0xFF68647E)
private val lilac = Color(0xFFEFEAFF)
private const val WECHAT_ID = "zhangyifan5045"
private val palette = lightColorScheme(
    primary = violet, onPrimary = Color.White, primaryContainer = lilac, onPrimaryContainer = violet,
    background = Color(0xFFF7F6FD), onBackground = ink, surface = Color.White, onSurface = ink,
    onSurfaceVariant = muted, secondaryContainer = lilac, onSecondaryContainer = violet
)

class MainActivity : ComponentActivity() {
    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        enableEdgeToEdge()
        setContent { MaterialTheme(colorScheme = palette) { Studio() } }
    }
}

@OptIn(ExperimentalFoundationApi::class)
@Composable
private fun Studio(model: StudioViewModel = viewModel()) {
    val context = LocalContext.current
    val project = model.project
    val busy = model.busy
    var replace by rememberSaveable { mutableStateOf(false) }
    var batchRequested by rememberSaveable { mutableStateOf(false) }
    val onVideo: (List<Uri>) -> Unit = { model.open(it, replace) }
    val video = rememberLauncherForActivityResult(PickMultipleVisualMedia(), onVideo)
    val fallback = rememberLauncherForActivityResult(GetMultipleContents(), onVideo)
    val image = rememberLauncherForActivityResult(PickVisualMedia()) { uri ->
        if (uri != null) model.project?.let { model.edit(it.copy(custom = uri)) }
    }
    val permission = rememberLauncherForActivityResult(RequestPermission()) { granted ->
        if (granted) model.export(batchRequested) else model.error = "此版本的安卓需要存储写入权限才能保存到相册。"
    }
    fun choose(change: Boolean = false) {
        replace = change
        try {
            if (PickVisualMedia.isPhotoPickerAvailable(context))
                video.launch(PickVisualMediaRequest(PickVisualMedia.VideoOnly))
            else fallback.launch("video/*")
        } catch (_: ActivityNotFoundException) {
            try { fallback.launch("video/*") }
            catch (_: ActivityNotFoundException) { model.error = "未找到可用的视频选择器。" }
        }
    }
    val scroll = rememberScrollState()
    val scope = rememberCoroutineScope()
    val snackbar = remember { SnackbarHostState() }
    val about = remember { BringIntoViewRequester() }
    val result = remember { BringIntoViewRequester() }
    var lastSave by rememberSaveable { mutableIntStateOf(0) }
    LaunchedEffect(model.singleSaveCount) {
        if (model.singleSaveCount > lastSave) {
            lastSave = model.singleSaveCount
            withFrameNanos { }
            result.bringIntoView()
        }
    }
    val playback = if (project != null && busy == null) {
        key(model.activeId) {
            rememberPlayback(project) { model.error = "预览播放失败，请更换视频或检查系统解码支持。" }
        }
    } else null
    var loop by rememberSaveable(model.activeId) { mutableStateOf(true) }
    fun export(all: Boolean) {
        playback?.pause()
        batchRequested = all
        if (Build.VERSION.SDK_INT < 29 && context.checkSelfPermission(
                Manifest.permission.WRITE_EXTERNAL_STORAGE) != PackageManager.PERMISSION_GRANTED)
            permission.launch(Manifest.permission.WRITE_EXTERNAL_STORAGE)
        else model.export(all)
    }

    Scaffold(containerColor = palette.background, snackbarHost = { SnackbarHost(snackbar) }) { padding ->
        Column(Modifier.fillMaxSize().padding(padding).imePadding().verticalScroll(scroll)
            .padding(horizontal = if (LocalConfiguration.current.screenWidthDp <= 390) 10.dp else 16.dp,
                vertical = 14.dp), horizontalAlignment = Alignment.CenterHorizontally) {
            Column(Modifier.widthIn(max = 680.dp).fillMaxWidth(), verticalArrangement = Arrangement.spacedBy(14.dp)) {
                Row(verticalAlignment = Alignment.CenterVertically) {
                    Logo(40)
                    Spacer(Modifier.width(10.dp))
                    Column(Modifier.weight(1f)) {
                        Text("LivePhoto Studio", fontWeight = FontWeight.Bold,
                            fontSize = if (project != null && LocalConfiguration.current.screenWidthDp < 370) 16.sp else 19.sp,
                            color = ink)
                        Text("实况照片工作室", color = muted, fontSize = 12.sp)
                    }
                    if (project != null) TextButton(onClick = { choose(true) },
                        contentPadding = PaddingValues(horizontal = 6.dp)) { Text("更换视频") }
                    val hasUpdate = model.updateResult is UpdateResult.Available
                    TextButton(onClick = { scope.launch { about.bringIntoView() } },
                        modifier = Modifier.widthIn(min = 48.dp).semantics {
                            if (hasUpdate) stateDescription = "有新版本"
                        }, contentPadding = PaddingValues(horizontal = 8.dp)) {
                        Box {
                            Text("关于", color = violet)
                            if (hasUpdate) Spacer(Modifier.align(Alignment.TopEnd).offset(x = 7.dp)
                                .size(7.dp).background(Color(0xFFFA716B), CircleShape))
                        }
                    }
                }
                if (project == null) {
                    Welcome { choose() }
                } else {
                    val clip = project.clip
                    val source = project.video
                    val total = source.duration
                    if (model.queue.size >= 2) {
                        QueueCard(model, { choose() }, { export(true) })
                    } else {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(source.name, Modifier.weight(1f), color = muted, fontSize = 13.sp,
                                maxLines = 1, overflow = TextOverflow.Ellipsis)
                            TextButton(onClick = { choose() }) { Text("添加更多视频") }
                        }
                    }
                    if (playback != null) PlayerPanel(project, playback, loop) { loop = it }
                    else Spacer(Modifier.height(292.dp))

                    Section {
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Heading("剪辑范围")
                            Spacer(Modifier.weight(1f))
                            TextButton(onClick = {
                                model.edit(project.copy(clip = ClipRangeMath.initial(total)))
                                playback?.seek(project, 0)
                            }) { Text("重置为 3 秒") }
                        }
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            Text("${seconds(clip.startMs)} – ${seconds(clip.endMs)}",
                                fontSize = 18.sp, fontWeight = FontWeight.SemiBold)
                            Spacer(Modifier.width(10.dp))
                            BadgeText(seconds(clip.durationMs).dropLast(1) + " 秒")
                        }
                        RangeTimeline(clip, total, playback?.position ?: clip.startMs) { next, seek ->
                            model.edit(project.copy(clip = next))
                            playback?.seek(project, seek)
                        }
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Hint("0.0s")
                            Hint("拖两端裁剪 · 拖中间移动")
                            Hint(seconds(total))
                        }
                    }
                    Section {
                        Heading("画面比例")
                        Spacer(Modifier.height(12.dp))
                        Choices(Aspect.entries, project.aspect, { it.title }) { model.edit(project.copy(aspect = it)) }
                    }
                    Section {
                        Heading("实况封面")
                        Spacer(Modifier.height(12.dp))
                        Row(verticalAlignment = Alignment.CenterVertically) {
                            val compact = LocalConfiguration.current.screenWidthDp <= 470
                            Box(Modifier.fillMaxWidth(if (compact) .42f else .46f)
                                .height(if (compact) 154.dp else 200.dp).clip(RoundedCornerShape(14.dp))
                                .background(lilac), contentAlignment = Alignment.Center) {
                                val bitmap = model.preview
                                when {
                                    model.previewError -> Hint("读取失败")
                                    bitmap == null -> CircularProgressIndicator(Modifier.size(22.dp))
                                    else -> Image(bitmap.asImageBitmap(), "封面预览", Modifier.fillMaxSize(),
                                        contentScale = ContentScale.Fit)
                                }
                            }
                            Spacer(Modifier.width(14.dp))
                            Column {
                                if (project.custom != null) {
                                    TextButton(onClick = { model.edit(project.copy(custom = null)) }) { Text("清除自定义封面") }
                                } else {
                                    TextButton(onClick = {
                                        if (playback != null) {
                                            playback.pause()
                                            val updated = clip.withCover(playback.time())
                                            model.edit(project.copy(clip = updated))
                                            playback.seek(project, updated.coverMs)
                                        }
                                    }) { Text("设为当前播放帧") }
                                }
                                OutlinedButton(onClick = {
                                    try { image.launch(PickVisualMediaRequest(PickVisualMedia.ImageOnly)) }
                                    catch (_: ActivityNotFoundException) { model.error = "未找到可用的图片选择器。" }
                                }) { Text("自定义封面图") }
                            }
                        }
                        Spacer(Modifier.height(14.dp))
                        Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
                            Hint(if (project.custom == null) "封面微调" else "实况照片时间点")
                            Text(seconds(clip.coverMs, 3), color = violet, fontWeight = FontWeight.Medium)
                        }
                        Slider(value = (clip.coverMs - clip.startMs).toFloat(), onValueChange = {
                            val next = clip.withCover(clip.startMs + it.roundToLong())
                            model.edit(project.copy(clip = next))
                            playback?.seek(project, next.coverMs)
                        }, valueRange = 0f..clip.durationMs.toFloat())
                        SettingTitle("封面滤镜")
                        Choices(CoverFilter.entries, project.coverFilter, { it.title }, effects = true) {
                            model.edit(project.copy(coverFilter = it))
                        }
                        if (project.coverFilter != CoverFilter.NONE) {
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Text("滤镜作用于动态画面", Modifier.weight(1f))
                                Switch(project.applyFilterToVideo, { model.edit(project.copy(applyFilterToVideo = it)) })
                            }
                        }
                        SettingTitle("相框")
                        Choices(CoverFrame.entries, project.coverFrame, { it.title }, effects = true) {
                            model.edit(project.copy(coverFrame = it))
                        }
                        if (project.coverFrame != CoverFrame.NONE) {
                            OutlinedTextField(
                                value = project.frameCaption,
                                onValueChange = { model.edit(project.copy(frameCaption = it.take(80))) },
                                modifier = Modifier.fillMaxWidth().padding(top = 10.dp),
                                singleLine = true, shape = RoundedCornerShape(13.dp),
                                placeholder = { Text("添加一句话或日期（可选）", fontSize = 14.sp) },
                                colors = OutlinedTextFieldDefaults.colors(
                                    focusedContainerColor = palette.background,
                                    unfocusedContainerColor = palette.background,
                                    unfocusedBorderColor = Color(0xFFEDEBF7)
                                )
                            )
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Text("相框作用于动态画面", Modifier.weight(1f))
                                Switch(project.applyFrameToVideo, { model.edit(project.copy(applyFrameToVideo = it)) })
                            }
                        }
                    }
                    Section {
                        Heading("导出设置")
                        Spacer(Modifier.height(14.dp))
                        Choices(Quality.entries, project.quality, { it.title }) { model.edit(project.copy(quality = it)) }
                        Spacer(Modifier.height(8.dp))
                        Hint("${project.output.width} × ${project.output.height} 像素  ·  H.264  ·  ${project.quality.bitrate / 1000000} Mbps")
                        SettingTitle("动态特效")
                        Choices(MotionEffect.entries, project.motionEffect, { it.title }, effects = true) {
                            model.edit(project.copy(motionEffect = it))
                        }
                        Spacer(Modifier.height(8.dp))
                        Hint("导出时长 ${seconds(project.effectiveDurationMs)} · 播放器预览原片段")
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text(if (source.audio) "静音导出" else "原视频无音轨", Modifier.weight(1f))
                            Switch(project.mute || !source.audio, { model.edit(project.copy(mute = it)) }, enabled = source.audio)
                        }
                        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                            Text("音频淡入淡出", Modifier.weight(1f), color = if (project.hasSound) ink else muted)
                            Switch(project.hasSound && project.audioFade, { model.edit(project.copy(audioFade = it)) },
                                enabled = project.hasSound)
                        }
                        HorizontalDivider(color = lilac, modifier = Modifier.padding(vertical = 10.dp))
                        ExportMode.entries.forEach { mode ->
                            Row(Modifier.fillMaxWidth().clickable(role = Role.RadioButton) {
                                model.edit(project.copy(mode = mode))
                            }.heightIn(min = 48.dp), verticalAlignment = Alignment.CenterVertically) {
                                RadioButton(selected = mode == project.mode, onClick = null)
                                Spacer(Modifier.width(10.dp))
                                Text(mode.label, fontSize = 15.sp)
                            }
                        }
                    }
                    Button(onClick = { export(false) }, enabled = busy == null && !model.previewError,
                        modifier = Modifier.fillMaxWidth().height(54.dp)) {
                        Text("生成并保存到相册", fontSize = 16.sp, fontWeight = FontWeight.Bold)
                    }
                    model.saved?.let { photo ->
                        Section(Modifier.bringIntoViewRequester(result)) {
                            Row(verticalAlignment = Alignment.CenterVertically) {
                                Icon(Icons.Default.Check, null, tint = Color(0xFF157A62))
                                Spacer(Modifier.width(8.dp))
                                Heading("已保存到相册")
                            }
                            Spacer(Modifier.height(10.dp))
                            Text(photo.name, fontWeight = FontWeight.Medium)
                            Hint(String.format(Locale.US, "%.2f MB", photo.bytes / 1048576.0))
                            Hint(photo.path)
                            if (photo.audioFallback) Hint("设备不支持此音轨编码，已静音保存。")
                            if (photo.uri != null) {
                                TextButton(onClick = {
                                    val intent = Intent(Intent.ACTION_VIEW).setDataAndType(photo.uri, "image/jpeg")
                                        .addFlags(Intent.FLAG_GRANT_READ_URI_PERMISSION)
                                    try { context.startActivity(intent) }
                                    catch (_: Exception) { model.error = "请打开系统相册，在相机目录查看照片。" }
                                }) { Text("在相册中查看") }
                            } else Hint("正在等待相册索引，请稍后在相机目录查看。")
                        }
                    }
                }
                AboutCard(Modifier.bringIntoViewRequester(about), model.updateResult, model.checkingUpdate,
                    onCheck = { model.checkForUpdates() },
                    feedback = { message ->
                        scope.launch {
                            snackbar.currentSnackbarData?.dismiss()
                            snackbar.showSnackbar(message)
                        }
                    })
                Spacer(Modifier.height(12.dp))
            }
        }
    }
    if (busy != null) AlertDialog(
        onDismissRequest = {}, icon = { if (model.batch == null) CircularProgressIndicator() },
        title = { Text(busy, fontSize = 18.sp) },
        text = {
            model.batch?.let { state ->
                Column {
                    model.queue.firstOrNull { it.status == QueueStatus.RUNNING }?.let {
                        Text(it.video.name, maxLines = 1, overflow = TextOverflow.Ellipsis)
                    }
                    BatchBar(state)
                }
            }
        },
        confirmButton = { if (model.canCancel) TextButton(onClick = model::cancel) { Text("取消导出") } }
    )
    model.error?.let { message ->
        AlertDialog(onDismissRequest = { model.error = null }, text = { Text(message) },
            confirmButton = { TextButton(onClick = { model.error = null }) { Text("知道了") } })
    }
    if (!model.splashCompleted) SplashOverlay(model::finishSplash)
}

@Composable
private fun Section(modifier: Modifier = Modifier, content: @Composable ColumnScope.() -> Unit) {
    Surface(modifier = modifier, shape = RoundedCornerShape(20.dp), color = Color.White, shadowElevation = 1.dp) {
        val inset = if (LocalConfiguration.current.screenWidthDp <= 390) 12.dp else 16.dp
        Column(Modifier.fillMaxWidth().padding(inset), content = content)
    }
}

@OptIn(ExperimentalLayoutApi::class)
@Composable
private fun AboutCard(
    modifier: Modifier, result: UpdateResult?, checking: Boolean,
    onCheck: () -> Unit, feedback: (String) -> Unit
) {
    val context = LocalContext.current
    fun open(url: String) {
        try {
            context.startActivity(Intent(Intent.ACTION_VIEW, Uri.parse(url)))
        } catch (_: ActivityNotFoundException) {
            feedback("未找到可用的浏览器")
        } catch (_: SecurityException) {
            feedback("无法打开链接，请检查浏览器设置")
        }
    }

    Section(modifier) {
        Heading("关于与软件更新")
        Spacer(Modifier.height(16.dp))
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            Logo(44)
            Column(Modifier.weight(1f)) {
                Text("LivePhoto Studio", fontSize = 16.sp, fontWeight = FontWeight.Bold, color = ink)
                Text("作者：Yifan Zhang", color = muted, fontSize = 13.sp)
            }
            BadgeText("v${BuildConfig.VERSION_NAME}")
        }
        Spacer(Modifier.height(8.dp))
        FlowRow(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.SpaceBetween) {
            Text("联系方式：vx: $WECHAT_ID", Modifier.align(Alignment.CenterVertically),
                fontSize = 13.sp, color = muted)
            TextButton(onClick = {
                context.getSystemService(ClipboardManager::class.java)
                    .setPrimaryClip(ClipData.newPlainText("微信号", WECHAT_ID))
                feedback("已复制微信号")
            }, contentPadding = PaddingValues(horizontal = 6.dp)) {
                Text("复制微信号", fontSize = 13.sp)
            }
        }
        Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(12.dp))
            .background(palette.background).clickable(role = Role.Button, onClickLabel = "打开 GitHub 仓库") {
                open(REPO_URL)
            }.heightIn(min = 48.dp).padding(horizontal = 12.dp, vertical = 8.dp),
            verticalAlignment = Alignment.CenterVertically) {
            Text(REPO_URL.removePrefix("https://"), Modifier.weight(1f), fontSize = 13.sp,
                lineHeight = 18.sp, color = violet)
            Text("↗", color = violet, modifier = Modifier.padding(start = 8.dp))
        }
        HorizontalDivider(Modifier.padding(vertical = 12.dp), color = lilac)
        Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically,
            horizontalArrangement = Arrangement.spacedBy(10.dp)) {
            val status = when {
                checking -> "正在检查更新…"
                result is UpdateResult.Available -> "发现新版本 v${result.version}"
                result is UpdateResult.UpToDate -> result.message
                result is UpdateResult.Error -> result.message
                else -> "通过 GitHub 检查更新"
            }
            Text(status, Modifier.weight(1f), fontSize = 14.sp, lineHeight = 20.sp,
                fontWeight = FontWeight.Medium, color = if (result is UpdateResult.Available) violet else ink)
            FilledTonalButton(onClick = onCheck, enabled = !checking,
                contentPadding = PaddingValues(horizontal = 16.dp)) {
                if (checking) {
                    CircularProgressIndicator(Modifier.size(16.dp), color = violet, strokeWidth = 2.dp)
                    Spacer(Modifier.width(6.dp))
                }
                Text("检查更新")
            }
        }
        if (result is UpdateResult.Available) {
            Spacer(Modifier.height(10.dp))
            Column(Modifier.fillMaxWidth().background(lilac, RoundedCornerShape(14.dp)).padding(12.dp)) {
                if (result.notes.isNotBlank()) {
                    Text(result.notes, fontSize = 14.sp, lineHeight = 21.sp, color = ink,
                        maxLines = 4, overflow = TextOverflow.Ellipsis)
                    Spacer(Modifier.height(12.dp))
                }
                Button(onClick = { open(result.downloadUrl) }, modifier = Modifier.fillMaxWidth()) {
                    Text("下载新版本", fontWeight = FontWeight.Bold)
                }
            }
        } else if (result is UpdateResult.Error && !checking) {
            TextButton(onClick = { open(result.repoUrl) }) { Text("前往 GitHub 查看") }
        }
    }
}

@Composable
private fun Logo(size: Int) {
    Image(painterResource(R.drawable.ic_live), null,
        Modifier.size(size.dp).clip(RoundedCornerShape((size / 3).dp))
            .background(Brush.linearGradient(listOf(Color(0xFF9275FC), Color(0xFF4731BA)))))
}

@Composable
private fun Heading(text: String) = Text(text, color = ink, fontWeight = FontWeight.Bold, fontSize = 17.sp)

@Composable
private fun Hint(text: String) = Text(text, color = muted, fontSize = 12.sp)

@Composable
private fun BadgeText(text: String) = Text(text,
    Modifier.clip(CircleShape).background(lilac).padding(horizontal = 12.dp, vertical = 5.dp),
    color = violet, fontSize = 13.sp, fontWeight = FontWeight.SemiBold)

@Composable
private fun SettingTitle(text: String) {
    Text(text, Modifier.padding(top = 14.dp, bottom = 8.dp), color = ink,
        fontSize = 15.sp, fontWeight = FontWeight.SemiBold)
}

@Composable
private fun <T> Choices(
    items: List<T>, selected: T, title: (T) -> String, effects: Boolean = false, onSelect: (T) -> Unit
) {
    val width = LocalConfiguration.current.screenWidthDp
    val columns = when {
        !effects -> items.size
        items.size == 6 && width <= 655 -> 3
        items.size == 4 && width <= 470 -> 2
        else -> items.size
    }
    Column(verticalArrangement = Arrangement.spacedBy(5.dp)) {
        items.chunked(columns).forEach { row ->
            Row(Modifier.fillMaxWidth(), horizontalArrangement = Arrangement.spacedBy(5.dp)) {
                row.forEach { item ->
                    val active = item == selected
                    Surface(selected = active, onClick = { onSelect(item) }, modifier = Modifier.weight(1f),
                        shape = RoundedCornerShape(13.dp), color = if (active) lilac else palette.background,
                        contentColor = if (active) violet else muted) {
                        Row(Modifier.heightIn(min = if (effects) 42.dp else 46.dp),
                            horizontalArrangement = Arrangement.Center, verticalAlignment = Alignment.CenterVertically) {
                            if (active) Icon(Icons.Default.Check, null, Modifier.size(if (width < 390) 12.dp else 15.dp))
                            Text(title(item), fontSize = when {
                                width < 360 -> 12.sp
                                effects || width < 390 -> 13.sp
                                else -> 14.sp
                            }, fontWeight = FontWeight.SemiBold, textAlign = TextAlign.Center)
                        }
                    }
                }
            }
        }
    }
}

@Composable
private fun BatchBar(state: BatchProgress) {
    val fraction by animateFloatAsState(state.fraction, label = "批量转换进度")
    Spacer(Modifier.height(8.dp))
    Hint("已完成 ${state.completed} / ${state.total}" +
        if (state.failed > 0) "  ·  失败 ${state.failed}" else "")
    LinearProgressIndicator(progress = { fraction }, modifier = Modifier.fillMaxWidth().padding(top = 6.dp),
        color = violet, trackColor = lilac)
}

@Composable
private fun QueueCard(model: StudioViewModel, add: () -> Unit, export: () -> Unit) {
    val queue = model.queue
    val pending = queue.count { it.pending }
    val listState = androidx.compose.foundation.lazy.rememberLazyListState()
    LaunchedEffect(model.activeId) {
        val index = queue.indexOfFirst { it.id == model.activeId }
        if (index >= 0 && listState.layoutInfo.visibleItemsInfo.none { it.index == index })
            listState.scrollToItem(index)
    }
    Section {
        Row(verticalAlignment = Alignment.CenterVertically) {
            Heading("批量队列")
            Spacer(Modifier.weight(1f))
            TextButton(onClick = add) { Text("添加更多视频") }
        }
        LazyColumn(Modifier.fillMaxWidth().heightIn(max = 272.dp), state = listState,
            verticalArrangement = Arrangement.spacedBy(4.dp)) {
            items(queue, key = { it.id }) { item ->
                val active = item.id == model.activeId
                val color = when (item.status) {
                    QueueStatus.DONE -> Color(0xff157a62)
                    QueueStatus.FAILED -> Color(0xffb3261e)
                    else -> violet
                }
                Row(Modifier.fillMaxWidth().clip(RoundedCornerShape(14.dp))
                    .background(if (active) lilac else Color.White)
                    .clickable { model.select(item) }.padding(start = 10.dp),
                    verticalAlignment = Alignment.CenterVertically) {
                    Column(Modifier.weight(1f).padding(vertical = 9.dp, horizontal = 2.dp)) {
                        Text(item.video.name, fontSize = 14.sp, color = ink, fontWeight = FontWeight.SemiBold,
                            maxLines = 1, overflow = TextOverflow.Ellipsis)
                        Hint("${seconds(item.video.duration)} · ${seconds(item.clip.startMs)} – ${seconds(item.clip.endMs)}")
                        item.error?.let { Text(it, color = color, fontSize = 12.sp) }
                        if (item.savedPhoto?.audioFallback == true) Hint("音轨不兼容，已静音保存")
                    }
                    Text(item.status.title, Modifier.background(if (active) Color.White else lilac, CircleShape)
                        .padding(horizontal = 9.dp, vertical = 4.dp), color = color, fontSize = 12.sp)
                    IconButton(onClick = { model.remove(item) }) {
                        Icon(Icons.Default.Delete, "移除 ${item.video.name}", Modifier.size(19.dp), tint = muted)
                    }
                }
            }
        }
        model.batch?.let { BatchBar(it) }
        Spacer(Modifier.height(12.dp))
        Button(onClick = export, enabled = pending > 0 && model.busy == null,
            modifier = Modifier.fillMaxWidth().height(48.dp)) {
            Text(if (pending > 0) "一键批量生成 ($pending)" else "全部已完成", fontWeight = FontWeight.SemiBold)
        }
    }
}

@Composable
private fun Welcome(choose: () -> Unit) {
    Spacer(Modifier.height(14.dp))
    Section {
        val inset = if (LocalConfiguration.current.screenWidthDp <= 500) 12.dp else 24.dp
        Column(Modifier.fillMaxWidth().clip(RoundedCornerShape(16.dp))
            .background(Brush.linearGradient(listOf(Color(0xfff6f2ff), Color(0xfffbfaff), Color(0xfff1f4ff))))
            .drawBehind {
                drawRoundRect(Color(0xffc8bcee), cornerRadius = CornerRadius(16.dp.toPx()),
                    style = Stroke(3.dp.toPx(), pathEffect = PathEffect.dashPathEffect(
                        floatArrayOf(6.dp.toPx(), 4.dp.toPx()))))
            }.clickable(onClick = choose)
            .padding(start = inset, end = inset, top = 36.dp, bottom = 22.dp),
            horizontalAlignment = Alignment.CenterHorizontally) {
            val halo = Brush.linearGradient(listOf(Color(0xffe6deff), Color(0xfff1efff), Color(0xffe0e8ff)))
            Box(Modifier.size(152.dp).background(halo, CircleShape).border(1.dp, Color.White, CircleShape),
                contentAlignment = Alignment.Center) {
                Box(Modifier.size(122.dp).background(Color.White.copy(.5f), CircleShape))
                Logo(90)
            }
            Spacer(Modifier.height(24.dp))
            Text("把片刻留成实况", color = ink, fontWeight = FontWeight.Bold, fontSize = 24.sp)
            Spacer(Modifier.height(8.dp))
            Text("从一段视频开始，选取 0.5 到 6 秒", color = muted, fontSize = 14.sp)
            Spacer(Modifier.height(28.dp))
            Button(onClick = choose, modifier = Modifier.fillMaxWidth().height(54.dp)) {
                Icon(Icons.Default.Add, null)
                Spacer(Modifier.width(8.dp))
                Text("选择视频", fontSize = 16.sp, fontWeight = FontWeight.Bold)
            }
            Spacer(Modifier.height(8.dp))
            Hint("支持多选 · 离线处理 · 素材不上传")
        }
    }
}
