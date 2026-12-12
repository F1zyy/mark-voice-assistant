package com.example.markphone

object WakeMatcher {
    private val variants = listOf("марк", "мак", "марку", "марка", "марко", "марки", "мрак")

    fun isWake(text: String): Boolean {
        val low = text.lowercase()
        if (variants.any { low.contains(it) }) return true
        return low.split(Regex("[^a-zа-яё]+"))
            .filter { it.length >= 3 }
            .any { editDistance(it, "марк") <= 1 }
    }

    private fun editDistance(a: String, b: String): Int {
        val prev = IntArray(b.length + 1) { it }
        val curr = IntArray(b.length + 1)
        for (i in a.indices) {
            curr[0] = i + 1
            for (j in b.indices) {
                curr[j + 1] = minOf(
                    curr[j] + 1,
                    prev[j + 1] + 1,
                    prev[j] + if (a[i] == b[j]) 0 else 1,
                )
            }
            for (j in 0..b.length) prev[j] = curr[j]
        }
        return prev[b.length]
    }
}
