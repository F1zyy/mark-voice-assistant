package com.example.markphone

import android.app.KeyguardManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.Service
import android.content.Intent
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioFormat
import android.media.AudioManager
import android.media.AudioRecord
import android.media.AudioTrack
import android.media.MediaRecorder
import android.net.Uri
import android.os.Build
import android.os.Handler
import android.os.IBinder
import android.os.Looper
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
import okhttp3.OkHttpClient
import okhttp3.Request
import okhttp3.Response
import okhttp3.WebSocket
import okhttp3.WebSocketListener
import okio.ByteString
import org.json.JSONArray
import org.json.JSONObject
import android.provider.AlarmClock
import android.provider.Settings as AndroidSettings
import android.view.KeyEvent
import java.nio.ByteBuffer
import java.nio.ByteOrder

class MarkService : Service() {
    companion object {
        const val ACTION_CONNECT = "connect"
        const val ACTION_TALK = "talk"
        const val ACTION_WAKE_TRIGGERED = "wake_triggered"
        const val ACTION_FLUSH_PENDING = "flush_pending"
        private const val PREFS = "mark"
        const val EXTRA_HOST = "host"
        const val EXTRA_PORT = "port"
        const val EXTRA_TOKEN = "token"
        private const val CHANNEL_ID = "mark_channel"
        private const val SAMPLE_RATE = 16000
        private const val BLOCK = 3200
    }

    private enum class Mode { IDLE, WAKE, TALK }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val handler = Handler(Looper.getMainLooper())
    private var webSocket: WebSocket? = null
    private var socketConnected = false
    private var recognizer: OnlineRecognizer? = null
    private var stream: OnlineStream? = null
    private var audioRecord: AudioRecord? = null
    private var recordJob: Job? = null
    private var mode = Mode.IDLE
    private var skipWake = false
    private var shuttingDown = false
    private var lastVoice = 0L
    private var talkStart = 0L
    private var asrBaseline = 0
    private var asrText = ""
    private var followupUntil = 0L
    private var followupArmed = false
    private var reconnectScheduled = false
    private var pendingWav: ByteArray? = null

    override fun onCreate() {
        super.onCreate()
        createChannel()
        startForeground(1, notification("Марк включён"))
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        if (intent == null) {
            // Система перезапустила сервис без команды — возвращаем только детектор.
            try {
                startForegroundService(Intent(this, MarkWakeService::class.java))
            } catch (_: Exception) {
            }
            stopSelf()
            return START_NOT_STICKY
        }
        when (intent.action) {
            ACTION_CONNECT -> connect(
                intent.getStringExtra(EXTRA_HOST) ?: savedHost(),
                intent.getIntExtra(EXTRA_PORT, savedPort()),
                intent.getStringExtra(EXTRA_TOKEN) ?: savedToken()
            )
            ACTION_WAKE_TRIGGERED -> {
                skipWake = true
                if (socketConnected && webSocket != null) {
                    // Соединение уже живо: не пересоздаём WebSocket, иначе
                    // старый onClosed запустит цикл переподключений.
                    mode = Mode.TALK
                    asrBaseline = 0
                    asrText = ""
                    lastVoice = System.currentTimeMillis()
                    talkStart = lastVoice
                    handler.post { notify("Слушаю... говорите") }
                    MarkState.listening.value = true
                    startAudioLoop()
                } else {
                    connect(savedHost(), savedPort(), savedToken())
                }
            }
            ACTION_FLUSH_PENDING -> flushPending()
            ACTION_TALK -> if (mode == Mode.TALK) finishTalk() else if (mode == Mode.WAKE) startTalk()
        }
        return START_NOT_STICKY
    }

    private fun createChannel() {
        if (Build.VERSION.SDK_INT >= 26) {
            val channel = NotificationChannel(CHANNEL_ID, "Марк", NotificationManager.IMPORTANCE_LOW)
            getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        }
    }

    private fun notification(text: String) =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Марк")
            .setContentText(text)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .build()

    private fun notify(text: String) {
        MarkState.status.value = text
        getSystemService(NotificationManager::class.java).notify(1, notification(text))
    }

    private fun createRecognizer(): OnlineRecognizer? {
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
        val config = OnlineRecognizerConfig(
            modelConfig = model,
            enableEndpoint = false,
        )
        return try {
            OnlineRecognizer(assets, config)
        } catch (e: Exception) {
            handler.post { notify("Ошибка модели: ${e.message}") }
            null
        }
    }

    private fun connect(host: String, port: Int, token: String) {
        saveConnection(host, port, token)
        socketConnected = false
        webSocket?.cancel()
        recognizer = createRecognizer() ?: return
        stream = recognizer!!.createStream()
        val url = "ws://$host:$port/?token=$token"
        notify("Подключаюсь к $host")
        val client = OkHttpClient()
        webSocket = client.newWebSocket(requestFor(url), object : WebSocketListener() {
            override fun onOpen(ws: WebSocket, response: Response) {
                if (ws !== webSocket) return
                reconnectScheduled = false
                socketConnected = true
                sendHello(ws)
                handler.post {
                    val now = System.currentTimeMillis()
                    if (skipWake) {
                        mode = Mode.TALK
                        asrBaseline = 0
                        asrText = ""
                        lastVoice = now
                        talkStart = now
                        notify("Марк слушает. Говорите вопрос")
                    } else {
                        mode = Mode.WAKE
                        notify("Марк на связи. Скажите «Марк»")
                    }
                    MarkState.listening.value = true
                    startAudioLoop()
                }
            }

            override fun onMessage(ws: WebSocket, bytes: ByteString) {
                if (ws !== webSocket) return
                pendingWav = bytes.toByteArray()
            }

            override fun onMessage(ws: WebSocket, text: String) {
                if (ws !== webSocket) return
                val data = JSONObject(text)
                when (data.optString("type")) {
                    "answer" -> {
                        val action = data.optJSONObject("action")
                        if (action != null) handler.post { executePhoneAction(action) }
                        val awaiting = data.optBoolean("awaiting_reply", false)
                        followupUntil = if (awaiting) System.currentTimeMillis() + 10_000 else 0L
                        if (awaiting) {
                            // Ответ мог прийти после того, как finishTalk уже увёл
                            // сервис в режим WAKE. Возвращаем прослушивание без wake word
                            // на время окна ответа.
                            if (mode != Mode.TALK) {
                                mode = Mode.TALK
                                stream?.let { recognizer?.reset(it) }
                                asrBaseline = 0
                                asrText = ""
                                lastVoice = System.currentTimeMillis()
                                talkStart = lastVoice
                                MarkState.listening.value = true
                                startAudioLoop()
                            }
                            followupArmed = true
                            handler.post { notify("Марк ждёт ответа...") }
                        } else {
                            handler.post { notify("Ответ: " + data.optString("text")) }
                        }
                    }
                    "done" -> {
                        pendingWav?.let { playWav(it) }
                        pendingWav = null
                        if (skipWake) {
                            // Оставляем одно соединение и одного слушателя.
                            skipWake = false
                            if (followupUntil == 0L) {
                                handler.post { notify("Марк на связи. Скажите «Марк»") }
                            }
                        }
                        MarkState.listening.value = true
                    }
                }
            }

            override fun onClosed(ws: WebSocket, code: Int, reason: String) {
                if (ws !== webSocket) return
                socketConnected = false
                scheduleReconnect("Соединение закрыто")
            }

            override fun onFailure(ws: WebSocket, t: Throwable, response: Response?) {
                if (ws !== webSocket) return
                socketConnected = false
                scheduleReconnect("Ошибка связи: ${t.message}")
            }
        })
    }

    private fun scheduleReconnect(reason: String) {
        if (shuttingDown || reconnectScheduled) return
        reconnectScheduled = true
        handler.post {
            MarkState.listening.value = false
            notify("$reason. Переподключаюсь...")
            handler.postDelayed({
                reconnectScheduled = false
                if (!shuttingDown) connect(savedHost(), savedPort(), savedToken())
            }, 3000)
        }
    }

    private fun sendHello(ws: WebSocket) {
        try {
            val pm = packageManager
            val array = JSONArray()
            val launchable = Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER)
            pm.queryIntentActivities(launchable, 0)
                .mapNotNull { resolve ->
                    val info = resolve.activityInfo.applicationInfo ?: return@mapNotNull null
                    val label = info.loadLabel(pm)?.toString()
                    if (label.isNullOrBlank()) null
                    else JSONObject().put("label", label).put("package", info.packageName)
                }
                .distinctBy { it.optString("package") }
                .take(200)
                .forEach { array.put(it) }
            ws.send(JSONObject().put("type", "hello").put("apps", array).toString())
        } catch (e: Exception) {
            notify("Не удалось собрать список приложений: ${e.message}")
        }
    }

    private fun dispatchMediaKey(code: Int) {
        val am = getSystemService(AudioManager::class.java)
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
        am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
    }

    private fun isLocked(): Boolean {
        val manager = getSystemService(KeyguardManager::class.java)
        return manager?.isDeviceLocked ?: false
    }

    private fun flushPending() {
        val action = PendingAction.take(this) ?: return
        executePhoneAction(action, forceNow = true)
    }

    private fun executePhoneAction(action: JSONObject, forceNow: Boolean = false) {
        val tool = action.optString("tool")
        val args = action.optJSONObject("arguments") ?: JSONObject()
        val needsUi = tool in setOf(
            "phone_open_app", "phone_open_settings", "phone_navigate", "phone_alarm"
        ) || (tool == "phone_music" && args.optString("action", "play") == "play")
        if (!forceNow && isLocked() && needsUi) {
            PendingAction.save(this, action)
            handler.post { notify("Открою после разблокировки, сэр") }
            return
        }
        when (tool) {
            "phone_open_settings" -> {
                val section = args.optString("section", "")
                val intent = when (section) {
                    "wifi" -> Intent(AndroidSettings.ACTION_WIFI_SETTINGS)
                    "sound" -> Intent(AndroidSettings.ACTION_SOUND_SETTINGS)
                    "display" -> Intent(AndroidSettings.ACTION_DISPLAY_SETTINGS)
                    "battery" -> Intent(AndroidSettings.ACTION_BATTERY_SAVER_SETTINGS)
                    else -> Intent(AndroidSettings.ACTION_SETTINGS)
                }
                intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                try {
                    startActivity(intent)
                    notify("Настройки открыты на телефоне")
                } catch (e: Exception) {
                    notify("Не смог открыть настройки: ${e.message}")
                }
            }
            "phone_open_app" -> {
                val pkg = args.optString("package", "")
                if (pkg.isBlank()) return
                val intent = packageManager.getLaunchIntentForPackage(pkg)
                if (intent != null) {
                    intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                    try {
                        startActivity(intent)
                        notify("Приложение открыто на телефоне")
                    } catch (e: Exception) {
                        notify("Не смог открыть приложение: ${e.message}")
                    }
                } else {
                    notify("Не нашёл приложение на телефоне")
                }
            }
            "phone_music" -> {
                val action = args.optString("action", "play")
                val pkg = args.optString("package", "ru.yandex.music")
                val code = when (action) {
                    "pause" -> KeyEvent.KEYCODE_MEDIA_PAUSE
                    "stop" -> KeyEvent.KEYCODE_MEDIA_STOP
                    "next" -> KeyEvent.KEYCODE_MEDIA_NEXT
                    "previous" -> KeyEvent.KEYCODE_MEDIA_PREVIOUS
                    else -> KeyEvent.KEYCODE_MEDIA_PLAY
                }
                if (action == "play") {
                    val launch = packageManager.getLaunchIntentForPackage(pkg)
                    if (launch != null) {
                        launch.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                        try {
                            startActivity(launch)
                        } catch (_: Exception) {
                        }
                        handler.postDelayed({ dispatchMediaKey(code); notify("Музыка включена") }, 1500)
                    } else {
                        dispatchMediaKey(code)
                        notify("Музыка включена")
                    }
                } else {
                    dispatchMediaKey(code)
                    notify("Музыка: выполнено")
                }
            }
            "phone_media" -> {
                val code = when (args.optString("action", "play_pause")) {
                    "next" -> KeyEvent.KEYCODE_MEDIA_NEXT
                    "previous" -> KeyEvent.KEYCODE_MEDIA_PREVIOUS
                    else -> KeyEvent.KEYCODE_MEDIA_PLAY_PAUSE
                }
                val am = getSystemService(AudioManager::class.java)
                am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_DOWN, code))
                am.dispatchMediaKeyEvent(KeyEvent(KeyEvent.ACTION_UP, code))
                notify("Медиа на телефоне: выполнено")
            }
            "phone_volume" -> {
                val am = getSystemService(AudioManager::class.java)
                val stream = AudioManager.STREAM_MUSIC
                val max = am.getStreamMaxVolume(stream)
                val current = am.getStreamVolume(stream)
                val step = maxOf(1, max / 10)
                val value = when (args.optString("direction", "up")) {
                    "down" -> current - step
                    "mute" -> 0
                    "unmute" -> max / 2
                    else -> current + step
                }.coerceIn(0, max)
                am.setStreamVolume(stream, value, AudioManager.FLAG_SHOW_UI)
                notify("Громкость телефона: $value из $max")
            }
            "phone_alarm" -> {
                val hour = args.optInt("hour", 7)
                val minute = args.optInt("minute", 0)
                val label = args.optString("label", "Марк")
                val intent = Intent(AlarmClock.ACTION_SET_ALARM)
                    .putExtra(AlarmClock.EXTRA_HOUR, hour)
                    .putExtra(AlarmClock.EXTRA_MINUTES, minute)
                    .putExtra(AlarmClock.EXTRA_MESSAGE, label)
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                try {
                    startActivity(intent)
                    notify("Будильник $hour:$minute подготовлен")
                } catch (e: Exception) {
                    notify("Не смог открыть Часы: ${e.message}")
                }
            }
            "phone_torch" -> {
                try {
                    val manager = getSystemService(CameraManager::class.java)
                    val cameraId = manager.cameraIdList.firstOrNull { id ->
                        manager.getCameraCharacteristics(id)
                            .get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
                    }
                    if (cameraId != null) {
                        manager.setTorchMode(cameraId, args.optBoolean("on", true))
                        notify(if (args.optBoolean("on", true)) "Фонарик включён" else "Фонарик выключен")
                    } else {
                        notify("Фонарик недоступен на этом телефоне")
                    }
                } catch (e: Exception) {
                    notify("Не смог управлять фонариком: ${e.message}")
                }
            }
            "phone_notify" -> {
                val text = args.optString("text", "")
                val manager = getSystemService(NotificationManager::class.java)
                if (Build.VERSION.SDK_INT >= 26) {
                    val channel = NotificationChannel("mark_notify", "Марк", NotificationManager.IMPORTANCE_DEFAULT)
                    manager.createNotificationChannel(channel)
                }
                val notification = NotificationCompat.Builder(this, "mark_notify")
                    .setSmallIcon(android.R.drawable.ic_dialog_info)
                    .setContentTitle("Марк")
                    .setContentText(text)
                    .setAutoCancel(true)
                    .build()
                manager.notify(2, notification)
                notify("Уведомление показано")
            }
            "phone_navigate" -> {
                val destination = args.optString("destination", "")
                if (destination.isBlank()) {
                    notify("Уточните адрес, сэр")
                    return
                }
                val mode = args.optString("mode", "driving")
                val url = "https://www.google.com/maps/dir/?api=1&destination=" +
                    Uri.encode(destination) + "&travelmode=" + mode
                val intent = Intent(Intent.ACTION_VIEW, Uri.parse(url))
                    .addFlags(Intent.FLAG_ACTIVITY_NEW_TASK)
                try {
                    startActivity(intent)
                    notify("Маршрут до $destination")
                } catch (e: Exception) {
                    notify("Не смог открыть Карты: ${e.message}")
                }
            }
        }
    }

    private fun prefs() = getSharedPreferences(PREFS, MODE_PRIVATE)

    private fun savedHost() = prefs().getString("host", "192.168.31.35") ?: "192.168.31.35"
    private fun savedPort() = prefs().getInt("port", 8765)
    private fun savedToken() = prefs().getString("token", "mark-2026") ?: "mark-2026"

    private fun saveConnection(host: String, port: Int, token: String) {
        prefs().edit()
            .putString("host", host)
            .putInt("port", port)
            .putString("token", token)
            .apply()
    }

    private fun requestFor(url: String) = Request.Builder().url(url).build()

    private fun startAudioLoop() {
        if (recordJob?.isActive == true) return
        audioRecord = AudioRecord(
            MediaRecorder.AudioSource.VOICE_COMMUNICATION,
            SAMPLE_RATE,
            AudioFormat.CHANNEL_IN_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            BLOCK
        )
        audioRecord?.startRecording()
        recordJob = scope.launch {
            val shortBuffer = ShortArray(BLOCK)
            val floatBuffer = FloatArray(BLOCK)
            while (isActive) {
                val read = audioRecord?.read(shortBuffer, 0, BLOCK) ?: 0
                if (read <= 0) continue
                when (mode) {
                    Mode.WAKE -> {
                        for (i in 0 until read) floatBuffer[i] = shortBuffer[i] / 32768f
                        val samples = floatBuffer.copyOfRange(0, read)
                        stream?.acceptWaveform(samples, SAMPLE_RATE)
                        while (recognizer?.isReady(stream!!) == true) recognizer!!.decode(stream!!)
                        val text = recognizer?.getResult(stream!!)?.text?.lowercase() ?: ""
                        if (WakeMatcher.isWake(text)) {
                            mode = Mode.TALK
                            asrBaseline = text.length
                            asrText = ""
                            lastVoice = System.currentTimeMillis()
                            talkStart = lastVoice
                            handler.post { notify("Слушаю... говорите") }
                        }
                    }
                    Mode.TALK -> {
                        for (i in 0 until read) floatBuffer[i] = shortBuffer[i] / 32768f
                        val samples = floatBuffer.copyOfRange(0, read)
                        stream?.acceptWaveform(samples, SAMPLE_RATE)
                        while (recognizer?.isReady(stream!!) == true) recognizer!!.decode(stream!!)
                        val fullAsr = recognizer?.getResult(stream!!)?.text ?: ""
                        if (fullAsr.length >= asrBaseline) asrText = fullAsr.substring(asrBaseline)

                        val bytes = ByteArray(read * 2)
                        var peak = 0
                        for (i in 0 until read) {
                            val value = shortBuffer[i].toInt()
                            bytes[2 * i] = (value and 0xff).toByte()
                            bytes[2 * i + 1] = ((value shr 8) and 0xff).toByte()
                            peak = maxOf(peak, kotlin.math.abs(value))
                        }
                        webSocket?.send(ByteString.of(*bytes))
                        val now = System.currentTimeMillis()
                        if (peak > 500) {
                            if (followupArmed) {
                                followupArmed = false
                                asrBaseline = fullAsr.length
                                asrText = ""
                                talkStart = now
                            }
                            lastVoice = now
                        }
                        if (followupArmed && now >= followupUntil) {
                            followupUntil = 0L
                            followupArmed = false
                            mode = Mode.WAKE
                            recognizer?.reset(stream!!)
                            handler.post { notify("Марк на связи. Скажите «Марк»") }
                        } else if (!followupArmed && (now - lastVoice > 900 || now - talkStart > 10_000)) {
                            handler.post { finishTalk() }
                        }
                    }
                    Mode.IDLE -> Unit
                }
            }
        }
    }

    private fun startTalk() {
        mode = Mode.TALK
        MarkState.listening.value = true
        lastVoice = System.currentTimeMillis()
        talkStart = lastVoice
        notify("Слушаю... говорите")
    }

    private fun finishTalk() {
        if (mode != Mode.TALK) return
        val followup = System.currentTimeMillis() < followupUntil
        val payload = JSONObject()
            .put("type", "end")
            .put("asr_text", asrText.trim())
            .put("followup", followup)
        webSocket?.send(payload.toString())
        if (!followup) {
            followupArmed = false
            followupUntil = 0L
            mode = Mode.WAKE
            MarkState.listening.value = false
            if (!skipWake) recognizer?.reset(stream!!)
        } else {
            followupArmed = true
            MarkState.listening.value = true
        }
        asrBaseline = 0
        asrText = ""
        notify(if (followup) "Слушаю ваш ответ..." else "Обрабатываю...")
    }

    private fun playWav(wav: ByteArray) {
        if (wav.size < 44) return
        val sampleRate = ByteBuffer.wrap(wav, 24, 4).order(ByteOrder.LITTLE_ENDIAN).int
        val pcm = wav.copyOfRange(44, wav.size)
        val track = AudioTrack(
            AudioManager.STREAM_MUSIC,
            sampleRate,
            AudioFormat.CHANNEL_OUT_MONO,
            AudioFormat.ENCODING_PCM_16BIT,
            pcm.size,
            AudioTrack.MODE_STATIC
        )
        track.write(pcm, 0, pcm.size)
        track.play()
    }

    override fun onDestroy() {
        recordJob?.cancel()
        audioRecord?.release()
        recognizer?.release()
        socketConnected = false
        webSocket?.cancel()
        super.onDestroy()
    }
}
