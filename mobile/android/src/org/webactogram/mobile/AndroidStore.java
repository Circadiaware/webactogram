package org.webactogram.mobile;

import android.content.ContentValues;
import android.content.Context;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.database.sqlite.SQLiteOpenHelper;

import org.json.JSONArray;
import org.json.JSONObject;

import java.security.SecureRandom;
import java.text.SimpleDateFormat;
import java.util.ArrayList;
import java.util.Date;
import java.util.HashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TimeZone;

/** Local on-device SQLite store: allowlisted timestamps only, immutable observations, attestation and consent. */
public class AndroidStore extends SQLiteOpenHelper {
    private static final String DB_NAME = "actogram-mobile.db";
    private static final int DB_VERSION = 1;
    private final Context appContext;

    public AndroidStore(Context context) {
        super(context.getApplicationContext(), DB_NAME, null, DB_VERSION);
        this.appContext = context.getApplicationContext();
        seedSource();
    }

    @Override
    public void onCreate(SQLiteDatabase db) {
        db.execSQL("CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT NOT NULL)");
        db.execSQL("CREATE TABLE sources ("
                + "source_id TEXT PRIMARY KEY, label TEXT NOT NULL, family TEXT NOT NULL, evidence_kind TEXT NOT NULL, "
                + "capability_note TEXT NOT NULL, consent TEXT NOT NULL DEFAULT 'off', status TEXT NOT NULL DEFAULT 'not_collected', "
                + "error_code TEXT, last_queried_utc_ms INTEGER, last_inserted INTEGER NOT NULL DEFAULT 0, "
                + "last_duplicates INTEGER NOT NULL DEFAULT 0, coverage_start_utc_ms INTEGER, coverage_end_utc_ms INTEGER)");
        db.execSQL("CREATE TABLE observations ("
                + "device_id TEXT NOT NULL, source_id TEXT NOT NULL, evidence_kind TEXT NOT NULL, "
                + "timestamp_utc_ms INTEGER NOT NULL, observed_offset_minutes INTEGER, cadence_seconds INTEGER, "
                + "acquired_utc_ms INTEGER NOT NULL, PRIMARY KEY (device_id, source_id, evidence_kind, timestamp_utc_ms)) WITHOUT ROWID");
        db.execSQL("CREATE INDEX idx_observations_time ON observations(timestamp_utc_ms)");
        db.execSQL("CREATE TRIGGER observations_no_update BEFORE UPDATE ON observations BEGIN SELECT RAISE(ABORT, 'observations are immutable'); END");
        db.execSQL("CREATE TRIGGER observations_no_delete BEFORE DELETE ON observations BEGIN SELECT RAISE(ABORT, 'observations are immutable'); END");
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        // Version 1 is the initial mobile schema; future migrations must append without deleting history.
    }

    private String ensureMeta(SQLiteDatabase db, String key, String generator) {
        Cursor c = db.rawQuery("SELECT value FROM meta WHERE key=?", new String[]{key});
        String value = null;
        try {
            if (c.moveToFirst()) value = c.getString(0);
        } finally { c.close(); }
        if (value == null) {
            value = generator;
            ContentValues cv = new ContentValues();
            cv.put("key", key); cv.put("value", value);
            db.insertWithOnConflict("meta", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
        }
        return value;
    }

    private void seedSource() {
        SQLiteDatabase db = getWritableDatabase();
        ensureMeta(db, "device_id", "dev_" + randomHex(8));
        ContentValues cv = new ContentValues();
        cv.put("source_id", ObservationContract.ANDROID_USAGE_SOURCE);
        cv.put("label", "Android Usage Access - USER_INTERACTION (sparse indirect)");
        cv.put("family", "android_usage");
        cv.put("evidence_kind", ObservationContract.EVIDENCE_INDIRECT);
        cv.put("capability_note", "Optional Usage Access queries Android UsageEvents.Event.USER_INTERACTION timestamps only. Sparse indirect history proxy, never monitored quiet or guaranteed human input; OS retains only recent events. Package/class names and extras are projected away before storage. Foreground query only; no background service.");
        db.insertWithOnConflict("sources", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
    }

    private static String randomHex(int bytes) {
        byte[] data = new byte[bytes];
        new SecureRandom().nextBytes(data);
        StringBuilder sb = new StringBuilder();
        for (byte b : data) sb.append(String.format(Locale.US, "%02x", b & 0xff));
        return sb.toString();
    }

    public String deviceId() {
        return ensureMeta(getWritableDatabase(), "device_id", "dev_" + randomHex(8));
    }

    private String getMeta(String key) {
        Cursor c = getReadableDatabase().rawQuery("SELECT value FROM meta WHERE key=?", new String[]{key});
        try { return c.moveToFirst() ? c.getString(0) : null; } finally { c.close(); }
    }

    private void setMeta(String key, String value) {
        ContentValues cv = new ContentValues(); cv.put("key", key); cv.put("value", value);
        getWritableDatabase().insertWithOnConflict("meta", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
    }

    public boolean isAttested() {
        return ObservationContract.canEnableWithAttestation(getMeta("sole_user_attestation"));
    }

    public void attestSoleUser() {
        long now = System.currentTimeMillis();
        setMeta("sole_user_attestation", ObservationContract.ATTESTATION_VERSION);
        setMeta("sole_user_attested_at_utc_ms", String.valueOf(now));
    }

    public void setConsent(String sourceId, String action) {
        String consent = ObservationContract.consentState(action);
        if (consent == null) throw new IllegalArgumentException("unsupported consent action");
        if ("enabled".equals(consent) && !isAttested()) throw new IllegalStateException("sole-user attestation required before enabling a source");
        SQLiteDatabase db = getWritableDatabase();
        Cursor c = db.rawQuery("SELECT 1 FROM sources WHERE source_id=?", new String[]{sourceId});
        boolean exists;
        try { exists = c.moveToFirst(); } finally { c.close(); }
        if (!exists) throw new IllegalArgumentException("unknown source");
        ContentValues cv = new ContentValues(); cv.put("consent", consent);
        db.update("sources", cv, "source_id=?", new String[]{sourceId});
    }

    public static final class IngestResult {
        public int inserted;
        public int duplicates;
        public int invalid;
    }

    public IngestResult ingestUsageTimestamps(String sourceId, List<Long> rawTimestamps, long acquiredMs) {
        Set<Long> distinct = new HashSet<>();
        IngestResult result = new IngestResult();
        for (Long value : rawTimestamps) {
            if (value == null || !ObservationContract.isValidTimestampMs(value, acquiredMs)) { result.invalid++; continue; }
            if (!distinct.add(value)) { result.duplicates++; continue; }
        }
        List<Long> sorted = new ArrayList<>(distinct);
        java.util.Collections.sort(sorted);
        SQLiteDatabase db = getWritableDatabase();
        String device = deviceId();
        db.beginTransaction();
        try {
            for (Long ts : sorted) {
                ContentValues cv = new ContentValues();
                cv.put("device_id", device);
                cv.put("source_id", sourceId);
                cv.put("evidence_kind", ObservationContract.EVIDENCE_INDIRECT);
                cv.put("timestamp_utc_ms", ts);
                cv.putNull("observed_offset_minutes");
                cv.putNull("cadence_seconds");
                cv.put("acquired_utc_ms", acquiredMs);
                long rowId = db.insertWithOnConflict("observations", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
                if (rowId == -1L) result.duplicates++; else result.inserted++;
            }
            db.setTransactionSuccessful();
        } finally { db.endTransaction(); }
        return result;
    }

    public void updateSourceQuery(String sourceId, String status, String errorCode, int inserted, int duplicates,
                                  long queryStartMs, long queryEndMs, long nowMs) {
        ContentValues cv = new ContentValues();
        cv.put("status", status);
        if (errorCode == null) cv.putNull("error_code"); else cv.put("error_code", errorCode);
        cv.put("last_queried_utc_ms", nowMs);
        cv.put("last_inserted", inserted);
        cv.put("last_duplicates", duplicates);
        cv.put("coverage_start_utc_ms", queryStartMs);
        cv.put("coverage_end_utc_ms", queryEndMs);
        getWritableDatabase().update("sources", cv, "source_id=?", new String[]{sourceId});
    }

    public static String isoUtc(long ms) {
        SimpleDateFormat f = new SimpleDateFormat("yyyy-MM-dd'T'HH:mm:ss.SSS'Z'", Locale.US);
        f.setTimeZone(TimeZone.getTimeZone("UTC"));
        return f.format(new Date(ms));
    }

    public JSONObject dataState(boolean usageGranted) throws Exception {
        SQLiteDatabase db = getReadableDatabase();
        JSONObject root = new JSONObject();
        root.put("platform", "android");
        root.put("edition", BuildConfig.EDITION);
        root.put("device_id", deviceId());
        root.put("server_time_utc_ms", System.currentTimeMillis());
        JSONObject attestation = new JSONObject();
        boolean attested = isAttested();
        attestation.put("attested", attested);
        attestation.put("version", attested ? ObservationContract.ATTESTATION_VERSION : JSONObject.NULL);
        String attAt = getMeta("sole_user_attested_at_utc_ms");
        attestation.put("attested_at_utc_ms", attAt != null ? Long.parseLong(attAt) : JSONObject.NULL);
        root.put("attestation", attestation);
        JSONArray sources = new JSONArray();
        Cursor c = db.rawQuery("SELECT s.source_id, s.label, s.family, s.evidence_kind, s.capability_note, s.consent, s.status, s.error_code, "
                + "s.last_queried_utc_ms, s.coverage_start_utc_ms, s.coverage_end_utc_ms, "
                + "(SELECT COUNT(*) FROM observations o WHERE o.source_id=s.source_id), "
                + "(SELECT MIN(timestamp_utc_ms) FROM observations o WHERE o.source_id=s.source_id), "
                + "(SELECT MAX(timestamp_utc_ms) FROM observations o WHERE o.source_id=s.source_id) "
                + "FROM sources s ORDER BY s.source_id", null);
        try {
            while (c.moveToNext()) {
                JSONObject src = new JSONObject();
                src.put("source_id", c.getString(0));
                src.put("label", c.getString(1));
                src.put("family", c.getString(2));
                src.put("evidence_kind", c.getString(3));
                src.put("capability_note", c.getString(4));
                src.put("consent", c.getString(5));
                src.put("status", c.getString(6));
                src.put("error_code", c.isNull(7) ? JSONObject.NULL : c.getString(7));
                src.put("last_queried_utc_ms", c.isNull(8) ? JSONObject.NULL : c.getLong(8));
                src.put("coverage_start_utc_ms", c.isNull(9) ? JSONObject.NULL : c.getLong(9));
                src.put("coverage_end_utc_ms", c.isNull(10) ? JSONObject.NULL : c.getLong(10));
                src.put("observation_count", c.getLong(11));
                src.put("first_timestamp_utc_ms", c.isNull(12) ? JSONObject.NULL : c.getLong(12));
                src.put("last_timestamp_utc_ms", c.isNull(13) ? JSONObject.NULL : c.getLong(13));
                sources.put(src);
            }
        } finally { c.close(); }
        root.put("sources", sources);
        JSONObject history = new JSONObject();
        Cursor h = db.rawQuery("SELECT COUNT(*), MIN(timestamp_utc_ms), MAX(timestamp_utc_ms) FROM observations", null);
        try {
            h.moveToFirst();
            history.put("observation_count", h.getLong(0));
            history.put("first_timestamp_utc_ms", h.isNull(1) ? JSONObject.NULL : h.getLong(1));
            history.put("last_timestamp_utc_ms", h.isNull(2) ? JSONObject.NULL : h.getLong(2));
        } finally { h.close(); }
        root.put("history", history);
        JSONObject usage = new JSONObject();
        usage.put("granted", usageGranted);
        usage.put("source_id", ObservationContract.ANDROID_USAGE_SOURCE);
        usage.put("query_window_policy", "epoch_to_now_available_os_retention_no_28_day_cutoff");
        root.put("usageAccess", usage);
        JSONObject caps = new JSONObject();
        caps.put("usageAccess", true);
        caps.put("deviceWideHistory", "indirect_sparse_user_interaction_if_granted");
        caps.put("backgroundCollection", false);
        caps.put("monitoredQuiet", false);
        caps.put("lanSync", false);
        root.put("capabilities", caps);
        return root;
    }

    public JSONArray observationsBetween(long startMs, long endMs) throws Exception {
        JSONArray arr = new JSONArray();
        SQLiteDatabase db = getReadableDatabase();
        Cursor c = db.rawQuery("SELECT device_id, source_id, evidence_kind, timestamp_utc_ms, observed_offset_minutes, cadence_seconds, acquired_utc_ms "
                + "FROM observations WHERE timestamp_utc_ms>=? AND timestamp_utc_ms<? ORDER BY timestamp_utc_ms ASC, source_id ASC", new String[]{String.valueOf(startMs), String.valueOf(endMs)});
        try {
            while (c.moveToNext()) {
                JSONObject o = new JSONObject();
                o.put("device_id", c.getString(0));
                o.put("source_id", c.getString(1));
                o.put("evidence_kind", c.getString(2));
                o.put("timestamp_utc_ms", c.getLong(3));
                o.put("observed_offset_minutes", c.isNull(4) ? JSONObject.NULL : c.getInt(4));
                o.put("cadence_seconds", c.isNull(5) ? JSONObject.NULL : c.getInt(5));
                o.put("acquired_utc_ms", c.getLong(6));
                arr.put(o);
            }
        } finally { c.close(); }
        return arr;
    }

    private JSONArray allObservations() throws Exception {
        JSONArray arr = new JSONArray();
        SQLiteDatabase db = getReadableDatabase();
        Cursor c = db.rawQuery("SELECT device_id, source_id, evidence_kind, timestamp_utc_ms, observed_offset_minutes, cadence_seconds, acquired_utc_ms "
                + "FROM observations ORDER BY timestamp_utc_ms ASC, source_id ASC", null);
        try {
            while (c.moveToNext()) {
                JSONObject o = new JSONObject();
                o.put("device_id", c.getString(0));
                o.put("source_id", c.getString(1));
                o.put("evidence_kind", c.getString(2));
                o.put("timestamp_utc_ms", c.getLong(3));
                o.put("observed_offset_minutes", c.isNull(4) ? JSONObject.NULL : c.getInt(4));
                o.put("cadence_seconds", c.isNull(5) ? JSONObject.NULL : c.getInt(5));
                o.put("acquired_utc_ms", c.getLong(6));
                o.put("timestamp_utc", isoUtc(c.getLong(3)));
                arr.put(o);
            }
        } finally { c.close(); }
        return arr;
    }

    public String exportJson() throws Exception {
        SQLiteDatabase db = getReadableDatabase();
        JSONObject root = new JSONObject();
        root.put("schema", "webactogram.digital.observations.v1");
        root.put("schema_version", "mobile-1");
        root.put("generated_at_utc_ms", System.currentTimeMillis());
        root.put("device_id", deviceId());
        root.put("platform", "android");
        root.put("edition", BuildConfig.EDITION);
        root.put("scope", "all_stored_observations");
        JSONArray sources = new JSONArray();
        Cursor c = db.rawQuery("SELECT source_id, label, family, evidence_kind, consent, coverage_start_utc_ms, coverage_end_utc_ms, last_queried_utc_ms FROM sources ORDER BY source_id", null);
        try {
            while (c.moveToNext()) {
                JSONObject s = new JSONObject();
                s.put("source_id", c.getString(0));
                s.put("label", c.getString(1));
                s.put("family", c.getString(2));
                s.put("evidence_kind", c.getString(3));
                s.put("consent", c.getString(4));
                s.put("coverage_start_utc_ms", c.isNull(5) ? JSONObject.NULL : c.getLong(5));
                s.put("coverage_end_utc_ms", c.isNull(6) ? JSONObject.NULL : c.getLong(6));
                s.put("last_queried_utc_ms", c.isNull(7) ? JSONObject.NULL : c.getLong(7));
                sources.put(s);
            }
        } finally { c.close(); }
        root.put("sources", sources);
        root.put("observations", allObservations());
        root.put("live_runs", new JSONArray());
        return root.toString(2);
    }

    public String exportCsv() throws Exception {
        StringBuilder sb = new StringBuilder();
        sb.append(ObservationContract.csvHeader()).append("\n");
        SQLiteDatabase db = getReadableDatabase();
        Cursor c = db.rawQuery("SELECT device_id, source_id, evidence_kind, timestamp_utc_ms, observed_offset_minutes, cadence_seconds, acquired_utc_ms FROM observations ORDER BY timestamp_utc_ms ASC, source_id ASC", null);
        try {
            while (c.moveToNext()) {
                sb.append(csvField(c.getString(0))).append(',');
                sb.append(csvField(c.getString(1))).append(',');
                sb.append(csvField(c.getString(2))).append(',');
                sb.append(csvField(isoUtc(c.getLong(3)))).append(',');
                sb.append(c.getLong(3)).append(',');
                sb.append(c.isNull(4) ? "" : String.valueOf(c.getInt(4))).append(',');
                sb.append(c.isNull(5) ? "" : String.valueOf(c.getInt(5))).append(',');
                sb.append(c.getLong(6)).append('\n');
            }
        } finally { c.close(); }
        return sb.toString();
    }

    private static String csvField(String value) {
        if (value == null) return "";
        if (value.contains(",") || value.contains("\"") || value.contains("\n") || value.contains("\r")) {
            return "\"" + value.replace("\"", "\"\"") + "\"";
        }
        return value;
    }
}
