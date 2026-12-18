package app.ragpdf;

import android.content.Context;
import android.graphics.Matrix;
import android.graphics.RectF;
import android.graphics.Bitmap;
import android.view.GestureDetector;
import android.view.MotionEvent;
import android.view.ScaleGestureDetector;
import android.widget.ImageView;

/** Keep a single capped bitmap. Zoom around the fingers, with no per-frame PDF render. */
final class PageImage extends ImageView {
    private final Matrix transform = new Matrix();
    private final RectF bounds = new RectF();
    private final ScaleGestureDetector pinch;
    private final GestureDetector gestures;
    private float zoom = 1;
    private boolean doubleTap;

    PageImage(Context context) {
        super(context);
        setScaleType(ScaleType.MATRIX);
        setFocusable(true);
        setClickable(true);
        pinch = new ScaleGestureDetector(context, new ScaleGestureDetector.SimpleOnScaleGestureListener() {
            @Override public boolean onScale(ScaleGestureDetector detector) {
                focus(zoom * detector.getScaleFactor(), detector.getFocusX(), detector.getFocusY());
                return true;
            }
        });
        pinch.setQuickScaleEnabled(false);
        gestures = new GestureDetector(context, new GestureDetector.SimpleOnGestureListener() {
            @Override public boolean onDown(MotionEvent event) { return true; }
            @Override public boolean onDoubleTap(MotionEvent event) {
                doubleTap = true;
                return true;
            }
            @Override public boolean onScroll(MotionEvent first, MotionEvent last, float dx, float dy) {
                if (zoom > 1 && !pinch.isInProgress()) {
                    transform.postTranslate(-dx, -dy);
                    constrain();
                }
                return true;
            }
        });
    }

    @Override public boolean performClick() {
        super.performClick();
        if (!doubleTap) focus(zoom > 1 ? 1 : 2.5f, getWidth()/2f, getHeight()/2f);
        return true;
    }

    @Override public boolean onTouchEvent(MotionEvent event) {
        pinch.onTouchEvent(event);
        gestures.onTouchEvent(event);
        if (doubleTap) {
            focus(zoom > 1 ? 1 : 2.5f, event.getX(), event.getY());
            performClick();
            doubleTap = false;
        }
        return true;
    }

    @Override public void setImageBitmap(Bitmap bitmap) {
        super.setImageBitmap(bitmap);
        fit();
    }

    @Override protected void onSizeChanged(int w,int h,int oldWidth,int oldHeight) {
        super.onSizeChanged(w,h,oldWidth,oldHeight);
        fit();
    }

    /** Only visible pixels are shared. Return a normalized region for replay at any density. */
    RectF visiblePage() {
        Matrix inverse = new Matrix();
        if (getDrawable()==null || !transform.invert(inverse)) return null;
        RectF r = new RectF(0,0,getWidth(),getHeight());
        inverse.mapRect(r);
        int w=getDrawable().getIntrinsicWidth(), h=getDrawable().getIntrinsicHeight();
        if (!r.intersect(0,0,w,h)) return null;
        return new RectF(r.left/w,r.top/h,r.right/w,r.bottom/h);
    }

    private void fit() {
        if (getDrawable() == null || getWidth()==0 || getHeight()==0) return;
        zoom = 1;
        transform.setRectToRect(new RectF(0,0,getDrawable().getIntrinsicWidth(),getDrawable().getIntrinsicHeight()),
            new RectF(0,0,getWidth(),getHeight()), Matrix.ScaleToFit.CENTER);
        setImageMatrix(transform);
    }

    private void focus(float requested, float x, float y) {
        if (getDrawable()==null) return;
        float next = Math.max(1,Math.min(4,requested));
        transform.postScale(next/zoom,next/zoom,x,y);
        zoom = next;
        constrain();
    }

    private static float correction(float start,float end,float size) {
        if (end-start <= size) return (size-end-start)/2;
        return start > 0 ? -start : Math.max(0,size-end);
    }

    private void constrain() {
        bounds.set(0,0,getDrawable().getIntrinsicWidth(),getDrawable().getIntrinsicHeight());
        transform.mapRect(bounds);
        transform.postTranslate(correction(bounds.left,bounds.right,getWidth()),
                                correction(bounds.top,bounds.bottom,getHeight()));
        setImageMatrix(transform);
    }
}
