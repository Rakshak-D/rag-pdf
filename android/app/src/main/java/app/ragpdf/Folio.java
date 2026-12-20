package app.ragpdf;

import android.animation.ValueAnimator;
import android.app.*;
import android.content.res.*;
import android.graphics.*;
import android.graphics.drawable.*;
import android.os.Bundle;
import android.text.TextUtils;
import android.view.*;
import android.view.animation.PathInterpolator;
import android.widget.*;

/** Native elements on the desk and sheet used by the React reader. */
abstract class Folio extends Activity {
    @SuppressWarnings("deprecation")
    private void edgeToEdge() {
        Window window=getWindow();
        window.setDecorFitsSystemWindows(false);
        window.setStatusBarColor(Color.TRANSPARENT);
        window.setNavigationBarColor(Color.TRANSPARENT);
    }

    static final int FILL=-1, WRAP=-2;
    int desk,sheet,sub,tint,ink,secondary,muted,line,edge,accent,onAccent,lime,wash,olive,paper,danger,raised;
    int small,radius,round,gutter,head,fast,duration;
    Typeface regular,medium,bold,serif,mono;
    boolean dark,wide;
    LinearLayout root;
    private LinearLayout deskView;
    private final android.window.OnBackInvokedCallback backHandler=()->back();
    private boolean handlingBack;
    private final java.util.Set<Dialog> panels=java.util.Collections.newSetFromMap(new java.util.WeakHashMap<>());

    @Override protected void onDestroy() {
        for (Dialog d:new java.util.ArrayList<>(panels)) if (d.isShowing()) d.dismiss();
        super.onDestroy();
    }
    abstract void back();

    @Override protected void onCreate(Bundle state) {
        String choice=getSharedPreferences("appearance",MODE_PRIVATE).getString("theme","System");
        int mode=getResources().getConfiguration().uiMode & Configuration.UI_MODE_NIGHT_MASK;
        dark=choice.equals("Dark") || (choice.equals("System") && mode==Configuration.UI_MODE_NIGHT_YES);
        setTheme(dark?R.style.Charcoal:R.style.Paper);
        super.onCreate(state);
        wide=getResources().getConfiguration().screenWidthDp>=620;
        desk=color(R.color.folio_light_desk,R.color.folio_dark_desk);
        sheet=color(R.color.folio_light_sheet,R.color.folio_dark_sheet);
        sub=color(R.color.folio_light_sheet_2,R.color.folio_dark_sheet_2);
        tint=color(R.color.folio_light_sheet_3,R.color.folio_dark_sheet_3);
        ink=color(R.color.folio_light_ink,R.color.folio_dark_ink);
        secondary=color(R.color.folio_light_ink_2,R.color.folio_dark_ink_2);
        muted=color(R.color.folio_light_muted,R.color.folio_dark_muted);
        line=color(R.color.folio_light_line,R.color.folio_dark_line);
        edge=color(R.color.folio_light_line_strong,R.color.folio_dark_line_strong);
        accent=color(R.color.folio_light_accent,R.color.folio_dark_accent);
        onAccent=color(R.color.folio_light_accent_ink,R.color.folio_dark_accent_ink);
        lime=color(R.color.folio_light_hl,R.color.folio_dark_hl);
        wash=color(R.color.folio_light_hl_soft,R.color.folio_dark_hl_soft);
        olive=color(R.color.folio_light_hl_ink,R.color.folio_dark_hl_ink);
        paper=color(R.color.folio_light_page_bg,R.color.folio_dark_page_bg);
        danger=color(R.color.folio_light_danger,R.color.folio_dark_danger);
        raised=color(R.color.folio_light_raised,R.color.folio_dark_raised);
        Resources r=getResources();
        small=r.getInteger(R.integer.folio_radius_small);
        radius=r.getInteger(R.integer.folio_radius);
        round=r.getInteger(R.integer.folio_radius_sheet);
        gutter=r.getInteger(R.integer.folio_gutter);
        head=r.getInteger(R.integer.folio_head);
        fast=r.getInteger(R.integer.folio_t_fast);
        duration=r.getInteger(R.integer.folio_t);
        regular=font("InstrumentSans",400);
        medium=font("InstrumentSans",550);
        bold=font("InstrumentSans",670);
        serif=font("Newsreader",450);
        mono=Typeface.createFromAsset(getAssets(),"IBM-Plex-Mono-Regular.ttf");
        // On 14 the decor otherwise pads the content before our inset listener.
        if (android.os.Build.VERSION.SDK_INT < 35) edgeToEdge();
        WindowManager.LayoutParams layout=getWindow().getAttributes();
        layout.layoutInDisplayCutoutMode=WindowManager.LayoutParams.LAYOUT_IN_DISPLAY_CUTOUT_MODE_ALWAYS;
        getWindow().setAttributes(layout);
        getWindow().setBackgroundDrawable(new ColorDrawable(desk));
        deskView=column();
        deskView.setBackgroundColor(desk);
        // A theme recreation can reuse a decor window without another inset dispatch.
        pad(deskView,gutter,gutter);
        deskView.setOnApplyWindowInsetsListener((v,insets)->{
            Insets pad=insets.getInsets(WindowInsets.Type.systemBars()|WindowInsets.Type.ime()|WindowInsets.Type.displayCutout());
            Insets safe=insets.getInsets(WindowInsets.Type.mandatorySystemGestures());
            int g=dp(gutter);
            v.setPadding(Math.max(pad.left,safe.left)+g,pad.top+g,Math.max(pad.right,safe.right)+g,Math.max(pad.bottom,safe.bottom)+g);
            if (deskView.getChildCount()>1 && !wide)
                deskView.getChildAt(1).setVisibility(insets.isVisible(WindowInsets.Type.ime())?View.GONE:View.VISIBLE);
            return insets;
        });
        setContentView(deskView);
        if (state!=null) deskView.post(deskView::requestApplyInsets);
        int bars=WindowInsetsController.APPEARANCE_LIGHT_STATUS_BARS|WindowInsetsController.APPEARANCE_LIGHT_NAVIGATION_BARS;
        getWindow().getInsetsController().setSystemBarsAppearance(dark?0:bars,bars);
    }

    private Typeface font(String family,int weight) {
        return new Typeface.Builder(getAssets(),family+"-Variable.ttf")
            .setFontVariationSettings("'wght' "+weight).build();
    }

    private int color(int light,int night) { return getColor(dark?night:light); }
    int dp(int n) { return Math.round(getResources().getDisplayMetrics().density*n); }
    void pad(View view,int x,int y) { view.setPadding(dp(x),dp(y),dp(x),dp(y)); }
    LinearLayout column() {
        LinearLayout box=new LinearLayout(this);
        box.setOrientation(LinearLayout.VERTICAL);
        return box;
    }
    LinearLayout row(LinearLayout parent) {
        LinearLayout bar=new LinearLayout(this);
        bar.setGravity(Gravity.CENTER_VERTICAL);
        bar.setBaselineAligned(false);
        parent.addView(bar,new LinearLayout.LayoutParams(FILL,WRAP));
        return bar;
    }
    /** A group of related actions that sits side by side when it fits and stacks when it does not. */
    Actions actions(LinearLayout parent) {
        Actions bar=new Actions(this);
        parent.addView(bar,new LinearLayout.LayoutParams(FILL,WRAP));
        return bar;
    }
    void flex(LinearLayout parent,View view) {
        boolean horizontal=parent.getOrientation()==LinearLayout.HORIZONTAL;
        LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(horizontal?0:FILL,horizontal?WRAP:0,1);
        if (view.getParent()==parent) view.setLayoutParams(lp);
        else parent.addView(view,lp);
    }
    void gap(LinearLayout parent,int size) { parent.addView(new Space(this),dp(size),dp(size)); }
    void divider(LinearLayout parent) {
        View rule=new View(this);
        rule.setBackgroundColor(line);
        parent.addView(rule,FILL,Math.max(1,dp(1)/2));
    }

    GradientDrawable shape(int color,int corners,int stroke) {
        GradientDrawable box=new GradientDrawable();
        box.setColor(color);
        box.setCornerRadius(dp(corners));
        if (stroke!=0) box.setStroke(Math.max(1,dp(1)/2),stroke);
        return box;
    }
    Drawable pill(int fill,int corners,int border) {
        StateListDrawable states=new StateListDrawable();
        states.addState(new int[]{android.R.attr.state_focused},shape(fill,corners,muted));
        states.addState(new int[]{},shape(fill,corners,border));
        return new RippleDrawable(ColorStateList.valueOf(dark?0x30ffffff:0x2418181b),states,shape(Color.WHITE,corners,0));
    }
    void surface(View v,int fill,int corners,int border) { v.setBackground(pill(fill,corners,border)); }

    /** Presses give a little: the control settles under the finger and springs back. Skipped when animations are off. */
    @SuppressWarnings("ClickableViewAccessibility")
    void press(View v) {
        v.setOnTouchListener((view,event)->{
            if (!ValueAnimator.areAnimatorsEnabled()) return false;
            switch (event.getActionMasked()) {
                case MotionEvent.ACTION_DOWN: view.animate().scaleX(.96f).scaleY(.96f).setDuration(70).start(); break;
                case MotionEvent.ACTION_UP: case MotionEvent.ACTION_CANCEL:
                    view.animate().scaleX(1).scaleY(1).setDuration(220).setInterpolator(new android.view.animation.OvershootInterpolator(2.2f)).start(); break;
                default: break;
            }
            return false;
        });
    }

    /** Destination navigation sits outside the sheet. Document tools stay local to the page. */
    void screen(LinearLayout navigation,boolean canBack) {
        if (handlingBack!=canBack) {
            if (canBack) getOnBackInvokedDispatcher().registerOnBackInvokedCallback(0,backHandler);
            else getOnBackInvokedDispatcher().unregisterOnBackInvokedCallback(backHandler);
            handlingBack=canBack;
        }
        if (getCurrentFocus() instanceof EditText)
            getWindow().getInsetsController().hide(WindowInsets.Type.ime());
        deskView.removeAllViews();
        deskView.setOrientation(wide?LinearLayout.HORIZONTAL:LinearLayout.VERTICAL);
        root=column();
        root.setBackground(shape(sheet,round,0));
        root.setClipToOutline(true);
        if (wide && navigation!=null) deskView.addView(navigation,WRAP,FILL);
        deskView.addView(root,new LinearLayout.LayoutParams(wide?0:FILL,wide?FILL:0,1));
        if (!wide && navigation!=null) deskView.addView(navigation,FILL,WRAP);
        deskView.requestApplyInsets();
    }

    LinearLayout list() {
        ScrollView scroll=new ScrollView(this);
        scroll.setClipToPadding(false);
        LinearLayout items=column();
        pad(items,20,8);
        scroll.addView(items);
        scroll.setVerticalScrollBarEnabled(false);
        flex(root,scroll);
        return items;
    }

    TextView text(LinearLayout parent,String value,Typeface font,int size,int color) {
        TextView t=new TextView(this);
        t.setTypeface(font);
        t.setTextSize(size);
        t.setTextColor(color);
        t.setText(value);
        t.setIncludeFontPadding(false);
        t.setLineSpacing(0,1.13f);
        t.setLetterSpacing(0);
        t.setHighlightColor(dark?0x60d9f04a:0x80d9f04a);
        parent.addView(t);
        return t;
    }
    TextView label(LinearLayout parent,String value,int size) {
        TextView t=text(parent,value,regular,size,secondary);
        pad(t,0,6);
        return t;
    }
    TextView heading(LinearLayout parent,String value,int size) {
        TextView t=text(parent,value,bold,size,ink);
        t.setAccessibilityHeading(true);
        t.setLetterSpacing(-.025f);
        return t;
    }
    TextView quote(LinearLayout parent,String value,int size) {
        TextView t=text(parent,value,serif,size,ink);
        t.setTextIsSelectable(true);
        t.setLineSpacing(dp(2),1.15f);
        pad(t,0,6);
        return t;
    }
    /** A title that wraps between words over up to `lines` lines. If one word is wider than the line (a file name,
     *  an identifier) it is kept whole on one line and shortened in the middle, so the extension stays readable. */
    void wrapTitle(TextView t,int lines) {
        t.setMaxLines(lines);
        t.setEllipsize(TextUtils.TruncateAt.END);
        t.addOnLayoutChangeListener((v,l,tp,r,b,ol,ot,or,ob)->{
            android.text.Layout layout=t.getLayout();
            CharSequence value=t.getText();
            if (layout==null || t.getMaxLines()==1 || r-l<=0) return;
            for (int line=0;line<layout.getLineCount()-1;line++) {
                int end=layout.getLineEnd(line);
                if (end>0 && end<value.length() && Character.isLetterOrDigit(value.charAt(end-1)) && Character.isLetterOrDigit(value.charAt(end))) {
                    t.post(()->{ t.setMaxLines(1); t.setEllipsize(TextUtils.TruncateAt.MIDDLE); });
                    return;
                }
            }
        });
    }
    void ellipsis(TextView t) {
        t.setMaxLines(1);
        t.setEllipsize(TextUtils.TruncateAt.END);
    }
    Drawable symbol(int icon,int color,int size) {
        Drawable d=getDrawable(icon).mutate();
        d.setTint(color);
        d.setBounds(0,0,dp(size),dp(size));
        return d;
    }
    void glyph(TextView t,int icon,int color,int size) {
        t.setCompoundDrawablesRelative(symbol(icon,color,size),null,null,null);
        t.setCompoundDrawablePadding(dp(8));
    }
    Button icon(LinearLayout parent,int icon,String name,Runnable run) {
        Button b=action(parent,"",run);
        b.setContentDescription(name);
        b.setTooltipText(name);
        b.setCompoundDrawablesRelative(symbol(icon,secondary,21),null,null,null);
        b.setPadding(dp(13),0,dp(13),0);
        b.setLayoutParams(new LinearLayout.LayoutParams(dp(48),dp(48)));
        return b;
    }

    Button button(LinearLayout parent,String name) {
        Button b=new Button(this,null,0);
        styleButton(b,name);
        parent.addView(b,WRAP,WRAP);
        return b;
    }
    void styleButton(Button b,String name) {
        b.setText(name);
        b.setTypeface(medium);
        b.setTextSize(15);
        b.setAllCaps(false);
        b.setGravity(Gravity.CENTER);
        b.setMinHeight(dp(48));
        b.setMinWidth(dp(48));
        b.setTextColor(new ColorStateList(new int[][]{{-android.R.attr.state_enabled},{}},new int[]{muted,ink}));
        b.setStateListAnimator(null);
        surface(b,0,radius,0);
        pad(b,10,6);
    }
    Button action(LinearLayout parent,String name,Runnable run) {
        Button b=button(parent,name);
        b.setOnClickListener(v->run.run());
        return b;
    }
    Button primary(LinearLayout parent,String name,Runnable run) {
        Button b=action(parent,name,run);
        primaryStyle(b);
        return b;
    }
    void primaryStyle(Button b) {
        b.setTextColor(onAccent);
        surface(b,accent,radius,0);
        pad(b,18,8);
    }
    Button source(LinearLayout parent,String value,Runnable run) {
        Button b=action(parent,value,run);
        b.setTextColor(secondary);
        b.setTextSize(14);
        glyph(b,R.drawable.folio_book,olive,17);
        b.setMaxLines(2);
        b.setEllipsize(TextUtils.TruncateAt.END);
        surface(b,sub,radius,line);
        return b;
    }
    void buttonRole(View target) {
        target.setFocusable(true);
        target.setAccessibilityDelegate(new View.AccessibilityDelegate(){
            @Override public void onInitializeAccessibilityNodeInfo(View host,android.view.accessibility.AccessibilityNodeInfo info) {
                super.onInitializeAccessibilityNodeInfo(host,info);
                info.setClassName(Button.class.getName());
            }
        });
    }
    void tool(LinearLayout parent,String name,String detail,int icon,Runnable run) {
        LinearLayout line=row(parent);
        line.setMinimumHeight(dp(64));
        pad(line,6,13);
        surface(line,0,radius,0);
        line.setOnClickListener(v->run.run());
        buttonRole(line);
        line.setContentDescription(detail.isEmpty()?name:name+", "+detail);
        LinearLayout title=column();
        flex(line,title);
        TextView t=text(title,name,medium,16,ink);
        if (icon!=0) glyph(t,icon,ink,19);
        if (!detail.isEmpty()) {
            gap(title,4);
            TextView d=text(title,detail,regular,14,muted);
            if (icon!=0) d.setPadding(dp(27),0,0,0);
        }
        title.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO_HIDE_DESCENDANTS);
        TextView arrow=text(line,"",medium,14,muted);
        glyph(arrow,R.drawable.folio_right,muted,18);
        arrow.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
    }
    LinearLayout bar(String title,String back,Runnable go) {
        LinearLayout bar=row(root);
        bar.setMinimumHeight(dp(head));
        bar.setPadding(dp(go==null?20:2),dp(4),dp(4),dp(4));
        if (go!=null) icon(bar,R.drawable.folio_left,back,go);
        TextView h=heading(bar,title,go==null?23:17);
        ellipsis(h);
        flex(bar,h);
        return bar;
    }
    EditText field(LinearLayout form,String hint) {
        EditText edit=new EditText(this);
        styleField(form,edit,hint);
        return edit;
    }
    void styleField(LinearLayout form,EditText edit,String hint) {
        edit.setHint(hint);
        edit.setContentDescription(hint);
        edit.setTextColor(ink);
        edit.setHintTextColor(muted);
        edit.setTextSize(16);
        edit.setTypeface(regular);
        edit.setMinimumHeight(dp(50));
        edit.setMaxLines(4);
        edit.setBackgroundTintList(null);
        surface(edit,sub,radius,edge);
        pad(edit,14,12);
        form.addView(edit,FILL,WRAP);
    }
    LinearLayout form() {
        LinearLayout box=column();
        pad(box,20,16);
        return box;
    }
    void enter(View v) {
        if (!ValueAnimator.areAnimatorsEnabled()) return;
        v.setTranslationY(dp(12));
        v.setAlpha(.65f);
        v.animate().translationY(0).alpha(1).setDuration(v instanceof TextView?fast:duration)
            .setInterpolator(new PathInterpolator(.22f,1,.36f,1)).start();
    }

    // The dialog owns system Back and IME dismissal. All content remains scrollable with a keyboard.
    Dialog panel(String title,LinearLayout body,boolean secure) { return sheet(title,body,null,secure); }

    /** A bottom sheet on phones and a centred card on tablets. It rises with the same easing as the rest of the
     *  app, can be pulled down to dismiss, and may carry a footer that stays in view while the body scrolls. */
    Dialog sheet(String title,LinearLayout body,LinearLayout footer,boolean secure) {
        Dialog dialog=new Dialog(this,dark?android.R.style.Theme_Material_Dialog_NoActionBar:
            android.R.style.Theme_Material_Light_Dialog_NoActionBar);
        Window win=dialog.getWindow();
        if (secure) win.addFlags(WindowManager.LayoutParams.FLAG_SECURE);
        SheetColumn wrap=new SheetColumn(this,(int)(getResources().getDisplayMetrics().heightPixels*.88),dp(96));
        wrap.setBackground(shape(raised,round,0));
        if (!wide) {
            View grab=new View(this);
            grab.setBackground(shape(edge,2,0));
            LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(dp(36),dp(4));
            lp.gravity=Gravity.CENTER_HORIZONTAL;
            lp.topMargin=dp(8);
            wrap.addView(grab,lp);
            grab.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        }
        LinearLayout header=row(wrap);
        header.setPadding(dp(20),dp(wide?6:0),dp(6),0);
        flex(header,heading(header,title,20));
        icon(header,R.drawable.folio_close,"Close",dialog::dismiss);
        ScrollView scroll=new ScrollView(this);
        scroll.addView(body);
        wrap.addView(scroll,FILL,WRAP);
        wrap.body=scroll;
        wrap.content=body;
        wrap.footer=footer;
        if (footer!=null) wrap.addView(footer,FILL,WRAP);
        win.setBackgroundDrawable(new ColorDrawable(Color.TRANSPARENT));
        win.setGravity(wide?Gravity.CENTER:Gravity.BOTTOM);
        win.setSoftInputMode(WindowManager.LayoutParams.SOFT_INPUT_ADJUST_RESIZE);
        win.setDimAmount(dark?.55f:.32f);
        dialog.setTitle(title);
        dialog.setContentView(wrap);
        dialog.setCanceledOnTouchOutside(true);
        dialog.setOwnerActivity(this);
        panels.add(dialog);
        win.setLayout(Math.min(dp(520),getResources().getDisplayMetrics().widthPixels-dp(16)),WRAP);
        pullDown(header,wrap,dialog);
        dialog.show();
        rise(wrap);
        return dialog;
    }

    /** Pulling the header down carries the sheet with it; letting go past a third of its height (or flicking) closes it. */
    @SuppressWarnings("ClickableViewAccessibility")
    private void pullDown(View handle,View sheetView,Dialog dialog) {
        if (wide) return;
        float[] start={0};
        VelocityTracker[] velocity={null};
        handle.setOnTouchListener((v,e)->{
            switch (e.getActionMasked()) {
                case MotionEvent.ACTION_DOWN:
                    start[0]=e.getRawY();
                    velocity[0]=VelocityTracker.obtain();
                    velocity[0].addMovement(e);
                    return false;
                case MotionEvent.ACTION_MOVE: {
                    if (velocity[0]==null) return false;
                    velocity[0].addMovement(e);
                    float dy=e.getRawY()-start[0];
                    if (dy<=dp(6) && sheetView.getTranslationY()==0) return false;
                    sheetView.setTranslationY(Math.max(0,dy));
                    return true;
                }
                case MotionEvent.ACTION_UP: case MotionEvent.ACTION_CANCEL: {
                    float moved=sheetView.getTranslationY();
                    float fling=0;
                    if (velocity[0]!=null) { velocity[0].computeCurrentVelocity(1000); fling=velocity[0].getYVelocity(); velocity[0].recycle(); velocity[0]=null; }
                    if (moved<=0) return false;
                    if (e.getActionMasked()==MotionEvent.ACTION_UP && (moved>sheetView.getHeight()/3f || fling>1400)) dialog.dismiss();
                    else sheetView.animate().translationY(0).setDuration(fast+80).setInterpolator(new PathInterpolator(.22f,1,.36f,1)).start();
                    return true;
                }
                default: return false;
            }
        });
    }

    /** Sheets rise from the bottom edge on phones and settle in place on tablets. */
    void rise(View v) {
        if (!ValueAnimator.areAnimatorsEnabled()) return;
        v.setAlpha(0);
        v.post(()->{
            v.setTranslationY(wide?dp(14):v.getHeight()*.55f);
            v.setAlpha(wide?0:1);
            v.animate().translationY(0).alpha(1).setDuration(wide?duration:duration+90)
                .setInterpolator(new PathInterpolator(.22f,1,.36f,1)).start();
        });
    }
    Dialog confirm(String title,String message,String yes,Runnable run) {
        LinearLayout form=form();
        label(form,message,16);
        gap(form,12);
        Dialog d=panel(title,form,false);
        Button submit=primary(form,yes,()->{ d.dismiss(); run.run(); });
        submit.setId(android.R.id.button1);
        submit.setLayoutParams(new LinearLayout.LayoutParams(FILL,WRAP));
        return d;
    }
    TextView busy(String message) {
        screen(null,true);
        LinearLayout content=list();
        gap(content,32);
        TextView msg=heading(content,message,20);
        msg.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
        gap(content,16);
        ProgressBar progress=new ProgressBar(this,null,android.R.attr.progressBarStyleHorizontal);
        progress.setIndeterminate(true);
        progress.setIndeterminateTintList(ColorStateList.valueOf(ink));
        content.addView(progress,FILL,dp(6));
        gap(content,16);
        return msg;
    }
}
