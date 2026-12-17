package org.webactogram.mobile;

/** Pure JVM contract test for the Android timestamp-only rules (no Android framework or device access). */
public final class ObservationContractTest {
    private static int checks = 0;

    private static void check(boolean condition, String label) {
        if (!condition) throw new AssertionError("FAILED: " + label);
        checks++;
        System.out.println("PASS " + label);
    }

    public static void main(String[] args) {
        long now = 1_800_000_000_000L;
        check(ObservationContract.isValidTimestampMs(now - 1000, now), "past timestamp accepted");
        check(!ObservationContract.isValidTimestampMs(0, now), "zero timestamp rejected");
        check(!ObservationContract.isValidTimestampMs(-5, now), "negative timestamp rejected");
        check(!ObservationContract.isValidTimestampMs(now + ObservationContract.FUTURE_SLACK_MS + 1, now), "far future rejected");
        check(ObservationContract.canEnableWithAttestation("sole_user_v1"), "sole-user attestation version accepted");
        check(!ObservationContract.canEnableWithAttestation(null), "missing attestation rejected");
        check(!ObservationContract.canEnableWithAttestation("shared"), "shared scope rejected for enablement");
        check("enabled".equals(ObservationContract.consentState("enable")), "enable maps to enabled");
        check("paused".equals(ObservationContract.consentState("pause")), "pause maps to paused");
        check("off".equals(ObservationContract.consentState("stop")), "stop maps to off");
        check(ObservationContract.consentState("invalid") == null, "unknown consent action rejected");
        check("webactogram-observations-all.json".equals(ObservationContract.sanitizeExportFilename("webactogram-observations-all.json")), "valid JSON export filename accepted");
        check(ObservationContract.sanitizeExportFilename("../escape.json") == null, "path traversal export filename rejected");
        check(ObservationContract.sanitizeExportFilename("graph.exe") == null, "unsupported export extension rejected");
        check(ObservationContract.sanitizeExportFilename(null) == null, "null export filename rejected");
        check(ObservationContract.csvHeader().equals("device_id,source_id,evidence_kind,timestamp_utc,timestamp_utc_ms,timestamp_utc_us,observed_offset_minutes,cadence_seconds,acquired_utc_ms"), "CSV header is timestamp-only allowlist");
        check("android:usage:user_interaction".equals(ObservationContract.ANDROID_USAGE_SOURCE), "Android source id is stable and package-free");
        System.out.println("CHECKS " + checks);
    }
}
