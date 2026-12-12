package com.example.markphone

import android.app.AlarmManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.Context
import android.content.Intent
import android.media.AudioFormat
import android.media.AudioRecord
import android.media.MediaRecorder
import android.os.Build
import android.os.IBinder
import android.os.PowerManager
import android.provider.Settings
import android.util.Log
import androidx.core.app.NotificationCompat
import com.k2fsa.sherpa.onnx.OnlineModelConfig
import com.k2fsa.sherpa.onnx.OnlineRecognizer
import com.k2fsa.sherpa.onnx.OnlineRecognizerConfig
import com.k2fsa.sherpa.onnx.OnlineStream
import com.k2fsa.sherpa.onnx.OnlineTransducerModelConfig
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch

class MarkWakeService : Service() {
    companion object {
        @Volatile
        var running = false
        private const val CHANNEL_ID = "mark_wake"
        private const val WATCHDOG_REQUEST = 77
        private const val SAMPLE_RATE = 16000
        private const val BLOCK = 3200
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private var recognizer: OnlineRecognizer? = null
    private var stream: OnlineStream? = null
    private var audioRecord: AudioRecord? = null
    private var job: Job? = null

    override fun onCreate() {
        super.onCreate()
        running = true
        createChannel()
        requestDozeWhitelist()
        startForeground(10, notification())
        scheduleWatchdog()
        createRecognizer()
        startListening()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int = START_STICKY

    private fun scheduleWatchdog() {
        val alarm = getSystemService(AlarmManager::class.java)
        val intent = Intent(this, WatchdogReceiver::class.java)
        val flags = PendingIntent.FLAG_UPDATE_CURRENT or
            if (Build.VERSION.SDK_INT >= 31) PendingIntent.FLAG_IMMUTABLE else 0
        val pending = PendingIntent.getBroadcast(this, WATCHDOG_REQUEST, intent, flags)
        alarm.setInexactRepeating(
            AlarmManager.ELAPSED_REALTIME_WAKEUP,
            android.os.SystemClock.elapsedRealtime() + 60_000,
            60_000,
            pending,
        )
    }

    private fun requestDozeWhitelist() {
        if (Build.VERSION.SDK_INT >= 23) {
            val pm = getSystemService(PowerManager::class.java)
            if (!pm.isIgnoringBatteryOptimizations(packageName)) {
                try {
                    val intent = Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS)
                    intent.data = android.net.Uri.parse("package:$packageName")
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    startActivity(intent)
                } catch (_: Exception) {
                }
            }
        }
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            val manager = getSystemService(NotificationManager::class.java)
            manager.createNotificationChannel(
                NotificationChannel(CHANNEL_ID, "Марк", NotificationManager.IMPORTANCE_LOW)
            )
        }
    }

    private fun notification() =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Марк")
            .setContentText("Ожидаю слово «Марк»")
            .setPriority(NotificationCompat.PRIORITY_MIN)
            .setOngoing(true)
            .build()

    private fun createRecognizer() {
        val model = OnlineModelConfig(
            transducer = OnlineTransducerModelConfig(
                encoder = "sherpa-stream-ru2/encoder.int8.onnx",
                decoder = "sherpa-stream-ru2/decoder.onnx",
                joiner = "sherpa-stream-ru2/joiner.int8.onnx",
            ),
            tokens = "sherpa-stream-ru2/tokens.txt",
            numThreads = 2,
            modelType = "zipformer2",
            modelingUnit = "bpe",
            bpeVocab = "sherpa-stream-ru2/bpe.model",
        )
        val config = OnlineRecognizerConfig(modelConfig = model, enableEndpoint = false)
        try {
            recognizer = OnlineRecognizer(assets, config)
            stream = recognizer!!.createStream()
        } catch (e: Exception) {
            stopSelf()
        }
    }

    private fun startListening() {
        if (recognizer == null) return
        audioRecord = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            BLOCK,
        )
        audioRecord?.startRecording()
        job = scope.launch {
            val buffer = ShortArray(BLOCK)
            val samples = FloatArray(BLOCK)
            var lastLogged = ""
            while (isActive) {
                val read = audioRecord?.read(buffer, 0, BLOCK) ?: 0
                if (read <= 0) continue
                for (i in 0 until read) samples[i] = buffer[i] / 32768f
                val chunk = samples.copyOfRange(0, read)
                stream?.acceptWaveform(chunk, SAMPLE_RATE)
                while (recognizer?.isReady(stream!!) == true) recognizer!!.decode(stream!!)
                val text = recognizer?.getResult(stream!!)?.text?.lowercase() ?: ""
                if (text.isNotBlank() && text != lastLogged) {
                    Log.d("MarkWake", "text=$text")
                    lastLogged = text
                }
                if (WakeMatcher.isWake(text)) {
                    Log.d("MarkWake", "TRIGGER text=$text")
                    launch { trigger() }
                    break
                }
            }
        }
    }

    private fun trigger() {
        try {
            audioRecord?.stop()
        } catch (_: Exception) {
        }
        audioRecord?.release()
        audioRecord = null
        job?.cancel()

        val power = getSystemService(PowerManager::class.java)
        val wakeLock = power.newWakeLock(
            PowerManager.PARTIAL_WAKE_LOCK or PowerManager.ACQUIRE_CAUSES_WAKEUP or PowerManager.ON_AFTER_RELEASE,
            "mark:wake",
        )
        wakeLock.acquire(10_000)

        MarkState.status.value = "Марк слушает..."
        MarkState.listening.value = true

        val ui = Intent(this, MainActivity::class.java).apply {
            flags = Intent.FLAG_ACTIVITY_NEW_TASK or Intent.FLAG_ACTIVITY_CLEAR_TOP
            putExtra("auto_open", true)
        }
        startActivity(ui)

        val full = Intent(this, MarkService::class.java).apply {
            action = MarkService.ACTION_WAKE_TRIGGERED
        }
        startForegroundService(full)

        stopForeground(true)
        stopSelf()
    }

    override fun onDestroy() {
        running = false
        job?.cancel()
        try {
            audioRecord?.stop()
        } catch (_: Exception) {
        }
        audioRecord?.release()
        recognizer?.release()
        super.onDestroy()
    }
}
