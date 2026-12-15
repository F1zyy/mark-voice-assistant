package com.example.markphone

/** Only complete wake tokens count. «Маркет», «макет» and «парк» are not wake words. */
object WakeMatcher {
    private val wake = Regex(
        """(?<![\p{L}\p{N}_])(?:марк|мак|марку|марка|марко|марки|мрак)(?![\p{L}\p{N}_])""",
        RegexOption.IGNORE_CASE,
    )

    fun isWake(text: String): Boolean = wake.containsMatchIn(text)

    fun commandAfterWake(text: String): String {
        val match = wake.find(text) ?: return ""
        return text.substring(match.range.last + 1).trimStart(' ', ',', '!', '.', '?', ':', '-')
    }
}
