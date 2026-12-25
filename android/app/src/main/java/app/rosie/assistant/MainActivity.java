package app.rosie.assistant;

import android.Manifest;
import android.app.Activity;
import android.app.AlertDialog;
import android.app.DownloadManager;
import android.content.Intent;
import android.content.SharedPreferences;
import android.content.pm.PackageManager;
import android.graphics.Bitmap;
import android.net.Uri;
import android.os.Build;
import android.os.Environment;
import android.os.Handler;
import android.os.Looper;
import android.os.Bundle;
import android.provider.Settings;
import android.text.InputType;
import android.view.View;
import android.view.Window;
import android.view.WindowInsets;
import android.view.WindowInsetsController;
import android.view.WindowManager;
import android.webkit.CookieManager;
import android.webkit.RenderProcessGoneDetail;
import android.webkit.WebResourceResponse;
import android.webkit.JavascriptInterface;
import android.webkit.JsPromptResult;
import android.webkit.JsResult;
import android.webkit.PermissionRequest;
import android.webkit.ValueCallback;
import android.webkit.WebChromeClient;
import android.webkit.WebResourceError;
import android.webkit.WebResourceRequest;
import android.webkit.WebSettings;
import android.webkit.WebView;
import android.webkit.URLUtil;
import android.webkit.WebViewClient;
import android.widget.Button;
import android.widget.EditText;
import android.widget.FrameLayout;
import android.widget.LinearLayout;
import android.widget.TextView;
import android.widget.Toast;

import org.json.JSONObject;

import java.lang.reflect.Method;
import java.security.SecureRandom;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.List;

public class MainActivity extends Activity {
    static final String DEFAULT_URL = "";   // your PC's address, e.g. https://my-pc.my-tailnet.ts.net (asked on first start)
    static final int REQ_MIC = 1, REQ_FILE = 2, REQ_WAKE = 3, REQ_PHONE = 4;
    static final String[] PHONE_PERMS = {Manifest.permission.READ_CONTACTS, Manifest.permission.SEND_SMS, Manifest.permission.READ_SMS, Manifest.permission.CALL_PHONE};
    static volatile boolean visible = false;  // board #685 why-release-mic-when-visible
    boolean askedOverlay = false;

    WebView web;
    ValueCallback<Uri[]> fileCallback;
    PermissionRequest pendingMic;
    String pendingJs;
    SharedPreferences prefs;
    int insetTop, insetBottom;
    static final List<String> PAGE_STRINGS = Arrays.asList("sound_style", "sound_vol");
    static final List<String> PAGE_INTS = Arrays.asList("endpoint_ms");
    static final List<String> PAGE_FLAGS = Arrays.asList("btmic", "novibe", "pocketrule");
    static final List<String> PAGES = Arrays.asList("today", "calls", "queue");
    static final long[] RETRY_MS = {3000, 6000, 12000, 30000};
    final String token = new java.math.BigInteger(130, new SecureRandom()).toString(32);
    String shim;
    LinearLayout cover;
    TextView coverTitle, coverText;
    LinearLayout coverButtons;
    boolean loadFailed, offline, ready;
    int retries;
    final Handler later = new Handler(Looper.getMainLooper());
    final Runnable autoRetry = () -> { if (offline && visible) reload(); };

    String baseUrl() { return prefs.getString("url", DEFAULT_URL); }

    @Override
    protected void onCreate(Bundle b) {
        super.onCreate(b);
        prefs = getSharedPreferences("assistant", MODE_PRIVATE);

        Window w = getWindow();
        FrameLayout root = new FrameLayout(this);
        web = new WebView(this);
        web.setBackgroundColor(0xFF04070C);
        root.addView(web, new FrameLayout.LayoutParams(-1, -1));
        root.addView(buildCover(), new FrameLayout.LayoutParams(-1, -1));
        setContentView(root);

        if (Build.VERSION.SDK_INT >= 30) {
            w.setDecorFitsSystemWindows(false);
            WindowInsetsController ic = w.getInsetsController();
            if (ic != null) {
                ic.setSystemBarsAppearance(0, WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS);
                ic.setSystemBarsAppearance(0, WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS);
            }
            root.setOnApplyWindowInsetsListener((v, in) -> {
                android.graphics.Insets bars = in.getInsets(WindowInsets.Type.systemBars() | WindowInsets.Type.displayCutout());
                int ime = in.getInsets(WindowInsets.Type.ime()).bottom;
                v.setPadding(bars.left, 0, bars.right, ime);
                cover.setPadding(dp(24), bars.top + dp(24), dp(24), dp(24));
                insetTop = bars.top;
                insetBottom = ime > 0 ? 0 : bars.bottom;
                pushInsets();
                return in;
            });
        }

        WebSettings s = web.getSettings();
        s.setJavaScriptEnabled(true);
        s.setDomStorageEnabled(true);
        s.setMediaPlaybackRequiresUserGesture(false);
        s.setMixedContentMode(WebSettings.MIXED_CONTENT_NEVER_ALLOW);
        s.setBuiltInZoomControls(false);
        s.setUserAgentString(s.getUserAgentString() + " AssistantApp/1.0");
        CookieManager.getInstance().setAcceptCookie(true);
        List<String> names = new ArrayList<>();
        for (Method m : Bridge.class.getDeclaredMethods()) if (m.isAnnotationPresent(JavascriptInterface.class)) names.add(m.getName());
        shim = Trust.shim(Trust.origin(baseUrl()), token, names.toArray(new String[0]));
        web.addJavascriptInterface(new Bridge(), Trust.NATIVE);

        web.setWebViewClient(new WebViewClient() {
            @Override public boolean shouldOverrideUrlLoading(WebView v, WebResourceRequest r) {
                Uri u = r.getUrl();
                if (!r.isForMainFrame() || trusted(u.toString())) return false;
                if (r.isRedirect() && cover.getVisibility() == View.VISIBLE) blocked(); else openOutside(u);
                return true;
            }
            @Override public void onPageStarted(WebView v, String url, Bitmap icon) {
                if (url.regionMatches(true, 0, "http", 0, 4) && !trusted(url)) { v.stopLoading(); blocked(); return; }
                loadFailed = false;
                ready = false;
                injectBridge();
            }
            @Override public void onPageCommitVisible(WebView v, String url) {
                if (!loadFailed && trusted(url)) online();
            }
            @Override public void onPageFinished(WebView v, String url) {
                CookieManager.getInstance().flush();
                if (loadFailed || !trusted(url)) return;
                injectBridge();
                pushInsets();
                online();
                ready = true;
                runPending();
            }
            @Override public void onReceivedError(WebView v, WebResourceRequest r, WebResourceError e) {
                if (r.isForMainFrame()) showOffline("Can't reach Rosie", "Check that Tailscale is on and the PC is awake.\n\n" + e.getDescription());
            }
            @Override public void onReceivedHttpError(WebView v, WebResourceRequest r, WebResourceResponse res) {
                int code = res.getStatusCode();
                if (r.isForMainFrame() && code >= 502 && code <= 504) showOffline("Rosie is restarting", "This screen reconnects by itself.");
            }
            @Override public boolean onRenderProcessGone(WebView v, RenderProcessGoneDetail d) {
                recreate();
                return true;
            }
        });
        web.setDownloadListener((url, ua, cd, mime, len) -> {  // board #685 why-download-with-login
            try {
                DownloadManager.Request r = new DownloadManager.Request(Uri.parse(url));
                String cookie = CookieManager.getInstance().getCookie(url);
                if (cookie != null && url.startsWith("https://") && Trust.host(url).equals(Trust.host(baseUrl()))) r.addRequestHeader("Cookie", cookie);
                r.setMimeType(mime);
                r.setNotificationVisibility(DownloadManager.Request.VISIBILITY_VISIBLE_NOTIFY_COMPLETED);
                r.setDestinationInExternalPublicDir(Environment.DIRECTORY_DOWNLOADS, URLUtil.guessFileName(url, cd, mime));
                ((DownloadManager) getSystemService(DOWNLOAD_SERVICE)).enqueue(r);
                Toast.makeText(this, "Downloading. When it finishes, tap the notification to install.", Toast.LENGTH_LONG).show();
            } catch (Exception e) { Toast.makeText(this, "Download failed: " + e.getMessage(), Toast.LENGTH_LONG).show(); }
        });
        web.setWebChromeClient(new WebChromeClient() {
            @Override public void onProgressChanged(WebView v, int progress) { injectBridge(); }
            @Override public void onPermissionRequest(final PermissionRequest req) {
                runOnUiThread(() -> {
                    String from = req.getOrigin().toString();
                    boolean ours = trusted(from) || (from.startsWith("https://") && Trust.host(from).equals(Trust.host(baseUrl())));
                    if (!ours || !Arrays.asList(req.getResources()).contains(PermissionRequest.RESOURCE_AUDIO_CAPTURE)) { req.deny(); return; }
                    if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED) req.grant(new String[]{PermissionRequest.RESOURCE_AUDIO_CAPTURE});
                    else { pendingMic = req; requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC); }
                });
            }
            @Override public boolean onShowFileChooser(WebView v, ValueCallback<Uri[]> cb, FileChooserParams p) {
                if (fileCallback != null) fileCallback.onReceiveValue(null);
                fileCallback = cb;
                Intent pick = p.createIntent();
                if (p.getMode() == FileChooserParams.MODE_OPEN_MULTIPLE) pick.putExtra(Intent.EXTRA_ALLOW_MULTIPLE, true);
                try { startActivityForResult(pick, REQ_FILE); } catch (Exception e) { fileCallback = null; return false; }
                return true;
            }
            @Override public boolean onJsAlert(WebView v, String url, String msg, JsResult r) {
                new AlertDialog.Builder(MainActivity.this).setMessage(msg).setPositiveButton("OK", (d, w) -> r.confirm()).setOnCancelListener(d -> r.confirm()).show();
                return true;
            }
            @Override public boolean onJsConfirm(WebView v, String url, String msg, JsResult r) {
                new AlertDialog.Builder(MainActivity.this).setMessage(msg).setPositiveButton("OK", (d, w) -> r.confirm()).setNegativeButton("Cancel", (d, w) -> r.cancel()).setOnCancelListener(d -> r.cancel()).show();
                return true;
            }
            @Override public boolean onJsPrompt(WebView v, String url, String msg, String def, JsPromptResult r) {
                final EditText in = new EditText(MainActivity.this);
                in.setInputType(InputType.TYPE_CLASS_TEXT);
                in.setText(def == null ? "" : def);
                AlertDialog dlg = new AlertDialog.Builder(MainActivity.this).setMessage(msg).setView(in)
                        .setPositiveButton("OK", (d, w) -> r.confirm(in.getText().toString())).setNegativeButton("Cancel", (d, w) -> r.cancel()).setOnCancelListener(d -> r.cancel()).create();
                dlg.getWindow().setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_STATE_ALWAYS_VISIBLE);
                dlg.show();
                in.requestFocus();
                return true;
            }
        });

        if (b == null) handleIntent(getIntent());
        if (b == null || web.restoreState(b) == null) web.loadUrl(baseUrl());
    }

    boolean trusted(String url) { return Trust.same(baseUrl(), url); }

    int dp(int v) { return Math.round(v * getResources().getDisplayMetrics().density); }

    void openOutside(Uri u) {
        String scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase();
        if (!Arrays.asList("http", "https", "mailto", "tel", "sms", "geo").contains(scheme)) return;
        try { startActivity(new Intent(Intent.ACTION_VIEW, u)); } catch (Exception ignored) { }
    }

    void injectBridge() {
        if (shim != null && trusted(web.getUrl())) web.evaluateJavascript(shim, null);
    }

    void pushInsets() {
        if (web == null || !trusted(web.getUrl())) return;
        float density = getResources().getDisplayMetrics().density;
        web.evaluateJavascript("document.documentElement.style.setProperty('--sat','" + Math.round(insetTop / density) + "px');"
                + "document.documentElement.style.setProperty('--sab','" + Math.round(insetBottom / density) + "px');", null);
    }

    void runPending() {
        if (pendingJs == null || !ready || offline || !trusted(web.getUrl())) return;
        String js = pendingJs;
        pendingJs = null;
        web.evaluateJavascript(js, null);
    }

    static String later(int ms, String js) { return "setTimeout(function(){ " + js + " }, " + ms + ");"; }

    void handleIntent(Intent i) {
        if (i == null || (i.getFlags() & Intent.FLAG_ACTIVITY_LAUNCHED_FROM_HISTORY) != 0) return;
        String shared = Intent.ACTION_SEND.equals(i.getAction()) ? i.getStringExtra(Intent.EXTRA_TEXT) : null;
        if (shared != null) {
            pendingJs = later(900, "classicOnce=true; go('#/chat'); " + later(500, "t.value=" + JSONObject.quote(shared) + "; t.focus();"));
            return;
        }
        boolean own = i.getComponent() != null && i.getComponent().getClassName().endsWith(".OwnEntry");
        if (!own) return;
        String page = i.getStringExtra("page");
        if (i.getBooleanExtra("selftest", false)) pendingJs = "location.hash='#/settings'; " + later(2500, "window.runSelfTest && window.runSelfTest();");
        else if (i.getBooleanExtra("train", false)) pendingJs = "location.hash='#/settings'; " + later(2500, "window.startTraining && window.startTraining();");
        else if (i.getBooleanExtra("talk", false)) pendingJs = later(900, "classicOnce=true; go('#/chat'); " + later(500, "if (!talking) toggleTalk();"));
        else if (page != null && PAGES.contains(page)) pendingJs = "location.hash='#/" + page + "';";
    }

    @Override protected void onNewIntent(Intent i) {
        super.onNewIntent(i);
        handleIntent(i);
        if (offline) reload(); else runPending();
    }

    LinearLayout buildCover() {
        cover = new LinearLayout(this);
        cover.setOrientation(LinearLayout.VERTICAL);
        cover.setGravity(android.view.Gravity.CENTER);
        cover.setBackgroundColor(0xFF04070C);
        cover.setClickable(true);
        cover.setPadding(dp(24), dp(24), dp(24), dp(24));
        LinearLayout card = new LinearLayout(this);
        card.setOrientation(LinearLayout.VERTICAL);
        card.setPadding(dp(20), dp(20), dp(20), dp(20));
        card.setBackground(glass(0x990E141E, 0x1AFFFFFF, 16));
        coverTitle = new TextView(this);
        coverTitle.setTextColor(0xFFE8E8F0);
        coverTitle.setTextSize(20);
        coverTitle.setText("Rosie");
        coverText = new TextView(this);
        coverText.setTextColor(0xFF8696AE);
        coverText.setTextSize(15);
        coverText.setPadding(0, dp(8), 0, 0);
        coverText.setText("Connecting…");
        coverButtons = new LinearLayout(this);
        coverButtons.setOrientation(LinearLayout.VERTICAL);
        coverButtons.setPadding(0, dp(16), 0, 0);
        coverButtons.setVisibility(View.GONE);
        coverButtons.addView(coverButton("Try again", 0xFF00F0FF, v -> reload()));
        coverButtons.addView(coverButton("Change address", 0xFFC58AFF, v -> askAddress()));
        card.addView(coverTitle);
        card.addView(coverText);
        card.addView(coverButtons);
        cover.addView(card, new LinearLayout.LayoutParams(-1, -2));
        return cover;
    }

    android.graphics.drawable.GradientDrawable glass(int fill, int edge, int radius) {
        android.graphics.drawable.GradientDrawable d = new android.graphics.drawable.GradientDrawable();
        d.setColor(fill);
        d.setStroke(dp(1), edge);
        d.setCornerRadius(dp(radius));
        return d;
    }

    Button coverButton(String label, int color, View.OnClickListener tap) {
        Button btn = new Button(this);
        btn.setText(label);
        btn.setAllCaps(false);
        btn.setTextColor(color);
        btn.setBackground(glass(0x990E141E, color, 16));
        btn.setOnClickListener(tap);
        LinearLayout.LayoutParams lp = new LinearLayout.LayoutParams(-1, dp(52));
        lp.topMargin = dp(10);
        btn.setLayoutParams(lp);
        return btn;
    }

    void showOffline(String title, String why) {
        loadFailed = true;
        offline = true;
        coverTitle.setText(title);
        coverText.setText(why);
        coverButtons.setVisibility(View.VISIBLE);
        cover.setVisibility(View.VISIBLE);
        later.removeCallbacks(autoRetry);
        later.postDelayed(autoRetry, RETRY_MS[Math.min(retries, RETRY_MS.length - 1)]);
        retries++;
    }

    void blocked() { showOffline("Can't open that page", "The address led somewhere this app does not trust. Check the address."); }

    void online() {
        offline = false;
        retries = 0;
        later.removeCallbacks(autoRetry);
        cover.setVisibility(View.GONE);
    }

    void reload() {
        later.removeCallbacks(autoRetry);
        coverText.setText("Connecting…");
        if (trusted(web.getUrl())) web.reload(); else web.loadUrl(baseUrl());
    }

    void askAddress() {
        final EditText in = new EditText(this);
        in.setText(baseUrl());
        in.setInputType(InputType.TYPE_CLASS_TEXT | InputType.TYPE_TEXT_VARIATION_URI);
        new AlertDialog.Builder(this).setTitle("Assistant address").setMessage("The https address of your assistant (the Tailscale link).").setView(in)
                .setPositiveButton("Next", (d, w) -> {
                    String u = in.getText().toString().trim().replaceAll("/+$", "");
                    if (!u.startsWith("https://") || Trust.origin(u).isEmpty()) { Toast.makeText(this, "It must be an address that starts with https://", Toast.LENGTH_LONG).show(); return; }
                    confirmAddress(u);
                }).setNegativeButton("Cancel", null).show();
    }

    void confirmAddress(String u) {
        new AlertDialog.Builder(this).setTitle("Trust this address?")
                .setMessage(Trust.origin(u) + "\n\nPages from this address can use the microphone, phone control, and your app settings.")
                .setPositiveButton("Trust and save", (d, w) -> {
                    prefs.edit().putString("url", u).apply();
                    pendingJs = null;
                    web.removeJavascriptInterface(Trust.NATIVE);
                    recreateFresh();
                }).setNegativeButton("Cancel", null).show();
    }

    void recreateFresh() {
        finish();
        startActivity(new Intent(this, MainActivity.class).addFlags(Intent.FLAG_ACTIVITY_NEW_TASK | Intent.FLAG_ACTIVITY_CLEAR_TASK));
    }

    boolean ok(String k) { return token.equals(k); }

    class Bridge {
        @JavascriptInterface public void keepAwake(String k, final boolean on) {
            if (!ok(k)) return;
            runOnUiThread(() -> { if (on) getWindow().addFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON); else getWindow().clearFlags(WindowManager.LayoutParams.FLAG_KEEP_SCREEN_ON); });
        }
        @JavascriptInterface public String wakeStatus(String k) {
            if (!ok(k)) return "";
            try {
                return new JSONObject().put("on", prefs.getBoolean("wake", false)).put("running", WakeService.running)
                        .put("mic", checkSelfPermission(Manifest.permission.RECORD_AUDIO) == PackageManager.PERMISSION_GRANTED)
                        .put("notif", Build.VERSION.SDK_INT < 33 || checkSelfPermission("android.permission.POST_NOTIFICATIONS") == PackageManager.PERMISSION_GRANTED)
                        .put("overlay", Settings.canDrawOverlays(MainActivity.this)).put("battery", ((android.os.PowerManager) getSystemService(POWER_SERVICE)).isIgnoringBatteryOptimizations(getPackageName())).toString();
            } catch (Exception e) { return "{}"; }
        }
        @JavascriptInterface public void setWake(String k, final boolean on) {
            if (!ok(k)) return;
            runOnUiThread(() -> {
                prefs.edit().putBoolean("wake", on).apply();
                if (on) { askedOverlay = false; ensureWake(); } else stopService(new Intent(MainActivity.this, WakeService.class));
            });
        }
        @JavascriptInterface public boolean getFlagD(String k, String n, boolean d) {
            if (!ok(k)) return false;
            return prefs.getBoolean(n, d);
        }
        @JavascriptInterface public void setPhoneControl(String k, final boolean on) {
            if (!ok(k)) return;
            runOnUiThread(() -> {
                prefs.edit().putBoolean("phonectl", on).apply();
                if (on) { ensureLink(); requestPermissions(PHONE_PERMS, REQ_PHONE); }
                else stopService(new Intent(MainActivity.this, LinkService.class));
            });
        }
        @JavascriptInterface public void askPhonePermissions(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> requestPermissions(PHONE_PERMS, REQ_PHONE));
        }
        @JavascriptInterface public String phoneStatus(String k) {
            if (!ok(k)) return "";
            try {
                return new JSONObject().put("on", prefs.getBoolean("phonectl", false)).put("linked", PhoneLink.running)
                        .put("contacts", checkSelfPermission(Manifest.permission.READ_CONTACTS) == PackageManager.PERMISSION_GRANTED).put("sms", checkSelfPermission(Manifest.permission.SEND_SMS) == PackageManager.PERMISSION_GRANTED)
                        .put("readsms", checkSelfPermission(Manifest.permission.READ_SMS) == PackageManager.PERMISSION_GRANTED).put("call", checkSelfPermission(Manifest.permission.CALL_PHONE) == PackageManager.PERMISSION_GRANTED)
                        .put("overlay", Settings.canDrawOverlays(MainActivity.this)).put("notif_access", RosieNotificationListener.enabled(MainActivity.this)).put("screen_control", RosieAccessibilityService.enabled(MainActivity.this)).toString();
            } catch (Exception e) { return "{}"; }
        }
        @JavascriptInterface public void openNotificationAccess(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> { try { startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)); } catch (Exception ignored) { } });
        }
        @JavascriptInterface public void openScreenControl(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> { try { startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)); } catch (Exception ignored) { } });
        }
        @JavascriptInterface public boolean appVisible(String k) {
            if (!ok(k)) return false;
            return visible;
        }
        @JavascriptInterface public void log(String k, String m) {
            if (!ok(k)) return;
            android.util.Log.i("Rosie", "js: " + m);
        }
        @JavascriptInterface public void selfTestStart(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> SelfTest.start(MainActivity.this, web, MainActivity.this, false));
        }
        @JavascriptInterface public void selfTestQuick(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> SelfTest.start(MainActivity.this, web, MainActivity.this, true));
        }
        @JavascriptInterface public void fix(String k, final String code) {
            if (!ok(k)) return;
            runOnUiThread(() -> doFix(code));
        }
        @JavascriptInterface public void askBatteryUnrestricted(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> {
                try { startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName()))); }
                catch (Exception e) { try { startActivity(new Intent(Settings.ACTION_IGNORE_BATTERY_OPTIMIZATION_SETTINGS)); } catch (Exception ignored) { } }
            });
        }
        @JavascriptInterface public int appVersionCode(String k) {
            if (!ok(k)) return 0;
            try { return (int) getPackageManager().getPackageInfo(getPackageName(), 0).getLongVersionCode(); } catch (Exception e) { return 0; }
        }
        @JavascriptInterface public String appVersionName(String k) {
            if (!ok(k)) return "";
            try { return getPackageManager().getPackageInfo(getPackageName(), 0).versionName; } catch (Exception e) { return "?"; }
        }
        @JavascriptInterface public int getIntPref(String k, String n, int def) {
            if (!ok(k)) return 0;
            return PAGE_INTS.contains(n) ? prefs.getInt(n, def) : def;
        }
        @JavascriptInterface public void setIntPref(String k, String n, int v) {
            if (!ok(k)) return;
            if (PAGE_INTS.contains(n)) prefs.edit().putInt(n, v).apply();
        }
        @JavascriptInterface public String getPref(String k, String n, String def) {
            if (!ok(k)) return "";
            return PAGE_STRINGS.contains(n) ? prefs.getString(n, def) : def;
        }
        @JavascriptInterface public void setPref(String k, String n, String v) {
            if (!ok(k)) return;
            if (PAGE_STRINGS.contains(n)) prefs.edit().putString(n, v).apply();
        }
        @JavascriptInterface public void previewSound(String k, final String kind, final String style) {
            if (!ok(k)) return;
            new Thread(() -> Sounds.play(MainActivity.this, kind, style)).start();
        }
        @JavascriptInterface public boolean getFlag(String k, String n) {
            if (!ok(k)) return false;
            return prefs.getBoolean(n, false);
        }
        @JavascriptInterface public void setFlag(String k, final String n, final boolean v) {
            if (!ok(k)) return;
            if (!PAGE_FLAGS.contains(n)) return;
            runOnUiThread(() -> {
                prefs.edit().putBoolean(n, v).apply();
                if (n.equals("btmic") && v && Build.VERSION.SDK_INT >= 31 && checkSelfPermission("android.permission.BLUETOOTH_CONNECT") != PackageManager.PERMISSION_GRANTED)
                    requestPermissions(new String[]{"android.permission.BLUETOOTH_CONNECT"}, REQ_WAKE);
            });
        }
        @JavascriptInterface public String micInfo(String k) {
            if (!ok(k)) return "";
            try { return MicRoute.describe(MainActivity.this, prefs.getBoolean("btmic", false)); } catch (Exception e) { return "phone microphone"; }
        }
        @JavascriptInterface public boolean isAssistant(String k) {
            if (!ok(k)) return false;
            try { android.app.role.RoleManager rm = (android.app.role.RoleManager) getSystemService(ROLE_SERVICE); return rm.isRoleHeld(android.app.role.RoleManager.ROLE_ASSISTANT); } catch (Exception e) { return false; }
        }
        @JavascriptInterface public void setAssistant(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> openAssistantSettings());
        }
        @JavascriptInterface public void trainStart(String k) {
            if (!ok(k)) return;
            runOnUiThread(() -> {
                if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) { requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC); return; }
                WakeTrainer.start(MainActivity.this, web, MainActivity.this);
            });
        }
        @JavascriptInterface public void trainReset(String k) {
            if (!ok(k)) return;
            WakeTrainer.reset(MainActivity.this);
        }
        @JavascriptInterface public String trainInfo(String k) {
            if (!ok(k)) return "";
            return "{\"trained\":" + prefs.getInt("trained", 0) + ",\"aliases\":" + JSONObject.quote(prefs.getString("aliases", "")) + ",\"gate\":" + prefs.getFloat("gate", 0.012f) + "}";
        }
        @JavascriptInterface public void retry(String k) {
            if (!ok(k)) return;
            runOnUiThread(MainActivity.this::reload);
        }
        @JavascriptInterface public void changeAddress(String k) {
            if (!ok(k)) return;
            runOnUiThread(MainActivity.this::askAddress);
        }
    }

    void ensureLink() {
        if (!prefs.getBoolean("phonectl", false)) return;
        if (!PhoneLink.running) startForegroundService(new Intent(this, LinkService.class));
    }

    // board #685 quirk-assistant-role-by-settings
    void openAssistantSettings() {
        Toast.makeText(this, "Tap \"Digital assistant app\" and choose Rosie.", Toast.LENGTH_LONG).show();
        try { startActivity(new Intent(Settings.ACTION_VOICE_INPUT_SETTINGS)); }
        catch (Exception e) { try { startActivity(new Intent(Settings.ACTION_MANAGE_DEFAULT_APPS_SETTINGS)); } catch (Exception ignored) { } }
    }

    void doFix(String code) {
        try {
            switch (code) {
                case "perm_mic": requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_MIC + 20); break;
                case "perm_notif": if (Build.VERSION.SDK_INT >= 33) requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_MIC + 21); break;
                case "perm_phone": requestPermissions(PHONE_PERMS, REQ_PHONE); break;
                case "battery": startActivity(new Intent(Settings.ACTION_REQUEST_IGNORE_BATTERY_OPTIMIZATIONS, Uri.parse("package:" + getPackageName()))); break;
                case "overlay": startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName()))); break;
                case "notif_access": startActivity(new Intent(Settings.ACTION_NOTIFICATION_LISTENER_SETTINGS)); break;
                case "accessibility": startActivity(new Intent(Settings.ACTION_ACCESSIBILITY_SETTINGS)); break;
                case "assistant": openAssistantSettings(); break;
                case "phonectl": prefs.edit().putBoolean("phonectl", true).apply(); ensureLink(); requestPermissions(PHONE_PERMS, REQ_PHONE); break;
                case "wake": prefs.edit().putBoolean("wake", true).apply(); askedOverlay = false; ensureWake(); break;
                default: break;
            }
        } catch (Exception e) { Toast.makeText(this, "Could not open that screen: " + e.getMessage(), Toast.LENGTH_LONG).show(); }
    }

    void ensureWake() {
        if (!prefs.getBoolean("wake", false)) return;
        if (checkSelfPermission(Manifest.permission.RECORD_AUDIO) != PackageManager.PERMISSION_GRANTED) { requestPermissions(new String[]{Manifest.permission.RECORD_AUDIO}, REQ_WAKE); return; }
        if (Build.VERSION.SDK_INT >= 33 && checkSelfPermission("android.permission.POST_NOTIFICATIONS") != PackageManager.PERMISSION_GRANTED) { requestPermissions(new String[]{"android.permission.POST_NOTIFICATIONS"}, REQ_WAKE); return; }
        if (!Settings.canDrawOverlays(this) && !askedOverlay) {
            askedOverlay = true;
            Toast.makeText(this, "Turn on \"Allow display over other apps\" for Rosie so she can open when you say Hey Rosie.", Toast.LENGTH_LONG).show();
            try { startActivity(new Intent(Settings.ACTION_MANAGE_OVERLAY_PERMISSION, Uri.parse("package:" + getPackageName()))); } catch (Exception ignored) { }
            return;
        }
        if (!WakeService.running) startForegroundService(new Intent(this, WakeService.class));
    }

    @Override public void onRequestPermissionsResult(int code, String[] perms, int[] res) {
        web.evaluateJavascript("setTimeout(function(){ window.onAppResumeWizard && window.onAppResumeWizard(); }, 400)", null);
        if (code == REQ_PHONE) { web.evaluateJavascript("window.onAppResume && window.onAppResume()", null); return; }
        if (code == REQ_WAKE) {
            if (res.length == 0 || res[0] != PackageManager.PERMISSION_GRANTED) {
                prefs.edit().putBoolean("wake", false).apply();
                Toast.makeText(this, "Hey Rosie needs that permission, so it is off. You can turn it on again in Settings.", Toast.LENGTH_LONG).show();
                ensureLink(); return;
            }
            ensureWake(); ensureLink(); return;
        }
        if (code == REQ_MIC && pendingMic != null) {
            if (res.length > 0 && res[0] == PackageManager.PERMISSION_GRANTED) pendingMic.grant(pendingMic.getResources()); else pendingMic.deny();
            pendingMic = null;
        }
    }

    @Override protected void onActivityResult(int code, int result, Intent data) {
        if (code == 77) { web.evaluateJavascript("window.onAppResume && window.onAppResume()", null); return; }
        if (code == REQ_FILE && fileCallback != null) {
            Uri[] picked = WebChromeClient.FileChooserParams.parseResult(result, data);
            if (result == RESULT_OK && data != null && data.getClipData() != null) {
                picked = new Uri[data.getClipData().getItemCount()];
                for (int n = 0; n < picked.length; n++) picked[n] = data.getClipData().getItemAt(n).getUri();
            }
            fileCallback.onReceiveValue(picked);
            fileCallback = null;
        }
    }

    @Override public void onBackPressed() { if (web.canGoBack()) web.goBack(); else super.onBackPressed(); }
    @Override protected void onSaveInstanceState(Bundle b) { super.onSaveInstanceState(b); web.saveState(b); }
    @Override protected void onResume() {
        super.onResume(); visible = true; web.onResume();
        ensureWake();
        ensureLink();
        if (offline) reload();
        web.evaluateJavascript("window.onAppResume && window.onAppResume(); setTimeout(function(){ window.onAppResumeWizard && window.onAppResumeWizard(); }, 600)", null);
    }
    @Override protected void onPause() { visible = false; later.removeCallbacks(autoRetry); CookieManager.getInstance().flush(); web.onPause(); super.onPause(); }
}
