package dev.pilot.chat

import android.content.res.Resources
import android.graphics.*
import androidx.compose.animation.core.withInfiniteAnimationFrameNanos
import androidx.compose.foundation.Canvas
import androidx.compose.runtime.*
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.clip
import androidx.compose.ui.graphics.nativeCanvas
import androidx.compose.ui.platform.LocalContext
import androidx.compose.foundation.shape.CircleShape
import androidx.core.graphics.withScale
import kotlin.math.*

@Composable
fun PilotAnimation(pose: Int, modifier: Modifier) {
    val resources = LocalContext.current.resources
    val pilot = remember(resources) { Pilot(resources) }
    val frame = remember { mutableLongStateOf(0) }
    LaunchedEffect(Unit) {
        while (true) withInfiniteAnimationFrameNanos { frame.longValue = it }
    }
    // Reading the frame clock in the drawing pass leaves composition and layout alone.
    Canvas(modifier.clip(CircleShape)) {
        drawContext.canvas.nativeCanvas.withScale(size.width / 1300, size.height / 1300) {
            pilot.draw(this, pose, frame.longValue)
        }
    }
}

/** Separate cutouts of the original icon, drawn in its 1300 x 1300 coordinate system. */
internal class Pilot(resources: Resources) {
    private val plane = BitmapFactory.decodeResource(resources, R.drawable.pilot_plane)
    private val thumb = BitmapFactory.decodeResource(resources, R.drawable.pilot_glove)
    private val hub = BitmapFactory.decodeResource(resources, R.drawable.pilot_hub)
    private val ink = 0xff100c09.toInt()
    private val ivory = 0xfffff8e6.toInt()
    private val gold = 0xffffc74d.toInt()
    private val paint = Paint(Paint.ANTI_ALIAS_FLAG or Paint.FILTER_BITMAP_FLAG).apply {
        strokeCap = Paint.Cap.ROUND
        strokeJoin = Paint.Join.ROUND
        typeface = Typeface.create("sans-serif-black", Typeface.BOLD_ITALIC)
    }
    private val sky = LinearGradient(0f, 0f, 0f, 1300f, 0xff2897e5.toInt(), 0xff83cff5.toInt(), Shader.TileMode.CLAMP)
    private val rect = RectF()
    private val path = Path()
    private val blade = Path().apply {
        moveTo(-31f, 2f)
        cubicTo(-51f, -72f, -87f, -227f, 0f, -239f)
        cubicTo(90f, -239f, 59f, -81f, 27f, 2f)
        close()
    }
    private var last = 0L
    private var t = 0f
    private var spin = 0f
    private var thinking = 0f
    private var talking = 0f
    private var asleep = 0f
    private var speed = 0f

    private fun color(c: Int, width: Float = 0f, alpha: Float = 1f): Paint {
        paint.color = c
        paint.alpha = (alpha.coerceIn(0f, 1f) * Color.alpha(c)).roundToInt()
        paint.style = if (width > 0) Paint.Style.STROKE else Paint.Style.FILL
        paint.strokeWidth = width
        return paint
    }

    private fun Canvas.image(b: Bitmap, x: Float, y: Float, w: Float, h: Float, alpha: Float = 1f) {
        rect.set(x, y, x + w, y + h)
        drawBitmap(b, null, rect, color(ink, alpha = alpha))
    }

    fun draw(c: Canvas, pose: Int, nanos: Long) = with(c) {
        val dt = if (last == 0L) 0f else ((nanos - last) * 1e-9f).coerceIn(0f, .08f)
        val blend = if (last == 0L) 1f else 1 - exp(-10f * dt)
        last = nanos
        t += dt
        fun ease(value: Float, target: Int) = value + ((if (pose == target) 1f else 0f) - value) * blend
        thinking = ease(thinking, 1)
        talking = ease(talking, 2)
        asleep = ease(asleep, 3)
        val rpm = 92f + 32f * thinking + 50f * talking - 75f * asleep
        speed += (rpm - speed) * blend
        spin = (spin + speed * 6f * dt) % 360f
        color(ink).shader = sky
        drawCircle(650f, 650f, 650f, paint)
        paint.shader = null
        if (asleep > .01f) drawCircle(650f, 650f, 650f, color(0xff10244a.toInt(), alpha = asleep * .72f))
        repeat(5) { n ->
            val x = ((160f + n * 429f + t * (140f + n * 28f)) % 1750f) - 320f
            val y = 206f + n * 224f
            drawLine(x, y, x + 215f, y - 18f, color(ivory, 22f, .36f))
            drawLine(x + 97f, y + 38f, x + 268f, y + 24f, color(ivory, 12f, .28f))
        }
        save()
        val lift = sin(t * 3.2f) * (21f - asleep * 10f) + sin(t * 9.7f) * (3f + 6f * talking)
        translate(8f * sin(t * 1.8f), lift + 32f * asleep)
        rotate(2.4f * sin(t * 2.45f) - thinking * 4f - asleep * 6f, 650f, 665f)
        image(plane, 0f, 0f, 1300f, 1300f)
        face()
        gesture()
        propeller()
        restore()
        drawCircle(650f, 650f, 629f, color(ink, 42f))
        drawCircle(650f, 650f, 603f, color(ivory, 9f, .55f))
    }

    private fun Canvas.propeller() {
        save()
        translate(249f, 836f)
        rotate(-7f)
        scale(.65f, 1f)
        rotate(spin)
        repeat(2) {
            // A small trailing arc makes the direction apparent even on a tiny screen.
            drawArc(-230f, -230f, 230f, 230f, -161f, 45f, false, color(ivory, 12f, speed / 168f))
            drawArc(-204f, -204f, 204f, 204f, -149f, 31f, false, color(ivory, 7f, speed / 184f))
            drawPath(blade, color(0xff443e38.toInt()))
            drawPath(blade, color(ink, 20f))
            drawLine(-44f, -179f, 44f, -179f, color(gold, 18f))
            drawLine(-27f, -134f, -22f, -80f, color(ivory, 8f, .4f))
            rotate(180f)
        }
        restore()
        image(hub, 170f, 756f, 160f, 160f)
    }

    private fun Canvas.face() {
        val blink = (1 - abs((t + .45f) % 3.8f - 3.5f) * 9f).coerceAtLeast(0f)
        val open = (1 - max(blink, asleep)).coerceAtLeast(0f)
        val gaze = 11f * tanh(3f * sin(t * 2.1f)) + thinking * 10f
        save()
        translate(-4f + 4f * sin(2.1f * t), asleep * 12f - thinking * 10f)
        rotate(5f * asleep - 4f * thinking, 650f, 505f)
        repeat(2) { eye ->
            val x = if (eye == 0) 586f else 705f
            val sign = if (eye == 0) 1f else -1f
            val brow = 423f + (1f - open) * 18f + sign * thinking * (21f + 7f * sin(6f * t)) -
                talking * (8f + 6f * sin(13f * t))
            path.rewind()
            path.moveTo(x - 39f, brow - sign * 11f)
            path.quadTo(x, brow - 12f, x + 39f, brow + sign * 11f)
            drawPath(path, color(ink, 22f))
            if (open < .18f) {
                path.rewind()
                path.moveTo(x - 36f, 497f)
                path.quadTo(x, 537f, x + 36f, 497f)
                drawPath(path, color(ink, 15f))
            } else {
                save()
                translate(x, 501f)
                rotate(9f)
                scale(1f, open)
                drawOval(-41f, -53f, 41f, 53f, color(ivory))
                drawOval(-41f, -53f, 41f, 53f, color(ink, 9f))
                translate(gaze * .8f, -12f * thinking)
                drawOval(-25f, -39f, 25f, 39f, color(ink))
                drawCircle(-10f, -18f, 9f, color(Color.WHITE))
                restore()
            }
        }
        val smile = 1 - max(thinking, asleep)
        val height = 28f + talking * (26f + 17f * sin(19f * t) + 10f * sin(33f * t))
        if (smile > .02f) {
            save()
            translate(643f, 592f)
            scale(smile, smile)
            path.rewind()
            path.moveTo(-66f, -9f)
            path.quadTo(0f, 6f, 63f, -20f)
            path.cubicTo(98f, height, -42f, height + 24f, -66f, -9f)
            drawPath(path, color(if (talking > .45f) ink else ivory))
            drawPath(path, color(ink, 13f))
            if (talking > .45f) {
                drawOval(-21f, height * .37f, 32f, height * .74f, color(0xfffa7851.toInt()))
                drawLine(-33f, 1f, 42f, -6f, color(ivory, 12f))
            } else drawLine(-34f, 10f, 48f, 4f, color(ink, 6f))
            restore()
        }
        if (thinking > .02f) {
            path.rewind()
            path.moveTo(604f, 596f)
            path.quadTo(633f, 574f + 7f * sin(t * 6f), 674f, 587f)
            drawPath(path, color(ink, 15f, thinking))
        }
        if (asleep > .02f) drawOval(620f, 564f, 666f, 597f + 16f * sin(3.2f * t), color(ink, alpha = asleep))
        restore()
    }

    private fun Canvas.gesture() {
        val idle = (1f - thinking - talking - asleep).coerceAtLeast(0f)
        val wave = sin(9.2f * t)
        val x = idle * (998f + 13f * sin(3f * t)) + talking * (1030f + wave * 43f) +
            thinking * (675f + 22f * sin(5.1f * t)) + asleep * 731f
        val y = idle * (552f + 17f * sin(4f * t)) + talking * (516f + 22f * cos(9.2f * t)) +
            thinking * (655f + 12f * cos(10.2f * t)) + asleep * (777f + 9f * sin(3.2f * t))
        path.rewind()
        path.moveTo(781f, 625f)
        path.quadTo(870f + 62f * thinking, 643f + 134f * thinking + 150f * asleep, x, y)
        drawPath(path, color(ink, 51f))
        drawPath(path, color(0xff292722.toInt(), 24f))
        save()
        translate(x, y)
        if (idle > .02f) {
            rotate(7f * sin(4f * t))
            image(thumb, -72f, -223f, 256f, 304f, idle)
        }
        if (talking > .02f) {
            save()
            rotate(19f * wave + 10f)
            drawOval(-66f, -16f, 66f, 39f, color(ivory, alpha = talking))
            drawOval(-66f, -16f, 66f, 39f, color(ink, 15f, talking))
            // Round rubber-hose fingers. The pointing pose unfolds into an open wave.
            val spread = (.5f + .66f * sin(3.3f * t)).coerceIn(0f, 1f)
            repeat(2) { border ->
                val p = color(if (border == 0) ink else ivory, if (border == 0) 71f else 43f, talking)
                drawLine(-20f, -52f, -101f, -118f, p)
                drawLine(-40f, -96f, -64f, -201f, p)
                drawLine(0f, -97f, 3f, -108f - 111f * spread, p)
                drawLine(44f, -79f, 60f + 24f * spread, -98f - 82f * spread, p)
            }
            drawOval(-73f, -139f, 78f, 4f, color(ivory, alpha = talking))
            drawArc(-81f, -137f, 83f, 6f, -16f, 177f, false, color(ink, 15f, talking))
            drawArc(-89f, -93f, 15f, 8f, -76f, 76f, false, color(ink, 9f, talking))
            restore()
        }
        val folded = thinking + asleep
        if (folded > .02f) {
            rotate(-10f + 6f * sin(5.1f * t))
            drawOval(-70f, -54f, 84f, 58f, color(ivory, alpha = folded))
            drawOval(-70f, -54f, 84f, 58f, color(ink, 15f, folded))
            if (thinking > .02f) {
                path.rewind()
                path.moveTo(27f, -18f)
                path.quadTo(12f, -77f, -77f, -63f)
                drawPath(path, color(ink, 58f, thinking))
                drawPath(path, color(ivory, 35f, thinking))
            }
            repeat(3) { n ->
                drawLine(-43f + n * 34f, 7f, -35f + n * 34f, 39f, color(ink, 10f, folded))
            }
        }
        restore()
        if (thinking > .02f) {
            paint.textSize = 234f + 17f * sin(5.1f * t)
            glyph("?", 937f, 535f + 14f * cos(5.1f * t), gold, thinking)
        }
        if (asleep > .02f) repeat(3) { n ->
            val progress = (t / 2.5f + n / 3f) % 1f
            paint.textSize = 89f + 85f * progress
            glyph("Z", 880f + 116f * progress + 30f * sin(progress * 7f), 626f - 348f * progress,
                ivory, asleep * sin(progress * PI.toFloat()))
        }
    }

    private fun Canvas.glyph(text: String, x: Float, y: Float, fill: Int, alpha: Float) {
        drawText(text, x, y, color(ink, 21f, alpha))
        drawText(text, x, y, color(fill, alpha = alpha))
    }
}
