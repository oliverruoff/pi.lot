package dev.pilot.chat

import android.animation.ValueAnimator
import android.content.res.Resources
import android.graphics.*
import androidx.compose.animation.core.withInfiniteAnimationFrameNanos
import androidx.compose.foundation.Canvas as Drawing
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clipToBounds
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalContext
import androidx.core.graphics.withSave
import kotlin.math.*

@Composable
internal fun AirfieldWallpaper(modifier: Modifier) {
    val resources = LocalContext.current.resources
    val scene = remember(resources) { Airfield(resources) }
    val frame = remember { mutableIntStateOf(0) }
    LaunchedEffect(scene) {
        if (!ValueAnimator.areAnimatorsEnabled()) return@LaunchedEffect
        val start = withInfiniteAnimationFrameNanos { it }
        while (true) withInfiniteAnimationFrameNanos {
            frame.intValue = ((it - start) * Airfield.FPS / 1_000_000_000L % Airfield.FRAMES).toInt()
        }
    }
    Drawing(modifier.clipToBounds()) {
        scene.draw(drawContext.canvas.nativeCanvas, size.width, size.height, frame.intValue)
    }
}

/** All layers share a 96-second exposure sheet. Motion is periodic, including across frame zero. */
internal class Airfield(resources: Resources) {
    companion object {
        const val FPS = 24
        const val FRAMES = 96 * FPS
    }

    private val art = BitmapFactory.decodeResource(resources, R.drawable.airfield)
    private val brush = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
        strokeJoin = Paint.Join.ROUND
        strokeCap = Paint.Cap.ROUND
    }
    private val path = Path()
    private val ink = 0xff281c17.toInt()
    private val beam = LinearGradient(0f, 20f, 0f, 690f, 0xffffe39b.toInt(), 0x00fff2bc, Shader.TileMode.CLAMP)
    private val airship = Path().apply {
        moveTo(674f, 154f)
        lineTo(691f, 130f)
        lineTo(731f, 99f)
        lineTo(768f, 83f)
        lineTo(812f, 76f)
        lineTo(854f, 82f)
        lineTo(925f, 58f)
        lineTo(936f, 149f)
        lineTo(910f, 179f)
        lineTo(843f, 217f)
        lineTo(808f, 238f)
        lineTo(756f, 238f)
        close()
    }

    // Sample the original print grain from clear sky, so fresh ink matches the paper underneath.
    private fun paper(dx: Float, dy: Float, r: Float, g: Float, b: Float) = Paint(brush).apply {
        shader = BitmapShader(art, Shader.TileMode.CLAMP, Shader.TileMode.CLAMP).apply {
            setLocalMatrix(Matrix().apply { setTranslate(dx, dy) })
        }
        colorFilter = ColorMatrixColorFilter(floatArrayOf(
            1f, 0f, 0f, 0f, r, 0f, 1f, 0f, 0f, g, 0f, 0f, 1f, 0f, b, 0f, 0f, 0f, 1f, 0f
        ))
    }
    private val sky = paper(362f, 175f, 36f, 14f, 1f)
    private val haze = Paint().apply {
        shader = LinearGradient(0f, 1190f, 0f, 1260f, 0x00e2b199, 0x32e2b199, Shader.TileMode.CLAMP)
    }
    private val vermilion = paper(480f, 340f, 111f, -66f, -144f)
    private val linen = paper(480f, 340f, 145f, 56f, -28f)
    private val vapor = paper(-360f, -835f, 154f, 68f, -1f)
    private val cloudSky = paper(370f, 0f, 0f, 0f, 0f)
    private val foreground = Path().apply {
        moveTo(0f, 664f)
        lineTo(10f, 673f)
        cubicTo(68f, 655f, 108f, 712f, 85f, 754f)
        quadTo(120f, 757f, 112f, 790f)
        lineTo(0f, 804f)
        close()
    }

    private fun paint(color: Int, line: Float = 0f): Paint {
        brush.color = color
        brush.style = if (line > 0) Paint.Style.STROKE else Paint.Style.FILL
        brush.strokeWidth = line
        return brush
    }

    fun draw(c: Canvas, width: Float, height: Float, frame: Int) = c.withSave {
        val scale = max(width / art.width, height / art.height)
        val crop = art.width - width / scale
        scale(scale, scale)
        // Keep the mast in frame even on tall, narrow phones.
        translate(-max(crop * .775f, crop - 12f), (height / scale - art.height) * .70f)
        drawBitmap(art, 0f, 0f, null)
        val phase = (frame % FRAMES).toFloat() / FRAMES
        val t = phase * (2 * PI).toFloat()
        sunlight(t)
        withSave {
            clipPath(airship)
            translate(8f * sin(t * 3), 5f * sin(t * 9) + 2f * sin(t * 4))
            rotate(1.3f * sin(t * 7), 805f, 150f)
            drawBitmap(art, 0f, 0f, brush)
            glint(772f, 135f, t * 5 + 2f)
        }
        // Replace the small mid-distance bank on the right with a travelling cloud.
        drawRect(790f, 660f, 941f, 800f, cloudSky)
        withSave {
            clipOutPath(foreground)
            cloud((phase + .18f) % 1f, 769f, 1f, t * 10)
        }
        cloud((phase + .67f) % 1f, 639f, .52f, t * 7 + 1f)
        cloud((phase * 2 + .42f) % 1f, 435f, .70f, t * 11 + 3f)
        glint(110f, 1167f, t * 7)
        windsock(t)
    }

    private fun Canvas.sunlight(t: Float) {
        repeat(8) { i ->
            val angle = (-1.24f + i * .349f) + .022f * sin(4f * t + i)
            val a = angle + .108f + .026f * cos(5f * t - i)
            path.rewind()
            path.moveTo(348f, 719f)
            path.lineTo(348f + sin(angle) * 1100, 719f - cos(angle) * 1100)
            path.lineTo(348f + sin(a) * 1100, 719f - cos(a) * 1100)
            path.close()
            paint(Color.WHITE).shader = beam
            brush.alpha = (16 + 12 * sin(6f * t - i * 1.6f) + 4 * sin(11f * t + i)).roundToInt()
            drawPath(path, brush)
            brush.shader = null
        }
        paint(Color.WHITE)
    }

    private fun Canvas.glint(x: Float, y: Float, angle: Float) {
        val shine = (cos(angle) * 22f - 21f).coerceAtLeast(0f)
        if (shine == 0f) return
        withSave {
            translate(x, y)
            rotate(-12f)
            scale(shine, shine)
            path.rewind()
            path.moveTo(0f, -13f)
            path.quadTo(1f, -1f, 10f, 0f)
            path.quadTo(1f, 1f, 0f, 13f)
            path.quadTo(-1f, 1f, -10f, 0f)
            path.quadTo(-1f, -1f, 0f, -13f)
            drawPath(path, paint(0xfffff7c3.toInt()))
        }
    }

    private fun Canvas.cloud(progress: Float, y: Float, size: Float, angle: Float) = withSave {
        // Both endpoints are off the paper. Each lobe billows on a slightly different beat.
        translate(965f - 1260f * progress, y + 3f * cos(angle))
        scale(size, size)
        val a = 5f * sin(angle)
        val b = 6f * cos(angle)
        path.rewind()
        path.moveTo(0f, 0f)
        path.quadTo(3f, -9f, 29f, -11f)
        path.quadTo(34f, -19f, 43f, -16f)
        path.cubicTo(44f, -32f + a, 69f, -42f + a, 88f, -32f + a)
        path.quadTo(93f, -45f, 102f, -42f)
        if (size == 1f) {
            path.cubicTo(105f, -96f + b, 182f, -102f + b, 192f, -47f)
            path.quadTo(207f, -54f, 215f, -35f)
        } else if (size < .6f) {
            path.cubicTo(124f, -73f + b, 157f, -61f, 168f, -43f)
            path.quadTo(181f, -30f + b, 196f, -32f)
            path.lineTo(215f, -35f)
        } else {
            path.cubicTo(107f, -93f - a, 163f, -97f, 173f, -65f)
            path.cubicTo(186f, -78f + b, 220f, -63f + b, 215f, -35f)
        }
        path.cubicTo(237f, -47f - a, 256f, -24f - a, 250f, -15f)
        path.quadTo(269f, -18f, 276f, -4f)
        path.quadTo(263f, 1f, 239f, -2f)
        path.quadTo(221f, 6f + a, 201f, 0f)
        path.quadTo(166f, 17f - b, 130f, 2f)
        path.quadTo(96f, 15f + a, 71f, 0f)
        path.quadTo(53f, 5f, 44f, 0f)
        path.quadTo(12f, 5f, 0f, 0f)
        vapor.alpha = (194 + size * 60).roundToInt()
        drawPath(path, vapor)
        drawPath(path, paint(0xbc28313a.toInt(), 3.2f))
        path.rewind()
        path.moveTo(76f, -2f)
        path.quadTo(92f, -9f, 103f, -6f)
        path.quadTo(119f, -21f + a, 143f, -14f)
        path.quadTo(174f, -43f + b, 198f, -19f)
        path.quadTo(225f, -26f, 245f, -7f)
        path.quadTo(221f, 1f, 201f, -5f)
        path.quadTo(166f, 12f - b, 130f, -3f)
        path.quadTo(96f, 10f + a, 76f, -2f)
        drawPath(path, paint(0x455b666b))
        if (size == 1f) {
            path.rewind()
            path.moveTo(110f, -46f)
            path.quadTo(117f, -75f + b, 147f, -78f + b)
            drawPath(path, paint(0x82fff6da.toInt(), 3.2f))
        }
    }

    // Sections run from the fixed hoop to the free end. A gust lifts the whole sleeve;
    // a faster wave travels down it and changes the curvature of each stripe and fold.
    private val x = FloatArray(31)
    private val y = FloatArray(31)
    private val radius = FloatArray(31)

    private fun edge(i: Int, side: Float) = y[i] + radius[i] * side

    private fun Canvas.windsock(t: Float) {
        path.rewind()
        path.moveTo(901f, 1151f)
        path.cubicTo(853f, 1143f, 841f, 1189f, 790f, 1200f)
        path.cubicTo(759f, 1210f, 767f, 1267f, 813f, 1258f)
        path.cubicTo(845f, 1249f, 848f, 1231f, 901f, 1229f)
        path.close()
        drawPath(path, sky)
        drawPath(path, haze)
        // Continue the bank that was hidden by the painted sleeve.
        path.rewind()
        path.moveTo(758f, 1207f)
        path.quadTo(776f, 1190f, 791f, 1204f)
        path.quadTo(805f, 1199f, 814f, 1214f)
        path.quadTo(843f, 1212f, 849f, 1224f)
        path.quadTo(815f, 1229f, 791f, 1225f)
        path.quadTo(773f, 1236f, 758f, 1226f)
        drawPath(path, paint(0xffefd7b9.toInt()))

        val gust = .53f * sin(t * 15) + .32f * sin(t * 23 + 1f) + .15f * sin(t * 6)
        for (i in x.indices) {
            val u = i / 30f
            val wave = sin(t * 58 - u * 6f) * 8f + sin(t * 87 - u * 8f) * 3f
            x[i] = 889f - u * (105f + 6f * gust)
            y[i] = 1190f + u * (34f - 19f * gust + wave) + 5f * u * u
            radius[i] = 34f - 13f * u + 1.8f * u * sin(t * 58 - u * 6f + 1.1f)
        }
        fun panel(start: Int, end: Int, top: Float, bottom: Float) {
            path.rewind()
            path.moveTo(x[start], edge(start, top))
            for (i in start + 1..end) path.lineTo(x[i], edge(i, top))
            path.cubicTo(x[end] - 14f, edge(end, top), x[end] - 10f, edge(end, bottom),
                x[end], edge(end, bottom))
            for (i in end - 1 downTo start) path.lineTo(x[i], edge(i, bottom))
            path.cubicTo(x[start] - 10f, edge(start, bottom), x[start] - 14f, edge(start, top),
                x[start], edge(start, top))
            path.close()
        }
        panel(0, 30, -1f, 1f)
        drawPath(path, vermilion)
        withSave {
            clipPath(path)
            for (i in 0..15 step 15) {
                panel(i, i + 8, -1f, 1f)
                drawPath(path, linen)
                drawPath(path, paint(0xa04d2c20.toInt(), 2.2f))
            }
            panel(0, 30, .34f, 1f)
            drawPath(path, paint(0x55391d1a))
            panel(0, 30, -.83f, -.61f)
            drawPath(path, paint(0x3dffe4a0))
        }
        panel(0, 30, -1f, 1f)
        drawPath(path, paint(ink, 5.6f))
        drawOval(875f, 1157f, 904f, 1224f, paint(0xffbb4a22.toInt()))
        drawOval(875f, 1157f, 904f, 1224f, paint(ink, 4.5f))
        drawOval(884f, 1166f, 900f, 1213f, paint(0xff68351e.toInt()))
        drawOval(884f, 1166f, 900f, 1213f, paint(ink, 3.2f))
        drawArc(879f, 1161f, 899f, 1219f, 199f, 52f, false, paint(0x99ffc27e.toInt(), 2.4f))
    }
}
