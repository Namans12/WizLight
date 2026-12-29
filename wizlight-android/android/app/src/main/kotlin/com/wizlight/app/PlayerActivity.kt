package com.wizlight.app

import android.app.Activity
import android.graphics.Bitmap
import android.net.Uri
import android.os.Bundle
import android.os.Handler
import android.os.HandlerThread
import android.os.Looper
import android.os.SystemClock
import java.util.concurrent.atomic.AtomicBoolean
import android.graphics.Color
import android.view.Gravity
import android.view.KeyEvent
import android.view.PixelCopy
import android.view.SurfaceView
import android.view.TextureView
import android.view.View
import android.view.ViewGroup
import android.view.WindowManager
import android.widget.FrameLayout
import android.widget.TextView
import androidx.media3.common.MediaItem
import androidx.media3.common.PlaybackException
import androidx.media3.common.Player
import androidx.media3.common.VideoSize
import androidx.media3.exoplayer.ExoPlayer

/**
 * USB media player front-end. Plays a local (non-DRM) media URI with ExoPlayer,
 * copies decoded SurfaceView frames on the sampling thread and feeds them
 * to the shared [ColorSyncEngine] — no MediaProjection, no secure-surface risk,
 * pristine frames. Shares color mapping; screen-capture-only crop/HDR/zones settings are not applied.
 */
class PlayerActivity : Activity() {

    companion object {
        const val EXTRA_MEDIA_URI = "mediaUri"
        private const val GRID = 64

        @Volatile
        private var active: PlayerActivity? = null

        /** Called from MainActivity (Flutter "stopMedia") to close the player. */
        fun stopExternally() {
            active?.let { it.runOnUiThread { it.finish() } }
        }
    }

    private val engine = ColorSyncEngine()
    private var player: ExoPlayer? = null
    private lateinit var videoView: View
    @Volatile private var foreground = false
    @Volatile private var generation = 0
    @Volatile private var compatibilityMode = false
    private var copyFailures = 0
    private lateinit var videoContainer: FrameLayout
    private lateinit var hudView: TextView
    private var videoSize: VideoSize = VideoSize.UNKNOWN
    private var resumePlayback = false
    private var lastSeekAt = 0L
    private var framesProcessed = 0L
    private var frameTimeMs = 0.0
    private val hideHud = Runnable { hudView.visibility = View.GONE }

    private val playerListener = object : Player.Listener {
        override fun onPlayerError(error: PlaybackException) {
            val message = "Playback error: ${error.errorCodeName}"
            sessionFailure = message
            lastError = message
            isSyncing = false
            mainHandler.removeCallbacks(frameTick)
            SyncBridge.post(
                "onSyncUpdate",
                hashMapOf<String, Any?>("lastError" to message, "captureBackend" to "usb_media_player"),
            )
            finish() // onDestroy publishes the "error" session state via the registry
        }

        override fun onPlaybackStateChanged(state: Int) {
            if (state == Player.STATE_ENDED) {
                isSyncing = false
                mainHandler.removeCallbacks(frameTick)
                finish() // onDestroy finishes the session as "stopped"
            }
        }

        override fun onIsPlayingChanged(isPlaying: Boolean) {
            if (isSyncing && foreground && isPlaying) {
                mainHandler.removeCallbacks(frameTick)
                mainHandler.post(frameTick)
            }
        }

        override fun onVideoSizeChanged(size: VideoSize) {
            videoSize = size
            fitVideo()
        }
    }

    /** Letterbox the video view to the video's aspect ratio so sampling only sees video pixels. */
    private fun fitVideo() {
        val cw = videoContainer.width
        val ch = videoContainer.height
        if (cw <= 0 || ch <= 0 || videoSize.width <= 0 || videoSize.height <= 0) return
        var vw = videoSize.width * videoSize.pixelWidthHeightRatio
        var vh = videoSize.height.toFloat()
        if (videoSize.unappliedRotationDegrees % 180 != 0) { val t = vw; vw = vh; vh = t }
        val scale = minOf(cw / vw, ch / vh)
        val lp = videoView.layoutParams as FrameLayout.LayoutParams
        val w = (vw * scale).toInt().coerceAtLeast(1)
        val h = (vh * scale).toInt().coerceAtLeast(1)
        if (lp.width != w || lp.height != h) {
            lp.width = w
            lp.height = h
            videoView.layoutParams = lp
        }
    }

    private fun showHud(text: String) {
        hudView.text = text
        hudView.visibility = View.VISIBLE
        mainHandler.removeCallbacks(hideHud)
        mainHandler.postDelayed(hideHud, 2000L)
    }

    override fun onKeyDown(keyCode: Int, event: KeyEvent): Boolean {
        val exo = player ?: return super.onKeyDown(keyCode, event)
        when (keyCode) {
            KeyEvent.KEYCODE_DPAD_CENTER, KeyEvent.KEYCODE_ENTER, KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE -> {
                if (event.repeatCount > 0) return true // ignore key repeats
                // playWhenReady (not isPlaying) so pausing during buffering pauses.
                if (exo.playWhenReady) { exo.pause(); showHud("Paused") } else { exo.play(); showHud("Playing") }
                return true
            }
            KeyEvent.KEYCODE_MEDIA_PLAY, KeyEvent.KEYCODE_MEDIA_PAUSE -> {
                if (event.repeatCount == 0) {
                    val play = keyCode == KeyEvent.KEYCODE_MEDIA_PLAY
                    exo.playWhenReady = play
                    showHud(if (play) "Playing" else "Paused")
                }
                return true
            }
            KeyEvent.KEYCODE_DPAD_RIGHT, KeyEvent.KEYCODE_MEDIA_FAST_FORWARD,
            KeyEvent.KEYCODE_DPAD_LEFT, KeyEvent.KEYCODE_MEDIA_REWIND -> {
                // A held D-pad can otherwise queue seeks faster than a USB drive can decode.
                if (event.repeatCount > 0 && event.eventTime - lastSeekAt < 250L) return true
                lastSeekAt = event.eventTime
                val forward = keyCode == KeyEvent.KEYCODE_DPAD_RIGHT || keyCode == KeyEvent.KEYCODE_MEDIA_FAST_FORWARD
                val limit = exo.duration.takeIf { it > 0 } ?: Long.MAX_VALUE
                val target = (exo.currentPosition + if (forward) 10_000L else -10_000L).coerceIn(0L, limit)
                generation++
                exo.seekTo(target)
                showHud(if (forward) "+10 s" else "-10 s")
                return true
            }
        }
        return super.onKeyDown(keyCode, event) // Back finishes the activity, which stops sync
    }

    private val sampleBitmap: Bitmap = Bitmap.createBitmap(GRID, GRID, Bitmap.Config.ARGB_8888)
    private val samplePixels = IntArray(GRID * GRID)
    private val sampleGrid = mapOf("all" to samplePixels)

    private val mainHandler = Handler(Looper.getMainLooper())
    private var sampleThread: HandlerThread? = null
    private var sampleHandler: Handler? = null

    @Volatile private var isSyncing = false
    private val framePending = AtomicBoolean(false)
    @Volatile private var cadenceFps = 24
    private var sessionId = ""
    private var sessionFailure: String? = null
    private var lastStatusAt = 0L
    private var lastError: String? = null

    private val frameTick = object : Runnable {
        override fun run() {
            if (!isSyncing || !foreground) return
            // Sample paused seeks occasionally, without reading back a static
            // texture at full rate. Don't submit an empty buffering surface.
            val exo = player ?: return
            if (exo.playbackState == Player.STATE_READY) captureAndSubmit()
            mainHandler.postDelayed(this, if (exo.isPlaying) 1000L / cadenceFps.coerceIn(1, 30) else 250L)
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        window.addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON)

        videoView = SurfaceView(this)
        videoContainer = FrameLayout(this).apply { setBackgroundColor(Color.BLACK) }
        videoContainer.addView(
            videoView,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT, Gravity.CENTER,
            ),
        )
        hudView = TextView(this).apply {
            setTextColor(Color.WHITE)
            setBackgroundColor(0x99000000.toInt())
            textSize = 18f
            setPadding(32, 16, 32, 16)
            visibility = View.GONE
        }
        videoContainer.addView(
            hudView,
            FrameLayout.LayoutParams(
                ViewGroup.LayoutParams.WRAP_CONTENT, ViewGroup.LayoutParams.WRAP_CONTENT,
                Gravity.BOTTOM or Gravity.CENTER_HORIZONTAL,
            ).apply { bottomMargin = 48 },
        )
        videoContainer.addOnLayoutChangeListener { _, l, t, r, b, ol, ot, or2, ob ->
            if (r - l != or2 - ol || b - t != ob - ot) fitVideo()
        }
        setContentView(videoContainer)

        sessionId = intent.getStringExtra("sessionId") ?: ""
        if (!SyncSessionRegistry.attach(sessionId, ::updateTargets) { runOnUiThread { finish() } }) {
            finish()
            return
        }
        SyncSessionRegistry.attachSettings(sessionId, ::updateSettings)
        try {
        configureEngineFromIntent()

        sampleThread = HandlerThread("WizPlayerSync").also { it.start() }
        sampleHandler = Handler(sampleThread!!.looper)

        val uriString = intent.getStringExtra(EXTRA_MEDIA_URI)
        if (uriString.isNullOrBlank()) {
            finish()
            return
        }

        engine.start()

        val exo = ExoPlayer.Builder(this).build()
        player = exo
        exo.addListener(playerListener)
        exo.setVideoSurfaceView(videoView as SurfaceView)
        exo.setMediaItem(MediaItem.fromUri(Uri.parse(uriString)))
        exo.prepare()
        exo.playWhenReady = true

        active = this
        isSyncing = true
        SyncSessionRegistry.running(sessionId)
        } catch (error: Exception) {
            sessionFailure = error.message ?: "Player startup failed"
            finish()
        }
    }

    private fun configureEngineFromIntent() {
        engine.minFps = intent.getIntExtra(ScreenCaptureService.EXTRA_MIN_FPS, 10).coerceIn(4, 30)
        engine.maxFps = intent.getIntExtra(ScreenCaptureService.EXTRA_MAX_FPS, 24).coerceIn(engine.minFps, 30)
        engine.currentFps = engine.maxFps
        engine.smoothing = intent.getDoubleExtra(ScreenCaptureService.EXTRA_SMOOTHING, 0.2).coerceIn(0.05, 0.85)
        engine.colorBoost = intent.getDoubleExtra(ScreenCaptureService.EXTRA_COLOR_BOOST, 1.18).coerceIn(1.0, 1.8)
        engine.edgeWeight = intent.getDoubleExtra(ScreenCaptureService.EXTRA_EDGE_WEIGHT, 1.5).coerceIn(1.0, 2.5)
        engine.colorAlgorithm = engine.normalizeAlgorithm(intent.getStringExtra(ScreenCaptureService.EXTRA_COLOR_ALGORITHM))
        engine.minBrightness = intent.getIntExtra(ScreenCaptureService.EXTRA_MIN_BRIGHTNESS, 20).coerceIn(0, 80)
        engine.minColorDelta = intent.getIntExtra(ScreenCaptureService.EXTRA_MIN_COLOR_DELTA, 8).coerceIn(2, 48)
        engine.adaptiveFps = intent.getBooleanExtra(ScreenCaptureService.EXTRA_ADAPTIVE_FPS, true)
        engine.predictiveSmoothing = intent.getBooleanExtra(ScreenCaptureService.EXTRA_PREDICTIVE_SMOOTHING, true)
        engine.syncProfile = engine.normalizeSyncProfile(
            intent.getStringExtra(ScreenCaptureService.EXTRA_SYNC_PROFILE),
        )
        engine.blackSceneMode = engine.normalizeBlackSceneMode(intent.getStringExtra(ScreenCaptureService.EXTRA_BLACK_SCENE_MODE))
        engine.brightnessFollow = intent.getBooleanExtra(ScreenCaptureService.EXTRA_BRIGHTNESS_FOLLOW, true)
        engine.fixedBrightness = intent.getIntExtra(ScreenCaptureService.EXTRA_FIXED_BRIGHTNESS, 100).coerceIn(10, 100)
        engine.bulbTargets = parseSyncTargets(intent.getStringExtra(ScreenCaptureService.EXTRA_BULBS_JSON) ?: "[]")
        engine.effectiveMode = "single"
        engine.supportsZones = false
        engine.configureAutoFromDisplay(
            this,
            intent.getStringExtra(ScreenCaptureService.EXTRA_SOURCE_COLOR_SPACE) ?: "auto",
            intent.getBooleanExtra(ScreenCaptureService.EXTRA_HDR_TONE_MAPPING, false),
        )
    }

    private fun captureAndSubmit() {
        val worker = sampleHandler ?: return
        if (!framePending.compareAndSet(false, true)) return
        val startedAt = SystemClock.elapsedRealtimeNanos()
        val version = generation
        val view = videoView
        if (view is TextureView) {
            // Legacy decoder fallback only. Never pass a View to the worker.
            val ready = try {
                view.isAvailable && view.getBitmap(sampleBitmap) === sampleBitmap
            } catch (_: RuntimeException) { false }
            if (!ready || !worker.post { processSample(startedAt, version) }) framePending.set(false)
            return
        }
        val surface = (view as SurfaceView).holder.surface
        if (!surface.isValid || !worker.post {
            if (!current(version) || !surface.isValid) {
                framePending.set(false)
                return@post
            }
            try {
                // Some versions do real work inside request(), before the callback.
                PixelCopy.request(surface, sampleBitmap, { result ->
                    if (result == PixelCopy.SUCCESS) {
                        copyFailures = 0
                        processSample(startedAt, version)
                    } else copyFailed(version, result)
                }, worker)
            } catch (_: RuntimeException) {
                copyFailed(version, PixelCopy.ERROR_UNKNOWN)
            }
        }) framePending.set(false)
    }

    private fun current(version: Int) = isSyncing && foreground && version == generation

    private fun copyFailed(version: Int, result: Int) {
        try {
            if (!current(version)) return
            lastError = "Video sample unavailable ($result)"
            maybePostStatus()
            // A decoder may have no first buffer yet. Do not switch on a single miss.
            if (++copyFailures >= 6) mainHandler.post {
                if (!current(version) || compatibilityMode) return@post
                val exo = player ?: return@post
                generation++
                compatibilityMode = true
                val fallback = TextureView(this)
                val params = videoView.layoutParams
                videoContainer.removeView(videoView)
                videoView = fallback
                videoContainer.addView(fallback, 0, params)
                exo.setVideoTextureView(fallback)
                fitVideo()
                showHud("Using compatibility sampling")
            }
        } finally {
            framePending.set(false)
        }
    }

    private fun processSample(startedAt: Long, version: Int) {
        try {
            if (!current(version)) return
            sampleBitmap.getPixels(samplePixels, 0, GRID, 0, 0, GRID, GRID)
            engine.applyPendingSettings()
            engine.submitFrame(sampleGrid, GRID)
            cadenceFps = engine.currentFps
            framesProcessed++
            frameTimeMs = (SystemClock.elapsedRealtimeNanos() - startedAt) / 1_000_000.0
            lastError = null
        } catch (error: Exception) {
            lastError = error.message ?: error.toString()
        } finally {
            framePending.set(false)
        }
        if (isSyncing) maybePostStatus()
    }

    private fun maybePostStatus() {
        val now = SystemClock.elapsedRealtime()
        if (now - lastStatusAt < 350L) return
        lastStatusAt = now
        val payload = HashMap<String, Any?>(engine.statusExtras())
        payload["captureBackend"] = "usb_media_player"
        payload["hdrCaptureActive"] = false
        payload["captureBufferFormat"] = if (compatibilityMode) "rgba8888 (TextureView)" else "rgba8888 (PixelCopy)"
        payload["frameTimeMs"] = frameTimeMs
        payload["framesProcessed"] = framesProcessed
        payload["lastError"] = lastError
        SyncBridge.post("onSyncUpdate", payload)
    }

    /** Engine settings apply live; the player has no letterbox/sample-size/HDR-reader state of its own. */
    private fun updateSettings(args: Map<String, Any?>): Map<String, Any?> {
        engine.requestSettings(args) { engine.liveSettings("single", 0, true, false) }
        return LiveSettings.reportForPlayer(args)
    }

    private fun updateTargets(targets: List<ColorSyncEngine.BulbTarget>, complete: (Boolean) -> Unit) {
        val worker = sampleHandler?.looper
        if (worker == null || !Handler(worker).post {
                if (isSyncing) engine.updateTargets(targets, "single")
                complete(isSyncing)
            }) complete(false)
    }

    override fun onPause() {
        foreground = false
        generation++
        mainHandler.removeCallbacks(frameTick)
        resumePlayback = player?.playWhenReady == true
        player?.pause()
        super.onPause()
    }

    override fun onResume() {
        super.onResume()
        foreground = true
        if (isSyncing) {
            if (resumePlayback) player?.play()
            mainHandler.removeCallbacks(frameTick)
            mainHandler.post(frameTick)
        }
    }

    override fun onDestroy() {
        isSyncing = false
        mainHandler.removeCallbacks(frameTick)
        mainHandler.removeCallbacks(hideHud)
        if (active === this) active = null
        player?.release()
        player = null
        val worker = sampleThread
        val handler = sampleHandler
        handler?.removeCallbacksAndMessages(null)
        val cleanup = Runnable {
            try {
                engine.close()
            } finally {
                framePending.set(false)
                SyncSessionRegistry.finish(sessionId, sessionFailure)
            }
        }
        if (worker != null && worker.isAlive && handler != null) {
            handler.post(cleanup)
            worker.quitSafely()
        } else cleanup.run()
        sampleThread = null
        sampleHandler = null
        super.onDestroy()
    }
}
