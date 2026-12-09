package branded.m8c95ddccb53d4a7aa246efe1a4c9dd2b.bsmproperties;

import android.graphics.Bitmap;
import android.graphics.Canvas;
import android.graphics.Color;
import android.graphics.Insets;
import android.os.Build;
import android.view.View;
import android.view.ViewGroup;
import android.view.WindowInsets;
import android.webkit.WebView;
import androidx.test.core.app.ActivityScenario;
import androidx.test.ext.junit.runners.AndroidJUnit4;
import androidx.test.platform.app.InstrumentationRegistry;
import org.junit.Test;
import org.junit.runner.RunWith;
import static org.junit.Assert.*;

@RunWith(AndroidJUnit4.class)
public class MarketSystemBarsTest {
    @Test public void lightWebContentDoesNotEraseSystemBarContrast() {
        try (ActivityScenario<MainActivity> scenario = ActivityScenario.launch(MainActivity.class)) {
            InstrumentationRegistry.getInstrumentation().waitForIdleSync();
            scenario.onActivity(activity -> {
                WebView web = findWebView(activity.getWindow().getDecorView());
                assertNotNull(web);
                web.stopLoading();
                web.setBackgroundColor(Color.WHITE);
                View root = (View) web.getParent();
                int width = root.getWidth(), height = root.getHeight();
                assertTrue("The real activity content must be laid out", width > 0 && height > 64);

                // Exercise the same inset callback on API 26 and on transparent-bar API 36.
                int top = 28, bottom = 20;
                WindowInsets insets;
                if (Build.VERSION.SDK_INT >= 30) {
                    insets = new WindowInsets.Builder().setInsets(WindowInsets.Type.systemBars(),
                            Insets.of(0, top, 0, bottom)).build();
                } else {
                    WindowInsets current = root.getRootWindowInsets();
                    assertNotNull("The resumed activity must expose its system window insets", current);
                    insets = current.replaceSystemWindowInsets(0, top, 0, bottom);
                }
                root.dispatchApplyWindowInsets(insets);
                root.measure(View.MeasureSpec.makeMeasureSpec(width, View.MeasureSpec.EXACTLY),
                        View.MeasureSpec.makeMeasureSpec(height, View.MeasureSpec.EXACTLY));
                root.layout(0, 0, width, height);

                Bitmap painted = Bitmap.createBitmap(width, height, Bitmap.Config.ARGB_8888);
                try {
                    Canvas canvas = new Canvas(painted);
                    // A missing native background reproduces the reported white-on-white bars.
                    canvas.drawColor(Color.WHITE);
                    root.draw(canvas);
                    int expected = Color.rgb(11, 23, 43);
                    assertEquals("Status icons need a dark painted inset above light web content",
                            expected, painted.getPixel(width / 2, top / 2));
                    assertEquals("Navigation icons need a dark painted inset below light web content",
                            expected, painted.getPixel(width / 2, height - bottom / 2));
                    assertTrue("Web content must remain below the status-bar safe area", web.getTop() >= top);
                    assertTrue("Web content must remain above the navigation-bar safe area",
                            web.getBottom() <= height - bottom);
                } finally {
                    painted.recycle();
                    root.requestApplyInsets();
                }
            });
        }
    }

    private static WebView findWebView(View view) {
        if (view instanceof WebView) return (WebView) view;
        if (view instanceof ViewGroup) {
            ViewGroup group = (ViewGroup) view;
            for (int i = 0; i < group.getChildCount(); i++) {
                WebView found = findWebView(group.getChildAt(i));
                if (found != null) return found;
            }
        }
        return null;
    }
}
