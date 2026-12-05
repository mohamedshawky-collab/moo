package branded.m8c95ddccb53d4a7aa246efe1a4c9dd2b.bsmproperties;

import android.app.Activity;
import android.content.Intent;
import android.graphics.Bitmap;
import android.net.Uri;
import android.view.View;
import android.view.ViewGroup;
import android.webkit.WebResourceRequest;
import android.webkit.WebResourceResponse;
import android.webkit.WebView;
import android.webkit.WebViewClient;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import org.json.JSONObject;
import org.junit.Test;
import org.junit.runner.RunWith;
import java.io.ByteArrayInputStream;
import java.io.ByteArrayOutputStream;
import java.io.IOException;
import java.io.OutputStream;
import java.nio.charset.StandardCharsets;
import java.util.Base64;
import java.util.concurrent.CountDownLatch;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;
import java.util.concurrent.atomic.AtomicReference;
import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class MarketDownloadTest {
    @Test public void rejectsExternalSourcesRedirectsAndCrossOriginBlobs() throws Exception {
        String apex = "https://bsm-properties.com";
        assertEquals(apex, MarketDownloadPolicy.origin(apex + ":443/private/file.pdf"));
        assertTrue(MarketDownloadPolicy.isBlobForOrigin("blob:" + apex + "/id", apex));
        assertFalse(MarketDownloadPolicy.isBlobForOrigin("blob:https://www.bsm-properties.com/id", apex));
        assertFalse(MarketDownloadPolicy.isBlobForOrigin("blob:https://evil.example/id", apex));
        assertFalse(MarketDownloadPolicy.isBlobForOrigin("blob:null/id", apex));
        assertFalse(MarketDownloadPolicy.isBlobForOrigin("blob:" + apex + "/id?another-file", apex));
        for (String url : new String[]{"http://bsm-properties.com/x", "file:///private/key", "content://documents/1",
                "https://user@bsm-properties.com/x", "https://bsm-properties.com:444/x",
                "https://bsm-properties.com.evil.example/x", "https://bsm-properties.com\\@evil.example/x",
                "https://bsm-properties.com%2f.evil.example/x"}) {
            assertFalse(url, MarketDownloadPolicy.isTrustedHttps(url));
            expectIOException(() -> MarketDownloadPolicy.redirectTarget(apex + "/start", url));
        }
        assertEquals(apex + "/document.pdf", MarketDownloadPolicy.redirectTarget(apex + "/start", "/document.pdf"));
        assertEquals("https://www.bsm-properties.com/file", MarketDownloadPolicy.redirectTarget(apex, "//www.bsm-properties.com/file"));
        expectIOException(() -> MarketDownloadPolicy.redirectTarget(apex, "//evil.example/private"));
        String filename = MarketDownloadPolicy.filename("../../private\\file\u202epdf.exe\n", "application/pdf");
        assertFalse(filename.contains("/"));
        assertFalse(filename.contains("\\"));
        assertFalse(filename.contains("\u202e"));
        assertFalse(filename.contains("\n"));
        assertTrue(filename.endsWith(".pdf"));
    }

    @Test public void byteLimitsRejectOversizeAndTruncatedFilesBeforeCompletion() throws Exception {
        MarketDownloadPolicy.BlobBytes bytes = new MarketDownloadPolicy.BlobBytes();
        expectIOException(() -> bytes.chunk("AA=="));
        expectIOException(() -> bytes.metadata(MarketDownloadPolicy.MAX_BYTES + 1));
        bytes.metadata(3);
        expectIOException(() -> bytes.metadata(3));
        assertArrayEquals(new byte[]{1, 2}, bytes.chunk("AQI="));
        expectIOException(bytes::finish);
        expectIOException(() -> bytes.chunk("AwQ="));
        assertArrayEquals(new byte[]{3}, bytes.chunk("Aw=="));
        bytes.finish();
        expectIOException(() -> bytes.chunk("AA=="));
        expectIOException(bytes::finish);
        MarketDownloadPolicy.BlobBytes oversizedChunk = new MarketDownloadPolicy.BlobBytes();
        oversizedChunk.metadata(MarketDownloadPolicy.MAX_BYTES);
        String encoded = Base64.getEncoder().encodeToString(new byte[MarketDownloadPolicy.CHUNK_BYTES + 1]);
        expectIOException(() -> oversizedChunk.chunk(encoded));
        expectIOException(() -> oversizedChunk.chunk("A!A="));
        ByteArrayOutputStream output = new ByteArrayOutputStream();
        expectIOException(() -> MarketDownloadPolicy.copy(new ByteArrayInputStream(new byte[]{1, 2, 3}), output, 2, () -> false));
        assertEquals(0, output.size());
        expectIOException(() -> MarketDownloadPolicy.copy(new ByteArrayInputStream(new byte[]{1}), output, 2, () -> false));
        expectIOException(() -> MarketDownloadPolicy.copy(new ByteArrayInputStream(new byte[]{1}), new ByteArrayOutputStream(), -1, () -> true));
    }

    @Test public void pdfAndPngSurviveObjectUrlRevocationWhileSaveAsIsOpen() throws Exception {
        for (String mime : new String[]{"application/pdf", "image/png"}) {
            try (Fixture fixture = new Fixture()) {
                fixture.createBlobAndRequest(mime, false);
                assertTrue("A bounded Blob must be captured before showing Save As", fixture.chosen.await(10, TimeUnit.SECONDS));
                assertEquals(Intent.ACTION_CREATE_DOCUMENT, fixture.pickerIntent.get().getAction());
                assertEquals(mime, fixture.pickerIntent.get().getType());
                assertEquals("No native document stream before the user chooses a destination", 0, fixture.store.opens.get());
                CountDownLatch revoked = new CountDownLatch(1);
                long deadline = System.nanoTime() + TimeUnit.SECONDS.toNanos(5);
                while (System.nanoTime() < deadline && revoked.getCount() != 0) {
                    fixture.main(() -> fixture.web.get().evaluateJavascript("window.fixtureBlobRevoked === true", value -> {
                        if ("true".equals(value)) revoked.countDown();
                    }));
                    revoked.await(100, TimeUnit.MILLISECONDS);
                }
                assertEquals("The website must revoke its URL before Save As returns", 0, revoked.getCount());
                fixture.main(() -> fixture.controller.get().destinationResult(Activity.RESULT_OK,
                        new Intent().setData(Uri.parse("content://bsm.test.documents/result"))));
                assertTrue("The whole file must finish after URL revocation", fixture.finished.await(10, TimeUnit.SECONDS));
                assertTrue(fixture.lastNotice.get(), fixture.lastNotice.get().contains("File saved"));
                assertArrayEquals(Fixture.PAYLOAD, fixture.store.bytes.toByteArray());
                assertEquals(1, fixture.store.opens.get());
                assertEquals(0, fixture.store.deletes.get());
            }
        }
    }

    @Test public void stalePickerResultCannotSaveOrAuthorizeAnotherDownload() throws Exception {
        try (Fixture fixture = new Fixture()) {
            fixture.main(() -> {
                MarketDownloadController download = fixture.controller.get();
                download.request("https://bsm-properties.com/private/a.pdf", "test", null, "application/pdf", 3);
                // A second request cancels the first, but cannot reuse its pending chooser.
                download.request("https://bsm-properties.com/private/b.pdf", "test", null, "application/pdf", 3);
                download.navigationStarted();
                download.destinationResult(Activity.RESULT_OK, new Intent().setData(Uri.parse("content://bsm.test.documents/stale")));
            });
            assertTrue(fixture.store.deleted.await(10, TimeUnit.SECONDS));
            assertEquals(1, fixture.chooserCount.get());
            assertEquals(0, fixture.store.opens.get());
        }
    }

    @Test public void unsolicitedPortBytesNeverOpenADocument() throws Exception {
        try (Fixture fixture = new Fixture()) {
            fixture.createBlobAndRequest("application/pdf", true);
            assertTrue(fixture.finished.await(10, TimeUnit.SECONDS));
            assertTrue(fixture.lastNotice.get(), fixture.lastNotice.get().contains("Download incomplete"));
            assertEquals(0, fixture.chooserCount.get());
            assertEquals(0, fixture.store.opens.get());
        }
    }

    private interface IoAction { void run() throws IOException; }
    private static void expectIOException(IoAction action) throws Exception {
        try { action.run(); fail("An invalid transfer must be rejected"); }
        catch (IOException expected) { /* expected */ }
    }

    private static final class Store implements MarketDownloadController.DocumentStore {
        final AtomicInteger opens = new AtomicInteger();
        final AtomicInteger deletes = new AtomicInteger();
        final CountDownLatch deleted = new CountDownLatch(1);
        final ByteArrayOutputStream bytes = new ByteArrayOutputStream();
        @Override public OutputStream open(Uri destination) { opens.incrementAndGet(); return bytes; }
        @Override public void delete(Uri destination) { deletes.incrementAndGet(); deleted.countDown(); }
    }

    private static final class Fixture implements AutoCloseable {
        static final byte[] PAYLOAD = new byte[150_001];
        static { for (int i = 0; i < PAYLOAD.length; i++) PAYLOAD[i] = (byte) (i % 251); }
        final ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class);
        final AtomicReference<WebView> web = new AtomicReference<>();
        final AtomicReference<MarketDownloadController> controller = new AtomicReference<>();
        final AtomicReference<Intent> pickerIntent = new AtomicReference<>();
        final AtomicInteger chooserCount = new AtomicInteger();
        final AtomicReference<String> lastNotice = new AtomicReference<>();
        final CountDownLatch chosen = new CountDownLatch(1);
        final CountDownLatch finished = new CountDownLatch(1);
        final Store store = new Store();

        Fixture() throws Exception {
            CountDownLatch loaded = new CountDownLatch(1);
            String url = "https://bsm-properties.com/__android-test__/downloads";
            scenario.onActivity(activity -> {
                WebView view = findWebView(activity.getWindow().getDecorView());
                web.set(view);
                view.stopLoading();
                MarketDownloadController download = new MarketDownloadController(view, intent -> {
                    chooserCount.incrementAndGet(); pickerIntent.set(intent); chosen.countDown();
                }, store, message -> { lastNotice.set(message); finished.countDown(); });
                controller.set(download);
                WebViewClient original = view.getWebViewClient();
                view.setWebViewClient(new WebViewClient() {
                    @Override public WebResourceResponse shouldInterceptRequest(WebView source, WebResourceRequest request) {
                        String html = url.equals(request.getUrl().toString()) ? "<html><body id='fixture'>Downloads</body></html>" : "";
                        return new WebResourceResponse("text/html", "UTF-8", new ByteArrayInputStream(html.getBytes(StandardCharsets.UTF_8)));
                    }
                    @Override public void onPageStarted(WebView source, String target, Bitmap favicon) {
                        original.onPageStarted(source, target, favicon);
                        download.navigationStarted();
                    }
                    @Override public void onPageFinished(WebView source, String target) {
                        original.onPageFinished(source, target);
                        if (!url.equals(target) || !url.equals(source.getUrl())) return;
                        source.evaluateJavascript("document.getElementById('fixture') !== null", ready -> {
                            if ("true".equals(ready)) loaded.countDown();
                        });
                    }
                });
                view.loadUrl(url);
            });
            assertTrue("The HTTPS document fixture must load", loaded.await(15, TimeUnit.SECONDS));
        }

        void createBlobAndRequest(String mime, boolean sendPrematureChunk) {
            String attack = sendPrematureChunk ? "window.addEventListener('message',e=>{if(e.ports&&e.ports[0])e.ports[0].postMessage(JSON.stringify({type:'chunk',data:'AA=='}));},{once:true});" : "";
            String script = "(()=>{" + attack + "const a=new Uint8Array(150001);for(let i=0;i<a.length;i++)a[i]=i%251;"
                    + "const u=URL.createObjectURL(new Blob([a],{type:" + JSONObject.quote(mime) + "}));"
                    + "window.fixtureBlobRevoked=false;setTimeout(()=>{URL.revokeObjectURL(u);window.fixtureBlobRevoked=true;},1000);return u;})()";
            main(() -> web.get().evaluateJavascript(script, value -> {
                try {
                    String url = new org.json.JSONArray("[" + value + "]").getString(0);
                    controller.get().request(url, "fixture", null, mime, PAYLOAD.length);
                } catch (Exception error) { throw new AssertionError(error); }
            }));
        }

        void main(Runnable action) { scenario.onActivity(activity -> action.run()); }
        @Override public void close() {
            scenario.onActivity(activity -> controller.get().destroy());
            scenario.close();
        }
    }

    private static WebView findWebView(View view) {
        if (view instanceof WebView) return (WebView) view;
        if (view instanceof ViewGroup) for (int i = 0; i < ((ViewGroup) view).getChildCount(); i++) {
            WebView found = findWebView(((ViewGroup) view).getChildAt(i));
            if (found != null) return found;
        }
        return null;
    }
}
