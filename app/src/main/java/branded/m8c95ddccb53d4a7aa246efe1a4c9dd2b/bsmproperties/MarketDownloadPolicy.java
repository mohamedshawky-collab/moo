package branded.m8c95ddccb53d4a7aa246efe1a4c9dd2b.bsmproperties;

import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URI;
import java.net.URISyntaxException;
import java.util.Base64;
import java.util.Locale;
import java.util.function.BooleanSupplier;

/** The production app's first-party download boundary, independent of WebView parsing. */
final class MarketDownloadPolicy {
    static final long MAX_BYTES = 100L * 1024 * 1024;
    static final int CHUNK_BYTES = 64 * 1024;
    static final int MAX_BASE64_LENGTH = 4 * ((CHUNK_BYTES + 2) / 3);
    static final int MAX_REDIRECTS = 5;
    static final long IDLE_TIMEOUT_MS = 15_000;

    private MarketDownloadPolicy() {}

    static String origin(String value) {
        if (value == null) return null;
        try {
            URI uri = new URI(value);
            String host = uri.getHost();
            if (!"https".equalsIgnoreCase(uri.getScheme()) || uri.getRawUserInfo() != null
                    || host == null || uri.getPort() != -1 && uri.getPort() != 443) return null;
            host = host.toLowerCase(Locale.ROOT);
            if (!host.equals("bsm-properties.com") && !host.equals("www.bsm-properties.com")) return null;
            return "https://" + host;
        } catch (URISyntaxException | IllegalArgumentException ignored) {
            return null;
        }
    }

    static boolean isTrustedHttps(String value) {
        return origin(value) != null;
    }

    static boolean isBlobForOrigin(String value, String ownerOrigin) {
        if (value == null || ownerOrigin == null || !value.startsWith("blob:")) return false;
        String embedded = value.substring(5);
        try {
            URI uri = new URI(embedded);
            return ownerOrigin.equals(origin(embedded)) && uri.getRawQuery() == null
                    && uri.getRawFragment() == null && uri.getRawPath() != null
                    && uri.getRawPath().length() > 1;
        } catch (URISyntaxException ignored) {
            return false;
        }
    }

    static String redirectTarget(String current, String location) throws IOException {
        if (location == null || location.length() > 16_384) throw new IOException("Invalid redirect");
        try {
            String target = new URI(current).resolve(new URI(location)).toString();
            if (!isTrustedHttps(target)) throw new IOException("Download left the trusted site");
            return target;
        } catch (URISyntaxException | IllegalArgumentException error) {
            throw new IOException("Invalid redirect", error);
        }
    }

    static String mimeType(String mime) {
        if (mime == null) return "application/octet-stream";
        String value = mime.split(";", 2)[0].trim().toLowerCase(Locale.ROOT);
        return value.length() <= 128 && value.matches("[a-z0-9!#$&^_.+-]+/[a-z0-9!#$&^_.+-]+")
                ? value : "application/octet-stream";
    }

    static String filename(String suggested, String mime) {
        String value = suggested == null ? "" : suggested;
        value = value.replaceAll("[\\p{Cntrl}\\\\/:*?\"<>|\\u200e\\u200f\\u202a-\\u202e\\u2066-\\u2069]", "_").trim();
        value = value.replaceAll("^\\.+", "").replaceAll("[. ]+$", "");
        if (value.isEmpty()) value = "BSM-MARKET-document";
        String extension = switch (mimeType(mime)) {
            case "application/pdf" -> ".pdf";
            case "image/png" -> ".png";
            case "image/jpeg" -> ".jpg";
            case "image/webp" -> ".webp";
            default -> "";
        };
        if (!extension.isEmpty() && !value.toLowerCase(Locale.ROOT).endsWith(extension)) {
            if (value.toLowerCase(Locale.ROOT).endsWith(".bin")) value = value.substring(0, value.length() - 4);
            value += extension;
        }
        int count = value.codePointCount(0, value.length());
        if (count > 120) {
            String suffix = extension.isEmpty() ? "" : extension;
            value = value.substring(0, value.offsetByCodePoints(0, 120 - suffix.length())) + suffix;
        }
        return value;
    }

    static long copy(InputStream input, OutputStream output, long expected,
                     BooleanSupplier cancelled) throws IOException {
        if (expected > MAX_BYTES) throw new IOException("Download too large");
        byte[] buffer = new byte[CHUNK_BYTES];
        long total = 0;
        int read;
        while ((read = input.read(buffer)) != -1) {
            if (cancelled.getAsBoolean()) throw new IOException("Download cancelled");
            if (read == 0) continue;
            if (total > MAX_BYTES - read || expected >= 0 && total > expected - read)
                throw new IOException("Download exceeded its size");
            output.write(buffer, 0, read);
            total += read;
        }
        if (cancelled.getAsBoolean() || expected >= 0 && total != expected)
            throw new IOException("Incomplete download");
        return total;
    }

    /** Metadata and byte accounting are checked before data can enter a document. */
    static final class BlobBytes {
        private long expected = -1;
        private long received;
        private boolean complete;

        void metadata(long size) throws IOException {
            if (expected != -1 || size < 0 || size > MAX_BYTES || complete)
                throw new IOException("Invalid blob metadata");
            expected = size;
        }

        byte[] chunk(String encoded) throws IOException {
            if (expected < 0 || complete || encoded == null || encoded.isEmpty()
                    || encoded.length() > MAX_BASE64_LENGTH) throw new IOException("Invalid blob chunk");
            final byte[] bytes;
            try { bytes = Base64.getDecoder().decode(encoded); }
            catch (IllegalArgumentException error) { throw new IOException("Invalid blob encoding", error); }
            if (bytes.length == 0 || bytes.length > CHUNK_BYTES || received > expected - bytes.length)
                throw new IOException("Blob exceeded its size");
            received += bytes.length;
            return bytes;
        }

        void finish() throws IOException {
            if (complete || expected < 0 || expected != received) throw new IOException("Incomplete blob");
            complete = true;
        }
    }
}
