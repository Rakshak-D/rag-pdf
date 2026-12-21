package app.ragpdf;

import android.animation.ObjectAnimator;
import android.animation.ValueAnimator;
import android.app.Dialog;
import android.content.*;
import android.database.Cursor;
import android.database.sqlite.SQLiteDatabase;
import android.graphics.Bitmap;
import android.graphics.drawable.Drawable;
import android.graphics.drawable.GradientDrawable;
import android.graphics.drawable.InsetDrawable;
import android.graphics.drawable.LayerDrawable;
import android.os.Bundle;
import android.text.*;
import android.view.*;
import android.widget.*;
import java.util.*;
import java.util.function.Consumer;

/** Conversation presentation. Reader owns document navigation and imports. */
abstract class ChatDesk extends Folio {
    SQLiteDatabase db;
    SharedPreferences prefs;
    Conversations chats;
    long chat;
    String mode;
    Runnable up;
    boolean fromChat;
    private int pageSize=16;
    private long shown;
    private EditText draftField;
    private int keepScroll=-1;

    abstract void configure(int target);
    abstract void notice(String message);
    abstract void evidence(String id,int page,String boxes);
    abstract void attachImport();
    abstract void open(String book,int page,String boxes);
    abstract void startChatScreen();
    abstract void notebook(int offset,boolean study);
    abstract void workspace(List<String> books);

    void restoreChat(Bundle state) {
        chat=state==null?prefs.getLong("currentChat",0):state.getLong("chat");
        fromChat=state!=null && state.getBoolean("fromChat");
        if (chat!=0 && chats.value("SELECT title FROM chats WHERE id=?",""+chat)==null) chat=0;
    }

    void choose(long id) {
        chat=id;
        pageSize=16;
        prefs.edit().putLong("currentChat",id).apply();
        conversation();
    }

    static void watch(EditText input,Consumer<String> listener) {
        input.addTextChangedListener(new TextWatcher(){
            public void beforeTextChanged(CharSequence s,int a,int b,int c) {}
            public void onTextChanged(CharSequence s,int a,int b,int c) {}
            public void afterTextChanged(Editable text) { listener.accept(text.toString()); }
        });
    }

    private long animated;
    private boolean paneShown;

    void conversation() {
        if (chat==0) {
            String empty=chats.value("SELECT id FROM chats WHERE title='' AND draft='' AND NOT EXISTS "+
                "(SELECT 1 FROM attached WHERE chat=chats.id) AND NOT EXISTS (SELECT 1 FROM turns WHERE chat=chats.id) LIMIT 1");
            chat=empty==null?chats.create(""):Long.parseLong(empty);
        }
        prefs.edit().putLong("currentChat",chat).apply();
        fromChat=false;
        startChatScreen();
        String id=""+chat;
        LinearLayout top=bar("New chat",null,null);
        String title=chats.value("SELECT title FROM chats WHERE id=?",id);
        if (title!=null && !title.isEmpty()) ((TextView)top.getChildAt(0)).setText(title);
        // On a tablet the conversation list stays beside the thread; on a phone it opens as a sheet.
        // Beside the thread only where there is room for both; on a narrower tablet it starts closed. The choice is kept.
        paneShown=wide && prefs.getBoolean("historyPane",getResources().getConfiguration().screenWidthDp>=900);
        if (!wide) icon(top,R.drawable.folio_chat,"Conversation history",this::historySheet);
        else icon(top,R.drawable.folio_sidebar,paneShown?"Hide conversation history":"Show conversation history",()->{
            prefs.edit().putBoolean("historyPane",!paneShown).apply();
            conversation();
        });
        icon(top,R.drawable.folio_plus,"New chat",()->choose(0));
        icon(top,R.drawable.folio_more,"Conversation options",()->options(chat));
        divider(root);
        LinearLayout savedRoot=root;
        LinearLayout history=null;
        if (paneShown) {
            LinearLayout split=new LinearLayout(this);
            root.addView(split,new LinearLayout.LayoutParams(FILL,0,1));
            history=column();
            split.addView(history,Math.min(dp(300),getResources().getDisplayMetrics().widthPixels*22/100),FILL);
            View rule=new View(this);
            rule.setBackgroundColor(line);
            split.addView(rule,Math.max(1,dp(1)/2),FILL);
            LinearLayout page=column();
            split.addView(page,new LinearLayout.LayoutParams(0,FILL,1));
            root=page;
        }
        LinearLayout messages=thread();
        ScrollView scroll=(ScrollView)messages.getParent().getParent();
        List<String> books=chats.books(chat);
        // A fast error may finish while constructing the view. Use one job snapshot
        // for Stop, Send and the observer so a disabled Send is never left behind.
        long active=chats.runningChat();
        boolean busy=active!=0;
        Capped dock=new Capped(this,dp(760));
        LinearLayout compose=column();
        pad(compose,12,8);
        dock.addView(compose,FILL,WRAP);
        FrameLayout center=new FrameLayout(this);
        center.addView(dock,new FrameLayout.LayoutParams(FILL,WRAP,Gravity.CENTER_HORIZONTAL));
        root.addView(center,FILL,WRAP);
        LinearLayout card=column();
        surface(card,sub,22,edge);
        card.setClipToOutline(true);
        compose.addView(card,FILL,WRAP);
        EditText input=draftField=new EditText(this);
        input.setHint(books.size()==1?"Ask about “"+chats.value("SELECT title FROM books WHERE id=?",books.get(0))+"”":"Ask a question");
        input.setContentDescription("Ask a question");
        input.setTextColor(ink);
        input.setHintTextColor(muted);
        input.setTextSize(17);
        input.setTypeface(regular);
        input.setBackground(null);
        input.setMinHeight(dp(52));
        input.setPadding(dp(16),dp(14),dp(16),dp(4));
        input.setInputType(InputType.TYPE_CLASS_TEXT|InputType.TYPE_TEXT_FLAG_MULTI_LINE|InputType.TYPE_TEXT_FLAG_CAP_SENTENCES);
        input.setFilters(new InputFilter[]{new InputFilter.LengthFilter(8000)});
        input.setMaxLines(getResources().getConfiguration().screenHeightDp<480?2:6);
        input.setText(chats.value("SELECT draft FROM chats WHERE id=?",id));
        input.setSelection(input.length());
        card.addView(input,FILL,WRAP);
        LinearLayout controls=row(card);
        controls.setPadding(dp(4),0,dp(6),dp(4));
        Button attach=icon(controls,R.drawable.folio_layers,"Attach documents",this::attachments);
        attach.setEnabled(active!=chat);
        if (!books.isEmpty()) {
            Button count=source(controls,books.size()+" PDF"+(books.size()==1?"":"s"),this::attachments);
            count.setEnabled(attach.isEnabled());
            count.setMaxWidth(dp(95));
            count.setMinHeight(dp(36));
            ellipsis(count);
            StringBuilder names=new StringBuilder();
            for (String book:books) names.append(names.length()==0?"":", ").append(chats.value("SELECT title FROM books WHERE id=?",book));
            count.setContentDescription(count.getText()+": "+names);
        }
        boolean ready=prefs.contains("key");
        Button provider=action(controls,ready?Answers.provider(prefs)+" · "+prefs.getString("model",""):"Set up answers",()->configure(0));
        provider.setContentDescription("Answer model, "+provider.getText());
        provider.setTextSize(13);
        provider.setTextColor(ready?secondary:onAccent);
        if (!ready) surface(provider,accent,radius,0);
        provider.setGravity(Gravity.CENTER_VERTICAL|Gravity.START);
        provider.setMinHeight(dp(40));
        if (ready) {
            surface(provider,0,18,line);
            provider.setCompoundDrawablesRelative(null,null,symbol(R.drawable.folio_right,muted,15),null);
            provider.setCompoundDrawablePadding(dp(2));
            provider.setPadding(dp(12),0,dp(8),0);
        }
        ellipsis(provider);
        // Never wider than what is left beside the attach button, the document count and send: the send button stays on screen.
        int taken=dp(48+48+56)+(books.isEmpty()?0:dp(95));
        provider.setMaxWidth(Math.max(dp(96),Math.min(dp(230),getResources().getDisplayMetrics().widthPixels-taken)));
        provider.setLayoutParams(new LinearLayout.LayoutParams(WRAP,dp(40)));
        View grow=new Space(this);
        controls.addView(grow,new LinearLayout.LayoutParams(0,1,1));
        if (active==chat) {
            Button stop=action(controls,"",()->chats.cancel(chat));
            stop.setContentDescription("Stop");
            stop.setTooltipText("Stop");
            stop.setLayoutParams(new LinearLayout.LayoutParams(dp(48),dp(48)));
            GradientDrawable square=shape(onAccent,3,0);
            LayerDrawable disc=new LayerDrawable(new Drawable[]{shape(accent,24,0),square});
            disc.setLayerSize(0,dp(40),dp(40));
            disc.setLayerGravity(0,Gravity.CENTER);
            disc.setLayerSize(1,dp(13),dp(13));
            disc.setLayerGravity(1,Gravity.CENTER);
            stop.setBackground(disc);
            press(stop);
        } else {
            Button send=icon(controls,R.drawable.folio_arrowup,"Send message",()->{
                String q=input.getText().toString().trim();
                if (q.isEmpty()) { input.setError("Enter a question."); return; }
                request(q);
            });
            send.setCompoundDrawablesRelative(symbol(R.drawable.folio_arrowup,onAccent,21),null,null,null);
            LayerDrawable disc=new LayerDrawable(new Drawable[]{shape(accent,24,0)});
            disc.setLayerSize(0,dp(40),dp(40));
            disc.setLayerGravity(0,Gravity.CENTER);
            send.setBackground(disc);
            send.setEnabled(!busy);
            press(send);
            // The button rests quietly until there is something to send, then wakes with a small pop.
            Runnable tone=()->send.setAlpha(input.getText().toString().trim().isEmpty()?.38f:1f);
            tone.run();
            boolean[] was={!input.getText().toString().trim().isEmpty()};
            watch(input,s->{
                boolean has=!s.trim().isEmpty();
                tone.run();
                if (has && !was[0] && ValueAnimator.areAnimatorsEnabled())
                    send.animate().scaleX(1.14f).scaleY(1.14f).setDuration(90).withEndAction(()->send.animate().scaleX(1).scaleY(1).setDuration(160).start()).start();
                was[0]=has;
            });
        }
        watch(input,s->{
            if (draftField!=input || !input.isAttachedToWindow()) return;
            try { db.execSQL("UPDATE chats SET draft=?,updated=? WHERE id=?",new Object[]{s,System.currentTimeMillis(),id}); }
            catch (android.database.SQLException e) { input.setError("Draft not saved. Check storage."); }
        });
        if (active!=0 && active!=chat) {
            Button back=action(messages,"Return to active chat",()->choose(active));
            back.setGravity(Gravity.START|Gravity.CENTER_VERTICAL);
        }
        drawThread(messages,scroll,books);
        if (busy) observe(messages,scroll);
        enter(compose);
        root=savedRoot;
        if (history!=null) fillHistory(history,null);
    }

    /** The thread scrolls inside a centred column that stops widening on tablets and in landscape. */
    private LinearLayout thread() {
        ScrollView scroll=new ScrollView(this);
        scroll.setClipToPadding(false);
        scroll.setVerticalScrollBarEnabled(false);
        Capped items=new Capped(this,dp(760));
        pad(items,20,8);
        FrameLayout center=new FrameLayout(this);
        center.addView(items,new FrameLayout.LayoutParams(FILL,WRAP,Gravity.CENTER_HORIZONTAL));
        scroll.addView(center,FILL,WRAP);
        flex(root,scroll);
        return items;
    }

    private void request(String q) {
        if (!prefs.contains("key")) { configure(0); return; }
        if (chats.busy()) { notice("Finish or stop the current answer first."); return; }
        List<String> ids=new ArrayList<>(chats.books(chat));
        Collections.sort(ids);
        String provider=Answers.provider(prefs);
        // Consent covers one transmission context: this chat, this provider and these exact documents.
        // Changing either one is a new context and asks again.
        String context=chats.contextKey(chat,ids,provider);
        String key="consent."+provider;
        String slot="sent."+chat;
        boolean confirmed=chats.authorized(prefs,chat,ids,provider);
        Runnable send=()->sendTurn(q,prefs,null,null);
        if (!confirmed) {
            StringBuilder names=new StringBuilder();
            for (String book:ids) names.append(names.length()==0?"":", ").append(chats.value("SELECT title FROM books WHERE id=?",book));
            String detail=ids.isEmpty()?"Your question and recent conversation will be sent.":
                "Your question, matching passages and recent messages from "+names+" will be sent.";
            String again=ids.isEmpty()?"":" You will not be asked again in this chat unless the documents or provider change.";
            confirm("Send to "+provider+"?",detail+" Charges may apply."+again,"Send",()->{
                if (ids.isEmpty()) prefs.edit().putBoolean(key,true).apply();
                else prefs.edit().putString(slot,context).apply();
                send.run();
            });
        } else send.run();
    }

    private void sendTurn(String q,SharedPreferences slot,Conversations.Source source,Bitmap image) {
        try {
            String memory=prefs.getBoolean("useMemory",false)?prefs.getString("memory",""):"";
            if (chats.send(chat,q,slot,source,image,prefs.getInt("answerLimit",2048),memory)) conversation();
            else notice("Check your answer provider or stop the active request.");
        } catch (android.database.SQLException e) { notice("Could not save the question. Check free space."); }
    }

    void askSelection(String book,String title,int page,String boxes,String text,String q,SharedPreferences slot,Bitmap image) {
        if (chats.busy()) { notice("Finish or stop the current answer first."); return; }
        chat=chats.create("");
        chats.attach(chat,Collections.singletonList(book));
        sendTurn(q,slot,new Conversations.Source(book,title,page,boxes,text),image);
    }

    private LinearLayout liveHost;
    private boolean liveWaiting;
    private final Rich rich=new Rich(this);

    private void observe(LinearLayout items,ScrollView scroll) {
        items.postDelayed(()->{
            if (!items.isAttachedToWindow() || isDestroyed()) return;
            if (!chats.busy()) {
                if (scroll.canScrollVertically(1)) keepScroll=scroll.getScrollY();
                conversation();
                return;
            }
            if (shown!=chats.changes && liveHost!=null) {
                boolean follow=!scroll.canScrollVertically(1);
                shown=chats.changes;
                String body=chats.value("SELECT answer FROM turns WHERE chat=? AND state='Sending'",""+chat);
                if (body!=null && !body.isEmpty()) {
                    if (liveWaiting) { liveHost.removeAllViews(); liveHost.setTag(null); liveWaiting=false; }
                    rich.render(liveHost,body);
                }
                if (follow) scroll.post(()->scroll.scrollTo(0,items.getHeight()));
            }
            observe(items,scroll);
        },160);
    }

    /** Three dots that breathe while the first words are on their way. */
    private View waiting() {
        LinearLayout dots=new LinearLayout(this);
        dots.setPadding(0,dp(10),0,dp(10));
        dots.setContentDescription("Answering");
        for (int i=0;i<3;i++) {
            View dot=new View(this);
            dot.setBackground(shape(muted,4,0));
            LinearLayout.LayoutParams lp=new LinearLayout.LayoutParams(dp(8),dp(8));
            lp.rightMargin=dp(6);
            dots.addView(dot,lp);
            if (ValueAnimator.areAnimatorsEnabled()) {
                dot.setAlpha(.3f);
                ObjectAnimator pulse=ObjectAnimator.ofFloat(dot,View.ALPHA,.3f,1f);
                pulse.setDuration(560);
                pulse.setRepeatMode(ValueAnimator.REVERSE);
                pulse.setRepeatCount(ValueAnimator.INFINITE);
                pulse.setStartDelay(i*160L);
                dots.addOnAttachStateChangeListener(new View.OnAttachStateChangeListener(){
                    public void onViewAttachedToWindow(View v) { pulse.start(); }
                    public void onViewDetachedFromWindow(View v) { pulse.cancel(); }
                });
            }
        }
        return dots;
    }

    private void drawThread(LinearLayout items,ScrollView scroll,List<String> books) {
        liveHost=null;
        liveWaiting=false;
        shown=chats.changes;
        int width=getResources().getDisplayMetrics().widthPixels;
        int bubbleMax=Math.min(dp(560),(int)((Math.min(width,dp(760))-dp(40))*.86f));
        String lastMeta=null;
        long newest=0;
        try (Cursor c=db.rawQuery("SELECT id,question,answer,state,provider,model,scope,epoch FROM "+
                "(SELECT * FROM turns WHERE chat=? ORDER BY id DESC LIMIT ?) ORDER BY id",
                new String[]{""+chat,""+(pageSize+1)})) {
            if (c.getCount()==0) empty(items,books);
            if (c.getCount()>pageSize) {
                c.moveToFirst();
                action(items,"Earlier messages",()->{ pageSize+=16; conversation(); });
            }
            while (c.moveToNext()) {
                long turn=c.getLong(0);
                newest=Math.max(newest,turn);
                String question=c.getString(1),answer=c.getString(2),status=c.getString(3);
                boolean fresh=turn>animated && c.isLast();
                gap(items,26);
                LinearLayout ask=new LinearLayout(this);
                ask.setGravity(Gravity.END);
                items.addView(ask,FILL,WRAP);
                TextView q=text(ask,question,medium,16,ink);
                q.setMaxWidth(bubbleMax);
                GradientDrawable bubble=shape(tint,18,0);
                bubble.setCornerRadii(new float[]{dp(18),dp(18),dp(18),dp(18),dp(5),dp(5),dp(18),dp(18)});
                q.setBackground(bubble);
                pad(q,14,10);
                q.setTextIsSelectable(true);
                q.setLineSpacing(0,1.1f);
                String meta=c.getString(6)+(c.getString(4).isEmpty()?"":" · "+c.getString(4)+" · "+c.getString(5));
                gap(items,14);
                boolean pending=status.equals("Sending");
                // The provider line only appears when it changes: it is a fact about the thread, not about every message.
                if (!meta.equals(lastMeta)) {
                    TextView m=text(items,meta,regular,13,muted);
                    m.setPadding(0,0,0,dp(6));
                    lastMeta=meta;
                }
                if (pending || !answer.isEmpty()) {
                    LinearLayout body=column();
                    items.addView(body,FILL,WRAP);
                    if (pending) {
                        liveHost=body;
                        if (answer.isEmpty()) { body.addView(waiting()); liveWaiting=true; }
                        else rich.render(body,answer);
                    } else rich.render(body,answer);
                    if (fresh) { enter(q); enter(body); }
                }
                if (!pending && !status.equals("Complete")) {
                    TextView note=label(items,status,14);
                    note.setTextColor(status.equals("Truncated")?secondary:danger);
                }
                drawSources(items,turn);
                if (!pending) {
                    LinearLayout actions=row(items);
                    // The icons carry their own padding; pull the row left so they line up with the text above.
                    ((LinearLayout.LayoutParams)actions.getLayoutParams()).leftMargin=-dp(13);
                    if (!answer.isEmpty()) {
                        icon(actions,R.drawable.folio_copy,"Copy answer",()->{
                            getSystemService(android.content.ClipboardManager.class).setPrimaryClip(ClipData.newPlainText("Answer",answer));
                            notice("Copied.");
                        });
                        icon(actions,R.drawable.folio_bookmark,"Save answer",()->{
                            db.execSQL("INSERT OR IGNORE INTO memos(turn,body) VALUES(?,?)",new Object[]{turn,answer});
                            notice("Saved in Notebook.");
                        });
                    }
                    boolean same=c.getString(6).matches("General|PDF") && (""+c.getLong(7)).equals(
                        chats.value("SELECT epoch FROM chats WHERE id=?",""+chat));
                    if (same && !chats.busy()) {
                        icon(actions,R.drawable.folio_pencil,"Edit in a new chat",()->{
                            choose(chats.branch(chat,turn,question));
                        });
                    }
                    if (same && c.isLast() && !chats.busy()) {
                        String label=status.equals("Complete")?"Regenerate":"Retry";
                        icon(actions,R.drawable.folio_refresh,label,
                            ()->{ if (draftField.getText().length()==0) request(question); else notice("Save your draft in a new chat first."); });
                    }
                }
            }
        }
        animated=Math.max(animated,newest);
        gap(items,12);
        int restore=keepScroll;
        keepScroll=-1;
        if (restore>=0) scroll.post(()->scroll.scrollTo(0,restore));
        else if (pageSize==16) scroll.post(()->scroll.scrollTo(0,items.getHeight()));
    }

    private void drawSources(LinearLayout items,long turn) {
        Flow flow=null;
        try (Cursor s=db.rawQuery("SELECT book,title,page,boxes,EXISTS(SELECT 1 FROM books WHERE id=book) FROM sources WHERE turn=?",
                new String[]{""+turn})) {
            int n=0;
            while (s.moveToNext()) {
                n++;
                if (flow==null) { flow=new Flow(this,dp(6)); items.addView(flow,FILL,WRAP); }
                String book=s.getString(0),title=s.getString(1),boxes=s.getString(3);
                int page=s.getInt(2);
                boolean gone=s.getInt(4)==0,none=page<0;
                String text=gone?title+" · Removed":none?title+" · No passage":title+" · p. "+(page+1);
                LinearLayout chip=new LinearLayout(this);
                chip.setGravity(Gravity.CENTER_VERTICAL);
                chip.setMinimumHeight(dp(48));
                chip.setPadding(dp(4),0,dp(14),0);
                TextView badge=text(chip,""+n,bold,12,0xff1f2400);
                badge.setGravity(Gravity.CENTER);
                badge.setBackground(shape(lime,12,0));
                badge.setLayoutParams(new LinearLayout.LayoutParams(dp(24),dp(24)));
                badge.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
                badge.setAlpha(gone||none?.45f:1f);
                TextView label=text(chip,text,regular,14,gone||none?muted:secondary);
                label.setPadding(dp(8),0,0,0);
                label.setMaxWidth(dp(230));
                ellipsis(label);
                chip.setBackground(new InsetDrawable(pill(sub,17,line),0,dp(6),0,dp(6)));
                if (!gone && !none) {
                    chip.setOnClickListener(v->evidence(book,page,boxes));
                    buttonRole(chip);
                    press(chip);
                    chip.setContentDescription("Source "+n+": "+text);
                }
                flow.addView(chip);
            }
        }
    }

    /** A new chat is a clear desk with the library within reach: tap a document to ask about it. */
    private void empty(LinearLayout items,List<String> books) {
        gap(items,wide?40:28);
        if (!books.isEmpty()) {
            for (String id:books) {
                TextView t=text(items,chats.value("SELECT title FROM books WHERE id=?",id),serif,22,ink);
                glyph(t,R.drawable.folio_file,olive,20);
                t.setCompoundDrawablePadding(dp(10));
                pad(t,0,6);
            }
            return;
        }
        ImageView mark=new ImageView(this);
        mark.setImageDrawable(getDrawable(dark?R.drawable.folio_logo_dark:R.drawable.folio_logo_light));
        mark.setImportantForAccessibility(View.IMPORTANT_FOR_ACCESSIBILITY_NO);
        items.addView(mark,dp(40),dp(40));
        gap(items,22);
        // No document yet: one way to bring a PDF in, and the composer below works as a general chat.
        try (Cursor c=db.rawQuery("SELECT COUNT(*) FROM books",null)) {
            if (c.moveToFirst() && c.getInt(0)==0) {
                text(items,"Ask a question with or without a PDF.",regular,16,secondary);
                gap(items,12);
                LinearLayout row=row(items);
                row.setMinimumHeight(dp(56));
                pad(row,14,8);
                surface(row,0,radius,line);
                TextView t=text(row,"Add a PDF to ask about",medium,16,ink);
                glyph(t,R.drawable.folio_plus,ink,20);
                t.setCompoundDrawablePadding(dp(10));
                flex(row,t);
                row.setOnClickListener(v->attachImport());
                buttonRole(row);
                row.setContentDescription("Add a PDF to ask about");
                press(row);
                return;
            }
        }
        // Where reading stopped: only when it stopped somewhere past the first page.
        String recent=prefs.getString("recent","");
        int stopped=prefs.getInt(recent,0);
        String continuing="";
        try (Cursor c=db.rawQuery("SELECT title,pages FROM books WHERE id=?",new String[]{recent})) {
            if (c.moveToFirst() && stopped>0 && (c.getInt(1)==0 || stopped<c.getInt(1)-1)) {
                String title=c.getString(0);
                String detail="Continue on page "+(stopped+1)+(c.getInt(1)>0?" of "+c.getInt(1):"");
                LinearLayout row=column();
                row.setMinimumHeight(dp(64));
                row.setGravity(Gravity.CENTER_VERTICAL);
                pad(row,14,10);
                surface(row,tint,radius,0);
                ellipsis(text(row,title,medium,16,ink));
                gap(row,2);
                text(row,detail,regular,14,secondary);
                row.setOnClickListener(v->open(recent,stopped,""));
                buttonRole(row);
                row.setContentDescription(title+", "+detail);
                press(row);
                items.addView(row,FILL,WRAP);
                gap(items,18);
                continuing=recent;
            }
        }
        boolean any=false;
        // The document being continued is already offered above.
        try (Cursor c=db.rawQuery("SELECT id,title FROM books WHERE id<>? ORDER BY rowid DESC LIMIT 4",new String[]{continuing})) {
            while (c.moveToNext()) {
                if (!any) {
                    TextView h=text(items,"Recent documents",medium,13,muted);
                    h.setPadding(0,0,0,dp(4));
                    h.setAccessibilityHeading(true);
                    any=true;
                }
                String id=c.getString(0),title=c.getString(1);
                LinearLayout row=row(items);
                row.setMinimumHeight(dp(52));
                pad(row,6,6);
                surface(row,0,radius,0);
                TextView t=text(row,title,medium,16,ink);
                glyph(t,R.drawable.folio_file,muted,20);
                ellipsis(t);
                flex(row,t);
                row.setOnClickListener(v->{ chats.attach(chat,Collections.singletonList(id)); conversation(); });
                buttonRole(row);
                row.setContentDescription("Ask about "+title);
                press(row);
            }
        }
        // Earlier conversations, a tap from a new one; the history pane already lists them when it is open.
        boolean earlier=false;
        try (Cursor c=db.rawQuery("SELECT id,title FROM chats WHERE title<>'' AND id<>? AND CAST(? AS INTEGER)=0 ORDER BY updated DESC LIMIT 3",new String[]{""+chat,paneShown?"1":"0"})) {
            while (c.moveToNext()) {
                if (!earlier) {
                    gap(items,any?18:0);
                    TextView h=text(items,"Earlier chats",medium,13,muted);
                    h.setPadding(0,0,0,dp(4));
                    h.setAccessibilityHeading(true);
                    earlier=true;
                }
                long id=c.getLong(0);
                String title=c.getString(1);
                LinearLayout row=row(items);
                row.setMinimumHeight(dp(52));
                pad(row,6,6);
                surface(row,0,radius,0);
                TextView t=text(row,title,medium,16,ink);
                glyph(t,R.drawable.folio_chat,muted,20);
                ellipsis(t);
                flex(row,t);
                row.setOnClickListener(v->choose(id));
                buttonRole(row);
                row.setContentDescription("Open chat "+title);
                press(row);
            }
        }
    }

    private static String bucket(long when) {
        Calendar midnight=Calendar.getInstance();
        midnight.set(Calendar.HOUR_OF_DAY,0); midnight.set(Calendar.MINUTE,0); midnight.set(Calendar.SECOND,0); midnight.set(Calendar.MILLISECOND,0);
        long start=midnight.getTimeInMillis(),day=86_400_000L;
        if (when>=start) return "Today";
        if (when>=start-day) return "Yesterday";
        if (when>=start-6*day) return "This week";
        if (when>=start-30*day) return "This month";
        return "Earlier";
    }

    private void historySheet() {
        LinearLayout body=form();
        Dialog d=panel("Conversations",body,false);
        fillHistory(body,d);
    }

    /** Search, grouped by day, with the last question as a preview. Long-press a row to rename or delete it. */
    private void fillHistory(LinearLayout host,Dialog owner) {
        host.removeAllViews();
        if (owner==null) pad(host,12,8);
        EditText input=field(host,"Search conversations");
        LinearLayout results=column();
        if (owner==null) {
            ScrollView scroll=new ScrollView(this);
            scroll.setVerticalScrollBarEnabled(false);
            scroll.addView(results);
            host.addView(scroll,new LinearLayout.LayoutParams(FILL,0,1));
        } else host.addView(results,FILL,WRAP);
        int[] limit={40};
        Consumer<String> search=new Consumer<String>(){
            public void accept(String word) {
                results.removeAllViews();
                String last=null;
                int rows=0;
                try (Cursor c=db.rawQuery("SELECT id,title,draft,updated,(SELECT question FROM turns WHERE chat=chats.id ORDER BY id DESC LIMIT 1),"+
                        "(SELECT COUNT(*) FROM attached WHERE chat=chats.id),EXISTS(SELECT 1 FROM pins WHERE chat=chats.id) AS pinned FROM chats WHERE (title<>'' OR draft<>'' OR EXISTS "+
                        "(SELECT 1 FROM attached WHERE chat=chats.id)) AND (instr(lower(title),lower(?)) OR instr(lower(draft),lower(?)) "+
                        "OR EXISTS(SELECT 1 FROM turns WHERE chat=chats.id AND (instr(lower(question),lower(?)) OR instr(lower(answer),lower(?))))) "+
                        "ORDER BY pinned DESC,updated DESC LIMIT ?",new String[]{word,word,word,word,""+(limit[0]+1)})) {
                    if (c.getCount()==0) { TextView none=label(results,word.isEmpty()?"No conversations yet.":"No conversations found.",16); none.setPadding(dp(6),dp(10),0,0); }
                    while (c.moveToNext() && rows<limit[0]) {
                        rows++;
                        long id=c.getLong(0);
                        String title=c.getString(1),draft=c.getString(2),preview=c.getString(4);
                        int docs=c.getInt(5);
                        String group=c.getInt(6)==1?"Pinned":bucket(c.getLong(3));
                        if (!group.equals(last)) {
                            TextView h=text(results,group,medium,13,muted);
                            h.setPadding(dp(6),dp(last==null?8:18),0,dp(4));
                            h.setAccessibilityHeading(true);
                            last=group;
                        }
                        LinearLayout item=column();
                        item.setMinimumHeight(dp(64));
                        item.setGravity(Gravity.CENTER_VERTICAL);
                        pad(item,10,9);
                        surface(item,id==chat?tint:0,radius,0);
                        String name=title.isEmpty()?(preview!=null?preview:"Draft"):title;
                        TextView t=text(item,name,medium,16,ink);
                        ellipsis(t);
                        String second=preview!=null && !preview.equals(name)?preview:!draft.isEmpty()?"Draft · "+draft:"";
                        if (docs>0) second=(second.isEmpty()?"":second+" · ")+docs+" PDF"+(docs==1?"":"s");
                        if (!second.isEmpty()) {
                            gap(item,2);
                            ellipsis(text(item,second,regular,14,muted));
                        }
                        item.setOnClickListener(v->{ if (owner!=null) owner.dismiss(); choose(id); });
                        item.setOnLongClickListener(v->{ options(id); return true; });
                        buttonRole(item);
                        item.setContentDescription(name+(second.isEmpty()?"":", "+second));
                        results.addView(item,FILL,WRAP);
                    }
                    if (c.getCount()>limit[0]) action(results,"Show more",()->{ limit[0]+=40; accept(word); });
                }
            }
        };
        watch(input,search);
        search.accept("");
    }

    private void options(long target) {
        LinearLayout body=form();
        Dialog d=panel("Conversation",body,false);
        EditText name=field(body,"Conversation name");
        name.setText(chats.value("SELECT title FROM chats WHERE id=?",""+target));
        action(body,"Find in conversation",()->{
            d.dismiss();
            LinearLayout search=form();
            panel("Find in conversation",search,false);
            EditText term=field(search,"Find text");
            LinearLayout nav=actions(search);
            TextView position=label(search,"",14);
            position.setAccessibilityLiveRegion(View.ACCESSIBILITY_LIVE_REGION_POLITE);
            TextView result=label(search,"",16);
            result.setTextIsSelectable(true);
            List<Long> ids=new ArrayList<>();
            int[] index={0};
            Runnable show=()->{
                position.setText(ids.isEmpty()?"No matches":(index[0]+1)+" / "+ids.size());
                result.setText(ids.isEmpty()?"":chats.value("SELECT question||char(10)||char(10)||answer FROM turns WHERE id=?",""+ids.get(index[0])));
            };
            for (int step:new int[]{-1,1}) action(nav,step<0?"Previous":"Next",()->{
                if (ids.isEmpty()) return;
                index[0]=Math.floorMod(index[0]+step,ids.size());
                show.run();
            });
            watch(term,s->{
                ids.clear(); index[0]=0;
                if (!s.isBlank()) try (Cursor c=db.rawQuery("SELECT id FROM turns WHERE chat=? AND "+
                        "(instr(lower(question),lower(?)) OR instr(lower(answer),lower(?))) ORDER BY id",
                        new String[]{""+target,s,s})) {
                    while (c.moveToNext()) ids.add(c.getLong(0));
                }
                show.run();
            });
        });
        action(body,"Rename",()->{
            String title=name.getText().toString().trim();
            if (title.isEmpty() || title.length()>120) { name.setError("Enter 1 to 120 characters."); return; }
            db.execSQL("UPDATE chats SET title=? WHERE id=?",new Object[]{title,target});
            d.dismiss(); conversation();
        });
        boolean pinned=chats.value("SELECT chat FROM pins WHERE chat=?",""+target)!=null;
        action(body,pinned?"Unpin":"Pin",()->{
            db.execSQL(pinned?"DELETE FROM pins WHERE chat=?":"INSERT OR IGNORE INTO pins VALUES(?)",new Object[]{target});
            d.dismiss(); conversation();
        });
        action(body,"Share conversation",()->{
            StringBuilder out=new StringBuilder();
            try (Cursor c=db.rawQuery("SELECT question,answer FROM turns WHERE chat=? ORDER BY id",new String[]{""+target})) {
                while (c.moveToNext()) {
                    out.append("You\n").append(c.getString(0)).append("\n\nRAG-PDF\n").append(c.getString(1)).append("\n\n");
                    if (out.length()>100000) { notice("Use a library backup for long conversations."); return; }
                }
            }
            if (out.length()==0) { notice("There are no messages yet."); return; }
            startActivity(Intent.createChooser(new Intent(Intent.ACTION_SEND).setType("text/plain")
                .putExtra(Intent.EXTRA_TEXT,out.toString()),"Share conversation"));
        });
        action(body,"Clear messages",()->{
            if (chats.active(target)) { notice("Stop the current answer first."); return; }
            d.dismiss();
            confirm("Clear messages?","Saved notes, your draft and attached PDFs will stay.","Clear",()->{
                db.beginTransaction();
                try {
                    db.execSQL("DELETE FROM sources WHERE turn IN (SELECT id FROM turns WHERE chat=?)",new Object[]{target});
                    db.delete("turns","chat=?",new String[]{""+target});
                    db.execSQL("UPDATE chats SET epoch=epoch+1 WHERE id=?",new Object[]{target});
                    db.setTransactionSuccessful();
                } finally { db.endTransaction(); }
                conversation();
            });
        });
        action(body,"Delete conversation",()->{
            if (chats.active(target)) { notice("Stop the current answer first."); return; }
            d.dismiss();
            confirm("Delete conversation?","Saved notes and your PDFs will stay in the library.","Delete",()->{
                chats.delete(target);
                if (target==chat) choose(0); else conversation();
            });
        });
    }

    void attachments() {
        if (chats.active(chat)) { notice("Stop the current answer first."); return; }
        List<String> start=chats.books(chat);
        List<String> ids=new ArrayList<>(start);
        LinearLayout body=column();
        pad(body,14,4);
        LinearLayout footer=column();
        footer.setPadding(dp(16),dp(8),dp(16),dp(12));
        TextView fresh=text(footer,"Changing documents starts a fresh context.",regular,14,muted);
        fresh.setPadding(dp(4),0,0,dp(8));
        fresh.setVisibility(View.GONE);
        Dialog d=sheet("Documents",body,footer,false);
        // Chosen documents lead; the rest of the library follows. The order is fixed while the sheet is open.
        List<String[]> library=new ArrayList<>();
        try (Cursor c=db.rawQuery("SELECT id,title FROM books ORDER BY rowid DESC",null)) {
            while (c.moveToNext()) library.add(new String[]{c.getString(0),c.getString(1)});
        }
        library.sort((x,y)->Boolean.compare(!start.contains(x[0]),!start.contains(y[0])));
        Runnable[] sync={null};
        for (int i=0;i<library.size();i++) {
            String[] book=library.get(i);
            boolean chosen=start.contains(book[0]);
            if (i==0 && chosen) {
                // "Detach all" belongs to the documents already in this chat, so it sits with their heading.
                LinearLayout head=row(body);
                head.setPadding(dp(8),dp(4),0,0);
                TextView h=text(head,"In this chat",medium,13,muted);
                flex(head,h);
                Button detach=action(head,"Detach all",()->{ d.dismiss(); chats.attach(chat,Collections.emptyList()); conversation(); });
                detach.setTextSize(14);
                detach.setTextColor(danger);
                detach.setMinHeight(dp(48));
                detach.setContentDescription("Detach all "+start.size()+" documents from this chat");
            }
            if (!chosen && !start.isEmpty() && (i==0 || start.contains(library.get(i-1)[0]))) {
                TextView h=text(body,"Library",medium,13,muted);
                h.setPadding(dp(8),dp(i==0?8:16),0,dp(4));
            }
            LinearLayout line=row(body);
            line.setMinimumHeight(dp(56));
            pad(line,8,4);
            surface(line,0,radius,0);
            TextView title=text(line,book[1],medium,16,ink);
            wrapTitle(title,2);
            flex(line,title);
            icon(line,R.drawable.folio_right,"Open "+book[1],()->{
                d.dismiss();
                fromChat=true;
                open(book[0],prefs.getInt(book[0],0),"");
            });
            Runnable refresh=()->{
                boolean on=ids.contains(book[0]);
                line.setSelected(on);
                glyph(title,on?R.drawable.folio_check:R.drawable.folio_file,on?olive:muted,22);
                title.setCompoundDrawablePadding(dp(12));
                line.setContentDescription(book[1]+(on?", selected":""));
            };
            refresh.run();
            line.setOnClickListener(v->{
                if (!ids.remove(book[0])) {
                    if (ids.size()==6) { notice("Choose up to six PDFs."); return; }
                    ids.add(book[0]);
                }
                refresh.run();
                if (sync[0]!=null) sync[0].run();
            });
            buttonRole(line);
            press(line);
        }
        if (library.isEmpty()) {
            TextView none=text(body,"No documents yet.",serif,20,secondary);
            none.setPadding(dp(8),dp(24),0,dp(24));
        }
        Button apply=primary(footer,"Apply",()->{ d.dismiss(); chats.attach(chat,ids); conversation(); });
        apply.setLayoutParams(new LinearLayout.LayoutParams(FILL,dp(52)));
        Actions more=new Actions(this);
        footer.addView(more,FILL,WRAP);
        Button importer=action(more,"Import PDF",()->{ d.dismiss(); attachImport(); });
        glyph(importer,R.drawable.folio_plus,ink,18);
        Button compare=action(more,"Compare documents",()->{
            if (ids.size()<2) { notice("Select at least two documents."); return; }
            d.dismiss(); chats.attach(chat,ids); conversation(); workspace(ids);
        });
        glyph(compare,R.drawable.folio_table,ink,18);
        sync[0]=()->{
            boolean changed=!new HashSet<>(ids).equals(new HashSet<>(start));
            fresh.setVisibility(changed && !start.isEmpty()?View.VISIBLE:View.GONE);
            compare.setVisibility(ids.size()>=2?View.VISIBLE:View.GONE);
        };
        sync[0].run();
    }

    void answerPreferences(LinearLayout items) {
        tool(items,"Answer length",prefs.getInt("answerLimit",2048)+" tokens maximum",0,()->{
            LinearLayout form=form();
            Dialog d=panel("Answer length",form,false);
            label(form,"Your provider can enforce a lower limit or reject unsupported values.",15);
            for (int limit:new int[]{512,1024,2048,4096,8192}) action(form,limit+" tokens",()->{
                prefs.edit().putInt("answerLimit",limit).apply();
                d.dismiss(); settings();
            });
        });
        tool(items,"Memory",prefs.getBoolean("useMemory",false)?"On":"Off",0,()->{
            LinearLayout form=form();
            Dialog d=panel("Memory",form,true);
            label(form,"When enabled, these preferences are sent with every answer and image question. Never enter secrets.",15);
            EditText instructions=field(form,"Response preferences");
            instructions.setFilters(new InputFilter[]{new InputFilter.LengthFilter(1200)});
            instructions.setText(prefs.getString("memory",""));
            Switch enabled=new Switch(this);
            enabled.setText(R.string.include_memory);
            enabled.setTextColor(ink);
            enabled.setMinHeight(dp(48));
            enabled.setChecked(prefs.getBoolean("useMemory",false));
            form.addView(enabled,FILL,WRAP);
            action(form,"Clear memory",()->{
                prefs.edit().remove("memory").putBoolean("useMemory",false).apply();
                d.dismiss(); settings();
            });
            primary(form,"Save",()->{
                prefs.edit().putString("memory",instructions.getText().toString()).putBoolean("useMemory",enabled.isChecked()).apply();
                d.dismiss(); settings();
            });
        });
    }

    abstract void settings();
}
