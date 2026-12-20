package app.ragpdf;

import android.content.Context;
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

/** A scroll view that stops growing at `cap`, so a sheet's footer always stays on screen. */
@android.annotation.SuppressLint("ViewConstructor")
final class CappedScroll extends ScrollView {
    int cap;
    CappedScroll(Context c,int height) { super(c); cap=height; }
    @Override protected void onMeasure(int w,int h) {
        super.onMeasure(w,MeasureSpec.makeMeasureSpec(cap,MeasureSpec.AT_MOST));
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
