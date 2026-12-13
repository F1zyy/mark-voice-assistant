package com.example.markphone

import android.Manifest
import android.content.Intent
import android.content.pm.PackageManager
import android.os.Build
import android.os.Bundle
import androidx.activity.ComponentActivity
import androidx.activity.compose.setContent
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
    private val permissions = mutableListOf(
        Manifest.permission.RECORD_AUDIO,
        Manifest.permission.CAMERA,
    ).apply {
        if (Build.VERSION.SDK_INT >= 33) add(Manifest.permission.POST_NOTIFICATIONS)
    }

    private val requestPermissions = registerForActivityResult(
        ActivityResultContracts.RequestMultiplePermissions()
    ) { /* статус обновится в сервисе */ }

    override fun onResume() {
        super.onResume()
        if (PendingAction.has(this)) {
            startService(Intent(this, MarkService::class.java).apply {
                action = MarkService.ACTION_FLUSH_PENDING
            })
        }
    }

    override fun onCreate(savedInstanceState: Bundle?) {
        if (intent.getBooleanExtra("auto_open", false) && Build.VERSION.SDK_INT >= 27) {
            setShowWhenLocked(true)
            setTurnScreenOn(true)
        }
        super.onCreate(savedInstanceState)
        val needed = permissions.filter {
            ContextCompat.checkSelfPermission(this, it) != PackageManager.PERMISSION_GRANTED
        }
        if (needed.isNotEmpty()) requestPermissions.launch(needed.toTypedArray())

        if (intent.getBooleanExtra("auto_connect", false)) {
            val prefs = getSharedPreferences("mark", MODE_PRIVATE)
            connect(
                intent.getStringExtra("host") ?: prefs.getString("host", "192.168.31.35")!!,
                intent.getIntExtra("port", prefs.getInt("port", 8765)),
                intent.getStringExtra("token") ?: prefs.getString("token", "mark-2026")!!,
            )
        }

        setContent {
            val listening by MarkState.listening.collectAsState()
            val status by MarkState.status.collectAsState()
            var showSettings by remember { mutableStateOf(false) }
            val uiPrefs = this@MainActivity.getSharedPreferences("mark", MODE_PRIVATE)
            var host by remember {
                mutableStateOf(uiPrefs.getString("host", "192.168.31.35") ?: "192.168.31.35")
            }
            var port by remember {
                mutableStateOf(uiPrefs.getInt("port", 8765).toString())
            }
            var token by remember {
                mutableStateOf(uiPrefs.getString("token", "mark-2026") ?: "mark-2026")
            }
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
                Box(Modifier.fillMaxSize().background(Color(0xFF0B0F17))) {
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
                            Modifier.align(Alignment.Center),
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
                                    .clickable {
                                        startService(
                                            Intent(this@MainActivity, MarkService::class.java).apply {
                                                action = MarkService.ACTION_TALK
                                            }
                                        )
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
                        }
                    } else {
                        Column(
                            Modifier
                                .fillMaxSize()
                                .background(Color(0xFF0B0F17))
                                .padding(24.dp),
                            verticalArrangement = Arrangement.spacedBy(12.dp),
                        ) {
                            Text("Настройки", color = Color.White, fontSize = 20.sp)
                            OutlinedTextField(host, { host = it }, label = { Text("IP ПК") })
                            OutlinedTextField(port, { port = it }, label = { Text("Порт") })
                            OutlinedTextField(token, { token = it }, label = { Text("Токен") })
                            Button(onClick = {
                                connect(host, port.toIntOrNull() ?: 8765, token)
                                showSettings = false
                            }) { Text("Подключиться") }
                            Button(onClick = { showSettings = false }) { Text("Назад") }
                        }
                    }
                }
            }
        }
    }

    private fun connect(host: String, port: Int, token: String) {
        getSharedPreferences("mark", MODE_PRIVATE).edit()
            .putString("host", host)
            .putInt("port", port)
            .putString("token", token)
            .apply()
        startForegroundService(Intent(this, MarkWakeService::class.java))
        MarkState.status.value = "Марк на связи. Скажите «Марк»"
        MarkState.listening.value = true
    }
}
