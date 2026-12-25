package app.rosie.assistant;

public final class Retry {
    public static int count(int failed, long ranMs) {
        return ranMs > 60000 ? 0 : failed;
    }

    public static long delay(int failed) {
        return failed < 5 ? 1000L << failed : -1;
    }
}
