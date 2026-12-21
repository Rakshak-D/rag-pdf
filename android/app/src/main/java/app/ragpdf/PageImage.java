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
    float focusY;
    boolean fitWidth;
    private float zoom = 1;
    private float[] pending;

    // Relative zoom and page coordinates survive density, insets and aspect changes.
    float[] viewport() {
        if (pending!=null) return pending;
        RectF region=visiblePage();
        return region==null?null:new float[]{zoom,region.centerX(),region.centerY(),region.width()};
    }

    void restore(float[] position) {
        pending=position;
        fit();
    }
    java.util.function.IntConsumer turn;
    private boolean doubleTap,multi;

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
            @Override public boolean onFling(MotionEvent first,MotionEvent last,float vx,float vy) {
                if (first==null || multi || zoom>1 || turn==null) return false;
                float distance=last.getX()-first.getX();
                if (Math.abs(distance)<getWidth()*.18f || Math.abs(distance)<Math.abs(last.getY()-first.getY())*2 ||
                     Math.abs(vx)<Math.abs(vy)*2) return false;
                turn.accept(distance<0?1:-1);
                return true;
            }
            @Override public boolean onScroll(MotionEvent first, MotionEvent last, float dx, float dy) {
                if ((zoom > 1 || fitWidth || getWidth()>getHeight()) && !pinch.isInProgress()) {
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
        if (event.getActionMasked()==MotionEvent.ACTION_DOWN) multi=false;
        if (event.getPointerCount()>1) multi=true;
        if (getDrawable()==null) return false;
        if (event.getPointerCount()>1 || zoom>1 || fitWidth)
            getParent().requestDisallowInterceptTouchEvent(true);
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
        if (pending==null && getDrawable()!=null && oldWidth>0 && oldHeight>0) {
            RectF old=visiblePage(oldWidth,oldHeight);
            if (old!=null) pending=new float[]{zoom,old.centerX(),old.centerY(),old.width()};
        }
        super.onSizeChanged(w,h,oldWidth,oldHeight);
        fit();
    }

    /** Only visible pixels are shared. Return a normalized region for replay at any density. */
    RectF visiblePage() { return visiblePage(getWidth(),getHeight()); }

    private RectF visiblePage(int width,int height) {
        Matrix inverse = new Matrix();
        if (getDrawable()==null || !transform.invert(inverse)) return null;
        RectF r = new RectF(0,0,width,height);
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
        if (fitWidth) {
            float width=getDrawable().getIntrinsicWidth(), height=getDrawable().getIntrinsicHeight();
            float scale=getWidth()/width;
            if (height*scale>getHeight()) {
                transform.setScale(scale,scale);
                transform.postTranslate(0,getHeight()/2f-height*scale*focusY);
            }
        }
        if (pending!=null) {
            zoom=pending[0];
            // A fit-page baseline can become much narrower after rotating.
            // Preserve the fraction of the page being read, not the old scale factor.
            if (zoom>1 && pending.length>3 && pending[3]>0 && pending[3]<.999f) {
                bounds.set(0,0,getDrawable().getIntrinsicWidth(),getDrawable().getIntrinsicHeight());
                transform.mapRect(bounds);
                zoom=Math.max(1,getWidth()/(bounds.width()*pending[3]));
            }
            transform.postScale(zoom,zoom);
            bounds.set(0,0,getDrawable().getIntrinsicWidth(),getDrawable().getIntrinsicHeight());
            transform.mapRect(bounds);
            transform.postTranslate(getWidth()/2f-bounds.left-bounds.width()*pending[1],
                                    getHeight()/2f-bounds.top-bounds.height()*pending[2]);
            pending=null;
        }
        constrain();
    }

    private void focus(float requested, float x, float y) {
        if (getDrawable()==null) return;
        if (requested<=1) { fit(); return; }
        float next = Math.max(1,Math.min(Math.max(4,zoom),requested));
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
