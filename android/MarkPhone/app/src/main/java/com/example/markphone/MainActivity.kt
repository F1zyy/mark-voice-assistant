package com.example.markphone

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
import androidx.activity.compose.BackHandler
import androidx.compose.foundation.layout.Row
import androidx.compose.foundation.layout.fillMaxWidth
import androidx.compose.foundation.layout.imePadding
import androidx.compose.foundation.layout.systemBarsPadding
import androidx.compose.foundation.rememberScrollState
import androidx.compose.foundation.verticalScroll
import androidx.compose.foundation.text.KeyboardOptions
import androidx.compose.ui.text.input.KeyboardType
import androidx.compose.ui.text.input.PasswordVisualTransformation
import androidx.compose.material3.Switch
import androidx.compose.material3.TextButton
import androidx.activity.result.contract.ActivityResultContracts
import androidx.compose.foundation.background
import androidx.compose.foundation.clickable
import androidx.compose.foundation.layout.Arrangement
import androidx.compose.foundation.layout.Box
import androidx.compose.foundation.layout.Column
import androidx.compose.foundation.layout.Spacer
import androidx.compose.foundation.layout.fillMaxSize
import androidx.compose.foundation.layout.height
import androidx.compose.foundation.layout.padding
import androidx.compose.foundation.layout.size
import androidx.compose.foundation.shape.CircleShape
import androidx.compose.material3.Button
import androidx.compose.material3.MaterialTheme
import androidx.compose.material3.OutlinedTextField
import androidx.compose.material3.Text
import androidx.compose.material3.darkColorScheme
import androidx.compose.runtime.collectAsState
import androidx.compose.runtime.getValue
import androidx.compose.runtime.mutableStateOf
import androidx.compose.runtime.remember
import androidx.compose.runtime.setValue
import androidx.compose.runtime.LaunchedEffect
import androidx.compose.ui.Alignment
import androidx.compose.ui.Modifier
import androidx.compose.ui.draw.alpha
import androidx.compose.ui.draw.clip
import androidx.compose.ui.draw.shadow
import androidx.compose.ui.graphics.Brush
import androidx.compose.ui.graphics.Color
import androidx.compose.ui.text.font.FontWeight
import androidx.compose.ui.unit.dp
import androidx.compose.ui.unit.sp
import androidx.core.content.ContextCompat
import kotlinx.coroutines.delay
import kotlin.math.abs

class MainActivity : ComponentActivity() {
    private var requestedAction: String? = null
    private val requestPermissions = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) {
        val action = requestedAction
        requestedAction = null
        if (hasMicrophone()) {
            if (action != null) startAssistant(action)
        } else {
            MarkState.status.value = "Разрешите доступ к микрофону в настройках приложения"
        }
    }

    private fun hasMicrophone() =
        ContextCompat.checkSelfPermission(this, Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED

    private fun startAssistant(action: String) {
        if (!hasMicrophone()) {
            requestedAction = action
            val permissions = mutableListOf(Manifest.permission.RECORD_AUDIO)
            if (Build.VERSION.SDK_INT >= 33) permissions.add(Manifest.permission.POST_NOTIFICATIONS)
            requestPermissions.launch(permissions.toTypedArray())
            return
        }
        try {
            startForegroundService(Intent(this, MarkService::class.java).setAction(action))
        } catch (_: IllegalStateException) {
            MarkState.status.value = "Откройте приложение и повторите запуск"
        } catch (_: SecurityException) {
            MarkState.status.value = "Проверьте разрешение на микрофон"
        }
    }

    override fun onResume() {
        super.onResume()
        if (MarkState.active.value) {
            startService(Intent(this, MarkService::class.java).setAction(MarkService.ACTION_FLUSH_PENDING))
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        super.onCreate(savedInstanceState)
        // The launcher activity is exported. Never take host, token or start commands from an intent.
        setContent {
            val active by MarkState.active.collectAsState()
            val listening by MarkState.listening.collectAsState()
            val transcript by MarkState.transcript.collectAsState()
            val answer by MarkState.answer.collectAsState()
            val status by MarkState.status.collectAsState()
            val uiPrefs = this@MainActivity.getSharedPreferences("mark", MODE_PRIVATE)
            var host by remember {
                mutableStateOf(uiPrefs.getString("host", "").orEmpty())
            }
            var port by remember {
                mutableStateOf(uiPrefs.getInt("port", 8765).toString())
            }
            var token by remember {
                mutableStateOf(uiPrefs.getString("token", "").orEmpty())
            }
            var shareApps by remember { mutableStateOf(uiPrefs.getBoolean("share_apps", false)) }
            var showSettings by remember { mutableStateOf(host.isBlank() || token.length < 24) }
            val connectionError = remember(host, port, token) {
                try {
                    PhoneProtocol.request(host.trim(), port.toIntOrNull() ?: -1, token.trim())
                    null
                } catch (e: IllegalArgumentException) {
                    e.message ?: "Проверьте адрес и токен"
                }
            }
            BackHandler(enabled = showSettings) { showSettings = false }
            var growth by remember { mutableStateOf(0f) }

            LaunchedEffect(listening) {
                val target = if (listening) 1f else 0f
                while (abs(growth - target) > 0.01f) {
                    growth += (target - growth) * 0.12f
                    delay(16)
                }
                growth = target
            }

            val buttonSize = 64.dp + (48.dp * growth)
            val glow = 0.25f + 0.75f * growth

            MaterialTheme(
                colorScheme = darkColorScheme(
                    primary = Color(0xFF2F7BFF),
                    background = Color(0xFF0B0F17),
                    surface = Color(0xFF121A24),
                )
            ) {
                Box(Modifier.fillMaxSize().background(Color(0xFF0B0F17)).systemBarsPadding()) {
                    if (!showSettings) {
                        Box(
                            Modifier
                                .padding(16.dp)
                                .align(Alignment.TopEnd)
                                .clip(CircleShape)
                                .clickable { showSettings = true }
                                .padding(12.dp),
                        ) {
                            Text("⚙", color = Color(0xFF8FA6BE), fontSize = 22.sp)
                        }

                        Column(
                            Modifier.align(Alignment.Center).padding(24.dp).verticalScroll(rememberScrollState()),
                            horizontalAlignment = Alignment.CenterHorizontally,
                        ) {
                            Box(
                                modifier = Modifier
                                    .size(buttonSize)
                                    .clip(CircleShape)
                                    .shadow(
                                        elevation = if (listening) 28.dp else 6.dp,
                                        shape = CircleShape,
                                        ambientColor = Color(0xFF2F7BFF),
                                        spotColor = Color(0xFF2F7BFF),
                                    )
                                    .alpha(glow)
                                    .background(
                                        Brush.radialGradient(
                                            listOf(Color(0xFF4A91FF), Color(0xFF11417E))
                                        )
                                    )
                                    .clickable(enabled = !active || listening) {
                                        if (active || uiPrefs.getString("token", "").orEmpty().length >= 24) {
                                            startAssistant(MarkService.ACTION_TALK)
                                        } else {
                                            showSettings = true
                                        }
                                    },
                                contentAlignment = Alignment.Center,
                            ) {
                                Text(
                                    "M",
                                    color = Color.White,
                                    fontSize = if (listening) 36.sp else 22.sp,
                                    fontWeight = FontWeight.Bold,
                                )
                            }
                            Spacer(Modifier.height(28.dp))
                            Text(status, color = Color(0xFF9CB0C6), fontSize = 14.sp)
                            if (active) {
                                TextButton(onClick = {
                                    stopService(Intent(this@MainActivity, MarkService::class.java))
                                    MarkState.status.value = "Остановлен"
                                }) { Text("Остановить") }
                            }
                            if (transcript.isNotBlank()) Text(transcript, color = Color(0xFF9CB0C6))
                            if (answer.isNotBlank()) Text(answer, color = Color.White)
                        }
                    } else {
                        Column(
                            Modifier
                                .fillMaxSize()
                                .imePadding()
                                .verticalScroll(rememberScrollState())
                                .background(Color(0xFF0B0F17))
                                .padding(24.dp),
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            Text("Настройки", color = Color.White, fontSize = 20.sp)
                            OutlinedTextField(host, { host = it }, Modifier.fillMaxWidth(),
                                label = { Text("IP ПК или wss://сервер") }, singleLine = true)
                            OutlinedTextField(port, { port = it }, Modifier.fillMaxWidth(),
                                label = { Text("Порт") }, singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Number))
                            OutlinedTextField(token, { token = it }, Modifier.fillMaxWidth(),
                                label = { Text("Токен") }, singleLine = true,
                                keyboardOptions = KeyboardOptions(keyboardType = KeyboardType.Password),
                                visualTransformation = PasswordVisualTransformation())
                            if (connectionError != null) Text(connectionError, color = Color(0xFFFFB4AB))
                            Row(Modifier.fillMaxWidth(), verticalAlignment = Alignment.CenterVertically) {
                                Text("Передать список приложений для запуска по имени", Modifier.weight(1f),
                                    color = Color.White)
                                Switch(checked = shareApps, onCheckedChange = { shareApps = it })
                            }
                            Text("Для локального IP используйте только доверенную сеть или VPN. " +
                                "Сервер получает текст команды, а при сбое распознавания — её аудио.",
                                color = Color(0xFF9CB0C6))
                            TextButton(onClick = {
                                requestPermissions.launch(arrayOf(Manifest.permission.CAMERA))
                            }) { Text("Разрешить доступ к фонарику") }
                            Button(enabled = connectionError == null, onClick = {
                                uiPrefs.edit().putString("host", host.trim()).putInt("port", port.toInt())
                                    .putString("token", token.trim()).putBoolean("share_apps", shareApps).apply()
                                startAssistant(MarkService.ACTION_CONNECT)
                                showSettings = false
                            }) { Text("Подключиться") }
                            Button(onClick = { showSettings = false }) { Text("Назад") }
                        }
                    }
                }
            }
        }
    }
}
