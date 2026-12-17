package org.webactogram.mobile;

/** Pure-JVM rules shared by Android LAN/sync and focused contract tests. */
public final class SyncRules {
    public static final long REQUEST_SKEW_US = 300_000_000L;
    public static final long FUTURE_SLACK_US = 86_400_000_000L;
    public static final int MAX_PREAUTH_CONNECTIONS = 16;

    public enum LiveRunMerge { INSERT, EXTEND, DUPLICATE, CONFLICT }

    private SyncRules() {}

    /** Overflow-safe freshness bound: compile-time bounds derived from now, never subtract crafted peer timestamps. */
    public static boolean isFreshRequestTimestamp(long timestampUs, long nowUs) {
        long min = nowUs > REQUEST_SKEW_US ? nowUs - REQUEST_SKEW_US : Long.MIN_VALUE;
        long max = nowUs < Long.MAX_VALUE - REQUEST_SKEW_US ? nowUs + REQUEST_SKEW_US : Long.MAX_VALUE;
        return timestampUs >= min && timestampUs <= max;
    }

    public static boolean isValidUtcTimestampUs(long timestampUs, long nowUs) {
        if (timestampUs <= 0) return false;
        long max = nowUs > Long.MAX_VALUE - FUTURE_SLACK_US ? Long.MAX_VALUE : nowUs + FUTURE_SLACK_US;
        return timestampUs <= max;
    }

    public static boolean isValidRequestId(String requestId) {
        if (requestId == null || requestId.length() < 16 || requestId.length() > 64) return false;
        for (int i = 0; i < requestId.length(); i++) {
            char ch = requestId.charAt(i);
            if (!((ch >= '0' && ch <= '9') || (ch >= 'a' && ch <= 'f'))) return false;
        }
        return true;
    }

    public static boolean isValidOffset(long minutes) { return minutes >= -720L && minutes <= 840L; }
    public static boolean isValidCadence(long seconds) { return seconds >= 1L && seconds <= 3600L; }
    public static boolean isValidEvidenceKind(String kind) { return "indirect_history".equals(kind) || "direct_input".equals(kind); }
    public static boolean isValidLiveState(String state) { return "direct_input".equals(state) || "monitored_quiet".equals(state) || "unavailable".equals(state); }
    public static boolean isValidTickCount(long ticks) { return ticks >= 1L && ticks <= 1_000_000L; }

    /** Strict canonical dotted-quad private/link-local validation; rejects signs, spaces and leading zeros. */
    public static String canonicalPrivateIpv4(String host) {
        if (host == null) return null;
        String[] parts = host.split("\\.", -1);
        if (parts.length != 4) return null;
        int[] octets = new int[4];
        for (int i = 0; i < 4; i++) {
            String part = parts[i];
            if (part.length() == 0 || part.length() > 3) return null;
            if (part.length() > 1 && part.charAt(0) == '0') return null;
            for (int j = 0; j < part.length(); j++) {
                char ch = part.charAt(j);
                if (ch < '0' || ch > '9') return null;
            }
            octets[i] = Integer.parseInt(part);
            if (octets[i] > 255) return null;
        }
        boolean privateAddress = octets[0] == 10
                || (octets[0] == 172 && octets[1] >= 16 && octets[1] <= 31)
                || (octets[0] == 192 && octets[1] == 168)
                || (octets[0] == 169 && octets[1] == 254);
        if (!privateAddress) return null;
        return octets[0] + "." + octets[1] + "." + octets[2] + "." + octets[3];
    }

    public static boolean isPrivateOrLinkLocalIpv4(String host) { return canonicalPrivateIpv4(host) != null; }

    public static String uiSourceKey(String deviceId, String sourceId, String localDeviceId) {
        return localDeviceId.equals(deviceId) ? sourceId : "synced:" + sourceId + "@" + deviceId;
    }

    public static LiveRunMerge decideLiveRunMerge(boolean exists, String existingState, long existingCadence, long existingWindow,
            boolean existingOffsetNull, long existingOffset, long existingTicks, String incomingState, long incomingCadence,
            long incomingWindow, boolean incomingOffsetNull, long incomingOffset, long incomingTicks) {
        if (!exists) return LiveRunMerge.INSERT;
        boolean immutableSame = existingState.equals(incomingState)
                && existingCadence == incomingCadence && existingWindow == incomingWindow
                && existingOffsetNull == incomingOffsetNull
                && (existingOffsetNull || existingOffset == incomingOffset);
        if (!immutableSame) return LiveRunMerge.CONFLICT;
        return incomingTicks > existingTicks ? LiveRunMerge.EXTEND : LiveRunMerge.DUPLICATE;
    }
}
