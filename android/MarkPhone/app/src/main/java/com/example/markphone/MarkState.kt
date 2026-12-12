package com.example.markphone

import kotlinx.coroutines.flow.MutableStateFlow

object MarkState {
    val listening = MutableStateFlow(false)
    val status = MutableStateFlow("Не подключён")
    val transcript = MutableStateFlow("")
    val answer = MutableStateFlow("")
}
