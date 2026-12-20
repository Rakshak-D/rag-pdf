package app.ragpdf;

import android.graphics.Rect;
import android.view.View;
import android.view.ViewGroup;
import android.widget.EditText;
import android.widget.TextView;
import java.util.ArrayList;
import java.util.List;

/** Layout invariants that must hold on every screen size, text scale and orientation. */
final class Layout {
    private Layout() {}

    /** Problems found under `root`: words broken across lines, controls off screen, targets under 48dp. */
    static List<String> problems(View root,int touchPx) {
        List<String> found=new ArrayList<>();
        Rect screen=new Rect();
        root.getRootView().getGlobalVisibleRect(screen);
        walk(root,screen,touchPx,found);
        return found;
    }

    private static void walk(View v,Rect screen,int touchPx,List<String> found) {
        if (v.getVisibility()!=View.VISIBLE) return;
        if (v instanceof TextView && !(v instanceof EditText)) broken((TextView)v,found);
        boolean selectable=v instanceof TextView && ((TextView)v).isTextSelectable();
        if (v.isClickable() && v.isEnabled() && v.getWidth()>0 && !selectable) {
            Rect box=new Rect();
            // Content inside a scroller may be partly out of view; only fixed controls must be fully visible.
            if (!scrolls(v) && v.getGlobalVisibleRect(box) && (box.width()<v.getWidth()-2 || box.height()<v.getHeight()-2) && inside(v,screen))
                found.add("clipped control "+name(v));
            if (v instanceof TextView && (v.getWidth()<touchPx-2 || v.getHeight()<touchPx-2))
                found.add("small target "+name(v)+" "+v.getWidth()+"x"+v.getHeight());
        }
        if (v instanceof ViewGroup) {
            ViewGroup g=(ViewGroup)v;
            for (int i=0;i<g.getChildCount();i++) walk(g.getChildAt(i),screen,touchPx,found);
        }
    }

    /** Content inside a scroller may be partly out of view; only fixed controls must be fully visible. */
    private static boolean scrolls(View v) {
        for (android.view.ViewParent p=v.getParent();p instanceof View;p=p.getParent())
            if (p instanceof android.widget.ScrollView || p instanceof android.widget.HorizontalScrollView) return true;
        return false;
    }

    private static boolean inside(View v,Rect screen) {
        int[] xy=new int[2];
        v.getLocationOnScreen(xy);
        return xy[0]>=screen.left && xy[0]+v.getWidth()<=screen.right;
    }

    /** True when a line ends between two letters or digits of one word (hyphenation excluded). */
    static void broken(TextView t,List<String> found) {
        android.text.Layout layout=t.getLayout();
        CharSequence text=t.getText();
        if (layout==null || text.length()==0) return;
        // Only the visible lines matter, and ellipsised text is intentionally cut at the end.
        for (int line=0;line<layout.getLineCount()-1;line++) {
            int end=layout.getLineEnd(line);
            if (end<=0 || end>=text.length()) continue;
            char before=text.charAt(end-1),after=text.charAt(end);
            if (Character.isLetterOrDigit(before) && Character.isLetterOrDigit(after) && !isUrlLike(text))
                found.add("broken word in \""+text.subSequence(Math.max(0,end-6),Math.min(text.length(),end+6))+"\" of "+name(t));
        }
    }

    /** A URL or an identifier: one unbroken token. It may only break when it is wider than its container. */
    private static boolean isUrlLike(CharSequence text) {
        String s=text.toString().trim();
        return s.contains("://") || (!s.contains(" ") && s.length()>16);
    }

    static String name(View v) {
        CharSequence d=v.getContentDescription();
        if (d!=null) return "'"+d+"'";
        if (v instanceof TextView) return "'"+((TextView)v).getText()+"'";
        return v.getClass().getSimpleName();
    }
}
