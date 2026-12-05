package branded.m8c95ddccb53d4a7aa246efe1a4c9dd2b.bsmproperties;

import android.app.Activity;
import android.content.ActivityNotFoundException;
import android.content.Context;
import android.content.Intent;
import android.net.Uri;
import android.os.Handler;
import android.os.Looper;
import android.provider.DocumentsContract;
import android.webkit.CookieManager;
import android.webkit.URLUtil;
import android.webkit.WebMessage;
import android.webkit.WebMessagePort;
import android.webkit.WebView;
import android.widget.Toast;
import org.json.JSONException;
import org.json.JSONObject;
import java.io.BufferedOutputStream;
import java.io.IOException;
import java.io.InputStream;
import java.io.OutputStream;
import java.net.URL;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.function.Consumer;
import javax.net.ssl.HttpsURLConnection;

/** Saves only user-selected documents; never exposes a Java object to JavaScript. */
final class MarketDownloadController {
    interface DocumentStore {
        OutputStream open(Uri destination) throws IOException;
        void delete(Uri destination);
    }

    private static final String BLOB_SCRIPT = """
            (() => {
              if (window.__bsmMarketDocumentTransfer) return true;
              window.__bsmMarketDocumentTransfer = true;
              window.addEventListener('message', async (event) => {
                let request;
                try { request = JSON.parse(event.data); } catch (_) { return; }
                const port = event.ports && event.ports.length === 1 && event.ports[0];
                if (!port || !request || request.type !== 'BSM_DOCUMENT_REQUEST') return;
                const read = blob => blob.arrayBuffer ? blob.arrayBuffer() : new Promise((resolve, reject) => {
                  const reader = new FileReader();
                  reader.onload = () => resolve(reader.result);
                  reader.onerror = () => reject(new Error('Cannot read file'));
                  reader.readAsArrayBuffer(blob);
                });
                const send = (data, timeout = 15000) => new Promise((resolve, reject) => {
                  const timer = setTimeout(() => reject(new Error('Transfer timed out')), timeout);
                  port.onmessage = reply => {
                    clearTimeout(timer);
                    reply.data === 'ack' ? resolve() : reject(new Error('Transfer rejected'));
                  };
                  port.postMessage(JSON.stringify(data));
                });
                try {
                  if (typeof request.url !== 'string' || !request.url.startsWith('blob:')
                      || new URL(request.url).origin !== location.origin) throw new Error('Invalid source');
                  const response = await fetch(request.url);
                  const blob = await response.blob();
                  if (blob.size > 104857600) throw new Error('File too large');
                  // Keep this Blob alive while Android's Save As picker is open. The page
                  // revokes its object URL after one second; no file bytes leave JS yet.
                  await send({type: 'meta', size: blob.size}, 300000);
                  for (let offset = 0; offset < blob.size; offset += 65536) {
                    const bytes = new Uint8Array(await read(blob.slice(offset, offset + 65536)));
                    let binary = '';
                    for (let i = 0; i < bytes.length; i += 8192)
                      binary += String.fromCharCode.apply(null, bytes.subarray(i, i + 8192));
                    await send({type: 'chunk', data: btoa(binary)});
                  }
                  port.postMessage(JSON.stringify({type: 'done'}));
                } catch (_) {
                  try { port.postMessage(JSON.stringify({type: 'error'})); } catch (_) {}
                } finally { port.close(); }
              });
              return true;
            })();
            """;

    private final WebView webView;
    private final Consumer<Intent> chooseDestination;
    private final DocumentStore documents;
    private final Consumer<String> notice;
    private final Handler main = new Handler(Looper.getMainLooper());
    // Only one transfer and one unacknowledged chunk are admitted at a time.
    private final ExecutorService writer = Executors.newSingleThreadExecutor();
    private Transfer active;
    private long documentGeneration;
    private boolean destroyed;

    MarketDownloadController(Context context, WebView view, Consumer<Intent> picker) {
        this(view, picker, new DocumentStore() {
            @Override public OutputStream open(Uri uri) throws IOException {
                OutputStream stream = context.getContentResolver().openOutputStream(uri, "w");
                if (stream == null) throw new IOException("Document unavailable");
                return new BufferedOutputStream(stream, 32 * 1024);
            }

            @Override public void delete(Uri uri) {
                try {
                    if (DocumentsContract.isDocumentUri(context, uri)) {
                        DocumentsContract.deleteDocument(context.getContentResolver(), uri);
                    } else {
                        context.getContentResolver().delete(uri, null, null);
                    }
                } catch (Exception ignored) {
                    // A provider may retain an empty/partial document after cancellation.
                }
            }
        }, message -> Toast.makeText(context, message, Toast.LENGTH_LONG).show());
    }

    MarketDownloadController(WebView view, Consumer<Intent> picker, DocumentStore store,
                             Consumer<String> notification) {
        webView = view;
        chooseDestination = picker;
        documents = store;
        notice = notification;
    }

    void request(String url, String userAgent, String contentDisposition, String mime, long size) {
        if (destroyed) return;
        if (active != null) {
            active.cancelled = true;
            finish(active, false);
            notice.accept("أُلغي التنزيل السابق. أغلق نافذة الحفظ ثم أعد المحاولة · Previous download cancelled. Close the save dialog and retry");
            return;
        }
        String origin = MarketDownloadPolicy.origin(webView.getUrl());
        boolean blob = MarketDownloadPolicy.isBlobForOrigin(url, origin);
        if (origin == null || !blob && !MarketDownloadPolicy.isTrustedHttps(url)
                || size > MarketDownloadPolicy.MAX_BYTES) {
            notice.accept("تعذر تنزيل هذا الملف · This file cannot be downloaded");
            return;
        }
        String type = MarketDownloadPolicy.mimeType(mime);
        String name = MarketDownloadPolicy.filename(URLUtil.guessFileName(url, contentDisposition, type), type);
        Transfer transfer = new Transfer(url, origin, userAgent, blob, documentGeneration, type, name);
        active = transfer;
        if (blob) startBlob(transfer);
        else choose(transfer);
    }

    private void choose(Transfer transfer) {
        if (!bound(transfer)) { finish(transfer, false); return; }
        transfer.awaitingDestination = true;
        Intent intent = new Intent(Intent.ACTION_CREATE_DOCUMENT).addCategory(Intent.CATEGORY_OPENABLE)
                .setType(transfer.mime).putExtra(Intent.EXTRA_TITLE, transfer.name)
                .addFlags(Intent.FLAG_GRANT_WRITE_URI_PERMISSION);
        try { chooseDestination.accept(intent); }
        catch (ActivityNotFoundException | SecurityException error) {
            transfer.awaitingDestination = false;
            finish(transfer, false);
            notice.accept("تعذر فتح مكان الحفظ · A save destination could not be opened");
        }
    }

    void destinationResult(int resultCode, Intent result) {
        if (destroyed) return;
        Uri destination = resultCode == Activity.RESULT_OK && result != null ? result.getData() : null;
        Transfer transfer = active;
        if (transfer == null || !transfer.awaitingDestination) {
            // A recreated Activity must not recover an unbound URL from an old picker.
            if (!destroyed && safeDestination(destination)) writer.execute(() -> documents.delete(destination));
            return;
        }
        transfer.awaitingDestination = false;
        if (!safeDestination(destination)) {
            finish(transfer, false);
            return;
        }
        transfer.destination = destination;
        if (!bound(transfer)) { finish(transfer, false); return; }
        if (transfer.blob) {
            transfer.writing = true;
            touch(transfer);
            writer.execute(() -> {
                try {
                    if (transfer.cancelled) throw new IOException("Cancelled");
                    transfer.output = documents.open(transfer.destination);
                    main.post(() -> {
                        transfer.outputReady = true;
                        acknowledge(transfer);
                    });
                } catch (Exception error) { main.post(() -> finish(transfer, false)); }
            });
        }
        else writer.execute(() -> downloadHttps(transfer));
    }

    void navigationStarted() {
        documentGeneration++;
        if (active != null) {
            active.cancelled = true;
            // The picker owns its window; wait for its result before cleaning its output.
            if (!active.awaitingDestination) finish(active, false);
            else releaseBlob(active);
        }
    }

    void destroy() {
        destroyed = true;
        navigationStarted();
        writer.shutdown();
    }

    private boolean bound(Transfer transfer) {
        return !destroyed && active == transfer && !transfer.cancelled
                && transfer.generation == documentGeneration
                && transfer.origin.equals(MarketDownloadPolicy.origin(webView.getUrl()));
    }

    private static boolean safeDestination(Uri uri) {
        return uri != null && "content".equals(uri.getScheme()) && uri.getAuthority() != null
                && !uri.getAuthority().isEmpty();
    }

    private void startBlob(Transfer transfer) {
        if (!bound(transfer)) { finish(transfer, false); return; }
        try {
            WebMessagePort[] ports = webView.createWebMessageChannel();
            transfer.port = ports[0];
            transfer.peer = ports[1];
            transfer.port.setWebMessageCallback(new WebMessagePort.WebMessageCallback() {
                @Override public void onMessage(WebMessagePort port, WebMessage message) {
                    receive(transfer, message);
                }
            }, main);
            touch(transfer);
            webView.evaluateJavascript(BLOB_SCRIPT, installed -> {
                if (!bound(transfer) || transfer.finishing || !"true".equals(installed)) {
                    finish(transfer, false);
                    return;
                }
                try {
                    JSONObject request = new JSONObject().put("type", "BSM_DOCUMENT_REQUEST").put("url", transfer.url);
                    webView.postWebMessage(new WebMessage(request.toString(), new WebMessagePort[]{transfer.peer}),
                            Uri.parse(transfer.origin));
                    transfer.peer = null; // Ownership moved into the selected top-level document.
                } catch (JSONException | IllegalArgumentException | IllegalStateException error) {
                    finish(transfer, false);
                }
            });
        } catch (IllegalArgumentException | IllegalStateException error) {
            finish(transfer, false);
        }
    }

    private void receive(Transfer transfer, WebMessage message) {
        WebMessagePort[] receivedPorts = message == null ? null : message.getPorts();
        if (receivedPorts != null && receivedPorts.length != 0) {
            for (WebMessagePort port : receivedPorts) closePort(port);
            finish(transfer, false);
            return;
        }
        if (transfer.finishing) return;
        if (!bound(transfer) || transfer.writing || message == null || message.getData() == null
                || message.getData().length() > MarketDownloadPolicy.MAX_BASE64_LENGTH + 128) {
            finish(transfer, false);
            return;
        }
        try {
            JSONObject data = new JSONObject(message.getData());
            String type = data.getString("type");
            if ("meta".equals(type)) {
                Object size = data.get("size");
                if (data.length() != 2 || !(size instanceof Number)
                        || ((Number) size).doubleValue() != ((Number) size).longValue())
                    throw new IOException("Invalid metadata");
                transfer.bytes.metadata(((Number) size).longValue());
                // Capture before the website revokes the URL. Acknowledgement is withheld
                // until the user has chosen a document and its stream has opened.
                main.removeCallbacks(transfer.timeout);
                main.postDelayed(transfer.timeout, 300_000);
                choose(transfer);
            } else if ("chunk".equals(type)) {
                if (!transfer.outputReady || transfer.awaitingDestination || data.length() != 2
                        || !(data.get("data") instanceof String)) throw new IOException("Invalid chunk");
                byte[] chunk = transfer.bytes.chunk(data.getString("data"));
                transfer.writing = true;
                writer.execute(() -> {
                    try {
                        if (transfer.cancelled || transfer.output == null) throw new IOException("Cancelled");
                        transfer.output.write(chunk);
                        main.post(() -> acknowledge(transfer));
                    } catch (Exception error) { main.post(() -> finish(transfer, false)); }
                });
            } else if ("done".equals(type) && data.length() == 1) {
                if (!transfer.outputReady || transfer.awaitingDestination) throw new IOException("Destination unconfirmed");
                transfer.bytes.finish();
                finish(transfer, true);
            } else {
                throw new IOException("Invalid transfer message");
            }
        } catch (JSONException | IOException | IllegalArgumentException error) {
            finish(transfer, false);
        }
    }

    private void acknowledge(Transfer transfer) {
        transfer.writing = false;
        if (!bound(transfer) || transfer.finishing) { finish(transfer, false); return; }
        try {
            transfer.port.postMessage(new WebMessage("ack"));
            touch(transfer);
        } catch (IllegalStateException error) { finish(transfer, false); }
    }

    private void touch(Transfer transfer) {
        if (transfer.timeout == null) transfer.timeout = () -> {
            if (transfer.awaitingDestination) {
                transfer.cancelled = true;
                releaseBlob(transfer);
            } else finish(transfer, false);
        };
        main.removeCallbacks(transfer.timeout);
        main.postDelayed(transfer.timeout, MarketDownloadPolicy.IDLE_TIMEOUT_MS);
    }

    private void downloadHttps(Transfer transfer) {
        HttpsURLConnection connection = null;
        boolean success = false;
        try {
            String current = transfer.url;
            for (int redirects = 0; redirects <= MarketDownloadPolicy.MAX_REDIRECTS; redirects++) {
                if (transfer.cancelled || !MarketDownloadPolicy.isTrustedHttps(current)) throw new IOException("Cancelled");
                connection = (HttpsURLConnection) new URL(current).openConnection();
                connection.setInstanceFollowRedirects(false);
                connection.setConnectTimeout(15_000);
                connection.setReadTimeout(15_000);
                connection.setUseCaches(false);
                if (transfer.userAgent != null && !transfer.userAgent.contains("\r") && !transfer.userAgent.contains("\n"))
                    connection.setRequestProperty("User-Agent", transfer.userAgent);
                // Validate each hop before looking up its own cookies. No credentials go to a CDN/external site.
                String cookie = CookieManager.getInstance().getCookie(current);
                if (cookie != null && !cookie.isEmpty()) connection.setRequestProperty("Cookie", cookie);
                int status = connection.getResponseCode();
                if (status == 301 || status == 302 || status == 303 || status == 307 || status == 308) {
                    if (redirects == MarketDownloadPolicy.MAX_REDIRECTS) throw new IOException("Too many redirects");
                    current = MarketDownloadPolicy.redirectTarget(current, connection.getHeaderField("Location"));
                    connection.disconnect();
                    connection = null;
                    continue;
                }
                if (status != 200 || transfer.cancelled) throw new IOException("Download unavailable");
                long expected = connection.getContentLengthLong();
                if (expected > MarketDownloadPolicy.MAX_BYTES) throw new IOException("Download too large");
                transfer.output = documents.open(transfer.destination);
                try (InputStream input = connection.getInputStream()) {
                    MarketDownloadPolicy.copy(input, transfer.output, expected, () -> transfer.cancelled);
                }
                closeOutput(transfer);
                success = !transfer.cancelled;
                break;
            }
        } catch (Exception ignored) {
            // Do not log signed URLs, cookies, or private document names.
        } finally {
            if (connection != null) connection.disconnect();
            boolean complete = success;
            main.post(() -> finish(transfer, complete));
        }
    }

    private void finish(Transfer transfer, boolean success) {
        if (transfer.finishing || active != transfer) return;
        if (transfer.awaitingDestination) {
            // Keep this picker associated with its cancelled request. Its eventual URI
            // must never be handed to a newer download that the user did not approve.
            transfer.cancelled = true;
            releaseBlob(transfer);
            return;
        }
        transfer.finishing = true;
        if (!success || !bound(transfer)) transfer.cancelled = true;
        releaseBlob(transfer);
        writer.execute(() -> {
            boolean saved = !transfer.cancelled;
            try { closeOutput(transfer); }
            catch (IOException error) { saved = false; }
            saved = saved && !transfer.cancelled;
            if (!saved && transfer.destination != null) documents.delete(transfer.destination);
            boolean completed = saved;
            main.post(() -> {
                if (active == transfer) active = null;
                if (!destroyed) notice.accept(completed ? "تم حفظ الملف · File saved"
                        : "لم يكتمل التنزيل. أعد المحاولة · Download incomplete. Please retry");
            });
        });
    }

    private void releaseBlob(Transfer transfer) {
        if (transfer.timeout != null) main.removeCallbacks(transfer.timeout);
        if (transfer.cancelled && transfer.port != null) {
            try { transfer.port.postMessage(new WebMessage("cancel")); }
            catch (IllegalStateException ignored) {}
        }
        closePort(transfer.port);
        closePort(transfer.peer);
        transfer.port = null;
        transfer.peer = null;
    }

    private static void closeOutput(Transfer transfer) throws IOException {
        OutputStream output = transfer.output;
        transfer.output = null;
        if (output != null) output.close();
    }

    private static void closePort(WebMessagePort port) {
        if (port != null) try { port.close(); } catch (IllegalStateException ignored) {}
    }

    private static final class Transfer {
        final String url;
        final String origin;
        final String userAgent;
        final boolean blob;
        final long generation;
        final String mime;
        final String name;
        final MarketDownloadPolicy.BlobBytes bytes = new MarketDownloadPolicy.BlobBytes();
        volatile boolean cancelled;
        boolean awaitingDestination;
        boolean outputReady;
        boolean writing;
        boolean finishing;
        Uri destination;
        OutputStream output; // Accessed only on the single writer thread.
        WebMessagePort port;
        WebMessagePort peer;
        Runnable timeout;

        Transfer(String url, String origin, String userAgent, boolean blob, long generation, String mime, String name) {
            this.url = url;
            this.origin = origin;
            this.userAgent = userAgent;
            this.blob = blob;
            this.generation = generation;
            this.mime = mime;
            this.name = name;
        }
    }
}
