package app.rosie.assistant;

import java.util.Locale;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

public final class Trust {
    public static final String NATIVE = "_rosieNative";
    private static final Pattern URL = Pattern.compile("^(https?)://([^/?#\\\\@\\s]+)(?:[/?#].*)?$", Pattern.CASE_INSENSITIVE | Pattern.DOTALL);
    private static final Pattern AUTHORITY = Pattern.compile("^(\\[[0-9a-f:.]+\\]|[a-z0-9._-]+)(?::([0-9]{1,5}))?$");

    private Trust() { }

    public static String origin(String url) {
        if (url == null) return "";
        Matcher u = URL.matcher(url);
        if (!u.matches()) return "";
        String scheme = u.group(1).toLowerCase(Locale.ROOT);
        Matcher a = AUTHORITY.matcher(u.group(2).toLowerCase(Locale.ROOT));
        if (!a.matches()) return "";
        int usual = scheme.equals("https") ? 443 : 80;
        int port = a.group(2) == null ? usual : Integer.parseInt(a.group(2));
        return scheme + "://" + a.group(1) + (port == usual ? "" : ":" + port);
    }

    public static boolean same(String base, String url) {
        String o = origin(base);
        return !o.isEmpty() && o.equals(origin(url));
    }

    public static String host(String url) {
        return origin(url).replaceFirst("^https?://", "").replaceFirst(":[0-9]+$", "");
    }

    public static String shim(String origin, String token, String[] names) {
        StringBuilder list = new StringBuilder();
        for (String n : names) list.append(list.length() == 0 ? "" : ",").append('\'').append(n).append('\'');
        return "(function(){if(location.origin!=='" + origin + "'||window.AndroidBridge)return;var r=window." + NATIVE + ";if(!r)return;var b={};"
                + "[" + list + "].forEach(function(n){b[n]=function(){return r[n].apply(r,['" + token + "'].concat([].slice.call(arguments)));};});"
                + "window.AndroidBridge=b;window.dispatchEvent(new Event('rosie-bridge'));})();";
    }
}
