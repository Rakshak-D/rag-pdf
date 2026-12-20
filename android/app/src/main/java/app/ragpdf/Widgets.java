package app.ragpdf;

import android.content.Context;
import android.view.Gravity;
import android.view.View;
import android.view.ViewGroup;
import android.widget.LinearLayout;
import android.widget.ScrollView;

/** A column that never grows wider than `cap`, centred in a wider parent (tablets, landscape). */
@android.annotation.SuppressLint("ViewConstructor")
final class Capped extends LinearLayout {
    int cap;
    Capped(Context c,int width) { super(c); cap=width; setOrientation(VERTICAL); }
    @Override protected void onMeasure(int w,int h) {
        int size=MeasureSpec.getSize(w);
        if (size>cap && MeasureSpec.getMode(w)!=MeasureSpec.UNSPECIFIED) w=MeasureSpec.makeMeasureSpec(cap,MeasureSpec.EXACTLY);
        super.onMeasure(w,h);
    }
}

/** A sheet column. Header and footer take what they need; the scrolling body gets the rest of `limit`, so a footer that
 *  grows (large text, stacked actions) can never push the body off screen or be cut off itself. */
@android.annotation.SuppressLint("ViewConstructor")
final class SheetColumn extends LinearLayout {
    final int limit,least;
    View body,footer;
    LinearLayout content;
    private boolean inside,moving;
    private int footerPx;
    SheetColumn(Context c,int height,int minimum) { super(c); limit=height; least=minimum; setOrientation(VERTICAL); }
    @Override protected void onMeasure(int w,int h) {
        int used=0;
        for (int i=0;i<getChildCount();i++) {
            View v=getChildAt(i);
            if (v==body || v.getVisibility()==GONE) continue;
            measureChildWithMargins(v,w,0,MeasureSpec.makeMeasureSpec(0,MeasureSpec.UNSPECIFIED),0);
            LayoutParams lp=(LayoutParams)v.getLayoutParams();
            used+=v.getMeasuredHeight()+lp.topMargin+lp.bottomMargin;
        }
        if (footer!=null && content!=null && !moving) {
            // When large text or a short window leaves the list too little room, the footer scrolls with the list
            // instead of pinning, so the documents stay reachable. It pins again once there is room.
            if (!inside) footerPx=footer.getMeasuredHeight();
            int free=Math.min(limit,MeasureSpec.getMode(h)==MeasureSpec.UNSPECIFIED?limit:MeasureSpec.getSize(h))-used;
            boolean wantInside=inside?free-footerPx<dp(170):free<dp(120);
            if (wantInside!=inside) {
                moving=true;
                post(()->{
                    ((ViewGroup)footer.getParent()).removeView(footer);
                    if (wantInside) content.addView(footer,new LayoutParams(LayoutParams.MATCH_PARENT,LayoutParams.WRAP_CONTENT));
                    else addView(footer,new LayoutParams(LayoutParams.MATCH_PARENT,LayoutParams.WRAP_CONTENT));
                    inside=wantInside;
                    moving=false;
                    requestLayout();
                });
            }
        }
        if (body!=null) {
            int cap=MeasureSpec.getMode(h)==MeasureSpec.UNSPECIFIED?limit:Math.min(limit,MeasureSpec.getSize(h));
            int room=Math.max(least,cap-used);
            body.measure(getChildMeasureSpec(w,0,body.getLayoutParams().width),MeasureSpec.makeMeasureSpec(room,MeasureSpec.AT_MOST));
            used+=body.getMeasuredHeight();
        }
        setMeasuredDimension(resolveSize(MeasureSpec.getSize(w),w),used);
    }
    private int dp(int n) { return Math.round(getResources().getDisplayMetrics().density*n); }
    @Override protected void onLayout(boolean changed,int l,int t,int r,int b) {
        int y=0,width=r-l;
        for (int i=0;i<getChildCount();i++) {
            View v=getChildAt(i);
            if (v.getVisibility()==GONE) continue;
            LayoutParams lp=(LayoutParams)v.getLayoutParams();
            int vw=v.getMeasuredWidth(),x=lp.gravity==Gravity.CENTER_HORIZONTAL?(width-vw)/2:0;
            v.layout(x,y+lp.topMargin,x+vw,y+lp.topMargin+v.getMeasuredHeight());
            y+=v.getMeasuredHeight()+lp.topMargin+lp.bottomMargin;
        }
    }
}

/** A group of related actions. Side by side when every label fits on one line at its natural width (extra space is
 *  shared in proportion), otherwise stacked full width. A label is never squeezed into fragments, whatever the
 *  window width, text scale or translation. Hidden actions do not count. */
final class Actions extends LinearLayout {
    Actions(Context c) { super(c); setOrientation(HORIZONTAL); setGravity(Gravity.CENTER_VERTICAL); setBaselineAligned(false); }
    @Override protected void onMeasure(int w,int h) {
        int room=MeasureSpec.getSize(w)-getPaddingLeft()-getPaddingRight();
        int total=0,shown=0;
        for (int i=0;i<getChildCount();i++) {
            View v=getChildAt(i);
            if (v.getVisibility()==GONE) continue;
            v.measure(MeasureSpec.makeMeasureSpec(0,MeasureSpec.UNSPECIFIED),MeasureSpec.makeMeasureSpec(0,MeasureSpec.UNSPECIFIED));
            LayoutParams lp=(LayoutParams)v.getLayoutParams();
            total+=v.getMeasuredWidth()+lp.leftMargin+lp.rightMargin;
            shown++;
        }
        boolean stack=shown>1 && total>room && MeasureSpec.getMode(w)!=MeasureSpec.UNSPECIFIED;
        int want=stack?VERTICAL:HORIZONTAL;
        if (getOrientation()!=want) setOrientation(want);
        for (int i=0;i<getChildCount();i++) {
            View v=getChildAt(i);
            LayoutParams lp=(LayoutParams)v.getLayoutParams();
            lp.width=stack?ViewGroup.LayoutParams.MATCH_PARENT:0;
            lp.weight=stack?0:Math.max(1,v.getMeasuredWidth());
        }
        super.onMeasure(w,h);
    }
}

/** Children flow left to right and wrap onto new lines. */
@android.annotation.SuppressLint("ViewConstructor")
final class Flow extends ViewGroup {
    int gap;
    Flow(Context c,int spacing) { super(c); gap=spacing; }
    @Override protected void onMeasure(int w,int h) {
        int width=MeasureSpec.getSize(w);
        int x=0,y=0,line=0;
        for (int i=0;i<getChildCount();i++) {
            View v=getChildAt(i);
            if (v.getVisibility()==GONE) continue;
            v.measure(MeasureSpec.makeMeasureSpec(width,MeasureSpec.AT_MOST),MeasureSpec.makeMeasureSpec(0,MeasureSpec.UNSPECIFIED));
            int cw=v.getMeasuredWidth(),ch=v.getMeasuredHeight();
            if (x>0 && x+cw>width) { x=0; y+=line+gap; line=0; }
            x+=cw+gap;
            line=Math.max(line,ch);
        }
        setMeasuredDimension(width,y+line);
    }
    @Override protected void onLayout(boolean changed,int l,int t,int r,int b) {
        int width=r-l,x=0,y=0,line=0;
        for (int i=0;i<getChildCount();i++) {
            View v=getChildAt(i);
            if (v.getVisibility()==GONE) continue;
            int cw=v.getMeasuredWidth(),ch=v.getMeasuredHeight();
            if (x>0 && x+cw>width) { x=0; y+=line+gap; line=0; }
            v.layout(x,y,x+cw,y+ch);
            x+=cw+gap;
            line=Math.max(line,ch);
        }
    }
}
