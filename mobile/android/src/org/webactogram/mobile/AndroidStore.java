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
import java.util.Iterator;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TimeZone;

/** Local on-device SQLite store: allowlisted timestamps only, immutable observations, attestation and consent. */
public class AndroidStore extends SQLiteOpenHelper {
    private static final String DB_NAME = "actogram-mobile.db";
    private static final int DB_VERSION = 3;
    private static final int SYNC_PAGE_OBSERVATIONS = 1500;
    private static final int SYNC_PAGE_LIVE_RUNS = 1000;
    private static final long SEEN_REQUEST_RETENTION_US = 7200L * 1_000_000L;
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
        createSyncSchema(db);
    }

    @Override
    public void onUpgrade(SQLiteDatabase db, int oldVersion, int newVersion) {
        // Append-only migration: existing observations and source history are never deleted or rewritten.
        if (oldVersion < 3) createSyncSchema(db);
    }

    private void createSyncSchema(SQLiteDatabase db) {
        ensureMeta(db, "device_id", "dev_" + randomHex(8));
        db.execSQL("CREATE TABLE IF NOT EXISTS live_runs ("
                + "device_id TEXT NOT NULL, source_id TEXT NOT NULL, state TEXT NOT NULL, "
                + "cadence_seconds INTEGER NOT NULL, window_seconds INTEGER NOT NULL, observed_offset_minutes INTEGER, "
                + "start_utc_us INTEGER NOT NULL, tick_count INTEGER NOT NULL, acquired_utc_us INTEGER NOT NULL, "
                + "PRIMARY KEY (device_id, source_id, start_utc_us)) WITHOUT ROWID");
        db.execSQL("CREATE INDEX IF NOT EXISTS idx_live_runs_source_time ON live_runs(source_id, start_utc_us)");
        db.execSQL("CREATE TABLE IF NOT EXISTS pairs ("
                + "pair_id TEXT PRIMARY KEY, peer_device_id TEXT NOT NULL, peer_base_url TEXT NOT NULL, "
                + "peer_label TEXT NOT NULL, pair_token TEXT NOT NULL, created_utc_us INTEGER NOT NULL, "
                + "last_sync_utc_us INTEGER, last_sync_status TEXT, last_imported INTEGER NOT NULL DEFAULT 0, "
                + "last_exported INTEGER NOT NULL DEFAULT 0)");
        db.execSQL("CREATE TABLE IF NOT EXISTS invites ("
                + "code_hash TEXT PRIMARY KEY, expires_utc_us INTEGER NOT NULL, used INTEGER NOT NULL DEFAULT 0, "
                + "created_utc_us INTEGER NOT NULL)");
        db.execSQL("CREATE TABLE IF NOT EXISTS seen_requests ("
                + "pair_id TEXT NOT NULL, request_id TEXT NOT NULL, seen_utc_us INTEGER NOT NULL, "
                + "PRIMARY KEY (pair_id, request_id)) WITHOUT ROWID");
        db.execSQL("CREATE TABLE IF NOT EXISTS synced_observations ("
                + "device_id TEXT NOT NULL, source_id TEXT NOT NULL, evidence_kind TEXT NOT NULL, "
                + "timestamp_utc_us INTEGER NOT NULL, observed_offset_minutes INTEGER, cadence_seconds INTEGER, "
                + "acquired_utc_us INTEGER NOT NULL, PRIMARY KEY (device_id, source_id, evidence_kind, timestamp_utc_us)) WITHOUT ROWID");
        db.execSQL("CREATE INDEX IF NOT EXISTS idx_synced_observations_us ON synced_observations(timestamp_utc_us)");
        db.execSQL("CREATE TRIGGER IF NOT EXISTS synced_observations_no_update BEFORE UPDATE ON synced_observations BEGIN SELECT RAISE(ABORT, 'observations are immutable'); END");
        db.execSQL("CREATE TRIGGER IF NOT EXISTS synced_observations_no_delete BEFORE DELETE ON synced_observations BEGIN SELECT RAISE(ABORT, 'observations are immutable'); END");
        db.execSQL("INSERT OR IGNORE INTO synced_observations (device_id, source_id, evidence_kind, timestamp_utc_us, observed_offset_minutes, cadence_seconds, acquired_utc_us) "
                + "SELECT device_id, source_id, evidence_kind, timestamp_utc_ms * 1000, observed_offset_minutes, cadence_seconds, acquired_utc_ms * 1000 FROM observations "
                + "WHERE device_id != COALESCE((SELECT value FROM meta WHERE key='device_id'), '')");
        db.execSQL("DROP VIEW IF EXISTS all_observations");
        db.execSQL("CREATE VIEW all_observations AS "
                + "SELECT device_id, source_id, evidence_kind, timestamp_utc_ms, timestamp_utc_ms * 1000 AS timestamp_utc_us, "
                + "observed_offset_minutes, cadence_seconds, acquired_utc_ms, acquired_utc_ms * 1000 AS acquired_utc_us FROM observations "
                + "WHERE device_id = COALESCE((SELECT value FROM meta WHERE key='device_id'), '') "
                + "UNION ALL "
                + "SELECT device_id, source_id, evidence_kind, timestamp_utc_us / 1000 AS timestamp_utc_ms, timestamp_utc_us, "
                + "observed_offset_minutes, cadence_seconds, acquired_utc_us / 1000 AS acquired_utc_ms, acquired_utc_us FROM synced_observations");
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
        Cursor c = db.rawQuery("SELECT consent FROM sources WHERE source_id=?", new String[]{sourceId});
        boolean exists;
        String existingConsent = null;
        try {
            exists = c.moveToFirst();
            if (exists) existingConsent = c.getString(0);
        } finally { c.close(); }
        if (!exists) throw new IllegalArgumentException("unknown source");
        if ("synced".equals(existingConsent)) throw new IllegalArgumentException("synced source is read-only");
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

    public static String uiSourceKey(String deviceId, String sourceId, String localDeviceId) {
        return SyncRules.uiSourceKey(deviceId, sourceId, localDeviceId);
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
        String localDevice = deviceId();
        Set<String> seenUiSources = new HashSet<>();
        Cursor c = db.rawQuery("SELECT s.source_id, s.label, s.family, s.evidence_kind, s.capability_note, s.consent, s.status, s.error_code, "
                + "s.last_queried_utc_ms, s.coverage_start_utc_ms, s.coverage_end_utc_ms, "
                + "(SELECT COUNT(*) FROM all_observations o WHERE o.source_id=s.source_id AND o.device_id=?), "
                + "(SELECT MIN(timestamp_utc_ms) FROM all_observations o WHERE o.source_id=s.source_id AND o.device_id=?), "
                + "(SELECT MAX(timestamp_utc_ms) FROM all_observations o WHERE o.source_id=s.source_id AND o.device_id=?) "
                + "FROM sources s WHERE s.consent!='synced' ORDER BY s.source_id", new String[]{localDevice, localDevice, localDevice});
        try {
            while (c.moveToNext()) {
                JSONObject src = new JSONObject();
                src.put("source_id", c.getString(0));
                seenUiSources.add(c.getString(0));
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
        Cursor rc = db.rawQuery("SELECT a.device_id, a.source_id, COUNT(*), MIN(a.timestamp_utc_ms), MAX(a.timestamp_utc_ms), "
                + "(SELECT evidence_kind FROM all_observations a2 WHERE a2.device_id=a.device_id AND a2.source_id=a.source_id LIMIT 1) "
                + "FROM all_observations a WHERE a.device_id!=? GROUP BY a.device_id, a.source_id ORDER BY a.source_id ASC, a.device_id ASC", new String[]{localDevice});
        try {
            while (rc.moveToNext()) {
                String remoteDevice = rc.getString(0);
                String rawSource = rc.getString(1);
                String key = uiSourceKey(remoteDevice, rawSource, localDevice);
                if (!seenUiSources.add(key)) continue;
                JSONObject src = new JSONObject();
                src.put("source_id", key);
                src.put("label", rawSource + " (synced " + remoteDevice + ")");
                src.put("family", "synced_remote");
                src.put("evidence_kind", rc.isNull(5) ? "indirect_history" : rc.getString(5));
                src.put("capability_note", "Synced timestamp-only observations from paired device " + remoteDevice + "; per-device provenance and overlapping coverage remain inspectable and same-bin events are not labeled simultaneous. No content fields are present.");
                src.put("consent", "synced");
                src.put("status", "synced");
                src.put("error_code", JSONObject.NULL);
                src.put("last_queried_utc_ms", JSONObject.NULL);
                src.put("coverage_start_utc_ms", JSONObject.NULL);
                src.put("coverage_end_utc_ms", JSONObject.NULL);
                src.put("observation_count", rc.getLong(2));
                src.put("first_timestamp_utc_ms", rc.isNull(3) ? JSONObject.NULL : rc.getLong(3));
                src.put("last_timestamp_utc_ms", rc.isNull(4) ? JSONObject.NULL : rc.getLong(4));
                sources.put(src);
            }
        } finally { rc.close(); }
        Cursor lc = db.rawQuery("SELECT DISTINCT device_id, source_id FROM live_runs WHERE device_id!=? ORDER BY source_id ASC, device_id ASC", new String[]{localDevice});
        try {
            while (lc.moveToNext()) {
                String remoteDevice = lc.getString(0);
                String rawSource = lc.getString(1);
                String key = uiSourceKey(remoteDevice, rawSource, localDevice);
                if (!seenUiSources.add(key)) continue;
                JSONObject src = new JSONObject();
                src.put("source_id", key);
                src.put("label", rawSource + " (synced live " + remoteDevice + ")");
                src.put("family", "synced_live");
                src.put("evidence_kind", "direct_input");
                src.put("capability_note", "Synced timestamp-only live sampling runs from paired device " + remoteDevice + "; gaps are preserved and same-bin events are not labeled simultaneous.");
                src.put("consent", "synced");
                src.put("status", "synced");
                src.put("error_code", JSONObject.NULL);
                src.put("last_queried_utc_ms", JSONObject.NULL);
                src.put("coverage_start_utc_ms", JSONObject.NULL);
                src.put("coverage_end_utc_ms", JSONObject.NULL);
                src.put("observation_count", 0L);
                src.put("first_timestamp_utc_ms", JSONObject.NULL);
                src.put("last_timestamp_utc_ms", JSONObject.NULL);
                sources.put(src);
            }
        } finally { lc.close(); }
        root.put("sources", sources);
        JSONObject history = new JSONObject();
        Cursor h = db.rawQuery("SELECT COUNT(*), MIN(timestamp_utc_ms), MAX(timestamp_utc_ms) FROM all_observations", null);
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
        caps.put("lanSync", true);
        root.put("capabilities", caps);
        return root;
    }

    public JSONArray observationsBetween(long startMs, long endMs) throws Exception {
        JSONArray arr = new JSONArray();
        SQLiteDatabase db = getReadableDatabase();
        String localDevice = deviceId();
        Cursor c = db.rawQuery("SELECT device_id, source_id, evidence_kind, timestamp_utc_ms, timestamp_utc_us, observed_offset_minutes, cadence_seconds, acquired_utc_ms "
                + "FROM all_observations WHERE timestamp_utc_us>=? AND timestamp_utc_us<? ORDER BY timestamp_utc_us ASC, source_id ASC, device_id ASC", new String[]{String.valueOf(startMs * 1000L), String.valueOf(endMs * 1000L)});
        try {
            while (c.moveToNext()) {
                String device = c.getString(0);
                String rawSource = c.getString(1);
                JSONObject o = new JSONObject();
                o.put("device_id", device);
                o.put("source_id", uiSourceKey(device, rawSource, localDevice));
                o.put("origin_source_id", rawSource);
                o.put("evidence_kind", c.getString(2));
                o.put("timestamp_utc_ms", c.getLong(3));
                o.put("timestamp_utc_us", c.getLong(4));
                o.put("observed_offset_minutes", c.isNull(5) ? JSONObject.NULL : c.getInt(5));
                o.put("cadence_seconds", c.isNull(6) ? JSONObject.NULL : c.getInt(6));
                o.put("acquired_utc_ms", c.getLong(7));
                arr.put(o);
            }
        } finally { c.close(); }
        return arr;
    }

    private JSONArray allObservations() throws Exception {
        JSONArray arr = new JSONArray();
        SQLiteDatabase db = getReadableDatabase();
        Cursor c = db.rawQuery("SELECT device_id, source_id, evidence_kind, timestamp_utc_ms, timestamp_utc_us, observed_offset_minutes, cadence_seconds, acquired_utc_ms, acquired_utc_us "
                + "FROM all_observations ORDER BY timestamp_utc_us ASC, source_id ASC, device_id ASC", null);
        try {
            while (c.moveToNext()) {
                JSONObject o = new JSONObject();
                o.put("device_id", c.getString(0));
                o.put("source_id", c.getString(1));
                o.put("evidence_kind", c.getString(2));
                o.put("timestamp_utc_ms", c.getLong(3));
                o.put("timestamp_utc_us", c.getLong(4));
                o.put("observed_offset_minutes", c.isNull(5) ? JSONObject.NULL : c.getInt(5));
                o.put("cadence_seconds", c.isNull(6) ? JSONObject.NULL : c.getInt(6));
                o.put("acquired_utc_ms", c.getLong(7));
                o.put("acquired_utc_us", c.getLong(8));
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
        root.put("live_runs", allLiveRuns());
        return root.toString(2);
    }

    public String exportCsv() throws Exception {
        StringBuilder sb = new StringBuilder();
        sb.append(ObservationContract.csvHeader()).append("\n");
        SQLiteDatabase db = getReadableDatabase();
        Cursor c = db.rawQuery("SELECT device_id, source_id, evidence_kind, timestamp_utc_ms, timestamp_utc_us, observed_offset_minutes, cadence_seconds, acquired_utc_ms FROM all_observations ORDER BY timestamp_utc_us ASC, source_id ASC, device_id ASC", null);
        try {
            while (c.moveToNext()) {
                sb.append(csvField(c.getString(0))).append(',');
                sb.append(csvField(c.getString(1))).append(',');
                sb.append(csvField(c.getString(2))).append(',');
                sb.append(csvField(isoUtc(c.getLong(3)))).append(',');
                sb.append(c.getLong(3)).append(',');
                sb.append(c.getLong(4)).append(',');
                sb.append(c.isNull(5) ? "" : String.valueOf(c.getInt(5))).append(',');
                sb.append(c.isNull(6) ? "" : String.valueOf(c.getInt(6))).append(',');
                sb.append(c.getLong(7)).append('\n');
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

    public long nowUs() { return System.currentTimeMillis() * 1000L; }

    public String getSetting(String key, String fallback) {
        String value = getMeta(key);
        return value == null ? fallback : value;
    }

    public void setSetting(String key, String value) { setMeta(key, value); }

    private JSONArray allLiveRuns() throws Exception {
        JSONArray arr = new JSONArray();
        SQLiteDatabase db = getReadableDatabase();
        Cursor c = db.rawQuery("SELECT device_id, source_id, state, cadence_seconds, window_seconds, observed_offset_minutes, start_utc_us, tick_count, acquired_utc_us FROM live_runs ORDER BY start_utc_us ASC, source_id ASC", null);
        try {
            while (c.moveToNext()) {
                JSONObject run = new JSONObject();
                run.put("device_id", c.getString(0));
                run.put("source_id", c.getString(1));
                run.put("state", c.getString(2));
                run.put("cadence_seconds", c.getInt(3));
                run.put("window_seconds", c.getInt(4));
                run.put("observed_offset_minutes", c.isNull(5) ? JSONObject.NULL : c.getInt(5));
                run.put("start_utc_us", c.getLong(6));
                run.put("tick_count", c.getLong(7));
                run.put("acquired_utc_us", c.getLong(8));
                arr.put(run);
            }
        } finally { c.close(); }
        return arr;
    }

    public void createInvite(String codeHash, long expiresUtcUs, long createdUtcUs) {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            db.delete("invites", "expires_utc_us < ?", new String[]{String.valueOf(createdUtcUs - 86400000000L)});
            ContentValues cv = new ContentValues();
            cv.put("code_hash", codeHash);
            cv.put("expires_utc_us", expiresUtcUs);
            cv.put("used", 0);
            cv.put("created_utc_us", createdUtcUs);
            db.insertWithOnConflict("invites", null, cv, SQLiteDatabase.CONFLICT_REPLACE);
            db.setTransactionSuccessful();
        } finally { db.endTransaction(); }
    }

    public List<String> activeInviteHashes(long nowUs) {
        List<String> out = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery("SELECT code_hash FROM invites WHERE used=0 AND expires_utc_us>=? ORDER BY created_utc_us ASC", new String[]{String.valueOf(nowUs)});
        try { while (c.moveToNext()) out.add(c.getString(0)); } finally { c.close(); }
        return out;
    }

    public boolean consumeInvite(String codeHash, long nowUs) {
        ContentValues cv = new ContentValues();
        cv.put("used", 1);
        int rows = getWritableDatabase().update("invites", cv, "code_hash=? AND used=0 AND expires_utc_us>=?", new String[]{codeHash, String.valueOf(nowUs)});
        return rows == 1;
    }

    public void addPair(String pairId, String peerDeviceId, String peerBaseUrl, String pairToken, String peerLabel, long createdUtcUs) {
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            ContentValues update = new ContentValues();
            update.put("peer_device_id", peerDeviceId);
            update.put("peer_base_url", peerBaseUrl);
            update.put("pair_token", pairToken);
            update.put("peer_label", peerLabel);
            int rows = db.update("pairs", update, "pair_id=?", new String[]{pairId});
            if (rows == 0) {
                update.put("pair_id", pairId);
                update.put("created_utc_us", createdUtcUs);
                update.put("last_imported", 0);
                update.put("last_exported", 0);
                db.insertWithOnConflict("pairs", null, update, SQLiteDatabase.CONFLICT_IGNORE);
            }
            db.setTransactionSuccessful();
        } finally { db.endTransaction(); }
    }

    public JSONObject getPair(String pairId) throws Exception {
        Cursor c = getReadableDatabase().rawQuery("SELECT pair_id, peer_device_id, peer_base_url, peer_label, pair_token, created_utc_us, last_sync_utc_us, last_sync_status, last_imported, last_exported FROM pairs WHERE pair_id=?", new String[]{pairId});
        try {
            if (!c.moveToFirst()) return null;
            return pairFromCursor(c);
        } finally { c.close(); }
    }

    private static JSONObject pairFromCursor(Cursor c) throws Exception {
        JSONObject p = new JSONObject();
        p.put("pair_id", c.getString(0));
        p.put("peer_device_id", c.getString(1));
        p.put("peer_base_url", c.getString(2));
        p.put("peer_label", c.getString(3));
        p.put("pair_token", c.getString(4));
        p.put("created_utc_us", c.getLong(5));
        p.put("last_sync_utc_us", c.isNull(6) ? JSONObject.NULL : c.getLong(6));
        p.put("last_sync_status", c.isNull(7) ? JSONObject.NULL : c.getString(7));
        p.put("last_imported", c.getInt(8));
        p.put("last_exported", c.getInt(9));
        return p;
    }

    public List<JSONObject> listPairs() throws Exception {
        List<JSONObject> out = new ArrayList<>();
        Cursor c = getReadableDatabase().rawQuery("SELECT pair_id, peer_device_id, peer_base_url, peer_label, pair_token, created_utc_us, last_sync_utc_us, last_sync_status, last_imported, last_exported FROM pairs ORDER BY created_utc_us ASC", null);
        try { while (c.moveToNext()) out.add(pairFromCursor(c)); } finally { c.close(); }
        return out;
    }

    public void updatePairSync(String pairId, String status, int imported, int exported, long atUs) {
        ContentValues cv = new ContentValues();
        cv.put("last_sync_utc_us", atUs);
        cv.put("last_sync_status", status);
        cv.put("last_imported", imported);
        cv.put("last_exported", exported);
        getWritableDatabase().update("pairs", cv, "pair_id=?", new String[]{pairId});
    }

    public boolean rememberRequest(String pairId, String requestId, long nowUs, long retentionUs) {
        SQLiteDatabase db = getWritableDatabase();
        db.delete("seen_requests", "seen_utc_us < ?", new String[]{String.valueOf(nowUs - retentionUs)});
        ContentValues cv = new ContentValues();
        cv.put("pair_id", pairId);
        cv.put("request_id", requestId);
        cv.put("seen_utc_us", nowUs);
        long rowId = db.insertWithOnConflict("seen_requests", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
        return rowId != -1L;
    }

    public JSONObject localSyncTotals() throws Exception {
        String device = deviceId();
        SQLiteDatabase db = getReadableDatabase();
        long obs = 0;
        long live = 0;
        Cursor c = db.rawQuery("SELECT COUNT(*) FROM all_observations WHERE device_id=?", new String[]{device});
        try { if (c.moveToFirst()) obs = c.getLong(0); } finally { c.close(); }
        Cursor l = db.rawQuery("SELECT COUNT(*) FROM live_runs WHERE device_id=?", new String[]{device});
        try { if (l.moveToFirst()) live = l.getLong(0); } finally { l.close(); }
        JSONObject out = new JSONObject();
        out.put("observations", obs);
        out.put("live_runs", live);
        return out;
    }

    public JSONObject localSyncPage(int obsOffset, int liveOffset) throws Exception {
        if (obsOffset < 0 || liveOffset < 0) throw new IllegalArgumentException("sync offset must be a non-negative integer");
        String device = deviceId();
        SQLiteDatabase db = getReadableDatabase();
        long obsTotal = 0;
        long liveTotal = 0;
        Cursor ot = db.rawQuery("SELECT COUNT(*) FROM all_observations WHERE device_id=?", new String[]{device});
        try { if (ot.moveToFirst()) obsTotal = ot.getLong(0); } finally { ot.close(); }
        Cursor lt = db.rawQuery("SELECT COUNT(*) FROM live_runs WHERE device_id=?", new String[]{device});
        try { if (lt.moveToFirst()) liveTotal = lt.getLong(0); } finally { lt.close(); }
        JSONArray observations = new JSONArray();
        Cursor c = db.rawQuery("SELECT device_id, source_id, evidence_kind, timestamp_utc_us, observed_offset_minutes, cadence_seconds, acquired_utc_us FROM all_observations WHERE device_id=? ORDER BY timestamp_utc_us ASC, source_id ASC, evidence_kind ASC LIMIT ? OFFSET ?",
                new String[]{device, String.valueOf(SYNC_PAGE_OBSERVATIONS), String.valueOf(obsOffset)});
        try {
            while (c.moveToNext()) {
                JSONObject o = new JSONObject();
                o.put("device_id", c.getString(0));
                o.put("source_id", c.getString(1));
                o.put("evidence_kind", c.getString(2));
                o.put("timestamp_utc_us", c.getLong(3));
                o.put("observed_offset_minutes", c.isNull(4) ? JSONObject.NULL : c.getInt(4));
                o.put("cadence_seconds", c.isNull(5) ? JSONObject.NULL : c.getInt(5));
                o.put("acquired_utc_us", c.getLong(6));
                observations.put(o);
            }
        } finally { c.close(); }
        JSONArray liveRuns = new JSONArray();
        Cursor l = db.rawQuery("SELECT device_id, source_id, state, cadence_seconds, window_seconds, observed_offset_minutes, start_utc_us, tick_count, acquired_utc_us FROM live_runs WHERE device_id=? ORDER BY start_utc_us ASC, source_id ASC LIMIT ? OFFSET ?",
                new String[]{device, String.valueOf(SYNC_PAGE_LIVE_RUNS), String.valueOf(liveOffset)});
        try {
            while (l.moveToNext()) {
                JSONObject run = new JSONObject();
                run.put("device_id", l.getString(0));
                run.put("source_id", l.getString(1));
                run.put("state", l.getString(2));
                run.put("cadence_seconds", l.getInt(3));
                run.put("window_seconds", l.getInt(4));
                run.put("observed_offset_minutes", l.isNull(5) ? JSONObject.NULL : l.getInt(5));
                run.put("start_utc_us", l.getLong(6));
                run.put("tick_count", l.getLong(7));
                run.put("acquired_utc_us", l.getLong(8));
                liveRuns.put(run);
            }
        } finally { l.close(); }
        JSONObject page = new JSONObject();
        page.put("obs_total", obsTotal);
        page.put("live_total", liveTotal);
        page.put("obs_offset", obsOffset);
        page.put("live_offset", liveOffset);
        page.put("obs_limit", SYNC_PAGE_OBSERVATIONS);
        page.put("live_limit", SYNC_PAGE_LIVE_RUNS);
        JSONObject out = new JSONObject();
        out.put("device_id", device);
        out.put("observations", observations);
        out.put("live_runs", liveRuns);
        out.put("page", page);
        return out;
    }

    private static boolean hasExactKeys(JSONObject obj, String... allowed) throws Exception {
        if (obj.length() != allowed.length) return false;
        Iterator<String> it = obj.keys();
        while (it.hasNext()) {
            String key = it.next();
            boolean ok = false;
            for (String candidate : allowed) if (candidate.equals(key)) { ok = true; break; }
            if (!ok) return false;
        }
        return true;
    }

    private static boolean isIntegral(Object value) {
        return value instanceof Integer || value instanceof Long || value instanceof Short || value instanceof Byte;
    }

    private static long requireIntegral(JSONObject obj, String key) throws Exception {
        Object value = obj.get(key);
        if (!isIntegral(value)) throw new IllegalArgumentException("invalid integer field " + key);
        return ((Number) value).longValue();
    }

    private static Object nullableOffset(JSONObject obj, String key) throws Exception {
        Object value = obj.get(key);
        if (value == JSONObject.NULL) return null;
        if (!isIntegral(value)) throw new IllegalArgumentException("observed_offset_minutes must be an integer or null");
        long v = ((Number) value).longValue();
        if (!SyncRules.isValidOffset(v)) throw new IllegalArgumentException("observed_offset_minutes out of range");
        return v;
    }

    private static JSONArray optionalArray(JSONObject payload, String key) {
        if (!payload.has(key)) return new JSONArray();
        Object value = payload.opt(key);
        if (!(value instanceof JSONArray)) throw new IllegalArgumentException("sync collections must be lists");
        return (JSONArray) value;
    }

    private static void validateSyncPayload(JSONObject payload, String expectedPeerDeviceId, long nowUs) throws Exception {
        if (payload == null) throw new IllegalArgumentException("sync payload must be an object");
        Iterator<String> topKeys = payload.keys();
        while (topKeys.hasNext()) {
            String key = topKeys.next();
            if (!"device_id".equals(key) && !"observations".equals(key) && !"live_runs".equals(key)) {
                throw new IllegalArgumentException("sync payload contains non-allowlisted fields");
            }
        }
        Object deviceValue = payload.get("device_id");
        if (!(deviceValue instanceof String)) throw new IllegalArgumentException("invalid sync device identifier");
        String deviceId = (String) deviceValue;
        if (deviceId.length() > 64 || !deviceId.startsWith("dev_")) throw new IllegalArgumentException("invalid sync device identifier");
        if (expectedPeerDeviceId != null && !expectedPeerDeviceId.equals(deviceId)) throw new IllegalArgumentException("sync device does not match paired peer");
        JSONArray observations = optionalArray(payload, "observations");
        JSONArray liveRuns = optionalArray(payload, "live_runs");
        if (observations.length() > 200000 || liveRuns.length() > 50000) throw new IllegalArgumentException("sync payload too large");
        for (int i = 0; i < observations.length(); i++) {
            Object itemValue = observations.get(i);
            if (!(itemValue instanceof JSONObject)) throw new IllegalArgumentException("observation fields are not allowlisted");
            JSONObject item = (JSONObject) itemValue;
            if (!hasExactKeys(item, "device_id", "source_id", "evidence_kind", "timestamp_utc_us", "observed_offset_minutes", "cadence_seconds", "acquired_utc_us")) {
                throw new IllegalArgumentException("observation fields are not allowlisted");
            }
            if (!deviceId.equals(item.get("device_id"))) throw new IllegalArgumentException("observation device mismatch");
            Object sourceValue = item.get("source_id");
            if (!(sourceValue instanceof String) || ((String) sourceValue).length() == 0 || ((String) sourceValue).length() > 128) throw new IllegalArgumentException("invalid source identifier");
            Object kindValue = item.get("evidence_kind");
            if (!(kindValue instanceof String) || !SyncRules.isValidEvidenceKind((String) kindValue)) throw new IllegalArgumentException("invalid evidence kind");
            long ts = requireIntegral(item, "timestamp_utc_us");
            if (!SyncRules.isValidUtcTimestampUs(ts, nowUs)) throw new IllegalArgumentException("invalid observation timestamp");
            nullableOffset(item, "observed_offset_minutes");
            Object cadenceValue = item.get("cadence_seconds");
            if (cadenceValue != JSONObject.NULL) {
                if (!isIntegral(cadenceValue)) throw new IllegalArgumentException("invalid cadence");
                long cadence = ((Number) cadenceValue).longValue();
                if (!SyncRules.isValidCadence(cadence)) throw new IllegalArgumentException("invalid cadence");
            }
            long acquired = requireIntegral(item, "acquired_utc_us");
            if (acquired <= 0) throw new IllegalArgumentException("invalid acquisition time");
        }
        for (int i = 0; i < liveRuns.length(); i++) {
            Object runValue = liveRuns.get(i);
            if (!(runValue instanceof JSONObject)) throw new IllegalArgumentException("live run fields are not allowlisted");
            JSONObject run = (JSONObject) runValue;
            if (!hasExactKeys(run, "device_id", "source_id", "state", "cadence_seconds", "window_seconds", "observed_offset_minutes", "start_utc_us", "tick_count", "acquired_utc_us")) {
                throw new IllegalArgumentException("live run fields are not allowlisted");
            }
            if (!deviceId.equals(run.get("device_id"))) throw new IllegalArgumentException("live run device mismatch");
            Object sourceValue = run.get("source_id");
            if (!(sourceValue instanceof String) || ((String) sourceValue).length() == 0 || ((String) sourceValue).length() > 128) throw new IllegalArgumentException("invalid source identifier");
            Object stateValue = run.get("state");
            if (!(stateValue instanceof String) || !SyncRules.isValidLiveState((String) stateValue)) throw new IllegalArgumentException("invalid live state");
            long cadence = requireIntegral(run, "cadence_seconds");
            long window = requireIntegral(run, "window_seconds");
            if (!SyncRules.isValidCadence(cadence) || !SyncRules.isValidCadence(window)) throw new IllegalArgumentException("invalid live cadence/window");
            nullableOffset(run, "observed_offset_minutes");
            long start = requireIntegral(run, "start_utc_us");
            if (!SyncRules.isValidUtcTimestampUs(start, nowUs)) throw new IllegalArgumentException("invalid live run start");
            long ticks = requireIntegral(run, "tick_count");
            if (!SyncRules.isValidTickCount(ticks)) throw new IllegalArgumentException("invalid live tick count");
            long acquired = requireIntegral(run, "acquired_utc_us");
            if (acquired <= 0) throw new IllegalArgumentException("invalid live acquisition time");
        }
    }

    public JSONObject importSyncPayload(JSONObject payload, String expectedPeerDeviceId) throws Exception {
        long now = nowUs();
        validateSyncPayload(payload, expectedPeerDeviceId, now);
        String deviceId = payload.getString("device_id");
        JSONArray observations = optionalArray(payload, "observations");
        JSONArray liveRuns = optionalArray(payload, "live_runs");
        int obsInserted = 0, obsDuplicates = 0, liveInserted = 0, liveDuplicates = 0, liveExtended = 0;
        SQLiteDatabase db = getWritableDatabase();
        db.beginTransaction();
        try {
            for (int i = 0; i < observations.length(); i++) {
                JSONObject item = observations.getJSONObject(i);
                ContentValues cv = new ContentValues();
                cv.put("device_id", item.getString("device_id"));
                cv.put("source_id", item.getString("source_id"));
                cv.put("evidence_kind", item.getString("evidence_kind"));
                cv.put("timestamp_utc_us", item.getLong("timestamp_utc_us"));
                if (item.isNull("observed_offset_minutes")) cv.putNull("observed_offset_minutes"); else cv.put("observed_offset_minutes", item.getLong("observed_offset_minutes"));
                if (item.isNull("cadence_seconds")) cv.putNull("cadence_seconds"); else cv.put("cadence_seconds", item.getLong("cadence_seconds"));
                cv.put("acquired_utc_us", item.getLong("acquired_utc_us"));
                long rowId = db.insertWithOnConflict("synced_observations", null, cv, SQLiteDatabase.CONFLICT_IGNORE);
                if (rowId == -1L) obsDuplicates++; else obsInserted++;
            }
            for (int i = 0; i < liveRuns.length(); i++) {
                JSONObject run = liveRuns.getJSONObject(i);
                String sourceId = run.getString("source_id");
                String state = run.getString("state");
                String runDevice = run.getString("device_id");
                long startUs = run.getLong("start_utc_us");
                Cursor c = db.rawQuery("SELECT state, cadence_seconds, window_seconds, observed_offset_minutes, tick_count FROM live_runs WHERE device_id=? AND source_id=? AND start_utc_us=?",
                        new String[]{runDevice, sourceId, String.valueOf(startUs)});
                boolean exists;
                String existingState = null;
                int existingCadence = 0, existingWindow = 0, existingTicks = 0;
                boolean existingOffsetNull = true;
                long existingOffset = 0;
                try {
                    exists = c.moveToFirst();
                    if (exists) {
                        existingState = c.getString(0);
                        existingCadence = c.getInt(1);
                        existingWindow = c.getInt(2);
                        existingOffsetNull = c.isNull(3);
                        if (!existingOffsetNull) existingOffset = c.getLong(3);
                        existingTicks = c.getInt(4);
                    }
                } finally { c.close(); }
                boolean incomingOffsetNull = run.isNull("observed_offset_minutes");
                long incomingOffset = incomingOffsetNull ? 0 : run.getLong("observed_offset_minutes");
                SyncRules.LiveRunMerge action = SyncRules.decideLiveRunMerge(exists, existingState == null ? "" : existingState,
                        existingCadence, existingWindow, existingOffsetNull, existingOffset, existingTicks,
                        state, run.getLong("cadence_seconds"), run.getLong("window_seconds"), incomingOffsetNull, incomingOffset, run.getLong("tick_count"));
                if (action == SyncRules.LiveRunMerge.INSERT) {
                    ContentValues cv = new ContentValues();
                    cv.put("device_id", runDevice);
                    cv.put("source_id", sourceId);
                    cv.put("state", state);
                    cv.put("cadence_seconds", run.getLong("cadence_seconds"));
                    cv.put("window_seconds", run.getLong("window_seconds"));
                    if (incomingOffsetNull) cv.putNull("observed_offset_minutes"); else cv.put("observed_offset_minutes", incomingOffset);
                    cv.put("start_utc_us", startUs);
                    cv.put("tick_count", run.getLong("tick_count"));
                    cv.put("acquired_utc_us", run.getLong("acquired_utc_us"));
                    db.insertWithOnConflict("live_runs", null, cv, SQLiteDatabase.CONFLICT_ABORT);
                    liveInserted++;
                } else if (action == SyncRules.LiveRunMerge.EXTEND) {
                    ContentValues upd = new ContentValues();
                    upd.put("tick_count", run.getLong("tick_count"));
                    db.update("live_runs", upd, "device_id=? AND source_id=? AND start_utc_us=?", new String[]{runDevice, sourceId, String.valueOf(startUs)});
                    liveExtended++;
                } else if (action == SyncRules.LiveRunMerge.DUPLICATE) {
                    liveDuplicates++;
                } else {
                    throw new IllegalArgumentException("conflicting live run attributes for existing run start");
                }
            }
            db.setTransactionSuccessful();
        } finally { db.endTransaction(); }
        JSONObject result = new JSONObject();
        result.put("device_id", deviceId);
        result.put("observations_inserted", obsInserted);
        result.put("observations_duplicates", obsDuplicates);
        result.put("live_runs_inserted", liveInserted);
        result.put("live_runs_duplicates", liveDuplicates);
        result.put("live_runs_extended", liveExtended);
        return result;
    }

    public JSONArray deviceSummaries() throws Exception {
        SQLiteDatabase db = getReadableDatabase();
        JSONObject counts = new JSONObject();
        Cursor c = db.rawQuery("SELECT device_id, COUNT(*), MIN(timestamp_utc_ms), MAX(timestamp_utc_ms) FROM all_observations GROUP BY device_id", null);
        try {
            while (c.moveToNext()) {
                JSONObject d = new JSONObject();
                d.put("observation_count", c.getLong(1));
                d.put("first_timestamp_utc_ms", c.isNull(2) ? JSONObject.NULL : c.getLong(2));
                d.put("last_timestamp_utc_ms", c.isNull(3) ? JSONObject.NULL : c.getLong(3));
                counts.put(c.getString(0), d);
            }
        } finally { c.close(); }
        JSONObject liveCounts = new JSONObject();
        Cursor l = db.rawQuery("SELECT device_id, SUM(tick_count) FROM live_runs GROUP BY device_id", null);
        try { while (l.moveToNext()) liveCounts.put(l.getString(0), l.getLong(1)); } finally { l.close(); }
        LinkedHashSet<String> ids = new LinkedHashSet<>();
        String local = deviceId();
        ids.add(local);
        for (JSONObject pair : listPairs()) ids.add(pair.getString("peer_device_id"));
        Iterator<String> countKeys = counts.keys();
        while (countKeys.hasNext()) ids.add(countKeys.next());
        JSONArray out = new JSONArray();
        for (String id : ids) {
            JSONObject d = counts.optJSONObject(id);
            if (d == null) d = new JSONObject();
            d.put("device_id", id);
            d.put("local", id.equals(local));
            d.put("live_tick_count", liveCounts.optLong(id, 0L));
            out.put(d);
        }
        return out;
    }
}
