package dev.pilot.chat

import androidx.compose.animation.core.Animatable
import androidx.compose.animation.core.spring
import androidx.compose.foundation.gestures.awaitEachGesture
import androidx.compose.foundation.gestures.awaitFirstDown
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.lazy.LazyListState
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material.icons.Icons
import androidx.compose.material.icons.filled.Add
import androidx.compose.material.icons.filled.Check
import androidx.compose.material3.*
import androidx.compose.runtime.*
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.drawWithContent
import androidx.compose.ui.geometry.Offset
import androidx.compose.ui.graphics.drawscope.translate
import androidx.compose.ui.graphics.graphicsLayer
import androidx.compose.ui.hapticfeedback.HapticFeedbackType
import androidx.compose.ui.input.nestedscroll.*
import androidx.compose.ui.input.pointer.*
import androidx.compose.ui.platform.LocalDensity
import androidx.compose.ui.platform.LocalHapticFeedback
import androidx.compose.ui.platform.testTag
import androidx.compose.ui.unit.dp
import kotlinx.coroutines.flow.collectLatest

@Composable
internal fun rememberSessionPull(list: LazyListState, allowed: Boolean): SessionPull {
    val enabled = allowed && Chat.online && Chat.visible && !Chat.pending && Chat.notice.isBlank() &&
        !Vault.open && Panels.full.isEmpty() && !Live.expanded
    val threshold = with(LocalDensity.current) { 112.dp.toPx() }
    val haptic = LocalHapticFeedback.current
    return remember(list, enabled, threshold, Chat.active) {
        SessionPull(list, enabled, threshold) {
            Chat.send("/new")
            haptic.performHapticFeedback(HapticFeedbackType.LongPress)
        }
    }
}

internal class SessionPull(private val list: LazyListState, enabled: Boolean, private val threshold: Float,
                           private val trigger: () -> Unit) : NestedScrollConnection {
    private var tracking = false
    private var distance by mutableFloatStateOf(0f)
    val progress get() = distance / threshold
    val lift get() = 86f * progress * (2f - progress)

    // Observe the touch lifetime without stealing clicks or handling the list's touch slop ourselves.
    val modifier = if (!enabled) Modifier else Modifier.nestedScroll(this).pointerInput(this) {
        awaitEachGesture {
            val down = awaitFirstDown(requireUnconsumed = false, pass = PointerEventPass.Initial)
            tracking = down.type == PointerType.Touch && !list.canScrollBackward && !list.isScrollInProgress
            try {
                while (tracking) {
                    val touch = awaitPointerEvent(PointerEventPass.Initial).changes.singleOrNull()
                    if (touch == null || !touch.pressed || touch.id != down.id) break
                }
            } finally {
                tracking = false
                distance = 0f
            }
        }
    }

    // Nested scroll uses finger coordinates even though the timeline itself has reverseLayout.
    override fun onPostScroll(consumed: Offset, available: Offset, source: NestedScrollSource): Offset {
        if (!tracking || source != NestedScrollSource.UserInput || available.y >= 0f || list.canScrollBackward)
            return Offset.Zero
        if (distance < threshold) {
            distance = (distance - available.y).coerceAtMost(threshold)
            if (distance == threshold) trigger()
        }
        return Offset(0f, available.y)
    }

    override fun onPreScroll(available: Offset, source: NestedScrollSource): Offset {
        if (!tracking || source != NestedScrollSource.UserInput || available.y <= 0f) return Offset.Zero
        if (distance == threshold) return Offset(0f, available.y)
        val back = minOf(distance, available.y)
        distance -= back
        return Offset(0f, back)
    }
}

// Translate only the drawing inside the edge masks, keeping touch coordinates fixed.
@Composable
internal fun Modifier.liftForSessionPull(pull: SessionPull): Modifier {
    val lift = remember { Animatable(0f) }
    LaunchedEffect(pull) {
        snapshotFlow { pull.lift }.collectLatest { target ->
            if (target > 0f) lift.snapTo(target)
            else lift.animateTo(0f, spring(dampingRatio = .85f, stiffness = 520f))
        }
    }
    return drawWithContent {
        translate(top = -lift.value.dp.toPx()) { this@drawWithContent.drawContent() }
    }
}

@Composable
internal fun SessionPullIndicator(pull: SessionPull, modifier: Modifier) {
    val fraction = pull.progress
    if (fraction <= 0f) return
    val colors = MaterialTheme.colorScheme
    val complete = fraction == 1f
    // Fit the circle into the gap as it opens. The centre sits 12 + 56 / 2 dp above the footer.
    Surface(modifier.size(56.dp).graphicsLayer {
        scaleX = (pull.lift / 76f).coerceAtMost(1f)
        scaleY = scaleX
        translationY = 40.dp.toPx() * (1f - scaleY)
    }.testTag("sessionPull"), shape = CircleShape, shadowElevation = 5.dp,
        color = if (complete) colors.primary else colors.surface) {
        Box(contentAlignment = Alignment.Center) {
            val ink = if (complete) colors.onPrimary else colors.primary
            CircularProgressIndicator({ fraction }, Modifier.size(46.dp), color = ink, strokeWidth = 4.dp,
                trackColor = ink.copy(alpha = .14f), gapSize = 0.dp)
            Icon(if (complete) Icons.Default.Check else Icons.Default.Add, "Neue Session", tint = ink)
        }
    }
}
