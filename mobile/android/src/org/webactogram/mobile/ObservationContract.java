package org.webactogram.mobile;

/** Pure timestamp-only contract rules shared by the Android native bridge and JVM tests. */
public final class ObservationContract {
    public static final String ATTESTATION_VERSION = "sole_user_v1";
    public static final String ANDROID_USAGE_SOURCE = "android:usage:user_interaction";
    public static final String IN_APP_SOURCE = "ios:in_app:foreground";
    public static final String EVIDENCE_INDIRECT = "indirect_history";
    public static final String EVIDENCE_DIRECT = "direct_input";
    public static final long FUTURE_SLACK_MS = 86400000L;

    private ObservationContract() {}

    public static boolean isValidTimestampMs(long timestampMs, long nowMs) {
        return timestampMs > 0L && timestampMs <= nowMs + FUTURE_SLACK_MS;
    }

    public static boolean canEnableWithAttestation(String attestationVersion) {
        return ATTESTATION_VERSION.equals(attestationVersion);
    }

    public static String consentState(String action) {
        if ("enable".equals(action) || "enabled".equals(action)) return "enabled";
        if ("pause".equals(action) || "paused".equals(action)) return "paused";
        if ("stop".equals(action) || "off".equals(action)) return "off";
        return null;
    }

    public static String sanitizeExportFilename(String filename) {
        if (filename == null) return null;
        String trimmed = filename.trim();
        if (trimmed.length() == 0 || trimmed.length() > 96) return null;
        if (trimmed.contains("..") || trimmed.contains("/") || trimmed.contains("\\")) return null;
        if (!trimmed.matches("[A-Za-z0-9._-]+")) return null;
        String lower = trimmed.toLowerCase();
        if (!(lower.endsWith(".json") || lower.endsWith(".csv") || lower.endsWith(".svg") || lower.endsWith(".png"))) return null;
        return trimmed;
    }

    public static String csvHeader() {
        return "device_id,source_id,evidence_kind,timestamp_utc,timestamp_utc_ms,timestamp_utc_us,observed_offset_minutes,cadence_seconds,acquired_utc_ms";
    }
}
