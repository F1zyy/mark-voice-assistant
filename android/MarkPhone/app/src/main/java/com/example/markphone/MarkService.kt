package com.example.markphone

import android.Manifest
import android.app.KeyguardManager
import android.app.NotificationChannel
import android.app.NotificationManager
import android.app.PendingIntent
import android.app.Service
import android.content.BroadcastReceiver
import android.content.Context
import android.content.Intent
import android.content.IntentFilter
import android.content.pm.PackageManager
import android.hardware.camera2.CameraCharacteristics
import android.hardware.camera2.CameraManager
import android.media.AudioManager
import android.net.Uri
import android.os.Handler
import android.os.IBinder
import android.os.Looper
import android.os.SystemClock
import android.provider.AlarmClock
import android.provider.Settings as AndroidSettings
import android.view.KeyEvent
import androidx.core.app.NotificationCompat
import androidx.core.content.ContextCompat
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.Job
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.cancel
import kotlinx.coroutines.delay
import kotlinx.coroutines.isActive
import kotlinx.coroutines.launch
import kotlinx.coroutines.withContext
import okhttp3.Request
import org.json.JSONArray
import org.json.JSONObject
import java.io.IOException
import java.util.concurrent.atomic.AtomicBoolean

/** One user-started foreground service, one native model and one microphone owner. */
class MarkService : Service() {
    companion object {
        const val ACTION_CONNECT = "connect"
        const val ACTION_TALK = "talk"
        const val ACTION_FLUSH_PENDING = "flush_pending"
        private const val ACTION_STOP = "stop"
        private const val CHANNEL_ID = "mark_channel"
    }

    private val scope = CoroutineScope(SupervisorJob() + Dispatchers.IO)
    private val handler = Handler(Looper.getMainLooper())
    private var session: Job? = null
    private val pressed = AtomicBoolean(false)
    private val pending = PendingAction()
    private val unlock = object : BroadcastReceiver() {
        override fun onReceive(context: Context, intent: Intent) {
            if (intent.action == Intent.ACTION_USER_PRESENT) flushPending()
        }
    }

    override fun onCreate() {
        super.onCreate()
        val channel = NotificationChannel(CHANNEL_ID, "Марк", NotificationManager.IMPORTANCE_LOW)
        getSystemService(NotificationManager::class.java).createNotificationChannel(channel)
        ContextCompat.registerReceiver(this, unlock, IntentFilter(Intent.ACTION_USER_PRESENT),
            ContextCompat.RECEIVER_NOT_EXPORTED)
        // Discard any undated action stored by older releases.
        getSharedPreferences("mark_pending", MODE_PRIVATE).edit().clear().apply()
    }

    override fun onBind(intent: Intent?): IBinder? = null

    override fun onStartCommand(intent: Intent?, flags: Int, startId: Int): Int {
        val action = intent?.action
        if (action == ACTION_STOP) {
            MarkState.status.value = "Остановлен"
            stopSelf()
            return START_NOT_STICKY
        }
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (action == ACTION_FLUSH_PENDING) {
            if (session?.isActive == true) flushPending() else stopSelf()
            return START_NOT_STICKY
        }
        if (action != ACTION_CONNECT && action != ACTION_TALK) {
            stopSelf()
            return START_NOT_STICKY
        }
        if (action == ACTION_TALK && session?.isActive == true) {
            if (MarkState.listening.value) pressed.set(true)
            return START_NOT_STICKY
        }
        try {
            startForeground(1, notification("Подключаюсь…"))
        } catch (_: SecurityException) {
            MarkState.status.value = "Для микрофона откройте Марка и проверьте разрешения"
            stopSelf()
            return START_NOT_STICKY
        }
        val prefs = getSharedPreferences("mark", MODE_PRIVATE)
        val request = try {
            PhoneProtocol.request(
                prefs.getString("host", "").orEmpty(), prefs.getInt("port", 8765),
                prefs.getString("token", "").orEmpty()
            )
        } catch (e: IllegalArgumentException) {
            MarkState.status.value = e.message.orEmpty()
            stopSelf()
            return START_NOT_STICKY
        }
        val previous = session
        previous?.cancel()
        handler.removeCallbacksAndMessages(null)
        pending.clear()
        pressed.set(action == ACTION_TALK)
        MarkState.active.value = true
        MarkState.listening.value = false
        MarkState.status.value = "Подключаюсь…"
        MarkState.transcript.value = ""
        MarkState.answer.value = ""
        val shareApps = prefs.getBoolean("share_apps", false)
        session = scope.launch {
            previous?.join()
            val reason = try {
                VoiceCapture(assets).use { runSession(request, it, shareApps) }
                return@launch
            } catch (e: CancellationException) {
                throw e
            } catch (_: BadToken) {
                "Сервер отклонил токен. Проверьте настройки"
            } catch (_: LinkageError) {
                "Не удалось загрузить модель распознавания"
            } catch (_: Exception) {
                "Ошибка звука или модели. Проверьте микрофон и перезапустите Марка"
            }
            withContext(Dispatchers.Main) {
                MarkState.status.value = reason
                stopSelf()
            }
        }
        return START_NOT_STICKY
    }

    private suspend fun runSession(request: Request, voice: VoiceCapture, shareApps: Boolean) {
        val apps = if (shareApps) listApps() else JSONArray()
        val hello = JSONObject().put("type", "hello").put("apps", apps)
        val allowedPackages = (0 until apps.length()).map { apps.getJSONObject(it).getString("package") }.toSet()
        var backoff = 1_000L
        while (kotlin.coroutines.coroutineContext.isActive) {
            try {
                PhoneSocket(request).use { server ->
                    server.open(hello)
                    var followup = false
                    while (kotlin.coroutines.coroutineContext.isActive) {
                        val turn = voice.listen(
                            followup, { pressed.getAndSet(false) },
                            { message -> MarkState.listening.value = true; notify(message) },
                            server::checkConnection
                        )
                        MarkState.listening.value = false
                        notify("Обрабатываю…")
                        followup = server.ask(turn) { answer ->
                            withContext(Dispatchers.Main) {
                                pending.clear()
                                MarkState.transcript.value = answer.optString("transcript")
                                MarkState.answer.value = answer.optString("text")
                                answer.optJSONObject("action")?.let { command ->
                                    if (PhoneProtocol.validAction(command, allowedPackages)) {
                                        executePhoneAction(command)
                                    } else notify("Некорректная команда телефона")
                                }
                            }
                        }
                        backoff = 1_000L
                    }
                }
            } catch (_: IOException) {
                pressed.set(false)
                MarkState.listening.value = false
                notify("Нет связи. Повтор через ${backoff / 1_000} с")
                delay(backoff)
                backoff = (backoff * 2).coerceAtMost(30_000)
            }
        }
    }

    private fun notification(text: String) =
        NotificationCompat.Builder(this, CHANNEL_ID)
            .setSmallIcon(android.R.drawable.ic_btn_speak_now)
            .setContentTitle("Марк")
            .setContentText(text)
            .setVisibility(NotificationCompat.VISIBILITY_SECRET)
            .setPriority(NotificationCompat.PRIORITY_LOW)
            .setOngoing(true)
            .setOnlyAlertOnce(true)
            .setContentIntent(PendingIntent.getActivity(this, 0,
                Intent(this, MainActivity::class.java), PendingIntent.FLAG_IMMUTABLE))
            .addAction(android.R.drawable.ic_media_pause, "Остановить", PendingIntent.getService(this, 0,
                Intent(this, MarkService::class.java).setAction(ACTION_STOP), PendingIntent.FLAG_IMMUTABLE))
            .build()

    private fun notify(text: String) {
        MarkState.status.value = text
        getSystemService(NotificationManager::class.java).notify(1, notification(text))
    }

    private fun listApps(): JSONArray {
        val pm = packageManager
        val array = JSONArray()
        val launchable = Intent(Intent.ACTION_MAIN, null).addCategory(Intent.CATEGORY_LAUNCHER)
        pm.queryIntentActivities(launchable, 0).asSequence()
            .mapNotNull { it.activityInfo?.applicationInfo }
            .distinctBy { it.packageName }
            .take(200)
            .forEach { info ->
                val label = info.loadLabel(pm)?.toString()?.take(100)
                if (!label.isNullOrBlank()) {
                    array.put(JSONObject().put("label", label).put("package", info.packageName))
                }
            }
        return array
    }

    override fun onDestroy() {
        scope.cancel()
        handler.removeCallbacksAndMessages(null)
        unregisterReceiver(unlock)
        pending.clear()
        MarkState.listening.value = false
        MarkState.active.value = false
        MarkState.transcript.value = ""
        MarkState.answer.value = ""
        super.onDestroy()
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
        if (!isLocked()) pending.take(SystemClock.elapsedRealtime())?.let { executePhoneAction(it) }
    }

    private fun executePhoneAction(action: JSONObject) {
        val tool = action.optString("tool")
        val args = action.optJSONObject("arguments") ?: JSONObject()
        val needsUi = tool in setOf(
            "phone_open_app", "phone_open_settings", "phone_navigate", "phone_alarm"
        ) || (tool == "phone_music" && args.optString("action", "play") == "play")
        if (isLocked() && needsUi) {
            pending.save(action, SystemClock.elapsedRealtime())
            notify("Для выполнения разблокируйте телефон в течение минуты")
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
                            notify("Не удалось открыть приложение")
                            return
                        }
                        handler.postDelayed({ dispatchMediaKey(code); notify("Музыка включена") }, 1500)
                    } else {
                        notify("Музыкальное приложение не установлено")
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
                dispatchMediaKey(code)
                notify("Медиа на телефоне: выполнено")
            }
            "phone_volume" -> {
                val am = getSystemService(AudioManager::class.java)
                val stream = AudioManager.STREAM_MUSIC
                val max = am.getStreamMaxVolume(stream)
                val current = am.getStreamVolume(stream)
                val step = maxOf(1, max / 10)
                val value = when (args.getString("direction")) {
                    "down" -> current - step
                    "mute" -> 0
                    "unmute" -> max / 2
                    else -> current + step
                }.coerceIn(0, max)
                am.setStreamVolume(stream, value, AudioManager.FLAG_SHOW_UI)
                notify("Громкость телефона: $value из $max")
            }
            "phone_alarm" -> {
                val hour = args.getInt("hour")
                val minute = args.getInt("minute")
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
                if (checkSelfPermission(Manifest.permission.CAMERA) != PackageManager.PERMISSION_GRANTED) {
                    notify("В настройках Марка разрешите доступ к фонарику")
                    return
                }
                try {
                    val manager = getSystemService(CameraManager::class.java)
                    val cameraId = manager.cameraIdList.firstOrNull { id ->
                        manager.getCameraCharacteristics(id)
                            .get(CameraCharacteristics.FLASH_INFO_AVAILABLE) == true
                    }
                    if (cameraId != null) {
                        manager.setTorchMode(cameraId, args.getBoolean("on"))
                        notify(if (args.getBoolean("on")) "Фонарик включён" else "Фонарик выключен")
                    } else {
                        notify("Фонарик недоступен на этом телефоне")
                    }
                } catch (e: Exception) {
                    notify("Не смог управлять фонариком: ${e.message}")
                }
            }
            "phone_notify" -> {
                if (!getSystemService(NotificationManager::class.java).areNotificationsEnabled()) {
                    notify("Уведомления отключены в настройках Android")
                    return
                }
                val text = args.optString("text", "")
                val manager = getSystemService(NotificationManager::class.java)
                val channel = NotificationChannel("mark_notify", "Марк", NotificationManager.IMPORTANCE_DEFAULT)
                manager.createNotificationChannel(channel)
                val notification = NotificationCompat.Builder(this, "mark_notify")
                    .setSmallIcon(android.R.drawable.ic_dialog_info)
                    .setContentTitle("Марк")
                    .setContentText(text)
                    .setVisibility(NotificationCompat.VISIBILITY_SECRET)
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
}
