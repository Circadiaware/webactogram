package org.webactogram.mobile;

import android.app.Activity;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Bundle;
import android.view.ViewGroup;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.WebViewClient;

import java.io.ByteArrayInputStream;
import java.io.IOException;
import java.io.InputStream;
import java.nio.charset.StandardCharsets;
import java.util.HashMap;
import java.util.Map;

/** Offline framework-only WebView shell; loads only bundled local assets over a private synthetic origin. */
public class MainActivity extends Activity {
    private static final String ORIGIN = "https://appassets.androidplatform.net/";
    private WebView webView;
    private AndroidStore store;
    private NativeBridge bridge;
    private final Map<String, String> assetMime = new HashMap<>();

    @Override
    protected void onCreate(Bundle savedInstanceState) {
        super.onCreate(savedInstanceState);
        if (BuildConfig.DEBUG) {
            // Debug APKs only: enables local WebView inspection; release variants must set DEBUG=false.
            WebView.setWebContentsDebuggingEnabled(true);
        }
        assetMime.put("index.html", "text/html");
        assetMime.put("app.js", "application/javascript");
        assetMime.put("r1a.css", "text/css");
        assetMime.put("mobile.css", "text/css");
        assetMime.put("edition.json", "application/json");
        store = new AndroidStore(this);
        bridge = new NativeBridge(this, store);
        webView = new WebView(this);
        setContentView(webView, new ViewGroup.LayoutParams(ViewGroup.LayoutParams.MATCH_PARENT, ViewGroup.LayoutParams.MATCH_PARENT));
        WebSettings settings = webView.getSettings();
        settings.setJavaScriptEnabled(true);
        settings.setDomStorageEnabled(false);
        settings.setAllowFileAccess(false);
        settings.setAllowContentAccess(false);
        settings.setSupportZoom(false);
        settings.setBuiltInZoomControls(false);
        settings.setMediaPlaybackRequiresUserGesture(true);
        settings.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        webView.addJavascriptInterface(bridge, "WebActogramNative");
        webView.setWebChromeClient(new WebChromeClient());
        webView.setWebViewClient(new WebViewClient() {
            @Override
            public boolean shouldOverrideUrlLoading(WebView view, WebResourceRequest request) {
                // No external navigation or network content is allowed; only the bundled local origin loads.
                return true;
            }

            @Override
            public WebResourceResponse shouldInterceptRequest(WebView view, WebResourceRequest request) {
                Uri uri = request.getUrl();
                if (uri == null || !"https".equals(uri.getScheme()) || !"appassets.androidplatform.net".equals(uri.getHost())) {
                    return new WebResourceResponse("text/plain", "utf-8", 403, "Forbidden", new HashMap<String, String>(), new ByteArrayInputStream(new byte[0]));
                }
                String path = uri.getPath();
                if (path == null) path = "/";
                while (path.startsWith("/")) path = path.substring(1);
                String mime = assetMime.get(path);
                if (mime == null) {
                    return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", new HashMap<String, String>(), new ByteArrayInputStream(new byte[0]));
                }
                try {
                    InputStream stream = getAssets().open("web/" + path);
                    return new WebResourceResponse(mime, "utf-8", 200, "OK", new HashMap<String, String>(), stream);
                } catch (IOException exc) {
                    return new WebResourceResponse("text/plain", "utf-8", 404, "Not Found", new HashMap<String, String>(), new ByteArrayInputStream(new byte[0]));
                }
            }

            @Override
            public void onPageStarted(WebView view, String url, Bitmap favicon) {
                // No telemetry, URL logging or content inspection.
            }
        });
        webView.loadUrl(ORIGIN + "index.html");
    }

    @Override
    protected void onDestroy() {
        if (bridge != null) {
            bridge.shutdown();
            bridge = null;
        }
        if (webView != null) {
            webView.stopLoading();
            webView.removeJavascriptInterface("WebActogramNative");
            webView.destroy();
            webView = null;
        }
        if (store != null) {
            store.close();
            store = null;
        }
        super.onDestroy();
    }
}
