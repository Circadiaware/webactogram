package org.webactogram.mobile;

import android.app.Activity;
import android.content.Intent;
import android.os.Environment;
import android.provider.Settings;
import android.util.Base64;
import android.webkit.JavascriptInterface;

import org.json.JSONArray;
import org.json.JSONObject;

import java.io.File;
import java.io.FileOutputStream;
import java.nio.charset.StandardCharsets;

/** Versioned JavaScript bridge contract shared with the offline mobile Web UI (no content or app identity crosses). */
public final class NativeBridge {
    private final Activity activity;
    private final AndroidStore store;
    private final MobileLanService lanService;

    public NativeBridge(Activity activity, AndroidStore store) {
        this.activity = activity;
        this.store = store;
        this.lanService = new MobileLanService(store);
    }

    public void shutdown() { lanService.shutdown(); }

    private JSONObject augmentedState() throws Exception {
        return lanService.augmentState(store.dataState(UsageAccessReader.hasUsageAccess(activity)));
    }

    private static String error(String message) {
        try {
            JSONObject o = new JSONObject();
            o.put("__wa_error", message);
            return o.toString();
        } catch (Exception exc) { return "{\"__wa_error\":\"native error\"}"; }
    }

    @JavascriptInterface
    public String getState() {
        try {
            return augmentedState().toString();
        } catch (Exception exc) { return error("state unavailable"); }
    }

    @JavascriptInterface
    public String attestSoleUser() {
        try {
            store.attestSoleUser();
            return augmentedState().toString();
        } catch (Exception exc) { return error("attestation failed"); }
    }

    @JavascriptInterface
    public String setConsent(String sourceId, String action) {
        try {
            store.setConsent(sourceId, action);
            return augmentedState().toString();
        } catch (IllegalStateException exc) {
            return error("sole-user attestation required before enabling a source");
        } catch (IllegalArgumentException exc) {
            return error("unknown source or action");
        } catch (Exception exc) {
            return error("consent update failed");
        }
    }

    @JavascriptInterface
    public String enableLanShare(String host, String ttlSeconds) {
        try {
            return lanService.enableLanShare(host, ttlSeconds).toString();
        } catch (IllegalStateException exc) {
            return error(exc.getMessage() == null ? "sole-user attestation required" : exc.getMessage());
        } catch (IllegalArgumentException exc) {
            return error(exc.getMessage() == null ? "LAN sharing could not be enabled" : exc.getMessage());
        } catch (Exception exc) {
            return error("LAN sharing could not be enabled on a private interface");
        }
    }

    @JavascriptInterface
    public String disableLanShare() {
        try {
            return lanService.disableLanShare().toString();
        } catch (Exception exc) {
            return error("LAN sharing could not be stopped cleanly");
        }
    }

    @JavascriptInterface
    public String createPairInvite() {
        try {
            return lanService.createInvite().toString();
        } catch (IllegalStateException exc) {
            return error(exc.getMessage() == null ? "enable LAN sharing first" : exc.getMessage());
        } catch (Exception exc) {
            return error("local pairing invite could not be created");
        }
    }

    @JavascriptInterface
    public String joinPairInvite(String inviterUrl, String code) {
        try {
            return lanService.joinInvite(inviterUrl, code).toString();
        } catch (IllegalStateException exc) {
            return error(exc.getMessage() == null ? "sole-user attestation or LAN sharing required" : exc.getMessage());
        } catch (IllegalArgumentException exc) {
            return error(exc.getMessage() == null ? "pairing failed" : exc.getMessage());
        } catch (Exception exc) {
            return error("pairing failed or peer unreachable");
        }
    }

    @JavascriptInterface
    public String syncNow(String pairId) {
        try {
            return lanService.syncNow(pairId).toString();
        } catch (IllegalStateException exc) {
            return error(exc.getMessage() == null ? "sole-user attestation required before sync" : exc.getMessage());
        } catch (IllegalArgumentException exc) {
            return error(exc.getMessage() == null ? "unknown paired device" : exc.getMessage());
        } catch (Exception exc) {
            return error("sync request failed");
        }
    }

    @JavascriptInterface
    public String openUsageAccessSettings() {
        try {
            Intent intent = new Intent(Settings.ACTION_USAGE_ACCESS_SETTINGS);
            intent.addFlags(Intent.FLAG_ACTIVITY_NEW_TASK);
            activity.startActivity(intent);
            return "{\"opened\":true}";
        } catch (Exception exc) {
            return error("Usage Access settings are unavailable on this device");
        }
    }

    @JavascriptInterface
    public String refreshSource(String sourceId) {
        if (!ObservationContract.ANDROID_USAGE_SOURCE.equals(sourceId)) {
            return error("unsupported mobile source");
        }
        try {
            JSONObject state = store.dataState(UsageAccessReader.hasUsageAccess(activity));
            boolean enabled = false;
            org.json.JSONArray sources = state.getJSONArray("sources");
            for (int i = 0; i < sources.length(); i++) {
                if (sourceId.equals(sources.getJSONObject(i).getString("source_id"))) {
                    enabled = "enabled".equals(sources.getJSONObject(i).getString("consent"));
                }
            }
            long now = System.currentTimeMillis();
            if (!enabled) {
                JSONObject rejected = new JSONObject();
                rejected.put("status", "consent_required");
                return rejected.toString();
            }
            UsageAccessReader.TimestampQuery query = UsageAccessReader.readUserInteractionTimestamps(activity, now);
            if (!"ok".equals(query.status)) {
                store.updateSourceQuery(sourceId, query.status, query.status, 0, 0, 0L, now, now);
                JSONObject out = new JSONObject();
                out.put("status", query.status);
                out.put("message", query.message == null ? query.status : query.message);
                return out.toString();
            }
            // Only the timestamp list returned by the narrow reader enters the local store.
            AndroidStore.IngestResult ingest = store.ingestUsageTimestamps(sourceId, query.timestamps, now);
            store.updateSourceQuery(sourceId, "ok", null, ingest.inserted, ingest.duplicates, 0L, now, now);
            JSONObject out = new JSONObject();
            out.put("status", "ok");
            out.put("inserted", ingest.inserted);
            out.put("duplicates", ingest.duplicates);
            out.put("invalid", ingest.invalid);
            out.put("query_start_utc_ms", 0L);
            out.put("query_end_utc_ms", now);
            out.put("coverage_note", "Queried all history the OS retains; older periods are unavailable, not quiet.");
            return out.toString();
        } catch (Exception exc) {
            return error("Usage Access query failed");
        }
    }

    @JavascriptInterface
    public String recordInAppTimestamp() {
        return "{\"status\":\"unsupported\"}";
    }

    @JavascriptInterface
    public String getObservationsBetween(String startMs, String endMs) {
        try {
            long start = Long.parseLong(startMs);
            long end = Long.parseLong(endMs);
            if (end <= start) return "[]";
            return store.observationsBetween(start, end).toString();
        } catch (Exception exc) { return error("observation range unavailable"); }
    }

    @JavascriptInterface
    public String exportObservations(String format) {
        try {
            if ("json".equals(format)) return store.exportJson();
            if ("csv".equals(format)) return store.exportCsv();
            return "";
        } catch (Exception exc) { return ""; }
    }

    private File exportDirectory() {
        File base = activity.getExternalFilesDir(Environment.DIRECTORY_DOCUMENTS);
        if (base == null) base = new File(activity.getFilesDir(), "documents");
        File dir = new File(base, "WebActogram");
        if (!dir.exists()) dir.mkdirs();
        return dir;
    }

    @JavascriptInterface
    public String saveExport(String filename, String content, boolean base64) {
        String safeName = ObservationContract.sanitizeExportFilename(filename);
        if (safeName == null) return error("invalid export filename");
        if (content == null || content.length() > 50 * 1024 * 1024) return error("export content invalid or too large");
        try {
            byte[] bytes;
            if (base64) {
                bytes = Base64.decode(content, Base64.DEFAULT);
            } else {
                bytes = content.getBytes(StandardCharsets.UTF_8);
            }
            File dir = exportDirectory();
            File tmp = new File(dir, safeName + ".tmp");
            File target = new File(dir, safeName);
            FileOutputStream out = new FileOutputStream(tmp);
            try {
                out.write(bytes);
                out.flush();
                out.getFD().sync();
            } finally { out.close(); }
            if (target.exists() && !target.delete()) return error("could not replace prior export");
            if (!tmp.renameTo(target)) return error("could not finalize export");
            JSONObject result = new JSONObject();
            result.put("saved", true);
            result.put("filename", safeName);
            result.put("location", "app documents/WebActogram");
            result.put("bytes", bytes.length);
            return result.toString();
        } catch (Exception exc) {
            return error("export could not be saved");
        }
    }
}
