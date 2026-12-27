package com.livephoto.studio

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.FastOutSlowInEasing
import androidx.compose.animation.core.LinearEasing
import androidx.compose.animation.core.tween
import androidx.compose.foundation.Canvas
import androidx.compose.foundation.background
import androidx.compose.foundation.layout.*
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.Text
import androidx.compose.runtime.Composable
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.runtime.remember
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.geometry.CornerRadius
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.geometry.Size
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.graphics.StrokeCap
import androidx.compose.ui.graphics.drawscope.DrawScope
import androidx.compose.ui.graphics.drawscope.Stroke
import androidx.compose.ui.graphics.drawscope.scale
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.input.pointer.pointerInput
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import kotlin.math.PI
import kotlin.math.cos
import kotlin.math.exp
import kotlin.math.sin

private const val DURATION_MS = 1150
private val lavender = Color(0xFFCABDFF)
private val mint = Color(0xFF9DFFDC)
private val badge = Brush.linearGradient(listOf(Color(0xFF6051DD), Color(0xFF6042CF)),
    end = Offset(108f, 108f))

private fun Float.phase(start: Int, end: Int) =
    FastOutSlowInEasing.transform(((this - start) / (end - start)).coerceIn(0f, 1f))

@Composable
internal fun SplashOverlay(onFinished: () -> Unit) {
    val clock = remember { Animatable(0f) }
    LaunchedEffect(Unit) {
        try {
            clock.animateTo(DURATION_MS.toFloat(), tween(DURATION_MS, easing = LinearEasing))
        } finally {
            // A rotation during launch disposes this composition. Do not restart the intro.
            onFinished()
        }
    }
    val colors = MaterialTheme.colorScheme
    Box(Modifier.fillMaxSize().graphicsLayer {
        alpha = 1f - clock.value.phase(950, DURATION_MS)
    }.background(colors.background).pointerInput(Unit) {
        awaitPointerEventScope {
            while (true) awaitPointerEvent().changes.forEach { it.consume() }
        }
    }, contentAlignment = Alignment.Center) {
        Column(Modifier.safeDrawingPadding().graphicsLayer {
            val exit = clock.value.phase(950, DURATION_MS)
            scaleX = 1f + .06f * exit
            scaleY = scaleX
        }, horizontalAlignment = Alignment.CenterHorizontally) {
            Canvas(Modifier.size(124.dp)) {
                val ms = clock.value
                // All geometry below uses the 108 x 108 viewport of ic_live.xml.
                scale(size.minDimension / 108f, pivot = Offset.Zero) {
                    drawPulse(ms, 0)
                    drawPulse(ms, 150)
                    val t = (ms / 420f).coerceIn(0f, 1f)
                    val spring = if (t == 1f) 1f else 1f - .56f * exp(-6f * t) * cos(10f * t)
                    scale(spring, pivot = Offset(54f, 54f)) {
                        drawRoundRect(badge, size = Size(108f, 108f), cornerRadius = CornerRadius(32f),
                            alpha = ms.phase(0, 150))
                        drawLens(ms)
                    }
                }
            }
            Spacer(Modifier.height(36.dp))
            fun reveal(start: Int) = Modifier.graphicsLayer {
                alpha = clock.value.phase(start, start + 240)
                translationY = 12.dp.toPx() * (1f - alpha)
            }
            Text("LivePhoto Studio", reveal(360), fontSize = 26.sp,
                fontWeight = FontWeight.Bold, color = colors.onBackground)
            Spacer(Modifier.height(6.dp))
            Text("实况照片工作室", reveal(430), color = colors.onSurfaceVariant,
                fontSize = 15.sp, letterSpacing = 2.sp)
            Spacer(Modifier.height(14.dp))
            Text("by Yifan Zhang", reveal(520), color = colors.onSurfaceVariant.copy(alpha = .8f),
                fontSize = 12.sp, letterSpacing = .6.sp)
        }
    }
}

private fun DrawScope.drawPulse(ms: Float, start: Int) {
    val progress = ((ms - start) / 830f).coerceIn(0f, 1f)
    if (progress == 0f || progress == 1f) return
    val radius = 38f + 84f * (1f - (1f - progress) * (1f - progress))
    val intensity = sin(PI * progress).toFloat()
    val origin = Offset(54f, 54f)
    drawCircle(Color(0xFFEFEAFF), radius, origin, alpha = .62f * intensity)
    drawCircle(lavender, radius, origin, alpha = .42f * intensity, style = Stroke(1.2f))
}

private fun DrawScope.drawLens(ms: Float) {
    val center = Offset(54f, 54f)
    drawCircle(Color.White, 11f * ms.phase(115, 315), center)
    val ring = ms.phase(205, 525)
    val radius = 16f + 4f * ring
    drawArc(Color.White, -90f, 360f * ring, false, center - Offset(radius, radius),
        Size(2 * radius, 2 * radius), style = Stroke(4f, cap = StrokeCap.Round))

    // Reverse M65,27 A29,29 0,1 0,81,44 so the same long arc sweeps clockwise.
    val arcCenter = Offset(53.66838f, 53.69446f)
    val arc = ms.phase(320, 720)
    drawArc(lavender, -19.52948f, 312.53037f * arc, false, arcCenter - Offset(29f, 29f),
        Size(58f, 58f), style = Stroke(3.5f, cap = StrokeCap.Round))

    if (ms <= 515) return
    val travel = ms.phase(515, 805)
    val angle = (188f + 128.5686f * travel) * PI / 180
    val distance = 29f + .37438f * travel
    val dot = if (travel == 1f) Offset(75f, 33.5f)
        else arcCenter + Offset(cos(angle).toFloat(), sin(angle).toFloat()) * distance
    val pulse = sin(PI * ms.phase(735, 1000)).toFloat()
    val r = 4.5f * ms.phase(515, 645) * (1f + .22f * pulse)
    if (r <= 0f) return
    val glow = Brush.radialGradient(listOf(mint.copy(.55f), mint.copy(0f)), dot, r * 2.6f)
    drawCircle(glow, r * 2.6f, dot)
    drawCircle(mint, r, dot)
}
