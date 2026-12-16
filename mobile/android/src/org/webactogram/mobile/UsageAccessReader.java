package org.webactogram.mobile;

import android.app.AppOpsManager;
import android.app.usage.UsageEvents;
import android.app.usage.UsageStatsManager;
import android.content.Context;
import android.os.Build;
import android.os.Process;

import java.util.ArrayList;
import java.util.List;

/**
 * Narrow timestamp-only projection over Android Usage Access.
 * Only USER_INTERACTION event timestamps are extracted; package names, class names, extras and
 * every other UsageEvents field are never read, returned, logged, stored, passed to JavaScript or exported.
 */
public final class UsageAccessReader {
    private UsageAccessReader() {}

    public static boolean hasUsageAccess(Context context) {
        AppOpsManager appOps = (AppOpsManager) context.getSystemService(Context.APP_OPS_SERVICE);
        if (appOps == null) return false;
        int mode;
        if (Build.VERSION.SDK_INT >= 29) {
            mode = appOps.unsafeCheckOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.getPackageName());
        } else {
            mode = appOps.checkOpNoThrow(AppOpsManager.OPSTR_GET_USAGE_STATS, Process.myUid(), context.getPackageName());
        }
        return mode == AppOpsManager.MODE_ALLOWED;
    }

    public static final class TimestampQuery {
        public String status;
        public List<Long> timestamps = new ArrayList<>();
        public String message;
    }

    public static TimestampQuery readUserInteractionTimestamps(Context context, long nowMs) {
        TimestampQuery result = new TimestampQuery();
        if (Build.VERSION.SDK_INT < 28) {
            result.status = "unsupported";
            result.message = "Android 9 or newer is required for USER_INTERACTION events.";
            return result;
        }
        if (!hasUsageAccess(context)) {
            result.status = "usage_access_required";
            result.message = "Usage Access is not granted. Open Android Settings from the source card to grant it explicitly.";
            return result;
        }
        try {
            UsageStatsManager manager = (UsageStatsManager) context.getSystemService(Context.USAGE_STATS_SERVICE);
            if (manager == null) {
                result.status = "source_error";
                result.message = "UsageStatsManager is unavailable on this device.";
                return result;
            }
            // Query all history the OS will return from epoch to now; never impose a 28-day recording cutoff.
            UsageEvents events = manager.queryEvents(0L, nowMs);
            if (events == null) {
                result.status = "access_denied";
                result.message = "The OS returned no UsageEvents access; usable history is not available.";
                return result;
            }
            while (events.hasNextEvent()) {
                UsageEvents.Event event = new UsageEvents.Event();
                events.getNextEvent(event);
                if (event.getEventType() == UsageEvents.Event.USER_INTERACTION) {
                    result.timestamps.add(event.getTimeStamp());
                }
            }
            result.status = "ok";
            return result;
        } catch (SecurityException exc) {
            result.status = "access_denied";
            result.message = "Usage Access permission was denied.";
            return result;
        } catch (RuntimeException exc) {
            result.status = "source_error";
            result.message = "UsageEvents query failed: " + exc.getClass().getSimpleName();
            return result;
        }
    }
}
